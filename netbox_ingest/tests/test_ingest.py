"""
The plugin's core rules, end to end against a test database. HTTP is
replaced by canned responses; nothing leaves the machine.
"""
import ipaddress
import os
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import SimpleTestCase, TestCase

from core.models import ObjectType
from dcim.models import Site
from users.models import ObjectPermission

from netbox_ingest import engine, http, jsonpath, livetest, matching, secrets, targets
from netbox_ingest.choices import (
    AuthTypeChoices, ItemStatusChoices as S, RunStatusChoices, TransformChoices, TriggerChoices,
)
from netbox_ingest.models import Mapping, MappingField, Run, Source, WrittenValue


class FakeResponse:
    def __init__(self, url):
        self.url = url
        self.links = {}
        self.status_code = 200


def serve(records):
    """Patches the HTTP client to answer every request with {"items": records}."""
    def request(client, url, params=None, body=None):
        client.stats['requests'] += 1
        return {'items': records}, FakeResponse(url)

    return mock.patch('netbox_ingest.http.Client.request', request)


class JsonPathTests(TestCase):
    def test_paths(self):
        data = {'a': {'b': [{'c': 1}, {'c': 2}]}, 'x.y': 3}
        self.assertEqual(jsonpath.get(data, 'a.b[1].c'), 2)
        self.assertEqual(jsonpath.get(data, '$.a.b[-1].c'), 2)
        self.assertEqual(jsonpath.get(data, '["x.y"]'), 3)
        self.assertIs(jsonpath.get(data, 'a.missing'), jsonpath.MISSING)
        self.assertEqual(jsonpath.get(data, ''), data)


class SecretTests(TestCase):
    def test_round_trip(self):
        token = secrets.encrypt('s3cret')
        self.assertNotIn('s3cret', token)
        self.assertEqual(secrets.decrypt(token), 's3cret')


class OwnershipRuleTests(TestCase):
    """decide(): the plugin only overwrites values it wrote itself."""

    def written(self, value):
        return WrittenValue(value=value)

    def test_rule(self):
        self.assertEqual(engine.decide('', 'up', None)[0], engine.WRITE)          # empty: fill
        self.assertEqual(engine.decide('up', 'up', None)[0], engine.UNCHANGED)
        self.assertEqual(engine.decide('manual', 'up', None)[0], S.FOREIGN)       # someone else's
        self.assertEqual(engine.decide('manual', 'up', None, True)[0], engine.WRITE)
        self.assertEqual(engine.decide('down', 'up', self.written('down'))[0], engine.WRITE)  # ours
        self.assertEqual(engine.decide('edited', 'up', self.written('down'))[0], S.EDITED)


class RunTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_user(username='admin', is_superuser=True)
        cls.alpha = Site.objects.create(name='Alpha', slug='alpha')
        cls.beta = Site.objects.create(name='Beta', slug='beta', description='set by hand')
        cls.gamma = Site.objects.create(name='Gamma', slug='gamma')
        cls.source = Source.objects.create(name='test', url='https://api.invalid/sites', records_path='items',
                                           owner=cls.admin)
        cls.mapping = Mapping.objects.create(
            source=cls.source, name='sites', object_type=ContentType.objects.get_for_model(Site),
            record_key_path='site', object_key_field='name',
        )
        MappingField.objects.create(mapping=cls.mapping, target='description', value_path='state',
                                    transform=TransformChoices.LOOKUP, table={'1': 'online', '0': 'offline'})

    def run_source(self, records, dry_run=False, user=None):
        run = Run.objects.create(source=self.source, dry_run=dry_run, user=user,
                                 trigger=TriggerChoices.MANUAL if user else TriggerChoices.SCHEDULE)
        with serve(records):
            engine.execute(run)
        run.refresh_from_db()
        return run

    def statuses(self, run):
        return {(item.object_repr or item.key, item.status) for item in run.items.all()}

    def test_dry_run_apply_and_ownership(self):
        records = [{'site': 'ALPHA', 'state': 1}, {'site': 'beta', 'state': 0}, {'site': 'delta', 'state': 1}]

        # Dry run: plans Alpha, protects Beta's hand-written value, reports the rest.
        run = self.run_source(records, dry_run=True)
        self.assertEqual(run.status, RunStatusChoices.DRY_RUN)
        self.assertEqual(self.statuses(run), {
            ('Alpha', S.PLANNED), ('Beta', S.FOREIGN), ('Gamma', S.NO_DATA), ('delta', S.UNMATCHED),
        })
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, '')

        # Apply writes it, without a change log entry, and records ownership.
        engine.apply(run, self.admin)
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, 'online')
        self.assertEqual(WrittenValue.objects.get(object_id=self.alpha.pk).value, 'online')

        # The API changes: the plugin updates its own value.
        records[0]['state'] = 0
        run = self.run_source(records)
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, 'offline')

        # A person edits it: the plugin leaves it alone and says so.
        Site.objects.filter(pk=self.alpha.pk).update(description='maintenance')
        records[0]['state'] = 1
        run = self.run_source(records)
        self.assertIn(('Alpha', S.EDITED), self.statuses(run))
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, 'maintenance')

    def test_apply_skips_values_changed_after_dry_run(self):
        run = self.run_source([{'site': 'alpha', 'state': 1}], dry_run=True)
        Site.objects.filter(pk=self.alpha.pk).update(description='changed meanwhile')
        engine.apply(run, self.admin)
        self.assertEqual(run.items.get(object_id=self.alpha.pk).status, S.STALE)
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, 'changed meanwhile')

    def test_constrained_permission_limits_writes(self):
        """A change permission for one site writes that site only."""
        user = get_user_model().objects.create_user(username='limited')
        sites = ObjectPermission.objects.create(name='alpha only', actions=['view', 'change'],
                                                constraints={'name': 'Alpha'})
        sites.object_types.set([ObjectType.objects.get_for_model(Site)])
        sites.users.add(user)
        runs = ObjectPermission.objects.create(name='run sources', actions=['view', 'run'])
        runs.object_types.set([ObjectType.objects.get_for_model(Source)])
        runs.users.add(user)

        run = self.run_source([{'site': 'alpha', 'state': 1}, {'site': 'gamma', 'state': 1}], user=user)
        self.assertEqual(run.status, RunStatusChoices.COMPLETED)
        self.alpha.refresh_from_db()
        self.gamma.refresh_from_db()
        self.assertEqual(self.alpha.description, 'online')
        self.assertEqual(self.gamma.description, '')

    def test_scheduled_run_without_owner_is_skipped(self):
        Source.objects.filter(pk=self.source.pk).update(owner=None)
        self.source.refresh_from_db()
        run = self.run_source([{'site': 'alpha', 'state': 1}])
        self.assertEqual(run.status, RunStatusChoices.SKIPPED)
        self.assertIn('no owner', run.error)
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, '')

    def test_stale_running_run_is_reaped(self):
        """A run left "running" by a dead worker holds no lock and is marked failed."""
        other = Source.objects.create(name='other', url='https://api.invalid/x')
        stale = Run.objects.create(source=other, status=RunStatusChoices.RUNNING)
        self.assertEqual(engine.reap_stale_runs(), 1)
        stale.refresh_from_db()
        self.assertEqual(stale.status, RunStatusChoices.FAILED)


class LiveTestTests(TestCase):
    """Live tests from the forms: clear verdicts, and never a write."""

    @classmethod
    def setUpTestData(cls):
        cls.alpha = Site.objects.create(name='Alpha', slug='alpha')
        cls.source = Source.objects.create(name='live', url='https://api.invalid/sites', records_path='items',
                                           auth_type=AuthTypeChoices.BEARER)
        cls.mapping = Mapping.objects.create(
            source=cls.source, name='sites', object_type=ContentType.objects.get_for_model(Site),
            record_key_path='site', object_key_field='name',
        )

    def answer(self, with_token, without_token):
        """Patches requests: the HTTP status with and without credentials (None = 200)."""
        def request(client, url, params=None, body=None):
            status = with_token if client.source.auth_type != AuthTypeChoices.NONE else without_token
            if status:
                raise http.FetchError(f'HTTP {status}', status=status)
            return {'items': []}, FakeResponse(url)

        return mock.patch('netbox_ingest.http.Client.request', request)

    def test_authentication_verdicts(self):
        with self.answer(401, 401):
            result = livetest.authentication(self.source, secret='wrong')
        self.assertIs(result['ok'], False)
        self.assertIn('401', result['message'])
        with self.answer(None, 401):
            self.assertIs(livetest.authentication(self.source, secret='right')['ok'], True)
        # Accepted, but the API answers anyone: no verdict on the credentials.
        with self.answer(None, None):
            self.assertIsNone(livetest.authentication(self.source, secret='any')['ok'])

    def test_object_preview_writes_nothing(self):
        field = MappingField(mapping=self.mapping, target='description', value_path='state')
        obj, error = livetest.find_object(self.mapping, 'ALPHA')
        self.assertEqual((obj, error), (self.alpha, ''))
        with serve([{'site': 'alpha', 'state': 'online'}]):
            result = livetest.object_preview(self.mapping, [field], obj, secret='x')
        self.assertEqual(result['fields'][0]['status'], S.PLANNED)
        self.assertEqual(result['fields'][0]['new'], '"online"')
        self.alpha.refresh_from_db()
        self.assertEqual(self.alpha.description, '')
        self.assertFalse(WrittenValue.objects.exists())
        self.assertFalse(Run.objects.exists())


class SecretEnvTests(TestCase):
    """Environment variable secrets are limited to the prefix."""

    def test_prefix(self):
        source = Source(name='env', url='https://api.invalid/', auth_type=AuthTypeChoices.BEARER,
                        secret_env='DB_PASSWORD')
        with mock.patch.dict(os.environ, {'DB_PASSWORD': 'hunter2', 'INGEST_TOKEN': 'ok'}):
            with self.assertRaises(secrets.SecretError):
                secrets.get_secret(source)
            source.secret_env = 'INGEST_TOKEN'
            self.assertEqual(secrets.get_secret(source), 'ok')
        self.assertTrue(secrets.env_name_error('SECRET_KEY'))
        self.assertEqual(secrets.env_name_error('INGEST_TOKEN'), '')


class HostTests(SimpleTestCase):
    """host_error(): public hosts by default, private ones only when listed."""

    def check(self, host, address, allowed=()):
        return http.host_error(host, [ipaddress.ip_address(address)], list(allowed))

    def test_rules(self):
        self.assertEqual(self.check('api.example.com', '93.184.216.34'), '')
        self.assertIn('private', self.check('localhost', '127.0.0.1'))
        self.assertIn('private', self.check('metadata', '169.254.169.254'))
        self.assertIn('private', self.check('nms.lan', '10.1.2.3'))
        self.assertEqual(self.check('nms.lan', '10.1.2.3', ['10.0.0.0/8']), '')
        self.assertEqual(self.check('nms.lan', '10.1.2.3', ['*.lan']), '')
        self.assertIn('allowed_hosts', self.check('api.example.com', '93.184.216.34', ['*.lan']))


class FakeHttpResponse:
    def __init__(self, url, status=200, location=None, body=b'{"items": []}'):
        self.url = url
        self.status_code = status
        self.headers = {'Location': location} if location else {}
        self.is_redirect = location is not None and status in (301, 302, 303, 307, 308)
        self.encoding = 'utf-8'
        self.links = {}
        self._body = body

    def iter_content(self, size):
        yield self._body

    def close(self):
        pass


class RedirectTests(TestCase):
    """Redirects are checked hop by hop and never carry credentials to another host."""

    def client(self):
        source = Source(name='redirect', url='https://api.example.com/items', auth_type=AuthTypeChoices.HEADER,
                        auth_name='X-Api-Key')
        client = http.Client(source, secret='s3cret')
        client.max_retries = 0
        return client

    def public(self, host, port):
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            return [ipaddress.ip_address('93.184.216.34')]

    def test_cross_host_redirect_drops_credentials(self):
        client = self.client()
        first = FakeHttpResponse('https://api.example.com/items', 302, 'https://cdn.example.net/items')
        final = FakeHttpResponse('https://cdn.example.net/items')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'request', return_value=first) as same_host, \
                mock.patch('requests.request', return_value=final) as other_host:
            client.request('https://api.example.com/items')
        self.assertEqual(same_host.call_count, 1)
        sent = other_host.call_args.kwargs['headers']
        self.assertNotIn('X-Api-Key', sent)
        self.assertNotIn('s3cret', str(other_host.call_args))

    def test_redirect_to_private_address_is_refused(self):
        client = self.client()
        first = FakeHttpResponse('https://api.example.com/items', 302, 'http://169.254.169.254/latest/')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'request', return_value=first), \
                mock.patch('requests.request') as other_host:
            with self.assertRaises(http.FetchError):
                client.request('https://api.example.com/items')
        other_host.assert_not_called()


class TargetRuleTests(TestCase):
    """What mappings may write and match on."""

    def test_blocked_models_and_links(self):
        with self.assertRaises(targets.TargetError):
            targets.resolve(get_user_model(), 'is_superuser')
        with self.assertRaises(targets.TargetError):
            targets.resolve(Site, 'tenant')  # a link: off by default
        self.assertEqual(targets.resolve(Site, 'description').kind, 'field')

    def test_api_object_types_exclude_system_apps(self):
        from netbox_ingest.api.serializers import MappingSerializer

        queryset = MappingSerializer().fields['object_type'].queryset
        self.assertFalse(queryset.filter(app_label__in=['users', 'core', 'auth']).exists())

    def test_object_key_paths(self):
        self.assertEqual(matching.object_key_error(Site, 'name'), '')
        self.assertEqual(matching.object_key_error(Site, 'tenant__name'), '')
        self.assertTrue(matching.object_key_error(Site, 'tenant__group__name'))
        self.assertTrue(matching.object_key_error(Site, 'journal_entries__created_by__password'))
        self.assertTrue(matching.object_key_error(Site, 'custom_field_data__missing'))

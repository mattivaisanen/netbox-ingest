"""
The plugin's core rules, end to end against a test database. HTTP is
replaced by canned responses; nothing leaves the machine.
"""
import ipaddress
import os
import uuid
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from core.exceptions import JobFailed
from core.models import Job, ObjectType
from dcim.models import Cable, PowerFeed, Site
from extras.models import CustomField
from users.models import ObjectPermission

from netbox_ingest import (
    IngestConfig,
    engine,
    http,
    jobs,
    jsonpath,
    livetest,
    matching,
    secrets,
    settings,
    targets,
    transforms,
)
from netbox_ingest.choices import AuthTypeChoices, PaginationChoices, RunStatusChoices, TransformChoices, TriggerChoices
from netbox_ingest.choices import ItemStatusChoices as S
from netbox_ingest.models import Mapping, MappingField, Run, Source, WrittenValue


class FakeResponse:
    def __init__(self, url):
        self.url = url
        self.links = {}
        self.status_code = 200


def serve(records):
    """Patches the HTTP client to answer every request with {"items": records}."""
    def request(client, url, params=None, body=None, origin=None):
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

    def test_lost_apply_can_be_applied_again(self):
        """An apply whose job is gone becomes a dry run again; a waiting one is left alone."""
        run = Run.objects.create(source=self.source, status=RunStatusChoices.APPLYING, job_id=uuid.uuid4())
        with mock.patch('netbox_ingest.jobs.is_waiting', return_value=True):
            self.assertEqual(engine.reap_stale_runs(), 0)
        self.assertEqual(engine.reap_stale_runs(), 1)
        run.refresh_from_db()
        self.assertTrue(run.can_apply)

    def add_field(self, target, value_path, **fields):
        return MappingField.objects.create(mapping=self.mapping, target=target, value_path=value_path, **fields)

    def test_decimal_keeps_updating(self):
        """The database returns 61.500000 for the 61.5 that was written."""
        self.add_field('latitude', 'lat')
        for value in (61.5, 61.5, 62.123456789):
            run = self.run_source([{'site': 'alpha', 'lat': value}])
            self.assertFalse(run.items.filter(status__in=(S.EDITED, S.INVALID)).exists())
        self.alpha.refresh_from_db()
        self.assertEqual(str(self.alpha.latitude), '62.123457')

    def test_duplicates_leave_the_rest_written(self):
        """A taken value is reported; the other objects are still written."""
        field = CustomField.objects.create(name='asset', type='text', unique=True)
        field.object_types.set([ObjectType.objects.get_for_model(Site)])
        self.add_field('cf_asset', 'asset')
        self.add_field('slug', 'slug', overwrite_foreign=True)
        records = [{'site': 'alpha', 'slug': 'beta', 'asset': 'A1'}, {'site': 'gamma', 'slug': 'new', 'asset': 'A1'}]

        # The dry run already says so.
        run = self.run_source(records, dry_run=True)
        self.assertEqual(set(run.items.filter(status=S.INVALID).values_list('object_repr', 'target')),
                         {('Alpha', 'slug'), ('Gamma', 'cf_asset')})
        run = self.run_source(records)
        self.assertEqual(run.status, RunStatusChoices.COMPLETED)
        self.assertEqual(set(run.items.filter(status=S.WRITTEN).values_list('object_repr', 'target')),
                         {('Alpha', 'cf_asset'), ('Gamma', 'slug')})
        self.assertFalse(WrittenValue.objects.filter(object_id=self.alpha.pk, target='slug').exists())

    def test_database_refusal_is_reported(self):
        """A rule only the database knows fails one object, not the run."""
        def update(target, queryset, value):
            if queryset.filter(pk=self.alpha.pk).exists():
                raise IntegrityError
            return queryset.update(description=value)

        with mock.patch.object(targets.ModelFieldTarget, 'update', update):
            run = self.run_source([{'site': 'alpha', 'state': 1}, {'site': 'gamma', 'state': 1}])
        self.assertEqual(self.statuses(run), {
            ('Alpha', S.INVALID), ('Beta', S.NO_DATA), ('Gamma', S.WRITTEN),
        })

    def test_permission_constraints(self):
        """Running is limited to the allowed sources, a report to the viewable objects."""
        user = get_user_model().objects.create_user(username='reader')
        for model, actions, constraints in (
            (Source, ['view', 'run'], {'name': 'another'}), (Run, ['view'], None),
            (Site, ['view', 'change'], {'name': 'Alpha'}),
        ):
            permission = ObjectPermission.objects.create(name=str(model), actions=actions, constraints=constraints)
            permission.object_types.set([ObjectType.objects.get_for_model(model)])
            permission.users.add(user)
        self.assertFalse(engine.may_run(user, self.source))
        self.assertEqual(self.run_source([], user=user).status, RunStatusChoices.SKIPPED)

        run = self.run_source([{'site': 'alpha', 'state': 1}, {'site': 'gamma', 'state': 1}])
        self.assertEqual({item.object_repr for item in run.visible_items(user)}, {'Alpha'})
        self.client.force_login(user)
        page = self.client.get(run.get_absolute_url())
        self.assertContains(page, 'Alpha')
        self.assertNotContains(page, 'Gamma')

    def test_failed_schedule_fails_its_job(self):
        """NetBox notifies the owner only of a failed job that has a user."""
        Source.objects.filter(pk=self.source.pk).update(interval=60)
        job = Job(name='x', job_id=uuid.uuid4(), interval=60)
        error = http.FetchError('HTTP 401', status=401)
        with mock.patch('netbox_ingest.http.Client.request', side_effect=error), self.assertRaises(JobFailed):
            jobs.IngestJob(job).run(source_id=self.source.pk)
        self.assertEqual((job.user, job.error), (self.admin, 'HTTP 401'))

    def test_new_host_needs_the_secret_again(self):
        self.source.secret_ciphertext = secrets.encrypt('s3cret')
        self.source.save()
        self.source.url = 'https://api.invalid/other'
        self.source.clean()
        self.source.url = 'https://elsewhere.invalid/sites'
        with self.assertRaises(ValidationError):
            self.source.clean()
        self.source.secret_ciphertext = secrets.encrypt('s3cret')
        self.source.clean()

    def test_bad_paths_and_replacements_are_refused(self):
        self.source.records_path = 'a[x'
        with self.assertRaises(ValidationError):
            self.source.clean()
        field = MappingField(mapping=self.mapping, target='facility', value_path='a', expression='(up)|down',
                             transform=TransformChoices.REGEX, replacement=r'\3')
        with self.assertRaises(ValidationError):
            field.clean()
        # A group that took no part in the match gives no value, not an empty one.
        field.replacement = ''
        self.assertIs(transforms.apply(field, 'down'), transforms.SKIP)
        self.assertEqual(transforms.apply(field, 'up'), 'up')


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
        def request(client, url, params=None, body=None, origin=None):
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


class SetupFlowTests(TestCase):
    """From a new source to its fields with the forms' main buttons."""

    def test_source_to_field(self):
        self.client.force_login(get_user_model().objects.create(username='admin', is_superuser=True))
        add = 'plugins:netbox_ingest:{}_add'
        response = self.client.post(reverse(add.format('source')), {
            'name': 'assets', 'url': 'https://api.invalid/sites', 'fetch_mode': 'bulk', 'method': 'GET',
            'format': 'json', 'auth_type': 'none', 'pagination': 'none', '_next': '1',
        })
        source = Source.objects.get()
        self.assertRedirects(response, f"{reverse(add.format('mapping'))}?source={source.pk}")

        response = self.client.post(reverse(add.format('mapping')), {
            'source': source.pk, 'name': 'sites', 'object_type': ContentType.objects.get_for_model(Site).pk,
            'weight': 100, 'object_key_field': 'name', 'record_key_path': 'site', '_next': '1',
        })
        mapping = Mapping.objects.get()
        field_url = f"{reverse(add.format('mappingfield'))}?mapping={mapping.pk}"
        self.assertRedirects(response, field_url)

        # The NetBox field is a list; a field that can't be written is still explained.
        choices = dict(self.client.get(field_url).context['form'].fields['target'].choices)
        self.assertIn('description', choices)
        self.assertNotIn('tenant', choices)
        data = {'mapping': mapping.pk, 'value_path': 'x', 'transform': 'none', '_addanother': '1'}
        response = self.client.post(field_url, {**data, 'target': 'tenant'})
        self.assertContains(response, 'links to another object')
        self.assertRedirects(self.client.post(field_url, {**data, 'target': 'description'}), field_url)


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

    def api_client(self, **fields):
        source = Source(name='redirect', url='https://api.example.com/items',
                        **{'auth_type': AuthTypeChoices.HEADER, 'auth_name': 'X-Api-Key', **fields})
        client = http.Client(source, secret='s3cret')
        client.max_retries = 0
        return client

    def public(self, host, port):
        try:
            return [ipaddress.ip_address(host)]
        except ValueError:
            return [ipaddress.ip_address('93.184.216.34')]

    def test_cross_host_redirect_drops_credentials(self):
        client = self.api_client()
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
        client = self.api_client()
        first = FakeHttpResponse('https://api.example.com/items', 302, 'http://169.254.169.254/latest/')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'request', return_value=first), \
                mock.patch('requests.request') as other_host:
            with self.assertRaises(http.FetchError):
                client.request('https://api.example.com/items')
        other_host.assert_not_called()

    def test_next_page_on_another_host_gets_no_credentials(self):
        client = self.api_client(pagination=PaginationChoices.NEXT_URL, next_path='next')
        first = FakeHttpResponse('https://api.example.com/items',
                                 body=b'{"items": [1], "next": "https://cdn.example.net/page2"}')
        second = FakeHttpResponse('https://cdn.example.net/page2', body=b'{"items": [2]}')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'request', return_value=first) as same_host, \
                mock.patch('requests.request', return_value=second) as other_host:
            self.assertEqual(client.fetch_all('https://api.example.com/items', 'items'), [1, 2])
        self.assertEqual(same_host.call_count, 1)
        self.assertNotIn('s3cret', str(other_host.call_args))

    def test_connection_error_hides_the_secret(self):
        client = self.api_client(auth_type=AuthTypeChoices.QUERY, auth_name='api_key')
        client.secret = 's3cret/+'
        error = requests.ConnectionError('Max retries exceeded with url: /items?api_key=s3cret%2F%2B')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'request', side_effect=error):
            with self.assertRaises(http.FetchError) as caught:
                client.request('https://api.example.com/items')
        self.assertNotIn('s3cret', str(caught.exception))
        self.assertIn('api_key=***', str(caught.exception))

    def test_unreachable_token_url_and_deadline(self):
        client = self.api_client(auth_type=AuthTypeChoices.OAUTH2, token_url='https://login.example.com/')
        with mock.patch.object(http.Client, 'resolve', staticmethod(self.public)), \
                mock.patch.object(client.session, 'post', side_effect=requests.ConnectionError('down')):
            with self.assertRaises(http.FetchError) as caught:
                client.request('https://api.example.com/items')
            self.assertTrue(caught.exception.token)
            client.token, client.max_seconds, client.deadline = 'token', 30, 0
            with self.assertRaisesMessage(http.FetchError, '30 seconds'):
                client.request('https://api.example.com/items')


class SettingsTests(SimpleTestCase):
    def test_wrong_values_are_replaced_safely(self):
        wrong = {'retention_days': '30', 'allowed_hosts': '*.example.com', 'max_pages': 0}
        with self.settings(PLUGINS_CONFIG={'netbox_ingest': {**IngestConfig.default_settings, **wrong}}):
            self.assertEqual(len(settings.check_settings(None)), 3)
            self.assertEqual(settings.get_setting('retention_days'), 0)  # keeps everything
            self.assertEqual(settings.get_setting('allowed_hosts'), ['*.example.com'])
            self.assertEqual(settings.get_setting('max_pages'), 500)
        self.assertEqual(settings.check_settings(None), [])


class TargetRuleTests(TestCase):
    """What mappings may write and match on."""

    def test_blocked_models_and_links(self):
        with self.assertRaises(targets.TargetError):
            targets.resolve(get_user_model(), 'is_superuser')
        with self.assertRaises(targets.TargetError):
            targets.resolve(Site, 'tenant')  # a link: off by default
        for model, name in ((Cable, 'length'), (Cable, 'length_unit'), (PowerFeed, 'voltage')):
            with self.assertRaises(targets.TargetError):
                targets.resolve(model, name)  # NetBox calculates other values from these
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

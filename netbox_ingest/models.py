"""
The plugin's own records.

None of these models use NetBox's change logging, tags, journal, bookmarks
or jobs-by-object features, on purpose: each of those stores rows in NetBox's
own tables that point at the plugin's models, and those rows would break
NetBox pages once the plugin is removed. Everything the plugin needs to
remember lives in its own tables, so uninstalling never needs a cleanup.

- Source: one API endpoint, its authentication, paging and schedule.
- Mapping: which NetBox objects (one model) a source's records belong to.
- MappingField: which value goes into which field of those objects.
- WrittenValue: the last value the plugin wrote into a field of an object.
  The plugin only ever overwrites values it can find here unchanged.
- Run / RunItem: one execution of a source and its report.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from netbox.models import BaseModel
from utilities.querysets import RestrictedQuerySet

from .choices import (
    AuthTypeChoices,
    FetchModeChoices,
    HttpMethodChoices,
    ItemStatusChoices,
    PaginationChoices,
    RunStatusChoices,
    TransformChoices,
    TriggerChoices,
)


def _request_user():
    """The signed-in user of the web or API request being handled, or None."""
    try:
        from netbox.context import current_request
    except ImportError:
        return None
    request = current_request.get()
    user = getattr(request, 'user', None)
    return user if user is not None and user.is_authenticated else None


def claim_source(source_id):
    """
    Makes the current request's user the owner of a source. Called whenever a
    source, mapping or field is saved: whoever last changed what a source
    writes is the one whose permissions its scheduled runs use, so editing
    someone else's source never borrows their rights.
    """
    user = _request_user()
    if user is not None and source_id:
        Source.objects.filter(pk=source_id).exclude(owner=user).update(owner=user)


def _path_errors(instance, *names):
    """{field name: message} for the JSON paths among names that can't be read."""
    from . import jsonpath

    messages = {name: jsonpath.error(getattr(instance, name)) for name in names}
    return {name: message for name, message in messages.items() if message}


class TimestampedModel(BaseModel):
    created = models.DateTimeField(verbose_name=_('created'), auto_now_add=True)
    last_updated = models.DateTimeField(verbose_name=_('last updated'), auto_now=True)

    class Meta:
        abstract = True


class Source(TimestampedModel):
    """One API endpoint and how to call it."""
    name = models.CharField(verbose_name=_('name'), max_length=100, unique=True)
    description = models.CharField(verbose_name=_('description'), max_length=200, blank=True)
    enabled = models.BooleanField(verbose_name=_('enabled'), default=True)

    # Request
    fetch_mode = models.CharField(
        verbose_name=_('fetch mode'), max_length=20, choices=FetchModeChoices, default=FetchModeChoices.BULK,
    )
    url = models.CharField(
        verbose_name=_('URL'), max_length=2000,
        help_text=_('For the fetch mode "Per object", you can use the placeholders {key}, {lookup} and {pk}. '
                    'For example, https://api/items/{key}.'),
    )
    method = models.CharField(
        verbose_name=_('method'), max_length=10, choices=HttpMethodChoices, default=HttpMethodChoices.GET,
    )
    body = models.TextField(
        verbose_name=_('request body'), blank=True,
        help_text=_('For POST requests only. The body is sent as JSON and can use the same placeholders as '
                    'the URL.'),
    )
    headers = models.JSONField(
        verbose_name=_('headers'), default=dict, blank=True,
        help_text=_('Additional request headers as a JSON object. Enter secrets in the authentication '
                    'fields, not here.'),
    )
    #: Response parser, see parsers.py. Only "json" for now.
    format = models.CharField(verbose_name=_('format'), max_length=20, default='json')
    records_path = models.CharField(
        verbose_name=_('records path'), max_length=500, blank=True,
        help_text=_('The location of the records in the response, for example data.items. Leave blank if the '
                    'response itself is the list of records.'),
    )
    verify_tls = models.BooleanField(verbose_name=_('verify TLS certificate'), default=True)
    timeout = models.PositiveIntegerField(
        verbose_name=_('timeout'), null=True, blank=True, validators=[MinValueValidator(1)],
        help_text=_('Timeout for each request in seconds. Leave blank to use the limit set by the '
                    'administrator.'),
    )

    # Authentication. The secret is stored encrypted, or read from an
    # environment variable of the NetBox worker; it is never shown again.
    auth_type = models.CharField(
        verbose_name=_('authentication'), max_length=20, choices=AuthTypeChoices, default=AuthTypeChoices.NONE,
    )
    auth_username = models.CharField(
        verbose_name=_('username / client ID'), max_length=200, blank=True,
    )
    auth_name = models.CharField(
        verbose_name=_('header or parameter name'), max_length=100, blank=True,
        help_text=_('For API keys only, for example X-API-Key or api_key.'),
    )
    token_url = models.CharField(verbose_name=_('token URL'), max_length=2000, blank=True)
    oauth_scope = models.CharField(verbose_name=_('scope'), max_length=500, blank=True)
    secret_ciphertext = models.TextField(blank=True, editable=False)
    secret_env = models.CharField(
        verbose_name=_('secret from environment variable'), max_length=100, blank=True,
        help_text=_('The name of an environment variable that contains the secret. The name must start with '
                    'the prefix set by the administrator (INGEST_ by default). This is used instead of a '
                    'stored secret.'),
    )

    # Pagination
    pagination = models.CharField(
        verbose_name=_('pagination'), max_length=20, choices=PaginationChoices, default=PaginationChoices.NONE,
    )
    page_size = models.PositiveIntegerField(verbose_name=_('page size'), null=True, blank=True)
    next_path = models.CharField(
        verbose_name=_('next URL path'), max_length=500, blank=True,
        help_text=_('The location of the next page URL in the response, for example links.next.'),
    )
    page_param = models.CharField(
        verbose_name=_('page / offset parameter'), max_length=100, blank=True,
        help_text=_('The query parameter for the page number or offset.'),
    )
    size_param = models.CharField(
        verbose_name=_('page size / limit parameter'), max_length=100, blank=True,
    )

    # Chained lookup: fetch a list first to translate an object's key into the
    # API's own ID, then use it as {lookup} in a per-object URL.
    lookup_url = models.CharField(verbose_name=_('lookup URL'), max_length=2000, blank=True)
    lookup_records_path = models.CharField(verbose_name=_('lookup records path'), max_length=500, blank=True)
    lookup_key_path = models.CharField(
        verbose_name=_('lookup key path'), max_length=500, blank=True,
        help_text=_('The location of the object key in each lookup record, for example name.'),
    )
    lookup_value_path = models.CharField(
        verbose_name=_('lookup value path'), max_length=500, blank=True,
        help_text=_('The location of the value to use as {lookup} in each lookup record, for example id.'),
    )

    # Limits, capped by the administrator's settings
    requests_per_second = models.FloatField(
        verbose_name=_('requests per second'), null=True, blank=True, validators=[MinValueValidator(0.01)],
    )
    concurrency = models.PositiveSmallIntegerField(
        verbose_name=_('parallel requests'), null=True, blank=True, validators=[MinValueValidator(1)],
    )
    interval = models.PositiveIntegerField(
        verbose_name=_('run every (minutes)'), null=True, blank=True,
        help_text=_('Leave blank to run the source only manually. Scheduled runs write values immediately, '
                    'without a dry run.'),
    )
    #: The person whose permissions scheduled runs write with: whoever last
    #: changed the source, one of its mappings or fields. Set automatically.
    owner = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name=_('owner'),
    )

    class Meta:
        ordering = ('name',)
        verbose_name = _('source')
        verbose_name_plural = _('sources')
        permissions = (
            ('run_source', 'Can run sources'),
        )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_ingest:source', args=[self.pk])

    def save(self, *args, **kwargs):
        user = _request_user()
        if user is not None:
            self.owner = user
        super().save(*args, **kwargs)

    @property
    def has_secret(self):
        return bool(self.secret_ciphertext or self.secret_env)

    @property
    def last_run(self):
        return self.runs.order_by('-created').first()

    def _origins(self):
        """Every (scheme, host, port) this source calls."""
        from .http import origin_of

        return {origin_of(url) for url in (self.url, self.token_url, self.lookup_url) if url}

    def _keeps_secret_for_new_host(self):
        """
        True when a stored secret would be used with a host it was not
        entered for. Whoever changes the host must know the secret.
        """
        if not self.pk or not self.secret_ciphertext:
            return False
        saved = Source.objects.filter(pk=self.pk).first()
        return saved is not None and saved.secret_ciphertext == self.secret_ciphertext \
            and not self._origins() <= saved._origins()

    def clean(self):
        super().clean()
        from .settings import get_setting

        errors = {}
        if self._keeps_secret_for_new_host():
            errors['secret'] = _('The URL, token URL or lookup URL uses a new host. Enter the secret again, '
                                 'or delete it.')
        if self.interval is not None and self.interval < (get_setting('min_interval') or 1):
            errors['interval'] = _('The minimum interval set by the administrator is {n} minutes.').format(
                n=get_setting('min_interval'))
        if self.auth_type in (AuthTypeChoices.HEADER, AuthTypeChoices.QUERY) and not self.auth_name:
            errors['auth_name'] = _('Enter the name of the header or query parameter for the API key.')
        if self.auth_type == AuthTypeChoices.OAUTH2 and not (self.token_url and self.auth_username):
            errors['token_url'] = _('OAuth2 requires the token URL and the client ID.')
        if self.pagination == PaginationChoices.NEXT_URL and not self.next_path:
            errors['next_path'] = _('Enter the location of the next page URL.')
        if self.pagination in (PaginationChoices.PAGE, PaginationChoices.OFFSET) and not self.page_param:
            errors['page_param'] = _('Enter the name of the page or offset parameter.')
        if self.pagination == PaginationChoices.OFFSET and not self.page_size:
            errors['page_size'] = _('Offset pagination requires a page size.')
        if self.lookup_url and not (self.lookup_key_path and self.lookup_value_path):
            errors['lookup_key_path'] = _('A lookup requires both the key path and the value path.')
        errors.update(_path_errors(self, 'records_path', 'next_path', 'lookup_records_path', 'lookup_key_path',
                                   'lookup_value_path'))
        if not isinstance(self.headers, dict):
            errors['headers'] = _('Headers must be a JSON object.')
        from .secrets import env_name_error

        message = env_name_error(self.secret_env)
        if message:
            errors['secret_env'] = message
        if errors:
            raise ValidationError(errors)


class Mapping(TimestampedModel):
    """Which NetBox objects (all of one model) a source's records belong to."""
    source = models.ForeignKey(to=Source, on_delete=models.CASCADE, related_name='mappings',
                               verbose_name=_('source'))
    name = models.CharField(verbose_name=_('name'), max_length=100)
    description = models.CharField(verbose_name=_('description'), max_length=200, blank=True)
    enabled = models.BooleanField(verbose_name=_('enabled'), default=True)
    weight = models.PositiveSmallIntegerField(verbose_name=_('weight'), default=100,
                                              help_text=_('Mappings with a lower weight run first.'))
    object_type = models.ForeignKey(
        to='contenttypes.ContentType', on_delete=models.PROTECT, related_name='+',
        verbose_name=_('object type'),
    )
    object_filter = models.JSONField(
        verbose_name=_('object filter'), default=dict, blank=True,
        help_text=_('Use only objects that match these NetBox filters, entered as JSON. For example, '
                    '{"status": "active"}.'),
    )
    # Matching: the record's key and the object's key must be equal.
    record_key_path = models.CharField(
        verbose_name=_('record key path'), max_length=500, blank=True,
        help_text=_('The location of the key in the record, for example host.name. For the fetch mode "Per '
                    'object", this is needed only when a response contains several records.'),
    )
    record_key_regex = models.CharField(
        verbose_name=_('record key regex'), max_length=500, blank=True,
        help_text=_('Optional. The first group, or the whole match if there is no group, is used as the key. '
                    'This also applies to the keys of a lookup.'),
    )
    object_key_field = models.CharField(
        verbose_name=_('object key field'), max_length=200, default='name',
        help_text=_('The NetBox field that contains the key of the object, for example name, serial, '
                    'custom_field_data__asset_id or primary_ip4__address.'),
    )
    object_key_regex = models.CharField(
        verbose_name=_('object key regex'), max_length=500, blank=True,
        help_text=_('Optional. The first group, or the whole match if there is no group, is used as the key.'),
    )
    ignore_case = models.BooleanField(verbose_name=_('ignore uppercase and lowercase'), default=True)

    class Meta:
        ordering = ('source', 'weight', 'name')
        verbose_name = _('mapping')
        verbose_name_plural = _('mappings')
        constraints = (
            models.UniqueConstraint(fields=('source', 'name'), name='netbox_ingest_unique_mapping_name'),
        )

    def __str__(self):
        return f'{self.source} / {self.name}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_ingest:mapping', args=[self.pk])

    @property
    def model(self):
        return self.object_type.model_class()

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        claim_source(self.source_id)

    def clean(self):
        super().clean()
        from . import matching, targets

        errors = _path_errors(self, 'record_key_path')
        if self.object_type_id:
            message = targets.model_error(self.model)
            if message:
                errors['object_type'] = message
        for field in ('record_key_regex', 'object_key_regex'):
            message = matching.regex_error(getattr(self, field))
            if message:
                errors[field] = message
        if not isinstance(self.object_filter, dict):
            errors['object_filter'] = _('The filter must be a JSON object.')
        if self.source_id and self.source.fetch_mode == FetchModeChoices.BULK and not self.record_key_path:
            errors['record_key_path'] = _('This key is required when the source gets all records at once.')
        if not errors and self.object_type_id:
            message = matching.object_key_error(self.model, self.object_key_field) \
                or matching.filter_error(self.model, self.object_filter)
            if message:
                errors['object_key_field' if 'field' in message.lower() else 'object_filter'] = message
        if errors:
            raise ValidationError(errors)


class MappingField(TimestampedModel):
    """One value of a record going into one field of the mapped objects."""
    mapping = models.ForeignKey(to=Mapping, on_delete=models.CASCADE, related_name='fields',
                                verbose_name=_('mapping'))
    target = models.CharField(
        verbose_name=_('NetBox field'), max_length=100,
        help_text=_('A field of the model (for example, description or status), or a custom field in the '
                    'format cf_<name>.'),
    )
    value_path = models.CharField(
        verbose_name=_('value path'), max_length=500,
        help_text=_('The location of the value in the record, for example state or checks[0].result.'),
    )
    transform = models.CharField(
        verbose_name=_('transform'), max_length=20, choices=TransformChoices, default=TransformChoices.NONE,
    )
    expression = models.TextField(
        verbose_name=_('expression'), blank=True,
        help_text=_('For a regular expression, enter the pattern. For Jinja2, enter the template. The '
                    'template can use value, record and key.'),
    )
    replacement = models.CharField(
        verbose_name=_('replacement'), max_length=500, blank=True,
        help_text=_('For regular expressions only, for example \\1. Leave blank to use the first group, or '
                    'the whole match if there is no group.'),
    )
    table = models.JSONField(
        verbose_name=_('lookup table'), default=dict, blank=True,
        help_text=_('For lookup tables only. Use the format {"API value": "NetBox value"}. Values that are '
                    'not in the table are not changed, unless the table has a "*" entry.'),
    )
    overwrite_foreign = models.BooleanField(
        verbose_name=_('overwrite values from other sources'), default=False,
        help_text=_('When off, the plugin fills only empty fields and updates only the values that it wrote. '
                    'When on, it also replaces values from users and other tools. Check a dry run first.'),
    )
    enabled = models.BooleanField(verbose_name=_('enabled'), default=True)

    class Meta:
        ordering = ('mapping', 'target')
        verbose_name = _('field')
        verbose_name_plural = _('fields')
        constraints = (
            models.UniqueConstraint(fields=('mapping', 'target'), name='netbox_ingest_unique_field_target'),
        )

    def __str__(self):
        return f'{self.mapping.name}: {self.target}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_ingest:mappingfield', args=[self.pk])

    def clean(self):
        super().clean()
        from . import targets, transforms

        errors = _path_errors(self, 'value_path')
        if self.mapping_id and self.mapping.model is not None:
            try:
                targets.resolve(self.mapping.model, self.target)
            except targets.TargetError as exc:
                errors['target'] = str(exc)
        message = transforms.config_error(self)
        if message:
            errors['expression' if self.transform != TransformChoices.LOOKUP else 'table'] = message
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.mapping_id:
            claim_source(self.mapping.source_id)

    @property
    def is_custom_field(self):
        return self.target.startswith('cf_')


class WrittenValue(models.Model):
    """
    The value the plugin last wrote into one field of one object. A value
    only counts as the plugin's while the field still holds exactly this.
    """
    object_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, related_name='+')
    object_id = models.PositiveBigIntegerField()
    object = GenericForeignKey('object_type', 'object_id')
    target = models.CharField(max_length=100)
    value = models.JSONField(null=True, blank=True)
    mapping = models.ForeignKey(to=Mapping, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    run = models.ForeignKey(to='Run', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('written value')
        verbose_name_plural = _('written values')
        constraints = (
            models.UniqueConstraint(fields=('object_type', 'object_id', 'target'),
                                    name='netbox_ingest_unique_written_value'),
        )

    def __str__(self):
        return f'{self.object_type_id}:{self.object_id}.{self.target}'


class Run(BaseModel):
    """One execution of a source: what was fetched, compared and written."""
    source = models.ForeignKey(to=Source, on_delete=models.CASCADE, related_name='runs', verbose_name=_('source'))
    dry_run = models.BooleanField(verbose_name=_('dry run'), default=False)
    trigger = models.CharField(verbose_name=_('trigger'), max_length=20, choices=TriggerChoices,
                               default=TriggerChoices.MANUAL)
    status = models.CharField(verbose_name=_('status'), max_length=20, choices=RunStatusChoices,
                              default=RunStatusChoices.QUEUED)
    user = models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='+', verbose_name=_('user'))
    created = models.DateTimeField(verbose_name=_('created'), auto_now_add=True)
    started = models.DateTimeField(verbose_name=_('started'), null=True, blank=True)
    finished = models.DateTimeField(verbose_name=_('finished'), null=True, blank=True)
    applied = models.DateTimeField(verbose_name=_('applied'), null=True, blank=True)
    applied_by = models.ForeignKey(to=settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name=_('applied by'))
    #: Item counts by status, plus "unchanged".
    counts = models.JSONField(verbose_name=_('counts'), default=dict, blank=True)
    #: requests, bytes, pages, records, seconds.
    stats = models.JSONField(verbose_name=_('statistics'), default=dict, blank=True)
    #: [{"level": "info|warning|error", "message": "..."}]
    log = models.JSONField(verbose_name=_('log'), default=list, blank=True)
    error = models.TextField(verbose_name=_('error'), blank=True)
    #: Approximate storage used by the run and its report, for retention.
    size = models.PositiveBigIntegerField(verbose_name=_('size'), default=0)
    #: NetBox job running this, for the link to its log.
    job_id = models.UUIDField(null=True, blank=True)

    class Meta:
        ordering = ('-created',)
        verbose_name = _('run')
        verbose_name_plural = _('runs')
        indexes = (
            models.Index(fields=('source', 'status')),
        )

    def __str__(self):
        return f'{self.source.name} #{self.pk}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_ingest:run', args=[self.pk])

    def get_status_color(self):
        return RunStatusChoices.colors.get(self.status)

    @property
    def can_apply(self):
        return self.status == RunStatusChoices.DRY_RUN and self.applied is None

    def visible_items(self, user):
        """
        The report rows user may read: rows about objects they may view, and
        records that matched no object. Left out as whole rows, so searching
        and sorting the report reveals nothing about the others. Rows of
        deleted objects need an unconstrained view permission.
        """
        if user.is_superuser:
            return self.items.all()
        allowed = models.Q(object_type=None)
        type_ids = self.items.exclude(object_type=None).order_by().values_list('object_type', flat=True).distinct()
        for object_type in ContentType.objects.filter(pk__in=list(type_ids)):
            model = object_type.model_class()
            if model is None or not hasattr(model.objects, 'restrict'):
                continue
            everything = model.objects.all()
            viewable = everything.restrict(user, 'view')
            # restrict() returns the same queryset when nothing limits the user.
            if viewable is everything:
                allowed |= models.Q(object_type=object_type)
            else:
                allowed |= models.Q(object_type=object_type, object_id__in=viewable.values('pk'))
        return self.items.filter(allowed)

    @property
    def duration(self):
        if self.started and self.finished:
            return self.finished - self.started
        return None


class RunItem(models.Model):
    """One line of a run's report: a field of an object, or a record."""
    run = models.ForeignKey(to=Run, on_delete=models.CASCADE, related_name='items')
    mapping = models.ForeignKey(to=Mapping, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    object_type = models.ForeignKey(to='contenttypes.ContentType', on_delete=models.CASCADE, null=True,
                                    blank=True, related_name='+')
    object_id = models.PositiveBigIntegerField(null=True, blank=True)
    object = GenericForeignKey('object_type', 'object_id')
    #: str(object) when the run happened; also for objects deleted since.
    object_repr = models.CharField(max_length=200, blank=True)
    #: The matching key (object's or record's).
    key = models.CharField(max_length=300, blank=True)
    target = models.CharField(max_length=100, blank=True)
    old = models.JSONField(null=True, blank=True)
    new = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=ItemStatusChoices)
    message = models.CharField(max_length=500, blank=True)

    objects = RestrictedQuerySet.as_manager()

    class Meta:
        ordering = ('run', 'pk')
        verbose_name = _('report row')
        verbose_name_plural = _('report rows')
        indexes = (
            models.Index(fields=('run', 'status')),
        )

    def __str__(self):
        return f'{self.object_repr or self.key} {self.target}'.strip()

    def get_status_color(self):
        return ItemStatusChoices.colors.get(self.status)

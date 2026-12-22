from django.utils.translation import gettext_lazy as _

from utilities.choices import ChoiceSet


class AuthTypeChoices(ChoiceSet):
    NONE = 'none'
    BASIC = 'basic'
    BEARER = 'bearer'
    HEADER = 'header'
    QUERY = 'query'
    OAUTH2 = 'oauth2'

    CHOICES = (
        (NONE, _('None')),
        (BASIC, _('HTTP Basic')),
        (BEARER, _('Bearer token')),
        (HEADER, _('API key in a header')),
        (QUERY, _('API key in the query string')),
        (OAUTH2, _('OAuth2 client credentials')),
    )


class FetchModeChoices(ChoiceSet):
    BULK = 'bulk'
    PER_OBJECT = 'per-object'

    CHOICES = (
        (BULK, _('All records: get all records once, then match them')),
        (PER_OBJECT, _('Per object: send one request for each NetBox object')),
    )


class PaginationChoices(ChoiceSet):
    NONE = 'none'
    NEXT_URL = 'next-url'
    LINK_HEADER = 'link-header'
    PAGE = 'page'
    OFFSET = 'offset'

    CHOICES = (
        (NONE, _('None')),
        (NEXT_URL, _('Next URL in the response body')),
        (LINK_HEADER, _('Link header (rel="next")')),
        (PAGE, _('Page number')),
        (OFFSET, _('Offset and limit')),
    )


class HttpMethodChoices(ChoiceSet):
    GET = 'GET'
    POST = 'POST'

    CHOICES = ((GET, 'GET'), (POST, 'POST'))


class TransformChoices(ChoiceSet):
    NONE = 'none'
    REGEX = 'regex'
    LOOKUP = 'lookup'
    JINJA = 'jinja'

    CHOICES = (
        (NONE, _('None')),
        (REGEX, _('Regular expression')),
        (LOOKUP, _('Lookup table')),
        (JINJA, _('Jinja2 template')),
    )


class TriggerChoices(ChoiceSet):
    MANUAL = 'manual'
    SCHEDULE = 'schedule'
    API = 'api'

    CHOICES = (
        (MANUAL, _('Manual')),
        (SCHEDULE, _('Schedule')),
        (API, _('REST API')),
    )


class RunStatusChoices(ChoiceSet):
    QUEUED = 'queued'
    RUNNING = 'running'
    DRY_RUN = 'dry-run'
    APPLYING = 'applying'
    COMPLETED = 'completed'
    FAILED = 'failed'
    SKIPPED = 'skipped'

    CHOICES = (
        (QUEUED, _('Queued'), 'gray'),
        (RUNNING, _('Running'), 'blue'),
        (DRY_RUN, _('Dry run'), 'cyan'),
        (APPLYING, _('Applying'), 'blue'),
        (COMPLETED, _('Completed'), 'green'),
        (FAILED, _('Failed'), 'red'),
        (SKIPPED, _('Skipped'), 'gray'),
    )

    #: A job is working on the run.
    ACTIVE = (QUEUED, RUNNING, APPLYING)


class ItemStatusChoices(ChoiceSet):
    """What happened to one field of one object (or to one record) in a run."""
    PLANNED = 'planned'
    WRITTEN = 'written'
    EDITED = 'edited'
    FOREIGN = 'foreign'
    STALE = 'stale'
    INVALID = 'invalid'
    NO_VALUE = 'no-value'
    NO_DATA = 'no-data'
    UNMATCHED = 'unmatched'
    AMBIGUOUS = 'ambiguous'
    FAILED = 'failed'

    CHOICES = (
        (PLANNED, _('To be written'), 'cyan'),
        (WRITTEN, _('Written'), 'green'),
        (EDITED, _('Skipped: edited in NetBox'), 'gray'),
        (FOREIGN, _('Skipped: not written by this plugin'), 'gray'),
        (STALE, _('Skipped: changed after the dry run'), 'gray'),
        (INVALID, _('Invalid value'), 'red'),
        (NO_VALUE, _('No value in the record'), 'gray'),
        (NO_DATA, _('No record for this object'), 'gray'),
        (UNMATCHED, _('No object for this record'), 'gray'),
        (AMBIGUOUS, _('More than one match'), 'purple'),
        (FAILED, _('Request failed'), 'red'),
    )

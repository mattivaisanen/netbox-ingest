"""
Pull data from JSON APIs into NetBox.

A source describes one API endpoint (URL, authentication, pagination). A
mapping matches the source's records to NetBox objects of one model, and its
fields say which value goes into which NetBox field. A run fetches, matches,
compares and writes, and keeps a report. See DEVELOPER.md.
"""
from netbox.plugins import PluginConfig


class IngestConfig(PluginConfig):
    name = 'netbox_ingest'
    verbose_name = 'Ingest'
    description = (
        'Copy data from JSON APIs into NetBox fields. You can match and transform the data, and test it with '
        'a dry run.'
    )
    version = '0.2.0'
    author = 'Matti'
    base_url = 'ingest'
    # Only claim what CI tests (.github/workflows/test.yml).
    min_version = '4.7.0'

    # Limits an administrator sets in configuration.py. Sources can choose
    # lower values, never higher ones. See docs/configuration.md.
    default_settings = {
        # Requests per second to one source, and parallel requests per run.
        'max_requests_per_second': 5,
        'max_concurrency': 4,
        # Runs of different sources at the same time (one per source always).
        'max_concurrent_runs': 2,
        # Seconds one job may take, before NetBox's worker stops it.
        'job_timeout': 3600,
        # Shortest schedule interval a source may use, in minutes.
        'min_interval': 5,
        # Per request: timeout in seconds, retries on 429/5xx, response size in MB.
        'request_timeout': 30,
        'max_retries': 2,
        'max_response_mb': 20,
        # Pages followed per fetch before the run stops paging.
        'max_pages': 500,
        # Hosts sources may call: name patterns ("*.example.net") or IP
        # networks ("10.20.0.0/16"). Empty: any public host. Private,
        # loopback and link-local addresses are only called when an entry
        # here matches them. See docs/configuration.md.
        'allowed_hosts': [],
        # Redirects followed per request, each checked against allowed_hosts.
        'max_redirects': 5,
        # Environment variables a source may read its secret from must start
        # with this. '' allows any variable, the worker's own secrets included.
        'secret_env_prefix': 'INGEST_',
        # Off: mappings cannot write foreign keys (site, rack, primary_ip4, ...),
        # because a bulk write skips the checks and cached fields save() keeps.
        'allow_foreign_keys': False,
        # Run history: total size kept and maximum age. The newest run of each
        # source is always kept.
        'retention_mb': 100,
        'retention_days': 90,
        # Report rows stored per run. Counts stay exact beyond this.
        'max_report_rows': 20000,
    }

    menu = 'navigation.menu'

    def ready(self):
        super().ready()
        # Importing these runs no database queries: signals keeps schedules in
        # step with sources, settings registers the check of PLUGINS_CONFIG.
        from . import settings, signals  # noqa: F401


config = IngestConfig

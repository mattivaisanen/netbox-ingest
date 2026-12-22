"""
Plugin settings: PLUGINS_CONFIG['netbox_ingest'], with defaults from
IngestConfig.default_settings.

A wrong value gives a warning in manage.py commands and is replaced by a
safe one (safe_value), because Django runs no checks under a web server.
"""
from django.core.checks import Warning, register

from netbox.plugins.utils import get_plugin_config

PLUGIN = 'netbox_ingest'

#: Smallest value of each whole number setting.
MINIMUM = {
    'max_concurrency': 1, 'max_concurrent_runs': 1, 'job_timeout': 1, 'min_interval': 1, 'request_timeout': 1,
    'max_retries': 0, 'max_response_mb': 1, 'max_pages': 1, 'max_redirects': 0, 'retention_mb': 0,
    'retention_days': 0, 'max_report_rows': 0,
}


def _is_number(value, kinds=(int, float)):
    return isinstance(value, kinds) and not isinstance(value, bool)


def problem(key, value):
    """What is wrong with the value of a setting, or ''."""
    if key in MINIMUM and not (_is_number(value, int) and value >= MINIMUM[key]):
        return f'must be a whole number, {MINIMUM[key]} or more'
    if key == 'max_requests_per_second' and not (_is_number(value) and value > 0):
        return 'must be a number above 0'
    if key == 'allowed_hosts' and not (
            isinstance(value, (list, tuple)) and all(isinstance(host, str) for host in value)):
        return 'must be a list of host names and networks'
    if key == 'secret_env_prefix' and not isinstance(value, str):
        return 'must be text'
    if key == 'allow_foreign_keys' and not isinstance(value, bool):
        return 'must be True or False'
    return ''


def safe_value(key, value):
    """What to use instead of a wrong value. Never deletes or allows more than was meant."""
    if key in ('retention_mb', 'retention_days'):
        return 0  # no limit: keeps the run history
    if key == 'allowed_hosts':
        # One name without its list is clear; anything else matches no host.
        return [value if isinstance(value, str) else 'invalid']
    from . import IngestConfig

    return IngestConfig.default_settings[key]


def get_setting(key):
    value = get_plugin_config(PLUGIN, key)
    return safe_value(key, value) if problem(key, value) else value


@register()
def check_settings(app_configs, **kwargs):
    """Warns about wrong values in manage.py commands such as migrate."""
    from . import IngestConfig

    warnings = []
    for number, key in enumerate(IngestConfig.default_settings, start=1):
        text = problem(key, get_plugin_config(PLUGIN, key))
        if text:
            warnings.append(Warning(f'{key} {text}.', hint=(
                'Correct it in PLUGINS_CONFIG. Until then, a safe value is used.'
            ),
                                    id=f'{PLUGIN}.W{number:03}'))
    return warnings

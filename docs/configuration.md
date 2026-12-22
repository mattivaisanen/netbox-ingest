# Configuration

Administrator limits go in NetBox's `configuration.py`. A source can choose
lower values for its own rate, parallel requests and timeout, never higher
ones.

```python
PLUGINS_CONFIG = {
    'netbox_ingest': {
        'max_requests_per_second': 2,
        'allowed_hosts': ['*.example.net', '10.20.0.0/16'],
    },
}
```

A wrong value gives a warning in commands such as `migrate`, and a safe value
is used instead: the default, or for the history limits no limit.

| Key | Type | Default | Description |
| --- | --- | --- | --- |
| `max_requests_per_second` | float | `5` | Requests per second to one source, across all its parallel requests. |
| `max_concurrency` | int | `4` | Parallel requests in one run (per-object sources). |
| `max_concurrent_runs` | int | `2` | Runs of different sources at the same time. A source never runs twice at once. A run over the limit is skipped and says so; a scheduled one tries again at its next time. |
| `job_timeout` | int | `3600` | Seconds one run may take before NetBox's worker stops it. A run reads everything before it writes, so a run that is stopped while reading writes nothing. A per-object source needs about one second per `max_requests_per_second` objects: raise this for very large ones. NetBox's own `RQ_DEFAULT_TIMEOUT` does not apply. |
| `min_interval` | int | `5` | Shortest schedule a source may use, in minutes. |
| `request_timeout` | int | `30` | Seconds per request. |
| `max_retries` | int | `2` | Retries of a request that failed with HTTP 429, a 5xx status or a network error. `Retry-After` is honoured, up to 60 seconds. |
| `max_response_mb` | int | `20` | Largest response read, in megabytes. A larger one fails the request. |
| `max_pages` | int | `500` | Pages followed in one fetch. The run log says when paging stopped early. |
| `allowed_hosts` | list | `[]` | Hosts sources may call: name patterns (`api.example.net`, `*.example.net`) or IP networks (`10.20.0.0/16`). Empty allows any public host. Private, loopback and link-local addresses are refused unless an entry matches them. Checked on every request and every redirect. |
| `max_redirects` | int | `5` | Redirects followed per request. Credentials are only sent when a redirect or a next page stays on the scheme, host and port of the source's URL. |
| `secret_env_prefix` | str | `'INGEST_'` | Environment variables a source may take its secret from must start with this. `''` allows any variable, including the worker's own database password and `SECRET_KEY`. |
| `allow_foreign_keys` | bool | `False` | Lets mapping fields write links to other objects (site, rack, primary IP, ...). The write skips `Model.clean()` and the fields NetBox keeps in step on save, so a device's interfaces keep their old cached site, and a primary IP is not checked to belong to the device. |
| `retention_mb` | int | `100` | Total size of run history kept. The oldest runs are deleted first; the newest run of each source is always kept. |
| `retention_days` | int | `90` | Runs older than this are deleted. `0` keeps them until `retention_mb` is reached. |
| `max_report_rows` | int | `20000` | Report rows stored per run. Counts stay exact; planned writes of a dry run are always stored. |

## Permissions

| Permission | Allows |
| --- | --- |
| `netbox_ingest.view_source`, `add_source`, `change_source`, `delete_source` | Managing sources (and their schedules) |
| `netbox_ingest.*_mapping`, `netbox_ingest.*_mappingfield` | Managing mappings and their fields |
| `netbox_ingest.run_source` | Test requests, dry runs, runs and applying dry runs. Can be limited to some sources with constraints, e.g. `{"name": "assets"}` |
| `netbox_ingest.view_run`, `delete_run` | Reading and deleting run reports. A report shows only the rows about objects the reader may view; its counts, log and unmatched records are shown in full |

Running a source or applying a dry run also needs the change permission on
every model the source's mappings write (for example `dcim.change_device`).
Only objects that person may change are written: a permission constrained
to one tenant writes that tenant's objects only.

Scheduled runs write with the permissions of the source's owner: the person
who last changed the source, one of its mappings or fields (shown on the
source as "Uses permissions of"). If the owner is deactivated or loses `run_source`,
scheduled runs are skipped with a message. Editing someone else's source
makes you its owner, so nobody can borrow another person's rights.

Models of `users`, `auth`, `core` and a few other system apps can never be
mapped.

## Secrets

A source's secret (password, token, API key, OAuth2 client secret) is
stored encrypted with a key derived from NetBox's `SECRET_KEY`, and is never
shown again in the UI or the REST API. If `SECRET_KEY` changes, re-enter
the secrets. When the URL, token URL or lookup URL of a source changes to
another scheme, host or port, the secret must be entered again.

Alternatively, name an environment variable of the NetBox
worker on the source; nothing is stored then. The variable must start with
`secret_env_prefix` (`INGEST_` by default), so a source can't read other
variables of the worker.

Anyone who may edit sources can use every variable with that prefix, with
any allowed host. Set `allowed_hosts` to the hosts your sources need.

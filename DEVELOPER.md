# Developer guide

How the plugin works and why, for anyone changing it.

## Layout

| Module | Does |
| --- | --- |
| `models.py` | Source, Mapping, MappingField, WrittenValue, Run, RunItem |
| `http.py` | Requests: authentication, rate limit, retries, size limit, paging, parallel calls |
| `parsers.py` | Response bytes to Python data. Only JSON; register another format here |
| `jsonpath.py` | The small path language used for records, keys and values |
| `matching.py` | Keys for records and objects, NetBox filters on the object side |
| `transforms.py` | Regex, lookup table and Jinja2 transforms |
| `targets.py` | Reading, converting, validating and bulk-writing NetBox fields |
| `engine.py` | A run from fetch to report; the ownership rule; applying a dry run |
| `livetest.py` | Live tests from the edit forms: endpoint, authentication, one object |
| `jobs.py`, `signals.py` | Background jobs and schedules |
| `settings.py` | Reads and checks `PLUGINS_CONFIG` |
| `retention.py` | Run history limits, clean-up of ownership rows |

## Removable without planning

Removing the plugin must never leave NetBox broken. NetBox core tables that
point at a model by content type (change log, tags, journal, bookmarks,
subscriptions, notifications, jobs with an object) break their pages once
that model's code is gone. So:

- No model uses NetBox's feature mixins. They are `BaseModel` (restricted
  querysets) plus timestamps. Changes to sources and mappings are not
  change-logged; that is the price.
- Jobs are enqueued without an instance and carry the run or source by ID
  in their kwargs. Schedules are found by job name: `Ingest: <name> (#<pk>)`.
- The plugin does not create custom fields, tags or anything else in NetBox.
  Users write into fields they chose.

Leftover rows after removal are harmless: the plugin's own tables (until
`migrate netbox_ingest zero`) and scheduled job rows whose function can't be
imported any more (they fail quietly in the worker).

## A run

1. `IngestJob` (NetBox `JobRunner`) calls `engine.execute(run)`.
2. A PostgreSQL advisory lock per source (`pg_try_advisory_lock`) keeps a
   source from running twice. Then the acting user is checked (see
   Permissions). `max_concurrent_runs` is a count of running runs, taken
   and acted on under a transaction lock (`pg_advisory_xact_lock(class, 0)`)
   so two workers can't both take the last slot. Before counting,
   `reap_stale_runs()` frees runs whose worker or job is gone: a live run
   holds its source's lock until its database connection closes, and a
   queued run or apply must still have its job in NetBox's queue
   (`jobs.is_waiting()`). A lost apply becomes a dry run again. The locks
   belong to a database session, so PgBouncer needs session pooling.
3. Fetch: the lookup list first if there is one, then either the full
   record list (bulk) or, per mapping, one request per object (per object).
   Identical per-object requests across mappings are made once.
4. Match: bulk builds `{key: record}` and `{key: [pk]}` and joins them.
   Duplicate keys on either side are reported as ambiguous and not written.
5. Values: JSON path, transform, then `Target.convert()` (the model field's
   own `to_python`, `validate` and validators, or the custom field's
   `validate`). Invalid values are reported, never written.
6. Compare and write in chunks of 500 objects: rows locked with
   `select_for_update`, current values read with `values()`, the ownership
   rule applied, unique values checked (below), then one `UPDATE` per
   (field, value) group. The chunk's report rows are added once it is
   saved.
7. Report rows are saved with one `bulk_create`; history is pruned.

Every job is queued with the `job_timeout` setting (`IngestJob.enqueue()`,
which NetBox also uses to schedule the next occurrence). A failed run raises
`JobFailed`. NetBox only notifies a job's user, so a schedule gets the
source's owner as its user, updated on every run.

Unique values: `Target.holders()` finds objects that already have a value,
for unique model fields and for custom fields marked unique, which have no
database constraint. Dry runs check the same. Unique combinations of fields
are left to the database: a refused group is written again one object at a
time, each in its own savepoint, and only the refused objects are reported.

## Permissions

`engine.acting_user(run)` is the run's user, or for scheduled runs (and
runs whose user was deleted) `Source.owner`. `Source.owner` is set in
`save()` of Source, Mapping and MappingField from NetBox's
`current_request`, so it is always the last person who changed what the
source writes; editing outside a request (shell, scripts) leaves it alone.
`user_error()` skips the run when there is no owner, the owner is inactive
or lacks `run_source` for this source. `engine.may_run()` is the one check
of `run_source` for a saved source, used by the views, the API and the job.

`Run.visible_items(user)` limits a report to objects the reader may view.
Rows are left out whole, so searching or sorting reveals nothing about them.

Each mapping needs `change_<model>` for that user, and its queryset goes
through `restrict(user, 'change')` before matching, so object permission
constraints apply to bulk writes. Apply does the same with the applying
user, reading the allowed IDs first (a constrained query may be `DISTINCT`,
which `FOR UPDATE` refuses).

`targets.BLOCKED_APPS` (users, auth, core, ...) can't be mapped: the form
and the REST serializer leave them out of the choices, `Mapping.clean()`
refuses them, and the engine skips them at run time for mappings saved
earlier.

The object key field is limited (`matching.object_key_error`) to the
model's own fields, `custom_field_data__<name>`, or one link followed by
`name`, `slug` or `address`. Any lookup path would combine with the match
counts of dry runs and live tests into a way to read other models' fields.

## Outbound requests

`http.Client._send()` follows redirects itself (`allow_redirects=False`),
up to `max_redirects`, and `check_host()` runs on every URL: first request,
pages, token URL and each redirect hop. A hop to another (scheme, host,
port) is sent with plain `requests.request()`, without the session's auth,
headers or query parameters. 307/308 keep method and body. `fetch_all()`
passes the origin of its first URL along, so a next page on another origin
is treated the same way. The lookup URL is its own origin.

`Client.scrub()` removes the secret and token from every `FetchError`.

`check_host()` resolves the name and `host_error()` refuses any address
that is not global unless an `allowed_hosts` entry (name pattern or IP
network) matches it. Hosts are checked once per client. The name is
resolved again by requests when it connects, so a DNS answer that changes
in between is not caught; listing hosts in `allowed_hosts` is the strict
setup.

## The ownership rule

`engine.decide(current, new, written, overwrite)`:

| Current value | Plugin's last write | Result |
| --- | --- | --- |
| equals new | any | unchanged (claimed if not owned) |
| equals last write | present | write |
| differs from last write | present | skip: edited in NetBox |
| empty | none | write |
| anything else | none | skip: not written by the plugin |

`overwrite_foreign` on a field turns both skips into writes. `WrittenValue`
holds the last written value per (content type, object, field). "Forget
written values" on a mapping deletes its rows.

A value equal to what the API sends is claimed (a `WrittenValue` row is
added), so a later change in the API updates it. This is safe: the plugin
would have written the same value.

## Patched or bypassed NetBox behaviour

The plugin patches nothing in NetBox. It uses these internals, which are not
part of the plugin API and need a check with each NetBox release:
`netbox.object_actions`, `netbox.context.current_request`,
`utilities.fields.NaturalOrderingField`, `netbox.search.backends`,
`registry['filtersets']` and `Rack.RACKTYPE_FIELDS`.

It deliberately bypasses `save()`:

- `QuerySet.update()` for model fields and, when `allow_foreign_keys` is
  on, foreign keys. Foreign keys are off by default because `clean()` and
  the cached fields `save()` maintains (components' `_site`, primary IP
  checks) are skipped. `targets.SIDE_EFFECT_FIELDS` lists other fields
  whose save does extra work; they are never writable. Neither are
  measurements with an `_abs_` field (`_has_absolute()`) or the rack type
  fields that racks copy.
- A field with a `NaturalOrderingField` (`name` → `_name`) gets the
  naturalized value in the same `UPDATE`, as its `pre_save()` would.
- `jsonb_set()` on `custom_field_data` for custom fields, so other custom
  field values on the object are untouched even if they change at the same
  moment. The value is sent as JSON text and cast, because a SQL `NULL`
  would make `jsonb_set` return `NULL` for the whole column.
- No change log, no `post_save` signals, no event rules or webhooks,
  `last_updated` unchanged. Change approval (netbox-change-approval) never
  sees the writes; runs log a warning when it is installed.
- The global search index is refreshed explicitly with
  `search_backend.cache()` for written objects.

## Dry run and Apply

A dry run stores every planned write as a `RunItem` (status `planned`) with
the current and new value, and these rows are never cut by
`max_report_rows`. Apply re-reads each object with the row locked and writes
only where the field still holds the dry run's current value; otherwise the
row becomes `stale`. Apply does not call the API again.

## Live tests

The source, mapping and field edit pages use their own templates
(`*_edit.html`) that extend NetBox's `generic/object_edit.html` and add a
test panel below the form. Its buttons post the whole edit form plus the
panel's inputs with htmx to `LiveTestView` subclasses, which bind the data
to the same form class and test `form.instance` without saving it. Only
errors on the fields a test needs stop it (a duplicate name does not). A
secret typed into the form is passed to `http.Client(secret=...)`, so it is
tested before it is stored.

A test runs inside a web request, so `http.Client(max_seconds=...)` ends it
after `livetest.MAX_SECONDS`.

- Endpoint: one request (first page), no retries.
- Authentication: the request with credentials, then, if it succeeded, once
  without. `FetchError.status` and `FetchError.token` tell a rejected token
  request, a 401 and a 403 apart.
- Object: the engine's own `_match_bulk` / `_match_per_object`,
  `_desired_values` and `_write` with an unsaved dry-run `Run`, on a
  queryset of that one object. Nothing is saved: the report is never stored
  and a dry run writes no ownership rows. A bulk source still fetches its
  whole list, because matching needs it.

Live tests need `run_source` plus change permission on the object (or add
permission for a new one).

## Secrets

`secrets.py`: Fernet with a key of SHA-256(`netbox-ingest:` + `SECRET_KEY`).
`secret_env` names must start with `secret_env_prefix`, checked in
`Source.clean()` and again in `get_secret()` for sources saved earlier.
Forms and the API take the secret write-only, and store it before
`Source.clean()`, which refuses a new origin with an unchanged secret. URLs in logs and reports have
the query-string API key replaced by `***`.

## Tests

`netbox_ingest/tests/`, run from a NetBox checkout:

```bash
python manage.py test netbox_ingest
```

HTTP is patched; tests never call the network. CI runs on pull requests
against the latest supported NetBox. Run it by hand before a release to test
the oldest one too. It also runs `ruff check .`.

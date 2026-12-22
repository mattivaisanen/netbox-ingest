# netbox-ingest

A NetBox plugin that keeps NetBox fields filled with data from other
systems' JSON APIs.

You point it at an API endpoint, tell it which NetBox objects the records
belong to and which value goes into which field. It fetches the data on a
schedule or on demand, matches each record to its NetBox object, and writes
the values: into a custom field, or into a built-in field such as
`description` or `status`. Before anything is written you can see exactly
what would change.

Typical uses: a warranty end date from an asset system into a device custom
field, a firmware version reported by a management API, an owner or cost
center from a CMDB, an operational state from any tool that has a REST API.

## What it does

- **Sources**: one API endpoint each. HTTP Basic, bearer tokens, API keys
  in a header or query string, or OAuth2 client credentials. Secrets are
  stored encrypted or read from an environment variable. Follows paging
  (next-page URL, `Link` header, page number, offset).
- **Two ways to fetch**: *bulk* reads the whole list once and matches it to
  NetBox objects; *per object* calls a URL built from each object, such as
  `https://api.example.com/assets/{key}`. A *lookup* list can translate an
  object's name into the API's own ID first.
- **Mappings**: which objects (one model, optionally filtered with NetBox's
  usual filters) and how they match: a JSON path in the record against a
  NetBox field, with an optional regular expression on either side.
- **Fields**: a JSON path in the record and the NetBox field it goes into,
  with an optional transform (regular expression, lookup table, or a Jinja2
  template).
- **Dry run and Apply**: a dry run shows every value that would change,
  current and new, side by side. Apply writes what the dry run showed, and
  skips anything someone changed in between.
- **Live tests in the forms**: the source, mapping and field forms have a
  test panel that works on the values being edited, before they are saved.
  *Test Endpoint* shows the status, timing, size and first record of a
  call; *Test Authentication* says whether the API accepts the credentials
  (and whether it needs them at all); *Test Against Object* runs one NetBox
  object through fetch, match and transform and shows what a run would
  write into each field. Tests call the API but write nothing.
- **Runs**: every run has a report: what was written, what was skipped and
  why, records that matched no object, objects with no record, failed
  requests.

## What it never overwrites

The plugin only writes into a field when the field is empty, or still holds
exactly the value the plugin itself wrote last time. A value set by a person
or another tool is left alone, and the run report says so. If someone edits
a value the plugin wrote, the plugin stops updating it. You can allow
overwriting per field when you really want the API to win.

When the API has no value for a field, the field is left as it is. The
plugin never creates or deletes NetBox objects.

## No change log rows

Writes are made in bulk, outside NetBox's normal save path, so a scheduled
run over thousands of objects does not add thousands of change log entries.
The plugin's own run reports are the record of what it wrote. The bulk
write also skips everything else that hangs off saving an object:

- NetBox event rules and webhooks do not fire, and the object's "last
  updated" time does not change.
- Change approval tools (such as netbox-change-approval) never see these
  writes, so they are not held for approval. Each run says so in its log
  when netbox-change-approval is installed.
- Plugins that react to saves (signals) or read the change log miss them:
  a rollback that looks for later edits, a search or relationship index
  rebuilt from saves, a naming check run on save. They catch up only when
  the object is saved some other way. NetBox's own global search is
  refreshed by the plugin.
- `Model.clean()` does not run. For that reason links to other objects
  (site, rack, primary IP, ...) and a few fields whose save does extra work
  (an interface's mode, a prefix, an IP range's addresses) are not writable
  unless an administrator allows links (see
  [docs/configuration.md](docs/configuration.md)).
- Fields from which NetBox calculates other values on save are not writable
  either: lengths, weights and other measurements with a unit, a power
  feed's electrical values, a cable's status, a virtual disk's size, and the
  rack type fields its racks copy.

Values that must be unique, in built-in and custom fields, are still
checked: a value another object already has is reported and not written.

## Permissions

A run writes with one person's permissions: whoever started it, or for a
scheduled run the source's owner, which is the person who last changed the
source, one of its mappings or fields. Objects that person may not change,
including those outside a constrained permission, are left out. If the
owner loses the permission to run the source, scheduled runs are skipped and
say why. When a scheduled run fails, NetBox notifies the owner.

Run reports show only the rows about objects the reader may view. Users, permissions, tokens and NetBox's own system data can never
be written.

## Requirements

- NetBox **4.7** or later. Tested with NetBox 4.7.0 and 4.7.7.
- No other plugins or Python packages.
- NetBox's background worker (`manage.py rqworker`) for runs.

## Installation

Not on PyPI; install from GitHub into NetBox's Python environment:

```bash
pip install git+https://github.com/mattivaisanen/netbox-ingest.git
```

Add it to `configuration.py` and run the migrations:

```python
PLUGINS = ['netbox_ingest']
```

```bash
cd /opt/netbox/netbox && python manage.py migrate
```

Restart NetBox and its worker. The plugin appears under **Plugins**:
Ingest Sources, Ingest Mappings and Ingest Runs.

Limits for administrators (request rate, parallel requests, allowed hosts,
history size): [docs/configuration.md](docs/configuration.md).

## Upgrading

```bash
pip install --upgrade git+https://github.com/mattivaisanen/netbox-ingest.git
cd /opt/netbox/netbox && python manage.py migrate
```

Then restart NetBox and its worker.

When upgrading from 0.1.0, check these after the restart:

- Save each scheduled source once. Sources made with 0.1.0 have no owner,
  and their scheduled runs are skipped until someone saves them.
- Secrets read from environment variables must now start with `INGEST_`
  (the `secret_env_prefix` setting). Rename the variable or change the
  setting.
- Private, loopback and link-local hosts must now be listed in
  `allowed_hosts`.
- Mapping fields that write links to other objects stop working until
  `allow_foreign_keys` is turned on. Fields NetBox calculates other values
  from, such as a cable's length, can no longer be written.
- A permission to run sources that is limited to some of them now applies.
  Check that the owners of scheduled sources may run them.
- To read run reports, people also need permission to view the objects in
  them.

## Removing

Remove `netbox_ingest` from `PLUGINS`, restart NetBox and its worker, and
`pip uninstall netbox-ingest`. Nothing else is needed: the plugin keeps all
its records in its own tables and adds nothing to NetBox's change log,
tags, journal or job objects. Values it wrote stay in NetBox as ordinary
data.

Optional: `python manage.py migrate netbox_ingest zero` before removing it
drops the plugin's tables. Scheduled runs left in NetBox's job list show as
scheduled until you delete them; they do nothing.

## License

Apache License 2.0, see [LICENSE](LICENSE).

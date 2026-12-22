# netbox-ingest

A NetBox plugin that copies data from other systems into NetBox and keeps it
up to date. You point it at a system's JSON API and say which value belongs
in which NetBox field. It is for anyone who types the same facts into NetBox
by hand that another system already knows: a warranty date, a firmware
version, an owner or a cost center.

![A dry run's report: current and new value of each field](docs/images/run.png)

## What it does

- **Sources**: one API endpoint each, with HTTP Basic, bearer token, API key
  or OAuth2 sign-in, paging, and an optional schedule.
- **Mappings**: which NetBox objects the records belong to, matched by any
  field.
- **Fields**: which value goes where, with an optional regular expression,
  lookup table or Jinja2 template.
- **Dry runs**: see every change before it is written, then apply it.
- **Live tests**: try the API, the sign-in or one object while editing.
- **Reports**: what each run wrote, what it skipped, and why.

[How sources, mappings and runs work](docs/usage.md)

## Good to know

- **It never overwrites other people's values.** A field is written only when
  it is empty or still holds what the plugin wrote last. You can allow
  overwriting per field.
- **It never creates or deletes NetBox objects.**
- **It writes outside NetBox's change log.** Event rules, webhooks and change
  approval don't see these writes; the run reports are the record. Changes to
  the sources and mappings themselves are not logged either.
  [What this means](docs/usage.md#no-change-log-rows)
- **It writes with a person's permissions**: whoever started the run, or for
  a schedule, whoever last changed the source.

## Requirements

- NetBox 4.7 or later (tested on 4.7.0 and 4.7.7). On an older NetBox the
  plugin is skipped with a warning and NetBox starts without it.
- NetBox's background worker (`manage.py rqworker`), which runs the sources.

## Installation

Install into NetBox's Python environment:

```bash
pip install git+https://github.com/mattivaisanen/netbox-ingest.git@v0.2.0
```

Add it to `configuration.py`:

```python
PLUGINS = ['netbox_ingest']
```

Create its tables, then restart NetBox and its worker:

```bash
cd /opt/netbox/netbox
python manage.py migrate
```

The plugin appears in the menu as **Ingest**. All settings are optional; see
[docs/configuration.md](docs/configuration.md). To limit which systems can be
called, set `allowed_hosts`. Private addresses must be listed there.

## Upgrading

Install the new version the same way with its tag, run
`python manage.py migrate`, and restart NetBox and its worker. The
[changelog](CHANGELOG.md) lists what changed. From 0.1.0, also read
[the upgrade notes](docs/usage.md#upgrading-from-010).

## Uninstalling

1. Optional: `python manage.py migrate netbox_ingest zero` deletes the
   plugin's tables.
2. Remove `netbox_ingest` from `PLUGINS`, and restart NetBox and its worker.
3. `pip uninstall netbox-ingest`

Values it wrote stay in NetBox as ordinary data. Scheduled runs left in
NetBox's job list do nothing and can be deleted.

## Documentation

- [Using the plugin](docs/usage.md)
- [Settings and permissions](docs/configuration.md)
- [Developer guide](DEVELOPER.md)
- [Changelog](CHANGELOG.md)

## License

Apache License 2.0, see [LICENSE](LICENSE).

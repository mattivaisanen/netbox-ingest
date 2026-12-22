# Using the plugin

A **source** is one API endpoint. Its **mappings** say which NetBox objects
the records belong to, and each mapping's **fields** say which value goes
where. A **run** fetches, matches, compares and writes, and keeps a report.

Start with a source and use its live test to see a record. **Create & Add
Mapping** goes on to the mapping, and **Create & Add Fields** from there to
its fields. The mapping's page then has a **Dry Run** button. Set a schedule
once the dry run looks right.

The forms show the settings that your choices need. Limits, headers and other
rarely used settings are under headings that open on click.

## The parts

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
  (and whether it needs them at all); *Test with Object* runs one NetBox
  object through fetch, match and transform and shows what a run would
  write into each field. Tests call the API but write nothing, and
  stop after 30 seconds; use a dry run for a large source.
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
  [configuration.md](configuration.md)).
- Fields from which NetBox calculates other values on save are not writable
  either: lengths, weights and other measurements with a unit, a power
  feed's electrical values, a cable's status, a virtual disk's size, and the
  rack type fields its racks copy.

Values that must be unique, in built-in and custom fields, are still
checked: a value another object already has is reported and not written.

Changes to sources, mappings and fields have no change log rows either. That
is deliberate: such rows would point at the plugin's records and break NetBox
pages once the plugin is removed. A source shows who last changed it
("Uses permissions of").

## Permissions

A run writes with one person's permissions: whoever started it, or for a
scheduled run the source's owner, which is the person who last changed the
source, one of its mappings or fields. Objects that person may not change,
including those outside a constrained permission, are left out. If the
owner loses the permission to run the source, scheduled runs are skipped and
say why. When a scheduled run fails, NetBox notifies the owner.

Run reports show only the rows about objects the reader may view. Users,
permissions, tokens and NetBox's own system data can never be written.

## Upgrading from 0.1.0

Check these after the restart:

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

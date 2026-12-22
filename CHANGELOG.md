# Changelog

## Unreleased

New:

- Live tests in the source, mapping and field forms, on the values being
  edited (saved or not): test the endpoint (status, time, size, first
  record and its paths), test the authentication (clear messages for
  rejected credentials, 401 and 403, and a warning when the API answers
  without credentials too), and test a mapping or a field against one
  NetBox object to see what a run would write. Nothing is written.
- The source Test page also shows the response size and content type, and
  says when nothing is found at the records path.
- Each source shows whose permissions it writes with ("Writes as").
- Setting `job_timeout`: how long one run may take, one hour by default.
- Settings `max_redirects`, `secret_env_prefix` and `allow_foreign_keys`;
  `allowed_hosts` also takes IP networks.

Fixed:

- Runs only write objects the person may change, object permission
  constraints included. Scheduled runs write with the permissions of the
  person who last changed the source, its mappings or fields, and are
  skipped when that person may no longer run sources.
- Mappings can no longer target users, permissions, tokens or NetBox's own
  system data, also through the REST API.
- Secrets from environment variables must start with `INGEST_`.
- Redirects are checked against `allowed_hosts` hop by hop, and
  credentials are not sent to another host. Private, loopback and
  link-local addresses must be listed in `allowed_hosts`.
- Links to other objects and fields whose save does extra work are no
  longer writable by default. Renaming objects that NetBox sorts by a
  naturalized name (interfaces, for example) keeps the sort order right.
- The object key field accepts only the model's own fields, custom fields
  or one link to a name, slug or address.
- Runs left "running" by a stopped worker are marked failed instead of
  blocking later runs, and two workers can no longer both take the last
  run slot.
- Decimal fields, such as a site's latitude, keep updating after the first
  write, and values are rounded to what the field stores.
- Long runs are no longer stopped after NetBox's default five minutes.
- A failed run also marks its NetBox job as failed, and the owner of a
  scheduled source is notified.
- A value that must be unique and is already taken is reported for that
  object; the other objects are still written. Custom fields marked "must
  be unique" are checked too.
- Run reports only say "written" for values that were saved.
- Fields from which NetBox calculates other values (a cable's length, a
  device type's weight, a power feed's voltage and similar) can no longer
  be written, so those values stay right.
- Credentials are only sent to the scheme, host and port of the URL they
  are set up for, also when following pages, and never appear in reports.
- Permissions to run only some sources are respected.
- Pointing a source at a new host asks for the stored secret again.
- Run reports leave out rows about objects the reader may not view.

## 0.1.0 (2026-11-09)

New:

- Sources: JSON APIs with HTTP Basic, bearer token, API key (header or
  query string) or OAuth2 client credentials authentication; encrypted
  secrets or secrets from environment variables; paging by next-page URL,
  `Link` header, page number or offset.
- Bulk fetching with matching, per-object fetching with URL placeholders,
  and a lookup list that translates an object's key into the API's own ID.
- Mappings to any NetBox model, filtered with NetBox's own filters, matched
  by JSON path and NetBox field with optional regular expressions.
- Fields with regular expression, lookup table and Jinja2 transforms,
  written into model fields, foreign keys or custom fields.
- Ownership: only empty fields and values the plugin wrote are updated;
  everything else is skipped and reported.
- Dry runs with Apply, scheduled runs, run reports with history limits.
- A Test page that calls the API once and lists the paths in a record.
- REST API for sources, mappings, fields and runs.

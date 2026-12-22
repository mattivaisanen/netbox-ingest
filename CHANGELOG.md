# Changelog

## 0.2.0 (2026-12-22)

New:

- Live tests in the source, mapping and field forms, on the values being
  edited, saved or not: the endpoint (status, time, size, first record and
  its paths), the authentication, and one NetBox object from fetch to
  result. Nothing is written.
- Settings `job_timeout`, `max_redirects`, `secret_env_prefix` and
  `allow_foreign_keys`; `allowed_hosts` also takes IP networks.
- Wrong values in `PLUGINS_CONFIG` give a warning in commands such as
  `migrate`, and a safe value is used instead.
- Each source shows whose permissions it writes with ("Uses permissions of").
- **Create & Add Mapping** and **Create & Add Fields** lead from a new source
  to its mapping and fields. The mapping's page has a **Dry Run** button.

Changed:

- The plugin has its own menu, Ingest, instead of entries under Plugins.
- Runs only write objects the person may change. Scheduled runs write with
  the permissions of the person who last changed the source, its mappings
  or fields.
- Permissions to run only some sources are respected.
- Run reports leave out rows about objects the reader may not view.
- Users, permissions, tokens and NetBox's own system data can't be mapped.
- Links to other objects are not written unless `allow_foreign_keys` is on.
  Fields from which NetBox calculates other values (a cable's length, a
  power feed's voltage and similar) are never written.
- Secrets from environment variables must start with `INGEST_`.
- Private, loopback and link-local addresses must be listed in
  `allowed_hosts`. Redirects and next pages are checked too.
- Credentials are only sent to the scheme, host and port they are set up
  for, and never appear in reports. A source pointed at a new host asks for
  its stored secret again.
- The object key field accepts the model's own fields, custom fields, or one
  link to a name, slug or address.
- The Test page of a source calls the API when Send is pressed, not when the
  page is opened. Live tests stop after 30 seconds.
- On a source's page, Run Now has the main button color and Dry Run is
  outlined. Skipped runs and values are gray instead of orange.
- Needs Python 3.12, as NetBox 4.7 does.
- The source, mapping and field forms show only the settings that the choices
  made need. Rarely used ones are behind a heading that opens on click.
- The NetBox field of a mapping is picked from a list of the fields that can
  be written.
- A run's page refreshes by itself when the run is done.
- An empty list of sources says what a source is for.
- All texts are reviewed and use clear, standard English. *Every (min)* is now
  *Interval (min)*, *Overwrites* is *Overwrites Other Values* and *Forget
  Written Values* is *Stop Managing Values*. Stored values, settings and API
  fields keep their names; column headings in exports and label texts in the
  API follow the new texts.

Fixed:

- Decimal fields, such as a site's latitude, keep updating after the first
  write.
- Long runs are no longer stopped after five minutes.
- A failed run marks its NetBox job as failed, and the owner of a scheduled
  source is notified.
- A value that must be unique and is already taken is reported for that
  object; the others are still written. Unique custom fields are checked.
- Run reports only say "written" for values that were saved.
- Runs left queued, running or applying by a stopped worker are freed. An
  interrupted Apply can be applied again.
- Unreadable JSON paths and regex replacements are refused when saved.
- A regex whose group took no part in the match leaves the field alone.
- An unreachable OAuth2 token URL is reported like any failed request.
- Renaming objects that NetBox sorts by a naturalized name keeps the order.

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

# Harvest to Timesheet v1

This folder maps a [Harvest](https://help.getharvest.com/api-v2/) account's data into the Timesheet contracts.

- `harvest_to_timesheet.py` reads an export and writes one JSON Lines file per sheet, plus `report.json` with counts.
- `load.sh` writes those records into a new gitsheets repository through gitsheets. That way every record is checked against the contracts and the references, and the totals are computed.
- `compare.sh` checks the result against the export: entries and hours, year by year.

```console
python3 -I mappings/harvest/harvest_to_timesheet.py <export-dir> <out-dir>
mappings/harvest/load.sh <out-dir>          # creates <out-dir>/repo
mappings/harvest/compare.sh <out-dir>
```

`load.sh` uses `gitsheets` (set `SHEETS_CLI` to override) and `compare.sh` uses `gitsheets-axi` (set `SHEETS_AXI`). Reference checking needs gitsheets 2.17 or later: `SHEETS_CLI="npx -y -p gitsheets@latest gitsheets"`.

The mapping is deterministic: it reads files in sorted order and derives every key from the export alone, so the same export always gives byte-identical output. Re-running it after a new export changes only the records that changed in Harvest, with one exception: client, project and task keys come from names, so renaming one in Harvest gives it a new key on the next run. An importer that writes into an existing repository should look records up by `origin` and keep their existing key.

## The export it reads

One TOML file per Harvest API object, with nested objects flattened to top-level fields (`project: {id, name}` becomes `project_id`, `project_name`; `user_assignment: {hourly_rate}` becomes `user_assignment_hourly_rate`):

```text
users/<slug>.toml
clients/<id>.toml
projects/<client_id>/<id>.toml
tasks/<id>.toml
project-task-assignments/<project_id>/<id>.toml     (read by nothing below)
project-user-assignments/<project_id>/<id>.toml     (read by nothing below)
time-entries/<user_slug>/<YYYY>/<MM>/<DD>/<id>.toml
```

## Keys

| Record | Timesheet `id` | `origin` |
| --- | --- | --- |
| Person | The export's user `slug`. Without one, the user's first and last name as a slug. | `harvest:users/<id>` |
| Client | The client name as a slug. | `harvest:clients/<id>` |
| Project | The project name as a slug. | `harvest:projects/<id>` |
| Task | The task name as a slug. | `harvest:tasks/<id>` |
| Time entry | `harvest-<id>` | `harvest:time_entries/<id>` |

Slugs are lowercase ASCII words joined by hyphens, cut to at most 60 characters at a word boundary. When two records produce the same slug, the one with the lowest Harvest id keeps it and the others get `-<harvest id>` appended. Because the lowest id wins, adding a namesake later never renames an existing record.

The `origin` path segment is Harvest's own API resource name, so `harvest:time_entries/123` reads as `GET /v2/time_entries/123`.

## Time entries

| Harvest field | Timesheet field | Transform |
| --- | --- | --- |
| `id` | `id`, `origin` | `harvest-<id>`; `harvest:time_entries/<id>` |
| `user_id` | `person` | The person key of that user |
| `spent_date` | `date` | Unchanged (`YYYY-MM-DD`) |
| `hours` | `seconds` | `hours × 3600`, exact. Harvest keeps two decimal places, and 0.01 h is exactly 36 s. |
| `project_id` | `project` | The project key |
| `task_id` | `task` | The task key |
| `notes` | `notes` | Unchanged; left out when empty |
| `billable` | `billable` | Unchanged |
| `approval_status` | `status` | `unsubmitted` → `open`, `submitted` → `submitted`, `approved` → `approved` |
| `is_billed` | `billed` | Unchanged |
| `invoice_id` | `invoice` | `harvest:invoices/<id>` |
| `is_running`, `timer_started_at` | `start` (no `end`) | A running timer becomes a running Timesheet entry: `start` is `timer_started_at`, and `seconds` is `hours_without_timer` (the time counted before this run) |
| `rounded_hours` | `x_harvest.rounded_hours` | Kept as an extension. Harvest's rounding is a report setting, not the time worked. |
| `is_locked`, `locked_reason` | `x_harvest.is_locked`, `x_harvest.locked_reason` | Kept as an extension. Timesheet has no lock flag: an entry that is approved or billed counts as locked. |
| `started_time`, `ended_time` | `x_harvest.started_time`, `x_harvest.ended_time` | Kept as an extension. Harvest's wall-clock times carry no date or zone, so they cannot become `start` and `end` instants. |
| `external_reference_*` | `x_harvest.external_reference` (`service`, `id`, `group_id`, `account_id`, `permalink`) | Kept as an extension |
| `created_at`, `updated_at` | `x_harvest.created_at`, `x_harvest.updated_at` | Kept as an extension |

**Dropped from time entries, and where the information lives instead:**

| Harvest field | Why it is dropped | Where it is kept |
| --- | --- | --- |
| `billable_rate`, `cost_rate`, `task_assignment_hourly_rate`, `user_assignment_hourly_rate` | Money is out of scope for v1 | The export, through `origin` |
| `budgeted`, `task_assignment_budget`, `user_assignment_budget` | Budgets are out of scope for v1 | The export, through `origin` |
| `client_id`, `client_name`, `client_currency` | Comes from the project | The project's `client`, and the client record |
| `project_name`, `project_code`, `task_name`, `user_name`, `user_slug` | Copies of the referenced record | The project, task and person records |
| `invoice_number` | A Harvest invoice detail | The export, through `invoice` |
| `is_closed` | The same as `approval_status = approved` | `status` |
| `is_explicitly_locked` | Has one value throughout the export | (nothing) |
| `hours_without_timer` | Equal to `hours` except on a running timer | `seconds` on the running entry |
| `task_assignment_*`, `user_assignment_*` (ids, flags, timestamps) | Assignments are out of scope for v1 | The export |

## People, clients, projects and tasks

| Harvest | Timesheet | Transform |
| --- | --- | --- |
| user `first_name` + `last_name` | person `name` | Joined with a space |
| user `email` | person `email` | Unchanged |
| user `timezone` | person `timezone` | Rails zone name to IANA (`Eastern Time (US & Canada)` → `America/New_York`). An unknown name is left out and kept in `x_harvest.timezone`. |
| user `is_active` | person `active` | Unchanged |
| user `is_contractor`, `weekly_capacity` | `x_harvest.is_contractor`, `x_harvest.weekly_capacity_seconds` | Extension |
| user `default_hourly_rate`, `cost_rate`, `roles`, `access_roles`, `permissions_*`, `avatar_url`, `calendar_*`, `telephone` | (dropped) | Money and app settings |
| client `name`, `is_active` | client `name`, `active` | Unchanged |
| client `currency`, `address` | `x_harvest.currency`, `x_harvest.address` | Extension |
| client `statement_key` | (dropped) | A Harvest sharing secret |
| project `name`, `code`, `is_active`, `starts_on`, `ends_on` | `name`, `code`, `active`, `starts_on`, `ends_on` | Unchanged |
| project `client_id` | project `client` | The client key |
| project `is_billable` | project `billable` | Unchanged |
| project `notes` | `x_harvest.notes` | Extension |
| project `bill_by`, `budget*`, `cost_budget*`, `fee`, `hourly_rate`, `is_fixed_fee`, `over_budget_*`, `show_budget_to_all`, `notify_when_over_budget` | (dropped) | Money and budgets |
| task `name`, `is_active` | `name`, `active` | Unchanged |
| task `billable_by_default` | task `billable` | Unchanged |
| task `is_default` | `x_harvest.is_default` | Extension |
| task `default_hourly_rate` | (dropped) | Money |

Harvest tasks are shared across projects and switched on per project by task assignments. Timesheet tasks are mapped as shared tasks (no `project`). The assignments are not mapped. Each entry already carries the `billable` value its assignment produced.

## What does not map cleanly

`report.json` counts each of these:

| Count key | What it means |
| --- | --- |
| `negative_hours` | Entries with negative hours. They map to negative `seconds`, which the contract allows for corrections, but they have no `corrects` link. |
| `zero_hours` | Entries with zero hours. They are kept as they are. |
| `over_24_hours` | Entries over 24 hours in one day. They are kept: the contract sets no daily maximum. |
| `running_timer` | Timers running at export time. Each becomes a running entry. Its `seconds` leaves out the current run, so that year's total is lower than Harvest's by the run so far. |
| `billed_without_invoice` | Marked billed in Harvest with no invoice. These have `billed = true` and no `invoice`. |
| `locked_for_other_reasons` | Locked in Harvest but neither approved nor billed: the lock comes from an archived project or a closed period. Timesheet has no per-entry lock, so `x_harvest.is_locked` keeps it. |
| `project_key_collisions`, `client_key_collisions`, `task_key_collisions` | Records whose name slug was taken, so they got the `-<harvest id>` suffix |
| `key_shortened_from_long_name` | Names longer than 60 characters as a slug |
| `person_timezone_unmapped` | Zone names missing from the Rails-to-IANA table |
| `entry_*_missing`, `project_client_missing`, `entry_client_differs_from_project_client` | References the export cannot resolve |

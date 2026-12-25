# Harvest to Timesheet, Rate and Invoice

This folder maps a [Harvest](https://help.getharvest.com/api-v2/) account's data into the Timesheet, Rate and ledger Invoice contracts.

## Mirror, validate, map

Harvest's own record format is itself a contract. The work happens in three steps:

1. **Mirror.** A sync writes Harvest's records in Harvest's shape, losing nothing, into a gitsheets repository (the *mirror*): one sheet per kind of record.
2. **Validate.** `validate-mirror.sh` checks every record against the Harvest vendor contracts in `contracts/harvestapp.com/harvest/`.
3. **Map.** A declared mapping turns the vendor records into the vendor-neutral Timesheet and ledger records (below).

The vendor contracts are thin. The fields a mapping reads are typed, and required where Harvest always sends them; every other field passes through. Their descriptions record what the fields mean, for example:

- On a time entry, `hours` is the raw tracked time and is what a mapping reads. `rounded_hours` is not a stored fact: Harvest computes it on every read from the account's current rounding setting, so it changes after the fact, even on locked and invoiced entries. `is_running = true` means a timer is still open and `hours` is still growing.
- On an invoice, the line items' `quantity`, `unit_price` and `amount` are frozen when the invoice is made. They are the authoritative billed amounts.
- Rules across fields: a time entry or expense with an `invoice_id` is billed (the reverse does not hold: Harvest lets time be marked billed by hand), and a running entry has `timer_started_at`.

| Sheet | Contract |
| --- | --- |
| `time-entries` | `harvestapp.com/harvest/time-entry/v1` |
| `users` | `harvestapp.com/harvest/user/v1` |
| `clients` | `harvestapp.com/harvest/client/v1` |
| `projects` | `harvestapp.com/harvest/project/v1` |
| `tasks` | `harvestapp.com/harvest/task/v1` |
| `invoices` | `harvestapp.com/harvest/invoice/v1` |
| `expenses` | `harvestapp.com/harvest/expense/v1` |
| `estimates` | `harvestapp.com/harvest/estimate/v1` |

```console
$ mappings/harvest/validate-mirror.sh <mirror-repo> [--branch <name>]
time-entries: 3 records, 3 valid, 0 invalid
...
invoices: 1 records, 0 valid, 1 invalid
  line_items[].quantity: type number 1
```

It reads the repository or branch and never writes to it. It prints counts only, never record contents: per sheet the records checked, valid and invalid, and for invalid records each failing field and rule with the number of records. A sheet the mirror lacks is reported as `absent`. It exits 1 when any record fails. `tests/test_harvest_mirror.sh` runs it on the fixture.

The contracts are authored in `tools/build-harvest-contracts.py` and rendered by `tools/vendor-contracts.sh`.

## The mapping scripts

- `harvest_to_timesheet.py` reads an export and writes one JSON Lines file per sheet, plus `report.json` with counts.
- `load.sh` writes those records through gitsheets into a timesheet repository (`<out-dir>/repo`) and a ledger repository (`<out-dir>/ledger`). Every record is checked against the contracts and the references, and the totals are computed.
- `compare.sh` checks the result against the export: entries and hours, year by year.
- `backtest_invoices.py` drafts each invoice Harvest issued from the imported time and rates, and counts how many come out the same.
- `tests/test_reimport.sh` runs all of it on a small invented export, including a re-import after a rename.

```console
python3 -I mappings/harvest/harvest_to_timesheet.py <export-dir> <out-dir>
mappings/harvest/load.sh <out-dir> [--pdfs <export-dir>]
mappings/harvest/compare.sh <out-dir>
python3 -I mappings/harvest/backtest_invoices.py <out-dir>/repo <out-dir>/ledger --month 2026-01
```

`load.sh` uses `gitsheets` (set `SHEETS_CLI` to override) and `compare.sh` uses `gitsheets-axi` (set `SHEETS_AXI`). Reference checking needs gitsheets 2.17 or later: `SHEETS_CLI="npx -y -p gitsheets@latest gitsheets"`.

**Deterministic.** The mapping reads files in sorted order and depends on nothing but its inputs, so the same export gives byte-identical output.

**Re-import keeps ids.** To import a newer export into repositories you already have, pass them in:

```console
$ python3 -I mappings/harvest/harvest_to_timesheet.py <new-export> <out-dir> \
    --existing <out-dir>/repo --existing-ledger <out-dir>/ledger
$ mappings/harvest/load.sh <out-dir>
```

Every record whose `origin` is already in the repository keeps the id it has there. So a project, client or task renamed in Harvest changes its `name`, never its id or its file, and nothing is duplicated. New records get keys that do not collide with existing ones. `load.sh` loads into repositories that exist instead of making new ones. Records deleted in Harvest are not deleted.

## The export it reads

One TOML file per Harvest API object, with nested objects flattened to top-level fields (`project: {id, name}` becomes `project_id`, `project_name`; `user_assignment: {hourly_rate}` becomes `user_assignment_hourly_rate`) and fields the API returned as null left out. This is the mirror's layout; the mapping reads the files directly, and a mirror also carries its sheet configs in `.gitsheets/` (see `tests/fixture/.gitsheets/`):

```text
users/<slug>.toml
clients/<id>.toml
projects/<client_id>/<id>.toml
tasks/<id>.toml
time-entries/<user_slug>/<YYYY>/<MM>/<DD>/<id>.toml
invoices/<YYYY>/<id>.toml          (line_items inside; the PDF at invoices/<YYYY>/<id>/invoice.pdf)
expenses/<YYYY>/<MM>/<id>.toml, estimates/<YYYY>/<id>.toml   (validated, not mapped yet)
project-task-assignments/, project-user-assignments/   (not read)
```

## Keys

| Record | `id` | `origin` |
| --- | --- | --- |
| Person | The export's user `slug`; without one, the first and last name as a slug | `harvest:users/<id>` |
| Client (and ledger customer) | The client name as a slug | `harvest:clients/<id>` |
| Project | The project name as a slug | `harvest:projects/<id>` |
| Task | The task name as a slug | `harvest:tasks/<id>` |
| Time entry | `harvest-<id>` | `harvest:time_entries/<id>` |
| Rate | `harvest-p<project>[-t<task>][-u<user>]-<yyyymmdd>` | `harvest:projects/<id>[/task_assignments/<id> or /user_assignments/<id>]@<starts_on>` |
| Invoice | The invoice number as a slug | `harvest:invoices/<id>` |

Slugs are lowercase ASCII words joined by hyphens, at most 60 characters, cut at a word boundary. When two records produce the same slug, the one with the lowest Harvest id keeps it and the others get `-<harvest id>` appended. Lowest id first means adding a namesake later never renames an existing record. With `--existing`, existing ids always win.

The `origin` path is Harvest's own API resource name, so `harvest:time_entries/123` reads as `GET /v2/time_entries/123`.

## Time entries

| Harvest field | Timesheet field | Transform |
| --- | --- | --- |
| `id` | `id`, `origin` | `harvest-<id>`; `harvest:time_entries/<id>` |
| `user_id` | `person` | The person key of that user |
| `spent_date` | `date` | Unchanged (`YYYY-MM-DD`) |
| `hours` | `seconds` | `hours × 3600`, exact. Harvest keeps two decimal places, and 0.01 h is exactly 36 s. |
| `project_id`, `task_id` | `project`, `task` | The project and task keys |
| `notes` | `notes` | Unchanged, byte for byte; left out when empty |
| `billable` | `billable` | Unchanged |
| `is_billed` | `billed` | Unchanged |
| `invoice_id` | `invoice` | The ledger invoice's id; for an invoice that is not mapped (a credit), `harvest:invoices/<id>` |
| `approval_status` | `x_harvest.approval_status` | Kept as an extension: approval is not in the contract |
| `is_locked`, `locked_reason` | `x_harvest.is_locked`, `x_harvest.locked_reason` | Kept as an extension |
| `is_running` | `x_harvest.timer_running_at_export = true` | The entry imports with `seconds` from `hours_without_timer`, the time Harvest had saved before the open run |
| `rounded_hours` | `x_harvest.rounded_hours` | Kept as an extension. It is the per-entry rounding a Harvest account can apply on invoices (for example, up to the half hour). |
| `started_time`, `ended_time` | `x_harvest.started_time`, `x_harvest.ended_time` | Wall-clock times with no date or zone, so they cannot become `start` and `end` |
| `external_reference_*` | `x_harvest.external_reference` | `service`, `id`, `group_id`, `account_id`, `permalink` |
| `created_at`, `updated_at` | `x_harvest.created_at`, `x_harvest.updated_at` | Kept as an extension |

**Dropped from time entries, and where the information lives instead:**

| Harvest field | Where it is kept |
| --- | --- |
| `billable_rate` | Rebuilt as Rate records (below) |
| `cost_rate`, `task_assignment_hourly_rate`, `user_assignment_hourly_rate`, `budgeted`, `*_budget` | The export, through `origin`: cost rates and budgets are out of scope |
| `client_id`, `client_name`, `client_currency` | The project's `client`, and the client record |
| `project_name`, `project_code`, `task_name`, `user_name`, `user_slug` | The project, task and person records |
| `invoice_number` | The invoice record |
| `is_closed` | `x_harvest.approval_status` (it equals approved) |
| `is_explicitly_locked` | Nowhere: one value throughout |
| `task_assignment_*`, `user_assignment_*` | The export: assignments are out of scope |

**No done-through records are made.** Harvest has no fact that says a person's time is finished up to a date (approval and locks are not that), so the mapping never invents one.

## People, clients, projects and tasks

| Harvest | Timesheet | Transform |
| --- | --- | --- |
| user `first_name` + `last_name`, `email`, `is_active` | person `name`, `email`, `active` | Name joined with a space |
| user `timezone` | person `timezone` | Rails zone name to IANA. An unknown name is left out and kept in `x_harvest.timezone`. |
| user `is_contractor`, `weekly_capacity` | `x_harvest.is_contractor`, `x_harvest.weekly_capacity_seconds` | Extension |
| user rates, roles, permissions, avatar, calendar, telephone | (dropped) | Money and app settings |
| client `name`, `is_active` | client `name`, `active`; also a ledger `customers` record | |
| client `currency`, `address` | `x_harvest.currency`, `x_harvest.address` | Extension |
| project `name`, `code`, `is_active`, `starts_on`, `ends_on`, `is_billable` | `name`, `code`, `active`, `starts_on`, `ends_on`, `billable` | |
| project `client_id` | project `client` | The client key |
| project `notes`, `bill_by`, `is_fixed_fee` | `x_harvest.notes`, `x_harvest.bill_by`, `x_harvest.is_fixed_fee` | Extension |
| project budgets, fees, `hourly_rate` | (dropped) | |
| task `name`, `is_active`, `billable_by_default` | `name`, `active`, `billable` | Tasks are shared (no `project`); assignments are not mapped |

## Rates

Harvest stamps the rate it billed on each billable entry (`billable_rate`). The mapping rebuilds dated Rate records from those stamps:

- The scope comes from the project's `bill_by`: `Project` gives a project rate, `Tasks` a project-and-task rate, `People` a project-and-person rate. `none` gives no rate.
- For each scope, a new Rate record starts on each date the stamped rate changes. On a day with several rates for one scope, the most frequent wins and the rest are counted as conflicts.
- Amounts become whole cents.

The mapping then prices every billable entry with the Rate contract's resolution order and counts how often it gets Harvest's own stamp back (`rate_check_*` in the report).

The rates on Harvest's assignment and user records are not used: they hold only the current value, while the stamps hold the history an invoice was built from.

## Invoices

| Harvest | Invoice | Transform |
| --- | --- | --- |
| `id` | `origin` | `harvest:invoices/<id>` |
| `number` | `id`, `number` | The number as a slug; the number unchanged |
| `client_id` | `customer` | The client key |
| `issue_date`, `due_date` | `issued_on`, `due_on` | |
| `sent_at` | `sent_on` | Its date |
| `period_start`, `period_end` | `period` | When both are set |
| `currency`, `notes` | `currency`, `notes` | |
| `line_items` | `lines` | `description`, `quantity`; `unit` is `hour` for Service lines, `each` otherwise; `unit_price` → `unit_amount` and `amount` in cents; `project_id` → `project`; `kind` → `x_harvest_kind` |
| `discount_amount` | a negative line, "Discount" | So that subtotal plus tax is the total |
| `tax_amount` + `tax2_amount` | `tax` | Cents |
| `amount` | `total` | Cents; `subtotal` is the sum of the lines |
| `state` | `status = "sent"`; `x_harvest.state` | Every exported invoice was issued. Paid is derived in the ledger, so `paid_date` goes to `x_harvest.paid_on`. |
| `subject`, `purchase_order`, `payment_term`, `retainer_id`, `estimate_id`, timestamps | `x_harvest.*` | |
| the PDF | attachment `invoice.pdf` | With `load.sh --pdfs <export-dir>` |

**Time entries on lines.** Harvest records which invoice billed an entry, not which line. The mapping puts an entry on a line when its project has exactly one Service line. When a project has several, it groups the entries by task, by person, or by both, and uses the first grouping whose hours (raw or rounded) equal the lines' quantities one to one. Entries it cannot place this way are listed in `x_harvest.unattributed_time_entries`.

## What does not map cleanly

`report.json` counts each of these:

| Count key | What it means |
| --- | --- |
| `negative_hours` | Entries with negative hours. They map to negative `seconds`; they have no `corrects` link, which the contract allows. |
| `zero_hours`, `over_24_hours` | Kept as they are: the contract sets no limits |
| `timer_running_at_export` | The entry imports with its saved hours, so that year's total is lower than Harvest's by the open run |
| `billed_without_invoice` | `billed = true` and no `invoice` |
| `locked_for_other_reasons` | Locked in Harvest by an archived project or a closed period, not by approval or billing; kept in `x_harvest.is_locked` |
| `billable_entry_without_rate_snapshot` | Billable entries Harvest stamped no rate on; they get no Rate |
| `invoice_negative_total_not_mapped` | Credit notes. A negative invoice is a ledger credit, not an Invoice. |
| `line_unit_price_not_whole_cents` | Lines whose unit price has fractions of a cent; `unit_amount` is rounded, `amount` stays exact |
| `invoice_entries_not_attributable_to_a_line` | Billed entries that could not be placed on one line |
| `*_key_collisions`, `key_shortened_from_long_name` | Keys that got a suffix, or were shortened |
| `entry_*_missing`, `project_client_missing`, `entry_client_differs_from_project_client` | References the export cannot resolve |

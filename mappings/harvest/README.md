# Harvest to Timesheet, Customer and Invoice

This folder maps a [Harvest](https://help.getharvest.com/api-v2/) account's data into the Timesheet (with each person's cost rates and each billed entry's rate), ledger Customer and Invoice contracts. It copies the rates Harvest is configured with today, on active projects, as a starting price list, and derives no rates from the stamps on entries. It carries what Harvest recorded as recorded, and matches nothing on the side (see `specs/principles.md`).

## The sync module

This folder is a sync module (`specs/sync-modules.md`): `module.toml` declares it a `pull` module with hand-written thin contracts (Harvest publishes no schema for its records) and an incremental mirror whose watermark is the `export-runs` sheet, and names its credentials, `HARVEST_ACCESS_TOKEN` and `HARVEST_ACCOUNT_ID`. Its commands are `sync.sh` (mirror), `validate-mirror.sh` (validate) and `map.sh` (map), so the runner runs it like any module:

```console
$ python3 -I sync/run.py status harvest
$ python3 -I sync/run.py mirror harvest <workspace> --branch mirror/harvest
$ python3 -I sync/run.py reconcile harvest <workspace> --source harvest --mirror mirror/harvest
$ python3 -I sync/run.py check <workspace>
```

`sync.sh` takes its paging, stub mode, reshaping, watermark, upserts and run record from the shared library, `sync/synclib.sh`. `map.sh` runs `harvest_to_timesheet.py` in the module calling convention, with `--existing` as both the timesheet and the ledger.

It consumes `users` (claimed by `people`), `clients` (by `clients` and by `customers`), `projects`, `tasks`, `time-entries`, `invoices` and `user-cost-rates` (by `people`, through each cost-rate item's `origin`). Every record of those sheets maps to exactly one record of each, or is listed in `skipped.jsonl` with its reason: a skipped time entry's reason (below, *Entries that are not mapped*), `invoice_without_lines`, `cost_rate_without_account_currency` or `cost_rate_person_missing`. Task assignments are read but not claimed: many of them make one project's `tasks`.

Its references keep the spelling its `origin` values have always had, `harvest:<resource>/<id>`. The runner reads that spelling through each mirror sheet's `resource` in the manifest, so `harvest:invoices/9001/payments/8101` is the same reference as `harvest:invoice-payments:8101`.

### Two layouts

- **The mirror in a repository of its own** (as a live workspace has it today): `sync.sh <mirror-repo> --branch <name>` keeps it up to date, and `python3 -I sync/run.py import` brings it into a workspace holding both kits' sheets, the first time and every time after (below, *Importing again*). For a one-time look, `harvest_to_timesheet.py` maps it and `load.sh` loads the records into new, separate timesheet and ledger repositories.
- **The mirror in the workspace**: a mirror line, conventionally on the branch `mirror/harvest` of the workspace's own repository, reconciled onto a working branch (conventionally `data`) that holds both the timesheet's and the ledger's sheets. Start a new one with `python3 -I sync/run.py init-mirror harvest <workspace>`, which commits the sheet configs in `tests/fixture/.gitsheets/` as the mirror's first commit.

### Moving to a mirror in the workspace

To move a workspace whose mirror is a repository of its own (not run here on anything real):

1. **Bring the mirror's history into the workspace's repository.** In the workspace: `git fetch <mirror-repo> <mirror-branch>:mirror/harvest`. The history comes with it, `export-runs` included, so the next sync continues from the same watermark.
2. **Have one working branch with both kits' sheets.** The working branch needs the sheet configs of every sheet the module produces: the timesheet's `people`, `clients`, `projects`, `tasks`, `rates` and `time-entries`, and the ledger's `customers` and `invoices`, with their contracts. A workspace whose timesheet and ledger are separate repositories brings them onto one branch first.
3. **Reconcile:** `python3 -I sync/run.py reconcile harvest <workspace> --source harvest --mirror mirror/harvest`. Every record whose `origin` is already on the branch keeps its id, so nothing is renamed or duplicated. If the workspace was filled by an older import that left no `.sync/imports/harvest.toml`, add `--base <mirror commit>`, the commit it was imported from. The reconcile commit takes the mirror commit as its second parent, declares the source to gitsheets in `.gitsheets/sources/harvest.toml`, and pins the commit in `.sync/harvest.toml`. If the mirror was attached with gitsheets' own reconcile first, this step is the same.
4. **Check:** `python3 -I sync/run.py check <workspace>`. Lineage, references and claims must all pass. A record Harvest deleted is named by the reconcile, which `--apply-deletions` lets through.
5. **From then on,** mirror to the workspace and reconcile: `python3 -I sync/run.py mirror harvest <workspace> --branch mirror/harvest`, then step 3 again. The old mirror repository can be archived.

### A workspace reconciled by an earlier version of the kit

The kit used to keep its own state, such as the pinned commit and the skipped records, in `.gitsheets/sources/harvest.toml`. gitsheets 2.22 reads that folder itself and refuses the file (`has unknown key "module"`). Nothing needs to be done by hand: run step 3 once. It reads the state from the old place, writes it to `.sync/harvest.toml` and puts gitsheets' declaration in its place, in one commit, even when the mirror has not moved. Name the mirror by its branch. Until then `check` and `status` still read the old file, and `check` says it is there.

## Mirror, validate, map

Harvest's own record format is itself a contract. The work happens in three steps:

1. **Mirror.** A sync writes Harvest's records in Harvest's shape, losing nothing, into a gitsheets repository (the *mirror*): one sheet per kind of record.
2. **Validate.** `validate-mirror.sh` checks every record against the Harvest vendor contracts in `contracts/harvestapp.com/harvest/`.
3. **Map.** A declared mapping turns the vendor records into the vendor-neutral Timesheet and ledger records (below). It runs the validation itself first, and refuses to map a mirror that does not validate.

The vendor contracts are thin. The fields a mapping reads are typed, and required where Harvest always sends them; every other field passes through. Their descriptions record what the fields mean, for example:

- On a time entry, `hours` is the raw tracked time and is what a mapping reads. `rounded_hours` is not a stored fact: Harvest computes it on every read from the account's current rounding setting, so it changes after the fact, even on locked and invoiced entries. `is_running = true` means a timer is still open and `hours` is still growing.
- On an invoice, the line items' `quantity`, `unit_price` and `amount` are frozen when the invoice is made. They are the authoritative billed amounts.
- On an invoice, `due_amount` is what is still owed: the total less the payments. It is negative on an overpaid invoice, and above zero on a `closed` invoice that was written off.
- A payment has no currency of its own: it is in its invoice's. A cost rate has none either: it is in the account's, which the `company` record holds.
- A user's cost rates are a dated history: the first has no `start_date`, the current one has no `end_date`, and each `start_date` is the day after the previous `end_date`.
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
| `invoice-payments` | `harvestapp.com/harvest/invoice-payment/v1` |
| `user-cost-rates` | `harvestapp.com/harvest/user-cost-rate/v1` |
| `company` | `harvestapp.com/harvest/company/v1` |
| `project-task-assignments` | `harvestapp.com/harvest/project-task-assignment/v1` |
| `project-user-assignments` | `harvestapp.com/harvest/project-user-assignment/v1` |

```console
$ mappings/harvest/validate-mirror.sh <mirror-repo> [--branch <name>]
time-entries: 3 records, 3 valid, 0 invalid
...
invoices: 1 records, 0 valid, 1 invalid
  line_items[].quantity: type number 1
```

It reads the repository or branch and never writes to it. It prints counts only, never record contents: per sheet the records checked, valid and invalid, and for invalid records each failing field and rule with the number of records. A sheet the mirror lacks is reported as `absent`. It exits 1 when any record fails. `tests/test_harvest_mirror.sh` runs it on the fixture.

The contracts are authored in `tools/build-harvest-contracts.py` and rendered by `tools/vendor-contracts.sh`.

## Keeping a mirror up to date

`sync.sh` brings an existing mirror branch up to date from the Harvest API v2. It needs `curl`, `jq`, `git` and `gitsheets-axi`, and the credentials in the environment: `HARVEST_ACCESS_TOKEN` and `HARVEST_ACCOUNT_ID`. They are handed to curl on a pipe, never on a command line, and are never printed or written to disk.

```console
$ mappings/harvest/sync.sh <mirror-repo> --branch <name> [--since <time>] [--margin <seconds>] [--dry-run]
$ mappings/harvest/sync.sh <mirror-repo> --branch <name> --reconcile <sheet> [--from <date> --to <date>] [--remove]
```

- **GET requests only.** It lists `/v2/users`, `/v2/clients`, `/v2/projects`, `/v2/tasks`, `/v2/time_entries`, `/v2/invoices`, `/v2/expenses` and `/v2/estimates` with `updated_since`, follows `links.next` through every page (it refuses a link to another host), pauses `HARVEST_PAUSE` seconds (default 0.3) after each request, and checks it got the `total_entries` the first page announced. Any status but 200 stops the run, naming the resource and status. Every list is fetched before anything is written, so a failed run writes nothing.
- **Assignments** are what each project's task list and the rates by task and by person come from: `/v2/task_assignments` and `/v2/user_assignments`, listed whole on every run with no `updated_since`, so a mirror whose earlier runs did not ask for them catches up.
- **Payments and cost rates** are lists under a parent, so they are fetched per parent, with no `updated_since`: `/v2/invoices/{id}/payments` for every invoice the run fetched, and `/v2/users/{id}/cost_rates` for every user the mirror holds or the run fetched. Recording a payment changes its invoice's `due_amount`, so the invoice comes back in the same run. A cost-rate change may not touch its user, so every user's cost rates are asked for on every run. Each record gets its parent's id (`invoice_id`, `user_id`), and cost rates their user's slug. The company record is not synced: a full export writes it.
- **Watermark.** The mirror's `export-runs` sheet holds one record per run: `run_id`, `started_at`, `finished_at`, `mode` (`full` or `since`), `updated_since` when one was used, and `fetched` and `api_total_entries` per API resource and `changed` per sheet. The next run asks for records updated since the latest run's `started_at`, less a safety margin (`--margin`, default 300 seconds), so a record that changed while a run was fetching is fetched again. `--since` overrides it. With no run record and no `--since`, the first run fetches everything.
- **Same shape as the mirror.** Records are reshaped as the mirror stores them: nested objects flattened to `parent_child` keys, arrays kept as arrays of flattened objects, nulls dropped. Users keep the slug the mirror gave them; a new user gets first-last, with `-<id>` when that is taken; time entries carry `user_slug`.
- **Loading.** Each sheet is one `gitsheets-axi upsert --branch <name>` by vendor id: one commit, or none when nothing changed. A record whose path moved (an edited `spent_date`) has its old file removed in a second commit for that sheet. Then `validate-mirror.sh` checks the branch; if it no longer validates, the run exits 1 and writes no run record, so the next run fetches the same window again. Otherwise the run record is committed. A run that changed nothing commits only its run record, which is the watermark.
- **Deletions are never guessed.** Harvest's list endpoints do not report deleted records, so a sync never deletes. `--reconcile` does not cover payments or cost rates. `--reconcile <sheet>` lists every id Harvest returns for the sheet, in a window for the dated sheets (time entries and expenses by `spent_date`, invoices and estimates by `issue_date`, with `--from` and `--to`), and reports the mirror's records in the same window that Harvest no longer returns. It writes nothing and exits 1 when it finds any. With `--remove` it asks Harvest for each of them by id and takes out of the mirror the ones Harvest answers 404 for, in one commit. One that still exists (its date moved out of the window) is kept and named, and an empty answer from Harvest removes nothing. Run a sync first.
- **`--dry-run`** fetches (GET only) and prints per sheet how many records were fetched and how many an upsert would change or move. It writes nothing.
- **Testing without the network** (the shared library's stub mode). `HARVEST_SYNC_STUB=<dir>` answers each request from `<dir>/<resource>/page-<n>.json` (for a child list, `<dir>/invoices/<id>/payments/` or `<dir>/users/<id>/cost_rates/`), or with the status in `page-<n>.status`. `tests/test_harvest_sync.sh` builds those pages from the fixture and proves pagination, flattening, idempotence, the watermark, the child lists, an in-place update, a move, dry run, failure on a bad status and reconcile.

The mirror needs an `export-runs` sheet config; `tests/fixture/.gitsheets/export-runs.toml` is one.

## The mapping scripts

- `harvest_to_timesheet.py` validates a mirror with `validate-mirror.sh`, then reads it at one branch (default `HEAD`) from git objects, never the working tree, and writes one JSON Lines file per sheet (people, clients, projects, tasks, time entries, customers, invoices), plus `report.json` with counts and `skipped.jsonl`, one line for each consumed mirror record it left out, with the reason. A mirror that does not validate is refused: it exits non-zero and writes nothing. Its `build()` does the mapping in memory and returns the records and report, for checks that must not write records anywhere.
- `load.sh` writes those records through gitsheets into a new timesheet repository (`<out-dir>/repo`) and a new ledger repository (`<out-dir>/ledger`). It refuses to load over either when it exists. Every record is checked against the contracts and the references, and the totals are computed.
- `compare.sh` checks the result against the mirror: entries skipped by reason, and entries and minutes year by year, with the drift that rounding to whole minutes caused.
- `backtest_invoices.py` compares every mapped invoice with Harvest's own (`--mirror`), and drafts each invoice from the imported time at each entry's billed rate (`--all`, or `--month`) to count how many come out the same. Billed time is never priced from Rate records. It prints counts only.
- `tests/test_reimport.sh` runs all of it on a small invented mirror, including a refused mirror and a re-import after a rename. `tests/test_import.sh` runs an import against work done in the workspace: moved, deleted, edited and app-made entries.

```console
python3 -I mappings/harvest/harvest_to_timesheet.py <mirror-repo> <out-dir> [--branch <name>] [--negative-hours carry|refuse]
mappings/harvest/load.sh <out-dir> [--pdfs <mirror-repo> [--branch <name>]]
mappings/harvest/compare.sh <out-dir>
python3 -I mappings/harvest/backtest_invoices.py <out-dir>/repo <out-dir>/ledger --mirror <mirror-repo> [--branch <name>] --all
```

`harvest_to_timesheet.py` and `compare.sh` use `gitsheets-axi` (set `SHEETS_AXI` to override) and `load.sh` uses `gitsheets` (set `SHEETS_CLI`). Reference checking needs gitsheets 2.17 or later, and the kit needs gitsheets and gitsheets-axi 2.22 or later (`import` uses only `gitsheets-axi`): `SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi"`.

**Deterministic.** The mapping reads records in sorted path order and depends on nothing but its inputs, so the same mirror commit gives byte-identical output.

## Importing again

```console
$ python3 -I sync/run.py import harvest <workspace> --source harvest \
    --mirror-repo <mirror-repo> --mirror <branch> [--base <commit>] --dry-run
```

Run it with `--dry-run`, read the report, then run it without. The rule is in [specs/sync-modules.md](../../specs/sync-modules.md), *Bringing records in*. In short:

- **Ids are kept.** A record whose `origin` is already in the workspace keeps its id, so a project, client or task renamed in Harvest changes its `name`, never its id or its file. New records get ids that no record there has, imported or not.
- **An entry whose date changed is moved**, not added again.
- **Edits made in the workspace stay.** Harvest's changes to other fields of the same record come in. Where both changed the same field, or one changed an entry's minutes and the other its billing, the record is left alone and reported, by every run until it is settled.
- **Entries deleted in Harvest are listed**, and deleted with `--apply-deletions` unless they were edited here. They must leave the mirror first (`sync.sh --reconcile <sheet> --remove`).
- **Entries made in the workspace are never touched.**
- **The same import twice changes nothing.**

The workspace remembers the mirror commit in `.sync/imports/harvest.toml`. One filled by an older import has no such file: give `--base`, the mirror commit it was filled from, once. A dry run with the right base reports `0 conflicts`, and as `local edits kept` only what people really edited. If it reports many, the base is wrong.

Import moves the working branch and leaves files on disk alone. If the branch is checked out and had no changes of its own, `git read-tree -m -u <old commit> HEAD` brings the files up to date, removing those that moved. (`git checkout HEAD -- .` leaves the old files behind.)

Invoice PDFs are not attached by an import ([#11](https://github.com/JarvusInnovations/gitsheets-kits/issues/11)); attachments already in the workspace stay with their records.

## The mirror it reads

One TOML file per Harvest API object, with nested objects flattened to top-level fields (`project: {id, name}` becomes `project_id`, `project_name`; `user_assignment: {hourly_rate}` becomes `user_assignment_hourly_rate`) and fields the API returned as null left out. The mirror carries its sheet configs in `.gitsheets/` (see `tests/fixture/.gitsheets/`), and the mapping finds each sheet's files from its `root`:

```text
users/<slug>.toml
clients/<id>.toml
projects/<client_id>/<id>.toml
tasks/<id>.toml
time-entries/<user_slug>/<YYYY>/<MM>/<DD>/<id>.toml
invoices/<YYYY>/<id>.toml          (line_items inside; the PDF at invoices/<YYYY>/<id>/invoice.pdf)
invoice-payments/<invoice_id>/<id>.toml
user-cost-rates/<user_slug>/<id>.toml
company/<account_id>.toml          (read for the account's currency)
expenses/<YYYY>/<MM>/<id>.toml, estimates/<YYYY>/<id>.toml   (validated, not mapped yet)
project-task-assignments/<project_id>/<id>.toml, project-user-assignments/<project_id>/<id>.toml   (each project's tasks, and today's rates; written by a full export and refreshed whole by every sync)
roles/   (not read)
export-runs/<run_id>.toml   (one per export or sync run: the watermark sync.sh reads; the mapping dates a rate changed on re-import by the latest)
```

## Keys

| Record | `id` | `origin` |
| --- | --- | --- |
| Person | The mirror's user `slug`; without one, the first and last name as a slug | `harvest:users/<id>` |
| Client (and ledger customer) | The client name as a slug | `harvest:clients/<id>` |
| Project | The project name as a slug | `harvest:projects/<id>` |
| Task | The task name as a slug | `harvest:tasks/<id>` |
| Time entry | `harvest-<id>` | `harvest:time_entries/<id>` |
| Rate (starting price list) | `harvest-p<project>[-t<task>\|-u<user>]`, plus `-<yyyymmdd>` for a rate changed on re-import | `harvest:projects/<id>[/task_assignments/<id>\|/user_assignments/<id>]`, plus `@<starts_on>` for a changed rate |
| Cost rate (an item of the person's `cost_rates`) | none | `harvest:users/<user_id>/cost_rates/<id>` |
| Invoice | The invoice number as a slug | `harvest:invoices/<id>` |

Slugs are lowercase ASCII words joined by hyphens, at most 60 characters, cut at a word boundary. When two records produce the same slug, the one with the lowest Harvest id keeps it and the others get `-<harvest id>` appended. Lowest id first means adding a namesake later never renames an existing record. With `--existing`, existing ids always win.

The `origin` path is Harvest's own API resource name, so `harvest:time_entries/123` reads as `GET /v2/time_entries/123`.

## Time entries

| Harvest field | Timesheet field | Transform |
| --- | --- | --- |
| `id` | `id`, `origin` | `harvest-<id>`; `harvest:time_entries/<id>` |
| `user_id` | `person` | The person key of that user |
| `spent_date` | `date` | Unchanged (`YYYY-MM-DD`) |
| `hours` | `minutes` | `hours × 60`, rounded half up to a whole minute (away from zero for negative hours). Only the raw `hours` is read. |
| `project_id`, `task_id` | `project`, `task` | The project and task keys |
| `notes` | `notes` | Unchanged, byte for byte; left out when empty |
| `billable` | `billable` | Unchanged |
| `is_billed` | `billed` | Unchanged, on every entry, `true` or `false`. A field of the billing extension (`gitsheets.io/timesheet/time-entry-billing/v1`), which the imported timesheet's `time-entries` sheet adopts beside the core contract. Billed with no `invoice_id` (marked billed by hand) maps to `billed = true` with no `invoice`, which the extension defines as billed outside any invoice record. |
| `invoice_id` | `invoice` | Billing extension. The ledger invoice's id; for an invoice that is not mapped (one with no lines), `harvest:invoices/<id>` |
| `billable_rate`, on a billed entry | `billed_rate` | Billing extension. `amount` in cents, unchanged; `currency` is the entry's `client_currency`, or its client's. Only on entries with `is_billed = true` (below, *Billable rates*). |
| `approval_status` | `x_harvest.approval_status` | Kept as an extension: approval is not in the contract |
| `is_locked`, `locked_reason` | `x_harvest.is_locked`, `x_harvest.locked_reason` | Kept as an extension |
| `started_time`, `ended_time` | `x_harvest.started_time`, `x_harvest.ended_time` | Wall-clock times with no date or zone, so they cannot become `start` and `end` |
| `external_reference_*` | `x_harvest.external_reference` | `service`, `id`, `group_id`, `account_id`, `permalink` |
| `created_at`, `updated_at` | `x_harvest.created_at`, `x_harvest.updated_at` | Kept as an extension |

**Dropped from time entries, and where the information lives instead:**

| Harvest field | Where it is kept |
| --- | --- |
| `billable_rate`, on an entry that is not billed | The mirror, through `origin`. A later import carries it once the entry is billed (below). |
| `rounded_hours`, `hours_without_timer` | The mirror, through `origin`. `rounded_hours` is never read: Harvest recomputes it from the account's current rounding setting, so it is not a fact about the entry. |
| `cost_rate` | The person's `cost_rates`, built from `user-cost-rates`. The stamp is only checked against them (below). |
| `task_assignment_hourly_rate`, `user_assignment_hourly_rate`, `budgeted`, `*_budget` | The mirror, through `origin`: today's assignment rates and budgets are out of scope |
| `client_id`, `client_name`, `client_currency` | The project's `client`, and the client record |
| `project_name`, `project_code`, `task_name`, `user_name`, `user_slug` | The project, task and person records |
| `invoice_number` | The invoice record |
| `is_closed` | `x_harvest.approval_status` (it equals approved) |
| `is_explicitly_locked` | Nowhere: one value throughout |
| `task_assignment_*`, `user_assignment_*` | The mirror. A project's `tasks` and the starting rates come from the assignment records themselves, not from these copies. |

**Entries that are not mapped,** each counted in `report.json` under `time_entries.skipped`, with their raw hours × 60:

| Reason | What it means |
| --- | --- |
| `timer_running` | `is_running = true`: a timer is still open, so the time is not finished. The Timesheet holds finished entries only. |
| `zero_hours` | `hours = 0`. The contract has no zero-minute entries. |
| `rounds_to_zero_minutes` | Under half a minute of raw hours, which rounds to zero. |
| `negative_hours_refused` | Only with `--negative-hours refuse`; the Harvest ids are listed in `refused_negative_hours_ids`. |
| `person_missing`, `project_missing` | The user or project the entry names is not in the mirror. Every time entry must name a project. |

**Negative hours** are carried as negative minutes by default (`--negative-hours carry`), so the Timesheet's totals and Harvest's agree, and so do the invoices that billed them. They have no `corrects` link, which the contract allows for imported time. `--negative-hours refuse` leaves them out instead and lists their ids.

**Rounding drift.** `report.json` gives the mirror's raw hours × 60 for all entries and for the mapped ones, the mapped minutes, and the net and absolute difference rounding made (`rounding_drift_net_minutes`, `rounding_drift_abs_minutes`).

**No done-through records are made.** Harvest has no fact that says a person's time is finished up to a date (approval and locks are not that), so the mapping never invents one.

## People, clients, projects and tasks

| Harvest | Timesheet | Transform |
| --- | --- | --- |
| user `first_name` + `last_name`, `email`, `is_active` | person `name`, `email`, `active` | Name joined with a space |
| user `timezone` | person `timezone` | Rails zone name to IANA. An unknown name is left out and kept in `x_harvest.timezone`. |
| user `is_contractor`, `weekly_capacity` | `x_harvest.is_contractor`, `x_harvest.weekly_capacity_seconds` | Extension (Harvest keeps capacity in seconds) |
| user `default_hourly_rate`, `cost_rate`, roles, permissions, avatar, calendar, telephone | (dropped) | Today's values only, and app settings. Cost rates come from the dated history instead (below). |
| client `name`, `is_active` | client `name`, `active`; also a ledger customer with the same key, `name` and `active` | The client names no `customer`: it is billed as the customer with its own id |
| client `currency` | client `x_harvest.currency`; customer `currency` | |
| client `address` | `x_harvest.address`, on the client and the customer | Harvest keeps one free-text field; splitting it into the customer's `billing_address` would be parsing, not copying |
| project `name`, `code`, `is_active`, `starts_on`, `ends_on`, `is_billable` | `name`, `code`, `active`, `starts_on`, `ends_on`, `billable` | |
| project `client_id` | project `client` | The client key |
| project `bill_by`, `is_fixed_fee`, `fee`, `budget_by`, `budget`, `cost_budget`, `budget_is_monthly` | `billing` | See *Project billing* below |
| project `notes`, `bill_by`, `is_fixed_fee`, `budget_by` | `x_harvest.*` | Extension, unchanged |
| project `budget`, `cost_budget` when `budget_by` is `person`, `task` or `task_fees`; `cost_budget_include_expenses` when it is `project_cost` | `x_harvest.*` | Budgets the kit's budget does not fit, kept as Harvest recorded them |
| project `hourly_rate` | a Rate record, on active projects billed by project | See *Starting price list* below |
| task assignment `project_id`, `task_id`, `is_active` | project `tasks` | The ids of the tasks assigned to the project, each once, sorted. Only assignments with `is_active = true`. See *Task lists* below |
| task assignment `billable`, `budget` | (dropped) | They stay in the mirror. Its `hourly_rate` is read for the starting price list only |
| task `name`, `is_active`, `billable_by_default` | `name`, `active`, `billable` | Tasks are shared (no `project`); which projects offer them is on the project |

### Task lists

Harvest ties tasks to projects many to many, through task assignments. The mapping turns the active ones into the project's `tasks`, a plain list of task ids.

- **The assignment's own `is_active` decides.** Whether the task itself is archived stays on the task (`active`), and a tool does not offer an archived task even when it is listed.
- **A project with no active assignment gets no `tasks` field,** so a tool offers the shared tasks there.
- **Every listed id is a task the mapping also produced;** it stops with an error otherwise. An assignment whose task is not in the mirror, or was deleted in the workspace, is left out and counted.
- **A workspace filled before this existed** gains the lists at its next reconcile or import, even when the mirror has not moved. Other edits to the same project stay. If someone already wrote a different list on a project, that project is reported as a conflict and left alone.
- **To have the ids checked,** the workspace's `.gitsheets/projects.toml` needs the reference the example declares: `[gitsheet.fields.tasks]` with `reference = { sheet = 'tasks' }`. Changing that file makes the rollups stale, so recompute them with `gitsheets-axi rollup`.

## Billable rates

Harvest stamps a billable rate on each billable entry (`billable_rate`). It assigns rates by person, by task or by project, and any of those can change over time, so the stamps do not determine one set of rate rules. The mapping does not try to rebuild one, and makes no Rate records from the stamps. Why: [0002](../../specs/decisions/0002-rate-on-the-invoice-line.md).

- **A billed entry keeps its stamp as data.** On an entry with `is_billed = true`, the stamp is copied unchanged into the billing extension's `billed_rate`: `amount` in cents, and `currency` from the entry's `client_currency` (or its client's). Harvest's invoice lines do not say which entries they cover, so this is the only record of the rate a billed entry was charged at.
- **A stamp on time not yet billed is not carried.** Time not yet billed is priced from the Rate records an organisation keeps itself, and `billed_rate` is valid only on billed time. The stamp stays in the mirror; once Harvest bills the entry, the next import carries it.
- **No rates from stamps.** Rate records are the organisation's own price list for time not yet billed, not a reconstruction of history. The only ones the mapping makes are today's configured rates (below).

The report counts `billed_rate_carried`, `billed_entry_without_stamped_rate`, `stamped_rate_on_unbilled_entry_not_carried` and `stamped_rate_without_currency`.

### What the data cannot tell us about billable rates

- **The rules that set a rate.** A stamp says what one entry was charged at, not why. The rates on Harvest's project, assignment and user records hold only today's value.
- **The rate of billed time with no stamp.** A billed entry Harvest stamped no rate on has no rate in the kit: its invoice's lines do not list it.
- **History of a person's default rate.** Harvest keeps one (`/v2/users/{id}/billable_rates`), but the mirror does not export it, so the mapping does not read it.
- **Rates by role.** A Harvest role is a name and a list of users, with no rate.

## Starting price list

The rates Harvest is configured with today are copied, as they stand, into Rate records. This is Harvest's current configuration, not anything derived from the stamps on entries, and these rates price only time not yet billed.

| Project's `bill_by` | Rate record scope | Amount from |
| --- | --- | --- |
| `Project` | `project` | the project's `hourly_rate` |
| `Tasks` | `project` and `task` | each task assignment's `hourly_rate` |
| `People` | `project` and `person` | each user assignment's `hourly_rate`, or the user's `default_hourly_rate` when the assignment has `use_default_rates = true` |
| `none` | none | |

- **Active projects only.** An archived project gets none (`starting_rates_skipped_archived_project`). Every assignment of an active project is read, active or not.
- **No `starts_on`: since always.** That is how Harvest works: it would price the same unbilled time at its current rate today. A rate the organisation adds itself later carries its own `starts_on` and takes over from that date, by the lookup rule.
- `currency` is the project's client's; `origin` names the project or assignment.
- **Re-import** adds a record only for a rate Harvest changed since the last import. A rate changed only in the workspace is left as it is (`starting_rate_unchanged_in_harvest_differs_here`), and one changed on both sides is a conflict (`starting_rate_changed_on_both_sides`). The changed rate starts on the date of the mirror's latest export run (`export-runs`), never the clock, and its `id` and `origin` end in that date.

## Project billing

| Harvest | `billing` |
| --- | --- |
| `is_fixed_fee = true` | `method = "fixed_fee"`, `fee` from `fee` in cents in the company's currency; with no `fee`, no `fee` (`project_fixed_fee_without_fee`) |
| otherwise `bill_by` `Project`, `Tasks` or `People` | `method = "hourly"` |
| otherwise `bill_by` `none` | `method = "none"` |
| `budget_by = "project"` | `budget.minutes`: `budget` hours times 60, rounded half up |
| `budget_by = "project_cost"` | `budget.amount` and `budget.currency`: `cost_budget` in cents, in the company's currency |
| `budget_is_monthly` | `budget.period`: `month` when true, otherwise `project` |

Per-person, per-task and task-fee budgets do not fit the kit's budget: they stay in `x_harvest` with `bill_by`, as Harvest recorded them, and are counted (`project_budget_by_*_kept_in_x_harvest`). A project whose method would contradict its `billable` gets no `billing` table (`project_billing_contradicts_billable_left_out`).

## Cost rates

Harvest's cost-rate history becomes the `cost_rates` list on the mapped person, in Harvest id order:

| Harvest | `cost_rates` item | Transform |
| --- | --- | --- |
| `id`, `user_id` | `origin`; the person it goes on | `harvest:users/<user_id>/cost_rates/<id>`; the person mapped from `user_id` |
| `amount` | `amount` | Cents |
| the company's `currency` | `currency` | Harvest's cost rates carry none. Without a company record no cost rate is mapped, and `cost_rate_without_account_currency` counts them. |
| `start_date`, `end_date` | `starts_on`, `ends_on` | When present: Harvest's dated history, kept as it is. The first has no `start_date`. |
| `created_at`, `updated_at` | `x_harvest.*` | |

Each time entry also carries the cost rate Harvest stamped on it when it was saved. The mapping looks up every entry's cost rate in the person's history and counts how often it gets the stamp back (`cost_check_*`). The history can be edited after the fact, so the two can disagree.

## The rates on every entry

`report.json` has `rate_lookup`: for every mapped entry, what the rate rules (`tools/rates.py`) give. Billed entries are counted by where their rate comes from (the invoice line, which Harvest imports never have; the entry's `billed_rate`; or unknown). Billable entries not yet billed are counted by the billable lookup over the starting price list, overall and on active projects (`billable_rate_on_active_projects`). Every entry is counted by its cost rate. It also counts the people with cost rates and their items. `tools/check_rates.py` gives the same counts from the loaded timesheet.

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
| `line_items` | `lines` | `description`, `quantity`; `unit` is `hour` for Service lines, `each` otherwise; `unit_price` → `unit_amount` and `amount` in cents; `project_id` → `project`; `kind` → `x_harvest_kind`. Quantities, unit prices and amounts are Harvest's frozen values, never recomputed from minutes. |
| `discount_amount` | a negative line, "Discount" | So that subtotal plus tax is the total |
| `tax_amount` + `tax2_amount` | `tax` | Cents |
| `amount` | `total` | Cents; `subtotal` is the sum of the lines |
| `amount` < 0 | `kind = "credit"` | Harvest has no credit-note type: an invoice with a negative total is one. Its lines keep their negative frozen amounts. Harvest records no invoice a credit offsets (its `retainer_id` names a retainer, not an invoice), so `credits` is never set. |
| `state` | `status`; `x_harvest.state` | `draft` stays `draft`; `open`, `paid` and `closed` were issued, so they are `sent`. The ledger stores no paid state, so `paid_date` goes to `x_harvest.paid_on`. |
| `subject`, `purchase_order`, `payment_term`, `retainer_id`, `estimate_id`, timestamps | `x_harvest.*` | |
| the PDF | attachment `invoice.pdf` | With `load.sh --pdfs <mirror-repo>` |

**Time entries and lines.** Harvest records which invoice billed an entry (`invoice_id`), never which line. So the mapping says exactly that: each time entry names its invoice (billing extension), and each invoice carries its frozen lines, and nothing ties an entry to a line. Lines never get `time_entries` from this mapping. That field stays in the Invoice contract for a producer that knows, at billing time, which entries each line bills. Why: [0001](../../specs/decisions/0001-billing-as-an-extension-contract.md).

## Payments

Not mapped. A payment will be recorded as a line on a transaction that settles the invoice, once the ledger has a transaction contract. Until then the mirror is where to see whether an invoice is paid: its `state` and `due_amount` in `invoices`, and each payment in `invoice-payments`. The ledger's invoice never stores a paid state of its own, and `x_harvest.state` and `x_harvest.paid_on` on it are copies of what Harvest's invoice says.

An earlier version of the kit mapped payments to a `payments` sheet. An import or reconcile no longer touches records it left in a workspace; delete the sheet and its config by hand.

A Harvest invoice that is `closed` with money still due was written off. The ledger keeps it as sent, because nothing in the data records the write-off.

## What does not map cleanly

`report.json` counts each of these:

| Count key | What it means |
| --- | --- |
| `negative_hours_carried_as_negative_minutes` | Entries with negative hours, carried as negative `minutes`; they have no `corrects` link, which the contract allows |
| `over_24_hours` | Kept as they are: the contract sets no upper limit |
| `hours_not_whole_minutes` | Entries whose raw hours were rounded to a whole minute |
| `billed_without_invoice` | Billed by hand in Harvest: `billed = true` and no `invoice` |
| `locked_for_other_reasons` | Locked in Harvest by an archived project or a closed period, not by approval or billing; kept in `x_harvest.is_locked` |
| `billed_rate_carried`, `billed_entry_without_stamped_rate` | Billed entries that carry Harvest's stamped rate as `billed_rate`, and billed entries with no stamp (their rate is unknown) |
| `stamped_rate_on_unbilled_entry_not_carried`, `stamped_rate_without_currency` | Stamps left out: the entry is not billed, or no currency was found for it |
| `invoice_credit_notes_mapped` | Harvest invoices with a negative total, mapped as credit notes (`kind = "credit"`) |
| `cost_rate_without_account_currency`, `cost_rate_person_missing` | Cost rates left out: no company record, or their user is not in the mirror |
| `cost_check_*` | How often the cost-rate history gives back the cost rate stamped on an entry |
| `line_unit_price_not_whole_cents` | Lines whose unit price has fractions of a cent; `unit_amount` is rounded, `amount` stays exact |
| `*_key_collisions`, `key_shortened_from_long_name` | Keys that got a suffix, or were shortened |
| `project_with_task_list`, `project_without_task_list` | Projects that got a `tasks` list, and those with no active assignment |
| `task_assignment_inactive_not_listed`, `task_assignment_task_missing`, `task_assignment_task_deleted_here` | Task assignments no list holds, by reason |
| `entry_task_missing`, `project_client_missing`, `entry_client_differs_from_project_client` | References the mirror cannot resolve |

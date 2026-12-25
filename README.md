# gitsheets kits

Ready-made record formats ("contracts") for [gitsheets](https://github.com/JarvusInnovations/gitsheets), with an example repository and importers for each.

The first kit is **Timesheet**: a small, vendor-neutral format a team can run its time tracking on.

> Status: draft. Nothing here is published yet. Version `v1` of each contract may still change until it is released; after release it never changes, and a change becomes `v2`.

## What is in this repository

| Folder | What it holds |
| --- | --- |
| `contracts/` | The Timesheet contracts, one file per kind of record, in the exact form gitsheets stores them. |
| `timesheet/` | An example timesheet repository: sheet settings, sample records, and monthly and yearly totals. |
| `mappings/harvest/` | How Harvest data maps into the Timesheet format, and a script that does it. |
| `scripts/validate.sh` | Checks the example with gitsheets, and shows that bad records are refused. |
| `tools/` | Scripts that rebuild the contract files and the example. |

## The Timesheet format in plain language

A timesheet is five kinds of record. Each record is one small text file.

| Record | What it is | Must have | May have |
| --- | --- | --- | --- |
| **Time entry** | One block of time one person spent on one day. | `id`, `person`, `date`, and `seconds` (unless a timer is still running) | `project`, `task`, `notes`, `billable`, `start`, `end`, `tags`, `status`, `billed`, `invoice`, `corrects`, `origin` |
| **Person** | Someone who records time. | `id`, `name` | `email`, `timezone`, `active`, `origin` |
| **Client** | An organisation the work is for. | `id`, `name` | `active`, `origin` |
| **Project** | A body of work time is recorded against. | `id`, `name` | `client`, `code`, `billable`, `starts_on`, `ends_on`, `active`, `origin` |
| **Task** | A kind of work, such as Design or Meetings. | `id`, `name` | `project`, `billable`, `active`, `origin` |

Here is a time entry. Ana spent three hours on design for the website rebuild on 4 January 2027. It has been approved and billed:

```toml
billable = true
billed = true
date = "2027-01-04"
id = "01jgx3m4k8w5r7t2v9b6n0c1d3"
invoice = "INV-1001"
notes = "Homepage layout, second round"
person = "ana"
project = "acme-website-rebuild"
seconds = 10800
status = "approved"
task = "design"
```

### How each part works

**Time is counted in seconds.** One hour is `3600`, a quarter hour is `900`. Whole seconds add up exactly, so totals never drift. They can also hold any figure another tracker produces, such as Harvest's hundredths of an hour (36 seconds each) or Toggl's seconds. Apps show hours; the file keeps seconds.

**Start and end times are optional.** Many people enter "2 hours on Tuesday" and never use a timer, so `seconds` is what counts. If an app also knows when the work started and stopped, it records `start` and `end`, with the time zone offset: `2027-01-05T22:30:00-05:00`. `seconds` can be less than end minus start, to leave out breaks.

**A running timer** is an entry with `start` and no `end`. While it runs it may leave out `seconds`. When the timer stops, the app adds `end` and `seconds`.

**The date is the person's own day.** `date` is the day the time counts toward, in the person's local time. Work that runs past midnight counts toward the day it started. Time entries are filed by person and date, for example `time-entries/ana/2027/01/04/<id>.toml`, so each person's week is one folder.

**Billable is a yes or no.** `billable = true` means this time may be charged to a client. The format does not hold rates, prices or budgets. Those belong to your billing system, or to a later, separate contract.

**Review is a status.** `status` is `open` (the default), `submitted`, `approved` or `rejected`. `billed = true` marks time that is on an invoice, and `invoice` can say which one. Treat approved or billed entries as locked. To fix one, add a new entry with negative `seconds` and `corrects` set to the id of the entry it fixes, rather than editing history.

**Identity.** Every record has an `id` that never changes and is never reused. People, clients, projects and tasks use short readable ids (`ana`, `acme-website-rebuild`). Time entries use a generated id, normally a lowercase [ULID](https://github.com/ulid/spec). Time entries name their person, project and task by those ids, and gitsheets refuses an entry that names a record that does not exist.

**Where a record came from.** A record imported from another system keeps `origin`, written as the system name, a colon, and that system's id: `harvest:time_entries/1690432003`. Importing again finds the record by its `origin` instead of making a duplicate.

**Tasks can be shared or belong to one project.** A task with no `project` can be used on any project. A task with a `project` belongs to that project only.

### What is left open

The contract is a minimum. Your records may carry any other fields you need, and gitsheets will keep them. Rules that only matter to your organisation, such as "every entry must have a project", go in your own sheet settings, not in the contract.

**Name your own fields with an `x_` prefix**, so that a later version of the contract can never use the same name for something else:

```toml
x_acme_cost_center = "operations"   # one field of your own

[x_harvest]                         # or a group of fields, one group per source
created_at = "2026-12-14T17:02:11Z"
rounded_hours = 1.5
```

Use `x_<your-name>_<field>` for a single field, or a `[x_<your-name>]` group for several.

### What is deliberately not in v1

- Rates, amounts, currencies, budgets and invoices, beyond the `billed` flag and an `invoice` reference
- Who may see or edit what (permissions)
- Which people and tasks are allowed on which project (assignments)
- Locked periods ("everything before 1 March is closed"): treat these as settings of your app for now
- Rounding: store the real time; round when you report or invoice

## Using the example

The example repository is in `timesheet/`. Its `.gitsheets/` folder holds the settings for each sheet, and `.gitsheets/contracts/` holds copies of the contracts it follows. The copies are byte for byte the same as the files in `contracts/`.

The `time-entries-monthly` and `time-entries-yearly` sheets hold totals per person. gitsheets computes them on every commit, so they are never edited by hand.

To check everything:

```console
scripts/validate.sh
```

This needs `gitsheets-axi`. The check that refuses entries for unknown people needs gitsheets 2.17 or later. To run it with the latest release without installing it:

```console
SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" scripts/validate.sh
```

To start your own timesheet repository, copy `timesheet/.gitsheets/` into a new git repository and add records with `gitsheets upsert` or `gitsheets-axi upsert`.

## Contract names

| Contract | Name | File |
| --- | --- | --- |
| Time entry | `gitsheets.io/timesheet/time-entry/v1` | `contracts/gitsheets.io/timesheet/time-entry/v1.toml` |
| Person | `gitsheets.io/timesheet/person/v1` | `contracts/gitsheets.io/timesheet/person/v1.toml` |
| Client | `gitsheets.io/timesheet/client/v1` | `contracts/gitsheets.io/timesheet/client/v1.toml` |
| Project | `gitsheets.io/timesheet/project/v1` | `contracts/gitsheets.io/timesheet/project/v1.toml` |
| Task | `gitsheets.io/timesheet/task/v1` | `contracts/gitsheets.io/timesheet/task/v1.toml` |

A sheet says it follows a contract with `implements = ['gitsheets.io/timesheet/time-entry/v1']` in its settings. Every record it saves must then match the contract.

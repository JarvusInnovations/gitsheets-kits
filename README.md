# gitsheets kits

Ready-made record formats ("contracts") for [gitsheets](https://www.npmjs.com/package/gitsheets), with example repositories and importers.

There are two kits:

- **Timesheet**: a small, vendor-neutral format a team can run its time tracking on, with billable rates for pricing it and cost rates, on each person, for what it costs.
- **Ledger**: the core fields of an invoice, for the one place that keeps every invoice, whoever produced it, the customers it bills, and the payments that settle them.

> Status: draft. Nothing here is published yet. Version `v1` of each contract may still change until it is released; after release it never changes, and a change becomes `v2`.

## What is in this repository

| Folder | What it holds |
| --- | --- |
| `contracts/` | The contracts, one file per kind of record, in the exact form gitsheets stores them. `contracts/harvestapp.com/` holds thin contracts for Harvest's own records. |
| `timesheet/` | An example timesheet repository: settings, sample records, and monthly and yearly totals. |
| `ledger/` | An example ledger repository holding its customers, one invoice drafted from the timesheet, and the two payments that settle it. |
| `mappings/harvest/` | The Harvest sync module: keeping a mirror of Harvest's records up to date, validating it, the scripts that map it, and a back-test. |
| `mappings/xero/` | The Xero sync module: a raw mirror of one Xero organisation, straight from its API. It maps nothing. |
| `sync/` | The sync module interface: the manifest schema, the shared library and the runner that runs any module. |
| `scripts/validate.sh` | Checks both examples with gitsheets, and shows that bad records are refused. |
| `specs/`, `plans/` | What must be true of a contract and its mapping, and the record of each piece of work that built it. |
| `tools/` | A reference invoice producer, the accept step, the done-through, billing, payment and rate checks, the rate rules, and scripts that rebuild the contracts and examples. |
| `tests/` | Tests for those checks and the invoice producer, a markdown sheet implementing the time-entry contract, the Harvest mirror validator, and the sync library and runner (with invented test-double modules in `tests/sync-modules/`). |

## The Timesheet format in plain language

A timesheet is made of these records. Each record is one small text file.

| Record | What it is | Must have | May have |
| --- | --- | --- | --- |
| **Time entry** | One finished block of time one person spent on one day, on one project. | `id`, `person`, `date`, `minutes`, `project` | `task`, `notes`, `billable`, `start`, `end`, `tags`, `corrects`, `origin`; with the billing extension, `billed`, `invoice` and `billed_rate` |
| **Person** | Someone who records time. | `id`, `name` | `email`, `timezone`, `cost_rates`, `active`, `origin` |
| **Client** | An organisation the work is for. | `id`, `name` | `customer`, `active`, `origin` |
| **Project** | A body of work time is recorded against. | `id`, `name` | `client`, `code`, `billable`, `starts_on`, `ends_on`, `billing`, `active`, `origin` |
| **Task** | A kind of work, such as Design or Meetings. | `id`, `name` | `project`, `billable`, `active`, `origin` |
| **Done through** (optional) | The date up to which one person's time is finished. | `person`, `through` | `updated_at`, `origin` |
| **Rate** | What an hour of billable time not yet billed is charged at. | `id`, `amount`, `currency` | `project`, `task`, `person`, `starts_on`, `ends_on`, `notes`, `origin` |

A person's **cost rates**, what an hour of their time costs the organisation, are a dated list on the person record (below).

Here is a time entry. Ana spent three hours on design for the website rebuild on 4 January 2027, and it has been billed on invoice 2027-001 (the last two fields come from the billing extension, below):

```toml
billable = true
billed = true
date = "2027-01-04"
id = "01jgx3m4k8w5r7t2v9b6n0c1d3"
invoice = "2027-001"
notes = "Homepage layout, second round"
person = "ana"
project = "acme-website-rebuild"
minutes = 180
task = "design"
```

### How each part works

**Time is counted in whole minutes.** One hour is `60`, a quarter hour is `15`. Whole numbers add up exactly. Apps show hours; the file keeps minutes. An importer from a tracker that keeps finer figures rounds each entry to the nearest minute (Harvest's hundredths of an hour are 36 seconds each) and reports how far its totals moved. Not seconds or decimal hours, because nobody invoices by the second, and two-decimal hours settle onto whole minutes after one conversion.

**Every entry names a project.** `project` is required. Not optional, because then some time could not be totalled by project. `task` is optional.

**Every entry is finished.** `minutes` is always there and is never zero. A running timer is not an entry: the timer app keeps its own state while the clock runs and writes the entry when it stops. Not a running timer, because a running timer is an ancillary feature of an app's interface, not part of a timesheet record.

**Start and end times are optional.** Many people enter "2 hours on Tuesday", so `minutes` is what counts. An app that knows when the work began and stopped can add `start` and `end`, with the time zone offset: `2027-01-05T22:30:00-05:00`. `minutes` can be less than end minus start, to leave out breaks. `end` needs a `start`. A `start` on its own only says when the work began.

**The date is the person's own day.** `date` is the day the time counts toward, in the person's local time. Work that runs past midnight counts toward the day it started. Time entries are filed by person and date, for example `time-entries/ana/2027/01/04/<id>.toml`, so each person's week is one folder.

**Notes are written for the client.** `notes` is a short description of the work that can be given to the client as is: it may appear on an invoice line or in a progress report. Keep it to one line. Most notes run under 100 characters. In ten years of one real team's entries, the median note was 25 characters, nine in ten were under 80, and fewer than 2 in 100 were over 200. There is no limit in the contract, so imports never fail on a long note.

**Billable is a yes or no.** `billable = true` means this time may be charged to a client. What time not yet billed will be charged at lives in Rate records. What billed time was charged at lives on the invoice line that billed it (below, *The rate of billed time*).

**Corrections are new entries.** To fix time that should not be edited any more (finished, or billed), add a new entry with negative `minutes` and `corrects` set to the id of the entry it fixes. Negative minutes are only for corrections like this. `corrects` is recommended but not required, because time imported from elsewhere may carry corrections with no link. Negative minutes are not refused, because a real mirror of years of entries held a small number of negative entries, some slips and some deliberate credits against earlier time, and refusing them would lose real records; an importer may still be told to refuse them.

**Billing is an extension, not part of the entry.** The time-entry contract says who worked, when, how long, on what. Whether the time has been billed is a fact about billing, so it lives in a separate, optional contract, `gitsheets.io/timesheet/time-entry-billing/v1`, that a sheet adopts beside the core one:

```toml
# timesheet/.gitsheets/time-entries.toml
[gitsheet]
implements = ['gitsheets.io/timesheet/time-entry/v1', 'gitsheets.io/timesheet/time-entry-billing/v1']
```

gitsheets checks every record against both contracts. The extension adds three fields:

- `billed = true` marks time that has been billed. With `invoice`, it was billed on that invoice. Without `invoice`, it was billed outside any invoice record, for example marked billed by hand in the tracker it came from.
- `invoice` is the id of a ledger invoice record, or a `<system>:<id>` reference to an invoice kept elsewhere. It is only ever set together with `billed = true`.
- `billed_rate` is the rate the entry was billed at, as the system it was imported from recorded it: `amount` in whole cents and `currency`, as on a Rate record. Only importers write it, and only with `billed = true` (below, *The rate of billed time*).

A billed entry is not edited; fix it with a correcting entry. A sheet that does not track billing leaves the extension out, and the names `billed`, `invoice` and `billed_rate` stay reserved for it.

This is the pattern for any workflow that layers its own state onto time entries, such as approval or payroll export: a small contract of its own, adopted by the sheets that want it, so the core stays the same for everyone. Why: [0001](specs/decisions/0001-billing-as-an-extension-contract.md).

**Identity.** Every record has an `id` that never changes and is never reused. People, clients, projects and tasks use short readable ids (`ana`, `acme-website-rebuild`). Time entries use a generated id, normally a lowercase [ULID](https://github.com/ulid/spec). Time entries name their person, project and task by those ids, and gitsheets refuses an entry that names a record that does not exist.

**Where a record came from.** A record imported from another system keeps `origin`, a reference to the record it came from in that system's mirror (below, *Importing: sync modules*), such as `harvest:time_entries/1690432003`. Importing again finds the record by its `origin` and keeps its id, so a rename in the other system never moves or duplicates a record.

**Tasks can be shared or belong to one project.** A task with no `project` can be used on any project. A task with a `project` belongs to that project only.

### Done through

An entry can say how much time was spent, but not that time is finished. One small record per person says that:

```toml
# done-through/ana.toml
person = "ana"
through = "2027-01-05"
updated_at = "2027-01-06T09:10:00-05:00"
```

- **Every day up to and including `through` is finished** for that person. That includes days with no entries, which count as no time.
- **With no record, nothing is stated as finished.** That is never an error.
- **It is its own sheet**, `done-through/<person>.toml`, not a field on the person record, because the two are written differently. The person record is written rarely, by an administrator, and shared with other apps, while this date is moved by the person, or their agent, every week, and its check compares two commits.

**Rules a tool enforces.** JSON Schema checks one record at a time, so these are checked by `tools/check_done_through.py`, between two commits or against the working tree. Run it in CI:

1. `through` only moves forward.
2. No time entry dated on or before a person's `through` is added, changed or removed. The exceptions are a correcting entry (one with `corrects`), and the billing extension's fields `billed` and `invoice`, which accepting an invoice sets.
3. A period is complete for a person when their `through` is on or after its last day.
4. A billed entry (`billed = true`) is not changed or removed, whatever its date, except its billing fields (`billed`, `invoice`, `billed_rate`).

```console
$ python3 -I tools/check_done_through.py <repo> --from origin/main     # working tree against main
```

**What you can build on it:**

- **Submit through a date.** A person finishes their time up to any day, not only a week's end, by moving `through` forward in the same change as their last entries. A week is a shortcut: submit through Friday or Sunday.
- **Month close.** A month is closed when everyone's `through` is on or after its last day.
- **Invoice runs.** A producer can refuse a period someone has not finished: `tools/draft_invoices.py --require-done-through`.
- **Review, where you want it,** is a pull request that moves `through`. No status field is needed.

### Rates

A Rate record says what one hour of billable time is charged at, from a date, for a scope. Rate records are the price list an organisation keeps for time not yet billed: a producer prices a draft invoice line from them. They are never used to price time already billed, and they are not rebuilt from the history of what was billed. Why: [0002](specs/decisions/0002-rate-on-the-invoice-line.md). An importer may seed the list with the rates the source is configured with today, copied as they stand and with no `starts_on` (since always), as the source itself would apply them; those also price only time not yet billed, and a rate the organisation adds later takes over from its own `starts_on`.

```toml
# rates/acme-website-rebuild-content-migration.toml
amount = 12000            # 120.00 per hour, in cents
currency = "USD"
id = "acme-website-rebuild-content-migration"
project = "acme-website-rebuild"
task = "content-migration"
```

- **Amounts are whole cents** (or the smallest unit of the currency), never decimals: `amount = 12000` is 120.00.
- **Scope** is any of `project`, `task` and `person`. A field left out matches everything, so a rate with none of them is the default for everyone.
- **Dates:** `starts_on` is the first day it applies. A newer rate for the same scope replaces it from its own `starts_on`; `ends_on` can stop it earlier.

**Which rate prices an entry not yet billed.** Take the rates whose dates cover the entry's date and whose scope fields all match the entry. Then pick the most specific, in this order:

1. project, task and person
2. project and task
3. project and person
4. task and person
5. project
6. task
7. person
8. none (the default)

Within one scope, the rate with the latest `starts_on` on or before the entry's date is the current one, and it applies unless its `ends_on` has passed. A newer rate replaces an older one from its own `starts_on`, whatever the older one's `ends_on` says. Two rates with the same scope and the same `starts_on` are a mistake in the data: the lookup is **ambiguous**, and a tool reports it instead of picking one. An entry with no matching rate has no price, and a producer leaves it off the invoice and reports it. The rule is in `tools/rates.py`, and stated precisely in `specs/payments-and-rates.md`.

There is no rate per role. In the tracker this kit was tested against, a role is only a name and a list of people, and it carries no rate.

**What rates cannot express:** a rate per client (give each project its own rate), a fixed fee or retainer (that is an invoice line, not time times rate), discounts and caps, rates that depend on the number of hours, and overtime. Each of these is an invoice-time decision or a separate contract.

### Cost rates

What an hour of a person's time costs the organisation is a dated list on the person record, `cost_rates`:

```toml
# people/ana.toml
email = "ana@example.org"
id = "ana"
name = "Ana Lima"
timezone = "America/New_York"

[[cost_rates]]
amount = 9000             # 90.00 per hour, in cents
currency = "USD"
starts_on = "2026-01-01"

[[cost_rates]]
amount = 9500
currency = "USD"
notes = "Annual review"
starts_on = "2027-01-01"
```

- **Each item** has `amount` and `currency`, and may have `starts_on`, `ends_on`, `notes` and `origin`.
- **The same dates as billable rates.** For a person on a date, the current cost rate is the item with the latest `starts_on` on or before it (no `starts_on` counts as earliest), unless its `ends_on` has passed. Two with the same `starts_on` make the lookup ambiguous. With none, the cost is unknown.
- **On the person, not a sheet of its own.** A repository is read all or nothing (*Who can read what*, below), so a separate sheet would hide cost rates from no one.

### The rate of billed time

Once time is billed, its rate is a fact about that bill, so it is not looked up again in Rate records.

- **On the invoice line.** A line drafted from time lists the entries it bills in `time_entries`, and holds one `unit_amount`. **A line that lists time entries has a single rate:** entries billed at different rates go on separate lines, and the line's `amount` is its `quantity` times `unit_amount`.
- **On the entry, for imported history only.** A system whose invoice lines do not say which entries they cover leaves the rate it recorded on each entry as the only record of it. An importer copies that into the billing extension's `billed_rate`, on billed entries only. The kit's own tools never write it.

**The rate of a billed entry** is the `unit_amount` of the sent ledger invoice line that lists it, in that invoice's currency; otherwise its `billed_rate`; otherwise it is unknown. `tools/rates.py` holds that rule once (`BilledRates`), and the tools share it.

**What applied to each entry.** `tools/check_rates.py` counts, for every time entry: the billable rate of billable time not yet billed (exactly one, none, or ambiguous), where the rate of billed time comes from (invoice line, entry, or unknown; pass `--ledger` to read the lines), and the cost rate. It exits 1 on an ambiguous lookup:

```console
$ python3 -I tools/check_rates.py timesheet/ --ledger ledger/
entries: 10, billed: 7, billable not yet billed: 2
billable rate (billable entries not yet billed): one 2, none 0, ambiguous 0
billed rate (billed entries): invoice line 6, entry 1, unknown 0
cost rate (all entries): one 10, none 0, ambiguous 0
rates: ok
```

### How a project is billed

A project may say how it is billed, in a `billing` table:

```toml
# projects/acme-website-rebuild.toml
billable = true
...

[billing]
method = "hourly"

[billing.budget]
minutes = 6000            # 100 hours
period = "project"
```

- **`method`** is `hourly` (billable time is priced from Rate records; which rate applies, by project, task or person, is the lookup's job), `fixed_fee` (the fee is an invoice line a person adds; time is not priced) or `none` (not billed from time).
- **`fee`** is the fixed fee, `amount` in cents and `currency`, only on `fixed_fee`. It may be left out there, because imported history holds fixed-fee projects with no fee recorded.
- **`budget`** is `minutes`, or `amount` with `currency`, exactly one of the two, over a `period`: `project` (the whole project) or `month` (resets each month).
- **With `billable`:** `hourly` and `fixed_fee` need the project's `billable = true`, and gitsheets refuses either without it. `none` goes with either: with `billable = false` the time is not billable; with `billable = true` it may be marked billable but is invoiced by hand, not from time. A project with no `billing` is treated as `hourly`.

`tools/draft_invoices.py` drafts time lines only on `hourly` projects. On a `fixed_fee` project it drafts none, and on a `none` project nothing; it counts the billable time it skipped on each.

### Imports are faithful

An importer carries what its source recorded, as recorded, and never matches or normalizes records on the side: it does not try to match the rate stamped on an entry to an invoice line. What no kit field fits stays in its `x_<system>` fields. Records the kit creates are normalized. So an imported billed entry's rate is its stamp (`billed_rate`), and the rate of an entry the kit bills is its invoice line's. The rule is in [specs/principles.md](specs/principles.md).

### Who can read what

A repository is all or nothing: anyone who can read it reads everything in it. Narrower access is the job of an API gateway in front of the repository, and direct access to the repository is only for people with full access. So the kits never split data into its own sheet or file to control who sees it; what belongs on a record is embedded in it. A sheet of its own needs a reason in how the data is written, as done-through has. The rule is in [specs/principles.md](specs/principles.md).

### Adding your own fields

The contract is a minimum. Your records may carry any other fields you need, and gitsheets keeps them. Rules that only matter to you, such as "every entry must have a task", go in your own sheet settings, not in the contract.

**Name your own fields with an `x_` prefix**, so that a later version of the contract can never use the same name for something else. Use `x_<your-name>_<field>` for one field, or an `[x_<your-name>]` group for several:

```toml
x_acme_cost_center = "operations"
x_acme_detail = "https://example.org/acme/website/pull/42"   # a link to the full work log

[x_harvest]                         # what an import kept from its source
created_at = "2026-12-14T17:02:11Z"
approval_status = "approved"
```

A private work log belongs in your own field, never in `notes`, which may be shown to the client. If you want long, formatted detail, a sheet can be stored as markdown with your field as the body (`[gitsheet.format] type = 'markdown'`, `body = 'x_acme_detail'`). That is not the default, but it still follows the contract: `tests/test_markdown_sheet.sh` shows a markdown sheet passing every check.

### Adding your own workflow

The contract has no approval step, because every organisation reviews time differently. Add yours beside the entries, without touching the contract. A workflow that many organisations share can be published as an extension contract, the way billing is (above). The example has a `week-approvals` sheet with one record per person per week:

```toml
# week-approvals/ana/2027/01.toml
approved_by = "ben"
approved_on = "2027-01-11"
person = "ana"
status = "approved"
week = "2027-01-04"
```

Its settings (`timesheet/.gitsheets/week-approvals.toml`) have their own schema and no contract. A simpler option is a field on each entry, such as `x_acme_approved_by = "ben"`. Either way, entries and other tools are unaffected.

### What is deliberately not in v1

- Approval and review (see above)
- Running timers: an entry is finished time, and a timer app keeps its own state until it writes one
- Who may see or edit what (permissions): that belongs to an API gateway in front of the repository (*Who can read what*, above)
- Which people and tasks are allowed on which project (assignments)
- Time off (leave). It is a different kind of fact from time worked, and will get its own contract later (person, date range, kind). Until then an organisation may keep logging it to a project of its own, as many trackers have it do.
- Rounding for billing: store the real minutes, and round when you invoice (`tools/draft_invoices.py --round-up-minutes 30`)

## Invoices

An **Invoice** is owned by a ledger, the one place that keeps every invoice and its core fields. Many producers can submit one: a timesheet tool, an invoice generator, a person.

| Field | Must have | What it is |
| --- | --- | --- |
| `id` | yes | Never renamed. Ledger transactions settle the invoice by this id. |
| `number` | once sent | The number the customer sees. May equal `id`. |
| `customer` | yes | The id of a customer record in the ledger (*Customers*, below). |
| `status` | yes | `draft` (submitted, may change), `sent` (issued, frozen) or `void` (cancelled, kept, counts nowhere). |
| `issued_on`, `due_on` | once sent | Dates, `YYYY-MM-DD`. |
| `sent_on`, `period`, `project`, `notes`, `origin` | no | When it was sent; the days it covers (`start`, `end`); the project, as a timesheet project id (meaningful only where a timesheet is present); text for the customer; where it came from. |
| `currency` | yes | `USD`, `EUR`, and so on. Every amount on the invoice is in it. |
| `lines` | yes | At least one line: `description` and `amount`, with `quantity`, `unit`, `unit_amount`, `period`, `project` (a timesheet project id, meaningful only where a timesheet is present), `time_entries` (the ids it bills) and `refs` (other things it bills) when they apply. |
| `subtotal`, `tax`, `total` | yes | Whole cents. `total` is subtotal plus tax: zero or more on an invoice, zero or less on a credit note. |
| `kind`, `credits` | no | `invoice` (the default) or `credit`, for a credit note; on a credit note, the id of the invoice it offsets, when it offsets one. |

- **Money is whole cents.** A line's `amount` is normally quantity times `unit_amount`, rounded half up. A line may be negative, for a discount or a prepayment drawn down.
- **A credit note is an invoice record with `kind = "credit"`.** It is the document a customer receives when money goes back to them or what they owe goes down: its lines carry the negative amounts as issued, and its total is zero or less. `credits` names the invoice it offsets when there is one; a credit can also stand alone, such as a refund of unused prepaid funds. It is settled in the ledger like any invoice, by a refund or by applying it to another invoice. Not a negative total alone, because then a zero-total document would be ambiguous and a negative total entered in error would pass as a credit.
- **"Paid" is not a status.** It is worked out from the payments that settle the invoice (below).
- **The PDF the customer received** is attached to the record as `invoice.pdf`, for example `invoices/acme/2027-001/invoice.pdf`.
- **Lines live inside the invoice record**, not as records of their own. An invoice is written once and then frozen. Its lines have no life outside it, and its totals must agree with them in one place. The PDF belongs to the whole invoice. Time entries are separate records for the opposite reasons: many people write them at once, each is changed on its own, and they are summed across weeks.

- **Which entries a line bills is optional.** A producer that builds lines from time knows which entries make up each line and records them in the line's `time_entries`. An import from a system that records only which invoice an entry was billed on (Harvest is one) leaves `time_entries` out: each entry names its invoice with the billing extension, and nothing ties it to a line. Lines have no ids of their own. Why: [0001](specs/decisions/0001-billing-as-an-extension-contract.md).

**Accepting an invoice.** When the ledger records an invoice as sent, every time entry named in its lines' `time_entries` gets the billing extension's `billed = true` and `invoice = <the invoice's id>`, in one commit. Nothing else in the timesheet changes. A draft changes nothing. Voiding the invoice reverses exactly that. `tools/accept_invoice.py` prints those changed entries for one `gitsheets upsert`:

```console
$ python3 -I tools/accept_invoice.py timesheet/ invoice.json \
    | gitsheets upsert time-entries - --message "accept invoice 2027-001"
```

**Checking invoices against time.** `tools/check_billing.py` checks the ledger and the timesheet against each other: every entry a line lists exists; on a sent invoice, every listed entry has `billed = true` and names that invoice; no entry is listed on two invoices (void ones count nowhere); an entry that names a ledger invoice names one that exists; a line that lists entries has a single rate (its `amount` is `quantity` times `unit_amount`); and an entry with `billed_rate` listed on a line has that line's rate. The reverse is not required, because lineage is optional. It prints the billed entries by kind and by where their rate comes from, and each broken rule with its count and the entry ids:

```console
$ python3 -I tools/check_billing.py timesheet/ ledger/
```

**Drafting an invoice from time.** `tools/draft_invoices.py` is a small reference producer. For a period and a customer it takes the billable entries not yet billed and prices each one with its Rate record. Billed time is never drafted again. It then groups them into lines by project, project and task, person, entry or one line, with one line per rate in a group, and writes draft invoices. A line's quantity is its entries' minutes in hours, rounded half up to 0.01:

```console
$ python3 -I tools/draft_invoices.py timesheet/ --from 2027-01-01 --to 2027-01-31 \
    --customer acme --group project-task [--round-up-minutes 30]
```

The invoice in `ledger/` was made this way from the sample entries and rates, before it was accepted, and `scripts/validate.sh` checks that it still matches.

## Customers

A **Customer** is who an invoice bills, kept in the ledger's `customers` sheet:

```toml
# customers/acme.toml
currency = "USD"
id = "acme"
name = "Acme Corporation"
payment_terms_days = 30

[billing_address]
country = "US"
lines = ["100 Example Street", "Suite 4"]
locality = "Springfield"
postal_code = "19000"
region = "PA"

[billing_contact]
email = "ap@example.org"
name = "Accounts Payable"
```

| Field | Must have | What it is |
| --- | --- | --- |
| `id`, `name` | yes | Never renamed; the name printed on the invoice. |
| `active`, `notes`, `origin` | no | Archived or not; text for people; where it came from. |
| `billing_address` | no | `lines` (required in it), `locality`, `region`, `postal_code`, `country` (two capital letters). |
| `billing_contact` | no | `name` and `email` of who receives invoices. |
| `payment_terms_days`, `currency` | no | Days from issue to due; the default currency. |

**Which customer is billed for a client's work.** A timesheet client may name its customer in `customer`. Without it, the client is billed as the customer with its own id, so a ledger made beside a timesheet needs nothing extra. The field means something only where a ledger is present: a timesheet never needs one. `tools/draft_invoices.py` drafts for the resolved customer, and `tools/check_billing.py` reports a client whose customer, or an invoice whose `customer`, the ledger does not have. The rules are in `specs/customers.md`.

## Payments

A **Payment** is money received against one invoice, or paid back on a credit note. It is the ledger transaction that settles an invoice. Payments live in the ledger, filed under the invoice they apply to (`payments/<invoice>/<id>.toml`):

```toml
amount = 100000           # 1,000.00, in cents
currency = "USD"
id = "2027-001-1"
invoice = "2027-001"
method = "ACH"
notes = "Part payment"
paid_on = "2027-02-20"
recorded_at = "2027-02-21T10:15:00-05:00"
reference = "ACH-0001"
```

| Field | Must have | What it is |
| --- | --- | --- |
| `id` | yes | Never renamed. |
| `invoice` | yes | The id of the invoice record it applies to. gitsheets refuses a payment that names an invoice the ledger does not have. |
| `amount` | yes | Whole cents, as on the invoice. Positive for money received. Negative for money paid back on a credit note. Zero is allowed, because imported histories contain zero payments. |
| `currency` | yes | The invoice's currency. |
| `paid_on` | yes | The day the money arrived, `YYYY-MM-DD`. |
| `recorded_at` | yes | When the payment was recorded, with the time zone offset. |
| `method`, `reference`, `notes`, `origin` | no | How it was paid (check, ACH, card); a transaction id or check number; text for people; where it came from. |

- **One payment, one invoice.** A deposit that covers two invoices is two payment records.
- **Settlement is worked out, never stored.** For a sent invoice, *paid* is the sum of its payments, and the *balance* is the total less paid. The invoice is **settled** when the balance is zero, **outstanding** when the customer still owes (or, on a credit note, is still owed), and **overpaid** when more came in than was due.
- **A write-off is not a payment.** It needs a credit note, or a journal entry once the ledger has a contract for them.

`tools/check_payments.py` checks that every payment names an invoice that exists, in that invoice's currency, and that no payment is on a draft or void invoice. It prints how many sent invoices are settled, outstanding and overpaid:

```console
$ python3 -I tools/check_payments.py ledger/
payments: 2
sent invoices: 1: settled 1, outstanding 0, overpaid 0
payments: ok
```

## Using the examples

Each example's `.gitsheets/` folder holds its sheet settings, and `.gitsheets/contracts/` holds copies of the contracts it follows. The copies are byte for byte the same as the files in `contracts/`. Sheets whose names end in `-monthly` or `-yearly` hold totals that gitsheets computes on every commit; never edit them by hand.

To check everything:

```console
scripts/validate.sh
```

This needs `gitsheets-axi`. The checks that refuse records naming something that does not exist need gitsheets 2.17 or later. To run them with the latest release without installing it:

```console
SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" scripts/validate.sh
```

To start your own timesheet, copy `timesheet/.gitsheets/` into a new git repository, delete the sheets you do not want (`week-approvals`, `done-through`), and add records with `gitsheets upsert` or `gitsheets-axi upsert`.

## Contract names

| Contract | Name |
| --- | --- |
| Time entry | `gitsheets.io/timesheet/time-entry/v1` |
| Person | `gitsheets.io/timesheet/person/v1` |
| Client | `gitsheets.io/timesheet/client/v1` |
| Project | `gitsheets.io/timesheet/project/v1` |
| Task | `gitsheets.io/timesheet/task/v1` |
| Done through | `gitsheets.io/timesheet/done-through/v1` |
| Rate | `gitsheets.io/timesheet/rate/v1` |
| Time entry billing (extension) | `gitsheets.io/timesheet/time-entry-billing/v1` |
| Invoice | `gitsheets.io/ledger/invoice/v1` |
| Payment | `gitsheets.io/ledger/payment/v1` |
| Customer | `gitsheets.io/ledger/customer/v1` |

Each is stored at `contracts/<name>.toml`.

### Vendor contracts

A vendor's own record format is a contract too. Vendor contracts are thin: the fields a mapping reads are typed, and required where the vendor always sends them, and every other field passes through. Where a vendor publishes a schema for its records, the mirror's contracts are generated from it instead; only where it publishes none, as with Harvest, are they written by hand.

| Vendor | Contracts | Validate a mirror |
| --- | --- | --- |
| Harvest | `harvestapp.com/harvest/{time-entry,user,client,project,task,invoice,expense,estimate,invoice-payment,user-cost-rate,company,project-task-assignment,project-user-assignment}/v1` | `mappings/harvest/validate-mirror.sh <repo> [--branch <name>]` |

A sheet says it follows a contract with `implements = ['<name>']` in its settings, and every record it saves must then match the contract.

## Importing: sync modules

Importing from a vendor is the job of a **sync module**, one per vendor, in three steps that stay separate:

1. **Mirror.** Write the vendor's records in the vendor's own shape, losing and interpreting nothing (a *mirror*), one sheet per kind of record.
2. **Validate.** Check the mirror against the vendor contracts, exactly as exported.
3. **Map.** Turn the mirror's records into the contracts above, on the working branch.

Not a mapping straight from the vendor's export, because the mirror should be validated exactly as exported before any mapping, so that mapping is a separate step that can be checked on its own.

A module is a folder with a manifest, `module.toml`, naming its vendor, its direction (`pull`, or `pull-push` for one that can write approved changes back), its mirror sheets and how their contracts come to exist, the kit sheets it produces, and its credentials by name only. Any module runs through one runner:

```console
$ python3 -I sync/run.py status harvest
$ python3 -I sync/run.py mirror harvest <workspace> --branch mirror/harvest
$ python3 -I sync/run.py reconcile harvest <workspace> --source harvest --mirror mirror/harvest
$ python3 -I sync/run.py check <workspace>
```

**Importing again never loses work done here.** `reconcile`, and `import` for a mirror kept in a repository of its own, compare each record three ways: as last imported, as the vendor has it now, and as the workspace has it. A record whose date changed in the vendor is moved. An edit made here stays, and the vendor's changes to other fields come in. A field changed on both sides is reported and left alone. A record the vendor deleted is reported, and deleted only with `--apply-deletions`. Records made here are never touched. `--dry-run` prints exactly what would change.

**Mirrors live apart from human work.** A mirror is a line of commits only its module writes, conventionally on a branch `mirror/<vendor>` in the workspace's repository, and never merged into anything. The working branch (conventionally `data`) declares each source to gitsheets in `.gitsheets/sources/<source>.toml`, and pins the mirror commit its records were last reconciled to in `.sync/<source>.toml`. A *reconcile* commit brings the mapped records in and takes the mirror commit as an extra parent, with a `Reconciled: <source>=<commit>` trailer: the mirror's files never enter the working tree, but the history records which vendor state the working data came from, and the next reconcile finds what changed since by merge base. Records point at mirror records by source, sheet and key (`<source>:<sheet>:<key>`), never by path, and every mirror record a mapping consumes is claimed by exactly one working record or listed as skipped with a reason. `check` proves all of it from the working branch alone. Why: [0003](specs/decisions/0003-synced-data-on-mirror-commits-bound-by-lineage.md). The rules are in [specs/sync-modules.md](specs/sync-modules.md) and [specs/principles.md](specs/principles.md).

The Harvest module is `mappings/harvest/`: see `mappings/harvest/README.md`, including how to move a workspace whose mirror is a repository of its own to a mirror in the workspace. The Xero module, which only mirrors, is `mappings/xero/`: see `mappings/xero/README.md`.

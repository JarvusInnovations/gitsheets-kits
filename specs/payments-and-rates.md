# Payments and rates

What must be true of the ledger's payment records, of the rate contracts a ledger prices time with, of how a project says it is billed, and of how Harvest's payment, rate, cost-rate and project records map into them. The README describes the kits for people adopting them; this file is the contract the implementation is checked against.

## Payment: `gitsheets.io/ledger/payment/v1`

A payment is money received against one invoice (or, on a credit note, paid back). It is the ledger transaction the invoice contract refers to when it says paid is derived, never stored.

| Field | Required | What it is |
| --- | --- | --- |
| `id` | yes | Stable key, never renamed. |
| `invoice` | yes | The `id` of the ledger invoice record (`gitsheets.io/ledger/invoice/v1`) the payment applies to. |
| `amount` | yes | Integer minor units of `currency`, as on the invoice: `125000` is 1,250.00. Positive for money received. Negative for money paid back on a credit note. Zero is allowed, because imported histories contain zero payments. |
| `currency` | yes | ISO 4217 code in capitals. Must equal the invoice's `currency`. |
| `paid_on` | yes | The day the money was received, `YYYY-MM-DD`. |
| `recorded_at` | yes | When the payment was recorded, RFC 3339 with offset. |
| `method` | no | How it was paid, in the payer's or processor's words (check, ACH, card, a gateway's name). |
| `reference` | no | The processor's transaction id, a check number, or another outside reference. |
| `notes` | no | Text for people. |
| `origin` | no | `<system>:<id>`, as on every other record. |

Money follows the invoice contract exactly: integer minor units and a three-letter currency, with no decimals and no second convention.

**Rules a tool enforces** (`tools/check_payments.py`), beyond the schema:

1. The invoice a payment names exists.
2. The payment's currency equals the invoice's currency.
3. No payment applies to a `draft` or `void` invoice.

**Settlement is derived.** For an invoice that is `sent`, *paid* is the sum of its payments' amounts and *balance* is `total` less *paid*. The invoice is **settled** when the balance is zero, **outstanding** when the balance has the same sign as `total`, and **overpaid** when it has the opposite sign. An invoice with total zero and no payments is settled. These states are computed, never stored.

**Not modelled:** a payment split across several invoices (record one payment per invoice), processor fees, exchange between currencies, and write-offs. Writing off what is left of an invoice is not a payment. A write-off would be a credit note or a journal entry. A contract for journal entries does not exist yet.

## Rates

Three facts about money per hour, each with one home:

- **What time not yet billed will be charged at**: Rate records (`gitsheets.io/timesheet/rate/v1`), the forward price list an organisation keeps itself.
- **What billed time was charged at**: the invoice line that bills it, or, for imported history only, the entry's `billed_rate` (below, *The rate of billed time*).
- **What an hour of a person's time costs the organisation**: the `cost_rates` list on the person record.

### Billable rate: `gitsheets.io/timesheet/rate/v1`

What an hour of billable time is charged at. Unchanged by this spec: `id`, `amount`, `currency` required; scope `project`, `task`, `person`, each optional; `starts_on`, `ends_on`, `notes` and `origin` optional.

Rate records are the price list an organisation maintains itself, looking forward. A producer prices a draft line for time not yet billed from them. Nothing prices time that is already billed from Rate records, and they are never reconstructed from the history of what was billed. Why: [0002](decisions/0002-rate-on-the-invoice-line.md). An importer may seed the list with the rates the source is configured with today, copied as they stand (see *Harvest mapping*, *Starting price list*); those, too, price only time not yet billed.

There is no `role` scope. The one vendor whose data shaped this kit has roles, but a role there is only a name and a list of people. Roles carry no rate, so nothing in the data needs a role scope.

### Cost rates: `cost_rates` on `gitsheets.io/timesheet/person/v1`

What an hour of one person's time costs the organisation, as a dated list on that person's record. There is no separate cost-rate contract or sheet.

| Item field | Required | What it is |
| --- | --- | --- |
| `amount` | yes | Integer minor units per hour, zero or more. |
| `currency` | yes | ISO 4217 code in capitals. |
| `starts_on` | no | First day it applies. Absent: since always. |
| `ends_on` | no | Last day it applies, inclusive. Absent: until replaced. |
| `notes` | no | Why this cost rate exists, for people. |
| `origin` | no | `<system>:<id>`, as on every other record. |

`starts_on` is optional, because the vendor's dated history starts with a cost rate that has no start date. Cost rates are a dated history, not one current value per person, because on a real mirror today's single cost rate per person would have costed more than a third of the entries that carry one (37,078 of 106,967) at the wrong rate.

They are on the person record because a repository is read all or nothing (see [principles.md](principles.md)): keeping them in a sheet of their own hid them from no one.

### The lookup rule

To find the rate that applied on date *D* to time by person *P* on project *J*, optionally with task *K*:

**Per scope, one current record.** Group the records by their exact scope: the set of scope fields they name and those fields' values. Within a group, the *current* record on *D* is the one with the latest `starts_on` on or before *D*, where an absent `starts_on` counts as earlier than any date. A newer record replaces an older one from its own `starts_on`, whatever the older one's `ends_on` says. The current record applies only if its `ends_on` is absent or on or after *D*. Otherwise the group has no rate on *D*.

**Billable rate: most specific scope wins.** Of the groups whose named fields all match (*J*, *K*, *P*), with a record that applies on *D*, take the first in this order:

1. project, task and person
2. project and task
3. project and person
4. task and person
5. project
6. task
7. person
8. none (the default)

**Cost rate.** The only group is the items of *P*'s `cost_rates` list: the cost rate is that group's applying item.

**Three outcomes.** A lookup gives exactly **one** rate, **none**, or is **ambiguous**. It is ambiguous when two or more records in the winning group share the latest `starts_on`, which is an error in the data. A tool reports an ambiguous lookup. Not picking one of the tied records, because that would hide the mistake in the data.

A billable rate prices billable time that is not yet billed. A lookup for any entry still has an answer, but nothing charges billed or non-billable time with it.

`tools/check_rates.py` applies this rule to every time entry in a timesheet and counts the outcomes for billable rates (over billable entries not yet billed) and cost rates (over all entries).

## Project billing: `billing` on `gitsheets.io/timesheet/project/v1`

How a project is billed is an optional `billing` table on the project record. The project contract changes in place at `v1`.

| Field | Required | What it is |
| --- | --- | --- |
| `billing.method` | yes, in the table | `hourly`: billable time is priced from Rate records by the lookup rule; which rate applies is the lookup's job, so a source's modes of billing by project, by task or by person are all `hourly`. `fixed_fee`: the project is billed a fixed fee, an invoice line a person adds; time is not priced. `none`: the project is not billed from time. |
| `billing.fee` | no | On `fixed_fee` only: the fee, as `amount` (integer minor units, zero or more) and `currency`. Absent on any other method. |
| `billing.budget` | no | Either `minutes` (whole minutes, zero or more) or `amount` and `currency`, exactly one of the two, and `period`: `project` (the whole project) or `month` (resets each month). Nothing finer. |

**`billing.method` and `billable`.** The project's `billable` is the default for new entries on it. `hourly` and `fixed_fee` require `billable = true`; the contract refuses either with `billable` false or absent. `none` goes with either value: with `billable = false` the project's time is not billable at all; with `billable = true` its time may be marked billable but is not invoiced from time (it is billed by hand). A project with no `billing` table states no method, and a producer treats it as `hourly`.

`fee` is optional on `fixed_fee`, not required, because a real mirror holds a fixed-fee project with no fee recorded.

**The reference producer** (`tools/draft_invoices.py`) drafts lines from unbilled billable time, priced by Rate records, only on `hourly` projects (and projects with no `billing`). On a `fixed_fee` project it drafts no time lines: the fee is an invoice line a person adds. On a `none` project it drafts nothing. It counts the billable time it skipped on each.

## The rate of billed time

### On the invoice line

For time the kit's own invoice flow bills, the rate lives on the invoice line, which holds the unit amount and the list of time entries behind it (`lines[].time_entries`, `gitsheets.io/ledger/invoice/v1`).

**A line that lists time entries has a single rate:** one `unit_amount` for every entry it lists. Entries billed at different rates go on separate lines. Such a line carries `quantity` and `unit_amount`, and its `amount` is `quantity` times `unit_amount`, rounded half up to a whole minor unit.

### `billed_rate` on the entry, for imported history

The billing extension (`gitsheets.io/timesheet/time-entry-billing/v1`) has one optional field for the rate:

| Field | Required | What it is |
| --- | --- | --- |
| `billed_rate` | no | The rate this entry was billed at, per hour, as the system it was imported from recorded it: a table of `amount` (integer minor units, zero or more) and `currency` (ISO 4217 in capitals), shaped as a Rate record's `amount` and `currency`. Set only with `billed = true`. |

- **Who writes it: importers only.** It exists for billed history brought in from a system whose invoice lines do not say which entries they cover, where the rate recorded on the entry is the only record of its rate. The kit's own tools never write it. Voiding an invoice removes it with `billed` and `invoice`, because it is valid only on billed time.
- **Billed time only.** An importer copies the source's rate onto an entry when that entry is billed, and not before. A rate the source stamped on time not yet billed is not carried, because unbilled time is priced from Rate records, and a second rate on the entry would compete with them. When the time is billed in the source, the next import carries it.
- It is a billing field: the rule that a finished or billed entry is not changed allows it to change with `billed` and `invoice`.

### Resolving the rate of a billed entry

The rate of a billed entry is, in order:

1. the `unit_amount` of the ledger invoice line that lists it, on a `sent` invoice, in that invoice's currency;
2. otherwise the entry's own `billed_rate`;
3. otherwise **unknown**.

The rule is implemented once, in `tools/rates.py` (`BilledRates`), and every tool that needs the rate of billed time uses it.

### Rules a tool enforces

`tools/check_billing.py`, beyond the rules it already checks:

1. A line that lists time entries has `quantity` and `unit_amount`, and its `amount` is `quantity` times `unit_amount`, rounded half up: one rate for every entry it lists.
2. An entry that carries `billed_rate` and is listed on a ledger invoice line (on an invoice that is not void) has the same rate as that line: the line's `unit_amount` and the invoice's `currency`.

It also counts the billed entries by where their rate resolves from: an invoice line, the entry, or unknown.

## Harvest mapping

### Vendor contracts

| Sheet | Contract | From |
| --- | --- | --- |
| `invoice-payments` | `harvestapp.com/harvest/invoice-payment/v1` | `GET /v2/invoices/{id}/payments`, with the mirror's `invoice_id` |
| `user-cost-rates` | `harvestapp.com/harvest/user-cost-rate/v1` | `GET /v2/users/{id}/cost_rates`, with the mirror's `user_id` and `user_slug` |
| `company` | `harvestapp.com/harvest/company/v1` | `GET /v2/company`, for the account's currency |
| `project-task-assignments` | `harvestapp.com/harvest/project-task-assignment/v1` | `GET /v2/projects/{id}/task_assignments`, written by a full export |
| `project-user-assignments` | `harvestapp.com/harvest/project-user-assignment/v1` | `GET /v2/projects/{id}/user_assignments`, written by a full export |

They are thin, like the other eight. A payment requires `id`, `invoice_id`, `amount`, `paid_at`, `paid_date`, `created_at` and `updated_at`. A cost rate requires `id`, `user_id`, `amount`, `created_at` and `updated_at`. `start_date` and `end_date` are optional. The company record requires only `currency`. The invoice contract gains `due_amount`, required, because the vendor always sends it and the payment check reads it. A task assignment requires `id`, `project_id`, `task_id`, `is_active`, `created_at` and `updated_at`, with `hourly_rate` optional; a user assignment requires the same with `user_id` in place of `task_id`, and `use_default_rates`. The project contract types `budget_by`, `budget`, `cost_budget`, `budget_is_monthly`, `fee` and `hourly_rate`, and the user contract `default_hourly_rate`, all optional.

### Payments

| Harvest | Payment |
| --- | --- |
| `id` | `id` = `harvest-<id>`; `origin` = `harvest:invoices/<invoice_id>/payments/<id>` |
| `invoice_id` | `invoice`: that invoice's ledger id |
| `amount` | `amount`, in cents |
| the invoice's `currency` | `currency` |
| `paid_date` | `paid_on` |
| `created_at` | `recorded_at` |
| `payment_gateway_name` | `method`, when present |
| `transaction_id` | `reference`, when present |
| `notes` | `notes`, when present |
| `paid_at`, `recorded_by`, `recorded_by_email`, `payment_gateway_id`, `updated_at` | `x_harvest` |

A payment whose invoice did not map (an invoice with no lines) is not mapped. The mapping counts it.

### Cost rates

Harvest's cost-rate history becomes the `cost_rates` list on the mapped person:

| Harvest | `cost_rates` item |
| --- | --- |
| `id`, `user_id` | `origin` = `harvest:users/<user_id>/cost_rates/<id>`; the item goes on the person mapped from `user_id` |
| `amount` | `amount`, in cents |
| the company's `currency` | `currency` |
| `start_date`, `end_date` | `starts_on`, `ends_on`, when present |
| `created_at`, `updated_at` | `x_harvest` |

Items are listed in Harvest id order. Without a company record the mapping has no currency for cost rates, maps none, and counts them. A cost rate whose user is not in the mirror is counted and left out.

### Billable rates

Harvest stamps a billable rate (`billable_rate`) on each billable entry, and assigns it by person, by task or by project, any of which can change over time. The mapping does not rebuild rate rules from the stamps.

| Harvest | Time entry |
| --- | --- |
| `billable_rate`, on an entry with `is_billed = true` | `billed_rate.amount`, in cents, unchanged |
| the entry's `client_currency`; without it, its client's `currency` | `billed_rate.currency` |

A stamp on an entry that is not billed is not carried (see *The rate of billed time*). The mapping counts the billed entries that carry a rate, the billed entries with no stamp, the stamps on unbilled entries it left out, and stamps with no currency it could find.

### Starting price list

The rates Harvest is configured with today are copied, as they stand, into Rate records: the source's current configuration, not anything derived from stamps. They price only time not yet billed.

| Project's `bill_by` | Rate record | From |
| --- | --- | --- |
| `Project` | scope `project` | the project's `hourly_rate` |
| `Tasks` | scope `project` and `task` | each task assignment's `hourly_rate` |
| `People` | scope `project` and `person` | each user assignment's `hourly_rate`; when the assignment has `use_default_rates = true`, the user's `default_hourly_rate` instead |
| `none` | none | |

- **Only active projects.** An archived project gets no rates; the mapping counts them. Every assignment of an active project is read, active or not, because unbilled time may sit on either.
- `amount` is the rate in cents; `currency` is the project's client's currency.
- **No `starts_on`: since always.** That is how the source works: it would price the same unbilled time at its current rate today. A rate the organisation adds itself later carries its own `starts_on` and takes over from that date, by the lookup rule.
- `id` is `harvest-p<project>[-t<task>|-u<user>]`; `origin` names the vendor record: `harvest:projects/<id>[/task_assignments/<id>|/user_assignments/<id>]`. The export run is not read for a first import.
- **Re-import.** With `--existing`, when the latest existing rate for the same vendor record has the same amount, no new record is made. A changed rate gets a new record with `starts_on` the date (UTC) of the mirror's latest export run (`export-runs`, its `started_at`), never the clock, so it takes over from that date and the old one is kept; `id` and `origin` then end in that date (`-<yyyymmdd>`, `@<starts_on>`). With no export run, a changed rate is not imported, and that is counted.

### Project billing

| Harvest | Project |
| --- | --- |
| `is_fixed_fee = true` | `billing.method = "fixed_fee"`; `billing.fee` from `fee`, in cents, in the company's currency. With no `fee`, no `billing.fee`, counted. |
| otherwise `bill_by` `Project`, `Tasks` or `People` | `billing.method = "hourly"` |
| otherwise `bill_by` `none` | `billing.method = "none"` |
| `budget_by = "project"` | `billing.budget.minutes`: `budget` hours times 60, rounded half up |
| `budget_by = "project_cost"` | `billing.budget.amount`: `cost_budget` in cents, in the company's currency |
| `budget_is_monthly` | `billing.budget.period`: `month` when true, else `project` |
| `bill_by`, `is_fixed_fee`, `budget_by`; for `budget_by` `person`, `task` or `task_fees`, also `budget` and `cost_budget`; for `project_cost`, `cost_budget_include_expenses` | `x_harvest`, unchanged |

Per-person, per-task and task-fee budgets do not fit the kit's budget, so they stay in `x_harvest` as Harvest recorded them. A project whose method would contradict its `billable` gets no `billing` table, and is counted. A budget whose value is missing is left out and counted.

### Sync

`sync.sh` fetches the two child sheets with GET requests only: the payments of every invoice the run fetched, and the cost rates of every user the mirror holds or the run fetched. Their totals and changes go into the run record like any sheet's. `--dry-run`, the stub mode and the watermark work as before. The company record is not synced, and `--reconcile` does not cover the child sheets.

## What the vendor data cannot tell us

- **Billable rate history.** The project's `hourly_rate`, the task and user assignments' `hourly_rate` and the user's `default_hourly_rate` hold only today's value, so the starting price list applies since always, as the source would apply it. Harvest keeps a dated history of a person's default billable rate (`/v2/users/{id}/billable_rates`), but the mirror does not export it. The stamp on each entry says what that entry was charged at, not the rule that set it.
- **The rate of billed time with no stamp.** A billed entry Harvest stamped no rate on has no rate in the kit: its invoice's lines do not list it.
- **Rates by role.** Roles carry no rates.
- **The cost rate's currency.** Harvest's cost rates carry none. They are in the account's currency.
- **Whether a stamped cost rate was ever corrected.** Each entry stamps the cost rate when it is saved. The dated history can be edited afterwards, so the two can disagree. The mapping counts how often they do.
- **How a payment was made.** Harvest records a gateway only for online payments, so `method` is usually absent.
- **Write-offs.** A Harvest invoice that is `closed` with money still due was written off. The ledger keeps it as sent and outstanding: no record says it was written off.
- **Who recorded a payment, as a person record.** Harvest gives a name and an email, not a user id. They stay in `x_harvest`.

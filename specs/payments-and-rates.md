# Payments and rates

What must be true of the ledger's payment records, of the rate contracts a ledger prices time with, and of how Harvest's payment and cost-rate records map into them. The README describes the kits for people adopting them; this file is the contract the implementation is checked against.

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

There are two rate contracts. A ledger answers "what rate applied to this person, on this project, on this date" with both.

### Billable rate: `gitsheets.io/timesheet/rate/v1`

What an hour of billable time is charged at. Unchanged by this spec: `id`, `amount`, `currency` required; scope `project`, `task`, `person`, each optional; `starts_on`, `ends_on`, `notes` and `origin` optional.

There is no `role` scope. The one vendor whose data shaped this kit has roles, but a role there is only a name and a list of people. Roles carry no rate, so nothing in the data needs a role scope.

### Cost rate: `gitsheets.io/timesheet/cost-rate/v1`

What an hour of one person's time costs the organisation.

| Field | Required | What it is |
| --- | --- | --- |
| `id` | yes | Stable key. |
| `person` | yes | The person record it applies to. A cost rate always names one person. |
| `amount` | yes | Integer minor units per hour, zero or more. |
| `currency` | yes | ISO 4217 code in capitals. |
| `starts_on` | no | First day it applies. Absent: since always. |
| `ends_on` | no | Last day it applies, inclusive. Absent: until replaced. |
| `notes`, `origin` | no | As on a billable rate. |

Cost rates are a dated history, not one current value per person, because on a real mirror today's single cost rate per person would have costed more than a third of the entries that carry one (37,078 of 106,967) at the wrong rate.

Cost rates are kept in their own sheet (`cost-rates`), never on the person record, so that review rules and code owners can cover them apart from the people list. They are sensitive: anyone who can read the repository can read them. An organisation that must hide them from people who read the timesheet keeps them in a separate repository.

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

**Cost rate.** The only group is the person's own: the cost rate is that group's applying record.

**Three outcomes.** A lookup gives exactly **one** rate, **none**, or is **ambiguous**. It is ambiguous when two or more records in the winning group share the latest `starts_on`, which is an error in the data. A tool reports an ambiguous lookup. Not picking one of the tied records, because that would hide the mistake in the data.

A billable rate prices billable time only. A lookup for a non-billable entry still has an answer, but nothing charges it.

`tools/check_rates.py` applies this rule to every time entry in a timesheet and counts the outcomes for billable rates (over billable entries) and cost rates (over all entries).

## Harvest mapping

### Vendor contracts

| Sheet | Contract | From |
| --- | --- | --- |
| `invoice-payments` | `harvestapp.com/harvest/invoice-payment/v1` | `GET /v2/invoices/{id}/payments`, with the mirror's `invoice_id` |
| `user-cost-rates` | `harvestapp.com/harvest/user-cost-rate/v1` | `GET /v2/users/{id}/cost_rates`, with the mirror's `user_id` and `user_slug` |
| `company` | `harvestapp.com/harvest/company/v1` | `GET /v2/company`, for the account's currency |

They are thin, like the other eight. A payment requires `id`, `invoice_id`, `amount`, `paid_at`, `paid_date`, `created_at` and `updated_at`. A cost rate requires `id`, `user_id`, `amount`, `created_at` and `updated_at`. `start_date` and `end_date` are optional. The company record requires only `currency`. The invoice contract gains `due_amount`, required, because the vendor always sends it and the payment check reads it.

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

| Harvest | Cost rate |
| --- | --- |
| `id` | `id` = `harvest-<id>`; `origin` = `harvest:users/<user_id>/cost_rates/<id>` |
| `user_id` | `person` |
| `amount` | `amount`, in cents |
| the company's `currency` | `currency` |
| `start_date`, `end_date` | `starts_on`, `ends_on`, when present |

Without a company record the mapping has no currency for cost rates, maps none, and counts them.

### Billable rates

Billable rates stay rebuilt from the rate Harvest stamped on each billable entry, scoped by the project's `bill_by`. This spec does not change that.

### Sync

`sync.sh` fetches the two child sheets with GET requests only: the payments of every invoice the run fetched, and the cost rates of every user the mirror holds or the run fetched. Their totals and changes go into the run record like any sheet's. `--dry-run`, the stub mode and the watermark work as before. The company record is not synced, and `--reconcile` does not cover the child sheets.

## What the vendor data cannot tell us

- **Billable rate history, except through stamps.** The project's `hourly_rate`, the task and user assignments' `hourly_rate` and the user's `default_hourly_rate` hold only today's value. Harvest keeps a dated history of a person's default billable rate (`/v2/users/{id}/billable_rates`), but the mirror does not export it. Rates rebuilt from entry stamps start on the first day someone logged time at that rate, not on the day it was agreed. A change between two entries is dated at the later entry. A billable entry with no stamp gives no rate.
- **Rates by role.** Roles carry no rates.
- **The cost rate's currency.** Harvest's cost rates carry none. They are in the account's currency.
- **Whether a stamped cost rate was ever corrected.** Each entry stamps the cost rate when it is saved. The dated history can be edited afterwards, so the two can disagree. The mapping counts how often they do.
- **How a payment was made.** Harvest records a gateway only for online payments, so `method` is usually absent.
- **Write-offs.** A Harvest invoice that is `closed` with money still due was written off. The ledger keeps it as sent and outstanding: no record says it was written off.
- **Who recorded a payment, as a person record.** Harvest gives a name and an email, not a user id. They stay in `x_harvest`.

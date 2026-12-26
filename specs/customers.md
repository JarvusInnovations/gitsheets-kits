# Customers, and how time and invoices refer across the kits

What must be true of the ledger's customer records, of the link from a timesheet client to
the customer billed for its work, of which records an invoice's `project` fields name, and
of how Harvest's clients map into customers. The two kits stay independent: a timesheet
works without a ledger, and a ledger without a timesheet. A field that names a record in
the other kit is meaningful only where that kit is present.

## Customer: `gitsheets.io/ledger/customer/v1`

Who an invoice bills. The ledger keeps one record per customer, in its `customers` sheet.

| Field | Required | What it is |
| --- | --- | --- |
| `id` | yes | Stable key, never renamed. Invoices name the customer by it. |
| `name` | yes | The name to show and to print on an invoice. |
| `active` | no | False when the customer is archived. Absent means active. |
| `billing_address` | no | Where invoices are addressed: `lines` (one or more street lines, required in the table), `locality`, `region`, `postal_code`, and `country` (ISO 3166-1 alpha-2, capitals), each optional but `lines`. |
| `billing_contact` | no | Who receives invoices: `name` and `email`, either or both. |
| `payment_terms_days` | no | Days from issue to due date, zero or more. A producer may use it to set `due_on`. |
| `currency` | no | The currency the customer is invoiced in by default, ISO 4217 in capitals. |
| `notes` | no | Text for people. |
| `origin` | no | `<system>:<id>`, as on every other record. |

The invoice's `customer` is the id of a customer record. The example ledger's `invoices`
sheet declares it a reference to `customers`, so gitsheets refuses an invoice for a customer
that does not exist.

## The client's customer: `customer` on `gitsheets.io/timesheet/client/v1`

A timesheet client may name the ledger customer billed for its work:

| Field | Required | What it is |
| --- | --- | --- |
| `customer` | no | The id of the ledger customer (`gitsheets.io/ledger/customer/v1`) billed for this client's work. Absent: the customer with the same id as the client. Meaningful only where a ledger is present. |

The timesheet contract does not require a ledger, so the field is a plain key, not a
reference a timesheet repository could check on its own.

**Resolving the customer of a project's time:** the project's `client`, then that client's
`customer`, or the client's own id when it has none. A project with no client has no
customer. `tools/draft_invoices.py` drafts each invoice for the resolved customer, and its
`--customer` option takes a customer id.

## What an invoice's `project` fields name

`invoice.project` and `lines[].project` are the id of a timesheet project
(`gitsheets.io/timesheet/project/v1`). Both are optional, and meaningful only where a
timesheet is present; a ledger alone does not check them.

## Rules a tool enforces

`tools/check_billing.py`, which reads a timesheet and a ledger together, also checks:

1. every client's resolved customer exists in the ledger;
2. every invoice's `customer` exists in the ledger.

## Harvest mapping

The import is faithful (see [principles.md](principles.md)): it keeps writing one client
and one customer with the same key for each Harvest client, and sets no `customer` field on
the client.

| Harvest client | Customer |
| --- | --- |
| `id` | `id` = the client's key; `origin` = `harvest:clients/<id>` |
| `name` | `name` |
| `is_active` | `active` |
| `currency` | `currency` |
| `address` | `x_harvest.address`, unchanged |

Harvest keeps the address as one free-text field. Splitting it into `billing_address` lines,
locality and postal code would be parsing the source, not copying it, so the text stays in
`x_harvest.address`. Harvest's client record has no billing contact and no payment terms,
so the mapping sets neither.

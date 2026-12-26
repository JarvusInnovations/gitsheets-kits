---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/ledger/invoice/v1.toml
  - specs/payments-and-rates.md
  - README.md
---

# 0001: Whether an invoice is paid is worked out from payments, never stored

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #1 (merged 2026-12-25), then
> carried into the payment contract in pull request #5. Where this record says "reason not
> recorded", the source gives no reason.

## Question

Does an invoice record carry its paid state (a `paid` status, a paid amount or a balance),
or is that state worked out from the ledger's payment records?

## Constraints

- A sent invoice is frozen: it is not edited, and a correction is a new document.
- One invoice can be settled by several payments over time, and some histories contain
  zero payments, overpayments and invoices written off with money still due.

## Options

### A: Store a paid state on the invoice

- **Buys:** One record answers "is it paid?" without reading anything else.
- **Costs:** The state must be updated after the invoice is frozen, and it can disagree
  with the payments it summarises.

### B: Work it out from the payments that settle the invoice

- **Buys:** One home for each fact: the invoice says what was billed, the payments say what
  came in. Settled, outstanding and overpaid follow from the two and cannot disagree with
  them.
- **Costs:** Every reader that wants the paid state has to sum the payments. A state that
  no payment records, such as a write-off, cannot be shown until the ledger has a record
  for it.

## Choice

B. Pull request #1 states the rule ("Paid is derived from ledger payments, never stored")
without giving a reason; pull request #5 kept it when it added the payment contract. Reason
not recorded beyond the constraints above.

- A lost: reason not recorded.

Consequences: a payment contract had to exist before the ledger could say anything about
payment, and a written-off invoice stays sent and outstanding until a credit note or a
journal-entry contract can record the write-off.

## Revisit if

- Readers need a stored paid state for performance or for a system that cannot sum
  payments, and a way is found to keep it from disagreeing with the payments.

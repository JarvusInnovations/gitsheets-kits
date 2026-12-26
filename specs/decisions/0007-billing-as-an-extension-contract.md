---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/timesheet/time-entry/v1.toml
  - contracts/gitsheets.io/timesheet/time-entry-billing/v1.toml
  - contracts/gitsheets.io/ledger/invoice/v1.toml
  - mappings/harvest/README.md
  - README.md
---

# 0007: Billing state lives in an extension contract, and invoice lines stay inside the invoice

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #4 (merged 2026-12-25). Pull
> requests #1 and #3 had put `billed` and `invoice` on the time entry, and #3 tied entries
> to invoice lines by matching hours. Where this record says "reason not recorded", the
> source gives no reason.

## Question

Where does the fact that time has been billed live, and how is a time entry tied to the
invoice, or the invoice line, that billed it?

## Constraints

- Not every organisation tracks billing in its timesheet.
- The tested vendor records which invoice billed an entry, never which line.
- A producer that builds lines from time does know which entries make up each line.
- An invoice is written once and then frozen; time entries are written by many people and
  changed one at a time.

## Options

### A: `billed` and `invoice` fields on the core time entry

- **Buys:** One record says everything about the time, and one contract covers it.
- **Costs:** Every adopter carries billing fields, whether or not it bills from its
  timesheet.

### B: A separate, optional billing contract a sheet adopts beside the core one

- **Buys:** The core entry says only who, when, how long and on what, the same for
  everyone. A sheet that tracks billing adopts the extension, and it sets the pattern for
  other workflow layers such as approval or payroll export.
- **Costs:** A second contract, and a check that the two stay in step.

### C: Tie each entry to an invoice line, guessed where the source does not say

- **Buys:** Every entry points at the exact line that billed it.
- **Costs:** For a vendor that records only the invoice, the link is invented by matching
  hours to line quantities. It is a fact the vendor never had.

### D: Lines inside the invoice record, with an optional `time_entries` list per line

- **Buys:** A producer that knows the lineage records it; an import that does not leaves it
  out. Lines need no ids or records of their own.
- **Costs:** Some invoices cannot say which entries a line billed.

## Choice

B for billing state, and D for the link. The README gives the reason for B: whether time
has been billed is a fact about billing, and a workflow that layers its own state onto time
entries gets a small contract of its own, "so the core stays the same for everyone." Commit
messages in pull request #4 give the reason against C: the vendor records the invoice,
never the line, so matching hours to lines "invented a fact the vendor never had."

- A lost because billing state is not part of what a time entry is.
- C lost because it invents a link the source does not hold.

The README gives the reasons lines stay inside the invoice: an invoice is written once and
frozen, its lines have no life outside it, its totals must agree with them in one place,
and its PDF belongs to the whole invoice.

Consequences: `tools/check_billing.py` keeps the extension and the invoice lines in step,
and a billed entry is not edited apart from its billing fields.

## Revisit if

- Most adopters turn out to need billing state, or a vendor starts recording which line
  billed each entry.

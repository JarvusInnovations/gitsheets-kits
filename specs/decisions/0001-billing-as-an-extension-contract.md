---
status: proposed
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

# 0001: Where billing state lives, and how time is tied to the invoice that billed it

> Written after the fact, from the project owner's reasons given during design and from
> pull request #4 (merged 2026-12-25). Pull requests #1 and #3 had put `billed` and
> `invoice` on the time entry, and #3 tied entries to invoice lines by matching hours.

## Question

Where does the fact that time has been billed live, and how is a time entry tied to the
invoice, or the invoice line, that billed it?

## Constraints

- The tested vendor records which invoice billed an entry, never which line.
- A producer that builds lines from time does know which entries make up each line.

## Options

### A: `billed` and `invoice` on the core time entry (as built in #1 and #3)

- **Buys:** One record and one contract say everything about the time.
- **Costs:** The core time entry carries invoice linkage, which the project owner held it
  should not.

### B: A separate billing extension contract in the timesheet, carrying `billed` and the invoice reference

- **Buys:** The core entry stays the same for everyone, and whether time has been billed
  stays usable by anyone who adopts only the timesheet. It sets the pattern for other
  workflow layers, such as approval or payroll export.
- **Costs:** A second contract, and a check that it and the invoice lines stay in step.

### C: Tie each entry to an invoice line, guessed where the source does not say (as built in #3)

- **Buys:** Every entry points at the exact line that billed it.
- **Costs:** For a vendor that records only the invoice, the link is made by matching hours
  to line quantities: a fact the vendor never had.

### D: Lines inside the invoice document, each with an optional list of the time entries behind it

- **Buys:** A producer that knows the lineage records it; an import that does not leaves it
  out. Lines need no ids or records of their own.
- **Costs:** An imported invoice cannot say which entries a line billed.

## Choice

B for billing state and D for the link. The project owner held that the core time entry
should not carry invoice linkage, yet whether time has been billed must stay usable by
anyone who adopts only the timesheet; a separate extension contract gives both.

- A lost because it puts invoice linkage on the core entry.
- C was built and then removed, because the source system holds nothing that fine: the
  guessed link invented a fact the vendor never had.

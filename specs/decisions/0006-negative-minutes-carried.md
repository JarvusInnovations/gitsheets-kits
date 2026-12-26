---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/timesheet/time-entry/v1.toml
  - mappings/harvest/README.md
---

# 0006: Negative time is carried, on correcting entries and on import

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #3 (merged 2026-12-25). Where
> this record says "reason not recorded", the source gives no reason.

## Question

May a time entry have negative minutes, and what does an importer do with a vendor's
negative hours?

## Constraints

- Real histories contain negative entries, entered by hand as credits.
- Those histories' invoices were billed with the negative time included.
- Finished and billed time is not edited; it is fixed with a new entry.

## Options

### A: Refuse negative time

- **Buys:** Every entry is a positive amount of work, and a total can never go down.
- **Costs:** An import leaves out real entries, so its totals no longer match the source
  or the invoices that billed them, and a correction has to be made some other way.

### B: Carry negative time

- **Buys:** A correction is a new entry with negative minutes, and an import keeps the
  source's totals and its invoices in agreement.
- **Costs:** Totals can go down. An imported negative entry may have no link to the entry
  it corrects.

## Choice

B, for the contract and as the importer's default. Pull request #3 notes that real
histories contain negative entries as hand-entered credits, and the Harvest mapping's
README gives the reason for carrying them: "so the Timesheet's totals and Harvest's agree,
and so do the invoices that billed them."

- A lost as the default because it breaks that agreement. It stays available as
  `--negative-hours refuse`, which leaves negative entries out and lists their ids.

Consequences: negative minutes are allowed only on a correcting entry; `corrects` is
recommended but not required, because imported corrections may carry no link.

## Revisit if

- A source's negative entries turn out not to be corrections, or adopters need totals that
  never go down more than they need agreement with the source.

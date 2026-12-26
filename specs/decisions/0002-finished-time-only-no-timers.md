---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/timesheet/time-entry/v1.toml
  - mappings/harvest/README.md
  - README.md
---

# 0002: The time-entry contract holds finished time only, with no running timer

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #1 (merged 2026-12-25), and
> restated in pull request #3. Where this record says "reason not recorded", the source
> gives no reason.

## Question

Can a time entry represent a timer that is still running, or only time that is finished?

## Constraints

- Trackers keep running timers. The one vendor the kit was tested against marks them with
  `is_running`, and their hours keep growing until the timer stops.
- Done-through dates, rollups and invoices all count entries as fixed amounts of time.

## Options

### A: Model a running timer in the contract

- **Buys:** A timer app could store its live state in the same sheet, and an import could
  carry a vendor's running entries as they are.
- **Costs:** An entry's amount of time would change while it is open, so `minutes` could
  not be required or non-zero, and every total, check and invoice would need to tell open
  entries from finished ones.

### B: Only finished entries

- **Buys:** Every entry has a fixed, non-zero amount of time that can be totalled, checked
  and billed.
- **Costs:** A timer app keeps its own state while the clock runs, outside the timesheet.
  An importer has to skip running entries.

## Choice

B. Pull request #3 gives the reason: "A running timer is application state, not a record."
Pull request #1 adds that "A timer app writes a finished entry."

- A lost because a running timer is application state, not a record.

Consequences: `minutes` is required and never zero, and the Harvest mapping skips running
timers and counts them in its report.

## Revisit if

- A shared, multi-app timer becomes a real need, and it can be added as its own contract
  without changing what a time entry means.

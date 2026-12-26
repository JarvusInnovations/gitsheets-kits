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

# 0004: Time is counted in whole minutes

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #3 (merged 2026-12-25). Pull
> request #1 had used whole seconds and noted that the unit was still under discussion.
> Where this record says "reason not recorded", the source gives no reason.

## Question

What unit does a time entry's amount of time use?

## Constraints

- Amounts are totalled across weeks, months and years, and billed.
- The tested vendor keeps two-decimal hours: one hundredth of an hour is 36 seconds.

## Options

### A: Whole seconds

- **Buys:** The finest unit any tracker keeps, so nothing is rounded on import.
- **Costs:** Precision nobody uses for billing.

### B: Two-decimal hours

- **Buys:** The unit people and many trackers already use and see.
- **Costs:** A decimal amount, which does not add up exactly.

### C: Whole minutes

- **Buys:** Whole numbers that add up exactly, at a precision people bill by.
- **Costs:** An importer from a tracker with finer figures must round each entry and say
  how far its totals moved.

## Choice

C. Pull request #3 gives the reason: "Nobody invoices by the second, and two-decimal hours
settle onto whole minutes after one conversion." The README adds that whole numbers add up
exactly.

- A lost because nobody invoices by the second.
- B lost because two-decimal hours become whole minutes after one conversion, and decimals
  do not add up exactly.

Consequences: the Harvest mapping rounds each entry's raw hours to the nearest minute and
reports the drift. On the real mirror in pull request #3, rounding moved the grand total by
about five and a half hours net across more than 180,000 hours. Apps show hours; files keep
minutes.

## Revisit if

- A real use needs time finer than a minute, such as per-second metering.

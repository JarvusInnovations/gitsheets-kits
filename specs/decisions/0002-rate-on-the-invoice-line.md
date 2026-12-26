---
status: proposed
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - specs/payments-and-rates.md
  - contracts/gitsheets.io/timesheet/time-entry-billing/v1.toml
  - contracts/gitsheets.io/ledger/invoice/v1.toml
  - mappings/harvest/README.md
  - README.md
---

# 0002: The rate billed time was charged at lives on the invoice line, and rate rules are not derived from stamps

## Question

Where does the rate a time entry was billed at live, and do we derive rate rules from a
source system's stamps?

## Constraints

- The source system has several ways to assign a rate: by person, by task and by project.
  Any of them can change over time.
- That system stamps a rate on each billable entry when it is logged. Its invoice lines do
  not say which entries they cover.
- A line drafted by this kit's own invoice flow carries its unit amount and the list of
  time entries behind it.

## Options

### A: Derive dated Rate records from the stamps, and price entries by lookup

- **Buys:** One rule set prices every entry, past and future. No money on the entry. On a
  real mirror it reproduced about 64,700 of about 67,000 stamps.
- **Costs:** It left about 2,200 entries unpriced or mispriced, with no way to tell which.
  The rules are a reconstruction: they start on the first day someone logged time at a
  rate, not on the day it was agreed.

### B: Stamp every entry with its rate when it is logged, as the source system does

- **Buys:** Every entry carries its own rate. Nothing has to be looked up later.
- **Costs:** The rate is written when time is logged, not when it is billed.

### C: Stamp our own entries with their rate at invoice time, on the entry

- **Buys:** The rate is recorded when it is actually decided, on the record it applies to.
- **Costs:** The rate is written twice: on the entry, and as the unit amount of the line
  that bills it.

### D: The rate on the invoice line that lists the entries, with an entry-level field only for imported history

- **Buys:** One home for the rate of anything the kit bills, because the line already holds
  the unit amount and the list of entries. Imported history keeps the rate its source
  stamped, as a plain fact, with nothing derived from it.
- **Costs:** A rule that a line listing entries has a single rate, and a check for it. Two
  places to read a billed rate from: the line, or for imported history the entry.

## Choice

D. The project owner does not trust deriving rules back out of stamps: the source system
assigns rates by person, by task and by project, and any of those can change over time, so
the stamps do not determine one rule set. For our own implementation, stamping at invoice
time makes sense, and since each invoice line will carry its list of entry ids, the rate on
the line is enough.

- A lost because the derived rules cannot be trusted, and about 2,200 entries came out
  unpriced or mispriced with no way to tell which.
- B lost because stamping at invoice time makes sense for our own implementation; a rate
  stamped when time is logged is not the rate it was billed at.
- C lost because the invoice line already carries the list of entry ids, so the rate on the
  line is enough.

## Revisit if

- Invoice lines stop carrying the list of entries they bill.
- A source system assigns rates by a single rule that does not change over time, so its
  stamps would determine one rule set.

---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - specs/payments-and-rates.md
  - README.md
---

# 0009: Rate lookup: latest start date, most specific scope, and a tie is reported

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #5 (merged 2026-12-25). Where
> this record says "reason not recorded", the source gives no reason.

## Question

When several rate records could apply to one person's time on one project on one day,
which one prices it, and what happens when the data does not settle it?

## Constraints

- Rates change over time, and a newer rate replaces an older one from its start date.
- Rates can be scoped by project, task and person, alone or together.
- The tested vendor's roles carry no rates.
- Two records with the same scope and the same start date are a mistake in the data.

## Options

### A: Latest `starts_on` within a scope, most specific scope wins, a tie is reported

- **Buys:** One fixed answer for every entry: one rate, none, or ambiguous. A mistake in
  the data is shown, never hidden.
- **Costs:** An ambiguous entry gets no price until someone fixes the data.

### B: The same rule, but pick one of the tied records

- **Buys:** Every entry with a matching rate gets a price.
- **Costs:** The price depends on which record is picked, and the mistake in the data goes
  unseen.

### C: Add a client scope to rates

- **Buys:** One record prices all of a client's projects.
- **Costs:** One more scope in the order of precedence.

### D: Add a role scope to rates

- **Buys:** Rates by role, as some organisations set them.
- **Costs:** One more scope, with no data behind it.

## Choice

A. The README and the spec give the reason against B: a tie "is a mistake in the data,"
and a tool "reports it instead of picking one." The order of precedence (most specific
scope wins) is stated without a reason: reason not recorded.

- B lost because a tie is an error in the data, and picking one would hide it. The
  drafting tool had picked one before this decision; it now leaves the entry off and
  reports it.
- C lost: the README lists a rate per client among what rates cannot express and says to
  give each project its own rate. No further reason is recorded.
- D lost because roles carry no rates in the data the kit was tested against, so nothing
  needs a role scope.

Consequences: `tools/rates.py` returns one, none or ambiguous, and `tools/check_rates.py`
exits non-zero on an ambiguous lookup.

## Revisit if

- Adopters need client-wide or role rates that per-project or per-person rates cannot
  express, or a source's data has ties that are not mistakes.

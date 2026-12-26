---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - specs/payments-and-rates.md
  - README.md
---

# 0010: Cost rates are a dated history, kept in their own sheet

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #5 (merged 2026-12-25). Where
> this record says "reason not recorded", the source gives no reason.

## Question

How is what an hour of a person's time costs recorded: as one current value per person,
or as a history of values with start dates?

## Constraints

- A person's cost changes over time, and old time must be costed at the rate that applied
  then.
- The tested vendor keeps a dated cost-rate history per person, and stamps the cost rate on
  each entry when it is saved.
- Cost rates are sensitive.

## Options

### A: One current cost rate per person, on the person record

- **Buys:** Simple: one field to read and update.
- **Costs:** Old time is costed at today's rate. Anyone who can change the person record
  can change the cost.

### B: A dated history of cost-rate records, in their own sheet

- **Buys:** Each entry is costed at the rate that applied on its date, with the same lookup
  rule as billable rates. Review rules and code owners can cover the sheet on its own.
- **Costs:** More records, and a lookup that can come back with none or ambiguous.

## Choice

B. Pull request #5 gives the evidence: on a real mirror, the history gave back the cost
rate stamped on every one of 106,967 entries that carry one, while today's single cost rate
per person would have got 37,078 of them wrong. The README gives the reason for the
separate sheet: cost rates are sensitive, so they are kept apart from the person record
"so that review rules and code owners can cover them on their own."

- A lost because a single current value costs old time wrongly, and on the person record
  it cannot be reviewed apart from the people list.

Consequences: the Harvest mapping keeps the vendor's dated history, and cost rates need a
currency from the vendor's company record because the vendor's cost rates carry none.

## Revisit if

- Adopters only ever need today's cost, or cost data must move to a separate repository
  for access reasons.

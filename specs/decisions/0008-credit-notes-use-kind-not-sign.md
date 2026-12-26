---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/ledger/invoice/v1.toml
  - mappings/harvest/README.md
  - README.md
---

# 0008: A credit note is marked by `kind = "credit"`, not by a negative total

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #4 (merged 2026-12-25). Where
> this record says "reason not recorded", the source gives no reason.

## Question

How does an invoice record say it is a credit note?

## Constraints

- The tested vendor has no credit-note type: an invoice with a negative total is one.
- Before this decision the invoice contract refused a negative total.
- A credit note can offset one invoice or stand alone, such as a refund of unused prepaid
  funds.

## Options

### A: The sign alone: a negative total is a credit note

- **Buys:** No new field, and it matches how the vendor represents credits.
- **Costs:** A zero-total document is ambiguous, and a negative total entered by mistake
  passes as a credit.

### B: A `kind` field (`invoice` or `credit`), with the sign checked against it

- **Buys:** A credit is declared, so a negative total without `kind = "credit"` is refused,
  and a zero-total document is never ambiguous. A `credits` field can name the invoice it
  offsets.
- **Costs:** One more field, and an importer must set it from the vendor's sign.

## Choice

B. The README gives the reason: one field marks it, "rather than a sign alone, so a
zero-total document is never ambiguous and a negative total is never an error passed off as
a credit." Pull request #4 puts it as "a negative total is never accepted by accident."

- A lost for those two reasons.

Consequences: the Harvest mapping sets `kind = "credit"` on an invoice with a negative
total and never sets `credits`, because the vendor records no invoice a credit offsets.

## Revisit if

- A ledger standard the kit must follow marks credit notes some other way.

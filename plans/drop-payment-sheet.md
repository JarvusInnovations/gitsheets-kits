---
status: done
depends: [sync-state-files]
specs:
  - specs/payments-and-rates.md
  - specs/sync-modules.md
pr: 17
---

# Plan: no payment contract, and no payments sheet

## Scope

In: removing the `gitsheets.io/ledger/payment/v1` contract, the example ledger's `payments`
sheet, `tools/check_payments.py`, and the Harvest mapping of invoice payments with its part of
the back-test; saying in the specs and READMEs where a payment will be recorded, and where to
read whether an invoice is paid until then.

Out: the transaction contract itself; any change to the Harvest mirror, which keeps its
`invoice-payments` sheet and vendor contract; any change to the invoice or customer contract.

## Implements

- `specs/payments-and-rates.md`: *Payments*.
- `specs/sync-modules.md`: *The Harvest module*.

## Approach

1. Delete the contract at its source and in its rendered copies. Nothing is published yet, so
   no version has to be kept.
2. Drop the sheet from the module manifest, the mapping, `load.sh` and the examples.
3. Leave alone what an earlier version wrote: a workspace's `payments` records are no longer
   read or changed.

## Validation

- [x] The rendered contracts are what `tools/build-contracts.py` gives, with no payment contract
- [x] The Harvest mapping writes no payments, and its other sheets are byte for byte as before
- [x] The mirror's `invoice-payments` still sync and validate
- [x] A workspace that has payments from an earlier version reconciles and passes `check`, with those records untouched
- [x] All checks pass locally and in CI

## Risks / unknowns

- **Settlement is not worked out anywhere** until there is a transaction contract. The mirror
  says what the vendor says.

## Notes

- CI passed on the commit before this closeout.
- The mapping was compared on the fixture, before and after. The workspace with payments was an invented one made with the earlier version, checked by hand; no test in the repository holds it.
- No field of a mapped invoice came from a payment record.

## Follow-ups

- Deferred: the transaction contract, with a line that settles an invoice, is separate work.

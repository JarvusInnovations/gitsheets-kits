---
status: in-progress
depends: []
specs:
  - specs/payments-and-rates.md
---

# Plan: payment and rate contracts, with Harvest vendor contracts and mapping

## Scope

In: the ledger `payment` contract; the `cost-rate` contract beside the existing billable `rate`; the lookup rule and a check that applies it; Harvest vendor contracts for `invoice-payments`, `user-cost-rates` and `company`, and `due_amount` on the vendor invoice; the mapping of payments and cost rates; syncing the two child sheets; invented example records and fixtures; tests and docs.

Out: a journal-entry contract for write-offs; importing Harvest's dated default billable rate history, which the mirror does not export; a role scope on rates (the data has no role rates); `--reconcile` for the child sheets.

## Implements

- `specs/payments-and-rates.md`: the payment contract and its rules (`tools/check_payments.py`); the cost-rate contract; the lookup rule (`tools/rates.py`, `tools/check_rates.py`); the Harvest vendor contracts, mapping and sync; the vendor-data limits, stated in the READMEs.

## Approach

1. Author the kit contracts in `tools/build-contracts.py` and the vendor contracts in `tools/build-harvest-contracts.py`, then render both with `tools/vendor-contracts.sh`.
2. Move the rate lookup into `tools/rates.py`, which returns one, none or ambiguous, with a cost-rate variant. `draft_invoices.py` keeps pricing through it.
3. Add `payments` to the ledger example and `cost-rates` to the timesheet example, written by `tools/make-example.sh`.
4. Split the Harvest mapping into an in-memory build and a writer, so checks on a real mirror run without writing records anywhere. Map payments and cost rates, and count the lookup outcomes in `report.json`.
5. Add the payment reconciliation to `backtest_invoices.py`.
6. Teach `sync.sh` to fetch child resources per parent, GET only.

## Validation

- [ ] Every record of `invoice-payments` and `user-cost-rates` in a real mirror validates against the new vendor contracts (counts in the PR)
- [ ] The fixture validates against all eleven vendor contracts, and broken records are tallied
- [ ] `scripts/validate.sh`, `mappings/harvest/tests/test_reimport.sh` and `tests/test_markdown_sheet.sh` pass
- [ ] The example payments and cost rates conform, and invalid ones are refused
- [ ] `tools/check_payments.py` and `tools/check_rates.py` pass their tests
- [ ] The mapping carries every payment of a mapped invoice, and payments reconcile with the vendor's paid amounts (counts in the PR)
- [ ] The rate-lookup outcomes over the real mirror's entries are counted (in the PR)
- [ ] The sync fetches payments and cost rates from canned pages, GET only, and keeps dry run and the watermark

## Risks / unknowns

- **Payments and the watermark.** An incremental sync fetches payments only for invoices whose `updated_at` moved. That assumes recording a payment touches its invoice, which it should because the invoice's `due_amount` changes.
- **Cost-rate changes and the watermark.** Changing a cost rate may not touch the user record, so the sync asks for every user's cost rates on every run.

## Notes

## Follow-ups

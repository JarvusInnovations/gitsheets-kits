---
status: done
depends: [payments-and-rates]
specs:
  - specs/payments-and-rates.md
  - specs/principles.md
pr: 8
---

# Plan: rate on the invoice line, stamped rates carried as data, cost rates on the person

## Scope

In:

- `billed_rate` on the billing extension, written by importers only, valid only with
  `billed = true`.
- The single-rate rule for invoice lines that list time entries, and the check for it and
  for an entry whose `billed_rate` disagrees with its line.
- One helper that resolves the rate of a billed entry (line, else entry, else unknown),
  shared by the tools.
- The Harvest mapping copies the stamped rate of billed entries into `billed_rate`, and no
  longer builds Rate records from stamps, counts their conflicts or re-prices entries
  (`rate_check_*`).
- `tools/draft_invoices.py` prices only unbilled time from Rate records; the
  `--include-billed` option goes. The back-test prices billed time by the resolved billed
  rate.
- Cost rates move onto the person record as `cost_rates`; the cost-rate contract and the
  `cost-rates` sheet go. Mapping, tools, example, fixtures, tests and docs follow.
- The all-or-nothing principle, and removing every passage that gives access, review rules,
  code owners or sensitivity as a reason to split data.

Out: the vendor contracts (unchanged); `sync.sh` (it writes vendor records only, and
cost rates still arrive in the `user-cost-rates` vendor sheet).

## Implements

- `specs/payments-and-rates.md`: *Rates* (Rate records as the forward price list, never
  rebuilt from history); *Cost rates* on the person and their lookup; *The rate of billed
  time* (the field, the single-rate rule, the resolution order, the two new checks); the
  Harvest mapping of cost rates and billable rates.
- `specs/principles.md`: the repository is read all or nothing; done-through keeps its
  own sheet for its write pattern only.

## Approach

Decisions: [0002 rate on the invoice line](../specs/decisions/0002-rate-on-the-invoice-line.md).

1. Contracts (`tools/build-contracts.py`, rendered with `tools/vendor-contracts.sh`):
   `billed_rate` on `time-entry-billing/v1` with a dependency on `billed = true`;
   `cost_rates` on `person/v1`; the single-rate rule in the invoice line and contract
   descriptions; no `cost-rate/v1`; the time entry's `billable` and the rate's descriptions
   point at the new homes.
2. `tools/rates.py`: `CostRates` reads the people's `cost_rates`; a new `BilledRates`
   resolves billed rates from sent invoice lines, then the entry.
3. `tools/check_billing.py`: the two new rules and the count of billed entries by rate
   source. `tools/check_rates.py`: billable lookups over unbilled billable entries,
   billed rates by source (with `--ledger`), cost rates from people.
   `tools/check_done_through.py`: `billed_rate` is a billing field.
   `tools/accept_invoice.py`: voiding also removes `billed_rate`.
4. `tools/draft_invoices.py`: split pricing from line building, so the back-test can build
   lines from billed entries priced by `BilledRates`; drop `--include-billed`.
   `scripts/validate.sh` step 5 drafts from a copy of the example with the invoice's
   billing removed.
5. Example (`tools/make-example.sh`): cost rates on the people; `billed_rate` on the
   imported entry; two unbilled billable entries in February so the Rate lookup has
   something to price.
6. Harvest mapping: drop `derive_rates` and the re-pricing check; copy stamps on billed
   entries; build `cost_rates` per person; drop the `rates` and `cost-rates` outputs and
   loads; update the back-test.
7. README, mapping README, sheet comments: the new homes, the principle, and no access or
   review reasons for splitting data.

## Validation

- [x] `specops decisions` lists 0002 at `proposed` with no warnings
- [x] The contracts accept `billed_rate` with `billed = true` and refuse it without, and refuse a person cost rate below zero or without a currency (`scripts/validate.sh`)
- [x] `tools/check_billing.py` flags a line listing entries whose amount is not quantity times unit amount, and an entry whose `billed_rate` differs from its line (tests)
- [x] `tools/check_rates.py` reports billed rates by source and cost rates from the person records (tests)
- [x] The mapping writes no Rate records and no `rate_check_*` counts; billed stamped fixture entries carry `billed_rate`; the unbilled stamped one does not (`test_reimport.sh`)
- [x] `scripts/validate.sh`, `tests/test_markdown_sheet.sh` and `mappings/harvest/tests/test_reimport.sh` pass
- [x] Real mirror, in memory, counts only: entries mapped, billable, carrying `billed_rate`, billed with no rate and no line, persons with cost rates and items, zero Rate records, and invoices and payments matching to the cent unchanged (1,528 and 1,652)
- [x] No passage in the repository gives access, review rules, code owners or sensitivity as a reason to keep data in its own sheet or file
- [x] CI passes on the pull request

## Risks / unknowns

- **Stamps on unbilled time are dropped.** They stay in the mirror, reachable by `origin`,
  and the next import carries them once the source bills the time.
- **Fixture and example churn.** The person contract changes in place at `v1`; this is
  allowed only because nothing is released.

## Notes

- Real mirror, in memory through `build()`, counts only: 108,602 entries mapped, 66,971 billable, 61,223 billed. 60,758 billed entries carry `billed_rate`; 465 billed entries have no rate and no line (none of them stamped). 3,976 stamps on unbilled entries were left in the mirror. 116 people carry a cost-rate list, 162 items in all; cost lookups are unchanged (106,967 one, 1,635 none, 0 ambiguous). The mapping produced zero Rate records. All 1,528 invoices still total to the cent and all 1,652 payments map, with every invoice's paid amount agreeing.
- `starts_on` on a cost-rate item stays optional: 116 of the 162 real items have no start date, because the vendor's first cost rate for each person has none.
- `billed_rate` was chosen over a field on any stamped entry: an entry stamped by the source but billed later by the kit would otherwise carry a rate that competes with the Rate record that prices it, and the line check would flag it in normal use.
- Lines in the example invoice reorder, because the producer now groups by unit amount rather than by rate id. Totals are unchanged.
- No other place splits data for access reasons. The `notes` passage on private work logs is about text shown to clients, not access; rates, payments and week approvals are separate sheets for how they are written.
- CI passed on the head before this closeout commit, and runs again on it.

## Follow-ups

None.

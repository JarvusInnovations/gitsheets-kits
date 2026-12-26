---
status: done
depends: [payments-and-rates]
specs:
  - specs/payments-and-rates.md
  - specs/principles.md
pr: 8
---

# Plan: rate on the invoice line, stamped rates carried as data, cost rates on the person, project billing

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

- Added on the same pull request: the principle that imports are faithful and what the
  kit creates is normalized; a `billing` table on the project (method, fee, budget), kept
  consistent with `billable`; the producer drafting time lines only for `hourly`
  projects; the mapping of Harvest's billing settings and budgets; and Harvest's current
  rates on active projects copied as the starting price list, dated by the export run.
  This needs thin vendor contracts for task and user assignments, and typed project and
  user fields.

Out: `sync.sh` (it writes vendor records only; cost rates still arrive in the
`user-cost-rates` vendor sheet, and the assignment sheets are written by a full export).

## Implements

- `specs/payments-and-rates.md`: *Rates* (Rate records as the forward price list, never
  rebuilt from history); *Cost rates* on the person and their lookup; *The rate of billed
  time* (the field, the single-rate rule, the resolution order, the two new checks); the
  Harvest mapping of cost rates and billable rates.
- `specs/principles.md`: the repository is read all or nothing; done-through keeps its
  own sheet for its write pattern only; imports are faithful, kit records normalized.
- `specs/payments-and-rates.md`: *Project billing*; the Harvest mapping's *Starting price
  list* and *Project billing*.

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
8. Project billing: `billing` on `project/v1` with an if/then tying `hourly` and
   `fixed_fee` to `billable = true`; vendor contracts for the assignment sheets and the
   typed fields; `draft_invoices.py` skips and counts time on `fixed_fee` and `none`
   projects; the mapping builds `billing` and the starting Rate records, with re-import
   reuse; fixture assignments, an export run and a fixed-fee project; tests and docs.

## Validation

- [x] `specops decisions` lists 0002 at `proposed` with no warnings
- [x] The contracts accept `billed_rate` with `billed = true` and refuse it without, and refuse a person cost rate below zero or without a currency (`scripts/validate.sh`)
- [x] `tools/check_billing.py` flags a line listing entries whose amount is not quantity times unit amount, and an entry whose `billed_rate` differs from its line (tests)
- [x] `tools/check_rates.py` reports billed rates by source and cost rates from the person records (tests)
- [x] The mapping writes no Rate records from stamps and no `rate_check_*` counts; billed stamped fixture entries carry `billed_rate`; the unbilled stamped one does not (`test_reimport.sh`)
- [x] `scripts/validate.sh`, `tests/test_markdown_sheet.sh` and `mappings/harvest/tests/test_reimport.sh` pass
- [x] Real mirror, in memory, counts only: entries mapped, billable, carrying `billed_rate`, billed with no rate and no line, persons with cost rates and items, zero Rate records from stamps, and invoices and payments matching to the cent unchanged (1,528 and 1,652)
- [x] No passage in the repository gives access, review rules, code owners or sensitivity as a reason to keep data in its own sheet or file
- [x] The project contract refuses `hourly` or `fixed_fee` without `billable = true`, a fee on a non-fixed-fee project, and a budget with both or neither of `minutes` and `amount` (`scripts/validate.sh`)
- [x] `draft_invoices.py` drafts no time lines on `fixed_fee` and `none` projects, and counts the skipped time (tests)
- [x] The mapping maps billing methods, fees and budgets, and makes starting Rate records only on active projects, dated by the export run, honouring `use_default_rates`; re-import makes no duplicates (`test_reimport.sh`)
- [x] Real mirror, counts only: projects by method, fixed fee with and without a fee, budgets by kind and period, Rate records by scope, lookup outcomes for unbilled billable entries on active projects; invoices, payments and `billed_rate` counts unchanged
- [x] CI passes on the pull request

## Risks / unknowns

- **Stamps on unbilled time are dropped.** They stay in the mirror, reachable by `origin`,
  and the next import carries them once the source bills the time.
- **Fixture and example churn.** The person contract changes in place at `v1`; this is
  allowed only because nothing is released.

## Notes

- Real mirror, in memory through `build()`, counts only: 108,602 entries mapped, 66,971 billable, 61,223 billed. 60,758 billed entries carry `billed_rate` (unchanged by the project-billing work); 465 billed entries have no rate and no line. 3,976 stamps on unbilled entries were left in the mirror. 116 people carry a cost-rate list, 162 items in all; cost lookups 106,967 one, 1,635 none, 0 ambiguous. All 1,528 invoices still total to the cent; all 1,652 payments map and every invoice's paid amount agrees.
- Project billing on the real mirror: 372 projects `hourly`, 192 `none`, 52 `fixed_fee` (51 with a fee, 1 without). Budgets: 264 minutes over the project, 19 monthly; 77 amounts over the project, 1 monthly; 11 per-person, per-task or task-fee budgets kept in `x_harvest`. No project contradicts its `billable`. Every record of the two new vendor sheets validates (5,163 task and 2,378 user assignments).
- Starting price list on the real mirror: 21 Rate records (9 project, 12 project and person, 0 project and task), none with `starts_on`, one active project rate with no value, archived projects skipped. Of 1,061 unbilled billable entries on active projects, all 1,061 get exactly one rate, none ambiguous. A first version dated these rates by the export run, which priced none of that time (all of it is older); the project owner decided they apply since always, as the source would price the same time today, and a rate added later takes over from its own `starts_on`.
- `billing.fee` is optional on `fixed_fee` because one real fixed-fee project has no fee. The billable pairing is one-way (`hourly` and `fixed_fee` require `billable = true`; `none` allows either) because 129 real projects are billable with no billing mode.
- `starts_on` on a cost-rate item stays optional: 116 of the 162 real items have no start date.
- `billed_rate` was chosen over a field on any stamped entry: an entry stamped by the source but billed later by the kit would otherwise carry a rate that competes with the Rate record that prices it.
- Lines in the example invoice reorder, because the producer now groups by unit amount rather than by rate id. Totals are unchanged.
- No other place splits data for access reasons. The `notes` passage on private work logs is about text shown to clients, not access; rates, payments and week approvals are separate sheets for how they are written.
- Decision record 0002 lost its *Revisit if* section: neither condition was stated in the discussion. It stays `proposed`.
- CI passed on the head before this closeout commit, and runs again on it.

## Follow-ups

None.

---
status: in-progress
depends: [rate-stamp-and-embedding]
specs:
  - specs/customers.md
---

# Plan: a ledger customer contract, and the client's customer

## Scope

In: the `gitsheets.io/ledger/customer/v1` contract, adopted by the example ledger's
`customers` sheet; an optional `customer` on the timesheet client; resolving a project's
customer through its client in `tools/draft_invoices.py`; two new rules in
`tools/check_billing.py`; stating what `invoice.project` and `lines[].project` name; the
Harvest mapping of clients into customers; README fixes, including the stale "Budgets and
fixed fees" line.

Out: payment terms setting `due_on` automatically (the producer drafts without dates); a
contacts contract; mapping Harvest's contacts sheet.

## Implements

- `specs/customers.md`: the customer contract; the client's `customer` and its resolution;
  what an invoice's project fields name; the two checks; the Harvest mapping.

## Approach

1. Contract sources in `tools/build-contracts.py`: `customer/v1`; `customer` on
   `client/v1`; reference wording on `invoice.customer`, `invoice.project` and
   `lines[].project`. Render with `tools/vendor-contracts.sh`.
2. `ledger/.gitsheets/customers.toml` implements the contract; `tools/make-example.sh`
   gives the example customer billing details.
3. `tools/draft_invoices.py` resolves customers through clients; `--customer` takes a
   customer id.
4. `tools/check_billing.py`: a client whose resolved customer is missing, and an invoice
   whose customer is missing.
5. Mapping: customers carry `active`, `currency` and `x_harvest.address`; clients get no
   `customer`.
6. Tests, `scripts/validate.sh` refusals, README and mapping README.

## Validation

- [ ] The contracts render and the example ledger's customers verify against `customer/v1`
- [ ] `scripts/validate.sh` refuses a customer without a name, with a bad contact email, or with negative payment terms, and accepts a client with a `customer`
- [ ] `tools/check_billing.py` reports a client whose resolved customer is missing and an invoice whose customer is missing (tests)
- [ ] `tools/draft_invoices.py` drafts for the client's `customer` when set, and for the same id otherwise (tests)
- [ ] The mapping writes customers that verify, with `active`, `currency` and the address in `x_harvest`, and no client `customer` (`test_reimport.sh`)
- [ ] `scripts/validate.sh`, `tests/test_markdown_sheet.sh` and `mappings/harvest/tests/test_reimport.sh` pass
- [ ] Real mirror, counts only: customers that validate, clients with a missing resolved customer (0), invoices with a missing customer (0), invoices and payments unchanged (1,528 and 1,652)
- [ ] CI passes on the pull request

## Risks / unknowns

- **Real client records may carry values the contract refuses** (a currency outside the
  pattern, an empty name). The real-mirror run shows whether any rule has to relax.

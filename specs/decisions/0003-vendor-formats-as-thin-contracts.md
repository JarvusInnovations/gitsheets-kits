---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - mappings/harvest/README.md
  - README.md
---

# 0003: A vendor's own format is a thin contract, mapped by a declared mapping

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #2 (merged 2026-12-25), with
> the mapping rebuilt on it in pull request #3. Where this record says "reason not
> recorded", the source gives no reason.

## Question

How does data from a vendor's tracker get into the kit contracts: mapped straight from
the vendor's export into the kit's records, or kept first in the vendor's own shape and
mapped from there?

## Constraints

- Vendor records carry fields whose meaning is not obvious from the data. On the tested
  vendor, `rounded_hours` is computed on every read from the account's current rounding
  setting, and invoice line amounts are frozen when the invoice is made.
- The first draft's importer (pull request #1) read the vendor's export directly.

## Options

### A: Map vendor data straight into the kit contracts

- **Buys:** One step and no extra sheets. Nothing to keep in step but the importer.
- **Costs:** The vendor's records are not kept in full, so nothing can be checked or mapped
  again from them later, and what each vendor field means lives only in the importer's
  code.

### B: A lossless mirror in the vendor's shape, a thin vendor contract, and a declared mapping

- **Buys:** The mirror loses nothing. It is validated against a vendor contract whose
  field descriptions record what the fields mean, and the mapping refuses a mirror that
  does not validate. The contract types only what a mapping reads, so the rest of the
  vendor's data passes through.
- **Costs:** A second set of contracts to keep, a mirror repository to sync, and a mapping
  that depends on both.

## Choice

B. Pull request #2 states the design ("A vendor's own record format is a contract too")
and what it gives: a lossless mirror, validated against a thin vendor contract, with a
separate, declared mapping into the vendor-neutral contracts. It gives no separate reason
against option A.

- A lost: reason not recorded beyond the gains of B listed above.

Consequences: each vendor gets its own contracts under `contracts/<vendor domain>/`, a
mirror validator and a mapping; the mapping reads a mirror branch from git, never an
export file.

## Revisit if

- Keeping a mirror and vendor contracts costs more than it saves, for example for a vendor
  whose export is already in a stable, documented format that maps one to one.

---
status: in-progress
depends: [xero-sync-module]
specs:
  - specs/sync-modules.md
---

# Plan: Xero's general ledger from a report a person exports

## Scope

In: steps a bookkeeper can follow to export Xero's "General Ledger Detail"; a command that reads
the Excel file into two sheets of the Xero mirror; a manifest entry for a sheet that does not come
from the API; tests with an invented export.

Out: keeping the exported file; matching a journal to its document; mapping the ledger into the
kits' sheets; other reports; filing these sheets by another layout.

## Implements

- `specs/sync-modules.md`: *The Xero module*, the general ledger; *The manifest*, `read_from`;
  *Raw mirrors*, the exception to "straight from the API".

## Approach

1. `mappings/xero/ledger_export.py`: the xlsx with the standard library, the report's rows, and the
   checks. It knows nothing of git.
2. `xero_sync.py import-ledger`: compares with the mirror, refuses or writes through
   `mirror.write_mirror`, so the commit, schemas, state sheet and read-back are those of a sync.
3. The mirror step passes over the sheets marked `read_from = "export"`.

## Validation

- [ ] Columns in any order give the same records; a missing essential column is named
- [ ] A line with an empty Source is kept, and a tracking column is kept under its header
- [ ] An unbalanced journal, and an account that misses its Net movement, stop the import
- [ ] The same export again makes no commit; a longer one adds only the new journals
- [ ] A changed or dropped journal is reported and nothing is written until `--replace`
- [ ] The mirror validates after an import, and an API sync before or after leaves the sheets alone
- [ ] A real export imports whole, adds up and validates
- [ ] All checks pass locally and in CI

## Risks / unknowns

- **One report layout was seen.** Another locale may word the period differently; `--from` and
  `--to` cover that, and any other unknown row stops the import.

## Notes

## Follow-ups

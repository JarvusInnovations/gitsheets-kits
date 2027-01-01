---
status: done
depends: [sync-modules]
specs:
  - specs/sync-modules.md
  - specs/principles.md
pr: 15
---

# Plan: a Xero module that mirrors straight from the API

## Scope

In: a `pull` module that mirrors one Xero organisation into a gitsheets branch with no export
in between; the parts another API module will need as shared code; modules that only mirror;
schemas inferred from records; the layout as a setting; tests against an invented Xero; the
docs.

Out: mapping Xero records into the kits' sheets; writing to Xero; reports, history and attached
files; a mirror of the books as they stood on a past date.

## Implements

- `specs/sync-modules.md`: *Raw mirrors*, *Reading an API*, *The Xero module*, and the manifest's
  optional `map` and `inferred` schemas.
- `specs/principles.md`: when a published schema is not the mirror's.

## Approach

1. `sync/api.py`: the credentials file, the token exchange, a GET-only client with the limits.
2. `sync/mirror.py`: conversion, inferred schemas, layout, one commit per sync, resuming.
3. `mappings/xero/`: which collections there are, how each is paged, and the command.
4. The manifest schema, the library and the runner accept a module with no `map`.

## Validation

- [x] A first sync writes every collection as one commit; a second with nothing changed writes none
- [x] A changed record, a new one and a new field arrive in one commit, and the mirror validates
- [x] Refused collections are printed, recorded and named in the commit, and keep their records
- [x] The replaced refresh token is on disk before the next call, mode 600, with nothing left beside it
- [x] A list with no count is read to its end, an id twice in a pull stops the run, and a list cut short removes nothing
- [x] A stopped run does not go on with another organisation's credentials, and a failed write leaves nothing to go on from
- [x] A 429 is waited out as asked; a spent day stops the run, and the next one goes on
- [x] An edited date moves the record in one commit with nothing left behind; a removed date files it under `none`; a mirror pulled again from scratch has the same paths
- [x] A new layout files the sheet anew; two records at one path and one id at two paths are refused
- [x] Against a real organisation: read whole, validated, second run without a commit, and attached to a workspace branch with gitsheets' reconcile
- [x] CI passes on the pull request

## Risks / unknowns

- **`authorise` has not been run against Xero itself,** only against the invented one.
- **Journals, receipts, expense claims and payment services** were refused to the app used for
  the real run, so how they are read is tested only against the invented Xero.

- **Asking for archived invoices and deleted bank transfers,** and how Xero answers past the last
  page of a list with no count, rest on its published API description, not on a real run.

## Notes

- Xero answers `Organisation` with a list named `Organisations`. The first version read a missing list as an empty one; it is now an error.
- gitsheets needs every field a path uses to be required by the sheet's schema. That is why a missing date becomes `none` and is not left out.
- `git update-index` was run once per file in `write_tree`; it now takes all of them at once, because filing a large sheet anew touches every record.
- `mappings/harvest/tests/test_import.sh` compares a sorted list of paths, so it passes only in the C locale, as in CI; elsewhere run it with `LC_ALL=C`.

## Follow-ups

- None

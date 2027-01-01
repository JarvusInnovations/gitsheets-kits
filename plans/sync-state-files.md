---
status: done
depends: [sync-modules, safe-reimport]
specs:
  - specs/sync-modules.md
  - specs/principles.md
pr: 16
---

# Plan: the kit's sync state beside gitsheets' source declarations

## Scope

In: the kit's state per source moved from `.gitsheets/sources/<name>.toml` to
`.sync/<name>.toml`; that folder left to gitsheets' own declarations, in the form gitsheets 2.22
reads; workspaces that have the older file; working beside gitsheets' own reconcile, which may
attach or move a source with no record brought in; tests and docs.

Out: making the reconcile commit through gitsheets' own reconcile; replacing the kit's
references with gitsheets' typed references; the `.sync/imports/` files, which already were
outside `.gitsheets/`.

## Implements

- `specs/sync-modules.md`: *Sources*, *Reconcile*, *Import*, *Checks*.
- `specs/principles.md`: where the pin is, and the one place a branch is named.

## Approach

1. `synclib.py`: a state file and a declaration, each with its own path, reader and renderer.
   The state is read from the older place when `.sync/` has none.
2. `run.py reconcile` writes the declaration first, when there is none or the file is the older
   state, then brings records in, then writes the state. One commit, as before.
3. `check` holds the state's pin to the trailers, and allows a commit of gitsheets' own
   reconcile, which moves the source and leaves the pin.
4. Every module goes through the same runner, so no module changes. A module that only mirrors
   has no state, and is attached with gitsheets' own reconcile.

## Validation

- [x] gitsheets' own `sources --check` accepts what a reconcile writes
- [x] A source attached with gitsheets first is brought in by the next reconcile, from the same commit
- [x] A source gitsheets moved further than the records loses no change at the next reconcile
- [x] A workspace with the older file: `status` and `check` read it, gitsheets refuses it, one reconcile moves it with the state unchanged and no record touched, and the next does nothing
- [x] A mirror commit outside the declared ref, and one behind where the source stands, are refused
- [x] The rollups are fresh after a reconcile that writes a declaration
- [x] All checks pass locally and in CI

## Risks / unknowns

- **An older kit does not find the new file.** It would see a workspace with records and no pin,
  and refuse without `--base`. Everyone who reconciles one workspace should update together.

## Notes

- The pin could be read from the history, where gitsheets finds it. It is kept, because
  gitsheets' own reconcile moves a source without bringing records in, and the changes between
  would then be skipped without a word.
- gitsheets 2.22 still lets records be written beside a file in the older form. It refuses only
  the commands that read sources.

- CI (gitsheets and gitsheets-axi `^2.22`) passed on the commit before this closeout.
- `mappings/harvest/tests/test_import.sh` compares a sorted list of paths, so it needs `LC_ALL=C` where the locale sorts `/` and `.` another way. It did before this change too.

## Follow-ups

None.

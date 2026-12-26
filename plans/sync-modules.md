---
status: done
depends: [ledger-customer]
specs:
  - specs/sync-modules.md
  - specs/principles.md
issues: [11, 12]
pr: 10
---

# Plan: the Sync module interface, with Harvest as its first module

## Scope

In: the manifest and its schema; the calling convention and exit codes; the shared library
(`sync/synclib.py`, `sync/synclib.sh`) and the runner (`sync/run.py`); source files,
reconcile commits with the mirror as an extra parent, a trailer and a pin; the reference
parser for both spellings; the lineage, reference and claimed-exactly-once checks; the push
contract with a test double; the Harvest module converted (manifest, `map.sh`, the skipped
list, `sync.sh` on the shared shell library); tests and CI; README and mapping README.

Out: a real push implementation (no `pull-push` module exists yet); the other accounting,
second accounting and bank modules; attaching invoice PDFs during a reconcile (`load.sh
--pdfs` still does it in the two-repository layout); moving the live workspace (the steps are
documented, not run); the typed reference field in gitsheets.

## Implements

- `specs/sync-modules.md`: the manifest and schema, calling convention, runner commands and
  exit codes, source files, reconcile, push and its proof, references, the three checks, the
  shared library, the Harvest module.
- `specs/principles.md`, *Mirrors are dumb, and live apart from human work*: mirror lines
  written only by their module, sources pinned by commit, reconcile commits bound by parent,
  trailer and pin, references by source, sheet and key, claimed exactly once.

## Approach

Decisions: [0003 synced data on mirror commits, bound by lineage](../specs/decisions/0003-synced-data-on-mirror-commits-bound-by-lineage.md).

1. `sync/module.schema.json`, and a small JSON Schema validator in `synclib.py` for the
   keywords it uses (no new dependency).
2. `synclib.py`: manifest loading; `Tree` (a commit's sheets from git objects, moved out of
   the Harvest mapping's `Mirror`); temporary branches; `init_mirror` and `reconcile_commit`
   with `git mktree`/`commit-tree`/`update-ref` and a private index; `Ref`, `parse_ref`,
   `format_ref`; source files; the three checks; stub-mode paging; `upsert`.
3. `synclib.sh`: `sl_http_get` (stub mode), `sl_fetch_list`, `SL_JQ_LIB`, `sl_watermark`,
   `sl_upsert_sheet`, `sl_record_run`, pulled out of `sync.sh`, which then sources it with its
   output and messages unchanged.
4. `sync/run.py`: `status`, `init-mirror`, `mirror`, `validate`, `map`, `reconcile`, `push`,
   `check`.
5. Harvest: `module.toml`; `map.sh`; `harvest_to_timesheet.py` writes `skipped.jsonl` and
   otherwise byte-identical output.
6. Tests: `tests/test_sync_modules.sh` with invented test-double modules under
   `tests/sync-modules/`; the Harvest reconcile on the fixture; CI runs it.

## Validation

- [x] `scripts/validate.sh`, `tests/test_markdown_sheet.sh` and `mappings/harvest/tests/test_reimport.sh` pass, with `test_reimport.sh` and `test_harvest_sync.sh` unchanged in what they assert
- [x] The mapping's JSON Lines and `report.json` for the fixture are byte-identical before and after the conversion
- [x] Manifest schema: the Harvest and test-double manifests conform; a missing direction, a direction outside the two, a `pull` module with a push command, `generated` schemas without a generate command, a credential that is not a variable name, and an incremental mirror without a watermark sheet are refused
- [x] Runner exit codes: 0, 1 (a mirror that does not validate), 2 (usage, unknown module, bad manifest), 3 (push not proven), 4 (push on a `pull` module; a change set without approval)
- [x] Push through a test double: dry run writes nothing; an approved push is written and proven by the re-mirror; a vendor that drops a change fails with exit 3
- [x] Reconcile commit: two parents (working tip, mirror commit), the trailer, the pin; the working tree and index untouched; no mirror file in the tree; a second reconcile finds the first's mirror commit as merge base and counts the files changed since; reconciling the pinned commit again does nothing
- [x] Lineage check passes on reconciled history and fails on a pin moved without a trailer, a trailer naming no parent, and a pin that is not reachable
- [x] References: both spellings parse to the same value; a reference to a record that exists only after the pin is invalid; a reconcile to a mirror state where a referenced record is gone fails and names it
- [x] Claimed exactly once: clean, unclaimed, double-claimed, and skipped-with-reason cases; it runs for Harvest on the fixture and is clean
- [x] Harvest reconciles from a `mirror/harvest` line in the workspace onto a `data` branch holding both kits' sheets, the records equal those `load.sh` writes, and `check` passes
- [x] CI runs the new tests; CI passes on the pull request

## Risks / unknowns

- **gitsheets reads by branch name only.** Steps that read a pinned commit point a temporary
  branch at it.
- **Refactoring `sync.sh` could change its output.** Its test is unchanged and must pass.

## Notes

- The mapping's JSON Lines, `report.json` and `invoice-pdfs.tsv` for the fixture were compared with those written by the script as it stood on `develop`: identical, with `skipped.jsonl` the only new file. `test_reimport.sh` and `test_harvest_sync.sh` are unchanged.
- Choices where the design was silent: the manifest is `module.toml` in the module folder, checked against `sync/module.schema.json` by a small validator in `synclib.py` (no new dependency); commands are argument lists whose first item is a file in the module; the map step also takes `--source`, so a module can write canonical references; the source file is `.gitsheets/sources/<name>.toml` and carries the skipped list as well as the pin, so every check runs from one working commit; the claims check is per claiming sheet, because one Harvest client is claimed both by a timesheet client and by a ledger customer; a record's references are its `origin` values at any depth; the older spelling's `@` suffix is a qualifier, so a changed starting rate still resolves; the reconcile squashes its loads into one commit whose parents are the old tip and the mirror commit; reconciling the pinned commit again is a no-op, and a pin that is not an ancestor of the new mirror commit is refused; runner exit 3 is a push not proven and 4 a refused push; `check` is a seventh runner command, and `init-mirror` an eighth.
- gitsheets reads by branch name only, so steps that read a pinned commit point a `sync-tmp/` branch at it and delete it after; the tests check none is left.
- Local runs (gitsheets and gitsheets-axi 2.21.0): `scripts/validate.sh` all checks passed; `test_markdown_sheet.sh` all expectations held; `test_reimport.sh`, `test_sync_lib.py` (24 tests) and `test_sync_modules.sh` all passed. CI passed on the head before this closeout commit, with the two new steps, and runs again on it.
- The fake-books test double is Python, so the runner is shown to run a module in another language than Harvest's shell.

## Follow-ups

- Issue [#11](https://github.com/JarvusInnovations/gitsheets-kits/issues/11): attach invoice PDFs during a Harvest reconcile
- Issue [#12](https://github.com/JarvusInnovations/gitsheets-kits/issues/12): read markdown sheets in the reference and claims checks
- Tracked as: the typed reference field in gitsheets, which replaces `parse_ref` and `format_ref` only

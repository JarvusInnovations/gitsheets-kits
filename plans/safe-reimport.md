---
status: in-progress
depends: [sync-modules]
specs:
  - specs/sync-modules.md
  - specs/principles.md
---

# Plan: importing again without losing or doubling records

## Scope

In: one rule for bringing a newer mirror into a workspace people edit, used by `reconcile` and
by a new `import` command for a mirror in a repository of its own; moved, deleted, edited and
app-made records; conflicts that stay open until settled; a dry run; the Harvest mapping's
dated rates under the same rule; `sync.sh` refreshing task and user assignments, and taking
deleted records out of the mirror on request; tests and CI; the docs.

Out: scheduling a sync; attaching invoice PDFs on import (issue 11); markdown sheets (issue
12); changing any live workspace or the scripts that run imports there; refreshing the company
record.

## Implements

- `specs/sync-modules.md`: *Bringing records in*, *Reconcile*, *Import*, the map step's
  `--previous`, `--unsettled` and `conflicts.jsonl`, `map.produces.together`, and the Harvest
  module's assignments and deletions.
- `specs/principles.md`: *Bringing records in never loses work done here*.

## Approach

1. `sync/threeway.py`: `merge_record` and `plan_sheet`, pure functions over the three versions
   and the state the last run left.
2. `sync/run.py`: `bring_in`, shared by `reconcile` and `import`. It maps the last and the new
   mirror commit, plans each sheet, and writes the plan on a temporary branch. A dry run stops
   there.
3. Where a moved record landed is read from the result, not computed from the path template.
4. The Harvest mapping: ids never collide with records made in the workspace; a changed rate is
   judged against the last mirror.
5. `load.sh` makes new repositories only.
6. `sync.sh`: assignments listed whole on every run; `--reconcile --remove`.

## Validation

- [ ] Moved entry: one record, at its new date, with its attachment
- [ ] Deleted entry: reported and kept without the flag, deleted with it, and an edited one kept even with it
- [ ] Locally edited entry: a clean merge keeps our fields and takes the source's; a true conflict leaves the record whole and is reported by every run until settled
- [ ] Minutes edited here and billed in the source is a conflict, not a merge
- [ ] App-made entry: byte for byte unchanged, also when its id is one the mapping would use
- [ ] The same import twice: no commit and no changes
- [ ] The dry run writes nothing, and its counts equal the real run's
- [ ] A workspace with no recorded mirror commit is refused without `--base`
- [ ] A rate changed on both sides is a conflict; one changed only here is left alone
- [ ] The mirror's repository gets no new ref from an import
- [ ] A sync refreshes task and user assignments; `--remove` removes only what Harvest answers 404 for
- [ ] The existing reconcile tests hold, and a reconcile passes `check` with a conflict open
- [ ] CI passes on the pull request

## Risks / unknowns

- **The first import into a workspace filled by an older script** needs the right `--base`. A
  wrong one shows up in the dry run as many local edits or conflicts.
- **Two mappings per run** double the mapping time.

---
status: done
depends: [sync-state-files]
specs:
  - specs/sync-modules.md
pr: 19
---

# Plan: a project lists the tasks it offers

## Scope

In: an optional `tasks` list on the timesheet project contract, and the rule a tool follows with
it; its references in the example's sheet config; filling it from Harvest's task assignments;
bringing a field a mapping gained into workspaces that already have the records; tests and docs.

Out: which people may work on which project; anything about the pair of a project and a task
(Harvest's billable flag, rate and budget per assignment); any change to task records.

## Implements

- `contracts/gitsheets.io/timesheet/project/v1.toml`: `tasks`.
- `specs/sync-modules.md`: *The manifest* (`added`), *Bringing records in* (*Fields the mapping
  gained*), *Reconcile*, *The Harvest module* (*A project's task list*).

## Approach

1. The contract source gains `tasks`, a list of ids, each once. Not a sheet of pairs: the
   timesheet has nothing to say about a pair, and a list is read with the project.
2. The example's `projects` config declares `tasks` as references to the `tasks` sheet.
   gitsheets 2.22.1 checks each id of a list, so the kit needs no check of its own.
3. `harvest_to_timesheet.py` fills the list from assignments with `is_active = true`. It fails if
   it would list a task it did not map. Tasks are written before projects.
4. Both sides of the three-way comparison are mapped by the same code, so a new field would look
   like one removed in the workspace and never arrive. The manifest therefore names added
   fields, and the state file which of them a workspace has been given. Until it has, the base
   is compared without them. Two other ways were set aside: treating the field's base as unknown,
   which would make every project a conflict; and taking the source's records whole, which
   loses edits.

## Validation

- [x] gitsheets refuses a project that lists a task that does not exist, on a write and in `check`, and the deletion of a listed task
- [x] The mapping lists the active assignments only, sorted, and a project with none gets no `tasks`
- [x] A workspace filled before the field existed gains it with the mirror unmoved; a project renamed there keeps its name; time entries are not touched; the next run does nothing
- [x] A list a person wrote is not overwritten, and one removed afterwards stays removed
- [x] All checks pass locally and in CI

## Risks / unknowns

- **A list is one value.** When a person edits a project's list and Harvest's assignments change
  too, the project is a conflict to settle, like any field changed on both sides.
- **No active assignment means no list,** so a tool offers every shared task there.
- **An older kit drops the record of added fields** from the state file when it reconciles. The
  next run of this one then brings the field in again: nothing is overwritten, but a list edited
  in between is reported as a conflict.

## Notes

- gitsheets 2.22.1 checks the ids of a list field on a write, in `check <sheet>` and when a listed
  task is deleted. `check <sheet> <file>` looks at one file's form only and does not resolve them.
- An open conflict is cleared by the next reconcile that does work. Editing the record to agree
  and then changing it again before one runs is read as a new change from the old base.
- No decision record was written: the list on the project is the owner's choice, and the ways of
  bringing in an added field that were set aside are under *Approach*.
- CI passed on the commit before this closeout.

## Follow-ups

None.

---
status: accepted
date: 2026-12-25
supersedes: []
superseded_by:
governs:
  - contracts/gitsheets.io/timesheet/time-entry/v1.toml
  - README.md
---

# 0005: Every time entry names a project; the task is optional

> Written after the fact from the pull request record: the decision was made by the
> project owner during design and recorded in pull request #3 (merged 2026-12-25). In pull
> request #1 the project was optional. Where this record says "reason not recorded", the
> source gives no reason.

## Question

Must every time entry name a project, or may it leave the project out?

## Constraints

- Time is totalled and billed by project.
- Trackers differ: some require a project on every entry, others do not.

## Options

### A: Project optional

- **Buys:** Any tracker's entries fit, including time with no project.
- **Costs:** Some time cannot be totalled by project.

### B: Project required, task optional

- **Buys:** All time can be totalled by project.
- **Costs:** Time with no project has to be given one (time off, for example, is logged to
  a project of its own until it has a contract), and an importer skips entries whose
  project it cannot find.

## Choice

B. The README gives the reason: "`project` is required, so all time can be totalled by
project." Pull request #3 states the change without a further reason.

- A lost because time with no project cannot be totalled by project.

Why the task stays optional: reason not recorded.

Consequences: the Harvest mapping skips entries without a known project and counts them,
and the rollups total minutes by project.

## Revisit if

- A widely used tracker allows entries with no project and adopters cannot assign one.

---
status: done
depends: [payments-and-rates]
specs: []
pr: 6
---

# Plan: adopt specops and record the design decisions

## Scope

In: install the specops skill in the repository; the `specs/` and `plans/` index files it
expects; an `AGENTS.md` (loaded by `CLAUDE.md`) that points agents at specops, `specs/`,
`plans/` and `specs/decisions/`; decision records for the design decisions made in pull
requests #1 to #5, with one-line links from the rules they shaped; a CI workflow running the
existing checks.

Out: `specs/principles.md`, the spec-drift auditor and command, and the specops session
hook; specs for the contracts that have no spec file yet; filing the issues the
`payments-and-rates` plan left as follow-ups.

## Implements

No behavior changes. This plan sets up the workflow: the index files, the agent pointers,
the decision records and their links, and CI for the checks the repository already has.

## Approach

1. `npx skills add JarvusInnovations/specops -s specops -y`, committed alone.
2. Write `specs/README.md`, `plans/README.md`, `AGENTS.md` and `CLAUDE.md`.
3. One record per decision, numbered in the order of the pull requests that made it, each
   marked as written after the fact, with "reason not recorded" wherever the pull request,
   README, contracts or commit messages give none.
4. A "Why:" line beside each governed rule in `README.md`, `mappings/harvest/README.md`
   and `specs/payments-and-rates.md`.
5. `.github/workflows/checks.yml` on pull requests and pushes to `develop`.

## Validation

- [x] `skills-lock.json` pins specops at the v2.1.0 commit
- [x] `specops decisions` lists ten accepted records with no warnings
- [x] `specops` shows no hygiene warnings
- [x] Every markdown file a record governs links back to it
- [x] `scripts/validate.sh`, `tests/test_markdown_sheet.sh` and `mappings/harvest/tests/test_reimport.sh` pass locally with gitsheets 2.21
- [x] The CI workflow passes on this pull request

## Risks / unknowns

- **Reasoning rebuilt after the fact.** The records are drawn from the written record, not
  from the design conversations, so some rejected options have no recorded reason.

## Notes

- All five source pull requests merged on 2026-12-25 in local time, the date on every
  record.
- The `payments-and-rates` plan was already done with its pull request; it is frozen and
  was not edited.

## Follow-ups

- Tracked as: the issues listed as "Issue to file" in the `payments-and-rates` plan are not
  filed yet.

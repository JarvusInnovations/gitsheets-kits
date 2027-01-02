# gitsheets kits

Record formats ("contracts") for gitsheets, with example repositories, checks and vendor
importers. `README.md` explains the formats; `specs/README.md` says where each kind of
desired state lives. This is a public repository: no client, person or account names, real
amounts, ids or hostnames in any file, commit or pull request. Fixtures and examples are
invented.

## Spec-driven development (specops)

This project uses spec-driven development. `specs/` is the source of truth for what
*should be true*; `plans/` is the work-in-flight DAG that bridges specs to merged code.
The **specops** skill (`.agents/skills/specops/`) carries the full methodology — invoke it
(the skill triggers on "spec", "plan", starting a feature, etc.) before writing specs,
planning, or building.

- **Specs lead.** Before changing behavior, change the spec or the contract source; bring
  code into conformance after. Spec↔code drift is a bug, not debt. Specs merge
  implemented-or-planned; a spec still being designed rides a draft planning PR, not
  `develop`.
- **Never a spec-only PR.** Open the branch and PR for the *feature*, start it with the
  `docs(specs):` commits and the plan (draft PR is fine), add the implementation on the same
  branch, and merge only when the plan is complete.
- **Write down the options you weigh.** When planning weighs real alternatives, draft a
  decision record in `specs/decisions/` during that conversation, before the spec change,
  and have the human review it. It holds the reasoning and the rejected options; the spec
  holds the rule. Read a rule's linked record before proposing to change the rule. No
  real alternative, no record.
- **`plans/` is the planning system — not your built-in plan mode.** Every chunk of work
  lands as a file in `plans/` that freezes to `done` as the durable record of what got
  built. The issue tracker, not `plans/`, is the backlog. Don't skip the plan for "small"
  changes.
- **When to author a plan depends on intent:** mapping out a batch of specs → finish the
  batch first, then propose a *set* of plans; speccing one bounded feature → draft the spec
  change and its plan in tandem; intent unclear → ask.
- **A spec change ripples to its plans.** After editing a spec, review the plans that
  implement it (`grep -l '<spec-path>' plans/*.md`) and offer to update them.

Query the DAG: `.agents/skills/specops/scripts/specops next` (what to work on next),
`.agents/skills/specops/scripts/specops dag` (graph) and
`.agents/skills/specops/scripts/specops decisions` (decision records and their checks).

## Checks

`scripts/validate.sh`, `tests/test_markdown_sheet.sh`,
`mappings/harvest/tests/test_reimport.sh`, `mappings/harvest/tests/test_import.sh` (an import
against work done in the workspace), `tests/test_sync_lib.py` (the sync module
library, and every module manifest against `sync/module.schema.json`),
`tests/test_sync_modules.sh` (the sync runner, offline),
`mappings/xero/tests/test_xero_sync.py` (the Xero module, against an invented Xero) and
`mappings/xero/tests/test_ledger_export.py` (its general ledger, from an invented export) must pass;
CI runs them on every pull request.
They need Python 3.11+, `jq`, and `gitsheets` and `gitsheets-axi` 2.22 or later on `PATH`.

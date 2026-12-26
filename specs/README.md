# Specs

This repository uses spec-driven development with the
[specops](../.agents/skills/specops/SKILL.md) skill. A spec says what must be true of a
contract, a check or a mapping. The implementation is brought into line with it, and a
difference between the two is a bug.

## Where the desired state lives

| What | Where |
| --- | --- |
| The fields, types and required fields of each kind of record | The contracts in `contracts/`. They are rendered from `tools/build-contracts.py` and `tools/build-harvest-contracts.py`; edit those, then run `tools/vendor-contracts.sh`. |
| Rules that shape every contract and sheet | `principles.md`. |
| Rules beyond one record, lookups, and how a vendor maps in | A spec file in this folder, such as `payments-and-rates.md` or `customers.md`. |
| What a sync module, its manifest and the runner must do | `sync-modules.md`; the manifest's fields are checked by `sync/module.schema.json`. |
| The format explained for people adopting it | `README.md` and `mappings/harvest/README.md`. They must agree with the contracts and the specs. Where they disagree, the contract or the spec wins. |
| Why an option was chosen over the others | A decision record in `decisions/`. |

A change to what must be true starts here: the contract source or the spec changes first,
in a `docs(specs):` commit, and the code follows on the same branch.

## Layout

```
specs/
├── README.md              # this file
├── principles.md          # rules that shape every contract and sheet
├── <topic>.md             # one file per area of rules: payments-and-rates.md, ...
└── decisions/
    └── NNNN-<slug>.md     # one decision record per question that was weighed
```

## Decision records

A record holds the options that were weighed, the one chosen, and why the others lost. It
never states current behavior: the contract or spec does that, and wins where the two
disagree. A record is frozen once accepted; a changed mind is a new record that supersedes
it. The rules are in
[decisions-protocol.md](../.agents/skills/specops/references/decisions-protocol.md).

A rule a record shaped links to it in one line ("Why: [0004](...)"), in the spec or README
that states the rule. A contract file cannot carry that link, so a record that governs a
contract is linked from the README's statement of the same rule.

Record 0001 was written after the fact, from the pull requests that made the decision. It
says so.

List and check them:

```console
.agents/skills/specops/scripts/specops decisions
```

# Plans

Specs say what must be true. Plans say how a piece of work gets there. Each file here is one
chunk of work: its scope, the specs it implements, what it depends on, and the checks that
prove it is finished. A plan merges with its work, marked `done` with its pull request, and
is then frozen as the record of what was built.

The protocol (frontmatter, body template, statuses, the closeout commit, follow-ups) is in
[plans-protocol.md](../.agents/skills/specops/references/plans-protocol.md).

There is no status table or graph here, because it would go stale. Ask the frontmatter:

```console
.agents/skills/specops/scripts/specops          # dashboard
.agents/skills/specops/scripts/specops next     # what is ready to work on
.agents/skills/specops/scripts/specops dag      # dependency graph
```

Future work that has not started is a GitHub issue, not a plan file.

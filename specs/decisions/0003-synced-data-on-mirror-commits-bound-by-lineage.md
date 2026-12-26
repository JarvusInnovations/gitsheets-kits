---
status: accepted
date: 2026-12-26
supersedes: []
superseded_by:
governs:
  - specs/principles.md
  - specs/sync-modules.md
  - README.md
  - mappings/harvest/README.md
---

# 0003: Synced data lives on mirror commits, bound to the working data by lineage

## Question

Where does data synced from an outside system live, and how does the working data that
people edit relate to it?

## Constraints

- A mirror's state is driven by a system we do not control. It changes on the vendor's
  schedule, not on the schedule of the people working in the workspace.
- A live workspace today keeps its mirror in one repository and its working data in another,
  and it has to keep working while the new layout is adopted.
- More modules are coming: two accounting systems (one with a push back to the vendor) and a
  bank. Some of those vendors publish a schema for their records; the one that shaped this
  kit does not.
- A record in the working data must keep pointing at the vendor record it came from, and a
  person or tool must be able to tell which vendor state a working commit was built from,
  and what changed in the vendor since.

## Options

### A: Mirror sheets on the working branch

- **Buys:** One branch, one tree. Tools see the vendor records and the working records side by
  side with no extra machinery.
- **Costs:** Machine-driven state is mixed with human work. A re-sync rewrites files in the
  history people work in, so their reviews, merges and conflicts carry vendor churn. The
  kit's contract rules would have to apply to vendor-shaped records, or carve them out.

### B: A separate repository per mirror

- **Buys:** Works, and exists today. The vendor's churn never touches the working repository.
- **Costs:** The relationship is invisible to the history: nothing in the working repository
  says which mirror state its records came from. A tool that sees one repository cannot follow
  a record to its source.

### C: A mirror commit history of its own, bound to the working branch by an extra parent on each reconcile commit, a trailer and a pinned source file

- **Buys:** The mirror changes on its own schedule, apart from human work. The working
  branch's history itself records the vendor state each reconcile was built from: the parent
  keeps the mirror's objects reachable and gives merge-base change detection, the trailer says
  which parent is which source when there are several, and the source file resolves a
  reference immediately from one working commit without walking history.
- **Costs:** A reconcile commit has to be built with git plumbing, so that the mirror's files
  never enter the working tree. Three records of one fact need a check that they agree.

### D: Bind sources by branch name, or by a stored remote-plus-branch mapping

- **Buys:** Simple to explain: the working data reads `mirror/<vendor>`.
- **Costs:** A branch is a movable pointer and is not part of the lineage. A reference could
  silently change meaning when the branch moves or is renamed, and a working commit checked
  out elsewhere could not say what it referred to.

### E: A commit trailer naming the source commit, instead of a parent

- **Buys:** Records the fact in the commit, with no unusual commit shape.
- **Costs:** Tools cannot walk it, and merge-base change detection is lost. It does not keep
  the mirror's objects reachable: a clone of the working branch may not have the commit the
  trailer names.

### F: References to mirror records by file path

- **Buys:** Trivial to resolve: open the file.
- **Costs:** A vendor record that changes date or name moves path, so the reference breaks
  while the record is still there.

### G: Hand-written vendor contracts for every module

- **Buys:** One way to make every mirror's schemas, as the first module already does.
- **Costs:** Right only where the vendor publishes no schema. Where it does, hand-writing them
  duplicates the vendor's own definition and drifts from it.

## Choice

C, with references by stable reference (source, sheet, key) and not by path, with direction
(`pull` or `pull-push`) first-class in each module's manifest, and with a mirror's schemas
generated from the vendor's published schema where one exists and hand-written only where
none does. The owner decided this in conversation: the mirror must be free to change on its
own schedule, apart from human work, and the history itself must record which source state
the working data was reconciled to.

- A lost because it mixes machine-driven state with human work, and a re-sync rewrites the
  history people work in.
- B lost because it hides the relationship from the history and from tools that see one
  repository. It stays supported as a transitional layout, because a live workspace uses it.
- D lost because branches are movable pointers outside the lineage, so a reference could
  silently change meaning.
- E lost because tools cannot walk a trailer, merge-base change detection is lost, and a
  trailer alone does not keep the objects reachable. C keeps the trailer for what it does do
  well: naming which parent is which source.
- F lost because a vendor record that changes date or name moves path.
- G lost because it is right only where the vendor publishes no schema.

## Revisit if

- gitsheets gains a typed cross-sheet reference field that can name another commit's tree.
  That changes the encoding of a reference, not this choice.
- A vendor's history cannot be kept as a linear series of commits (for example, it must be
  rewritten), so a pinned commit would stop being an ancestor of later ones.

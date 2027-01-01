# Principles

Rules that shape every contract and sheet in the kits. A spec or contract that disagrees
with one of these is wrong.

## A repository is read all or nothing

Anyone who can read a repository reads everything in it. Narrower access is the job of an
API gateway in front of the repository; direct access to the repository is only for people
with full access.

So data is never split into its own sheet, file or repository to control who sees it, or to
give it its own review rules or code owners. Embed what belongs together on the record it
describes. A sheet of its own needs a reason in how the data is written: who writes it, how
often, and what a check compares. The done-through sheet is one: the person record is
written rarely, by an administrator, and is shared with other apps, while the done-through
date is moved every week by the person or their agent, and its check compares two commits.

## Imports are faithful; what the kit creates is normalized

An importer carries what the source recorded, as the source recorded it, denormalized
where the source is. It never matches or normalizes records opportunistically: it does not,
for example, try to match the rate stamped on an entry to an invoice line, or rebuild rules
from recorded values. What the source holds that no kit field fits stays in the
importer's own extension fields (`x_<system>`), unchanged.

Records the kit creates itself are normalized: one home per fact. So the rate of an
imported billed entry is its stamp (`billed_rate`), and the rate of an entry the kit bills
is the unit amount of its invoice line.

## Mirrors are dumb, and live apart from human work

Data synced from an outside system is kept in two places with different rules. Why:
[0003](decisions/0003-synced-data-on-mirror-commits-bound-by-lineage.md).

**A mirror holds the vendor's records exactly as the vendor shapes them.** The vendor's field
names, one sheet per vendor entity type, nothing interpreted and nothing lost. None of the
kits' contract rules or guarantees apply to a mirror. They apply only on the working branch
(conventionally `data`), where a mapping turns mirror records into kit records.

**A mirror is its own line of commits, written only by its module.** Its state is driven by a
system we do not control, so it must be free to change on its own schedule, apart from human
work. A person never writes a mirror commit, and a mirror is never merged into anything. A
module conventionally pushes its mirror to a branch named `mirror/<vendor>` in the
workspace's repository, but that name is a convenience only: no data, check or reference
depends on a branch name, because a branch is a movable pointer outside the lineage. The one
place a branch is written down is gitsheets' declaration of the source, which says where to look
for newer commits and never which commit the data came from.

**The working branch names each source and pins it by commit.** The working branch carries
one small file per source, `.sync/<source>.toml`, holding the source's name
(for example `harvest`), the module that feeds it, and the id of the mirror commit the
working data was last reconciled to. Nothing about remotes or branches. Beside it, in
gitsheets' own form, `.gitsheets/sources/<source>.toml` declares the source to gitsheets.

**A reconcile commit binds the two by lineage.** The commit on the working branch that brings
mapped records in from a mirror does three things together:

1. It takes the mirror commit as an additional parent. Its tree is the working branch's own:
   only the mapped records and the source's files change, and no mirror file enters it.
2. It carries one trailer per source it reconciles, `Reconciled: <source>=<mirror commit id>`.
3. It writes the same commit id into that source's state file.

The parent keeps the mirror's objects reachable from the working branch and lets the next
reconcile find what changed by merge base. The trailer says which parent is which source when
there are several. The file resolves a reference at once, from one working commit, without
walking history. A check holds that the three agree on every reconcile commit and that each
pinned commit is reachable from the working commit.

**Working records point at mirror records by stable reference: source, sheet and key.** Never
by file path, because a vendor record that changes date or name moves path. The canonical
spelling is `<source>:<sheet>:<key>`, such as `harvest:time-entries:5001`. A reference is
valid when, from the working commit alone, its source resolves to the pinned commit, the sheet
opens in that commit's tree with that tree's own sheet config, and a record with that key is
there. A reference to a record that exists only after the pinned commit is invalid until a
reconcile moves the pin. gitsheets is planned to carry this as a typed reference field (with
the source optional, meaning the same tree); that swap changes how a reference is written and
nothing else.

**Every mirror record a mapping consumes is accounted for.** For each mirror sheet a mapping
declares it consumes, every record at the pinned commit is claimed by exactly one record of
each working sheet the mapping says claims it, or is listed as skipped with a reason. An
unclaimed record, a record claimed twice, and a record both claimed and skipped are failures.

**Bringing records in never loses work done here.** A mapped record that people can edit has
two authors, the vendor and the workspace. So a newer mirror is brought in by comparing three
versions of each record: as the last mirror commit maps, as the new one maps, and as the
workspace holds it. A field only one side changed takes that side's value. A record both sides
changed in the same place is reported and left alone. A record the vendor deleted is reported,
and deleted only when a person says so. A record that did not come from the vendor is never
touched.

**A vendor's published schema is the mirror's schema.** Where the vendor publishes a schema for
its records, the mirror's schemas are generated from it. Only where it publishes none are they
written by hand, as thin contracts. Where the published schema does not describe every field the vendor
really sends, a module that only mirrors may infer its schemas from its records. Such a schema
describes the mirror and does not check the vendor, and the module's spec names what the
published schema leaves out.

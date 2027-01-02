# Sync modules

What must be true of a sync module, the module that connects one outside system to a
workspace; of its manifest; of the runner and shared library every module uses; and of the
Harvest and Xero modules. The rules for mirrors and references are in
[principles.md](principles.md), *Mirrors are dumb, and live apart from human work*. Why:
[0003](decisions/0003-synced-data-on-mirror-commits-bound-by-lineage.md).

## What a module is

A sync module connects one outside system (the *vendor*) to a workspace in three steps that
stay separate:

1. **Mirror.** Write the vendor's records in the vendor's own shape, losing and interpreting
   nothing, to a mirror line of commits.
2. **Validate.** Check the mirror against schemas for the vendor's shape.
3. **Map.** Turn mirror records into kit records, which a reconcile brings onto the working
   branch.

A module may also stop after the first two and only mirror. Its manifest then has no `map` and
no map command; the runner refuses `map`, `reconcile` and `import` for it (exit 2), and its
mirror is attached to a workspace with gitsheets' own reconcile.

A `pull-push` module has a fourth step, **push**, which writes an approved set of changes back
to the vendor (below, *Push*).

A module is a directory holding a manifest, `module.toml`, and the commands its manifest
names. A runner (a person, CI or a hosted service) runs any module through the same calling
convention and exit codes, without knowing the vendor. The interface is language-neutral: a
command is any executable. The Harvest module is shell and Python; a later module may be
Node.

Modules live at `mappings/<id>/`. The runner finds a module by id in the directories listed in
`SYNC_MODULES_PATH` (colon-separated), then in `mappings/`.

## The manifest

`module.toml` is declarative TOML. It is checked against `sync/module.schema.json` (JSON
Schema) by the runner before any command runs, and in CI. A manifest that does not conform is
refused with exit 2.

| Field | Required | What it is |
| --- | --- | --- |
| `interface` | yes | The version of this interface the module implements: `1`. |
| `id` | yes | The module id, lowercase words joined by hyphens. Equals its directory name. |
| `vendor` | yes | The vendor's domain, as in its contract names (`harvestapp.com`). |
| `system` | no | The system name its older `origin` values start with (`harvest`), so the runner can read that spelling (below, *References*). |
| `direction` | yes | Exactly `pull` or `pull-push`. |
| `credentials` | no | The names of the environment variables holding its credentials, such as `["HARVEST_ACCESS_TOKEN"]`. Names only: upper-case letters, digits and `_`. Never values. The runner never reads them. |
| `offline_stub` | no | The name of the environment variable that turns on the mirror step's offline stub mode. |
| `commands.mirror`, `commands.validate`, `commands.map` | yes; `commands.map` exactly when there is a `map` | Each an argument list. The first item is a path inside the module directory; the runner appends the arguments below. |
| `commands.push` | `pull-push` only | The push command. A `pull` module must not have one: the schema refuses it, and the runner refuses to push for a `pull` module. |
| `mirror.mode` | yes | `incremental` (each run asks the vendor for what changed since a watermark) or `full-replace` (each run writes every record the vendor returns). |
| `mirror.watermark_sheet` | `incremental` only | The mirror sheet holding the watermark: one run record per run, or one record per collection (below, *Raw mirrors*). |
| `mirror.sheet_configs` | yes | A folder in the module holding the mirror's `.gitsheets/` sheet configs, used to start a new mirror. |
| `mirror.branch` | no | The branch the module conventionally pushes its mirror to, `mirror/<vendor>`. A convenience only. |
| `mirror.schemas.source` | yes | `hand-written` (thin contracts, because the vendor publishes no schema), `generated` (from the vendor's published schema) or `inferred` (from the mirror's own records, kept in each sheet's config; below, *Raw mirrors*). |
| `mirror.schemas.contracts` | unless `inferred` | The folder holding the mirror's contracts, relative to the module. |
| `mirror.schemas.generate` | `generated` only | The command that generates them from the vendor's schema. |
| `mirror.sheets` | yes | One entry per mirror sheet: `name`, `contract` (unless the schemas are `inferred`), `resource` (the vendor's resource path, with `{field}` for each parent id, such as `invoices/{invoice_id}/payments`), `key` (the field holding the vendor's id, default `id`), and `read_from` (`api`, the default, or `export`: the sheet is filled from a file a person exported from the vendor's screens, never by the mirror step; `resource` then names the report). |
| `map.produces` | with `map` | The kit sheets the mapping writes, in load order, each with the `contract` that sheet implements and, optionally, `together`: lists of top-level fields that mean something only together, and `added`: top-level fields the mapping gained after records had been brought in with it (both below, *Bringing records in*). |
| `map.consumes` | with `map` | The mirror sheets the mapping consumes, each with `claimed_by`: the working sheets whose records claim its records (below, *Claimed exactly once*). |

## Calling convention

Every command takes its arguments in this form, and may take more options of its own after
them. Every command prints counts and messages, never credentials.

| Step | Called as | Writes | Exit |
| --- | --- | --- | --- |
| mirror | `<mirror> <repo> --branch <branch> [options]` | Only that branch of that repository. | 0 brought up to date (also when nothing changed); 1 failed, and no run record was written, so the next run covers the same window; 2 usage; 5 brought up to date, but for a collection it has read before and the vendor now refuses. |
| validate | `<validate> <repo> --branch <branch>` | Nothing. | 0 every record conforms; 1 some do not; 2 usage or tool error. |
| map | `<map> <repo> <out-dir> --branch <ref> [--source <name>] [--existing <dir>] [--previous <commit>] [--unsettled <file>]` | Only `<out-dir>`. | 0 mapped; 1 refused (for example, the mirror does not validate), and nothing written; 2 usage. |
| push | `<push> <workspace> --changes <file> --receipt <file> [--dry-run]` | The vendor, and the receipt. | 0 every change written; 1 failed, with the receipt listing what was written before the failure; 2 usage. |

**Map output.** `<out-dir>/<sheet>.jsonl` for every sheet in `map.produces` (empty when there
are no records), one JSON record per line, and `<out-dir>/skipped.jsonl`, one
`{"ref": "<reference>", "reason": "<reason>"}` line per consumed mirror record the mapping
left out. Other files, such as a report, are allowed. With `--existing <dir>` (a working tree),
records whose `origin` is already there keep their ids. `--source` is the name the workspace
gives the source, for writing references in the canonical spelling (default: the module id).
Every mapped record carries an `origin` naming its mirror record, and no two records of one
sheet carry the same one.

**What was imported before.** `--previous` is the mirror commit `--existing` was last brought
up to. A mapping that makes each record from the mirror alone accepts it and ignores it. One
that writes a record for a *change* (Harvest's dated rates) uses it to tell a change in the
vendor from an edit in the workspace. A change it may not make, because the workspace changed
the same thing, goes to `<out-dir>/conflicts.jsonl` instead of the sheet's file, as
`{"sheet", "ref", "fields", "reason", "record"}`, where `record` is the one it would have
written. `--unsettled` is a file of such references, one per line, still open from an earlier
run: the mapping reports each again until the two sides agree.

## Raw mirrors

What `sync/mirror.py` holds for a module that mirrors a vendor's records as they come. The Xero
module uses it.

- **Straight from the API.** Records go from the API's answers into the branch. There is no
  JSON export to convert first. The exception is a sheet whose manifest entry says
  `read_from = "export"`, for what the vendor's screens give and its API does not.
- **One conversion rule.** A field whose value is null is left out, at any depth. A list that
  holds a null, or values of more than one kind, and a whole number too large to keep exactly,
  are kept as their JSON text. Everything else is kept as sent: nested objects stay nested, and
  a date stays the text the vendor sent.
- **One commit per sync,** its only parent the branch's tip, and none when nothing changed. So
  the watermark moves only with a commit: a run that found nothing asks for the same window
  again next time.
- **Order inside a record is not a change.** A record that differs from the mirror's only in the
  order of its lists is left as it is, because an API may list the same things in another order
  each time.
- **The state sheet,** `sync-collections`, holds one record per collection: whether it was read
  or refused (with the HTTP status and the reason), how many records the mirror holds, the time
  it was read through, and the fields its layout adds.
- **A refusal is never silent.** It is printed, recorded in the state sheet and named in the
  commit. The records mirrored before it stay. A run that is refused a collection the mirror has
  read before exits 5, until the access is back. One never read exits 0.
- **Schemas are inferred from the records:** the kinds seen, the fields every record has, and
  no others. They are made again when a sheet changes, so a new field shows in the same commit
  as the record that brought it. They describe and do not judge.
- **The layout is a setting.** Where a sheet's records are filed is a path template in the
  module's `layout.toml`, or in a file given with `--layout`; a sheet neither names is filed by
  the vendor's id alone. A layout may add fields to a sheet, each the UTC year or month of a
  date the vendor sent, and use them in the path. A record without that date gets `none`. The
  mirror remembers its layout, so later runs need no option, and a new layout files the sheets
  anew in one commit.
- **Transactions are filed by date, lists by id,** in the layouts a module ships: a transaction
  at the year, then the month, of its own effective date, then the vendor's id; a list, such as
  contacts or accounts, at the id alone. A record with no date goes under `none/none`. A date is
  taken as the vendor gives it, however unlikely. One that cannot be read stops the run, which
  names the sheet and the record.
- **The path is the key.** A reference from gitsheets to a mirror record is its path in the sheet,
  with the partition, as in `2026/03/<id>`.
- **An edited date moves the record.** The old file goes and the new one is written in the same
  commit, and moves are counted apart from added and changed records, in the output and in the
  commit message.
- **An id is at one path in its sheet.** Every run checks it, over every sheet, and fails without
  a commit when it does not hold. What was written is read back and compared in the same step.
- **Records the vendor no longer returns** are counted when a list was read whole, and stay
  until a run is told `--remove`. Even then the module takes out only those it knows the vendor
  no longer has, so a list that was cut short removes nothing.
- **An id that comes twice in one pull** stops the run before anything is written. Neither record
  is taken over the other.
- **A stopped run goes on.** Collections read whole are kept in the repository's git folder
  until the run ends, and used by the next run with the same options, at the same tip and for the
  same organisation or account. Once a run gets to writing they are dropped, whatever comes of it.

## Reading an API

What `sync/api.py` holds for an API with OAuth 2, a refresh token that is replaced on every use,
and limits on calls.

- **Read only.** It sends GET requests, and the POST to the token address.
- **The new refresh token is saved before any other call:** written to a file beside the
  credentials file, flushed to disk, renamed over it, mode 600, one process at a time. The new
  file is opened before the token is spent. A refresh token only in the environment is refused,
  because its replacement could not be saved.
- **No credential is shown** in output, messages, commits or the state kept between runs, and
  none is sent to an address that is not https or followed through a redirect.
- **Limits are kept to:** at most 60 calls in any 60 seconds, the wait a 429 asks for, and a few
  calls left unspent each day. When the wait is over ten minutes or the day's calls are spent,
  the run stops and the next one goes on. A dropped connection or a 5xx is tried again.
- **An answer without the list it should hold is an error,** never an empty list. A paged list
  must hold as many records as the API counts; where it gives no count, only an empty page ends it.
- **A refusal is a 401, 403 or 404.** Any other 4xx means the request was wrong, and stops the run.

## The runner

`python3 -I sync/run.py <command> ...`. Its exit codes are the same for every module:

| Exit | Meaning |
| --- | --- |
| 0 | Done. |
| 1 | The step failed, or a check found failures. Nothing was moved. |
| 2 | Usage error, unknown module, or a manifest that does not conform. |
| 3 | A push was written but the re-mirror does not show it. |
| 4 | Refused: a push for a `pull` module, or a change set with no approval. |
| 5 | The mirror was brought up to date, but for a collection the vendor no longer lets it read. |

| Command | What it does |
| --- | --- |
| `status <module> [<workspace> --source <name> [--branch <name>]]` | Prints the manifest's summary (direction, mirror mode, sheets, credential names). With a workspace, the commit the source is pinned to, whether it is reachable, and how many mirror commits the conventional branch holds past it. |
| `init-mirror <module> <repo> [--branch <name>]` | Starts an empty mirror: a new root commit holding the module's sheet configs, on a new branch (default `mirror.branch`). Refuses a branch that exists. Writes no working tree. |
| `mirror <module> <repo> [--branch <name>] [-- <options>]` | Runs the mirror step. |
| `validate <module> <repo> --ref <commit-ish>` | Runs the validate step on any commit. |
| `map <module> <repo> <out-dir> --ref <commit-ish> [--source <name>] [--existing <dir>]` | Runs the map step on any commit. |
| `reconcile <module> <workspace> --source <name> --mirror <commit-ish> [--branch <name>] [--base <commit-ish>] [--dry-run] [--apply-deletions] [--take-source <ref>] [--keep-local <ref>]` | Below, *Reconcile*. |
| `import <module> <workspace> --source <name> --mirror-repo <repo> --mirror <commit-ish> [the options of reconcile]` | Below, *Import*. |
| `push <module> <workspace> --source <name> --changes <file> [--branch <name>] [--mirror-branch <name>] [--dry-run]` | Below, *Push*. |
| `check <workspace> [--branch <name>]` | Below, *Checks*: lineage, references and claims for every source, at the branch's tip. |

`--branch` names the working branch, default `data`. A commit-ish such as `--mirror
mirror/harvest` is resolved to a commit id once, when the command starts; nothing stored
names a branch. Where a step needs a branch name (gitsheets reads by branch), the runner
points a temporary branch under `sync-tmp/` at the commit and deletes it afterwards.

## Sources

A source is a named mirror the working branch reconciles from. It has two files on the working
branch, with one owner each.

**The declaration,** `.gitsheets/sources/<name>.toml`, is gitsheets' own, in the form gitsheets
2.22 reads, and holds nothing of the kit's:

```toml
[source]
ref = "refs/heads/mirror/harvest"
```

`ref` is the branch or tag the mirror is published at. The first reconcile writes the file, as
gitsheets' own reconcile does, with the branch or tag `--mirror` names; for a commit id, with
the module's conventional branch, when that holds the commit, and otherwise it is refused (exit
2). A remote's branch is declared by its name there. A file that is there already is left as it
is, and a mirror commit its ref does not hold is refused. Where a source *stands*, the commit
its references resolve at in gitsheets, is in neither file: it is the nearest `Reconciled`
trailer on the branch's first-parent line.

**The state,** `.sync/<name>.toml`, is the kit's own, and gitsheets does not read it:

```toml
module = "harvest"
name = "harvest"
reconciled = "<the mirror commit id>"

[[skipped]]
reason = "timer_running"
ref = "harvest:time_entries/5003"
```

`name` is the file's name; `module` is the id of the module that feeds it; `reconciled` is the
full id of the mirror commit the working data was last reconciled to. `skipped` lists the
consumed mirror records the last reconcile's mapping left out, each with its reason, sorted by
reference. Nothing in it names a remote or a branch. The first reconcile of a source writes
the file. `added`, when there is one, lists the fields a mapping gained later that have been
brought in (below, *Fields the mapping gained*). The file also carries what the last reconcile left open, `conflicts` and `gone` (below,
*What a run leaves open*). It is outside `.gitsheets/` because gitsheets refuses a source file
with keys it does not know, and because gitsheets stamps every rollup record with the state of
that folder.

**The pin is kept although the history says where the source stands,** because the two can
differ. gitsheets' own reconcile moves a source and brings in no record. So a source may be
attached with no state at all, until its first `reconcile` here, or stand further on than its
records. The next `reconcile` starts from the pin, so it brings in everything since. Were the
pin read from the history, the changes in between would be missed without a word.

**The older place.** The kit kept its state at `.gitsheets/sources/<name>.toml` before gitsheets
read that folder, and gitsheets 2.22 refuses such a file. It is still read there when `.sync/`
has none. The next `reconcile` of that source writes the state to `.sync/` and the declaration
in its place, in its one commit, even when the mirror has not moved. Each source is moved by its
own reconcile, and gitsheets' source commands work again once the last one is.

## Bringing records in

`reconcile` and `import` bring a mirror commit's records into a workspace by the same rule. For
each produced sheet, records are matched by `origin`, never by path or id, and three versions
of each are compared:

- **base**: what the mirror commit the workspace was last brought up to maps to;
- **source**: what the new mirror commit maps to;
- **ours**: what the working branch holds.

Both mappings are made now, by the same code, so a change in the mapping itself is not
mistaken for an edit or for a change in the vendor. It also does not reach records already
imported: only a change in the vendor's data does, or a field the manifest lists as added
(below). The base is not our own last reconcile
commit, because that holds the edits it kept, and the next run would then take them for the
vendor's.

| Case | What happens | Counted as |
| --- | --- | --- |
| In the source, never imported | Written | `added` |
| Changed in the source, not here | The source's fields are written | `updated` |
| Changed here, not in the source | Left as it is | `local edits kept` |
| Different fields changed on each side | Our fields stay, the source's come in | `merged` |
| The same field changed on both sides, differently | The whole record is left as it is, and reported | `conflicts` |
| The fields that make its path changed (an entry's date) | It is one record at its new path. The old file goes, and its attachments move with it | `moved`, besides `updated` or `merged` |
| Gone from the mirror, or now skipped by the mapping; not edited here | Reported. Deleted only with `--apply-deletions` | `deletions waiting`, or `deleted` |
| Gone from the mirror, edited here | Reported and left, with `--apply-deletions` too | `conflicts` |
| Deleted here, unchanged in the source | Stays deleted; listed as skipped, reason `deleted_in_workspace` | `deleted here` |
| Deleted here, changed in the source | Stays deleted, listed the same way, and reported | `conflicts` |
| New in the source, and the id its mapping gives belongs to a record not from this source | Not written; skipped with reason `id_taken_in_workspace`, and reported | `conflicts` |
| In the workspace more than once | Reported, every copy left | `conflicts` |
| No `origin`, or one naming another system | Never read as the source's, never written, moved or deleted | `not from this source` |

**Fields.** Tables are compared key by key; a list is one value. A field the workspace added is
ours. Fields a manifest lists under `together` are one unit: when each side changed any of
them, that is a conflict, even if they changed different ones. So an entry whose minutes were
edited here while the vendor billed it is never quietly combined.

**Fields the mapping gained.** A mapping that starts to write a field lists it under `added` for
its sheet, and every run records in the state (or import) file which added fields it brought in
(`added = ["projects.tasks"]`). While a field is not recorded there, the base is taken without
it, because the workspace was never given it. So the rule above does the rest: a record without
the field gains it and keeps its other edits; one where a person already wrote the field
differently is a conflict; a record deleted here stays deleted, and is no conflict. This happens
once per workspace, also when the mirror has not moved. After that the field is like any other:
one removed or changed here stays so.

**Settling a conflict.** Either the record is edited so the two sides agree, and the next run
brings in the rest of the source's change; or a run is told: `--keep-local <ref>` leaves the
workspace's record and counts the source's change as seen, and `--take-source <ref>` writes the
source's record whole (or, for one gone from the source, deletes it). `<ref>` is the record's
`origin`. Both may be repeated, and a reference that names nothing in the run is a usage error.

**What a run leaves open.** The pin moves although a conflict is open, so the conflict is kept
in the state (or import) file: `[[conflicts]]` with the sheet, the reference, its kind, and
for each field of the source's change not applied, a digest of its base value. `[[gone]]` keeps
a digest of each record whose deletion is waiting, as last imported. So every later run reports
the same conflict and can still tell what was edited here. The digests are for comparing only.

**The first run on records already there.** A workspace that holds records from the source but
no pin cannot be compared, so the run is refused (exit 2) until `--base` names the mirror commit
those records came from. `--base` is refused once a pin is recorded. The base must be an
ancestor of the new commit.

**Dry run.** `--dry-run` does all the work of the real run, on a temporary branch, and stops
before the working branch moves. So its counts are the real run's. It prints one line for each
record that is added, updated, merged, moved, deleted, kept or in conflict, with field names and
never values; both print the counts by sheet and in total. A real run prints lines only for
conflicts and waiting deletions.

**All or nothing.** A run needs gitsheets-axi 2.22 or later and refuses an older one (exit 2)
before it reads a record. Any refusal (a record its sheet does not accept, a deletion of something
still referred to) leaves the working branch where it was. The same run twice changes nothing
the second time and makes no commit.

## Reconcile

`reconcile` brings a mirror commit's mapped records onto the working branch, as one commit:

1. Resolve `--mirror` to a commit id *M*, and read the state file at the working branch's
   tip *W*. A state file naming another module is refused. If the file pins *M* already, the
   source is declared, no added field is still to be brought in, and no option asks for more,
   there is nothing to do: exit 0. If it pins a
   commit that is not an ancestor of *M*, or the source stands at one, refuse, because the mirror
   was rewritten or *M* is an older commit of it.
2. Report what changed: the merge base of *W* and *M* (the last reconciled mirror commit, found
   through the reconcile parents), and how many mirror files differ between it and *M*.
3. Validate *M* with the module's validate step. A mirror that does not validate is refused.
4. Map *M*, and the last mirror commit, with the module's map step, with `--existing` set to
   *W*'s tree, written to a temporary folder (never the workspace's working tree).
5. Decide each record by *Bringing records in*, and write only what changed onto a temporary
   branch at *W*: upserts in `map.produces` order, then deletions in the reverse order. Every record is validated against the working sheet's
   contracts and references. A produced sheet the working branch has no config for, or whose
   config does not implement the declared contract, is refused.
6. Write the state file, pinning *M*, with the skipped list (the mapping's, and the records
   deleted here) and what is left open, and the declaration if there is none. An import file for the source is removed. Recompute the
   workspace's rollups, which gitsheets stamps with the state of `.gitsheets/`.
7. Run the reference and claims checks (below) on the result. A failure refuses the
   reconcile.
8. Write the reconcile commit with git plumbing: the loaded tree with the new state file,
   parents *W* then *M*, and the trailer `Reconciled: <source>=<M>`. Move the working branch
   from *W* to it (refused if the branch moved meanwhile) and delete the temporary branch.

The workspace's index and working tree are never touched. The mirror's files never enter the
working branch's tree: only the parent link is added. If the working branch is checked out,
its files on disk are left as they were; bring them up to date with git. A record the vendor
deleted points at nothing in *M*, so the reference check refuses the reconcile and names it
until `--apply-deletions` or `--take-source` deletes it.

## Import

`import` is for a mirror kept in a repository of its own (below, *Two layouts*). It brings
records in by the same rule and as one commit, and differs from `reconcile` in this:

- The mirror's repository is only read. Nothing is written to it, not even a temporary branch.
- The commit has one parent, because the mirror commit is not in the workspace's repository.
  For the same reason the commit is recorded in an *import file*,
  `.sync/imports/<source>.toml` (`module`, `name`, `imported`, and what is left open), and
  not in a state file, whose pin must be reachable. No reference resolves through it. It is
  outside `.gitsheets/` so that an import does not make every rollup stale.
- The reference and claims checks need the mirror beside the records, so they do not run.
  Import instead refuses a result that would hold one source record twice.
- A deletion that is waiting does not stop it.
- A produced sheet whose config does not implement the declared contract is noted, not refused.

It refuses a workspace that has either file of the source. `reconcile` takes over from an
import file when the mirror's history has been brought into the workspace's repository.

## Push

A push is never automatic. It takes an explicitly approved set of changes, writes them to the
vendor, and proves they landed by mirroring again.

**The change set** is a JSON file:

```json
{
  "source": "books",
  "approved": {"by": "<who approved it>", "at": "<RFC 3339 time>", "working_commit": "<commit id>"},
  "changes": [
    {"op": "create", "sheet": "invoices", "fields": {"number": "2027-001", "total": 1000}},
    {"op": "update", "sheet": "invoices", "key": "12", "fields": {"status": "sent"}}
  ]
}
```

`op` is `create` or `update`; `sheet` is a mirror sheet; `key` is the vendor id (required on
an update); `fields` are vendor-shaped. `approved.working_commit` is the working commit the
changes were approved at.

**The runner refuses** with exit 4 a push for a `pull` module, and a change set with no
`approved`, an `approved` missing `by`, `at` or `working_commit`, or a `working_commit` that is
not on the working branch. It refuses with exit 2 a change set for another source, or a source
whose state file names another module.

**Then:**

1. It runs the module's push command with `--changes` and a `--receipt` file. The command
   writes the changes to the vendor and one receipt line per change written:
   `{"op", "sheet", "key", "expect": {<field>: <value>}}`, where `key` is the vendor's id
   (assigned by the vendor on a create) and `expect` holds the vendor-shaped values the mirror
   must then show.
2. It runs the module's mirror step to the mirror branch (`--mirror-branch`, default
   `mirror.branch`).
3. **The proof.** At the new mirror tip, every receipt line's record must exist in its sheet
   with every `expect` field equal, and there must be one receipt line per change. Otherwise
   the runner prints `push NOT PROVEN` with each failing `sheet:key` and field, and exits 3.

With `--dry-run` the push command writes nothing to the vendor and prints what it would
write; the runner does not mirror. A push changes nothing on the working branch: what landed
comes in through the next reconcile.

## References

A reference names a mirror record by source, sheet and key, never by path. In the library it
is one value, `Ref(source, sheet, key)`; parsing and printing are the only places its spelling
appears, so the planned typed reference field in gitsheets replaces those two functions and
nothing else.

- **Canonical spelling, for new modules:** `<source>:<sheet>:<key>`, such as
  `books:invoices:12`. A reference with two or more colons is read this way; the key is all
  that follows the second colon.
- **The older spelling, still read:** `<system>:<resource>/<id>`, as Harvest's `origin` values
  are written (`harvest:time_entries/5001`, `harvest:invoices/9001/payments/8101`). A
  reference with one colon and a `/` is read this way. `<system>` resolves to the source whose
  name it is, or else to the one source whose module's `system` it is. The path is matched
  against each mirror sheet's `resource`: `{field}` parts match one path segment each, and
  the last segment is the key. A suffix from `@` on is a qualifier (Harvest marks a changed
  rate `@<starts_on>`) and is not part of the key.
- A record's references are its `origin` values, at any depth (so the `origin` of each item of
  a person's `cost_rates` is one).

## Checks

`check` runs these at the working branch's tip, for every source with a state file there, and reconcile
runs the last two before it commits. Each prints counts and the failing references.
It also names, and does not fail for, a source that is only attached, one that stands further on
than its records, and one whose state is in the older place.

**Lineage.** For every commit on the working branch that carries a `Reconciled` trailer, each
trailer's commit is one of that commit's parents other than the first, the source is declared at
that commit, its state pins it (or pins what it did before, as after gitsheets' own reconcile), and every parent other than the first is named by a trailer; the files the
commit changes from its first parent are the sources' files and files under the roots of the
working branch's own sheets. A commit that changes a state file's pin without a trailer for
it fails. Every pinned commit at the tip is an ancestor of the tip.

**References.** Every reference on the working branch to a source with a state file resolves: that
file pins a commit, the sheet's config exists in that commit's tree, and a record with
the key is in that sheet there (with each `{field}` the reference names equal to the record's).
Failures name the working record and the reference. References to systems with no state file
are not checked.

**Claimed exactly once.** For every `map.consumes` entry of the source's module, in the mirror
tree at the pinned commit, every record of the sheet is claimed by exactly one record of each
`claimed_by` sheet, or is in the state file's `skipped` list with a reason. Unclaimed records,
records claimed more than once, and records both claimed and skipped fail.

## Shared library

`sync/synclib.py`, `sync/threeway.py`, `sync/mirror.py` and `sync/api.py` (Python) and `sync/synclib.sh` (bash), standard library and the tools the
kit already uses only (`git`, `jq`, `curl`, `gitsheets-axi`).

| Need | Where |
| --- | --- |
| Manifest loading and validation against the schema | `synclib.py`: `load_manifest`, `validate_schema` |
| Paging through a JSON list API, following next links, checking the announced total | `synclib.sh`: `sl_fetch_list`; `synclib.py`: `fetch_pages` |
| The offline stub mode: each request answered from `<dir>/<resource>/page-<n>.json` or `.status`, a missing page a 404, each URL logged | `synclib.sh`: `sl_http_get`; `synclib.py`: `stub_get` |
| Reshaping a vendor object as a mirror stores it: nested objects flattened, nulls dropped | `synclib.sh`: `SL_JQ_LIB` |
| The run record and watermark sheet | `synclib.sh`: `sl_watermark`, `sl_record_run` |
| Upsert per sheet to a named branch, one commit per sheet, the old path of a moved record removed | `synclib.sh`: `sl_upsert_sheet`; `synclib.py`: `upsert`, `delete`, `fresh_rollups` |
| Comparing base, source and ours: one record, one sheet | `threeway.py`: `merge_record`, `plan_sheet` |
| A raw mirror: conversion, inferred schemas, layout, one commit per sync, resuming | `mirror.py`: `mirror_value`, `infer_schema`, `read_layout`, `write_mirror`, `validate_mirror`, `Resume` |
| A read-only OAuth 2 client that saves the replaced refresh token and keeps to limits | `api.py`: `EnvFile`, `Client`, `authorise` |
| Reading a sheet at any commit from git objects | `synclib.py`: `Tree` |
| Starting a mirror line, reconcile commits, temporary branches | `synclib.py`: `init_mirror`, `reconcile_commit`, `temp_branch` |
| The reference parser and printer | `synclib.py`: `parse_ref`, `format_ref` |
| Lineage, reference and claimed-exactly-once checks | `synclib.py`: `check_lineage`, `check_references`, `check_claims` |

## The Harvest module

`mappings/harvest/` is a `pull` module with hand-written thin contracts and an incremental
mirror (watermark sheet `export-runs`). Its commands are `sync.sh` (mirror), `validate-mirror.sh`
(validate) and `map.sh` (map, which runs `harvest_to_timesheet.py` with `--existing` as both
the timesheet and the ledger). Its behaviour documented in `mappings/harvest/README.md` is
unchanged: the same mirror output for the same input, and the same mapping output byte for
byte, plus `skipped.jsonl` and each project's `tasks`. Its references keep the older spelling.

**A project's task list** comes from Harvest's task assignments: the tasks assigned to the
project by an assignment with `is_active = true`, as the ids their records have in the
workspace, each once, sorted. A project with no such assignment gets no `tasks`. An assignment
whose task is not in the mirror, or was deleted in the workspace, is left out and counted, so
every listed id is a task the workspace has. Whether the task itself is archived is on the task.
An assignment's billable flag, rate and budget stay out of the list; its rate goes to the
starting price list. `tasks` is an added field of `projects`, and tasks are written before the
projects that list them.

**Rates and assignments are refreshed.** Every sync lists all of Harvest's task assignments and
user assignments, whole and not since the watermark, so a mirror that missed some catches up.
On import a rate Harvest changed becomes a new dated Rate record. A rate changed or removed only
in the workspace gets none, and one changed on both sides is a conflict. A Rate record whose
assignment is gone is reported as a conflict, because its mapping does not say what it was; it
is deleted only by naming it.

**Deletions leave the mirror by an explicit step.** Harvest's lists since a time do not report
deleted records, so a sync never deletes. `sync.sh --reconcile <sheet>` lists the mirror's
records that Harvest no longer returns, and with `--remove` takes out those that Harvest also
answers 404 for by id. Only then does an import see them as deleted.

**Fields that go together:** an entry's `minutes`, `billable`, `billed`, `billed_rate` and
`invoice`; a project's `billable` and `billing`; an invoice's lines, amounts, kind and
currency.

It consumes `users` (claimed by `people`), `clients` (by `clients` and `customers`),
`projects`, `tasks`, `time-entries`, `invoices` and `user-cost-rates` (by `people`, through
each cost-rate item's `origin`). Its skip reasons are
those the mapping already counts: `timer_running`, `zero_hours`, `rounds_to_zero_minutes`,
`negative_hours_refused`, `person_missing` and `project_missing` for time entries;
`invoice_without_lines` for invoices; `cost_rate_without_account_currency` and
`cost_rate_person_missing` for cost rates. The mirror's other sheets (invoice payments,
assignments, expenses, estimates, company, export runs) are validated, and read where the
mapping needs them, but not consumed one record to one.

**Two layouts.** The mirror may be a branch of a repository of its own, mapped with
`harvest_to_timesheet.py` and loaded once with `load.sh` into new, separate timesheet and
ledger repositories, or brought into a workspace holding both kits' sheets with `import`, first
and every later time. `load.sh` refuses repositories that exist, because loading over records
overwrites edits and leaves a moved record in twice. Or it may be a mirror line in the workspace's repository, reconciled
onto a working branch that holds both kits' sheets. Moving from the first to the second is in
`mappings/harvest/README.md`, *Moving to a mirror in the workspace*.

## The Xero module

`mappings/xero/` is a `pull` module that only mirrors: one Xero organisation, by the rules of
*Raw mirrors* and *Reading an API*. One command, `xero_sync.py`, mirrors, validates, does the
one-time authorisation and reads the general ledger's export.

**What it reads.** Every list of the Accounting API whose records have an id, and the lists of
files, folders, fixed assets and projects, one sheet each (`module.toml`). It does not read
reports, a record's history, or invoice reminder settings, which are not records with an id, nor
the attached files themselves. It asks for four decimals in unit prices where Xero offers them,
because Xero otherwise rounds to two, and for archived contacts, invoices and tracking
categories and deleted bank transfers, which Xero otherwise leaves out.

**Full and incremental.** The first run reads everything. Later runs ask the paged lists that
support it only for what changed since the last commit, less five minutes, and read the short
lists whole. `--full` reads everything again: Xero changes some fields, such as a contact's
balance or a name copied into another record, without marking the record as changed.

**One organisation.** Every run asks which organisation its credentials reach. It is refused when
that is another than the one the mirror holds, or when Xero does not say.

**Removing.** `--remove` asks for each missing record by its id and takes it out only on a 404.
Currencies and payment services cannot be asked for that way: their lists come whole in one
answer, and are taken at their word unless empty.

**The layout it ships.** Every kind of transaction that has a date of its own by the year and
month of it, then the id: `JournalDate` for journals, `Date` for the rest. Lists, repeating
invoices, expense claims and linked transactions by the id alone.

**Schemas are inferred.** Not generated from Xero's published schema, which the principle in
[principles.md](principles.md) asks for by default, because Xero's leaves out fields it sends on
most kinds of record: `DateString` on most transactions, `InvoicePaymentServices` on invoices,
`AddressID` on a contact's addresses, `SortOrder` on journal lines. A schema made from it would
not say what the mirror holds.

**The general ledger comes from a person's export.** Xero gives its `Journals` only to apps on
some plans, after an assessment, so `xero_sync.py import-ledger` reads the report "General Ledger
Detail" as a person exported it from Xero's screens, in Excel form, and writes two sheets to the
same mirror:

- `general-ledger-journals`, one record per journal with its lines, filed by the year and month
  of its date, then the report's Journal ID. It complements the API's documents and replaces none.
- `general-ledger-exports`, one record per file read, by its SHA-256: its name and size, the
  report's title, organisation and period, the columns, and what it held. It says that a person's
  export was the source. The file itself is not kept.

What must hold:

- **Columns are found by their header,** in any order. `Date`, `Source`, `Journal ID`, `Debit` and
  `Credit` must be there, and a refusal names the ones that are not. A column that is not Xero's
  own, such as a tracking category, is kept under the name in its header.
- **Values are the report's text.** An amount stays the decimal text in the file, and no amount
  passes through a float. A date becomes ISO 8601. An empty cell is a field left out.
- **No line is passed over.** A line with no `Source` is a posting like any other. A row that is
  neither a posting nor one of the report's own heading or total rows stops the import.
- **It must add up.** Every journal balances and has one date and one source, and every account's
  lines add up to the report's own "Net movement" for it. Otherwise nothing is written.
- **Same organisation.** The export's organisation must be the one the mirror holds, by name.
- **Running balances are left out,** because they depend on where the report starts and on every
  earlier line, and so would change under journals that did not.
- **An import only adds, unless told otherwise.** A journal the mirror has with the same content
  is left as it is. When a journal it has would change, or falls in the export's period and is not
  in the export, the import names it, writes nothing and exits 1. `--replace` makes the mirror
  agree with the export over the export's period; journals outside the period stay. Adding the
  new journals alone would be wrong: when a document is edited, Xero's report can drop its old
  journal and list a new one, and holding both would count the posting twice.
- **The mirror step leaves these sheets alone,** and an import leaves the others alone.

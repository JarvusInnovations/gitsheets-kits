#!/usr/bin/env bash
# Test: the sync module runner (sync/run.py) end to end, offline, with the
# Harvest module on its fixture and the invented fake-books test double.
#
#   tests/test_sync_modules.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" tests/test_sync_modules.sh
#
# 1. the runner's exit codes: 0, 1 (a mirror that does not validate), 2 (usage,
#    unknown module, a manifest that does not conform)
# 2. Harvest, mirror in the workspace: the two-repository mirror fetched in as
#    mirror/harvest, then reconciled onto data. The reconcile commit has two
#    parents (data, then the mirror commit), the trailer and the pin; the
#    workspace's checkout, index and files are untouched; no mirror file is in
#    data's tree; the records equal what load.sh writes; check passes;
#    reconciling the same commit again does nothing; after the mirror moves,
#    the next reconcile finds the first mirror commit as merge base and counts
#    the files changed since
# 3. Harvest, mirror line started by the runner: init-mirror, then the mirror
#    step (sync.sh, offline stub) writes mirror/harvest in the workspace, and a
#    reconcile from it passes check
# 4. fake-books (pull-push, full-replace, generated schemas): reconcile with a
#    skipped record; push refused for a pull module and for a change set with
#    no approval; a dry run writes nothing; an approved push is proven by the
#    re-mirror; a vendor that drops a change fails with exit 3
# 5. references: a reference to a record that exists only after the pin fails
#    check until a reconcile moves the pin; a reconcile to a mirror state where
#    a referenced record is gone is refused and names it; --apply-deletions
#    deletes it
# 6. a reconcile keeps edits, deletions and records made in the workspace, and
#    --take-source settles a conflict
# 7. beside gitsheets' own reconcile: a source only attached, one gitsheets moved
#    further than the records, and a commit off the declared branch
# 8. a state file where the kit used to keep it is read, and moved once
# 9. a workspace filled before the mapping wrote projects' task lists: the next
#    reconcile adds them though the mirror did not move, once. A project edited
#    here keeps its edit, a list a person wrote is a conflict, and time entries
#    are untouched. gitsheets checks the ids of a list
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
kit=$(cd "$here/.." && pwd)
AXI=${SHEETS_AXI:-gitsheets-axi}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
export SYNC_MODULES_PATH="$here/sync-modules"
unset HARVEST_ACCESS_TOKEN HARVEST_ACCOUNT_ID FAKE_BOOKS_TOKEN
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
sync() { python3 -I "$kit/sync/run.py" "$@" > "$work/out" 2> "$work/err"; rc=$?; }
tip() { git -C "$1" rev-parse "$2"; }

# mkbranch <repo> <folder> <branch>: a root commit holding the folder's files,
# made with a private index, so the repository's checkout is not touched.
mkbranch() {
  local idx="$work/index.tmp" tree c
  rm -f "$idx"
  ( cd "$2" && GIT_INDEX_FILE="$idx" git --git-dir="$1/.git" --work-tree=. add -A . )
  tree=$(GIT_INDEX_FILE="$idx" git -C "$1" write-tree)
  rm -f "$idx"
  c=$(echo "sheets" | git -C "$1" commit-tree "$tree")
  git -C "$1" update-ref "refs/heads/$3" "$c"
}

# A workspace: main checked out with an edited file and an untracked one, and a
# data branch holding both kits' sheet configs.
workspace() {
  mkdir "$1"
  ( cd "$1" && git init -q -b main && echo "hello" > notes.txt && git add notes.txt && git commit -q -m main \
      && echo "edited, not committed" >> notes.txt && echo "untracked" > scratch.txt )
  mkdir "$work/sheets.tmp"
  cp -R "$kit/timesheet/.gitsheets" "$work/sheets.tmp/"
  cp -R "$kit/ledger/.gitsheets/." "$work/sheets.tmp/.gitsheets/"
  rm "$work/sheets.tmp/.gitsheets/week-approvals.toml"
  mkbranch "$1" "$work/sheets.tmp" data
  rm -rf "$work/sheets.tmp"
}
state() { (cd "$1" && git rev-parse HEAD && git symbolic-ref HEAD && git status --porcelain && git ls-files -s | git hash-object --stdin && cat notes.txt scratch.txt); }

# The Harvest fixture as a two-repository mirror: its own repository, branch main.
mirror="$work/mirror"
cp -R "$kit/mappings/harvest/tests/fixture" "$mirror"
( cd "$mirror" && git init -q -b main && git add -A && git commit -q -m mirror )

echo "== 1. exit codes"
sync; check "no command: 2" "[ $rc -eq 2 ]"
sync status no-such-module; check "unknown module: 2" "[ $rc -eq 2 ] && grep -q 'no module no-such-module' '$work/err'"
mkdir -p "$work/mods/bad-direction"
sed 's/^id = "fake-pull"/id = "bad-direction"/; s/^direction = "pull"/direction = "push"/' \
  "$here/sync-modules/fake-pull/module.toml" | sed 's#\.\./fake-books#'"$here"'/sync-modules/fake-books#' \
  > "$work/mods/bad-direction/module.toml"
SYNC_MODULES_PATH="$work/mods" sync status bad-direction
check "a manifest that does not conform: 2, naming the field" "[ $rc -eq 2 ] && grep -q 'direction: must be one of' '$work/err'"
sync validate harvest "$mirror" --ref main; check "a mirror that validates: 0" "[ $rc -eq 0 ]"
cp -R "$mirror" "$work/badmirror"
sed -i 's/^hours = 2.5$/hours = "2.5"/' "$work/badmirror/time-entries/ana-lima/2026/03/02/5001.toml"
( cd "$work/badmirror" && git commit -q -am broken )
sync validate harvest "$work/badmirror" --ref main; check "a mirror that does not validate: 1" "[ $rc -eq 1 ]"
sync validate harvest "$mirror" --ref no-such-ref; check "a ref that is not a commit: 2" "[ $rc -eq 2 ]"
check "no temporary branch is left behind" "[ -z \"\$(git -C '$mirror' branch --list 'sync-tmp/*')\" ]"

echo "== 2. Harvest: a two-repository mirror moved into the workspace"
ws="$work/ws"
workspace "$ws"
git -C "$ws" fetch -q "$mirror" main:mirror/harvest
m1=$(tip "$ws" mirror/harvest); d0=$(tip "$ws" data); before=$(state "$ws")
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "reconcile: 0" "[ $rc -eq 0 ]" || cat "$work/err" "$work/out"
d1=$(tip "$ws" data)
check "two parents: data's old tip, then the mirror commit" "[ \"\$(git -C '$ws' log -1 --format=%P data)\" = '$d0 $m1' ]"
check "the trailer names the source and the mirror commit" "git -C '$ws' log -1 --format=%B data | grep -qx 'Reconciled: harvest=$m1'"
check "the state file pins it, names the module, and lists the skipped records" \
  "git -C '$ws' show data:.sync/harvest.toml | grep -qx 'reconciled = \"$m1\"' && git -C '$ws' show data:.sync/harvest.toml | grep -qx 'module = \"harvest\"' && [ \$(git -C '$ws' show data:.sync/harvest.toml | grep -c '^\[\[skipped\]\]') -eq 3 ]"
check "gitsheets' declaration names the mirror's branch, and nothing else" "[ \"\$(git -C '$ws' show data:.gitsheets/sources/harvest.toml)\" = \"\$(printf '[source]\\nref = \\\"refs/heads/mirror/harvest\\\"')\" ]"
check "gitsheets reads the source and accepts the commit" "(cd '$ws' && $AXI --branch data sources --check | grep -q '^result: ok') && (cd '$ws' && $AXI --branch data sources | grep -qF 'harvest,refs/heads/mirror/harvest,$m1')"
check "the workspace's checkout, index and files are untouched" "[ \"\$(state '$ws')\" = \"\$before\" ]"
check "no mirror file in data's tree" "! git -C '$ws' cat-file -e data:time-entries/ana-lima/2026/03/02/5001.toml 2>/dev/null && ! git -C '$ws' cat-file -e data:.gitsheets/users.toml 2>/dev/null && ! git -C '$ws' cat-file -e data:export-runs 2>/dev/null"
check "the mapped records are on data" "git -C '$ws' cat-file -e data:time-entries/ana-lima/2026/03/02/harvest-5001.toml && git -C '$ws' cat-file -e data:invoices/acme-corporation/2026-014.toml"
check "the claims are reported clean" "grep -qx 'claims harvest:time-entries by time-entries: 10 records, 7 claimed once, 3 skipped, 0 unclaimed, 0 claimed more than once, 0 claimed and skipped' '$work/out'"
# The same records load.sh writes into the two-repository layout.
python3 -I "$kit/mappings/harvest/harvest_to_timesheet.py" "$mirror" "$work/loaded" > /dev/null
"$kit/mappings/harvest/load.sh" "$work/loaded" > /dev/null
same=1
for pair in repo:people repo:clients repo:projects repo:tasks repo:rates repo:time-entries \
            ledger:customers ledger:invoices; do
  r=${pair%%:*} s=${pair#*:}
  [ "$(git -C "$work/loaded/$r" ls-tree -r HEAD -- "$s/")" = "$(git -C "$ws" ls-tree -r data -- "$s/")" ] \
    || { same=0; echo "  differs: $s"; }
done
check "every record is byte for byte what load.sh writes" "[ $same -eq 1 ]"
sync check "$ws"; check "check: lineage, references and claims pass" "[ $rc -eq 0 ] && grep -qx 'check: ok' '$work/out'" || cat "$work/out"
check "the rollups are fresh although the pin moved" "(cd '$ws' && $AXI --branch data rollup time-entries-yearly --check | grep -q '^result: fresh')"
sync reconcile harvest "$ws" --source harvest --mirror "$m1"
check "reconciling the pinned commit again does nothing" "[ $rc -eq 0 ] && grep -q 'already reconciled' '$work/out' && [ \"\$(tip '$ws' data)\" = '$d1' ]"
sync status harvest "$ws" --source harvest
check "status shows the pin and the conventional branch" "[ $rc -eq 0 ] && grep -qx 'source harvest: module harvest, pinned to $m1' '$work/out' && grep -q '0 mirror commit(s) past the pin' '$work/out'"
# The mirror moves on (a changed note), and the next reconcile finds what changed.
sed -i 's/^notes = "\(.*\)"$/notes = "\1, revised"/' "$mirror/time-entries/ana-lima/2026/03/02/5001.toml"
( cd "$mirror" && git commit -q -am "a changed note" )
git -C "$ws" fetch -q "$mirror" main:mirror/harvest
m2=$(tip "$ws" mirror/harvest)
check "the merge base of data and the new mirror commit is the first one" "[ \"\$(git -C '$ws' merge-base data '$m2')\" = '$m1' ]"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "second reconcile: 0, from merge base $m1, one mirror file changed" "[ $rc -eq 0 ] && grep -qx 'last reconciled mirror commit (merge base): $m1' '$work/out' && grep -qx 'mirror files changed since: 1' '$work/out'"
check "its parents are data's last tip and the new mirror commit" "[ \"\$(git -C '$ws' log -1 --format=%P data)\" = '$d1 $m2' ]"
check "the changed note came through" "git -C '$ws' show data:time-entries/ana-lima/2026/03/02/harvest-5001.toml | grep -q '^notes = \".*, revised\"$'"
sync check "$ws"; check "check passes on two reconciles" "[ $rc -eq 0 ] && grep -q ', 2 reconcile commits, 0 problem' '$work/out'"
check "the declaration is not written again" "git -C '$ws' diff --quiet '$d1' data -- .gitsheets"
check "the workspace is still untouched" "[ \"\$(state '$ws')\" = \"\$before\" ]"

echo "== 3. Harvest: a mirror line in the workspace, written by the mirror step"
ws2="$work/ws2"
workspace "$ws2"
sync init-mirror harvest "$ws2"
check "init-mirror starts mirror/harvest with the sheet configs" "[ $rc -eq 0 ] && git -C '$ws2' cat-file -e mirror/harvest:.gitsheets/export-runs.toml && [ \$(git -C '$ws2' rev-list --count mirror/harvest) -eq 1 ]"
sync init-mirror harvest "$ws2"; check "a second init-mirror is refused" "[ $rc -eq 2 ]"
# Canned API pages from the fixture, nested back into the API's shape.
nest='def nest: reduce (to_entries[]) as $e ({};
  ([ "task_assignment", "user_assignment", "expense_category", "payment_gateway", "client", "project", "task",
     "user", "invoice", "retainer", "estimate" ] | map(. as $p | select($e.key | startswith($p + "_"))) | first) as $p
  | if $p then .[$p] += {($e.key | ltrimstr($p + "_")): $e.value}
    else .[$e.key] = (if ($e.value | type) == "array" then $e.value | map(if type == "object" then nest else . end)
                      else $e.value end) end);
del(.slug, .user_slug) | nest'
q() { (cd "$mirror" && $AXI --branch main query "$1" --ndjson-out="$work/q.ndjson" >/dev/null) && jq -sc 'sort_by(.id)' "$work/q.ndjson"; }
page() { mkdir -p "$work/api/$1"; jq -s --arg k "$2" '{($k): ., total_entries: length, links: {next: null}}' > "$work/api/$1/page-1.json"; }
for pair in users:users clients:clients projects:projects tasks:tasks invoices:invoices expenses:expenses \
            estimates:estimates time-entries:time_entries project-task-assignments:task_assignments \
            project-user-assignments:user_assignments; do
  q "${pair%%:*}" | jq -c ".[] | $nest" | page "${pair#*:}" "${pair#*:}"
done
for id in 9001 9002; do q invoice-payments | jq -c ".[] | select(.invoice_id == $id) | del(.invoice_id) | $nest" | page "invoices/$id/payments" invoice_payments; done
for id in 11 12; do q user-cost-rates | jq -c ".[] | select(.user_id == $id) | del(.user_id) | $nest" | page "users/$id/cost_rates" cost_rates; done
HARVEST_PAUSE=0 HARVEST_SYNC_STUB="$work/api" HARVEST_SYNC_CLOCK=2026-05-01T12:00:00Z sync mirror harvest "$ws2"
check "the mirror step writes mirror/harvest in the workspace, offline" "[ $rc -eq 0 ] && grep -q 'run recorded: 2026-05-01T120000Z' '$work/out' && git -C '$ws2' cat-file -e mirror/harvest:time-entries/ana-lima/2026/03/02/5001.toml" || cat "$work/err"
check "and nothing else in the workspace" "[ \"\$(git -C '$ws2' for-each-ref --format='%(refname)' | sort | tr '\n' ' ')\" = 'refs/heads/data refs/heads/main refs/heads/mirror/harvest ' ]"
sync reconcile harvest "$ws2" --source harvest --mirror mirror/harvest
check "reconcile from it: 0; cost rates skipped for want of the company record, with that reason" "[ $rc -eq 0 ] && [ \$(git -C '$ws2' show data:.sync/harvest.toml | grep -c 'cost_rate_without_account_currency') -eq 3 ]" || cat "$work/err" "$work/out"
sync check "$ws2"; check "check passes" "[ $rc -eq 0 ]"

echo "== 4. fake-books: reconcile and push"
ws3="$work/ws3"
workspace "$ws3"
export FAKE_BOOKS_VENDOR="$work/vendor"
mkdir -p "$FAKE_BOOKS_VENDOR/contacts" "$FAKE_BOOKS_VENDOR/invoices"
echo '{"id": 1, "display_name": "Example One"}' > "$FAKE_BOOKS_VENDOR/contacts/1.json"
echo '{"id": 2, "display_name": "Example Two"}' > "$FAKE_BOOKS_VENDOR/contacts/2.json"
echo '{"id": 3, "display_name": "Example Three", "archived": true}' > "$FAKE_BOOKS_VENDOR/contacts/3.json"
echo '{"id": 20, "contact_id": 1, "total": 1000}' > "$FAKE_BOOKS_VENDOR/invoices/20.json"
sync init-mirror fake-books "$ws3" && sync mirror fake-books "$ws3"
check "a Python module mirrors through the same runner" "[ $rc -eq 0 ] && git -C '$ws3' cat-file -e mirror/books:contacts/3.toml && git -C '$ws3' cat-file -e mirror/books:invoices/1/20.toml"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books
check "reconcile: 0, two customers, the archived contact skipped with its reason" "[ $rc -eq 0 ] && git -C '$ws3' show data:customers/books-2.toml | grep -qx 'origin = \"books:contacts:2\"' && git -C '$ws3' show data:.sync/books.toml | grep -qx 'reason = \"archived\"'" || cat "$work/err" "$work/out"
check "claims: 3 records, 2 claimed, 1 skipped" "grep -qx 'claims books:contacts by customers: 3 records, 2 claimed once, 1 skipped, 0 unclaimed, 0 claimed more than once, 0 claimed and skipped' '$work/out'"
dtip=$(tip "$ws3" data)
cat > "$work/changes.json" <<EOF
{"source": "books",
 "approved": {"by": "a reviewer", "at": "2026-05-02T10:00:00Z", "working_commit": "$dtip"},
 "changes": [{"op": "create", "sheet": "contacts", "fields": {"display_name": "Example Four"}},
             {"op": "update", "sheet": "contacts", "key": "2", "fields": {"display_name": "Example Two, renamed"}}]}
EOF
jq 'del(.approved)' "$work/changes.json" > "$work/unapproved.json"
jq '.approved.working_commit = "0000000000000000000000000000000000000000"' "$work/changes.json" > "$work/elsewhere.json"
export FAKE_BOOKS_TOKEN=not-a-real-secret
sync push fake-pull "$ws3" --source books --changes "$work/changes.json"
check "push for a pull module: refused, 4" "[ $rc -eq 4 ] && grep -q 'never writes to the vendor' '$work/err'"
sync push fake-books "$ws3" --source books --changes "$work/unapproved.json"
check "a change set with no approval: refused, 4" "[ $rc -eq 4 ] && grep -q 'not approved' '$work/err'"
sync push fake-books "$ws3" --source books --changes "$work/elsewhere.json"
check "approved at a commit not on the working branch: refused, 4" "[ $rc -eq 4 ]"
mb=$(tip "$ws3" mirror/books); vendor_before=$(cat "$FAKE_BOOKS_VENDOR"/contacts/*.json | md5sum)
sync push fake-books "$ws3" --source books --changes "$work/changes.json" --dry-run
check "dry run: 0, says what it would write, writes nothing, mirrors nothing" "[ $rc -eq 0 ] && grep -qx 'would create contacts 4' '$work/out' && [ \"\$(cat '$FAKE_BOOKS_VENDOR'/contacts/*.json | md5sum)\" = '$vendor_before' ] && [ \"\$(tip '$ws3' mirror/books)\" = '$mb' ]"
FAKE_BOOKS_DROP=1 sync push fake-books "$ws3" --source books --changes "$work/changes.json"
check "a vendor that drops the changes: 3, NOT PROVEN, naming each" "[ $rc -eq 3 ] && grep -q 'push NOT PROVEN' '$work/out' && grep -q 'contacts:4: not in the mirror' '$work/out' && grep -q 'contacts:2: display_name is \"Example Two\" in the mirror, expected \"Example Two, renamed\"' '$work/out'"
sync push fake-books "$ws3" --source books --changes "$work/changes.json"
check "an approved push: 0, proven by the re-mirror" "[ $rc -eq 0 ] && grep -q 'push proven' '$work/out' && git -C '$ws3' show mirror/books:contacts/4.toml | grep -qx 'display_name = \"Example Four\"'" || cat "$work/err" "$work/out"
check "the push changed nothing on the working branch" "[ \"\$(tip '$ws3' data)\" = '$dtip' ]"

echo "== 5. references and the pin"
( cd "$ws3" && echo '{"id": "books-4", "name": "Example Four", "origin": "books:contacts:4"}' \
    | $AXI --branch data upsert customers --message "a customer for the new contact" >/dev/null )
sync check "$ws3"
check "a reference to a record that exists only after the pin fails check, named" "[ $rc -eq 1 ] && grep -q 'customers/books-4.toml origin books:contacts:4: no record 4 in contacts' '$work/out'"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books
check "a reconcile moves the pin, and it resolves" "[ $rc -eq 0 ]" || cat "$work/out" "$work/err"
sync check "$ws3"; check "check passes again" "[ $rc -eq 0 ]"
rm "$FAKE_BOOKS_VENDOR/contacts/2.json"
sync mirror fake-books "$ws3"
d=$(tip "$ws3" data)
sync reconcile fake-books "$ws3" --source books --mirror mirror/books
check "a reconcile to a mirror state where a referenced record is gone: refused, naming it" "[ $rc -eq 1 ] && grep -q 'customers/books-2.toml origin books:contacts:2: no record 2 in contacts' '$work/out' && [ \"\$(tip '$ws3' data)\" = '$d' ]"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books --apply-deletions --dry-run
check "a dry run with --apply-deletions says so and writes nothing" "[ $rc -eq 0 ] && grep -qx '  deleted: customers books:contacts:2: deleted in the source' '$work/out' && grep -q 'nothing was written' '$work/out' && [ \"\$(tip '$ws3' data)\" = '$d' ]" || cat "$work/err" "$work/out"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books --apply-deletions
check "with --apply-deletions the reconcile goes through and the record is gone" "[ $rc -eq 0 ] && ! git -C '$ws3' cat-file -e data:customers/books-2.toml 2>/dev/null" || cat "$work/err" "$work/out"
sync check "$ws3"; check "and check passes" "[ $rc -eq 0 ]"

echo "== 6. reconcile keeps work done here"
name() { ( cd "$ws3" && $AXI --branch data patch customers "{\"id\": \"$1\"}" --patch "{\"$2\": \"$3\"}" >/dev/null ); }
name books-1 name "Renamed here"
( cd "$ws3" && $AXI --branch data delete customers books-4 >/dev/null \
    && echo '{"id": "by-hand", "name": "Made here"}' | $AXI --branch data upsert customers >/dev/null )
echo '{"id": 1, "display_name": "Renamed there"}' > "$FAKE_BOOKS_VENDOR/contacts/1.json"
sync mirror fake-books "$ws3"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books
check "a record changed on both sides is a conflict and is left alone" "[ $rc -eq 0 ] && grep -qx '  conflicts: customers books:contacts:1: changed here and in the source: name' '$work/out' && git -C '$ws3' show data:customers/books-1.toml | grep -qx 'name = \"Renamed here\"'" || cat "$work/err" "$work/out"
check "a record deleted here stays deleted, listed as skipped with that reason" "! git -C '$ws3' cat-file -e data:customers/books-4.toml 2>/dev/null && git -C '$ws3' show data:.sync/books.toml | grep -qx 'reason = \"deleted_in_workspace\"'"
check "a record made here is untouched" "git -C '$ws3' show data:customers/by-hand.toml | grep -qx 'name = \"Made here\"'"
sync check "$ws3"; check "check passes with a conflict open" "[ $rc -eq 0 ]" || cat "$work/out"
sync reconcile fake-books "$ws3" --source books --mirror mirror/books --take-source books:contacts:1
check "--take-source settles it from the same mirror commit" "[ $rc -eq 0 ] && git -C '$ws3' show data:customers/books-1.toml | grep -qx 'name = \"Renamed there\"' && ! git -C '$ws3' show data:.sync/books.toml | grep -q conflicts" || cat "$work/err" "$work/out"
sync check "$ws3"; check "check passes after it" "[ $rc -eq 0 ]" || cat "$work/out"
check "no temporary branch is left behind" "[ -z \"\$(git -C '$ws3' branch --list 'sync-tmp/*')\" ]"

echo "== 7. beside gitsheets' own reconcile"
git -C "$ws3" config user.name test; git -C "$ws3" config user.email test@example.invalid
attach() { (cd "$ws3" && $AXI --branch data reconcile "$1") > "$work/axi" 2>&1; rc=$?; }
git -C "$ws3" fetch -q "$mirror" main:mirror/harvest
p=$(tip "$ws3" mirror/harvest); git -C "$ws3" update-ref refs/heads/mirror/harvest "$p^"; p1=$(tip "$ws3" mirror/harvest)
attach harvest=refs/heads/mirror/harvest
check "gitsheets attaches a mirror beside a source the kit reconciles" "[ $rc -eq 0 ]" || cat "$work/axi"
sync check "$ws3"
check "check passes, and says none of its records are brought in" "[ $rc -eq 0 ] && grep -qx 'source harvest: at $p1, attached only: none of its records are brought in' '$work/out'" || cat "$work/out" "$work/err"
sync import harvest "$ws3" --source harvest --mirror-repo "$mirror" --mirror main
check "import is refused for it" "[ $rc -eq 2 ] && grep -q 'use reconcile' '$work/err'"
sync reconcile harvest "$ws3" --source harvest --mirror "$p1"
check "a reconcile to the commit it is attached at brings the records in" "[ $rc -eq 0 ] && grep -q '^time-entries: 7 added' '$work/out' && git -C '$ws3' show data:.sync/harvest.toml | grep -qx 'reconciled = \"$p1\"'" || cat "$work/out" "$work/err"
sync check "$ws3"; check "check passes" "[ $rc -eq 0 ] && ! grep -q '^source harvest' '$work/out'" || cat "$work/out"
git -C "$ws3" update-ref refs/heads/mirror/harvest "$p"
attach harvest
sync check "$ws3"
check "gitsheets moves the source on: check passes, and says the records are behind" "[ $rc -eq 0 ] && grep -qx 'source harvest: at $p, but its records are from $p1: reconcile it to bring in the rest' '$work/out'" || cat "$work/axi" "$work/out"
d=$(tip "$ws3" data)
sync reconcile harvest "$ws3" --source harvest --mirror "$p1" --apply-deletions
check "a reconcile behind where the source stands is refused" "[ $rc -eq 1 ] && grep -q 'stands at ${p:0:12}' '$work/err' && [ \"\$(tip '$ws3' data)\" = '$d' ]" || cat "$work/out" "$work/err"
sync reconcile harvest "$ws3" --source harvest --mirror mirror/harvest
check "the next reconcile brings in what gitsheets' move did not" "[ $rc -eq 0 ] && grep -q '^time-entries: 0 added, 1 updated' '$work/out'" || cat "$work/out" "$work/err"
other=$(git -C "$ws3" commit-tree "$p^{tree}" -p "$p" -m "not on the mirror's branch")
sync reconcile harvest "$ws3" --source harvest --mirror "$other"
check "a commit the declared branch does not hold is refused" "[ $rc -eq 2 ] && grep -q 'is not in refs/heads/mirror/harvest' '$work/err'"
(cd "$ws3" && $AXI --branch data sources --check) > "$work/axi" 2>&1
check "gitsheets accepts the whole branch" "grep -q '^result: ok' '$work/axi'" || cat "$work/axi"

echo "== 8. a workspace whose state is where the kit used to keep it"
older() {  # data as an earlier kit left it: the state at the declaration's path
  ( export GIT_INDEX_FILE="$work/index.tmp"; rm -f "$GIT_INDEX_FILE"; git -C "$ws" read-tree data
    b=$(git -C "$ws" rev-parse data:.sync/harvest.toml)
    git -C "$ws" update-index --force-remove .sync/harvest.toml
    git -C "$ws" update-index --add --cacheinfo "100644,$b,.gitsheets/sources/harvest.toml"
    git -C "$ws" update-ref refs/heads/data "$(git -C "$ws" log -1 --format=%B data | git -C "$ws" commit-tree "$(git -C "$ws" write-tree)" -p data^1 -p data^2)" )
  (cd "$ws" && $AXI --branch data rollup time-entries-monthly && $AXI --branch data rollup time-entries-yearly) >/dev/null
}
older
(cd "$ws" && $AXI --branch data sources) > "$work/axi" 2>&1
check "gitsheets refuses it" "grep -q 'CONFIG_INVALID' '$work/axi'" || cat "$work/axi"
sync status harvest "$ws" --source harvest; check "status still reads it" "[ $rc -eq 0 ] && grep -qx 'source harvest: module harvest, pinned to $m2' '$work/out'" || cat "$work/out"
sync check "$ws"; check "check passes, and says the next reconcile rewrites it" "[ $rc -eq 0 ] && grep -q '^source harvest: its state is in the older form' '$work/out'" || cat "$work/out"
git -C "$ws" show data:.gitsheets/sources/harvest.toml > "$work/state.old"; d=$(tip "$ws" data)
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest --dry-run
check "a dry run writes nothing" "[ $rc -eq 0 ] && [ \"\$(tip '$ws' data)\" = '$d' ]" || cat "$work/err"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "the next reconcile moves it, though the mirror did not move, and changes no record" "[ $rc -eq 0 ] && [ \"\$(tip '$ws' data)\" != '$d' ] && grep -q '^total: 0 added, 0 updated, 0 merged, 0 deleted, 0 moved, [0-9]* unchanged, 0 local edits kept' '$work/out'" || cat "$work/out" "$work/err"
check "the state is the same, in its own file" "git -C '$ws' show data:.sync/harvest.toml | cmp -s - '$work/state.old'"
check "gitsheets reads the source" "(cd '$ws' && $AXI --branch data sources --check | grep -q '^result: ok') && (cd '$ws' && $AXI --branch data sources | grep -qF 'harvest,refs/heads/mirror/harvest,$m2')"
check "the rollups are fresh" "(cd '$ws' && $AXI --branch data rollup time-entries-yearly --check | grep -q '^result: fresh')"
sync check "$ws"; check "check passes" "[ $rc -eq 0 ] && ! grep -q 'older form' '$work/out'" || cat "$work/out"
d=$(tip "$ws" data); sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "and once is enough" "[ $rc -eq 0 ] && [ \"\$(tip '$ws' data)\" = '$d' ]"

echo "== 9. a field the mapping gained: projects' task lists"
show() { git -C "$ws" show "data:$1"; }
git -C "$ws" worktree add -q "$work/wt" data
sed -i '/^added = /d' "$work/wt/.sync/harvest.toml"
sed -i '/^tasks = /d' "$work/wt"/projects/*.toml
( cd "$work/wt" && git commit -q -am "as an earlier kit left it" )
git -C "$ws" worktree remove --force "$work/wt"
(cd "$ws" && $AXI --branch data patch projects '{"id": "website-rebuild"}' --patch '{"name": "Renamed here"}' \
  && $AXI --branch data upsert time-entries --data '{"id": "01kc0example0made0here0000", "person": "ana-lima", "date": "2026-03-05", "minutes": 45, "project": "support", "task": "development"}') >/dev/null
d=$(tip "$ws" data)
check "set up: no list, no record of it, a project renamed here, an entry made here" "! git -C '$ws' grep -qE '^(tasks|added) = ' data -- projects .sync && show projects/website-rebuild.toml | grep -qx 'name = \"Renamed here\"'"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest --dry-run
check "the dry run names the project that gains its list and keeps its name" "[ $rc -eq 0 ] && [ \"\$(tip '$ws' data)\" = '$d' ] && grep -qx '  merged: projects harvest:projects/101: tasks (kept from here: name)' '$work/out'" || cat "$work/out" "$work/err"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "the reconcile brings the list in, though the mirror did not move" "[ $rc -eq 0 ] && grep -qx 'fields the mapping gained, brought in now: projects.tasks' '$work/out' && show projects/website-rebuild.toml | grep -qx 'tasks = \[ *\"design\" *\]'" || { cat "$work/out" "$work/err"; show projects/website-rebuild.toml; }
check "the project edited here keeps its edit, and nothing else in it changed" "[ \"\$(git -C '$ws' diff -U0 '$d' data -- projects/website-rebuild.toml | grep -E '^[+-][^+-]')\" = '+tasks = [\"design\"]' ] && show projects/website-rebuild.toml | grep -qx 'name = \"Renamed here\"'" || git -C "$ws" diff "$d" data -- projects
check "only that project and the state file changed: no time entry, no rollup" "[ \"\$(git -C '$ws' diff --name-only '$d' data | sort | tr '\n' ' ')\" = '.sync/harvest.toml projects/website-rebuild.toml ' ]" || git -C "$ws" diff --stat "$d" data
check "the state says it was brought in" "show .sync/harvest.toml | grep -qx 'added = \[\"projects.tasks\"\]'"
sync check "$ws"; check "check passes" "[ $rc -eq 0 ]" || cat "$work/out"
d=$(tip "$ws" data); sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "the next reconcile does nothing" "[ $rc -eq 0 ] && grep -q 'already reconciled' '$work/out' && [ \"\$(tip '$ws' data)\" = '$d' ]"
check "gitsheets refuses a list with a task that does not exist, and the deletion of a listed task" \
  "! (cd '$ws' && $AXI --branch data patch projects '{\"id\": \"support\"}' --patch '{\"tasks\": [\"design\", \"no-such-task\"]}') > '$work/axi' 2>&1 && grep -q 'no-such-task.* matches no tasks record' '$work/axi' && ! (cd '$ws' && echo design | $AXI --branch data delete tasks --stdin) > '$work/axi' 2>&1 && grep -q 'still referenced' '$work/axi'" || cat "$work/axi"
git -C "$ws" worktree add -q "$work/wt" data
sed -i '/^added = /d' "$work/wt/.sync/harvest.toml"
sed -i 's/^tasks = .*/tasks = ["no-such-task"]/' "$work/wt/projects/website-rebuild.toml"
( cd "$work/wt" && git commit -q -am "a list written by hand before the field was brought in, with an id that does not exist" )
git -C "$ws" worktree remove --force "$work/wt"
check "gitsheets' check finds the id written by hand" "! (cd '$ws' && $AXI --branch data check projects) > '$work/axi' 2>&1 && grep -q 'no-such-task' '$work/axi'" || cat "$work/axi"
(cd "$ws" && $AXI --branch data patch projects '{"id": "website-rebuild"}' --patch '{"tasks": ["development"]}') >/dev/null
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "a list a person wrote is a conflict and is left alone" "[ $rc -eq 0 ] && grep -qx '  conflicts: projects harvest:projects/101: changed here and in the source: tasks' '$work/out' && show projects/website-rebuild.toml | grep -qx 'tasks = \[\"development\"\]'" || cat "$work/out" "$work/err"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest --take-source harvest:projects/101
check "--take-source settles it" "[ $rc -eq 0 ] && show projects/website-rebuild.toml | grep -qx 'tasks = \[\"design\"\]'" || cat "$work/out" "$work/err"
git -C "$ws" worktree add -q "$work/wt" data
sed -i '/^tasks = /d' "$work/wt/projects/website-rebuild.toml"
( cd "$work/wt" && git commit -q -am "the list taken off again" )
git -C "$ws" worktree remove --force "$work/wt"
git -C "$ws" update-ref refs/heads/mirror/harvest "$(echo "a run that changed nothing" | git -C "$ws" commit-tree 'mirror/harvest^{tree}' -p mirror/harvest)"
sync reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "a list taken off here afterwards stays off" "[ $rc -eq 0 ] && grep -q '^projects: .* 1 local edits kept, .* 0 conflicts' '$work/out' && ! show projects/website-rebuild.toml | grep -q '^tasks'" || cat "$work/out" "$work/err"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

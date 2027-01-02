#!/usr/bin/env bash
# Test: bringing a newer mirror into a workspace people work in
# (sync/run.py import), on the invented mirror, with no network.
#
#   mappings/harvest/tests/test_import.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" mappings/harvest/tests/test_import.sh
#
# 0. a gitsheets-axi older than 2.22 is refused
# 1. a first import into an empty workspace; the same import again changes
#    nothing; the mirror's repository is not written to
# 2. a workspace that does not record its last mirror commit is refused
#    without --base
# 3. work done here and changes in the source, in one import: an entry whose
#    date moved is moved, with its attachment; an entry edited here takes the
#    source's other changes; one edited on both sides, or whose minutes changed
#    here while the source billed it, is a conflict and is left alone; one
#    deleted here stays deleted; one made here is untouched, and an entry that
#    would get its id gets another; a deletion in the source waits; a rate changed on both
#    sides is a conflict. The dry run writes nothing and prints the same report
# 4. the same import again changes nothing, with conflicts still reported
# 5. --apply-deletions deletes what was not edited here, and only that
# 6. settling: agreeing by hand lets the rest of the source's change in;
#    --keep-local and --take-source
# 7. with the mirror's history fetched into the workspace, reconcile takes over
# 8. a task deleted here is left out of the projects' task lists
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
kit=$(cd "$here/../../.." && pwd)
AXI=${SHEETS_AXI:-gitsheets-axi}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; return 1; fi; }
ws="$work/ws" m="$work/mirror"
import() { python3 -I "$kit/sync/run.py" import harvest "$ws" --source harvest --mirror-repo "$m" --mirror main "$@" > "$work/out" 2> "$work/err"; rc=$?; }
tip() { git -C "$ws" rev-parse data; }
has() { git -C "$ws" cat-file -e "data:$1" 2>/dev/null; }
show() { git -C "$ws" show "data:$1"; }
said() { grep -qxF -- "$1" "$work/out"; }
edit() { (cd "$ws" && $AXI --branch data patch "$1" "{\"id\": \"$2\"}" --patch "$3" >/dev/null) || { echo "FAIL: edit $2"; fail=1; }; }
source_edit() { sed -i "$2" "$m/$1"; }

cp -R "$here/fixture" "$m"
( cd "$m" && git init -q -b main && git add -A && git commit -q -m mirror )
mkdir "$ws"
cp -R "$kit/timesheet/.gitsheets" "$ws/"
cp -R "$kit/ledger/.gitsheets/." "$ws/.gitsheets/"
rm "$ws/.gitsheets/week-approvals.toml"
( cd "$ws" && git init -q -b data && git add -A && git commit -q -m sheets )
ana=time-entries/ana-lima/2026/03 ben=time-entries/ben-okafor/2026/03

echo "== 0. an older gitsheets-axi"
printf '#!/bin/sh\necho 2.16.0\n' > "$work/old-axi"; chmod +x "$work/old-axi"
t=$(tip); SHEETS_AXI="$work/old-axi" import
check "is refused, naming the version needed" "[ $rc -eq 2 ] && grep -q '2.22 or later is needed, found 2.16.0' '$work/err' && [ \"\$(tip)\" = $t ]"

echo "== 1. a first import, twice"
refs=$(git -C "$m" for-each-ref)
import
check "exit 0" "[ $rc -eq 0 ]" || cat "$work/err"
check "every mapped record added" "grep -q '^time-entries: 7 added, 0 updated' '$work/out' && has $ana/02/harvest-5001.toml && has invoices/acme-corporation/2026-014.toml"
check "the workspace records the mirror commit" "show .sync/imports/harvest.toml | grep -qx 'imported = \"$(git -C "$m" rev-parse main)\"'"
t=$(tip); import
check "the same import again: no commit, nothing but unchanged records" "[ $rc -eq 0 ] && said 'harvest: nothing changed' && [ \"\$(tip)\" = $t ] && grep -q '^total: 0 added, 0 updated, 0 merged, 0 deleted, 0 moved, [0-9]* unchanged, 0 local edits kept, 0 deleted here, 0 conflicts, 0 deletions waiting, 0 not' '$work/out'"
check "no branch was made in the mirror's repository" "[ \"\$(git -C '$m' for-each-ref)\" = \"\$refs\" ]"
m1=$(git -C "$m" rev-parse main)
import --base "$m1"
check "--base is refused once the workspace records its own" "[ $rc -eq 2 ]"

echo "== 2. a workspace that does not say what it was imported from"
( cd "$ws" && git reset -q --hard && git rm -q .sync/imports/harvest.toml && git commit -q -m "as an older import left it" )
t=$(tip); import
check "refused without --base, naming it" "[ $rc -eq 2 ] && grep -q -- '--base' '$work/err' && [ \"\$(tip)\" = $t ]"

echo "== 3. work here and changes in the source"
edit time-entries harvest-5001 '{"notes": "Edited here", "x_app": {"color": "blue"}}'
edit time-entries harvest-5003 '{"notes": "Ours"}'
edit time-entries harvest-5008 '{"minutes": 90}'
edit time-entries harvest-5007 '{"notes": "Edited here, then deleted there"}'
edit rates harvest-p102-u12 '{"amount": 15000}'
edit rates harvest-p101-t201 '{"amount": 17000}'
( cd "$ws" && echo ana-lima/2026/03/05/harvest-5006 | $AXI --branch data delete time-entries --stdin >/dev/null
  echo '{"id": "01kc0example0made0here0000", "person": "ana-lima", "date": "2026-03-05", "minutes": 45, "project": "support", "notes": "Made in the app"}
{"id": "harvest-5011", "person": "ana-lima", "date": "2026-03-05", "minutes": 5, "project": "support", "notes": "Made here with an unlucky id"}' \
    | $AXI --branch data upsert time-entries >/dev/null
  echo '{"id": "beta-example", "name": "Beta Example, made here"}' | $AXI --branch data upsert clients >/dev/null
  echo "receipt" > "$work/receipt.txt"
  $AXI --branch data attachment set time-entries ben-okafor/2026/03/06/harvest-5009 receipt.txt --file "$work/receipt.txt" >/dev/null )
made=$(git -C "$ws" ls-tree -r data | grep -E '01kc0example|harvest-5011|clients/beta-example')
check "the edits are in place" "[ \$(wc -l <<<'$made') -eq 3 ] && has $ben/06/harvest-5009/receipt.txt"

source_edit $ana/02/5001.toml 's/^task_id = 201$/task_id = 202/'
source_edit $ben/03/5003.toml 's/^notes = .*/notes = "Theirs"/; s/^task_id = 202$/task_id = 201/'
source_edit $ben/05/5008.toml 's/^is_billed = false$/is_billed = true/'
source_edit project-user-assignments/102/4002.toml 's/^hourly_rate = 140.0$/hourly_rate = 145.0/'
( cd "$m" && mkdir -p $ben/10 && git mv $ben/06/5009.toml $ben/10/5009.toml && sed -i 's/^spent_date = .*/spent_date = "2026-03-10"/' $ben/10/5009.toml
  git rm -q $ana/02/5002.toml $ana/05/5007.toml
  sed 's/^id = 5008$/id = 5011/; s/^spent_date = .*/spent_date = "2026-03-11"/' $ben/05/5008.toml > $ben/10/x && mkdir $ben/11 && mv $ben/10/x $ben/11/5011.toml
  sed 's/^id = 1$/id = 2/; s/^name = .*/name = "Beta Example"/' clients/1.toml > clients/2.toml
  git add -A && git commit -q -m "the source moved on" )
t=$(tip)
import --base "$m1" --dry-run
check "dry run: exit 0, writes nothing" "[ $rc -eq 0 ] && [ \"\$(tip)\" = $t ] && [ -z \"\$(git -C '$ws' branch --list 'sync-tmp/*')\" ]" || cat "$work/err"
cp "$work/out" "$work/dry"
import --base "$m1"
check "the import: exit 0" "[ $rc -eq 0 ]" || cat "$work/err"
cp "$work/out" "$work/real"
check "the real run's totals are the dry run's" "[ \"\$(grep -E '^[a-z-]+: [0-9]+ added' '$work/dry')\" = \"\$(grep -E '^[a-z-]+: [0-9]+ added' '$work/real')\" ]"
check "every count, by category" "said 'time-entries: 1 added, 1 updated, 1 merged, 0 deleted, 1 moved, 0 unchanged, 0 local edits kept, 1 deleted here, 3 conflicts, 1 deletions waiting, 2 not from this source'" || cat "$work/out"
# What the dry run said would change is what changed.
git -C "$ws" diff --no-renames --name-only $t data -- time-entries clients customers rates invoices people projects tasks | sort > "$work/changed"
check "exactly the files the dry run named changed" "[ \"\$(tr '\n' ' ' < '$work/changed')\" = 'clients/beta-example-2.toml customers/beta-example-2.toml $ana/02/harvest-5001.toml $ben/06/harvest-5009.toml $ben/06/harvest-5009/receipt.txt $ben/10/harvest-5009.toml $ben/10/harvest-5009/receipt.txt $ben/11/harvest-5011-5011.toml ' ]" || cat "$work/changed" "$work/out"
check "moved: the entry is at its new date only, once" "has $ben/10/harvest-5009.toml && ! has $ben/06/harvest-5009.toml && grep -qxF '  moved: time-entries harvest:time_entries/5009: ben-okafor/2026/03/06/harvest-5009 -> ben-okafor/2026/03/10/harvest-5009' '$work/dry'"
check "its attachment moved with it" "[ \"\$(show $ben/10/harvest-5009/receipt.txt)\" = receipt ] && ! has $ben/06/harvest-5009/receipt.txt"
check "clean merge: our notes and field kept, the source's task taken" "show $ana/02/harvest-5001.toml | grep -qx 'notes = \"Edited here\"' && show $ana/02/harvest-5001.toml | grep -qx 'color = \"blue\"' && show $ana/02/harvest-5001.toml | grep -qx 'task = \"development\"'"
check "conflict: both sides changed the notes; the record is left whole" "said '  conflicts: time-entries harvest:time_entries/5003: changed here and in the source: notes' && show $ben/03/harvest-5003.toml | grep -qx 'notes = \"Ours\"' && show $ben/03/harvest-5003.toml | grep -qx 'task = \"development\"'"
check "conflict: minutes changed here, billed in the source" "said '  conflicts: time-entries harvest:time_entries/5008: changed here and in the source: billed, minutes' && show $ben/05/harvest-5008.toml | grep -qx 'billed = false'" || cat "$work/out"
check "conflict: edited here, deleted in the source" "said '  conflicts: time-entries harvest:time_entries/5007: deleted in the source, and edited here' && has $ana/05/harvest-5007.toml"
check "a new entry whose id was taken here gets another" "show $ben/11/harvest-5011-5011.toml | grep -qx 'origin = \"harvest:time_entries/5011\"'"
check "deleted here stays deleted" "! has $ana/05/harvest-5006.toml"
check "deleted in the source waits, and is named" "said '  deletions waiting: time-entries harvest:time_entries/5002: deleted in the source' && has $ana/02/harvest-5002.toml"
check "records made here are byte for byte as they were; the new client got another id" "[ \"\$(git -C '$ws' ls-tree -r data | grep -E '01kc0example|harvest-5011.toml|clients/beta-example.toml')\" = '$made' ] && show clients/beta-example-2.toml | grep -qx 'origin = \"harvest:clients/2\"'"
check "a rate changed on both sides is a conflict, and no dated rate is added" "said '  conflicts: rates harvest:projects/102/user_assignments/4002: the rate changed here and in the source' && [ \$(git -C '$ws' ls-tree --name-only data rates/ | wc -l) -eq 4 ]"
check "a rate changed only here is left as it is" "show rates/harvest-p101-t201.toml | grep -qx 'amount = 17000'"
git -C "$ws" reset -q --hard
check "the rollups are fresh, so an import does not make them stale" "(cd '$ws' && $AXI rollup time-entries-yearly --check | grep -q '^result: fresh')"

echo "== 4. the same import again"
t=$(tip); import
check "no commit; the same conflicts, no other change" "[ $rc -eq 0 ] && [ \"\$(tip)\" = $t ] && grep -q '^total: 0 added, 0 updated, 0 merged, 0 deleted, 0 moved, .* 1 deleted here, 4 conflicts, 1 deletions waiting' '$work/out'" || cat "$work/out"
( cd "$m" && git commit -q --allow-empty -m "a run that changed nothing" )
import
check "nor does a later mirror commit settle anything on its own" "[ $rc -eq 0 ] && grep -q '^total: 0 added, 0 updated, 0 merged, 0 deleted, 0 moved, .* 4 conflicts, 1 deletions waiting' '$work/out'" || cat "$work/out" "$work/err"
check "it changed only the recorded mirror commit" "[ \"\$(git -C '$ws' diff --name-only $t data)\" = .sync/imports/harvest.toml ]"

echo "== 5. --apply-deletions"
import --apply-deletions
check "the entry not edited here is deleted; the edited one is not" "[ $rc -eq 0 ] && ! has $ana/02/harvest-5002.toml && has $ana/05/harvest-5007.toml && grep -q '^time-entries: .* 1 deleted, .* 0 deletions waiting' '$work/out'" || cat "$work/err" "$work/out"

echo "== 6. settling conflicts"
edit time-entries harvest-5003 '{"notes": "Theirs"}'
import --keep-local harvest:projects/102/user_assignments/4002 --take-source harvest:time_entries/5008 --take-source harvest:time_entries/5007
check "exit 0" "[ $rc -eq 0 ]" || cat "$work/err"
check "once the notes agree, the source's waiting change comes in" "show $ben/03/harvest-5003.toml | grep -qx 'task = \"design\"'"
check "--take-source: the source's record, whole" "show $ben/05/harvest-5008.toml | grep -qx 'minutes = 60' && show $ben/05/harvest-5008.toml | grep -qx 'billed = true'"
check "--take-source on a deletion deletes" "! has $ana/05/harvest-5007.toml"
check "--keep-local: our rate stands" "show rates/harvest-p102-u12.toml | grep -qx 'amount = 15000'"
import
check "and stays settled" "grep -q '^total: 0 added, 0 updated, 0 merged, .* 0 conflicts, 0 deletions waiting' '$work/out'" || cat "$work/out"
t=$(tip)
import --take-source harvest:time_entries/999
check "a reference that names nothing: exit 2, nothing written" "[ $rc -eq 2 ] && [ \"\$(tip)\" = $t ]"

echo "== 7. moving on to a mirror in the workspace"
git -C "$ws" fetch -q "$m" main:mirror/harvest
run() { python3 -I "$kit/sync/run.py" "$@" > "$work/out" 2> "$work/err"; rc=$?; }
run reconcile harvest "$ws" --source harvest --mirror mirror/harvest
check "reconcile takes over from the import file, with no --base and no changes" "[ $rc -eq 0 ] && grep -q '^total: 0 added, 0 updated, 0 merged, 0 deleted, 0 moved, .* 0 conflicts' '$work/out' && ! has .sync/imports/harvest.toml && has .gitsheets/sources/harvest.toml && show .sync/harvest.toml | grep -qx 'module = \"harvest\"'" || cat "$work/err" "$work/out"
run check "$ws"
check "and check passes" "[ $rc -eq 0 ]" || cat "$work/out"
import
check "import is refused from then on" "[ $rc -eq 2 ] && grep -q 'use reconcile' '$work/err'"

echo "== 8. a task deleted here is in no project's list"
import2() { python3 -I "$kit/sync/run.py" import harvest "$ws2" --source harvest --mirror-repo "$m2" --mirror main "$@" > "$work/out" 2> "$work/err"; rc=$?; }
m2="$work/mirror2" ws2="$work/ws2"
cp -R "$here/fixture" "$m2"
( cd "$m2" && sed 's/^id = 201$/id = 203/; s/^name = .*/name = "Research"/' tasks/201.toml > tasks/203.toml
  sed 's/^id = .*/id = 3003/; s/^task_id = .*/task_id = 203/; s/^is_active = .*/is_active = false/' project-task-assignments/101/3001.toml > project-task-assignments/101/3003.toml
  git init -q -b main && git add -A && git commit -q -m mirror )
git init -q -b data "$ws2" && git -C "$ws" archive data .gitsheets | tar x -C "$ws2" && rm -rf "$ws2/.gitsheets/sources"
( cd "$ws2" && git add -A && git commit -q -m sheets )
import2
check "the first import: exit 0" "[ $rc -eq 0 ]" || cat "$work/err"
( cd "$ws2" && echo harvest-p101-t203 | $AXI --branch data delete rates --stdin >/dev/null && echo research | $AXI --branch data delete tasks --stdin >/dev/null )
check "the task is deleted here" "! git -C '$ws2' cat-file -e data:tasks/research.toml 2>/dev/null"
sed -i 's/^is_active = false$/is_active = true/' "$m2"/project-task-assignments/101/300[23].toml
( cd "$m2" && git commit -q -am "two assignments made active" )
import2
check "the other newly active task is listed, the deleted one is not, and the import is not refused" "[ $rc -eq 0 ] && git -C '$ws2' show data:projects/website-rebuild.toml | grep -qx 'tasks = \[\"design\", \"development\"\]'" || { cat "$work/err" "$work/out"; git -C "$ws2" show data:projects/website-rebuild.toml; }

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

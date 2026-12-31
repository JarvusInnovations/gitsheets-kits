#!/usr/bin/env bash
# Test: mappings/harvest/sync.sh against canned API pages, with no network.
#
#   mappings/harvest/tests/test_harvest_sync.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" mappings/harvest/tests/test_harvest_sync.sh
#
# The canned pages are built from tests/fixture by nesting each flat record
# back into the API's shape (client_id, client_name -> client: {id, name}),
# with a null field added, so a sync into an empty mirror must give back the
# fixture's records exactly.
#
# 1. the script sends GET requests only and takes credentials from nowhere
#    but the environment (payments and cost rates included: one list per
#    invoice, per user)
# 2. a first sync into an empty mirror: full, paginated, flattened, nulls
#    dropped, user slugs derived, validates, one run record
# 3. a second sync: updated_since is the first run's start less the margin,
#    and nothing changes but the run record
# 4. a changed record updates in place; a record whose date moved leaves its
#    old path
# 5. --dry-run reports and writes nothing
# 6. a bad status stops the run and writes nothing
# 7. a fetched record that breaks a vendor contract fails the run, with no
#    run record
# 8. --reconcile reports mirror records Harvest no longer returns
# 9. --remove takes them out of the mirror, only once Harvest answers 404 for
#    each by id
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
sync="$here/../sync.sh"
AXI=${SHEETS_AXI:-gitsheets-axi}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
export HARVEST_PAUSE=0 HARVEST_SYNC_STUB="$work/api" HARVEST_SYNC_STUB_LOG="$work/requests.log"
unset HARVEST_ACCESS_TOKEN HARVEST_ACCOUNT_ID
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
m="$work/mirror"
head() { git -C "$m" rev-parse harvest; }
commits() { git -C "$m" rev-list --count harvest; }
run() { "$sync" "$m" --branch harvest "$@" > "$work/out" 2> "$work/err"; }
q() { (cd "$1" && $AXI --branch "$2" query "$3" --ndjson-out="$work/q.ndjson" >/dev/null) && jq -sc 'sort_by(.id)' "$work/q.ndjson"; }

# The fixture as a repository, to compare against.
cp -R "$here/fixture" "$work/fixture"
( cd "$work/fixture" && git init -q -b harvest && git add -A && git commit -q -m fixture )

# An empty mirror: the fixture's sheet configs only.
mkdir "$m"
cp -R "$here/fixture/.gitsheets" "$m/"
( cd "$m" && git init -q -b harvest && git add -A && git commit -q -m sheets )

# Canned pages: nest each fixture record back into the API's shape.
nest='
def nest: reduce (to_entries[]) as $e ({};
  ([ "task_assignment", "user_assignment", "expense_category", "payment_gateway", "client", "project", "task",
     "user", "invoice", "retainer", "estimate" ] | map(. as $p | select($e.key | startswith($p + "_"))) | first) as $p
  | if $p then .[$p] += {($e.key | ltrimstr($p + "_")): $e.value}
    else .[$e.key] = (if ($e.value | type) == "array" then $e.value | map(if type == "object" then nest else . end)
                      else $e.value end) end);
del(.slug, .user_slug) | nest'
page() {  # page <resource> <n> <next-page or ""> <total> [<list key>] : reads records on stdin
  mkdir -p "$work/api/$1"
  jq -s --arg k "${5:-$1}" --arg next "$3" --argjson total "$4" '
    {($k): ., per_page: 2000, total_entries: $total, page: 1,
     links: {next: (if $next == "" then null else "https://api.harvestapp.com/v2/\($k)?page=\($next)&per_page=2000" end)}}' \
    > "$work/api/$1/page-$2.json"
}
for pair in users:users clients:clients projects:projects tasks:tasks invoices:invoices \
            expenses:expenses estimates:estimates project-task-assignments:task_assignments \
            project-user-assignments:user_assignments; do
  sheet=${pair%%:*}; res=${pair#*:}
  q "$work/fixture" harvest "$sheet" | jq -c ".[] | $nest" > "$work/$res.raw"
  page "$res" 1 "" "$(wc -l < "$work/$res.raw")" < "$work/$res.raw"
done
# Child resources, one page per parent, without the ids the mirror adds.
children() {  # children <sheet> <parent field> <parent resource> <child path> <list key>
  local id
  q "$work/fixture" harvest "$1" > "$work/$1.all"
  for id in $(jq -r --arg f "$2" '.[][$f]' "$work/$1.all" | sort -u); do
    jq -c --arg f "$2" --argjson id "$id" ".[] | select(.[\$f] == \$id) | del(.[\$f], .user_slug) | $nest" "$work/$1.all" \
      > "$work/$1.$id.raw"
    page "$3/$id/$4" 1 "" "$(wc -l < "$work/$1.$id.raw")" "$5" < "$work/$1.$id.raw"
  done
}
children invoice-payments invoice_id invoices payments invoice_payments
children user-cost-rates user_id users cost_rates cost_rates
# Time entries on two pages, one with a null the sync must drop.
q "$work/fixture" harvest time-entries | jq -c ".[] | $nest | if .id == 5004 then .external_reference = null | .cost_rate = null else . end" > "$work/te.raw"
sed -n 1,6p "$work/te.raw" | page time_entries 1 2 10
sed -n 7,10p "$work/te.raw" | page time_entries 2 "" 10

echo "== 1. GET only, credentials from the environment"
check "no HTTP method but GET in the script" "! grep -nE -- '(^|[[:space:]])(-X|--request|-d|--data[a-z-]*|-F|--form[a-z-]*|-T|--upload-file|-I|--head)([[:space:]=]|$)|\\b(POST|PUT|PATCH|DELETE|HEAD)\\b' '$sync'"
check "the token is read from the environment, never an argument" "! grep -nE -- '--token|--account' '$sync' && grep -q 'HARVEST_ACCESS_TOKEN' '$sync'"
( unset HARVEST_SYNC_STUB; "$sync" "$m" --branch harvest > /dev/null 2> "$work/err" ); rc=$?
check "without the stub and without credentials it refuses" "[ $rc -ne 0 ] && grep -q 'set HARVEST_ACCESS_TOKEN' '$work/err'"

echo "== 2. first sync into an empty mirror"
export HARVEST_ACCESS_TOKEN=tok-not-a-real-secret HARVEST_ACCOUNT_ID=1
HARVEST_SYNC_CLOCK=2026-05-01T12:00:00Z run; rc=$?
check "exit 0" "[ $rc -eq 0 ]" || cat "$work/err"
check "both pages of time entries fetched" "grep -q 'time_entries?per_page=2000\$' '$work/requests.log' && grep -q 'time_entries?page=2&per_page=2000' '$work/requests.log'"
check "a first run fetches everything (no updated_since)" "! grep -q updated_since '$work/requests.log'"
check "the token is never printed" "! grep -rq tok-not-a-real-secret '$work/out' '$work/err'"
for s in users clients projects tasks time-entries invoices expenses estimates invoice-payments user-cost-rates \
         project-task-assignments project-user-assignments; do
  check "$s: the synced records equal the fixture's" "[ \"\$(q '$m' harvest $s)\" = \"\$(q '$work/fixture' harvest $s)\" ]"
done
check "payments asked for per invoice, cost rates per user, with no updated_since" "grep -q 'invoices/9001/payments?per_page=2000\$' '$work/requests.log' && grep -q 'invoices/9002/payments?per_page=2000\$' '$work/requests.log' && grep -q 'users/11/cost_rates?per_page=2000\$' '$work/requests.log' && grep -q 'users/12/cost_rates?per_page=2000\$' '$work/requests.log'"
check "payment gateway flattened, parent ids added, user slug on cost rates" "git -C '$m' show harvest:invoice-payments/9001/8102.toml | grep -qx 'payment_gateway_name = \"Example Pay\"' && git -C '$m' cat-file -e harvest:user-cost-rates/ana-lima/7102.toml"
check "nested objects flattened (project_id), arrays kept (line_items)" "q '$m' harvest invoices | jq -e '.[0].line_items[0].project_id == 101' >/dev/null"
check "null fields dropped" "q '$m' harvest time-entries | jq -e 'map(select(.id == 5004)) | .[0] | (has(\"cost_rate\") or has(\"external_reference\")) | not' >/dev/null"
check "user slugs derived for new users, and carried on their entries" "git -C '$m' cat-file -e harvest:users/ana-lima.toml && git -C '$m' cat-file -e harvest:time-entries/ana-lima/2026/03/02/5001.toml"
check "the mirror validates" "grep -q 'run recorded: 2026-05-01T120000Z' '$work/out'"
runs=$(q "$m" harvest export-runs)
check "one run record: full, counts fetched and changed" "jq -e 'length == 1 and .[0].mode == \"full\" and .[0].fetched.time_entries == 10 and .[0].changed[\"time-entries\"] == 10 and .[0].api_total_entries.time_entries == 10 and (.[0] | has(\"updated_since\") | not)' <<<'$runs' >/dev/null"
check "the run record counts the child resources" "jq -e '.[0].fetched[\"invoices/payments\"] == 3 and .[0].api_total_entries[\"users/cost_rates\"] == 3 and .[0].changed[\"user-cost-rates\"] == 3' <<<'$runs' >/dev/null"

echo "== 3. second sync: watermark, nothing changes"
before=$(commits); : > "$work/requests.log"
HARVEST_SYNC_CLOCK=2026-05-01T13:00:00Z run; rc=$?
check "exit 0" "[ $rc -eq 0 ]"
check "updated_since is the last start less 300 seconds, on all eight lists" "[ \$(grep -c 'per_page=2000&updated_since=2026-05-01T11:55:00Z\$' '$work/requests.log') -eq 8 ]"
check "assignments and child lists never carry updated_since" "grep -q '/task_assignments?per_page=2000\$' '$work/requests.log' && grep -q '/user_assignments?per_page=2000\$' '$work/requests.log' && ! grep -E '(_assignments|/payments|/cost_rates)\\?' '$work/requests.log' | grep -q updated_since"
check "only the run record was committed" "[ \$(commits) -eq \$((before + 1)) ]"
runs=$(q "$m" harvest export-runs)
check "the run record keeps updated_since and changed nothing" "jq -e '.[1].mode == \"since\" and .[1].updated_since == \"2026-05-01T11:55:00Z\" and ([.[1].changed[]] | add) == 0' <<<'$runs' >/dev/null"
: > "$work/requests.log"
HARVEST_SYNC_CLOCK=2026-05-01T14:00:00Z run --margin 60
check "--margin sets the safety margin" "grep -q 'updated_since=2026-05-01T12:59:00Z' '$work/requests.log'"

echo "== 4. a changed record updates in place; a moved one leaves its old path"
jq -c 'if .id == 5001 then .notes = "Sample work, revised" | .updated_at = "2026-05-02T09:00:00Z"
       elif .id == 5010 then .spent_date = "2026-03-09" else . end' "$work/te.raw" > "$work/te2.raw"
sed -n 1,6p "$work/te2.raw" | page time_entries 1 2 10
sed -n 7,10p "$work/te2.raw" | page time_entries 2 "" 10
files_before=$(git -C "$m" ls-tree -r --name-only harvest -- time-entries/ | wc -l)
HARVEST_SYNC_CLOCK=2026-05-02T12:00:00Z run; rc=$?
check "exit 0" "[ $rc -eq 0 ]"
check "the changed entry updated at the same path" "git -C '$m' show harvest:time-entries/ana-lima/2026/03/02/5001.toml | grep -qx 'notes = \"Sample work, revised\"'"
check "the moved entry is at its new path only" "git -C '$m' cat-file -e harvest:time-entries/ben-okafor/2026/03/09/5010.toml && ! git -C '$m' cat-file -e harvest:time-entries/ben-okafor/2026/03/06/5010.toml 2>/dev/null"
check "no record added or lost" "[ \$(git -C '$m' ls-tree -r --name-only harvest -- time-entries/ | wc -l) -eq $files_before ]"
check "reported: changed 2, moved 1" "grep -qx 'time-entries: fetched 10, changed 2, moved 1' '$work/out'"

jq -c 'if .id == 7103 then .amount = 65.0 else . end' "$work/user-cost-rates.12.raw" | page users/12/cost_rates 1 "" 1 cost_rates
HARVEST_SYNC_CLOCK=2026-05-02T13:00:00Z run; rc=$?
check "a changed cost rate updates in place" "[ $rc -eq 0 ] && grep -qx 'user-cost-rates: fetched 3, changed 1, moved 0' '$work/out' && git -C '$m' show harvest:user-cost-rates/ben-okafor/7103.toml | grep -qE '^amount = 65(\\.0)?$'"

jq -c 'if .id == 4002 then .hourly_rate = 145.0 else . end' "$work/user_assignments.raw" | page user_assignments 1 "" 2
HARVEST_SYNC_CLOCK=2026-05-02T14:00:00Z run; rc=$?
check "a changed assignment rate updates in place" "[ $rc -eq 0 ] && grep -qx 'project-user-assignments: fetched 2, changed 1, moved 0' '$work/out' && git -C '$m' show harvest:project-user-assignments/102/4002.toml | grep -qE '^hourly_rate = 145(\.0)?$'"

echo "== 5. --dry-run"
jq -c 'if .id == 5002 then .notes = "Dry" else . end' "$work/te2.raw" | sed -n 1,6p | page time_entries 1 2 10
before=$(head)
HARVEST_SYNC_CLOCK=2026-05-03T12:00:00Z run --dry-run; rc=$?
check "exit 0" "[ $rc -eq 0 ]"
check "says what would change" "grep -qx 'time-entries: fetched 10, would change 1, would move 0' '$work/out' && grep -q 'nothing was written' '$work/out'"
check "nothing written" "[ \"\$(head)\" = '$before' ]"

echo "== 6. a bad status stops the run"
echo 500 > "$work/api/clients/page-1.status"
HARVEST_SYNC_CLOCK=2026-05-03T12:00:00Z run; rc=$?
check "exit 1" "[ $rc -eq 1 ]"
check "names the resource and the status" "grep -q 'GET /clients (page 1) returned HTTP 500' '$work/err'"
check "nothing written" "[ \"\$(head)\" = '$before' ]"
rm "$work/api/clients/page-1.status"
echo 429 > "$work/api/time_entries/page-2.status"
HARVEST_SYNC_CLOCK=2026-05-03T12:00:00Z run; rc=$?
check "a 429 on a later page also stops it, writing nothing" "[ $rc -eq 1 ] && [ \"\$(head)\" = '$before' ]"
rm "$work/api/time_entries/page-2.status"
echo 500 > "$work/api/invoices/9001/payments/page-1.status"
HARVEST_SYNC_CLOCK=2026-05-03T12:00:00Z run; rc=$?
check "a bad status on a child resource stops it too, writing nothing" "[ $rc -eq 1 ] && grep -q 'GET /invoices/9001/payments (page 1) returned HTTP 500' '$work/err' && [ \"\$(head)\" = '$before' ]"
rm "$work/api/invoices/9001/payments/page-1.status"

echo "== 7. a record that breaks a vendor contract"
jq -c 'if .id == 5002 then .hours = "2.5" else . end' "$work/te2.raw" | sed -n 1,6p | page time_entries 1 2 10
runs_before=$(q "$m" harvest export-runs | jq length)
HARVEST_SYNC_CLOCK=2026-05-04T12:00:00Z run; rc=$?
check "exit 1" "[ $rc -eq 1 ]"
check "says the mirror no longer validates" "grep -q 'no longer validates' '$work/err'"
check "no run record, so the next run fetches the window again" "[ \$(q '$m' harvest export-runs | jq length) -eq $runs_before ]"
git -C "$m" update-ref refs/heads/harvest "$before"

echo "== 8. --reconcile"
sed -n 1,6p "$work/te2.raw" | page time_entries 1 2 9
sed -n 7,10p "$work/te2.raw" | grep -v '"id":5008' | page time_entries 2 "" 9
: > "$work/requests.log"
run --reconcile time-entries --from 2026-03-01 --to 2026-03-31; rc=$?
check "exit 1: the mirror holds a record Harvest no longer returns" "[ $rc -eq 1 ]"
check "lists it by id" "grep -qx 'in the mirror but no longer returned by Harvest: 1' '$work/out' && grep -qx '  5008' '$work/out'"
check "asked for the window, not updated_since" "grep -q 'from=2026-03-01&to=2026-03-31' '$work/requests.log' && ! grep -q updated_since '$work/requests.log'"
check "and deleted nothing" "[ \"\$(head)\" = '$before' ]"
run --reconcile time-entries --from 2026-03-04 --to 2026-03-04; rc=$?
check "a narrower window is named in the report" "grep -q '^time-entries with spent_date from 2026-03-04 to 2026-03-04: ' '$work/out'"
run --reconcile clients; rc=$?
check "an undated sheet is listed whole" "[ $rc -eq 0 ] && grep -qx 'clients: 1 in Harvest, 1 in the mirror' '$work/out'"


echo "== 9. --reconcile --remove"
run --remove; rc=$?
check "--remove without --reconcile is a usage error" "[ $rc -eq 2 ]"
mkdir -p "$work/api/time_entries/5008"; echo 200 > "$work/api/time_entries/5008/page-1.status"
run --reconcile time-entries --from 2026-03-01 --to 2026-03-31 --remove; rc=$?
check "a record Harvest still has by id is kept and named" "[ $rc -eq 0 ] && grep -q '^kept 5008: ' '$work/out' && [ \"\$(head)\" = '$before' ]" || cat "$work/err"
echo 500 > "$work/api/time_entries/5008/page-1.status"
run --reconcile time-entries --from 2026-03-01 --to 2026-03-31 --remove; rc=$?
check "any other status stops it, removing nothing" "[ $rc -eq 1 ] && [ \"\$(head)\" = '$before' ]"
rm -r "$work/api/time_entries/5008"
run --reconcile time-entries --from 2026-03-01 --to 2026-03-31 --remove; rc=$?
check "a record Harvest answers 404 for is removed, in one commit" "[ $rc -eq 0 ] && grep -qx 'removed from the mirror: 1' '$work/out' && [ \"\$(git -C '$m' diff --name-status '$before' harvest)\" = \"\$(printf 'D\ttime-entries/ben-okafor/2026/03/05/5008.toml')\" ]" || cat "$work/err"
page task_assignments 1 "" 1 < <(sed -n 1p "$work/task_assignments.raw")
run --reconcile project-task-assignments --remove; rc=$?
check "assignments are covered too, asked for under their project" "[ $rc -eq 0 ] && ! git -C '$m' cat-file -e harvest:project-task-assignments/101/3002.toml 2>/dev/null && grep -q 'projects/101/task_assignments/3002\$' '$work/requests.log'" || cat "$work/err"
page task_assignments 1 "" 0 < /dev/null; now=$(head)
run --reconcile project-task-assignments --remove; rc=$?
check "an empty answer removes nothing" "[ $rc -eq 1 ] && [ \"\$(head)\" = '$now' ]"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

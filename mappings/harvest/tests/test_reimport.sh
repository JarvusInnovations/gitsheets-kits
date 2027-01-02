#!/usr/bin/env bash
# Test: the Harvest mapping on an invented mirror, and a re-import after a rename.
#
#   mappings/harvest/tests/test_reimport.sh
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" \
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" mappings/harvest/tests/test_reimport.sh
#
# 1. map and load tests/fixture (committed as a mirror repository): records
#    validate, hours become whole minutes, running, zero and sub-minute
#    entries are skipped, no Rate records are derived from stamps, billed
#    entries carry the rate Harvest stamped on them and unbilled ones do not,
#    entries name their invoice and no line names entries
# 1. (also) project billing (methods, fee, budgets, x_harvest kept) and
#    today's rates as the starting price list: active projects only, no
#    starts_on (since always), use_default_rates honoured
# 7. re-import after a rate changed: a new rate from the export run's date,
#    the old one kept
# 1. (also) cost rates: amounts in cents, the dated cost history on each
#    person, the rate outcomes in report.json, check_rates; payments are not
#    mapped
# 2. the invoice back-test: the mapped invoice and the credit note equal
#    Harvest's to the cent
# 3. mapping twice gives byte-identical output
# 4. --negative-hours refuse leaves negative entries out and lists them
# 5. a mirror that does not validate is refused, and nothing is written;
#    without a company record no cost rate is mapped
# 5c. each project's task list, from the active task assignments
# 6. rename a project and the client in the mirror and import again into a
#    workspace holding the same records: every id and path is unchanged, the
#    renamed records carry the new names, nothing is duplicated; load.sh
#    refuses to load over existing repositories
#    (test_import.sh has what an import does with edits made in the workspace)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
map="$here/../harvest_to_timesheet.py"
load="$here/../load.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
ids() { ( cd "$1" && find . \( -path ./.git -o -path ./.sync \) -prune -o -name '*.toml' -print | grep -v '^./.gitsheets' | sort ); }
r() { jq -r "$1" "$work/a/report.json"; }
ts="$work/a/repo/time-entries"

cp -R "$here/fixture" "$work/mirror"
( cd "$work/mirror" && git init -q -b main && git add -A && git commit -q -m mirror )

echo "== 1. map and load"
python3 -I "$map" "$work/mirror" "$work/a" > "$work/a.out"
"$load" "$work/a" > /dev/null
check "five sheets and the ledger loaded" "[ -f '$work/a/repo/projects/website-rebuild.toml' ] && [ -f '$work/a/ledger/invoices/acme-corporation/2026-014.toml' ]"
check "the mirror was validated first" "[ \"\$(r '.mirror.validation[0]')\" = 'time-entries: 10 records, 10 valid, 0 invalid' ]"
check "seven of ten entries mapped" "[ \"\$(r '.time_entries.mapped')\" = 7 ]"
check "running timer skipped" "[ \"\$(r '.time_entries.skipped.timer_running')\" = 1 ] && [ ! -e '$ts/ana-lima/2026/03/04' ]"
check "zero hours skipped" "[ \"\$(r '.time_entries.skipped.zero_hours')\" = 1 ]"
check "under half a minute skipped" "[ \"\$(r '.time_entries.skipped.rounds_to_zero_minutes')\" = 1 ]"
check "hours become minutes" "grep -qx 'minutes = 150' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "half a minute rounds up" "grep -qx 'minutes = 11' '$ts/ana-lima/2026/03/05/harvest-5007.toml'"
check "negative hours carried, half a minute away from zero" "grep -qx 'minutes = -11' '$ts/ana-lima/2026/03/05/harvest-5006.toml'"
check "over 24 hours carried and counted" "grep -qx 'minutes = 1530' '$ts/ben-okafor/2026/03/06/harvest-5009.toml' && [ \"\$(r '.issues.over_24_hours')\" = 1 ]"
check "minutes total equals raw hours x 60, no net drift" "[ \"\$(r '.time_entries.mapped_minutes')\" = 1995 ] && [ \"\$(r '.time_entries.rounding_drift_net_minutes')\" = '0.000' ] && [ \"\$(r '.time_entries.rounding_drift_abs_minutes')\" = '1.000' ]"
check "rounded_hours is not carried" "! grep -rq rounded_hours '$ts'"
check "billed by hand: billed, no invoice" "grep -qx 'billed = true' '$ts/ana-lima/2026/03/05/harvest-5007.toml' && ! grep -q '^invoice' '$ts/ana-lima/2026/03/05/harvest-5007.toml' && [ \"\$(r '.issues.billed_without_invoice')\" = 1 ]"
check "no Rate records derived from stamps: only today's configured rates" "! grep -q rate_check '$work/a/report.json' && [ \"\$(r '.output.rates')\" = 4 ] && ! grep -q '@' <(jq -r .origin '$work/a/rates.jsonl') && ! grep -q starts_on '$work/a/rates.jsonl'"
rt="$work/a/repo/rates"
check "billed by task: each task assignment's rate, active or not, scope project and task" "grep -qx 'amount = 16000' '$rt/harvest-p101-t201.toml' && grep -qx 'task = \"design\"' '$rt/harvest-p101-t201.toml' && grep -qx 'amount = 15000' '$rt/harvest-p101-t202.toml'"
check "billed by person: use_default_rates takes the user's default rate, otherwise the assignment's" "grep -qx 'amount = 17500' '$rt/harvest-p102-u11.toml' && grep -qx 'amount = 14000' '$rt/harvest-p102-u12.toml' && grep -qx 'person = \"ben-okafor\"' '$rt/harvest-p102-u12.toml'"
check "starting rates apply since always (no starts_on) and name the vendor record" "! grep -q starts_on '$rt/harvest-p102-u12.toml' && grep -qx 'origin = \"harvest:projects/102/user_assignments/4002\"' '$rt/harvest-p102-u12.toml'"
check "an archived project gets no rates, counted" "[ ! -e '$rt/harvest-p103.toml' ] && [ \"\$(r '.issues.starting_rates_skipped_archived_project')\" = 1 ]"
check "unbilled time on active projects gets one starting rate each" "[ \"\$(jq -c '.rate_lookup.billable_rate_on_active_projects' '$work/a/report.json')\" = '{\"ambiguous\":0,\"none\":0,\"one\":2}' ]"
pj="$work/a/repo/projects"
check "bill_by Tasks and People map to hourly; a monthly hour budget becomes minutes" "grep -qx 'method = \"hourly\"' '$pj/website-rebuild.toml' && grep -qx 'method = \"hourly\"' '$pj/support.toml' && grep -qx 'minutes = 2430' '$pj/support.toml' && grep -qx 'period = \"month\"' '$pj/support.toml'"
check "a fixed fee with its fee and a cost budget, in the company's currency; bill_by kept in x_harvest" "grep -qx 'method = \"fixed_fee\"' '$pj/brand-refresh.toml' && [ \"\$(grep -cx 'amount = 800000' '$pj/brand-refresh.toml')\" = 2 ] && grep -qx 'bill_by = \"Project\"' '$pj/brand-refresh.toml' && grep -qx 'budget_by = \"project_cost\"' '$pj/brand-refresh.toml'"
check "a billed entry carries its stamped rate unchanged, in cents, in the client's currency" "grep -qx '\[billed_rate\]' '$ts/ana-lima/2026/03/02/harvest-5001.toml' && grep -qx 'amount = 16000' '$ts/ana-lima/2026/03/02/harvest-5001.toml' && grep -qx 'currency = \"USD\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "billed by hand, with a stamp: the rate is carried too" "grep -qx 'amount = 17500' '$ts/ana-lima/2026/03/05/harvest-5007.toml'"
check "a stamp on an unbilled entry is not carried, and counted" "! grep -q billed_rate '$ts/ana-lima/2026/03/05/harvest-5006.toml' && [ \"\$(r '.issues.stamped_rate_on_unbilled_entry_not_carried')\" = 1 ] && [ \"\$(r '.issues.billed_rate_carried')\" = 4 ]"
check "no invoice line names time entries (Harvest never says which line)" "! grep -q time_entries '$work/a/invoices.jsonl' && ! grep -rq unattributed '$work/a/ledger/invoices'"
check "the credit note maps, kind credit, negative line and total" "grep -qx 'kind = \"credit\"' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && grep -qx 'total = -25000' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && grep -qx 'amount = -25000' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && ! grep -q '^credits' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && [ \"\$(r '.issues.invoice_credit_notes_mapped')\" = 1 ]"
check "every entry carries the billing extension" "[ \$(grep -rlx 'billed = \(true\|false\)' '$ts' | wc -l) -eq 7 ]"
check "entries name the ledger invoice" "grep -q '^invoice = \"2026-014\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "approval state kept as an extension" "grep -q '^approval_status = \"approved\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
cu="$work/a/ledger/customers/acme-corporation.toml"
check "one customer per client, same key, with active and currency; the client names no customer" "grep -qx 'active = true' '$cu' && grep -qx 'currency = \"USD\"' '$cu' && grep -qx 'origin = \"harvest:clients/1\"' '$cu' && ! grep -q '^customer' '$work/a/repo/clients/acme-corporation.toml'"
check "Harvest's free-text address kept in x_harvest, not parsed into billing_address" "grep -A3 '^\[x_harvest\]' '$cu' | grep -q 'Example Street' && ! grep -q billing_address '$cu'"
check "the imported ledger and timesheet pass check_billing" "python3 -I '$here/../../../tools/check_billing.py' '$work/a/repo' '$work/a/ledger' | tail -1 | grep -qx 'billing: ok'"
check "payments stay in the mirror: none mapped, none loaded" "[ \"\$(r '.output | has(\"payments\")')\" = false ] && [ ! -e '$work/a/payments.jsonl' ] && [ ! -e '$work/a/ledger/payments' ] && [ ! -e '$work/a/ledger/.gitsheets/payments.toml' ]"
ppl="$work/a/repo/people"
check "no cost-rates sheet: the history is on each person" "[ ! -e '$work/a/repo/cost-rates' ] && [ ! -e '$work/a/cost-rates.jsonl' ] && [ \"\$(grep -c '^\[\[cost_rates\]\]$' '$ppl/ana-lima.toml')\" = 2 ] && [ \"\$(grep -c '^\[\[cost_rates\]\]$' '$ppl/ben-okafor.toml')\" = 1 ]"
check "cost rates keep Harvest's dated history" "grep -qx 'ends_on = \"2026-03-03\"' '$ppl/ana-lima.toml' && grep -qx 'starts_on = \"2026-03-04\"' '$ppl/ana-lima.toml' && ! grep -q '_on = ' '$ppl/ben-okafor.toml'"
check "cost rates in cents, in the company's currency, with their origin" "grep -qx 'amount = 8500' '$ppl/ana-lima.toml' && grep -qx 'currency = \"USD\"' '$ppl/ana-lima.toml' && grep -qx 'origin = \"harvest:users/11/cost_rates/7102\"' '$ppl/ana-lima.toml'"
check "cost history gives back four stamps, differs from one, two entries unstamped" "[ \"\$(r '.issues.cost_check_matches_snapshot')\" = 4 ] && [ \"\$(r '.issues.cost_check_differs_from_snapshot')\" = 1 ] && [ \"\$(r '.issues.cost_check_unstamped_has_cost_rate')\" = 2 ]"
check "rates: 4 billed entries with their rate on the entry, 2 unbilled with one starting rate, 7 cost rates" "[ \"\$(jq -c '.rate_lookup | [.billed_entries, .billed_rate.line, .billed_rate.entry, .billed_rate.unknown, .unbilled_billable_entries, .billable_rate.none, .cost_rate.one, .cost_rate.none, .cost_rate.ambiguous, .people_with_cost_rates, .cost_rate_items]' '$work/a/report.json')\" = '[4,0,4,0,2,0,7,0,0,2,3]' ]"
check "check_rates on the import agrees with the report" "python3 -I '$here/../../../tools/check_rates.py' '$work/a/repo' --ledger '$work/a/ledger' | grep -qx 'billed rate (billed entries): invoice line 0, entry 4, unknown 0'"
out=$("$here/../compare.sh" "$work/a")
check "compare: rollups fresh and no drift" "grep -q '^result: fresh' <<<\"\$out\" && grep -qE '^total +10 +7 +1995(\\.0+)? +7 +1995 +0$' <<<\"\$out\""

echo "== 2. invoice back-test"
out=$(python3 -I "$here/../backtest_invoices.py" "$work/a/repo" "$work/a/ledger" --mirror "$work/mirror" --all)
check "both mapped invoices, the credit note too, equal Harvest's to the cent" "grep -q 'total matches to the cent: *2 (100%)' <<<\"\$out\" && grep -q 'with any mismatch: *0 (0%)' <<<\"\$out\" && grep -q 'credit notes matching to the cent: 1 of 1' <<<\"\$out\""
check "the invoice drafted exactly from its time entries at their billed rates; the credit note not drafted" "grep -q 'exact total from time x rate: *1 (50%)' <<<\"\$out\" && grep -q 'billed entries with no known rate: 0' <<<\"\$out\" && grep -q 'credit notes (not drafted): *1 (50%)' <<<\"\$out\""

echo "== 3. deterministic"
python3 -I "$map" "$work/mirror" "$work/b" > /dev/null
check "same mirror, same output" "diff -r -x repo -x ledger '$work/a' '$work/b' >/dev/null"

echo "== 4. --negative-hours refuse"
python3 -I "$map" "$work/mirror" "$work/n" --negative-hours refuse > /dev/null 2>"$work/n.err"
check "negative entry left out and listed by id" \
  "[ \"\$(jq -c '.time_entries.refused_negative_hours_ids' '$work/n/report.json')\" = '[5006]' ] && ! grep -q 'harvest-5006' '$work/n/time-entries.jsonl'"
check "and said so" "grep -q 'refused 1 negative-hour' '$work/n.err'"

echo "== 5. an invalid mirror is refused"
cp -R "$work/mirror" "$work/bad"
sed -i 's/^hours = 2.5$/hours = "2.5"/' "$work/bad/time-entries/ana-lima/2026/03/02/5001.toml"
( cd "$work/bad" && git commit -q -am broken )
if python3 -I "$map" "$work/bad" "$work/x" > /dev/null 2>"$work/x.err"; then rc=0; else rc=$?; fi
check "exit non-zero" "[ $rc -ne 0 ]"
check "says why" "grep -q 'refused: the mirror does not validate' '$work/x.err'"
check "wrote nothing" "[ ! -e '$work/x' ]"

echo "== 5b. no company record: no currency for cost rates"
cp -R "$work/mirror" "$work/nocompany"
( cd "$work/nocompany" && git rm -q -r company .gitsheets/company.toml && git commit -q -m "no company" )
python3 -I "$map" "$work/nocompany" "$work/nc" > /dev/null
check "cost rates are not mapped, and counted" "[ \"\$(jq '.issues.cost_rate_without_account_currency' '$work/nc/report.json')\" = 3 ] && ! grep -q cost_rates '$work/nc/people.jsonl'"
check "every entry then has no cost rate" "[ \"\$(jq '.rate_lookup.cost_rate.none' '$work/nc/report.json')\" = 7 ]"

echo "== 5c. task lists from task assignments"
check "a project lists its active assignment's task and not the archived one's; one with none has no list" "[ \"\$(jq -c '[.id, .tasks]' '$work/a/projects.jsonl' | tr '\n' ' ')\" = '[\"brand-refresh\",null] [\"support\",null] [\"website-rebuild\",[\"design\"]] ' ] && [ \"\$(r '.issues.task_assignment_inactive_not_listed')\" = 1 ] && [ \"\$(r '.issues.project_with_task_list')\" = 1 ]"
check "the loaded project holds it" "grep -qx 'tasks = \[\"design\"\]' '$pj/website-rebuild.toml'"
cp -R "$work/mirror" "$work/lists"
( cd "$work/lists/project-task-assignments" && mkdir 102
  # assign <id> <task>: an active assignment to project 102, its task ids not in the order of their names
  assign() { sed "s/^id = .*/id = $1/; s/^project_id = .*/project_id = 102/; s/^task_id = .*/task_id = $2/" 101/3001.toml > 102/$1.toml; }
  assign 3003 202; assign 3004 201; assign 3005 999; assign 3006 202
  cd "$work/lists" && git add -A && git commit -q -m "more assignments" )
python3 -I "$map" "$work/lists" "$work/l" > /dev/null
check "a list is sorted, each task once, without a task the mirror does not hold" "[ \"\$(jq -c 'select(.id == \"support\") | .tasks' '$work/l/projects.jsonl')\" = '[\"design\",\"development\"]' ] && [ \"\$(jq '.issues.task_assignment_task_missing' '$work/l/report.json')\" = 1 ]"

echo "== 6. re-import after a rename"
"$load" "$work/a" > /dev/null 2>"$work/load.err" && rc=0 || rc=$?
check "load.sh refuses repositories that exist, and points at import" "[ $rc -eq 2 ] && grep -q 'sync/run.py import' '$work/load.err'"
# One workspace holding both kits' sheets and the records loaded above.
ws="$work/ws"
mkdir "$ws"
cp -R "$work/a/repo/." "$ws/"; rm -rf "$ws/.git"
( cd "$work/a/ledger" && tar cf - --exclude=.git . ) | ( cd "$ws" && tar xf - )
( cd "$ws" && git init -q -b data && git add -A && git commit -q -m "first load" )
first=$(git -C "$work/mirror" rev-parse HEAD)
import() { python3 -I "$here/../../../sync/run.py" import harvest "$ws" --source harvest "$@" > "$work/import.out" && git -C "$ws" reset -q --hard; }
sed -i 's/^name = "Website rebuild"$/name = "Website relaunch"/' "$work/mirror/projects/1/101.toml"
sed -i 's/^name = "Acme Corporation"$/name = "Acme Holdings"/' "$work/mirror/clients/1.toml"
( cd "$work/mirror" && git commit -q -am renamed )
before=$(ids "$ws")
import --mirror-repo "$work/mirror" --mirror main --base "$first"
check "no record moved or was added" "[ \"\$(ids '$ws')\" = \"\$before\" ]"
check "renamed project kept its id, with the new name" \
  "grep -q '^name = \"Website relaunch\"' '$ws/projects/website-rebuild.toml'"
check "renamed client kept its id, with the new name, and so did its customer" \
  "grep -q '^name = \"Acme Holdings\"' '$ws/clients/acme-corporation.toml' && grep -q '^name = \"Acme Holdings\"' '$ws/customers/acme-corporation.toml'"
check "time entries still point at the same project" \
  "grep -q '^project = \"website-rebuild\"' '$ws/time-entries/ana-lima/2026/03/02/harvest-5001.toml'"
check "only the three renamed records changed" "grep -q '^total: 0 added, 3 updated, 0 merged, 0 deleted, 0 moved, ' '$work/import.out'"
check "unchanged starting rates are not duplicated on re-import" "[ \"\$(ls '$ws/rates' | wc -l)\" = 4 ]"

echo "== 7. re-import after a rate changed"
sed -i 's/^hourly_rate = 140.0$/hourly_rate = 145.0/' "$work/mirror/project-user-assignments/102/4002.toml"
( cd "$work/mirror" && git commit -q -am repriced )
import --mirror-repo "$work/mirror" --mirror main
rt="$ws/rates"
check "a changed rate gets a new record from the export run's date; the old one is kept" "grep -qx 'amount = 14500' '$rt/harvest-p102-u12-20260425.toml' && grep -qx 'starts_on = \"2026-04-25\"' '$rt/harvest-p102-u12-20260425.toml' && grep -qx 'amount = 14000' '$rt/harvest-p102-u12.toml' && [ \"\$(ls '$rt' | wc -l)\" = 5 ]"
check "time before the change keeps the old rate: one rate each, none ambiguous" "python3 -I '$here/../../../tools/check_rates.py' '$ws' | grep -qx 'billable rate (billable entries not yet billed): one 2, none 0, ambiguous 0'"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

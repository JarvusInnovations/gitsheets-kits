#!/usr/bin/env bash
# Test: the Harvest mapping on an invented mirror, and a re-import after a rename.
#
#   mappings/harvest/tests/test_reimport.sh
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" \
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" mappings/harvest/tests/test_reimport.sh
#
# 1. map and load tests/fixture (committed as a mirror repository): records
#    validate, hours become whole minutes, running, zero and sub-minute
#    entries are skipped, the rates reproduce every stamped entry's rate and
#    invent none, entries name their invoice and no line names entries
# 1. (also) payments and cost rates: amounts in cents, dated cost history,
#    the lookup outcomes in report.json, check_payments and check_rates
# 2. the invoice back-test: the mapped invoice and the credit note equal
#    Harvest's to the cent; every invoice's payments equal what Harvest says
#    was paid, and a missing payment is counted by kind
# 3. mapping twice gives byte-identical output
# 4. --negative-hours refuse leaves negative entries out and lists them
# 5. a mirror that does not validate is refused, and nothing is written;
#    without a company record no cost rate is mapped
# 6. rename a project and the client in a copy of the mirror, map again with
#    --existing, load into the same repositories: every id and path is
#    unchanged, the renamed records carry the new names, nothing is duplicated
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
ids() { ( cd "$1" && find . -path ./.git -prune -o -name '*.toml' -print | grep -v '^./.gitsheets' | sort ); }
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
check "every stamped entry's rate reproduced" "[ \"\$(r '.issues.rate_check_matches_snapshot')\" = 5 ]"
check "no rate invented for an unstamped billable entry" "[ \"\$(r '.issues.rate_check_unstamped_billable_left_unpriced')\" = 1 ] && [ \"\$(r '.issues.rate_check_unstamped_billable_priced_by_resolution // 0')\" = 0 ]"
check "no invoice line names time entries (Harvest never says which line)" "! grep -q time_entries '$work/a/invoices.jsonl' && ! grep -rq unattributed '$work/a/ledger/invoices'"
check "the credit note maps, kind credit, negative line and total" "grep -qx 'kind = \"credit\"' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && grep -qx 'total = -25000' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && grep -qx 'amount = -25000' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && ! grep -q '^credits' '$work/a/ledger/invoices/acme-corporation/2026-015.toml' && [ \"\$(r '.issues.invoice_credit_notes_mapped')\" = 1 ]"
check "every entry carries the billing extension" "[ \$(grep -rlx 'billed = \(true\|false\)' '$ts' | wc -l) -eq 7 ]"
check "entries name the ledger invoice" "grep -q '^invoice = \"2026-014\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "approval state kept as an extension" "grep -q '^approval_status = \"approved\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "the imported ledger and timesheet pass check_billing" "python3 -I '$here/../../../tools/check_billing.py' '$work/a/repo' '$work/a/ledger' | tail -1 | grep -qx 'billing: ok'"
pay="$work/a/ledger/payments"
check "every payment of a mapped invoice mapped, on its ledger invoice" "[ \"\$(r '.output.payments')\" = 3 ] && [ -f '$pay/2026-014/harvest-8101.toml' ] && [ -f '$pay/2026-015/harvest-8103.toml' ]"
check "payment amounts in cents, in the invoice's currency, paid_on and recorded_at" "grep -qx 'amount = 6875' '$pay/2026-014/harvest-8102.toml' && grep -qx 'currency = \"USD\"' '$pay/2026-014/harvest-8102.toml' && grep -qx 'paid_on = \"2026-04-20\"' '$pay/2026-014/harvest-8102.toml' && grep -qx 'recorded_at = \"2026-04-20T14:00:00Z\"' '$pay/2026-014/harvest-8102.toml'"
check "gateway becomes method, transaction id becomes reference" "grep -qx 'method = \"Example Pay\"' '$pay/2026-014/harvest-8102.toml' && grep -qx 'reference = \"txn-example-0001\"' '$pay/2026-014/harvest-8102.toml'"
check "money paid back on the credit note is negative" "grep -qx 'amount = -25000' '$pay/2026-015/harvest-8103.toml' && [ \"\$(r '.issues.payment_negative_amount')\" = 1 ]"
check "who recorded it stays in x_harvest" "grep -q '^recorded_by = ' '$pay/2026-014/harvest-8101.toml' && ! grep -q '^recorded_by' '$work/a/ledger/.gitsheets/contracts/gitsheets.io/ledger/payment/v1.toml'"
check "the imported ledger passes check_payments: both invoices settled" "python3 -I '$here/../../../tools/check_payments.py' '$work/a/ledger' | grep -qx 'sent invoices: 2: settled 2, outstanding 0, overpaid 0'"
cr="$work/a/repo/cost-rates"
check "cost rates keep Harvest's dated history" "grep -qx 'ends_on = \"2026-03-03\"' '$cr/ana-lima/harvest-7101.toml' && grep -qx 'starts_on = \"2026-03-04\"' '$cr/ana-lima/harvest-7102.toml' && ! grep -q '_on = ' '$cr/ben-okafor/harvest-7103.toml'"
check "cost rates in cents, in the company's currency" "grep -qx 'amount = 8500' '$cr/ana-lima/harvest-7102.toml' && grep -qx 'currency = \"USD\"' '$cr/ana-lima/harvest-7102.toml'"
check "cost history gives back four stamps, differs from one, two entries unstamped" "[ \"\$(r '.issues.cost_check_matches_snapshot')\" = 4 ] && [ \"\$(r '.issues.cost_check_differs_from_snapshot')\" = 1 ] && [ \"\$(r '.issues.cost_check_unstamped_has_cost_rate')\" = 2 ]"
check "lookup: 5 of 6 billable entries get one billable and one cost rate; 1 none; none ambiguous" "[ \"\$(jq -c '.rate_lookup | [.billable_rate.one, .billable_rate.none, .billable_rate.ambiguous, .cost_rate.one, .cost_rate.none, .cost_rate.ambiguous, .billable_entries_with_one_billable_and_one_cost_rate]' '$work/a/report.json')\" = '[5,1,0,7,0,0,5]' ]"
check "check_rates on the import agrees with the report" "python3 -I '$here/../../../tools/check_rates.py' '$work/a/repo' | grep -qx 'billable rate (billable entries): one 5, none 1, ambiguous 0'"
out=$("$here/../compare.sh" "$work/a")
check "compare: rollups fresh and no drift" "grep -q '^result: fresh' <<<\"\$out\" && grep -qE '^total +10 +7 +1995(\\.0+)? +7 +1995 +0$' <<<\"\$out\""

echo "== 2. invoice back-test"
out=$(python3 -I "$here/../backtest_invoices.py" "$work/a/repo" "$work/a/ledger" --mirror "$work/mirror" --all)
check "both mapped invoices, the credit note too, equal Harvest's to the cent" "grep -q 'total matches to the cent: *2 (100%)' <<<\"\$out\" && grep -q 'with any mismatch: *0 (0%)' <<<\"\$out\" && grep -q 'credit notes matching to the cent: 1 of 1' <<<\"\$out\""
check "the invoice drafted from its time entries exactly; the credit note not drafted" "grep -q 'exact total from time x rate: *1 (50%)' <<<\"\$out\" && grep -q 'credit notes (not drafted): *1 (50%)' <<<\"\$out\""

check "payments: every invoice's paid amount agrees with Harvest's to the cent" "grep -q 'paid amount agrees to the cent: *2 (100%)' <<<\"\$out\" && grep -q '3 of 3 Harvest payments mapped' <<<\"\$out\""
check "payments: Harvest's paid state is settled in the ledger" "grep -qx '    paid -> settled: 2' <<<\"\$out\""
check "payments: the report names no invoice, payment or amount" "! grep -qE '2026-01[45]|harvest-81|8101|1068|6875' <<<\"\$out\""
mv "$pay/2026-014/harvest-8102.toml" "$work/held.toml"
out=$(python3 -I "$here/../backtest_invoices.py" "$work/a/repo" "$work/a/ledger" --mirror "$work/mirror")
mv "$work/held.toml" "$pay/2026-014/harvest-8102.toml"
check "a missing payment is counted as a disagreement, by kind" "grep -q 'disagrees:mapped payments short of what Harvest says was paid: 1' <<<\"\$out\" && grep -qx '    paid -> outstanding: 1' <<<\"\$out\" && grep -q 'payment_not_mapped:other: 1' <<<\"\$out\""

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
check "cost rates are not mapped, and counted" "[ \"\$(jq '.issues.cost_rate_without_account_currency' '$work/nc/report.json')\" = 3 ] && [ ! -s '$work/nc/cost-rates.jsonl' ]"
check "every entry then has no cost rate" "[ \"\$(jq '.rate_lookup.cost_rate.none' '$work/nc/report.json')\" = 7 ]"

echo "== 6. re-import after a rename"
cp -R "$work/mirror" "$work/renamed"
sed -i 's/^name = "Website rebuild"$/name = "Website relaunch"/' "$work/renamed/projects/1/101.toml"
sed -i 's/^name = "Acme Corporation"$/name = "Acme Holdings"/' "$work/renamed/clients/1.toml"
( cd "$work/renamed" && git commit -q -am renamed )
before_ts=$(ids "$work/a/repo"); before_l=$(ids "$work/a/ledger")
python3 -I "$map" "$work/renamed" "$work/a" --existing "$work/a/repo" --existing-ledger "$work/a/ledger" > /dev/null
"$load" "$work/a" > /dev/null
check "no timesheet record moved or was added" "[ \"\$(ids '$work/a/repo')\" = \"\$before_ts\" ]"
check "no ledger record moved or was added" "[ \"\$(ids '$work/a/ledger')\" = \"\$before_l\" ]"
check "renamed project kept its id, with the new name" \
  "grep -q '^name = \"Website relaunch\"' '$work/a/repo/projects/website-rebuild.toml'"
check "renamed client kept its id, with the new name" \
  "grep -q '^name = \"Acme Holdings\"' '$work/a/repo/clients/acme-corporation.toml'"
check "time entries still point at the same project" \
  "grep -q '^project = \"website-rebuild\"' '$ts/ana-lima/2026/03/02/harvest-5001.toml'"
check "existing ids were reused, not derived" "[ \"\$(r '.issues.projects_kept_existing_id')\" = 2 ]"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

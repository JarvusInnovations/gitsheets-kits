#!/usr/bin/env bash
# Test: mappings/harvest/validate-mirror.sh on the invented Harvest export.
#
#   tests/test_harvest_mirror.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" tests/test_harvest_mirror.sh
#
# 1. the fixture (mappings/harvest/tests/fixture, a mirror in Harvest's own
#    shape) conforms to every Harvest vendor contract, read from a branch
# 2. broken records are counted by field and rule, and the report carries no
#    record keys or values
# 3. a single failing record, and a sheet the mirror does not have
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
validate="$here/mappings/harvest/validate-mirror.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
commit() { git -C "$work/m" add -A && git -C "$work/m" commit -q -m "$1"; }

cp -R "$here/mappings/harvest/tests/fixture" "$work/m"
git -C "$work/m" init -q -b main
commit fixture
git -C "$work/m" branch -q mirror

echo "== 1. the fixture conforms"
git -C "$work/m" checkout -q --detach   # read the branch, not the working tree
out=$("$validate" "$work/m" --branch mirror); rc=$?
echo "$out"
check "exit 0" "[ $rc -eq 0 ]"
check "all thirteen sheets checked" "[ \$(grep -c ' 0 invalid$' <<<\"\$out\") -eq 13 ]"
check "the three payments and three cost rates" "grep -qx 'invoice-payments: 3 records, 3 valid, 0 invalid' <<<\"\$out\" && grep -qx 'user-cost-rates: 3 records, 3 valid, 0 invalid' <<<\"\$out\""
check "the ten time entries" "grep -qx 'time-entries: 10 records, 10 valid, 0 invalid' <<<\"\$out\""
git -C "$work/m" checkout -q main

echo "== 2. broken records are tallied"
cd "$work/m"
sed -i 's/^hours = 2.5$/hours = "2.5"/; s/^approval_status = .*/approval_status = "maybe"/; s/^is_billed = true$/is_billed = false/' \
  time-entries/ana-lima/2026/03/02/5001.toml
sed -i 's/^is_running = false$/is_running = true/; s/^created_at = .*/created_at = "yesterday"/' \
  time-entries/ana-lima/2026/03/02/5002.toml
sed -i '/^task_id/d' time-entries/ben-okafor/2026/03/03/5003.toml
sed -i 's/^quantity = 3.0$/quantity = "3"/; s/^quantity = 1.25$/quantity = "1.25"/; s/^currency = "USD"$/currency = "usd"/' \
  invoices/2026/9001.toml
sed -i 's/^amount = 1000.0$/amount = "1000.00"/; /^paid_date/d' invoice-payments/9001/8101.toml
sed -i 's/^start_date = .*/start_date = "March"/' user-cost-rates/ana-lima/7102.toml
sed -i 's/^currency = "USD"$/currency = "Dollars"/' company/100.toml
commit broken
out=$("$validate" "$work/m"); rc=$?
echo "$out"
check "exit 1" "[ $rc -eq 1 ]"
check "three bad time entries" "grep -qx 'time-entries: 10 records, 7 valid, 3 invalid' <<<\"\$out\""
for line in 'hours: type number 1' 'approval_status: enum 1' 'is_billed: const 1' 'timer_started_at: required 1' \
            'created_at: format date-time 1' 'task_id: required 1' 'currency: pattern 1' 'line_items[].quantity: type number 1'; do
  check "tally '$line'" "grep -qxF '  $line' <<<\"\$out\""
done
for line in 'amount: type number 1' 'paid_date: required 1' 'start_date: format date 1'; do
  check "tally '$line'" "grep -qxF '  $line' <<<\"\$out\""
done
check "a bad payment, cost rate and company counted" "grep -qx 'invoice-payments: 3 records, 2 valid, 1 invalid' <<<\"\$out\" && grep -qx 'user-cost-rates: 3 records, 2 valid, 1 invalid' <<<\"\$out\" && grep -qx 'company: 1 records, 0 valid, 1 invalid' <<<\"\$out\""
check "two bad lines on one invoice count once" "grep -qx 'invoices: 2 records, 1 valid, 1 invalid' <<<\"\$out\""
check "no record keys or values in the report" "! grep -qE 'ana-lima|ben-okafor|5001|9001|8101|7102|maybe|yesterday|usd|Dollars|March|1000|2\\.5' <<<\"\$out\""

echo "== 3. one failing record, and an absent sheet"
git checkout -q mirror -- . && git rm -q -r estimates .gitsheets/estimates.toml
sed -i '/^is_contractor/d' users/ana-lima.toml
commit single
out=$("$validate" "$work/m"); rc=$?
echo "$out"
check "a single issue is read" "grep -qx 'users: 2 records, 1 valid, 1 invalid' <<<\"\$out\" && grep -qxF '  is_contractor: required 1' <<<\"\$out\""
check "absent sheet reported" "grep -qx 'estimates: absent' <<<\"\$out\""
check "exit 1" "[ $rc -eq 1 ]"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

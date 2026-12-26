#!/usr/bin/env bash
# Tests for tools/draft_invoices.py and project billing, on a copy of the
# example timesheet. February has two billable entries not yet billed, on
# projects billed hourly.
#
#   tests/test_draft_invoices.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
reset() { rm -rf "$work/ts"; cp -R "$here/timesheet" "$work/ts"; }
run() { python3 -I "$here/tools/draft_invoices.py" "$work/ts" --from 2027-02-01 --to 2027-02-28 --customer acme \
          > "$work/out" 2> "$work/err"; }
reset

run
check "hourly projects: one line per project and task, priced from the rates" \
  "[ \"\$(jq -c '[.lines[] | [.unit_amount, .quantity]]' '$work/out')\" = '[[15000,0.75],[16000,2.0]]' ] && grep -q 'left out: nothing' '$work/err'"
mkdir -p "$work/ts/time-entries/ana/2027/02/03"
printf 'billable = true\ndate = "2027-02-03"\nid = "fee-1"\nminutes = 90\nperson = "ana"\nproject = "acme-brand-refresh"\n' \
  > "$work/ts/time-entries/ana/2027/02/03/fee-1.toml"
run
check "a fixed-fee project gets no time lines, and its time is counted" \
  "[ \"\$(jq '.lines | length' '$work/out')\" = 2 ] && ! grep -q fee-1 '$work/out' && grep -q 'fixed_fee_project 1, fixed_fee_project_minutes 90' '$work/err'"
sed -i 's/^method = "hourly"$/method = "none"/' "$work/ts/projects/acme-support.toml"
run
check "a project not billed from time gets nothing, and its time is counted" \
  "[ \"\$(jq '.lines | length' '$work/out')\" = 1 ] && grep -q 'project_not_billed_from_time 1, project_not_billed_from_time_minutes 45' '$work/err'"
reset
sed -i '/^\[billing/,$d' "$work/ts/projects/acme-support.toml"
run
check "a project with no billing stated is drafted as hourly" "[ \"\$(jq '.lines | length' '$work/out')\" = 2 ]"

reset
printf 'customer = "acme-holdings"\n' >> "$work/ts/clients/acme.toml"
python3 -I "$here/tools/draft_invoices.py" "$work/ts" --from 2027-02-01 --to 2027-02-28 --customer acme-holdings > "$work/out" 2> "$work/err"
check "a client's customer field decides who is billed" "[ \"\$(jq -r .customer '$work/out')\" = acme-holdings ] && [ \"\$(jq '.lines | length' '$work/out')\" = 2 ]"
run
check "and its own id then bills nothing" "[ ! -s '$work/out' ]"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

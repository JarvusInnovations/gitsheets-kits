#!/usr/bin/env bash
# Tests for tools/check_rates.py and the lookup rule in tools/rates.py, on a
# copy of the example timesheet. Every one of its eight entries has one cost
# rate; all seven billable entries have one billable rate.
#
#   tests/test_check_rates.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
reset() { rm -rf "$work/ts"; cp -R "$here/timesheet" "$work/ts"; }
expect() {  # expect <pass|fail> <label> [<line the output must contain>]...
  local want=$1 label=$2 out got line ok=1
  shift 2
  if out=$(python3 -I "$here/tools/check_rates.py" "$work/ts" --list 2>&1); then got=pass; else got=fail; fi
  [ "$got" = "$want" ] || ok=0
  for line in "$@"; do grep -qxF -- "$line" <<<"$out" || ok=0; done
  if [ "$ok" = 1 ]; then echo "ok: $label ($got)"
  else echo "FAIL: $label: expected $want with $*, got $got"; echo "$out" | sed 's/^/    /'; fail=1; fi
  reset
}
cr="$work/ts/cost-rates"
reset

expect pass "the example: one billable and one cost rate for every entry" \
  "billable rate (billable entries): one 7, none 0, ambiguous 0" "cost rate (all entries): one 8, none 0, ambiguous 0"
rm -r "$cr/ben"
expect pass "a person with no cost rate: none, not an error" "cost rate (all entries): one 4, none 4, ambiguous 0"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2027-01-06"/' "$cr/ana/ana-2027.toml"
printf 'ends_on = "2026-12-31"\n' >> "$cr/ana/ana.toml"
expect pass "a gap between an ended cost rate and the next: none in the gap" "cost rate (all entries): one 5, none 3, ambiguous 0"
printf 'ends_on = "2030-12-31"\n' >> "$cr/ana/ana.toml"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2027-01-05"/' "$cr/ana/ana-2027.toml"
expect pass "a newer cost rate replaces an older one from its starts_on, whatever the older ends_on" \
  "cost rate (all entries): one 8, none 0, ambiguous 0"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2026-01-01"/' "$cr/ana/ana-2027.toml"
expect fail "two cost rates for one person with the same starts_on: ambiguous" \
  "cost rate (all entries): one 4, none 0, ambiguous 4" "FAIL ambiguous lookups: 4 entries" "  01jgx3m4k8w5r7t2v9b6n0c1d3"
cp "$work/ts/rates/ana-2027.toml" "$work/ts/rates/ana-2027-dup.toml"
sed -i 's/^id = "ana-2027"/id = "ana-2027-dup"/' "$work/ts/rates/ana-2027-dup.toml"
expect fail "two billable rates with the same scope and starts_on: ambiguous where that scope wins" \
  "billable rate (billable entries): one 6, none 0, ambiguous 1" "  01jh5k2m4n6p8q0r2s4t6v8w0x"
rm "$work/ts/rates/default.toml" "$work/ts/rates/ana.toml" "$work/ts/rates/ana-2027.toml"
expect pass "with no default and no person rate, time on a project with no rate has none" \
  "billable rate (billable entries): one 3, none 4, ambiguous 0"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

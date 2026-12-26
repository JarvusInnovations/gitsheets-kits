#!/usr/bin/env bash
# Tests for tools/check_rates.py and the rate rules in tools/rates.py, on a
# copy of the example timesheet and ledger. Of its ten entries, seven are
# billed: six listed on invoice 2027-001's lines and one imported with
# billed_rate. Two billable entries in February are not billed yet and have
# one billable rate each. Every entry has one cost rate from its person.
#
#   tests/test_check_rates.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
ledger=--ledger
reset() { rm -rf "$work/ts" "$work/l"; cp -R "$here/timesheet" "$work/ts"; cp -R "$here/ledger" "$work/l"; ledger=--ledger; }
expect() {  # expect <pass|fail> <label> [<line the output must contain>]...
  local want=$1 label=$2 out got line ok=1
  shift 2
  if out=$(python3 -I "$here/tools/check_rates.py" "$work/ts" ${ledger:+$ledger "$work/l"} --list 2>&1); then got=pass; else got=fail; fi
  [ "$got" = "$want" ] || ok=0
  for line in "$@"; do grep -qxF -- "$line" <<<"$out" || ok=0; done
  if [ "$ok" = 1 ]; then echo "ok: $label ($got)"
  else echo "FAIL: $label: expected $want with $*, got $got"; echo "$out" | sed 's/^/    /'; fail=1; fi
  reset
}
ana="$work/ts/people/ana.toml"
ben="$work/ts/people/ben.toml"
feb="$work/ts/time-entries/ana/2027/02/01/01jkb2c4d6e8f0g2h4j6k8m0n2.toml"
reset

expect pass "the example: billed rates from the line or the entry, unbilled time from the rates, a cost rate for all" \
  "entries: 10, billed: 7, billable not yet billed: 2" \
  "billable rate (billable entries not yet billed): one 2, none 0, ambiguous 0" \
  "billed rate (billed entries): invoice line 6, entry 1, unknown 0" \
  "cost rate (all entries): one 10, none 0, ambiguous 0"
ledger=
expect pass "without the ledger, only the imported entry's own rate is known" \
  "billed rate (billed entries): invoice line 0, entry 1, unknown 6"
sed -i '/^\[billed_rate\]$/,/^$/d' "$work/ts/time-entries/ben/2026/12/14/harvest-1000001.toml"
expect pass "a billed entry with no line and no billed_rate: unknown" \
  "billed rate (billed entries): invoice line 6, entry 0, unknown 1"
rm "$work/ts/rates/"*.toml
expect pass "billed time is never priced from Rate records: none left, and billed rates unchanged" \
  "billable rate (billable entries not yet billed): one 0, none 2, ambiguous 0" \
  "billed rate (billed entries): invoice line 6, entry 1, unknown 0"
sed -i '/^\[\[cost_rates\]\]$/,$d' "$ben"
expect pass "a person with no cost rates: none, not an error" "cost rate (all entries): one 5, none 5, ambiguous 0"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2027-01-06"/' "$ana"
sed -i '0,/^starts_on = "2026-01-01"/s//starts_on = "2026-01-01"\nends_on = "2026-12-31"/' "$ana"
expect pass "a gap between an ended cost rate and the next: none in the gap" "cost rate (all entries): one 7, none 3, ambiguous 0"
sed -i '0,/^starts_on = "2026-01-01"/s//starts_on = "2026-01-01"\nends_on = "2030-12-31"/' "$ana"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2027-01-05"/' "$ana"
expect pass "a newer cost rate replaces an older one from its starts_on, whatever the older ends_on" \
  "cost rate (all entries): one 10, none 0, ambiguous 0"
sed -i 's/^starts_on = "2027-01-01"/starts_on = "2026-01-01"/' "$ana"
expect fail "two cost rates for one person with the same starts_on: ambiguous" \
  "cost rate (all entries): one 5, none 0, ambiguous 5" "FAIL ambiguous lookups: 5 entries" "  01jgx3m4k8w5r7t2v9b6n0c1d3"
cp "$work/ts/rates/acme-website-rebuild.toml" "$work/ts/rates/acme-website-rebuild-dup.toml"
sed -i 's/^id = "acme-website-rebuild"/id = "acme-website-rebuild-dup"/' "$work/ts/rates/acme-website-rebuild-dup.toml"
expect fail "two billable rates with the same scope and starts_on: ambiguous where that scope wins" \
  "billable rate (billable entries not yet billed): one 1, none 0, ambiguous 1" "  01jkb2c4d6e8f0g2h4j6k8m0n2"
rm "$work/ts/rates/default.toml"
expect pass "with no default, unbilled time on a project with no rate has none" \
  "billable rate (billable entries not yet billed): one 1, none 1, ambiguous 0"
sed -i 's/^task = "design"/task = "content-migration"/' "$feb"
expect pass "the most specific scope wins: project and task over project" \
  "billable rate (billable entries not yet billed): one 2, none 0, ambiguous 0"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

#!/usr/bin/env bash
# Tests for tools/check_billing.py on copies of the example timesheet and
# ledger. Invoice 2027-001 is sent and its lines list six entries, each
# billed = true with invoice = "2027-001", at one rate per line. One imported
# entry carries billed_rate and is listed on no line.
#
#   tests/test_check_billing.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
reset() { rm -rf "$work/ts" "$work/l"; cp -R "$here/timesheet" "$work/ts"; cp -R "$here/ledger" "$work/l"; }
expect() {  # expect <pass|fail> <label> [<line the output must contain>]
  local out got
  if out=$(python3 -I "$here/tools/check_billing.py" "$work/ts" "$work/l" 2>&1); then got=pass; else got=fail; fi
  if [ "$got" = "$1" ] && { [ -z "${3:-}" ] || grep -qxF -- "$3" <<<"$out"; }; then echo "ok: $2 ($got)"
  else echo "FAIL: $2: expected $1${3:+ with '$3'}, got $got"; echo "$out" | sed 's/^/    /'; fail=1; fi
  reset
}
inv="$work/l/invoices/acme/2027-001.toml"
entry="$work/ts/time-entries/ana/2027/01/07/01jh5k2m4n6p8q0r2s4t6v8w0x.toml"
reset

expect pass "the examples agree" "billed on an invoice: 7"
expect pass "billed entries by where their rate resolves from" "billed rate (billed entries): invoice line 6, entry 1, unknown 0"
sed -i '0,/^amount = 26250$/s//amount = 26000/' "$inv"
expect fail "a line listing entries whose amount is not quantity times unit_amount (two rates on one line)" \
  "FAIL a line listing time entries without a single rate (quantity times unit_amount): 1"
sed -i '0,/^unit_amount = 15000$/s///' "$inv"
expect fail "a line listing entries with no unit_amount" "  2027-001 line 1"
printf '\n[billed_rate]\namount = 18000\ncurrency = "USD"\n' >> "$entry"
expect pass "an entry with billed_rate equal to its line's rate"
printf '\n[billed_rate]\namount = 17500\ncurrency = "USD"\n' >> "$entry"
expect fail "an entry with billed_rate different from its line's rate" \
  "FAIL billed_rate differs from the rate of the invoice line that lists it: 1"
printf '\n[billed_rate]\namount = 18000\ncurrency = "EUR"\n' >> "$entry"
expect fail "an entry with billed_rate in another currency than its invoice" "  01jh5k2m4n6p8q0r2s4t6v8w0x"
sed -i '/^invoice = /d; /^billed = /d' "$entry"
expect fail "a listed entry not marked billed" "FAIL listed on a sent invoice but not billed = true with invoice naming it: 1"
sed -i 's/^invoice = .*/invoice = "2027-002"/' "$entry"
expect fail "a listed entry naming another invoice" "  01jh5k2m4n6p8q0r2s4t6v8w0x"
rm "$entry"
expect fail "a listed entry that does not exist" "FAIL listed on an invoice line but not in the timesheet: 1"
sed 's/^id = "2027-001"/id = "2027-002"/; s/^number = "2027-001"/number = "2027-002"/; s/^status = "sent"/status = "draft"/' \
  "$inv" > "$work/l/invoices/acme/2027-002.toml"
expect fail "an entry listed on two invoices" "FAIL listed on more than one invoice: 6"
sed 's/^id = "2027-001"/id = "2027-002"/; s/^status = "sent"/status = "void"/' "$inv" > "$work/l/invoices/acme/2027-002.toml"
expect pass "a void invoice listing the same entries counts nowhere"
sed -i '/^time_entries = /d' "$inv"
expect pass "entries naming an invoice whose lines list none (lineage is optional)"
sed -i 's/^invoice = .*/invoice = "2026-999"/' "$entry"
expect fail "an entry naming an invoice the ledger does not have" "FAIL names an invoice the ledger does not have: 1"
rm "$work/l/customers/riverside-library.toml"
expect fail "a client billed as its own id, with no such customer" "FAIL a client whose customer the ledger does not have: 1"
printf 'customer = "acme"\n' >> "$work/ts/clients/riverside-library.toml"
rm "$work/l/customers/riverside-library.toml"
expect pass "a client whose customer field names a customer that exists"
printf 'customer = "acme-holdings"\n' >> "$work/ts/clients/riverside-library.toml"
expect fail "a client whose customer field names no customer" "  riverside-library"
sed -i 's/^customer = "acme"$/customer = "acme-holdings"/' "$inv"
expect fail "an invoice whose customer the ledger does not have" "FAIL an invoice whose customer the ledger does not have: 1"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

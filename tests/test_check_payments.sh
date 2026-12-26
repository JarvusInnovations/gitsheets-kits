#!/usr/bin/env bash
# Tests for tools/check_payments.py on a copy of the example ledger. Invoice
# 2027-001 is sent, totals 133250 cents, and is paid in two payments.
#
#   tests/test_check_payments.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
reset() { rm -rf "$work/l"; cp -R "$here/ledger" "$work/l"; }
expect() {  # expect <pass|fail> <label> [<line the output must contain>]...
  local want=$1 label=$2 out got line ok=1
  shift 2
  if out=$(python3 -I "$here/tools/check_payments.py" "$work/l" 2>&1); then got=pass; else got=fail; fi
  [ "$got" = "$want" ] || ok=0
  for line in "$@"; do grep -qxF -- "$line" <<<"$out" || ok=0; done
  if [ "$ok" = 1 ]; then echo "ok: $label ($got)"
  else echo "FAIL: $label: expected $want with $*, got $got"; echo "$out" | sed 's/^/    /'; fail=1; fi
  reset
}
inv="$work/l/invoices/acme/2027-001.toml"
p1="$work/l/payments/2027-001/2027-001-1.toml"
p2="$work/l/payments/2027-001/2027-001-2.toml"
reset

expect pass "the example: paid in full" "sent invoices: 1: settled 1, outstanding 0, overpaid 0"
rm "$p2"
expect pass "a part payment leaves the invoice outstanding, which is not an error" "sent invoices: 1: settled 0, outstanding 1, overpaid 0"
sed -i 's/^amount = .*/amount = 40000/' "$p2"
expect pass "paying more than the total: overpaid" "sent invoices: 1: settled 0, outstanding 0, overpaid 1"
sed -i 's/^amount = .*/amount = 0/' "$p2"; sed -i 's/^amount = .*/amount = 133250/' "$p1"
expect pass "a zero payment changes nothing" "sent invoices: 1: settled 1, outstanding 0, overpaid 0"
sed -i 's/^currency = "USD"/currency = "EUR"/' "$p1"
expect fail "a payment in another currency than its invoice" "FAIL currency differs from the invoice's: 1" "  2027-001-1"
sed -i 's/^invoice = .*/invoice = "2027-999"/' "$p1"
expect fail "a payment naming an invoice the ledger does not have" "FAIL names an invoice the ledger does not have: 1"
sed -i 's/^status = "sent"/status = "void"/' "$inv"
expect fail "payments on a void invoice" "FAIL applies to a void invoice: 2"
sed 's/^id = "2027-001"/id = "2027-002"/; s/^total = .*/total = -25000/; s/^kind = .*//' "$inv" > "$work/l/invoices/acme/2027-002.toml"
printf 'kind = "credit"\n' >> "$work/l/invoices/acme/2027-002.toml"
mkdir -p "$work/l/payments/2027-002"
printf 'amount = -10000\ncurrency = "USD"\nid = "r-1"\ninvoice = "2027-002"\npaid_on = "2027-03-05"\nrecorded_at = "2027-03-05T09:00:00Z"\n' \
  > "$work/l/payments/2027-002/r-1.toml"
expect pass "a credit note paid back in part is outstanding" "sent invoices: 2: settled 1, outstanding 1, overpaid 0"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

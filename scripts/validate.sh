#!/usr/bin/env bash
# Validate the kits with the gitsheets tooling.
#
#   scripts/validate.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" scripts/validate.sh
#
# 1. each example's vendored contracts are byte-identical to contracts/
# 2. every sample record conforms to the contracts its sheet implements
# 3. every sample record file is canonical
# 4. the monthly and yearly rollups are fresh
# 5. the sample invoice is exactly what tools/draft_invoices.py drafts from
#    the sample time entries and rates, as they stood before it was accepted
# 6. records that break the rules are refused, with the error shown
# 7. records that look odd but are allowed are accepted
# 8. tools/check_done_through.py and its tests; tools/check_billing.py,
#    tools/check_payments.py and tools/check_rates.py on the examples, and
#    their tests; tools/draft_invoices.py's tests
# 9. the Harvest vendor contracts accept the Harvest fixture, and the mirror
#    validator tallies broken records (tests/test_harvest_mirror.sh)
# 10. the Harvest sync against canned API pages, with no network
#    (mappings/harvest/tests/test_harvest_sync.sh)
#
# The reference check in step 6 needs gitsheets 2.17 or later; older tooling
# accepts a time entry for an unknown person and the step reports a SKIP.
set -uo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=validate GIT_AUTHOR_EMAIL=validate@example.invalid
export GIT_COMMITTER_NAME=validate GIT_COMMITTER_EMAIL=validate@example.invalid

echo "== 1. vendored contracts match contracts/"
for kit in timesheet ledger; do
  if diff -r "$here/contracts/gitsheets.io/$kit" "$here/$kit/.gitsheets/contracts/gitsheets.io/$kit" \
     && [ "$(ls "$here/$kit/.gitsheets/contracts/gitsheets.io")" = "$kit" ]; then
    echo "$kit: ok"
  else
    echo "FAIL: $kit/.gitsheets/contracts differs from contracts/"; fail=1
  fi
done

for kit in timesheet ledger; do
  mkdir "$work/$kit"
  cp -R "$here/$kit/." "$work/$kit/"
  ( cd "$work/$kit" && git init -q -b main && git add -A && git commit -q -m example )
done

echo "== 2. records conform to their contracts"
for kit in timesheet ledger; do
  ( cd "$work/$kit" && $AXI contracts verify | grep -E '^  [a-z-]+,' ) || fail=1
done

echo "== 3. record files are canonical"
n=0
for kit in timesheet ledger; do
  cd "$work/$kit"
  while IFS= read -r f; do
    sheet=${f%%/*}
    if ! $AXI check "$sheet" "$f" >/dev/null; then echo "FAIL: $kit/$f"; $AXI check "$sheet" "$f"; fail=1; fi
    n=$((n + 1))
  done < <(find . -path ./.git -prune -o -path ./.gitsheets -prune -o -path './*-monthly' -prune \
             -o -path './*-yearly' -prune -o \( -name '*.toml' -o -name '*.md' \) -print | sed 's#^\./##' | sort)
done
echo "checked $n files"

echo "== 4. rollups are fresh"
cd "$work/timesheet"
for r in time-entries-monthly time-entries-yearly; do
  $AXI rollup "$r" --check | grep -E '^result:' || fail=1
done

echo "== 5. the sample invoice is what the producer drafts"
norm='{lines: (.lines | map(.quantity |= (. * 1.0))), subtotal, tax, total}'
# The producer drafts only time not yet billed, so draft from a copy with the
# invoice's billing taken off its entries, as they were before it was accepted.
cp -R "$work/timesheet" "$work/unbilled"
grep -rlx 'invoice = "2027-001"' "$work/unbilled/time-entries" \
  | xargs sed -i '/^billed = true$/d; /^invoice = "2027-001"$/d'
drafted=$(python3 -I "$here/tools/draft_invoices.py" "$work/unbilled" --from 2027-01-01 --to 2027-01-31 \
            --customer acme 2>/dev/null | jq -c "$norm")
recorded=$(python3 -I -c 'import tomllib, json, sys; print(json.dumps(tomllib.load(open(sys.argv[1], "rb"))))' \
             "$work/ledger/invoices/acme/2027-001.toml" | jq -c "$norm")
if [ -n "$drafted" ] && [ "$drafted" = "$recorded" ]; then
  echo "ok: $(echo "$recorded" | jq '.lines | length') lines, total $(echo "$recorded" | jq .total)"
else
  echo "FAIL: drafted and recorded invoices differ"; fail=1
fi

echo "== 6. invalid records are refused"
refuse() {
  local kit=$1 label=$2 sheet=$3 data=$4
  local out
  cd "$work/$kit"
  if out=$($AXI upsert "$sheet" --data "$data" 2>&1); then
    echo "$label: ACCEPTED (expected refusal)"
    git reset -q --hard HEAD~1
    return 1
  fi
  echo "$label: refused"
  echo "$out" | sed -n 's/^error: /  error: /p'
}
T=timesheet; L=ledger
refuse $T "time entry without minutes" time-entries \
  '{"id":"bad-1","person":"ana","date":"2027-01-08","project":"acme-support","start":"2027-01-08T09:00:00-05:00"}' || fail=1
refuse $T "minutes written as a decimal" time-entries \
  '{"id":"bad-2","person":"ana","date":"2027-01-08","project":"acme-support","minutes":1.5}' || fail=1
refuse $T "time entry of zero minutes" time-entries \
  '{"id":"bad-6","person":"ana","date":"2027-01-08","project":"acme-support","minutes":0}' || fail=1
refuse $T "time entry without a project" time-entries \
  '{"id":"bad-7","person":"ana","date":"2027-01-08","minutes":60}' || fail=1
refuse $T "invoice named on an entry not marked billed (billing extension)" time-entries \
  '{"id":"bad-8","person":"ana","date":"2027-01-08","project":"acme-support","minutes":60,"invoice":"2027-001"}' || fail=1
refuse $T "seconds in place of minutes" time-entries \
  '{"id":"bad-9","person":"ana","date":"2027-01-08","project":"acme-support","seconds":3600}' || fail=1
refuse $T "end without start" time-entries \
  '{"id":"bad-3","person":"ana","date":"2027-01-08","project":"acme-support","minutes":1,"end":"2027-01-08T10:00:00Z"}' || fail=1
refuse $T "date not a calendar date" time-entries \
  '{"id":"bad-4","person":"ana","date":"2027-02-30","project":"acme-support","minutes":1}' || fail=1
refuse $T "project without a name" projects '{"id":"no-name"}' || fail=1
refuse $T "hourly billing on a project not marked billable" projects '{"id":"bad-proj-1","name":"x","billable":false,"billing":{"method":"hourly"}}' || fail=1
refuse $T "fixed-fee billing with billable left out" projects '{"id":"bad-proj-2","name":"x","billing":{"method":"fixed_fee"}}' || fail=1
refuse $T "a fee on a project billed hourly" projects '{"id":"bad-proj-3","name":"x","billable":true,"billing":{"method":"hourly","fee":{"amount":100,"currency":"USD"}}}' || fail=1
refuse $T "a budget of both minutes and money" projects '{"id":"bad-proj-4","name":"x","billable":true,"billing":{"method":"hourly","budget":{"minutes":60,"amount":100,"currency":"USD","period":"project"}}}' || fail=1
refuse $T "a budget with no period" projects '{"id":"bad-proj-5","name":"x","billable":true,"billing":{"method":"hourly","budget":{"minutes":60}}}' || fail=1
refuse $T "a billing method outside the list" projects '{"id":"bad-proj-6","name":"x","billable":true,"billing":{"method":"retainer"}}' || fail=1
refuse $T "rate without a currency" rates '{"id":"bad-rate-1","amount":15000}' || fail=1
refuse $T "rate amount in dollars" rates '{"id":"bad-rate-2","amount":150.5,"currency":"USD"}' || fail=1
refuse $T "rate currency in lowercase" rates '{"id":"bad-rate-3","amount":15000,"currency":"usd"}' || fail=1
refuse $T "cost rate without a currency" people '{"id":"carla","name":"Carla","cost_rates":[{"amount":9000}]}' || fail=1
refuse $T "cost rate below zero" people '{"id":"carla","name":"Carla","cost_rates":[{"amount":-1,"currency":"USD"}]}' || fail=1
refuse $T "cost rate amount in dollars" people '{"id":"carla","name":"Carla","cost_rates":[{"amount":90.5,"currency":"USD"}]}' || fail=1
refuse $T "billed_rate on an entry not marked billed (billing extension)" time-entries \
  '{"id":"bad-10","person":"ana","date":"2027-01-08","project":"acme-support","minutes":60,"billable":true,"billed_rate":{"amount":15000,"currency":"USD"}}' || fail=1
refuse $T "billed_rate without a currency" time-entries \
  '{"id":"bad-11","person":"ana","date":"2027-01-08","project":"acme-support","minutes":60,"billable":true,"billed":true,"billed_rate":{"amount":15000}}' || fail=1
refuse $L "customer without a name" customers '{"id":"bad-cust-1"}' || fail=1
refuse $L "customer billing contact with a malformed email" customers '{"id":"bad-cust-2","name":"x","billing_contact":{"email":"not-an-email"}}' || fail=1
refuse $L "customer payment terms below zero" customers '{"id":"bad-cust-3","name":"x","payment_terms_days":-1}' || fail=1
refuse $L "customer billing address without street lines" customers '{"id":"bad-cust-4","name":"x","billing_address":{"locality":"Springfield"}}' || fail=1
refuse $L "payment without a currency" payments \
  '{"id":"bad-pay-1","invoice":"2027-001","amount":100,"paid_on":"2027-03-02","recorded_at":"2027-03-02T09:00:00Z"}' || fail=1
refuse $L "payment amount in dollars" payments \
  '{"id":"bad-pay-2","invoice":"2027-001","amount":1.5,"currency":"USD","paid_on":"2027-03-02","recorded_at":"2027-03-02T09:00:00Z"}' || fail=1
refuse $L "payment without the day it was paid" payments \
  '{"id":"bad-pay-3","invoice":"2027-001","amount":100,"currency":"USD","recorded_at":"2027-03-02T09:00:00Z"}' || fail=1
refuse $L "payment for an invoice that does not exist" payments \
  '{"id":"bad-pay-4","invoice":"2027-999","amount":100,"currency":"USD","paid_on":"2027-03-02","recorded_at":"2027-03-02T09:00:00Z"}' || fail=1
refuse $L "sent invoice without a number" invoices \
  '{"id":"bad-inv-1","customer":"acme","status":"sent","issued_on":"2027-02-01","due_on":"2027-03-03","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $L "invoice with no lines" invoices \
  '{"id":"bad-inv-2","customer":"acme","status":"draft","currency":"USD","lines":[],"subtotal":0,"tax":0,"total":0}' || fail=1
refuse $L "invoice with a negative total (not marked a credit note)" invoices \
  '{"id":"bad-inv-3","customer":"acme","status":"draft","currency":"USD","lines":[{"description":"credit","amount":-100}],"subtotal":-100,"tax":0,"total":-100}' || fail=1
refuse $L "credit note with a positive total" invoices \
  '{"id":"bad-inv-5","customer":"acme","kind":"credit","status":"draft","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $L "credits on an invoice that is not a credit note" invoices \
  '{"id":"bad-inv-6","customer":"acme","credits":"2027-001","status":"draft","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $L "invoice status outside the list" invoices \
  '{"id":"bad-inv-4","customer":"acme","status":"paid","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $T "done-through without a date" done-through '{"person":"ana"}' || fail=1
refuse $T "done-through date not a calendar date" done-through '{"person":"ana","through":"2027-13-01"}' || fail=1
if ! refuse $T "time entry for a person who does not exist" time-entries \
  '{"id":"bad-5","person":"carla","date":"2027-01-08","project":"acme-support","minutes":60}'; then
  echo "  SKIP: this gitsheets does not enforce references (needs 2.17+)"
fi

echo "== 7. records that look odd but are allowed are accepted"
accept() {
  local kit=$1 label=$2 sheet=$3 data=$4
  cd "$work/$kit"
  if $AXI upsert "$sheet" --data "$data" >/dev/null 2>&1; then echo "$label: accepted"
  else echo "FAIL: $label refused"; return 1; fi
}
accept $T "not billed from time, though its time may be marked billable" projects '{"id":"ok-proj-1","name":"Pro bono","billable":true,"billing":{"method":"none"}}' || fail=1
accept $T "a fixed fee with no fee recorded (as imported)" projects '{"id":"ok-proj-2","name":"Imported fixed fee","billable":true,"billing":{"method":"fixed_fee"}}' || fail=1
accept $T "a client billed as another customer" clients '{"id":"acme-labs","name":"Acme Labs","customer":"acme"}' || fail=1
accept $L "a customer with only an id and a name" customers '{"id":"ok-cust-1","name":"Plain Customer"}' || fail=1
accept $T "start without end (a plain fact)" time-entries \
  '{"id":"ok-1","person":"ana","date":"2027-01-08","project":"acme-support","minutes":15,"start":"2027-01-08T09:00:00-05:00"}' || fail=1
accept $T "negative minutes without corrects" time-entries \
  '{"id":"ok-2","person":"ana","date":"2027-01-08","project":"acme-support","minutes":-15}' || fail=1
accept $T "billed outside any invoice (billed, no invoice)" time-entries \
  '{"id":"ok-3","person":"ana","date":"2027-01-08","project":"acme-support","minutes":45,"billable":true,"billed":true}' || fail=1
accept $T "more than a day of minutes in one entry" time-entries \
  '{"id":"ok-4","person":"ana","date":"2027-01-08","project":"acme-support","minutes":1530}' || fail=1
accept $L "a draft with a discount line and no number or dates" invoices \
  '{"id":"ok-inv-1","customer":"acme","status":"draft","currency":"USD","lines":[{"description":"Setup","amount":5000},{"description":"Discount","amount":-500}],"subtotal":4500,"tax":0,"total":4500}' || fail=1

accept $L "a credit note: negative line and total, offsetting an invoice" invoices \
  '{"id":"ok-cr-1","customer":"acme","kind":"credit","credits":"2027-001","status":"sent","number":"CR-1","issued_on":"2027-02-10","due_on":"2027-02-10","currency":"USD","lines":[{"description":"Refund","quantity":-1,"unit_amount":5000,"amount":-5000}],"subtotal":-5000,"tax":0,"total":-5000}' || fail=1
accept $L "a credit note standing alone (no credits)" invoices \
  '{"id":"ok-cr-2","customer":"acme","kind":"credit","status":"draft","currency":"USD","lines":[{"description":"Unused prepaid funds returned","amount":-2500}],"subtotal":-2500,"tax":0,"total":-2500}' || fail=1

accept $L "a payment paid back (negative), with no method or reference" payments \
  '{"id":"ok-pay-1","invoice":"2027-001","amount":-500,"currency":"USD","paid_on":"2027-03-10","recorded_at":"2027-03-10T09:00:00Z","notes":"Overpayment returned"}' || fail=1
accept $L "a payment of zero" payments \
  '{"id":"ok-pay-2","invoice":"2027-001","amount":0,"currency":"USD","paid_on":"2027-03-10","recorded_at":"2027-03-10T09:00:00Z"}' || fail=1
accept $T "a person with a cost rate of zero and no dates (applies always)" people '{"id":"carla","name":"Carla","cost_rates":[{"amount":0,"currency":"USD"}]}' || fail=1
accept $T "imported billed history with the rate its source recorded" time-entries \
  '{"id":"ok-5","person":"ana","date":"2027-01-08","project":"acme-support","minutes":30,"billable":true,"billed":true,"invoice":"harvest:invoices/2000002","billed_rate":{"amount":17500,"currency":"USD"},"origin":"harvest:time_entries/1000002"}' || fail=1

echo "== 8. finished time stays finished"
"$here/tests/test_check_done_through.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "check_done_through.py: its tests pass" || { echo "FAIL: check_done_through tests"; fail=1; }

python3 -I "$here/tools/check_billing.py" "$here/timesheet" "$here/ledger" | tail -1 | grep -qx 'billing: ok' \
  && echo "check_billing.py: the examples' invoices and billed time agree" || { echo "FAIL: check_billing on the examples"; fail=1; }
"$here/tests/test_check_billing.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "check_billing.py: its tests pass" || { echo "FAIL: check_billing tests"; fail=1; }

python3 -I "$here/tools/check_payments.py" "$here/ledger" | tail -1 | grep -qx 'payments: ok' \
  && echo "check_payments.py: the example's payments agree with its invoices" || { echo "FAIL: check_payments on the example"; fail=1; }
"$here/tests/test_check_payments.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "check_payments.py: its tests pass" || { echo "FAIL: check_payments tests"; fail=1; }
python3 -I "$here/tools/check_rates.py" "$here/timesheet" --ledger "$here/ledger" | tail -1 | grep -qx 'rates: ok' \
  && echo "check_rates.py: every example entry has a rate and a cost rate" || { echo "FAIL: check_rates on the example"; fail=1; }
"$here/tests/test_check_rates.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "check_rates.py: its tests pass" || { echo "FAIL: check_rates tests"; fail=1; }
"$here/tests/test_draft_invoices.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "draft_invoices.py: its tests pass (project billing)" || { echo "FAIL: draft_invoices tests"; fail=1; }

echo "== 9. the Harvest vendor contracts"
"$here/tests/test_harvest_mirror.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "validate-mirror.sh: its tests pass" || { echo "FAIL: test_harvest_mirror"; fail=1; }

echo "== 10. the Harvest sync, offline"
"$here/mappings/harvest/tests/test_harvest_sync.sh" | tail -1 | grep -q 'all tests passed' \
  && echo "sync.sh: its tests pass" || { echo "FAIL: test_harvest_sync"; fail=1; }

if [ "$fail" -eq 0 ]; then echo "== all checks passed"; else echo "== FAILED"; fi
exit "$fail"

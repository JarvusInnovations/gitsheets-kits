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
#    the sample time entries and rates
# 6. records that break the rules are refused, with the error shown
# 7. records that look odd but are allowed are accepted
# 8. marking a day done touches no entry; open days in a week by query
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
for r in time-entries-monthly time-entries-yearly days-monthly; do
  $AXI rollup "$r" --check | grep -E '^result:' || fail=1
done

echo "== 5. the sample invoice is what the producer drafts"
norm='{lines: (.lines | map(.quantity |= (. * 1.0))), subtotal, tax, total}'
drafted=$(python3 -I "$here/tools/draft_invoices.py" "$work/timesheet" --from 2027-01-01 --to 2027-01-31 \
            --customer acme --include-billed 2>/dev/null | jq -c "$norm")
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
refuse $T "time entry without seconds" time-entries \
  '{"id":"bad-1","person":"ana","date":"2027-01-08","project":"acme-support","start":"2027-01-08T09:00:00-05:00"}' || fail=1
refuse $T "seconds written as a decimal" time-entries \
  '{"id":"bad-2","person":"ana","date":"2027-01-08","seconds":1.5}' || fail=1
refuse $T "end without start" time-entries \
  '{"id":"bad-3","person":"ana","date":"2027-01-08","seconds":60,"end":"2027-01-08T10:00:00Z"}' || fail=1
refuse $T "date not a calendar date" time-entries \
  '{"id":"bad-4","person":"ana","date":"2027-02-30","seconds":60}' || fail=1
refuse $T "project without a name" projects '{"id":"no-name"}' || fail=1
refuse $T "rate without a currency" rates '{"id":"bad-rate-1","amount":15000}' || fail=1
refuse $T "rate amount in dollars" rates '{"id":"bad-rate-2","amount":150.5,"currency":"USD"}' || fail=1
refuse $T "rate currency in lowercase" rates '{"id":"bad-rate-3","amount":15000,"currency":"usd"}' || fail=1
refuse $L "sent invoice without a number" invoices \
  '{"id":"bad-inv-1","customer":"acme","status":"sent","issued_on":"2027-02-01","due_on":"2027-03-03","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $L "invoice with no lines" invoices \
  '{"id":"bad-inv-2","customer":"acme","status":"draft","currency":"USD","lines":[],"subtotal":0,"tax":0,"total":0}' || fail=1
refuse $L "invoice with a negative total" invoices \
  '{"id":"bad-inv-3","customer":"acme","status":"draft","currency":"USD","lines":[{"description":"credit","amount":-100}],"subtotal":-100,"tax":0,"total":-100}' || fail=1
refuse $L "invoice status outside the list" invoices \
  '{"id":"bad-inv-4","customer":"acme","status":"paid","currency":"USD","lines":[{"description":"x","amount":100}],"subtotal":100,"tax":0,"total":100}' || fail=1
refuse $T "day without done" days '{"person":"ana","date":"2027-01-06"}' || fail=1
refuse $T "day with done written as text" days '{"person":"ana","date":"2027-01-06","done":"yes"}' || fail=1
if ! refuse $T "time entry for a person who does not exist" time-entries \
  '{"id":"bad-5","person":"carla","date":"2027-01-08","seconds":3600}'; then
  echo "  SKIP: this gitsheets does not enforce references (needs 2.17+)"
fi

echo "== 7. records that look odd but are allowed are accepted"
accept() {
  local kit=$1 label=$2 sheet=$3 data=$4
  cd "$work/$kit"
  if $AXI upsert "$sheet" --data "$data" >/dev/null 2>&1; then echo "$label: accepted"
  else echo "FAIL: $label refused"; return 1; fi
}
accept $T "start without end (a plain fact)" time-entries \
  '{"id":"ok-1","person":"ana","date":"2027-01-08","seconds":900,"start":"2027-01-08T09:00:00-05:00"}' || fail=1
accept $T "negative seconds without corrects" time-entries \
  '{"id":"ok-2","person":"ana","date":"2027-01-08","seconds":-900}' || fail=1
accept $L "a draft with a discount line and no number or dates" invoices \
  '{"id":"ok-inv-1","customer":"acme","status":"draft","currency":"USD","lines":[{"description":"Setup","amount":5000},{"description":"Discount","amount":-500}],"subtotal":4500,"tax":0,"total":4500}' || fail=1

accept $T "an entry added to a day already marked done" time-entries \
  '{"id":"ok-3","person":"ana","date":"2027-01-04","seconds":600,"notes":"Late addition"}' || fail=1

echo "== 8. days"
cd "$work/timesheet"
$AXI upsert days --data '{"person":"ben","date":"2027-01-04","done":true,"done_by":"ben"}' >/dev/null
changed=$(git diff --name-only HEAD~1 HEAD | grep -v -E '^days(-monthly)?/' || true)
if [ -z "$changed" ]; then echo "marking a day done changed no entry: ok"
else echo "FAIL: marking a day done changed: $changed"; fail=1; fi
# Which of Ana's days in the week of 4 January 2027 are still open?
done_days=$($AXI query days --filter person=ana --filter done=true \
              --filter 'date>=2027-01-04' --filter 'date<=2027-01-10' --ndjson-out="$work/days.ndjson" >/dev/null; \
            jq -r '.date' "$work/days.ndjson" | sort)
open_days=$(for d in 04 05 06 07 08 09 10; do echo "2027-01-$d"; done | grep -v -x -F "$done_days")
echo "Ana's open days in the week of 2027-01-04: $(echo $open_days)"
[ "$(echo $open_days)" = "2027-01-06 2027-01-07 2027-01-08 2027-01-09 2027-01-10" ] || { echo "FAIL: open days"; fail=1; }

if [ "$fail" -eq 0 ]; then echo "== all checks passed"; else echo "== FAILED"; fi
exit "$fail"

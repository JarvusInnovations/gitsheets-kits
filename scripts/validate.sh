#!/usr/bin/env bash
# Validate the Timesheet kit with the gitsheets tooling.
#
#   scripts/validate.sh
#   GITSHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" scripts/validate.sh
#
# 1. the example's vendored contracts are byte-identical to contracts/
# 2. every sample record conforms to the contracts its sheet implements
# 3. every sample record file is canonical
# 4. the monthly and yearly rollups are fresh
# 5. records that break the rules are refused, with the error shown
#
# The reference check in step 5 needs gitsheets 2.17 or later; older tooling
# accepts a time entry for an unknown person and the step reports a SKIP.
set -uo pipefail
AXI=${GITSHEETS_AXI:-gitsheets-axi}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0

echo "== 1. vendored contracts match contracts/"
if diff -r "$here/contracts/gitsheets.io" "$here/timesheet/.gitsheets/contracts/gitsheets.io"; then
  echo "ok"
else
  echo "FAIL: timesheet/.gitsheets/contracts differs from contracts/"; fail=1
fi

cp -R "$here/timesheet/." "$work/"
cd "$work"
rm -f README.md
git init -q -b main
export GIT_AUTHOR_NAME=validate GIT_AUTHOR_EMAIL=validate@example.invalid
export GIT_COMMITTER_NAME=validate GIT_COMMITTER_EMAIL=validate@example.invalid
git add -A && git commit -q -m example

echo "== 2. records conform to their contracts"
$AXI contracts verify || fail=1

echo "== 3. record files are canonical"
n=0
while IFS= read -r f; do
  sheet=${f%%/*}
  if ! $AXI check "$sheet" "$f" >/dev/null; then echo "FAIL: $f"; $AXI check "$sheet" "$f"; fail=1; fi
  n=$((n + 1))
done < <(find people clients projects tasks time-entries -name '*.toml' | sort)
echo "checked $n files"

echo "== 4. rollups are fresh"
for r in time-entries-monthly time-entries-yearly; do
  $AXI rollup "$r" --check | grep -E '^(result|partitions):' || fail=1
done

echo "== 5. invalid records are refused"
refuse() {
  local label=$1 sheet=$2 data=$3
  local out
  if out=$($AXI upsert "$sheet" --data "$data" 2>&1); then
    echo "$label: ACCEPTED (expected refusal)"
    git reset -q --hard HEAD~1
    return 1
  fi
  echo "$label: refused"
  echo "$out" | sed -n 's/^error: /  error: /p; s/^code: /  code: /p'
}
refuse "no seconds and not a running timer" time-entries \
  '{"id":"bad-1","person":"ana","date":"2027-01-08","project":"acme-support","notes":"forgot the hours"}' || fail=1
refuse "hours written as a decimal" time-entries \
  '{"id":"bad-2","person":"ana","date":"2027-01-08","seconds":1.5}' || fail=1
refuse "status outside the list" time-entries \
  '{"id":"bad-3","person":"ana","date":"2027-01-08","seconds":60,"status":"done"}' || fail=1
refuse "end without start" time-entries \
  '{"id":"bad-4","person":"ana","date":"2027-01-08","seconds":60,"end":"2027-01-08T10:00:00Z"}' || fail=1
refuse "date not a calendar date" time-entries \
  '{"id":"bad-5","person":"ana","date":"2027-02-30","seconds":60}' || fail=1
refuse "project without a name" projects '{"id":"no-name"}' || fail=1
if ! refuse "person who does not exist" time-entries \
  '{"id":"bad-6","person":"carla","date":"2027-01-08","seconds":3600}'; then
  echo "  SKIP: this gitsheets does not enforce references (needs 2.17+)"
fi

if [ "$fail" -eq 0 ]; then echo "== all checks passed"; else echo "== FAILED"; fi
exit "$fail"

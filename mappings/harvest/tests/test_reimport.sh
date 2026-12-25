#!/usr/bin/env bash
# Test: the Harvest mapping on an invented export, and a re-import after a rename.
#
#   mappings/harvest/tests/test_reimport.sh
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" mappings/harvest/tests/test_reimport.sh
#
# 1. map and load tests/fixture: records validate, the rates reproduce every
#    entry's rate, the invoice's entries attach to its lines
# 2. mapping twice gives byte-identical output
# 3. rename a project and the client in a copy of the export, map again with
#    --existing, load into the same repositories: every id and path is
#    unchanged, the renamed records carry the new names, nothing is duplicated
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
map="$here/../harvest_to_timesheet.py"
load="$here/../load.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
check() { if eval "$2"; then echo "ok: $1"; else echo "FAIL: $1"; fail=1; fi; }
ids() { ( cd "$1" && find . -path ./.git -prune -o -name '*.toml' -print | grep -v '^./.gitsheets' | sort ); }

echo "== 1. map and load"
python3 -I "$map" "$here/fixture" "$work/a" > "$work/a.report"
"$load" "$work/a" > /dev/null
check "five sheets and the ledger loaded" "[ -f '$work/a/repo/projects/website-rebuild.toml' ] && [ -f '$work/a/ledger/invoices/acme-corporation/2026-014.toml' ]"
check "every entry's rate reproduced" "[ \"\$(jq '.issues.rate_check_matches_snapshot' '$work/a.report')\" = 3 ]"
check "all billed entries attached to invoice lines" \
  "[ \"\$(jq '.issues.invoice_entries_not_attributable_to_a_line // 0' '$work/a.report')\" = 0 ]"
check "entries name the ledger invoice" "grep -q '^invoice = \"2026-014\"' '$work/a/repo/time-entries/ana-lima/2026/03/02/harvest-5001.toml'"
check "approval state kept as an extension" "grep -q '^approval_status = \"approved\"' '$work/a/repo/time-entries/ana-lima/2026/03/02/harvest-5001.toml'"

echo "== 2. deterministic"
python3 -I "$map" "$here/fixture" "$work/b" > /dev/null
check "same export, same output" "diff -r -x repo -x ledger '$work/a' '$work/b' >/dev/null"

echo "== 3. re-import after a rename"
cp -R "$here/fixture" "$work/renamed"
sed -i 's/^name = "Website rebuild"$/name = "Website relaunch"/' "$work/renamed/projects/1/101.toml"
sed -i 's/^name = "Acme Corporation"$/name = "Acme Holdings"/' "$work/renamed/clients/1.toml"
before_ts=$(ids "$work/a/repo"); before_l=$(ids "$work/a/ledger")
python3 -I "$map" "$work/renamed" "$work/a" --existing "$work/a/repo" --existing-ledger "$work/a/ledger" > "$work/c.report"
"$load" "$work/a" > /dev/null
check "no timesheet record moved or was added" "[ \"\$(ids '$work/a/repo')\" = \"\$before_ts\" ]"
check "no ledger record moved or was added" "[ \"\$(ids '$work/a/ledger')\" = \"\$before_l\" ]"
check "renamed project kept its id, with the new name" \
  "grep -q '^name = \"Website relaunch\"' '$work/a/repo/projects/website-rebuild.toml'"
check "renamed client kept its id, with the new name" \
  "grep -q '^name = \"Acme Holdings\"' '$work/a/repo/clients/acme-corporation.toml'"
check "time entries still point at the same project" \
  "grep -q '^project = \"website-rebuild\"' '$work/a/repo/time-entries/ana-lima/2026/03/02/harvest-5001.toml'"
check "existing ids were reused, not derived" "[ \"\$(jq '.issues.projects_kept_existing_id' '$work/c.report')\" = 2 ]"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

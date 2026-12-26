#!/usr/bin/env bash
# Validate a Harvest mirror against the Harvest vendor contracts.
#
#   mappings/harvest/validate-mirror.sh <repo> [--branch <name>]
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" mappings/harvest/validate-mirror.sh <repo>
#
# A mirror is a gitsheets repository holding Harvest's records in Harvest's own
# shape: nested objects flattened to parent_child keys, nulls left out, one
# sheet per kind of record. Each sheet below is checked against its contract in
# contracts/harvestapp.com/harvest/ with `gitsheets-axi contracts test`, which
# reads the repository (or the branch) and never writes to it.
#
# It prints counts only, never record contents: per sheet the records checked,
# how many are valid and invalid, and for the invalid ones each failing field
# and rule with the number of records failing it. Array positions are folded,
# so a bad quantity on any invoice line counts under line_items[].quantity.
# A sheet the mirror does not have is reported as absent.
#
# Exit 0 when every record conforms, 1 when any does not, 2 on a usage or tool error.
set -uo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
here=$(cd "$(dirname "$0")" && pwd)
contracts="$here/../../contracts/harvestapp.com/harvest"

usage() { echo "usage: $0 <repo> [--branch <name>]" >&2; exit 2; }
[ $# -ge 1 ] || usage
repo=$1; shift
branch=()
while [ $# -gt 0 ]; do
  case $1 in
    --branch) [ $# -ge 2 ] || usage; branch=(--branch "$2"); shift 2 ;;
    *) usage ;;
  esac
done
cd "$repo" 2>/dev/null || { echo "error: no such directory: $repo" >&2; exit 2; }

# sheet:contract
pairs="time-entries:time-entry users:user clients:client projects:project tasks:task
invoices:invoice expenses:expense estimates:estimate invoice-payments:invoice-payment
user-cost-rates:user-cost-rate company:company project-task-assignments:project-task-assignment
project-user-assignments:project-user-assignment"

# Turn the issue strings gitsheets-axi reports ("<record> <path>: <message> [<contract>]")
# into a tally that keeps no record key and no value.
tally='
def classify:
  .msg as $m
  | (.path | gsub("\\.[0-9]+"; "[]")) as $at
  | if ($m | test("^\"[^\"]+\" is a required property$"))
    then {field: ((if $at == "(root)" then "" else $at + "." end) + ($m | capture("^\"(?<f>[^\"]+)\"").f)),
          rule: "required"}
    else {field: $at,
          rule: (if ($m | test("is not of type \"[a-z]+\"(, \"[a-z]+\")*$"))
                   then "type " + ($m | capture("is not of type (?<t>\"[a-z]+\"(, \"[a-z]+\")*)$").t | gsub("\""; ""))
                 elif ($m | test("is not a \"[a-z-]+\"$")) then "format " + ($m | capture("is not a \"(?<f>[a-z-]+)\"$").f)
                 elif ($m | test(" does not match \"")) then "pattern"
                 elif ($m | test(" is not one of ")) then "enum"
                 elif ($m | test(" was expected$")) then "const"
                 elif ($m | test(" is less than the minimum ")) then "minimum"
                 elif ($m | test(" is too short$|should be non-empty|has less than")) then "minItems"
                 else "other" end)}
    end;
.[0] as $err | .[1] as $help
| ($err | capture("(?<n>[0-9]+) issue\\(s\\) across its records: (?<first>.*)$")) as $c
| ([$c.first] + $help) as $all
| ($all | map(capture("^(?<rec>[^ ]+) (?<path>[^ ]+): (?<msg>.*) \\[[^]]+\\]$"))) as $parsed
| if ($parsed | length) != ($c.n | tonumber) or ($all | length) != ($parsed | length)
  then error("reported \($c.n) issues, parsed \($parsed | length) of \($all | length)") else . end
| ($parsed | map({rec} + classify)) as $issues
| {invalid: ($issues | map(.rec) | unique | length),
   rules: ($issues | unique_by([.rec, .field, .rule]) | group_by([.field, .rule])
           | map({field: .[0].field, rule: .[0].rule, records: length}) | sort_by(-.records, .field))}'

fail=0
for pair in $pairs; do
  sheet=${pair%%:*}; contract=${pair#*:}
  file="$contracts/$contract/v1.toml"
  if ! count=$($AXI "${branch[@]}" count "$sheet" 2>&1); then
    if grep -q 'sheet config not found' <<<"$count"; then echo "$sheet: absent"; continue; fi
    echo "$sheet: ERROR counting records"; fail=2; continue
  fi
  total=$(echo "$count" | sed -n 's/^count: //p')
  out=$($AXI "${branch[@]}" contracts test "$sheet" --against "$file" 2>&1); rc=$?
  if [ "$rc" -eq 0 ] && grep -q '^result: conforms' <<<"$out"; then
    checked=$(echo "$out" | sed -n 's/^records_checked: //p')
    echo "$sheet: $checked records, $checked valid, 0 invalid"
    [ "$checked" = "$total" ] || { echo "  ERROR: checked $checked of $total records"; fail=2; }
    continue
  fi
  if ! grep -q '^code: CONTRACT_UNSATISFIED' <<<"$out"; then
    echo "$sheet: ERROR $(echo "$out" | sed -n 's/^code: //p')"; fail=2; continue
  fi
  err=$(echo "$out" | sed -n 's/^error: //p')
  help=$(echo "$out" | sed -n 's/^help\[[0-9]*\]: \(".*\)$/\1/p')
  if ! result=$(printf '%s\n[%s]\n' "$err" "$help" | jq -sc "$tally" 2>&1); then
    echo "$sheet: ERROR reading the tool's report ($(echo "$result" | grep -o 'reported [0-9]* issues, parsed [0-9]* of [0-9]*'))"
    fail=2; continue
  fi
  invalid=$(echo "$result" | jq .invalid)
  echo "$sheet: $total records, $((total - invalid)) valid, $invalid invalid"
  echo "$result" | jq -r '.rules[] | "  \(.field): \(.rule) \(.records)"'
  [ "$fail" -eq 2 ] || fail=1
done
exit "$fail"

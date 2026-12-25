#!/usr/bin/env bash
# Compare an import against its source mirror, year by year.
#
#   mappings/harvest/compare.sh <out-dir>
#
# Harvest side: report.json (written by harvest_to_timesheet.py from the mirror):
# every entry, and the entries that were mapped with their raw hours x 60.
# Timesheet side: the time-entries-yearly rollup records gitsheets computed in
# <out-dir>/repo, summed over people. drift_minutes is the timesheet's minutes
# less the mapped entries' raw hours x 60: the rounding to whole minutes.
# Also runs `contracts verify` over every imported record. Prints counts and
# totals only.
set -euo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
out=$(cd "$1" && pwd)
cd "$out/repo"

echo "== contracts verify"
$AXI contracts verify
if [ -d "$out/ledger" ]; then (cd "$out/ledger" && $AXI contracts verify); fi

echo "== rollups fresh"
$AXI rollup time-entries-yearly --check | grep -E '^(result|partitions):'

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
$AXI query time-entries-yearly --ndjson-out="$tmp" >/dev/null

echo "== time entries skipped, by reason"
jq -r '.time_entries.skipped | if length == 0 then "none" else to_entries[] | "\(.key): \(.value)" end' "$out/report.json"

echo "== entries and minutes by year"
jq -rn --slurpfile report "$out/report.json" --slurpfile rows <(jq -c . "$tmp") '
  ($rows | map({year: (.date | tostring | .[0:4]), entries, minutes})
         | group_by(.year)
         | map({key: .[0].year, value: {entries: (map(.entries) | add), minutes: (map(.minutes) | add)}})
         | from_entries) as $ts
  | ($report[0].input_by_year) as $h
  | ($report[0].mapped_by_year) as $m
  | (($h | keys) + ($ts | keys) | unique) as $years
  | ["year", "harvest_entries", "mapped_entries", "harvest_hours_x60_mapped", "timesheet_entries",
     "timesheet_minutes", "drift_minutes"],
    ($years[] as $y
      | ($m[$y].hours_x60 // "0" | tonumber) as $hx
      | ($ts[$y].minutes // 0) as $t
      | [$y, ($h[$y].entries // 0), ($m[$y].entries // 0), $hx, ($ts[$y].entries // 0), $t,
         (($t - $hx) * 100 | round / 100)]),
    (($m | map(.hours_x60 | tonumber) | add // 0) as $hx
      | ($ts | map(.minutes) | add // 0) as $t
      | ["total", ($h | map(.entries) | add // 0), ($m | map(.entries) | add // 0), $hx,
         ($ts | map(.entries) | add // 0), $t, (($t - $hx) * 100 | round / 100)])
  | @tsv' | column -t

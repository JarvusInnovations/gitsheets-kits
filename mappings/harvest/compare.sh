#!/usr/bin/env bash
# Compare an import against its source export, year by year.
#
#   mappings/harvest/compare.sh <out-dir>
#
# Harvest side: report.json (written by harvest_to_timesheet.py from the export).
# Timesheet side: the time-entries-yearly rollup records gitsheets computed in
# <out-dir>/repo, summed over people. Also runs `contracts verify` over every
# imported record. Prints counts and hour totals only.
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

echo "== entries and hours by year (harvest | timesheet | difference in seconds)"
jq -rn --slurpfile report "$out/report.json" --slurpfile rows <(jq -c . "$tmp") '
  ($rows | map({year: (.date | tostring | .[0:4]), entries, seconds})
         | group_by(.year)
         | map({key: .[0].year, value: {entries: (map(.entries) | add), seconds: (map(.seconds) | add)}})
         | from_entries) as $ts
  | ($report[0].input_by_year) as $h
  | (($h | keys) + ($ts | keys) | unique) as $years
  | ["year", "harvest_entries", "harvest_hours", "timesheet_entries", "timesheet_hours", "diff_seconds"],
    ($years[] as $y
      | ($h[$y].hours // "0" | tonumber) as $hh
      | ($ts[$y].seconds // 0) as $s
      | [$y, ($h[$y].entries // 0), $hh, ($ts[$y].entries // 0), ($s / 3600 * 100 | round / 100),
         ($s - ($hh * 3600 | round))]),
    (["total",
      ($h | map(.entries) | add),
      ($h | map(.hours | tonumber) | add * 100 | round / 100),
      ($ts | map(.entries) | add),
      ($ts | map(.seconds) | add / 3600 * 100 | round / 100),
      (($ts | map(.seconds) | add) - ($h | map(.hours | tonumber) | add * 3600 | round))])
  | @tsv' | column -t

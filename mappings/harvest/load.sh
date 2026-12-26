#!/usr/bin/env bash
# Load the JSON Lines written by harvest_to_timesheet.py through gitsheets,
# so every record is validated against its contracts, written canonically,
# reference-checked (gitsheets 2.17+), and the rollups are computed:
#
#   <out-dir>/repo     the timesheet: people (with their cost rates), clients, projects, tasks, rates, time-entries
#   <out-dir>/ledger   the ledger: customers, invoices, payments
#
#   mappings/harvest/load.sh <out-dir> [--pdfs <mirror-repo> [--branch <name>]]
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" mappings/harvest/load.sh <out-dir>
#
# Re-import: if a repository already exists it is loaded into, not replaced.
# Map with --existing <out-dir>/repo --existing-ledger <out-dir>/ledger so
# records keep their ids; each sheet is then one upsert, one commit. Records
# that disappeared from Harvest are not deleted.
#
# --pdfs attaches each invoice's PDF from the mirror (invoice-pdfs.tsv), read
# from the branch's git objects (default HEAD), one commit per invoice.
set -euo pipefail
SHEETS_CLI=${SHEETS_CLI:-gitsheets}
SHEETS_AXI=${SHEETS_AXI:-gitsheets-axi}
kit=$(cd "$(dirname "$0")/../.." && pwd)
out=$(cd "$1" && pwd)
pdfs= ref=HEAD
if [ "${2:-}" = "--pdfs" ]; then
  pdfs=$(cd "$3" && pwd)
  if [ "${4:-}" = "--branch" ]; then ref=$5; fi
fi
export GIT_AUTHOR_NAME=harvest-import GIT_AUTHOR_EMAIL=harvest-import@example.invalid
export GIT_COMMITTER_NAME=harvest-import GIT_COMMITTER_EMAIL=harvest-import@example.invalid

load() {  # load <repo> <example> <sheet>...
  local repo=$1 example=$2
  shift 2
  if [ ! -d "$repo" ]; then
    mkdir "$repo"
    ( cd "$repo" && git init -q -b main && cp -R "$kit/$example/.gitsheets" . \
        && rm -f .gitsheets/week-approvals.toml && git add .gitsheets && git commit -q -m "sheets" )
  fi
  cd "$repo"
  for sheet in "$@"; do
    n=$($SHEETS_CLI upsert "$sheet" "$out/$sheet.jsonl" --message "import $sheet from harvest" | wc -l)
    echo "$sheet: $n records written"
  done
  git checkout -q HEAD -- .
}

load "$out/repo" timesheet people clients projects tasks rates time-entries
load "$out/ledger" ledger customers invoices payments

if [ -n "$pdfs" ]; then
  cd "$out/ledger"
  n=0
  tmp=$(mktemp)
  while IFS=$'\t' read -r rec pdf; do
    git -C "$pdfs" cat-file blob "$ref:$pdf" > "$tmp"
    $SHEETS_AXI attachment set invoices "$rec" invoice.pdf --file "$tmp" >/dev/null
    n=$((n + 1))
  done < "$out/invoice-pdfs.tsv"
  rm -f "$tmp"
  git checkout -q HEAD -- .
  echo "invoice PDFs attached: $n"
fi

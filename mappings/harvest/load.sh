#!/usr/bin/env bash
# Load the JSON Lines written by harvest_to_timesheet.py into a new gitsheets
# repository at <out-dir>/repo, through gitsheets itself: every record is
# validated against the Timesheet contracts, written canonically, and
# reference-checked (gitsheets 2.17+), and the rollups are computed.
#
#   mappings/harvest/load.sh <out-dir>
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" mappings/harvest/load.sh <out-dir>
set -euo pipefail
SHEETS_CLI=${SHEETS_CLI:-gitsheets}
kit=$(cd "$(dirname "$0")/../.." && pwd)
out=$(cd "$1" && pwd)
repo="$out/repo"
[ -e "$repo" ] && { echo "refusing: $repo exists" >&2; exit 2; }
mkdir "$repo"
cd "$repo"
git init -q -b main
export GIT_AUTHOR_NAME=harvest-import GIT_AUTHOR_EMAIL=harvest-import@example.invalid
export GIT_COMMITTER_NAME=harvest-import GIT_COMMITTER_EMAIL=harvest-import@example.invalid
export GIT_AUTHOR_DATE=2000-01-01T00:00:00Z GIT_COMMITTER_DATE=2000-01-01T00:00:00Z
cp -R "$kit/timesheet/.gitsheets" .
git add .gitsheets && git commit -q -m "timesheet sheets"
for sheet in people clients projects tasks time-entries; do
  n=$($SHEETS_CLI upsert "$sheet" "$out/$sheet.jsonl" --message "import $sheet from harvest" | wc -l)
  echo "$sheet: $n records written"
done
git checkout -q HEAD -- .

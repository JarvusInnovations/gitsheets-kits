#!/usr/bin/env bash
# The Harvest module's map command, in the sync module calling convention
# (specs/sync-modules.md):
#
#   mappings/harvest/map.sh <mirror-repo> <out-dir> --branch <ref> [--source <name>] [--existing <dir>] [--previous <commit>] [--unsettled <file>] [--negative-hours carry|refuse]
#
# Runs harvest_to_timesheet.py on the mirror at <ref>. With --existing, <dir> is
# a working tree holding both the timesheet's and the ledger's sheets, so it is
# passed as both --existing and --existing-ledger and every record already
# there keeps its id. --source is accepted and not used: Harvest's references
# keep the older spelling, harvest:<resource>/<id>, which the runner resolves
# to the source through the manifest's system. Writes only <out-dir>: one JSON Lines file per sheet,
# report.json and skipped.jsonl, and with --previous conflicts.jsonl.
#
# Exit 0 mapped, 1 refused (the mirror does not validate), 2 usage.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
usage() { sed -n '5p' "$0" | sed 's/^# */usage: /' >&2; exit 2; }
[ $# -ge 2 ] || usage
repo=$1 out=$2; shift 2
args=()
while [ $# -gt 0 ]; do
  case $1 in
    --branch) [ $# -ge 2 ] || usage; args+=(--branch "$2"); shift 2 ;;
    --existing) [ $# -ge 2 ] || usage; args+=(--existing "$2" --existing-ledger "$2"); shift 2 ;;
    --previous|--unsettled) [ $# -ge 2 ] || usage; args+=("$1" "$2"); shift 2 ;;
    --source) [ $# -ge 2 ] || usage; shift 2 ;;
    --negative-hours) [ $# -ge 2 ] || usage; args+=(--negative-hours "$2"); shift 2 ;;
    *) usage ;;
  esac
done
[ -d "$repo" ] || usage
python3 -I "$here/harvest_to_timesheet.py" "$repo" "$out" "${args[@]}" > /dev/null || exit 1

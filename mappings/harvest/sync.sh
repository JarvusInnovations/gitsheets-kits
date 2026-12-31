#!/usr/bin/env bash
# Bring an existing Harvest mirror up to date from the Harvest API v2.
#
#   mappings/harvest/sync.sh <mirror-repo> [--branch <name>] [--since <time>] [--margin <seconds>] [--dry-run]
#   mappings/harvest/sync.sh <mirror-repo> [--branch <name>] --reconcile <sheet> [--from <date> --to <date>] [--remove]
#
# Credentials come from the environment only: HARVEST_ACCESS_TOKEN and
# HARVEST_ACCOUNT_ID. They are handed to curl on a pipe, never on a command
# line, never echoed and never written to disk.
#
# GET requests only. For each sheet the Harvest vendor contracts cover it
# lists the API resource with updated_since, following links.next through
# every page, pausing HARVEST_PAUSE seconds (default 0.3) after each request,
# and checks it got the total_entries the first page announced:
#
#   GET /v2/users  /v2/clients  /v2/projects  /v2/tasks
#   GET /v2/time_entries  /v2/invoices  /v2/expenses  /v2/estimates
#
# Then the rates each project is set up with, whole on every run, with no
# updated_since, so a mirror whose earlier runs did not ask for them catches up:
#
#   GET /v2/task_assignments  /v2/user_assignments
#
# Then two child resources, listed per parent with no updated_since, every page:
#
#   GET /v2/invoices/{id}/payments    for every invoice this run fetched
#   GET /v2/users/{id}/cost_rates     for every user the mirror holds or this run fetched
#
# A payment changes its invoice's due_amount, so the invoice comes back in the
# same run. A cost-rate change may not touch its user, so every user's cost
# rates are asked for on every run. Each child record gets its parent's id
# (invoice_id, user_id), and cost rates their user's slug (user_slug).
#
# Any status other than 200 stops the run with the resource and the status,
# and nothing is written: every list is fetched before anything is loaded.
#
# Watermark. The mirror's export-runs sheet holds one record per run:
# run_id, started_at, finished_at, mode (full or since), updated_since when
# it was used, and per resource and sheet the counts fetched, api_total_entries
# and changed. The next run's updated_since is the latest run's started_at less
# a safety margin (--margin, default 300 seconds), so a record changed while a
# run was fetching is fetched again. --since overrides it. With no run record
# and no --since, the first run fetches everything (mode full).
#
# Reshaping, exactly as the mirror stores records: nested objects flatten to
# parent_child keys (client.id becomes client_id), arrays stay arrays with
# their objects flattened the same way, and null fields are dropped. Users
# keep the slug the mirror already gave them; a new user gets first-last, with
# -<id> appended when that slug is taken. Time entries carry their user's slug
# as user_slug (user-<id> when the user is unknown).
#
# Loading. Each sheet is upserted by vendor id with one
# `gitsheets-axi --branch <branch> upsert` (one commit, none when nothing
# changed). A record whose path moved (an edited spent_date, a project moved
# to another client) has its old file removed in a second commit for that
# sheet, so the id is never on two paths. Then validate-mirror.sh checks the
# branch: if it no longer validates the run exits 1 and writes no run record,
# so the next run fetches the same window again. Otherwise the run record is
# committed. A run that changed nothing commits only its run record: that
# record is the watermark and the audit trail.
#
# Deletions. Harvest's list endpoints never report deleted records, so a sync
# never deletes. --reconcile <sheet> covers every sheet but the child sheets. It lists every id Harvest returns for the
# sheet (in a window, for the dated sheets: time-entries and expenses by
# spent_date, invoices and estimates by issue_date, with --from and --to) and
# reports the ids the mirror holds in the same window that Harvest no longer
# returns, and the ones Harvest has that the mirror lacks. It writes nothing,
# and exits 1 when the mirror holds records Harvest no longer returns.
# With --remove it takes those records out of the mirror, in one commit, and
# exits 0. It asks Harvest for each one by id first and removes only on a 404: a
# record that still exists (its date moved out of the window) is kept and
# named. It refuses when Harvest returned nothing at all for the window.
#
# --dry-run fetches (GET only) and prints, per sheet, what was fetched and
# how many records an upsert would change or move; it writes nothing.
#
# Testing without the network: HARVEST_SYNC_STUB=<dir> answers each request
# from <dir>/<resource>/page-<n>.json (n from the URL's page parameter,
# default 1) with status 200, or the status in <dir>/<resource>/page-<n>.status;
# a missing page is a 404 (a child resource's directory is <dir>/invoices/<id>/payments
# or <dir>/users/<id>/cost_rates). HARVEST_SYNC_STUB_LOG=<file> records each URL asked
# for. HARVEST_SYNC_CLOCK fixes the run's start time. Credentials are not
# needed with the stub.
#
# Needs bash, curl, jq, git and gitsheets-axi (set SHEETS_AXI to override).
# Exit 0 on success, 1 on a failed request, a refused record or a mirror that
# no longer validates, 2 on a usage error.
#
# This is the Harvest module's mirror command (module.toml). Paging, the stub
# mode, reshaping, the watermark, upserts and the run record come from the
# shared library, sync/synclib.sh; what is Harvest's own stays here.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
SL_NAME=sync
SL_API=${HARVEST_API:-https://api.harvestapp.com/v2}
SL_PAUSE=${HARVEST_PAUSE:-0.3}
SL_STUB=${HARVEST_SYNC_STUB:-}
SL_STUB_LOG=${HARVEST_SYNC_STUB_LOG:-}
SL_USER_AGENT='gitsheets-kits harvest sync'
. "$here/../../sync/synclib.sh"

die() { sl_die "$@"; }
usage() { sed -n '4,5p' "$0" | sed 's/^# */usage: /' >&2; exit 2; }
log() { sl_log "$@"; }

# The request headers, on stdout, for curl to read from a pipe.
sl_auth_headers() {
  printf 'Authorization: Bearer %s\nHarvest-Account-Id: %s\n' "$HARVEST_ACCESS_TOKEN" "$HARVEST_ACCOUNT_ID"
}

[ $# -ge 1 ] || usage
repo=$1; shift
branch= since= margin=300 dry=0 reconcile= from= to= remove=0
while [ $# -gt 0 ]; do
  case $1 in
    --branch) [ $# -ge 2 ] || usage; branch=$2; shift 2 ;;
    --since) [ $# -ge 2 ] || usage; since=$2; shift 2 ;;
    --margin) [ $# -ge 2 ] || usage; margin=$2; shift 2 ;;
    --dry-run) dry=1; shift ;;
    --remove) remove=1; shift ;;
    --reconcile) [ $# -ge 2 ] || usage; reconcile=$2; shift 2 ;;
    --from) [ $# -ge 2 ] || usage; from=$2; shift 2 ;;
    --to) [ $# -ge 2 ] || usage; to=$2; shift 2 ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0"; exit 0 ;;
    *) usage ;;
  esac
done
[[ $margin =~ ^[0-9]+$ ]] || usage
[ "$remove" = 0 ] || [ -n "$reconcile" ] || usage
repo=$(cd "$repo" 2>/dev/null && pwd) || { echo "sync: no such directory" >&2; exit 2; }
[ -n "$branch" ] || branch=$(git -C "$repo" branch --show-current)
git -C "$repo" rev-parse --verify -q "refs/heads/$branch" >/dev/null || die "no branch $branch in the mirror"
if [ -z "$SL_STUB" ]; then
  [ -n "${HARVEST_ACCESS_TOKEN:-}" ] && [ -n "${HARVEST_ACCOUNT_ID:-}" ] \
    || die "set HARVEST_ACCESS_TOKEN and HARVEST_ACCOUNT_ID in the environment"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
axi() { sl_axi "$@"; }

# sheet:resource:date field for reconcile windows
SHEETS="users:users: clients:clients: projects:projects: tasks:tasks:
time-entries:time_entries:spent_date invoices:invoices:issue_date
expenses:expenses:spent_date estimates:estimates:issue_date"
# Listed whole on every run.
WHOLE="project-task-assignments:task_assignments: project-user-assignments:user_assignments:"
# Child resources: sheet:parent resource:child path:list key:parent id field
CHILDREN="invoice-payments:invoices:payments:invoice_payments:invoice_id
user-cost-rates:users:cost_rates:cost_rates:user_id"

fetch_list() { sl_fetch_list "$@"; }

# fetch_children <parent resource> <child path> <list key> <parent id field> <ids file> <out.ndjson>:
# every child of every parent, each with its parent's id; the total is the sum.
fetch_children() {
  local pres=$1 child=$2 key=$3 pkey=$4 ids=$5 out=$6 id sum=0
  : > "$out"
  while read -r id; do
    fetch_list "$pres/$id/$child" "" "$work/child.ndjson" "$key"
    jq -c --arg pk "$pkey" --argjson pid "$id" '. + {($pk): $pid}' "$work/child.ndjson" >> "$out"
    sum=$((sum + $(cat "$work/child.ndjson.total")))
  done < "$ids"
  echo "$sum" > "$out.total"
}

JQ_LIB=$SL_JQ_LIB

# The path of a record in its sheet, as the mirror files it (without .toml).
path_expr() {
  case $1 in
    users)            echo '"\(.slug)"' ;;
    projects)         echo '"\(.client_id)/\(.id)"' ;;
    time-entries)     echo '"\(.user_slug)/\(.spent_date[0:4])/\(.spent_date[5:7])/\(.spent_date[8:10])/\(.id)"' ;;
    expenses)         echo '"\(.spent_date[0:4])/\(.spent_date[5:7])/\(.id)"' ;;
    invoices|estimates) echo '"\(.issue_date[0:4])/\(.id)"' ;;
    invoice-payments) echo '"\(.invoice_id)/\(.id)"' ;;
    project-*-assignments) echo '"\(.project_id)/\(.id)"' ;;
    user-cost-rates)  echo '"\(.user_slug)/\(.id)"' ;;
    *)                echo '"\(.id)"' ;;
  esac
}

sheet_root() { sl_sheet_root "$@"; }

# ------------------------------------------------------------- reconcile ----
if [ -n "$reconcile" ]; then
  res= field=
  for s in $SHEETS $WHOLE; do
    IFS=: read -r sn r f <<<"$s"
    if [ "$sn" = "$reconcile" ]; then res=$r; field=$f; fi
  done
  [ -n "$res" ] || die "--reconcile: no such sheet: $reconcile"
  if [ -n "$field" ]; then
    [ -n "$from" ] && [ -n "$to" ] || die "--reconcile $reconcile needs --from and --to (YYYY-MM-DD)"
    [[ $from =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && $to =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || usage
    query="from=$from&to=$to"
  else
    [ -z "$from$to" ] || die "--reconcile $reconcile lists every record; --from and --to are for dated sheets"
    query=
  fi
  fetch_list "$res" "$query" "$work/vendor.ndjson"
  filters=()
  [ -z "$field" ] || filters=(--filter "$field>=$from" --filter "$field<=$to")
  axi query "$reconcile" "${filters[@]}" --ndjson-out="$work/mirror.ndjson" >/dev/null
  jq -s --slurpfile v "$work/vendor.ndjson" '
    (map(.id) | unique) as $m | ($v | map(.id) | unique) as $h
    | {mirror: ($m | length), harvest: ($h | length), mirror_only: ($m - $h), harvest_only: ($h - $m)}' \
    "$work/mirror.ndjson" > "$work/result.json"
  jq -r --arg s "$reconcile" --arg w "${field:+ with $field from $from to $to}" '
    "\($s)\($w): \(.harvest) in Harvest, \(.mirror) in the mirror",
    "in the mirror but no longer returned by Harvest: \(.mirror_only | length)",
    (.mirror_only[] | "  \(.)"),
    "in Harvest but not in the mirror (a sync adds them): \(.harvest_only | length)",
    (.harvest_only[] | "  \(.)")' "$work/result.json"
  [ "$(jq '.mirror_only | length' "$work/result.json")" != 0 ] || exit 0
  [ "$remove" = 1 ] || exit 1
  [ "$(jq '.harvest' "$work/result.json")" != 0 ] || die "$reconcile: Harvest returned no records at all; nothing was removed"
  : > "$work/remove"
  while read -r id one path; do
    code=$(sl_http_get "$SL_API/$one" "$work/body")
    sleep "$SL_PAUSE"
    case $code in
      404) echo "$path" >> "$work/remove" ;;
      200) echo "kept $id: Harvest still has it; a sync brings it up to date" ;;
      *) die "GET /$one returned HTTP $code; nothing was removed" ;;
    esac
  done < <(jq -r --slurpfile r "$work/result.json" --arg res "$res" "
    select(.id as \$i | \$r[0].mirror_only | index(\$i))
    | \"\(.id) \(if .project_id and (\$res | endswith(\"_assignments\")) then \"projects/\(.project_id)/\" else \"\" end)\(\$res)/\(.id) \" + ($(path_expr "$reconcile"))" "$work/mirror.ndjson")
  n=$(($(wc -l < "$work/remove")))
  if [ "$n" -gt 0 ]; then
    axi delete "$reconcile" --stdin --message "chore($reconcile): remove $n record(s) deleted in Harvest" < "$work/remove" >/dev/null \
      || die "$reconcile: the delete was refused; nothing was removed"
  fi
  echo "removed from the mirror: $n"
  exit 0
fi

# ----------------------------------------------------------------- sync ----
[ -n "$(sheet_root export-runs)" ] || die "the mirror has no export-runs sheet (.gitsheets/export-runs.toml) to keep its watermark in"
started=${HARVEST_SYNC_CLOCK:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}
mode=since
if [ -z "$since" ]; then
  since=$(sl_watermark export-runs "$margin")
  [ -n "$since" ] || mode=full
fi
log "sync $mode${since:+, updated since $since}"
query=${since:+updated_since=$since}

for s in $SHEETS; do
  IFS=: read -r sn res _ <<<"$s"
  [ -n "$(sheet_root "$sn")" ] || die "the mirror has no $sn sheet"
  fetch_list "$res" "$query" "$work/$res.ndjson"
done
for s in $WHOLE; do
  IFS=: read -r sn res _ <<<"$s"
  [ -n "$(sheet_root "$sn")" ] || die "the mirror has no $sn sheet"
  fetch_list "$res" "" "$work/$res.ndjson"
done
for c in $CHILDREN; do
  [ -n "$(sheet_root "${c%%:*}")" ] || die "the mirror has no ${c%%:*} sheet"
done

# Users: keep the mirror's slugs; new users get first-last, -<id> on a clash.
axi query users --ndjson-out="$work/users.existing.ndjson" >/dev/null
jq -s --slurpfile ex "$work/users.existing.ndjson" "$JQ_LIB"'
  ($ex | map({key: (.id | tostring), value: .slug}) | from_entries) as $known
  | map({id: (.id | tostring), base: ([.first_name, .last_name] | map(select(. != null)) | join(" ") | slugify)})
  | (map(select($known[.id] == null)) | group_by(.base)) as $groups
  | reduce $groups[] as $g ($known;
      reduce $g[] as $u (.;
        .[$u.id] = (if ($g | length) > 1 or ([.[]] | index($u.base)) != null
                    then "\($u.base)-\($u.id)" else $u.base end)))' \
  "$work/users.ndjson" > "$work/slugs.json"

# Child resources: payments of the invoices this run fetched; cost rates of
# every user the mirror holds or this run fetched.
jq -r '.id' "$work/invoices.ndjson" | sort -n -u > "$work/invoices.ids"
jq -r '.id' "$work/users.ndjson" "$work/users.existing.ndjson" | sort -n -u > "$work/users.ids"
for c in $CHILDREN; do
  IFS=: read -r sn pres child key pkey <<<"$c"
  fetch_children "$pres" "$child" "$key" "$pkey" "$work/$pres.ids" "$work/$pres-$child.ndjson"
done

LOADS=
for s in $SHEETS $WHOLE; do
  IFS=: read -r sn res _ <<<"$s"
  LOADS="$LOADS $sn:$res"
  case $sn in
    users)        jq -c --slurpfile m "$work/slugs.json" "$JQ_LIB"'clean | . + {slug: $m[0][.id | tostring]}' ;;
    time-entries) jq -c --slurpfile m "$work/slugs.json" "$JQ_LIB"'clean | . + {user_slug: ($m[0][.user_id | tostring] // "user-\(.user_id)")}' ;;
    *)            jq -c "$JQ_LIB"'clean' ;;
  esac < "$work/$res.ndjson" > "$work/$sn.records"
done
for c in $CHILDREN; do
  IFS=: read -r sn pres child _ _ <<<"$c"
  LOADS="$LOADS $sn:$pres-$child"
  case $sn in
    user-cost-rates) jq -c --slurpfile m "$work/slugs.json" "$JQ_LIB"'clean | . + {user_slug: ($m[0][.user_id | tostring] // "user-\(.user_id)")}' ;;
    *)               jq -c "$JQ_LIB"'clean' ;;
  esac < "$work/$pres-$child.ndjson" > "$work/$sn.records"
done

msg_since=${since:+ (updated since $since)}
fetched='{}' totals='{}' changed='{}'
for s in $LOADS; do
  IFS=: read -r sn res <<<"$s"
  res=${res/-//}
  file="$work/$sn.records"
  n=$(($(wc -l < "$file")))
  fetched=$(jq -c --arg k "$res" --argjson n "$n" '.[$k] = $n' <<<"$fetched")
  totals=$(jq -c --arg k "$res" --argjson n "$(cat "$work/${res/\//-}.ndjson.total")" '.[$k] = $n' <<<"$totals")
  sl_upsert_sheet "$sn" "$file" "$(path_expr "$sn")" "chore($sn): sync from Harvest API$msg_since" "$dry"
  changed=$(jq -c --arg k "$sn" --argjson n "$SL_WILL" '.[$k] = $n' <<<"$changed")
  if [ "$dry" = 1 ]; then
    echo "$sn: fetched $n, would change $SL_WILL, would move $SL_MOVED"
  else
    echo "$sn: fetched $n, changed $SL_WILL, moved $SL_MOVED"
  fi
done
[ "$dry" = 0 ] || { echo "dry run: nothing was written"; exit 0; }

if ! "$here/validate-mirror.sh" "$repo" --branch "$branch" > "$work/validate.out" 2>&1; then
  cat "$work/validate.out" >&2
  die "the mirror no longer validates against the Harvest vendor contracts; no run record was written"
fi
finished=${HARVEST_SYNC_CLOCK_FINISHED:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}
record=$(jq -nc --arg started "$started" --arg finished "$finished" --arg mode "$mode" --arg since "$since" \
  --argjson fetched "$fetched" --argjson totals "$totals" --argjson changed "$changed" '
  {run_id: ($started | gsub(":"; "")), started_at: $started, finished_at: $finished, mode: $mode,
   fetched: $fetched, api_total_entries: $totals, changed: $changed}
  + (if $since != "" then {updated_since: $since} else {} end)')
sl_record_run export-runs "$record" "chore(export-runs): record a $mode sync run"
echo "run recorded: ${started//:/}"

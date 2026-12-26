#!/usr/bin/env bash
# Bring an existing Harvest mirror up to date from the Harvest API v2.
#
#   mappings/harvest/sync.sh <mirror-repo> [--branch <name>] [--since <time>] [--margin <seconds>] [--dry-run]
#   mappings/harvest/sync.sh <mirror-repo> [--branch <name>] --reconcile <sheet> [--from <date> --to <date>]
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
# never deletes. --reconcile does not cover the child sheets. --reconcile <sheet> lists every id Harvest returns for the
# sheet (in a window, for the dated sheets: time-entries and expenses by
# spent_date, invoices and estimates by issue_date, with --from and --to) and
# reports the ids the mirror holds in the same window that Harvest no longer
# returns, and the ones Harvest has that the mirror lacks. It writes nothing,
# and exits 1 when the mirror holds records Harvest no longer returns.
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
set -euo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
API=${HARVEST_API:-https://api.harvestapp.com/v2}
PAUSE=${HARVEST_PAUSE:-0.3}
here=$(cd "$(dirname "$0")" && pwd)

die() { echo "sync: $*" >&2; exit 1; }
usage() { sed -n '3,4p' "$0" | sed 's/^# */usage: /' >&2; exit 2; }
log() { echo "$*" >&2; }

[ $# -ge 1 ] || usage
repo=$1; shift
branch= since= margin=300 dry=0 reconcile= from= to=
while [ $# -gt 0 ]; do
  case $1 in
    --branch) [ $# -ge 2 ] || usage; branch=$2; shift 2 ;;
    --since) [ $# -ge 2 ] || usage; since=$2; shift 2 ;;
    --margin) [ $# -ge 2 ] || usage; margin=$2; shift 2 ;;
    --dry-run) dry=1; shift ;;
    --reconcile) [ $# -ge 2 ] || usage; reconcile=$2; shift 2 ;;
    --from) [ $# -ge 2 ] || usage; from=$2; shift 2 ;;
    --to) [ $# -ge 2 ] || usage; to=$2; shift 2 ;;
    -h|--help) sed -n '2,77p' "$0"; exit 0 ;;
    *) usage ;;
  esac
done
[[ $margin =~ ^[0-9]+$ ]] || usage
repo=$(cd "$repo" 2>/dev/null && pwd) || { echo "sync: no such directory" >&2; exit 2; }
[ -n "$branch" ] || branch=$(git -C "$repo" branch --show-current)
git -C "$repo" rev-parse --verify -q "refs/heads/$branch" >/dev/null || die "no branch $branch in the mirror"
if [ -z "${HARVEST_SYNC_STUB:-}" ]; then
  [ -n "${HARVEST_ACCESS_TOKEN:-}" ] && [ -n "${HARVEST_ACCOUNT_ID:-}" ] \
    || die "set HARVEST_ACCESS_TOKEN and HARVEST_ACCOUNT_ID in the environment"
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
axi() { (cd "$repo" && $AXI --branch "$branch" "$@"); }

# sheet:resource:date field for reconcile windows
SHEETS="users:users: clients:clients: projects:projects: tasks:tasks:
time-entries:time_entries:spent_date invoices:invoices:issue_date
expenses:expenses:spent_date estimates:estimates:issue_date"
# Child resources: sheet:parent resource:child path:list key:parent id field
CHILDREN="invoice-payments:invoices:payments:invoice_payments:invoice_id
user-cost-rates:users:cost_rates:cost_rates:user_id"

# ------------------------------------------------------------------ HTTP ----
# http_get <url> <body-file>: prints the status code. GET only.
http_get() {
  local url=$1 body=$2
  if [ -n "${HARVEST_SYNC_STUB:-}" ]; then
    [ -z "${HARVEST_SYNC_STUB_LOG:-}" ] || echo "$url" >> "$HARVEST_SYNC_STUB_LOG"
    local path=${url#*/v2/} page=1
    local res=${path%%\?*}
    if [[ $url =~ [?\&]page=([0-9]+) ]]; then page=${BASH_REMATCH[1]}; fi
    local f="$HARVEST_SYNC_STUB/$res/page-$page"
    if [ -f "$f.status" ]; then : > "$body"; cat "$f.status"; return; fi
    if [ -f "$f.json" ]; then cp "$f.json" "$body"; echo 200; else : > "$body"; echo 404; fi
    return
  fi
  printf 'Authorization: Bearer %s\nHarvest-Account-Id: %s\n' "$HARVEST_ACCESS_TOKEN" "$HARVEST_ACCOUNT_ID" \
    | curl -sS -o "$body" -w '%{http_code}' -H @- -H 'User-Agent: gitsheets-kits harvest sync' \
        -H 'Accept: application/json' "$url" || echo 000
}

# fetch_list <resource> <query> <out.ndjson> [<list key>]: every page, one
# object per line. The list key defaults to the resource.
fetch_list() {
  local res=$1 query=$2 out=$3 key=${4:-$1} url code total= page=0
  url="$API/$res?per_page=2000${query:+&$query}"
  : > "$out"
  while [ -n "$url" ]; do
    case $url in "$API/"*) ;; *) die "$res: refusing to follow a next link off $API" ;; esac
    page=$((page + 1))
    log "GET /${url#"$API/"}"
    code=$(http_get "$url" "$work/body")
    [ "$code" = 200 ] || die "GET /$res (page $page) returned HTTP $code; nothing was written"
    [ -n "$total" ] || total=$(jq -r '.total_entries' "$work/body")
    jq -c --arg k "$key" '.[$k][]' "$work/body" >> "$out"
    url=$(jq -r '.links.next // empty' "$work/body")
    sleep "$PAUSE"
  done
  local got
  got=$(($(wc -l < "$out")))
  [ "$got" = "$total" ] || die "$res: fetched $got records but total_entries said $total; nothing was written"
  echo "$total" > "$out.total"
}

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

# ------------------------------------------------------------- reshaping ----
JQ_LIB='
def flat: reduce to_entries[] as $e ({};
  if ($e.value|type) == "object" then
    . + ($e.value | flat | with_entries(.key = $e.key + "_" + .key))
  elif ($e.value|type) == "array" then
    .[$e.key] = ($e.value | map(if type == "object" then flat else . end))
  else .[$e.key] = $e.value end);
def drop_nulls: if type == "object" then with_entries(select(.value != null) | .value |= drop_nulls)
                elif type == "array" then map(drop_nulls) else . end;
def clean: flat | drop_nulls;
def slugify: ascii_downcase | gsub("[^a-z0-9]+"; "-") | gsub("^-+|-+$"; "");
'

# The path of a record in its sheet, as the mirror files it (without .toml).
path_expr() {
  case $1 in
    users)            echo '"\(.slug)"' ;;
    projects)         echo '"\(.client_id)/\(.id)"' ;;
    time-entries)     echo '"\(.user_slug)/\(.spent_date[0:4])/\(.spent_date[5:7])/\(.spent_date[8:10])/\(.id)"' ;;
    expenses)         echo '"\(.spent_date[0:4])/\(.spent_date[5:7])/\(.id)"' ;;
    invoices|estimates) echo '"\(.issue_date[0:4])/\(.id)"' ;;
    invoice-payments) echo '"\(.invoice_id)/\(.id)"' ;;
    user-cost-rates)  echo '"\(.user_slug)/\(.id)"' ;;
    *)                echo '"\(.id)"' ;;
  esac
}

sheet_root() {
  git -C "$repo" show "$branch:.gitsheets/$1.toml" 2>/dev/null | sed -n "s/^root = ['\"]\(.*\)['\"]$/\1/p"
}

# The ids the mirror holds in a sheet, with their paths: {"<id>": "<path>"}.
existing_paths() {
  local root
  root=$(sheet_root "$1")
  git -C "$repo" ls-tree -r --name-only "$branch" -- "$root/" \
    | sed -n "s#^$root/\(.*\)\.toml\$#\1#p" \
    | jq -R -s 'split("\n") | map(select(length > 0)) | map({key: (split("/") | last), value: .}) | from_entries'
}

# ------------------------------------------------------------- reconcile ----
if [ -n "$reconcile" ]; then
  res= field=
  for s in $SHEETS; do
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
  [ "$(jq '.mirror_only | length' "$work/result.json")" = 0 ] || exit 1
  exit 0
fi

# ----------------------------------------------------------------- sync ----
[ -n "$(sheet_root export-runs)" ] || die "the mirror has no export-runs sheet (.gitsheets/export-runs.toml) to keep its watermark in"
started=${HARVEST_SYNC_CLOCK:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}
mode=since
if [ -z "$since" ]; then
  axi query export-runs --ndjson-out="$work/runs.ndjson" >/dev/null
  last=$(jq -rs 'map(.started_at) | max // empty' "$work/runs.ndjson")
  if [ -n "$last" ]; then
    since=$(jq -rn --arg t "$last" --argjson m "$margin" '$t | fromdateiso8601 - $m | todateiso8601')
  else
    mode=full
  fi
fi
log "sync $mode${since:+, updated since $since}"
query=${since:+updated_since=$since}

for s in $SHEETS; do
  IFS=: read -r sn res _ <<<"$s"
  [ -n "$(sheet_root "$sn")" ] || die "the mirror has no $sn sheet"
  fetch_list "$res" "$query" "$work/$res.ndjson"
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
for s in $SHEETS; do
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
  # Records whose id is in the mirror at another path: the old file goes.
  existing_paths "$sn" > "$work/paths.json"
  jq -r --slurpfile p "$work/paths.json" "($(path_expr "$sn")) as \$new
    | (.id | tostring) as \$id | \$p[0][\$id] // empty | select(. != \$new)" "$file" > "$work/moved"
  moved=$(grep -c . "$work/moved" || true)
  will=0
  if [ "$n" -gt 0 ]; then
    out=$(axi upsert "$sn" --dry-run < "$file" 2>&1) || die "$sn: the dry run was refused: $(sed -n 's/^error: //p' <<<"$out")"
    will=$(sed -n 's/^willChange: //p' <<<"$out")
    bad=$(sed -n 's/^invalid: //p' <<<"$out")
    [ "${bad:-0}" = 0 ] || die "$sn: $bad fetched records would be refused by the sheet; nothing more was written"
  fi
  changed=$(jq -c --arg k "$sn" --argjson n "${will:-0}" '.[$k] = $n' <<<"$changed")
  if [ "$dry" = 1 ]; then
    echo "$sn: fetched $n, would change ${will:-0}, would move $moved"
    continue
  fi
  if [ "${will:-0}" -gt 0 ]; then
    axi upsert "$sn" --message "chore($sn): sync from Harvest API$msg_since" < "$file" >/dev/null \
      || die "$sn: the upsert was refused"
  fi
  if [ "$moved" -gt 0 ]; then
    axi delete "$sn" --stdin --message "chore($sn): remove the old paths of records that moved" < "$work/moved" >/dev/null \
      || die "$sn: could not remove the old paths of moved records"
  fi
  echo "$sn: fetched $n, changed ${will:-0}, moved $moved"
done
[ "$dry" = 0 ] || { echo "dry run: nothing was written"; exit 0; }

if ! "$here/validate-mirror.sh" "$repo" --branch "$branch" > "$work/validate.out" 2>&1; then
  cat "$work/validate.out" >&2
  die "the mirror no longer validates against the Harvest vendor contracts; no run record was written"
fi
finished=${HARVEST_SYNC_CLOCK_FINISHED:-$(date -u +%Y-%m-%dT%H:%M:%SZ)}
jq -nc --arg started "$started" --arg finished "$finished" --arg mode "$mode" --arg since "$since" \
  --argjson fetched "$fetched" --argjson totals "$totals" --argjson changed "$changed" '
  {run_id: ($started | gsub(":"; "")), started_at: $started, finished_at: $finished, mode: $mode,
   fetched: $fetched, api_total_entries: $totals, changed: $changed}
  + (if $since != "" then {updated_since: $since} else {} end)' \
  | axi upsert export-runs --message "chore(export-runs): record a $mode sync run" >/dev/null \
  || die "could not write the run record"
echo "run recorded: ${started//:/}"

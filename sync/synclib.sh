# The shared library for sync modules written in bash (specs/sync-modules.md).
# Source it from a module's mirror command:
#
#   . "$kit/sync/synclib.sh"
#
# The caller sets, before calling:
#
#   repo, branch    the mirror repository and the branch the module writes
#   work            a temporary folder the caller removes
#   SL_NAME         the prefix of messages (default: sync)
#   SL_API          the API's base URL; next links must stay under it
#   SL_PAUSE        seconds to pause after each request (default 0.3)
#   SL_STUB         a folder of canned pages: the offline stub mode (below)
#   SL_STUB_LOG     a file each requested URL is appended to, in stub mode
#   SL_USER_AGENT   the User-Agent header
#
# and defines sl_auth_headers, which prints the module's request headers
# (credentials) on stdout. They reach curl on a pipe, never on a command line,
# and are never printed or written to disk.
#
# Offline stub mode: with SL_STUB set, a GET of $SL_API/<resource>?...page=<n>
# is answered from $SL_STUB/<resource>/page-<n>.json (n defaults to 1) with
# status 200, or with the status in $SL_STUB/<resource>/page-<n>.status; a
# missing page is a 404. No credentials are needed.
#
# Needs bash, curl, jq, git and gitsheets-axi (set SHEETS_AXI to override).

AXI=${SHEETS_AXI:-gitsheets-axi}
SL_NAME=${SL_NAME:-sync}
SL_PAUSE=${SL_PAUSE:-0.3}
SL_USER_AGENT=${SL_USER_AGENT:-gitsheets-kits sync}

sl_die() { echo "$SL_NAME: $*" >&2; exit 1; }
sl_log() { echo "$*" >&2; }
sl_axi() { (cd "$repo" && $AXI --branch "$branch" "$@"); }

# sl_http_get <url> <body-file>: prints the status code. GET only.
sl_http_get() {
  local url=$1 body=$2
  if [ -n "${SL_STUB:-}" ]; then
    [ -z "${SL_STUB_LOG:-}" ] || echo "$url" >> "$SL_STUB_LOG"
    local path=${url#"$SL_API/"} page=1
    local res=${path%%\?*}
    if [[ $url =~ [?\&]page=([0-9]+) ]]; then page=${BASH_REMATCH[1]}; fi
    local f="$SL_STUB/$res/page-$page"
    if [ -f "$f.status" ]; then : > "$body"; cat "$f.status"; return; fi
    if [ -f "$f.json" ]; then cp "$f.json" "$body"; echo 200; else : > "$body"; echo 404; fi
    return
  fi
  sl_auth_headers \
    | curl -sS -o "$body" -w '%{http_code}' -H @- -H "User-Agent: $SL_USER_AGENT" \
        -H 'Accept: application/json' "$url" || echo 000
}

# sl_fetch_list <resource> <query> <out.ndjson> [<list key>]: every page of a
# JSON list, one object per line. Follows links.next, refuses a next link off
# $SL_API, stops on any status but 200, and checks the count against the
# total_entries the first page announced (written to <out.ndjson>.total).
# The list key defaults to the resource.
sl_fetch_list() {
  local res=$1 query=$2 out=$3 key=${4:-$1} url code total= page=0
  url="$SL_API/$res?per_page=2000${query:+&$query}"
  : > "$out"
  while [ -n "$url" ]; do
    case $url in "$SL_API/"*) ;; *) sl_die "$res: refusing to follow a next link off $SL_API" ;; esac
    page=$((page + 1))
    sl_log "GET /${url#"$SL_API/"}"
    code=$(sl_http_get "$url" "$work/body")
    [ "$code" = 200 ] || sl_die "GET /$res (page $page) returned HTTP $code; nothing was written"
    [ -n "$total" ] || total=$(jq -r '.total_entries' "$work/body")
    jq -c --arg k "$key" '.[$k][]' "$work/body" >> "$out"
    url=$(jq -r '.links.next // empty' "$work/body")
    sleep "$SL_PAUSE"
  done
  local got
  got=$(($(wc -l < "$out")))
  [ "$got" = "$total" ] || sl_die "$res: fetched $got records but total_entries said $total; nothing was written"
  echo "$total" > "$out.total"
}

# Reshaping a vendor object as a mirror stores it: nested objects flatten to
# parent_child keys, arrays stay arrays with their objects flattened the same
# way, and null fields are dropped (clean).
SL_JQ_LIB='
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

# sl_sheet_root <sheet>: the sheet's root on the branch; empty when the branch
# has no config for it.
sl_sheet_root() {
  git -C "$repo" show "$branch:.gitsheets/$1.toml" 2>/dev/null | sed -n "s/^root = ['\"]\(.*\)['\"]$/\1/p"
}

# sl_existing_paths <sheet>: the ids the branch holds in a sheet, with their
# paths: {"<id>": "<path>"}. The id is the last segment of the path.
sl_existing_paths() {
  local root
  root=$(sl_sheet_root "$1")
  git -C "$repo" ls-tree -r --name-only "$branch" -- "$root/" \
    | sed -n "s#^$root/\(.*\)\.toml\$#\1#p" \
    | jq -R -s 'split("\n") | map(select(length > 0)) | map({key: (split("/") | last), value: .}) | from_entries'
}

# sl_watermark <sheet> <margin seconds>: the latest run's started_at less the
# margin, from the watermark sheet; empty when there is no run record.
sl_watermark() {
  local last
  sl_axi query "$1" --ndjson-out="$work/runs.ndjson" >/dev/null
  last=$(jq -rs 'map(.started_at) | max // empty' "$work/runs.ndjson")
  [ -n "$last" ] || return 0
  jq -rn --arg t "$last" --argjson m "$2" '$t | fromdateiso8601 - $m | todateiso8601'
}

# sl_upsert_sheet <sheet> <records.ndjson> <path jq expression> <message> <dry 0|1>
# Upserts a sheet by vendor id in one commit (none when nothing changed). A
# record whose id the branch holds at another path has its old file removed in
# a second commit, so an id is never on two paths. A dry run writes nothing.
# Sets SL_WILL (records changed) and SL_MOVED (records moved). Stops the run if
# any record would be refused.
sl_upsert_sheet() {
  local sn=$1 file=$2 pexpr=$3 msg=$4 dry=$5 n out bad
  n=$(($(wc -l < "$file")))
  sl_existing_paths "$sn" > "$work/paths.json"
  jq -r --slurpfile p "$work/paths.json" "($pexpr) as \$new
    | (.id | tostring) as \$id | \$p[0][\$id] // empty | select(. != \$new)" "$file" > "$work/moved"
  SL_MOVED=$(grep -c . "$work/moved" || true)
  SL_WILL=0
  if [ "$n" -gt 0 ]; then
    out=$(sl_axi upsert "$sn" --dry-run < "$file" 2>&1) || sl_die "$sn: the dry run was refused: $(sed -n 's/^error: //p' <<<"$out")"
    SL_WILL=$(sed -n 's/^willChange: //p' <<<"$out")
    bad=$(sed -n 's/^invalid: //p' <<<"$out")
    [ "${bad:-0}" = 0 ] || sl_die "$sn: $bad fetched records would be refused by the sheet; nothing more was written"
  fi
  SL_WILL=${SL_WILL:-0}
  [ "$dry" = 0 ] || return 0
  if [ "$SL_WILL" -gt 0 ]; then
    sl_axi upsert "$sn" --message "$msg" < "$file" >/dev/null || sl_die "$sn: the upsert was refused"
  fi
  if [ "$SL_MOVED" -gt 0 ]; then
    sl_axi delete "$sn" --stdin --message "chore($sn): remove the old paths of records that moved" < "$work/moved" >/dev/null \
      || sl_die "$sn: could not remove the old paths of moved records"
  fi
}

# sl_record_run <sheet> <run record JSON> <message>: commits the run record,
# which is the watermark and the audit trail.
sl_record_run() {
  sl_axi upsert "$1" --message "$3" <<<"$2" >/dev/null || sl_die "could not write the run record"
}

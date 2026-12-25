#!/usr/bin/env bash
# Can a markdown sheet implement a contract written with no thought of markdown?
#
#   tests/test_markdown_sheet.sh
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" tests/test_markdown_sheet.sh
#
# Builds a throwaway repository with the time-entry v1 contract vendored and
# three markdown sheets that all declare implements = time-entry v1:
#
#   md-ext     body = 'x_detail'  (an extension field holds the body)
#   md-notes   body = 'notes'     (a contract field holds the body)
#   md-strict  body = 'notes', plus a local rule notes minLength = 1
#
# and reports what passes.
set -uo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
cd "$work"
git init -q -b main
mkdir -p .gitsheets/contracts/gitsheets.io/timesheet/time-entry
cp "$here/contracts/gitsheets.io/timesheet/time-entry/v1.toml" .gitsheets/contracts/gitsheets.io/timesheet/time-entry/
sheet() {  # sheet <name> <body field> [extra toml]
  cat > ".gitsheets/$1.toml" <<TOML
[gitsheet]
root = '$1'
path = '\${{ person }}/\${{ date: YYYY/MM/DD }}/\${{ id }}'
implements = ['gitsheets.io/timesheet/time-entry/v1']

[gitsheet.format]
type = 'markdown'
body = '$2'
${3:-}
TOML
}
sheet md-ext x_detail
sheet md-notes notes
sheet md-strict notes "
[gitsheet.schema]
type = 'object'

[gitsheet.schema.properties.notes]
type = 'string'
minLength = 1"
git add -A && git commit -q -m sheets

expect() {  # expect <ok|refused> <label> <sheet> <json>
  local want=$1 label=$2 out got
  if out=$($AXI upsert "$3" --data "$4" 2>&1); then got=ok; else got=refused; fi
  if [ "$got" = "$want" ]; then echo "ok: $label ($got)"
  else echo "FAIL: $label: expected $want, got $got"; echo "$out" | sed -n 's/^error: /  /p'; fail=1; fi
}
body_of() { git show "HEAD:$1" | awk 'f; /^\+\+\+$/ {n++; if (n == 2) f = 1}' | sed '1{/^$/d}'; }

echo "== body is an extension field (x_detail)"
expect ok "entry with a markdown body" md-ext \
  '{"id":"e1","person":"ana","date":"2027-01-04","minutes":60,"project":"acme","notes":"Homepage layout","x_detail":"Did *three* things:\n\n* one\n* two"}'
expect ok "entry with no body (x_detail null)" md-ext \
  '{"id":"e2","person":"ana","date":"2027-01-04","minutes":30,"project":"acme","notes":"Check-in","x_detail":null}'
expect refused "entry with the body field left out (the absent-body guard)" md-ext \
  '{"id":"e3","person":"ana","date":"2027-01-04","minutes":30,"project":"acme"}'
expect refused "contract still enforced: minutes missing" md-ext \
  '{"id":"e4","person":"ana","date":"2027-01-04","project":"acme","x_detail":null}'
echo "notes, in frontmatter, kept byte for byte: $(git show HEAD~1:md-ext/ana/2027/01/04/e2.md >/dev/null 2>&1; \
  git show HEAD:md-ext/ana/2027/01/04/e1.md | grep -c '^notes = "Homepage layout"$')"
echo "body normalized on write: $(body_of md-ext/ana/2027/01/04/e1.md | tr '\n' '|')"

echo "== body is a contract field (notes)"
expect ok "entry with notes as the body" md-notes \
  '{"id":"n1","person":"ana","date":"2027-01-04","minutes":60,"project":"acme","notes":"Fixed *urgent* bug\n* step one"}'
expect ok "entry with no notes (notes null, empty body)" md-notes \
  '{"id":"n2","person":"ana","date":"2027-01-04","minutes":30,"project":"acme","notes":null}'
echo "notes text after write: $(body_of md-notes/ana/2027/01/04/n1.md | tr '\n' '|')"

echo "== body is a contract field with a local minLength = 1"
expect refused "notes empty string" md-strict \
  '{"id":"s1","person":"ana","date":"2027-01-04","minutes":1,"project":"acme","notes":""}'
out=$($AXI upsert md-strict --data '{"id":"s2","person":"ana","date":"2027-01-04","minutes":1,"project":"acme","notes":null}' 2>&1) \
  && echo "notes null: accepted at write (the null is dropped before validation)" \
  || echo "notes null: refused at write"

echo "== contracts verify"
git checkout -q HEAD -- .
if $AXI contracts verify md-ext md-notes >/dev/null 2>&1; then echo "ok: md-ext and md-notes verify against time-entry v1"
else echo "FAIL: md-ext or md-notes does not verify"; $AXI contracts verify md-ext md-notes; fail=1; fi
if out=$($AXI contracts verify md-strict 2>&1); then echo "FAIL: md-strict verified (expected the catch)"; fail=1
else echo "ok (the catch): md-strict accepted notes = null at write, but verify then reads the empty body"
     echo "  back as '' and refuses it: $(echo "$out" | sed -n 's/^error: //p')"; fi

if [ "$fail" -eq 0 ]; then echo "== all expectations held"; else echo "== FAILED"; fi
exit "$fail"

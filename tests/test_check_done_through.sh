#!/usr/bin/env bash
# Tests for tools/check_done_through.py on a copy of the example timesheet.
# Ana is done through 2027-01-05; Ben through 2027-01-08.
#
#   tests/test_check_done_through.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
fail=0
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
cp -R "$here/timesheet/." "$work/"
cd "$work" && git init -q -b main && git add -A && git commit -q -m example
check() { python3 -I "$here/tools/check_done_through.py" "$work" "$@"; }
expect() {  # expect <pass|fail> <label>
  local out
  if out=$(check 2>&1); then got=pass; else got=fail; fi
  if [ "$got" = "$1" ]; then echo "ok: $2 ($got)"; [ "$got" = fail ] && echo "$out" | sed 's/^/    /'
  else echo "FAIL: $2: expected $1, got $got"; echo "$out" | sed 's/^/    /'; fail=1; fi
  git checkout -q -- . && git clean -q -fd
}
entry() {  # entry <path> <toml>
  mkdir -p "$(dirname "$1")"; printf '%s\n' "$2" > "$1"
}
old=time-entries/ana/2027/01/04/01jgx3m4k8w5r7t2v9b6n0c1d3.toml

expect pass "no change"
entry time-entries/ana/2027/01/07/late.toml 'date = "2027-01-07"
id = "late"
person = "ana"
project = "acme-support"
minutes = 15'
expect pass "add an entry after Ana's done-through"
entry time-entries/ana/2027/01/05/late.toml 'date = "2027-01-05"
id = "late"
person = "ana"
project = "acme-support"
minutes = 15'
expect fail "add an entry on Ana's done-through date"
entry time-entries/ana/2027/01/04/fix.toml 'corrects = "01jgx3m4k8w5r7t2v9b6n0c1d3"
date = "2027-01-04"
id = "fix"
person = "ana"
project = "acme-website-rebuild"
minutes = -15'
expect pass "add a correcting entry before Ana's done-through"
sed -i 's/^minutes = 180$/minutes = 150/' "$old"
expect fail "change the minutes of a finished entry"
sed -i 's/^invoice = .*$/invoice = "2027-002"/' "$old"
expect pass "change only the invoice of a finished entry"
rm "$old"
expect fail "remove a finished entry"
billed=time-entries/ana/2027/01/07/01jh5k2m4n6p8q0r2s4t6v8w0x.toml
sed -i 's/^minutes = 60$/minutes = 45/' "$billed"
expect fail "change the minutes of a billed entry after Ana's done-through"
sed -i 's/^notes = .*$/notes = "Reworded"/' "$billed"
expect fail "change the notes of a billed entry"
rm "$billed"
expect fail "remove a billed entry"
imported=time-entries/ben/2026/12/14/harvest-1000001.toml
sed -i 's/^amount = 15000$/amount = 16000/' "$imported"
expect pass "change only billed_rate on an imported billed entry (a billing field)"
f=time-entries/ana/2027/01/07/01jh5k2m4n6p8q0r2s4t6v8w0x.toml
mkdir -p time-entries/ana/2027/01/03 && sed 's/^date = .*$/date = "2027-01-03"/' "$f" > time-entries/ana/2027/01/03/01jh5k2m4n6p8q0r2s4t6v8w0x.toml && rm "$f"
expect fail "move an open entry back into finished time"
sed -i 's/^through = .*$/through = "2027-01-02"/' done-through/ana.toml
expect fail "move Ana's done-through back"
sed -i 's/^through = .*$/through = "2027-01-09"/' done-through/ana.toml
entry time-entries/ana/2027/01/08/fri.toml 'date = "2027-01-08"
id = "fri"
person = "ana"
project = "acme-support"
minutes = 60'
expect pass "submit: move done-through forward and add that week's entries together"

if [ "$fail" -eq 0 ]; then echo "== all tests passed"; else echo "== FAILED"; fi
exit "$fail"

#!/usr/bin/env bash
# Rebuild the canonical TOML contract documents from tools/build-contracts.py
# and tools/build-harvest-contracts.py.
#
# Renders each contract as JSON, adopts it with `gitsheets contracts adopt` in a
# throwaway repository (adopt is what produces the canonical, identity-bearing
# TOML), and copies the results to contracts/ and to each example repository's
# vendored copies: timesheet/ gets gitsheets.io/timesheet/*, ledger/ gets
# gitsheets.io/ledger/*. The Harvest vendor contracts (harvestapp.com/harvest/*)
# go to contracts/ only: no example repository implements them.
#
# Published versions are immutable: run this only while a version is unreleased.
set -euo pipefail
SHEETS_CLI=${SHEETS_CLI:-gitsheets}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python3 -I "$here/tools/build-contracts.py" "$work/json" >/dev/null
python3 -I "$here/tools/build-harvest-contracts.py" "$work/json" >/dev/null
mkdir "$work/repo"
cd "$work/repo"
git init -q -b main
export GIT_AUTHOR_NAME=vendor GIT_AUTHOR_EMAIL=vendor@example.invalid
export GIT_COMMITTER_NAME=vendor GIT_COMMITTER_EMAIL=vendor@example.invalid
git commit -q --allow-empty -m init
for f in "$work"/json/*.json; do
  $SHEETS_CLI contracts adopt "$f" >/dev/null
done
git checkout -q HEAD -- .
src=.gitsheets/contracts/gitsheets.io
rm -rf "$here/contracts/gitsheets.io" "$here/contracts/harvestapp.com"
mkdir -p "$here/contracts"
cp -R "$src" .gitsheets/contracts/harvestapp.com "$here/contracts/"
for kit in timesheet ledger; do
  dest="$here/$kit/.gitsheets/contracts/gitsheets.io"
  rm -rf "$dest"
  mkdir -p "$dest"
  cp -R "$src/$kit" "$dest/"
done
# sources.toml is tool-managed provenance holding local paths: never copied.
( cd "$here" && find contracts -name '*.toml' | sort )

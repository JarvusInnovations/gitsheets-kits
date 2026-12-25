#!/usr/bin/env bash
# Rebuild the canonical TOML contract documents from tools/build-contracts.py.
#
# Renders each contract as JSON, adopts it with `gitsheets contracts adopt` in a
# throwaway repository (adopt is what produces the canonical, identity-bearing
# TOML), and copies the results to contracts/ and to the example repository's
# vendored copies under timesheet/.gitsheets/contracts/.
#
# Published versions are immutable: run this only while a version is unreleased.
set -euo pipefail
SHEETS_CLI=${SHEETS_CLI:-gitsheets}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

python3 -I "$here/tools/build-contracts.py" "$work/json" >/dev/null
mkdir "$work/repo"
cd "$work/repo"
git init -q -b main
git -c user.name=vendor -c user.email=vendor@example.invalid commit -q --allow-empty -m init
for f in "$work"/json/*.json; do
  GIT_AUTHOR_NAME=vendor GIT_AUTHOR_EMAIL=vendor@example.invalid \
  GIT_COMMITTER_NAME=vendor GIT_COMMITTER_EMAIL=vendor@example.invalid \
    $SHEETS_CLI contracts adopt "$f" >/dev/null
done
git checkout -q HEAD -- .
src=.gitsheets/contracts/gitsheets.io
for dest in "$here/contracts" "$here/timesheet/.gitsheets/contracts"; do
  rm -rf "$dest/gitsheets.io"
  mkdir -p "$dest"
  cp -R "$src" "$dest/"
done
# sources.toml is tool-managed provenance holding local paths: never copied.
( cd "$here" && find contracts -name '*.toml' | sort )

#!/usr/bin/env bash
# Regenerate the invented sample records under timesheet/ by writing them
# through gitsheets, so every record is canonical, validated against the
# contracts, reference-checked, and the rollups are computed by gitsheets
# itself. Sheet configs and vendored contracts are taken from timesheet/.gitsheets.
set -euo pipefail
AXI=${GITSHEETS_AXI:-gitsheets-axi}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
git init -q -b main
export GIT_AUTHOR_NAME=example GIT_AUTHOR_EMAIL=example@example.invalid
export GIT_COMMITTER_NAME=example GIT_COMMITTER_EMAIL=example@example.invalid
cp -R "$here/timesheet/.gitsheets" .
git add .gitsheets && git commit -q -m sheets

up() { $AXI upsert "$1" --data "$2" >/dev/null; }

up people '{"id":"ana","name":"Ana Lima","email":"ana@example.org","timezone":"America/New_York"}'
up people '{"id":"ben","name":"Ben Okafor","email":"ben@example.org","timezone":"Europe/London"}'

up clients '{"id":"acme","name":"Acme Corporation"}'
up clients '{"id":"riverside-library","name":"Riverside Library","active":false}'

up projects '{"id":"acme-website-rebuild","name":"Website rebuild","client":"acme","code":"AC-104","billable":true,"starts_on":"2026-11-02"}'
up projects '{"id":"acme-support","name":"Support retainer","client":"acme","billable":true}'
up projects '{"id":"internal","name":"Internal","billable":false}'

up tasks '{"id":"design","name":"Design","billable":true}'
up tasks '{"id":"development","name":"Development","billable":true}'
up tasks '{"id":"meetings","name":"Meetings"}'
up tasks '{"id":"admin","name":"Administration","billable":false}'
up tasks '{"id":"content-migration","name":"Content migration","project":"acme-website-rebuild","billable":true}'

# Plain entry: seconds only, approved and billed.
up time-entries '{"id":"01jgx3m4k8w5r7t2v9b6n0c1d3","person":"ana","date":"2027-01-04","seconds":10800,"project":"acme-website-rebuild","task":"design","notes":"Homepage layout, second round","billable":true,"status":"approved","billed":true,"invoice":"INV-1001"}'
# With start and end.
up time-entries '{"id":"01jgx3q7f2h8k4m6p9r1t3v5w7","person":"ana","date":"2027-01-04","seconds":1800,"start":"2027-01-04T14:00:00-05:00","end":"2027-01-04T14:30:00-05:00","project":"acme-website-rebuild","task":"meetings","notes":"Weekly check-in","billable":true,"status":"approved"}'
# Submitted, with a tag.
up time-entries '{"id":"01jgx4a1b3c5d7e9f1g3h5j7k9","person":"ben","date":"2027-01-04","seconds":8100,"project":"acme-support","task":"development","notes":"Fix contact form","billable":true,"status":"submitted","tags":["urgent"]}'
# Not billable, with an organisation's own extension field.
up time-entries '{"id":"01jgz8n2p4q6r8s0t2v4w6x8y0","person":"ben","date":"2027-01-05","seconds":3600,"project":"internal","task":"admin","notes":"Expense reports","billable":false,"x_example_cost_center":"operations"}'
# Runs past midnight: counts toward the day it started.
up time-entries '{"id":"01jgzc5d7f9h1k3m5n7p9q1r3s","person":"ana","date":"2027-01-05","seconds":9900,"start":"2027-01-05T22:30:00-05:00","end":"2027-01-06T01:15:00-05:00","project":"acme-website-rebuild","task":"content-migration","notes":"Overnight content import; ran past midnight, counts toward the 5th","billable":true}'
# A running timer: start, no end, no seconds yet.
up time-entries '{"id":"01jh2t6v8w0x2y4z6a8b0c2d4e","person":"ben","date":"2027-01-06","start":"2027-01-06T09:12:00+00:00","project":"acme-support","task":"development","notes":"Timer running"}'
# A correcting entry: reverses half an hour of billed time.
up time-entries '{"id":"01jh5m7n9p1q3r5s7t9v1w3x5y","person":"ana","date":"2027-01-07","seconds":-1800,"project":"acme-website-rebuild","task":"design","billable":true,"corrects":"01jgx3m4k8w5r7t2v9b6n0c1d3","notes":"Correction: half an hour on the 4th was billed twice"}'
# Imported from another system: origin keeps the source id.
up time-entries '{"id":"harvest-1000001","person":"ben","date":"2026-12-14","seconds":5400,"project":"acme-support","task":"development","notes":"Imported example","billable":true,"status":"approved","billed":true,"invoice":"harvest:invoices/2000001","origin":"harvest:time_entries/1000001","x_harvest":{"created_at":"2026-12-14T17:02:11Z","rounded_hours":1.5,"locked_reason":"Item Invoiced and Approved"}}'

git checkout -q HEAD -- .
for d in people clients projects tasks time-entries time-entries-monthly time-entries-yearly; do
  rm -rf "${here:?}/timesheet/$d"
  cp -R "$d" "$here/timesheet/$d"
done
echo "sample records written to timesheet/"

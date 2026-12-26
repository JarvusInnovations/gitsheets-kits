#!/usr/bin/env bash
# Regenerate the invented sample records under timesheet/ and ledger/ by
# writing them through gitsheets, so every record is canonical, validated
# against its contracts, reference-checked, and the rollups are computed by
# gitsheets itself. Sheet configs and vendored contracts come from each
# example's .gitsheets/.
#
# It also runs the whole invoicing round trip on the samples:
#   1. tools/draft_invoices.py drafts January's invoice for acme from the
#      timesheet's entries and rates;
#   2. the draft is issued (number, dates, status sent) and recorded in the
#      ledger, with its PDF attached;
#   3. tools/accept_invoice.py marks the entries it bills, in one commit.
#
# Needs gitsheets 2.17+ for reference checks:
#   SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" \
#   SHEETS_CLI="npx -y -p gitsheets@latest gitsheets" tools/make-example.sh
set -euo pipefail
AXI=${SHEETS_AXI:-gitsheets-axi}
CLI=${SHEETS_CLI:-gitsheets}
here=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export GIT_AUTHOR_NAME=example GIT_AUTHOR_EMAIL=example@example.invalid
export GIT_COMMITTER_NAME=example GIT_COMMITTER_EMAIL=example@example.invalid

for kit in timesheet ledger; do
  mkdir "$work/$kit"
  ( cd "$work/$kit" && git init -q -b main && cp -R "$here/$kit/.gitsheets" . \
      && git add .gitsheets && git commit -q -m sheets )
done

up() { $AXI upsert "$1" --data "$2" >/dev/null; }

cd "$work/timesheet"
# Each person carries their cost rates: what an hour of their time costs.
# Ana's changes on 1 January 2027; Ben's has no dates, so it applies always.
up people '{"id":"ana","name":"Ana Lima","email":"ana@example.org","timezone":"America/New_York","cost_rates":[{"amount":9000,"currency":"USD","starts_on":"2026-01-01"},{"amount":9500,"currency":"USD","starts_on":"2027-01-01","notes":"Annual review"}]}'
up people '{"id":"ben","name":"Ben Okafor","email":"ben@example.org","timezone":"Europe/London","cost_rates":[{"amount":7000,"currency":"USD"}]}'

up clients '{"id":"acme","name":"Acme Corporation"}'
up clients '{"id":"riverside-library","name":"Riverside Library","active":false}'

# How each project is billed: hourly from the rates, a fixed fee, or not
# from time. A budget counts minutes or money, over the project or a month.
up projects '{"id":"acme-website-rebuild","name":"Website rebuild","client":"acme","code":"AC-104","billable":true,"starts_on":"2026-11-02","billing":{"method":"hourly","budget":{"minutes":6000,"period":"project"}}}'
up projects '{"id":"acme-support","name":"Support retainer","client":"acme","billable":true,"billing":{"method":"hourly","budget":{"amount":500000,"currency":"USD","period":"month"}}}'
up projects '{"id":"acme-brand-refresh","name":"Brand refresh","client":"acme","billable":true,"billing":{"method":"fixed_fee","fee":{"amount":800000,"currency":"USD"}}}'
up projects '{"id":"internal","name":"Internal","billable":false,"billing":{"method":"none"}}'

up tasks '{"id":"design","name":"Design","billable":true}'
up tasks '{"id":"development","name":"Development","billable":true}'
up tasks '{"id":"meetings","name":"Meetings"}'
up tasks '{"id":"admin","name":"Administration","billable":false}'
up tasks '{"id":"content-migration","name":"Content migration","project":"acme-website-rebuild","billable":true}'

# Rates, least to most specific: the price list for time not yet billed.
# See README "Rates" for how one is chosen.
up rates '{"id":"default","amount":15000,"currency":"USD","starts_on":"2026-01-01","notes":"Standard hourly rate"}'
up rates '{"id":"ana","amount":17500,"currency":"USD","person":"ana","starts_on":"2026-01-01"}'
up rates '{"id":"ana-2027","amount":18000,"currency":"USD","person":"ana","starts_on":"2027-01-06","notes":"Annual increase"}'
up rates '{"id":"acme-website-rebuild","amount":16000,"currency":"USD","project":"acme-website-rebuild","starts_on":"2026-11-02","notes":"Agreed project rate"}'
up rates '{"id":"acme-website-rebuild-content-migration","amount":12000,"currency":"USD","project":"acme-website-rebuild","task":"content-migration"}'

# Imported from another system and billed there: origin keeps the source id,
# billed_rate the rate that system recorded on it (its invoice lines do not
# say which entries they bill), x_harvest what the contract has no field for.
up time-entries '{"id":"harvest-1000001","person":"ben","date":"2026-12-14","minutes":90,"project":"acme-support","task":"development","notes":"Imported example","billable":true,"billed":true,"invoice":"harvest:invoices/2000001","billed_rate":{"amount":15000,"currency":"USD"},"origin":"harvest:time_entries/1000001","x_harvest":{"approval_status":"approved","created_at":"2026-12-14T17:02:11Z","is_locked":true,"locked_reason":"Item Invoiced and Approved"}}'
# Minutes only.
up time-entries '{"id":"01jgx3m4k8w5r7t2v9b6n0c1d3","person":"ana","date":"2027-01-04","minutes":180,"project":"acme-website-rebuild","task":"design","notes":"Homepage layout, second round","billable":true}'
# With start and end.
up time-entries '{"id":"01jgx3q7f2h8k4m6p9r1t3v5w7","person":"ana","date":"2027-01-04","minutes":30,"start":"2027-01-04T14:00:00-05:00","end":"2027-01-04T14:30:00-05:00","project":"acme-website-rebuild","task":"meetings","notes":"Weekly check-in","billable":true}'
# With a tag.
up time-entries '{"id":"01jgx4a1b3c5d7e9f1g3h5j7k9","person":"ben","date":"2027-01-04","minutes":135,"project":"acme-support","task":"development","notes":"Fix contact form","billable":true,"tags":["urgent"]}'
# Not billable, with an organisation's own extension field.
up time-entries '{"id":"01jgz8n2p4q6r8s0t2v4w6x8y0","person":"ben","date":"2027-01-05","minutes":60,"project":"internal","task":"admin","notes":"Expense reports","billable":false,"x_example_cost_center":"operations"}'
# Runs past midnight: counts toward the day it started.
up time-entries '{"id":"01jgzc5d7f9h1k3m5n7p9q1r3s","person":"ana","date":"2027-01-05","minutes":165,"start":"2027-01-05T22:30:00-05:00","end":"2027-01-06T01:15:00-05:00","project":"acme-website-rebuild","task":"content-migration","notes":"Overnight content import; ran past midnight, counts toward the 5th","billable":true}'
# After a dated rate change.
up time-entries '{"id":"01jh5k2m4n6p8q0r2s4t6v8w0x","person":"ana","date":"2027-01-07","minutes":60,"project":"acme-support","task":"development","notes":"Review contact form fix","billable":true}'
# A correcting entry: half an hour of December was billed twice.
up time-entries '{"id":"01jh5m7n9p1q3r5s7t9v1w3x5y","person":"ben","date":"2027-01-07","minutes":-30,"project":"acme-support","task":"development","billable":true,"corrects":"harvest-1000001","notes":"Correction: half an hour on 14 December was billed twice"}'

# February, not billed yet: the next invoice prices these from the rates.
up time-entries '{"id":"01jkb2c4d6e8f0g2h4j6k8m0n2","person":"ana","date":"2027-02-01","minutes":120,"project":"acme-website-rebuild","task":"design","notes":"Footer and navigation","billable":true}'
up time-entries '{"id":"01jkb3d5f7g9h1j3k5m7n9p1q3","person":"ben","date":"2027-02-02","minutes":45,"project":"acme-support","task":"development","notes":"Update contact form copy","billable":true}'

# Done through: Ana has finished her time up to the 5th; Ben up to the 8th,
# a day with no entries, which counts as zero hours. Nothing is stated for
# anyone after that.
up done-through '{"person":"ana","through":"2027-01-05","updated_at":"2027-01-06T09:10:00-05:00"}'
up done-through '{"person":"ben","through":"2027-01-08","updated_at":"2027-01-08T17:30:00+00:00"}'

# An organisation's own workflow, beside the contract: a weekly approval.
up week-approvals '{"person":"ana","week":"2027-01-04","status":"approved","approved_by":"ben","approved_on":"2027-01-11"}'

# 1. Draft January's invoice for acme from time and rates.
git checkout -q HEAD -- .   # upserts commit; bring the working tree up to date
python3 -I "$here/tools/draft_invoices.py" . --from 2027-01-01 --to 2027-01-31 --customer acme > "$work/draft.jsonl"

# 2. Issue it and record it in the ledger, with its PDF.
jq -c '.id = "2027-001" | .number = "2027-001" | .status = "sent"
       | .issued_on = "2027-02-01" | .due_on = "2027-03-03"
       | .notes = "Thank you. Payment is due within 30 days."' "$work/draft.jsonl" > "$work/invoice.json"
cd "$work/ledger"
# Customers: who invoices bill. Each timesheet client is billed as the customer
# with its own id, unless the client names another in customer.
up customers '{"id":"acme","name":"Acme Corporation","billing_address":{"lines":["100 Example Street","Suite 4"],"locality":"Springfield","region":"PA","postal_code":"19000","country":"US"},"billing_contact":{"name":"Accounts Payable","email":"ap@example.org"},"payment_terms_days":30,"currency":"USD"}'
up customers '{"id":"riverside-library","name":"Riverside Library","active":false}'
$CLI upsert invoices "$work/invoice.json" >/dev/null
python3 -I - "$work/invoice.pdf" <<'PY'
# A one-page placeholder PDF standing in for the rendered invoice.
import sys
stream = b'BT /F1 18 Tf 72 720 Td (Invoice 2027-001 - sample) Tj ET'
objs = [b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R'
        b' /Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
out = bytearray(b'%PDF-1.4\n')
offsets = []
for i, o in enumerate(objs, 1):
    offsets.append(len(out))
    out += b'%d 0 obj\n' % i + o + b'\nendobj\n'
xref = len(out)
out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
for off in offsets:
    out += b'%010d 00000 n \n' % off
out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
open(sys.argv[1], 'wb').write(out)
PY
$AXI attachment set invoices acme/2027-001 invoice.pdf --file "$work/invoice.pdf" >/dev/null
# Paid in two parts. Settlement is derived from these, never stored.
total=$(jq .total "$work/invoice.json")
up payments '{"id":"2027-001-1","invoice":"2027-001","amount":100000,"currency":"USD","paid_on":"2027-02-20","recorded_at":"2027-02-21T10:15:00-05:00","method":"ACH","reference":"ACH-0001","notes":"Part payment"}'
up payments "{\"id\":\"2027-001-2\",\"invoice\":\"2027-001\",\"amount\":$((total - 100000)),\"currency\":\"USD\",\"paid_on\":\"2027-03-01\",\"recorded_at\":\"2027-03-01T16:40:00-05:00\",\"method\":\"check\",\"reference\":\"1042\"}"
git checkout -q HEAD -- .

# 3. Accept it: mark the entries it bills, in one commit.
cd "$work/timesheet"
python3 -I "$here/tools/accept_invoice.py" . "$work/invoice.json" \
  | $CLI upsert time-entries - --message "accept invoice 2027-001" >/dev/null
git checkout -q HEAD -- .

rm -rf "${here:?}/timesheet/cost-rates"
for d in people clients projects tasks rates time-entries time-entries-monthly time-entries-yearly done-through week-approvals; do
  rm -rf "${here:?}/timesheet/$d"
  cp -R "$work/timesheet/$d" "$here/timesheet/$d"
done
for d in customers invoices payments; do
  rm -rf "${here:?}/ledger/$d"
  cp -R "$work/ledger/$d" "$here/ledger/$d"
done
echo "sample records written to timesheet/ and ledger/"

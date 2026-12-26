#!/usr/bin/env python3
"""Mark the time entries an invoice bills, when the invoice is accepted.

Accepting an invoice (the ledger records it as sent) changes exactly this in
the timesheet: every time entry named in the invoice's lines[].time_entries
gets billed = true and invoice = <the invoice's id>. Nothing else in the
timesheet changes, and all of it lands in one commit.

This script prints those updated entries as JSON Lines. Pipe them to one
upsert, which is one commit:

    python3 -I tools/accept_invoice.py <timesheet-dir> <invoice.json> \
        | gitsheets upsert time-entries - --message "accept invoice 2027-001"

It refuses (exit 1, nothing printed) when the invoice is not sent, when a
named entry does not exist, or when an entry is already billed on another
invoice. With --void it prints the reverse for a voided invoice: billed and
invoice removed from each entry that names it, and billed_rate with them,
since it is valid only on billed time. It never writes billed_rate: for time
this invoice bills, the rate is the unit_amount of the line that lists it.

Standard library only (Python 3.11+).
"""
import argparse
import json
import sys

sys.path.insert(0, __file__.rsplit('/', 1)[0])
from draft_invoices import read_records  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet')
    ap.add_argument('invoice', help='the invoice record as JSON (a file, or - for stdin)')
    ap.add_argument('--void', action='store_true')
    a = ap.parse_args(argv)
    inv = json.load(sys.stdin if a.invoice == '-' else open(a.invoice))
    want = 'void' if a.void else 'sent'
    if inv.get('status') != want:
        sys.exit(f"refused: invoice {inv.get('id')} is {inv.get('status')}, not {want}")
    ids = sorted({i for line in inv['lines'] for i in line.get('time_entries', [])})
    entries = {e['id']: e for e in read_records(a.timesheet, 'time-entries')}
    missing = [i for i in ids if i not in entries]
    if missing:
        sys.exit(f'refused: {len(missing)} time entries not found, first {missing[0]}')
    out = []
    for i in ids:
        e = dict(entries[i])
        if a.void:
            if e.get('invoice') != inv['id']:
                continue
            e.pop('invoice', None)
            e.pop('billed', None)
            e.pop('billed_rate', None)
        else:
            if e.get('invoice') not in (None, inv['id']):
                sys.exit(f"refused: time entry {i} is already billed on {e['invoice']}")
            e['billed'] = True
            e['invoice'] = inv['id']
        out.append(e)
    for e in out:
        print(json.dumps(e, sort_keys=True, ensure_ascii=False))


if __name__ == '__main__':
    main()

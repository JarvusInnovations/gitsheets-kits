#!/usr/bin/env python3
"""Check that invoices and the time they bill agree.

An invoice line may list the time entries it bills (lines[].time_entries,
gitsheets.io/ledger/invoice/v1). A time entry says whether it was billed, and
on which invoice, with the billing extension
(gitsheets.io/timesheet/time-entry-billing/v1). JSON Schema checks one record
at a time; this checks the two sides against each other:

1. every entry an invoice line lists exists in the timesheet;
2. every entry a sent invoice lists carries billed = true and names that
   invoice in its invoice field (accepting the invoice does this);
3. no entry is listed on two invoices (void invoices count nowhere);
4. an entry that names an invoice by its ledger id (not a <system>:<id>
   reference) names one the ledger has;
5. a line that lists time entries has a single rate: it carries quantity and
   unit_amount, and its amount is quantity times unit_amount, rounded half
   up (entries billed at different rates go on separate lines);
6. an entry that carries billed_rate and is listed on an invoice line (void
   invoices count nowhere) has that line's rate: its unit_amount, in the
   invoice's currency;
7. every client's resolved customer (its customer field, or its own id)
   exists in the ledger (specs/customers.md);
8. every invoice's customer exists in the ledger.

The reverse of 2 is not required: lineage is optional, so an entry may name
an invoice whose lines list no entries (an import from a system that records
only which invoice billed an entry). Drafts are checked for 1 and 3 only:
their entries are not billed until the invoice is sent.

    python3 -I tools/check_billing.py <timesheet-repo> <ledger-repo>

Reads the working trees. Prints the billed entries by kind and by where
their rate resolves from (tools/rates.py, BilledRates: the invoice line, the
entry's billed_rate, or unknown), then each violated rule with its count and
the entry ids (for rule 5, the invoice id and line number). Exits 1 on any
violation. Standard library only.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from decimal import Decimal  # noqa: E402
from draft_invoices import half_up, read_records  # noqa: E402
from rates import BilledRates  # noqa: E402


def check(timesheet, ledger):
    entries = {e['id']: e for e in read_records(timesheet, 'time-entries')}
    invoices = read_records(ledger, 'invoices')
    inv_ids = {r['id'] for r in invoices}
    problems = collections.defaultdict(set)
    customers = {c['id'] for c in read_records(ledger, 'customers')}
    for c in read_records(timesheet, 'clients'):
        if (c.get('customer') or c['id']) not in customers:
            problems["a client whose customer the ledger does not have"].add(c['id'])
    for inv in invoices:
        if inv.get('customer') not in customers:
            problems['an invoice whose customer the ledger does not have'].add(inv['id'])
    listed_on = collections.defaultdict(set)
    listed = 0
    for inv in invoices:
        for n, line in enumerate(inv.get('lines', []), 1):
            if line.get('time_entries'):
                q, u = line.get('quantity'), line.get('unit_amount')
                if q is None or u is None or line['amount'] != int(half_up(Decimal(str(q)) * u)):
                    problems['a line listing time entries without a single rate (quantity times unit_amount)'].add(
                        f"{inv['id']} line {n}")
            for eid in line.get('time_entries', []):
                listed += 1
                if inv['status'] != 'void':
                    listed_on[eid].add(inv['id'])
                e = entries.get(eid)
                if e is None:
                    problems['listed on an invoice line but not in the timesheet'].add(eid)
                    continue
                if inv['status'] == 'sent' and not (e.get('billed') is True and e.get('invoice') == inv['id']):
                    problems['listed on a sent invoice but not billed = true with invoice naming it'].add(eid)
                br = e.get('billed_rate')
                if br and inv['status'] != 'void' and (br.get('amount') != line.get('unit_amount')
                                                       or br.get('currency') != inv['currency']):
                    problems['billed_rate differs from the rate of the invoice line that lists it'].add(eid)
    for eid, on in listed_on.items():
        if len(on) > 1:
            problems['listed on more than one invoice'].add(eid)
    for eid, e in entries.items():
        ref = e.get('invoice')
        if ref and ':' not in ref and ref not in inv_ids:
            problems['names an invoice the ledger does not have'].add(eid)
    summary = collections.Counter()
    billed_rates = BilledRates(invoices)
    for e in entries.values():
        if e.get('billed'):
            summary['billed on an invoice' if e.get('invoice') else 'billed outside any invoice'] += 1
            summary[f'billed rate from {billed_rates.resolve(e)[0]}'] += 1
    summary['listed on invoice lines'] = listed
    return summary, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet')
    ap.add_argument('ledger')
    a = ap.parse_args(argv)
    summary, problems = check(a.timesheet, a.ledger)
    for k in ('billed on an invoice', 'billed outside any invoice', 'listed on invoice lines'):
        print(f'{k}: {summary[k]}')
    print('billed rate (billed entries): ' + ', '.join(
        f'{label} {summary["billed rate from " + k]}'
        for k, label in (('line', 'invoice line'), ('entry', 'entry'), ('unknown', 'unknown'))))
    for rule in sorted(problems):
        ids = sorted(problems[rule])
        print(f'FAIL {rule}: {len(ids)}')
        for i in ids:
            print(f'  {i}')
    if problems:
        sys.exit(1)
    print('billing: ok')


if __name__ == '__main__':
    main()

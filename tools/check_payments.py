#!/usr/bin/env python3
"""Check a ledger's payments against its invoices, and derive what is paid.

A payment (gitsheets.io/ledger/payment/v1) names the invoice it applies to
(gitsheets.io/ledger/invoice/v1). JSON Schema checks one record at a time; this
checks payments against invoices:

1. the invoice a payment names exists;
2. the payment's currency equals the invoice's;
3. no payment applies to a draft or void invoice.

It then derives each sent invoice's settlement, which is never stored: paid is
the sum of its payments, the balance is total less paid, and the invoice is
settled (balance zero), outstanding (balance with the same sign as total) or
overpaid (balance with the opposite sign).

    python3 -I tools/check_payments.py <ledger-repo>

Reads the working tree. Prints counts, then each violated rule with its count
and the payment ids. Exits 1 on any violation. Standard library only.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from draft_invoices import read_records  # noqa: E402

STATES = ('settled', 'outstanding', 'overpaid')


def settlement(total, paid):
    balance = total - paid
    if balance == 0:
        return 'settled'
    return 'outstanding' if (balance > 0) == (total > 0) and total != 0 else 'overpaid'


def check(invoices, payments):
    """Counter of settlement states over sent invoices, and the violated rules
    with the payment ids."""
    inv = {r['id']: r for r in invoices}
    paid = collections.defaultdict(int)
    problems = collections.defaultdict(set)
    for p in payments:
        i = inv.get(p['invoice'])
        if i is None:
            problems['names an invoice the ledger does not have'].add(p['id'])
            continue
        if p['currency'] != i['currency']:
            problems["currency differs from the invoice's"].add(p['id'])
        if i['status'] in ('draft', 'void'):
            problems[f"applies to a {i['status']} invoice"].add(p['id'])
        paid[i['id']] += p['amount']
    c = collections.Counter()
    c['payments'] = len(payments)
    for i in invoices:
        if i['status'] != 'sent':
            continue
        c['sent invoices'] += 1
        c[settlement(i['total'], paid.get(i['id'], 0))] += 1
    return c, problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('ledger')
    a = ap.parse_args(argv)
    c, problems = check(read_records(a.ledger, 'invoices'), read_records(a.ledger, 'payments'))
    print(f"payments: {c['payments']}")
    print(f"sent invoices: {c['sent invoices']}: " + ', '.join(f'{s} {c[s]}' for s in STATES))
    for rule in sorted(problems):
        ids = sorted(problems[rule])
        print(f'FAIL {rule}: {len(ids)}')
        for i in ids:
            print(f'  {i}')
    if problems:
        sys.exit(1)
    print('payments: ok')


if __name__ == '__main__':
    main()

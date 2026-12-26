#!/usr/bin/env python3
"""Count what the rate rules give every time entry.

For each time entry in a timesheet (specs/payments-and-rates.md,
tools/rates.py):

- a billable entry not yet billed: the billable rate
  (gitsheets.io/timesheet/rate/v1) the lookup rule picks for that person,
  project and task on that day: exactly one, none, or ambiguous (two records
  of the winning scope share the latest starts_on: a data error);
- a billed entry: where its rate resolves from: the sent ledger invoice line
  that lists it (with --ledger), the entry's own billed_rate, or unknown.
  Billed time is never priced from Rate records;
- every entry: the cost rate from its person's cost_rates
  (gitsheets.io/timesheet/person/v1): one, none or ambiguous.

    python3 -I tools/check_rates.py <timesheet-repo> [--ledger <ledger-repo>] [--list]

It prints counts only; --list adds the ids of entries whose lookup is
ambiguous. Exits 1 when any lookup is ambiguous; an entry with no rate is
reported, not an error. Reads the working trees. Standard library only.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from draft_invoices import read_records  # noqa: E402
from rates import AMBIGUOUS, BilledRates, CostRates, Rates  # noqa: E402

KINDS = ('one', 'none', 'ambiguous')
SOURCES = (('line', 'invoice line'), ('entry', 'entry'), ('unknown', 'unknown'))


def tally(entries, rates, people, invoices=()):
    """Counter of outcomes, and the ids of entries with an ambiguous lookup."""
    billable, cost, billed = Rates(rates), CostRates(people), BilledRates(invoices)
    c = collections.Counter()
    ambiguous = set()
    for e in entries:
        c['entries'] += 1
        co, _ = cost.lookup(e['person'], e['date'])
        c[f'cost_{co}'] += 1
        if co == AMBIGUOUS:
            ambiguous.add(e['id'])
        if e.get('billed') is True:
            c['billed_entries'] += 1
            c[f'billed_{billed.resolve(e)[0]}'] += 1
        elif e.get('billable'):
            c['unbilled_billable_entries'] += 1
            bo, _ = billable.lookup(e)
            c[f'billable_{bo}'] += 1
            if bo == AMBIGUOUS:
                ambiguous.add(e['id'])
    c['rate_same_scope_same_start'] = billable.conflicts
    c['cost_rate_same_person_same_start'] = cost.conflicts
    return c, ambiguous


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet')
    ap.add_argument('--ledger', help='the ledger repository, to resolve billed rates from invoice lines')
    ap.add_argument('--list', action='store_true', help='list the ids of entries whose lookup is ambiguous')
    a = ap.parse_args(argv)
    c, ambiguous = tally(read_records(a.timesheet, 'time-entries'), read_records(a.timesheet, 'rates'),
                         read_records(a.timesheet, 'people'),
                         read_records(a.ledger, 'invoices') if a.ledger else ())
    print(f"entries: {c['entries']}, billed: {c['billed_entries']}, "
          f"billable not yet billed: {c['unbilled_billable_entries']}")
    print('billable rate (billable entries not yet billed): '
          + ', '.join(f'{k} {c["billable_" + k]}' for k in KINDS))
    print('billed rate (billed entries): ' + ', '.join(f'{label} {c["billed_" + k]}' for k, label in SOURCES))
    print('cost rate (all entries): ' + ', '.join(f'{k} {c["cost_" + k]}' for k in KINDS))
    if a.list:
        for i in sorted(ambiguous):
            print(f'  {i}')
    if ambiguous:
        print(f'FAIL ambiguous lookups: {len(ambiguous)} entries')
        sys.exit(1)
    print('rates: ok')


if __name__ == '__main__':
    main()

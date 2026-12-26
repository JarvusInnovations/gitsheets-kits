#!/usr/bin/env python3
"""Count what the rate lookup rule gives every time entry.

For each time entry in a timesheet it looks up the billable rate
(gitsheets.io/timesheet/rate/v1) and the cost rate
(gitsheets.io/timesheet/cost-rate/v1) that applied to that person, project and
task on that day, with the rule in specs/payments-and-rates.md (tools/rates.py).
Each lookup gives exactly one rate, none, or is ambiguous (two records of the
winning scope share the latest starts_on: a data error).

    python3 -I tools/check_rates.py <timesheet-repo> [--list]

Billable rates are counted over billable entries, cost rates over all entries.
It prints counts only; --list adds the ids of entries whose lookup is
ambiguous. Exits 1 when any lookup is ambiguous; an entry with no rate is
reported, not an error. Reads the working tree. Standard library only.
"""
import argparse
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from draft_invoices import read_records  # noqa: E402
from rates import AMBIGUOUS, ONE, CostRates, Rates  # noqa: E402

KINDS = ('one', 'none', 'ambiguous')


def tally(entries, rates, cost_rates):
    """Counter of outcomes, and the ids of entries with an ambiguous lookup."""
    billable, cost = Rates(rates), CostRates(cost_rates)
    c = collections.Counter()
    ambiguous = set()
    for e in entries:
        c['entries'] += 1
        co, _ = cost.lookup(e['person'], e['date'])
        c[f'cost_{co}'] += 1
        if e.get('billable'):
            c['billable_entries'] += 1
            bo, _ = billable.lookup(e)
            c[f'billable_{bo}'] += 1
            c['both_one' if bo == ONE and co == ONE else 'not_both_one'] += 1
            if bo == AMBIGUOUS:
                ambiguous.add(e['id'])
        if co == AMBIGUOUS:
            ambiguous.add(e['id'])
    c['rate_same_scope_same_start'] = billable.conflicts
    c['cost_rate_same_person_same_start'] = cost.conflicts
    return c, ambiguous


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet')
    ap.add_argument('--list', action='store_true', help='list the ids of entries whose lookup is ambiguous')
    a = ap.parse_args(argv)
    c, ambiguous = tally(read_records(a.timesheet, 'time-entries'), read_records(a.timesheet, 'rates'),
                         read_records(a.timesheet, 'cost-rates'))
    print(f"entries: {c['entries']}, billable: {c['billable_entries']}")
    print('billable rate (billable entries): ' + ', '.join(f'{k} {c["billable_" + k]}' for k in KINDS))
    print('cost rate (all entries): ' + ', '.join(f'{k} {c["cost_" + k]}' for k in KINDS))
    print(f"billable entries with exactly one billable and one cost rate: {c['both_one']}")
    if a.list:
        for i in sorted(ambiguous):
            print(f'  {i}')
    if ambiguous:
        print(f'FAIL ambiguous lookups: {len(ambiguous)} entries')
        sys.exit(1)
    print('rates: ok')


if __name__ == '__main__':
    main()

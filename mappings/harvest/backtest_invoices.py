#!/usr/bin/env python3
"""Back-test: can the invoices Harvest issued be drafted from time and rates alone?

Reads an imported timesheet repository and ledger repository (load.sh output)
and, for one or more months, compares the invoices actually issued with what
tools/draft_invoices.py drafts from the time entries and rates. Prints counts
and shares only: no names, no amounts.

    python3 -I mappings/harvest/backtest_invoices.py <out-dir>/repo <out-dir>/ledger \
        --month 2026-01 [--month 2025-12 ...]

Which real invoices are "for a month": every invoice that bills a billable
time entry dated in the month, plus every invoice whose period overlaps the
month.

For each real invoice it drafts from exactly the time entries Harvest billed on
it (each entry names its invoice), with every combination of grouping (project,
project-task, person, entry, all) and per-entry rounding (none, or up to 6, 15 or
30 minutes), and classifies it:

- exact: some variant's total equals the real total
- hours match, amount differs: the billed hours equal the real invoice's hour
  lines, but no variant's total matches; the reasons found are counted
- hours differ: billed hours and invoiced hours disagree
- not from time: no time entry names the invoice (fixed fees, retainers,
  expenses, products)

It also runs the blind test a producer would face: draft each customer's
month from all of its billable time, and compare with the real invoices for
that customer and month.
"""
import argparse
import collections
import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'tools'))
from draft_invoices import GROUPS, draft, load_timesheet, read_records  # noqa: E402

ROUNDINGS = (0, 6, 15, 30)


def month_bounds(m):
    y, mo = map(int, m.split('-'))
    nxt = f'{y + (mo == 12):04d}-{(mo % 12) + 1:02d}-01'
    import datetime
    last = (datetime.date.fromisoformat(nxt) - datetime.timedelta(days=1)).isoformat()
    return f'{m}-01', last


def pct(n, d):
    return f'{n} ({100 * n / d:.0f}%)' if d else f'{n}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('timesheet')
    ap.add_argument('ledger')
    ap.add_argument('--month', action='append', required=True)
    ap.add_argument('--json-out')
    a = ap.parse_args()

    ts = load_timesheet(a.timesheet)
    invoices = {r['id']: r for r in read_records(a.ledger, 'invoices')}
    by_invoice = collections.defaultdict(list)
    for e in ts['entries']:
        if e.get('invoice') in invoices:
            by_invoice[e['invoice']].append(e)

    results = {}
    for month in a.month:
        lo, hi = month_bounds(month)
        month_entries = [e for e in ts['entries'] if lo <= e['date'] <= hi and e.get('billable')]
        referenced = {e['invoice'] for e in month_entries if e.get('invoice') in invoices}
        by_period = {i for i, r in invoices.items()
                     if 'period' in r and r['period']['start'] <= hi and r['period']['end'] >= lo}
        real = sorted(referenced | by_period)
        c = collections.Counter()
        c['real_invoices'] = len(real)
        c['found_by_time_entries'] = len(referenced)
        c['found_by_period_only'] = len(by_period - referenced)
        variant_hits = collections.Counter()
        for iid in real:
            r = invoices[iid]
            es = by_invoice.get(iid, [])
            kinds = {l.get('x_harvest_kind', '') for l in r['lines']}
            if not es:
                c['not_from_time'] += 1
                for k in sorted(kinds):
                    c[f'not_from_time_has_line_kind:{k}'] += 1
                continue
            d_lo, d_hi = min(e['date'] for e in es), max(e['date'] for e in es)
            matched = None
            for rnd in ROUNDINGS:
                for g in GROUPS:
                    drafts, _ = draft(dict(ts, entries=es), d_lo, d_hi, group=g, round_up_minutes=rnd,
                                      include_billed=True)
                    total = sum(dr['total'] for dr in drafts)
                    if total == r['total']:
                        matched = (rnd, g)
                        break
                if matched:
                    break
            if matched:
                c['exact'] += 1
                variant_hits[f'round_up_{matched[0]}m/{matched[1]}'] += 1
                continue
            hour_lines = [l for l in r['lines'] if l.get('unit') == 'hour']
            real_hours = sum(Decimal(str(l.get('quantity', 0))) for l in hour_lines)
            hours_by_round = {}
            for rnd in ROUNDINGS:
                secs = 0
                for e in es:
                    s = e['seconds']
                    if rnd and s > 0:
                        step = rnd * 60
                        s = -(-s // step) * step
                    secs += s
                hours_by_round[rnd] = Decimal(secs) / 3600
            tol = Decimal('0.01') * max(1, len(hour_lines))
            if any(abs(h - real_hours) <= tol for h in hours_by_round.values()):
                c['hours_match_amount_differs'] += 1
                reasons = []
                if kinds - {'Service'}:
                    reasons.append('other line kinds on the invoice (' + ', '.join(sorted(kinds - {'Service'})) + ')')
                if any(l['amount'] < 0 for l in r['lines']):
                    reasons.append('negative line (discount or drawdown)')
                rates_used = {l.get('unit_amount') for l in hour_lines}
                drafted_rates = set()
                for e in es:
                    rr = ts['rate_index'].resolve(e)
                    if rr:
                        drafted_rates.add(rr['amount'])
                if rates_used - drafted_rates:
                    reasons.append('a line rate no time entry was priced at (manual rate)')
                if r.get('tax'):
                    reasons.append('tax')
                if not reasons:
                    reasons.append('none found (line rounding or edited quantities)')
                for x in reasons:
                    c[f'hours_match_reason:{x}'] += 1
            else:
                c['hours_differ'] += 1
                if kinds - {'Service'}:
                    c['hours_differ_with_other_line_kinds'] += 1
                if real_hours == 0:
                    c['hours_differ_invoice_has_no_hour_lines'] += 1

        # Blind test: one draft per customer for the month, from all billable
        # time, under each rounding policy.
        real_by_customer = collections.defaultdict(int)
        for iid in real:
            real_by_customer[invoices[iid]['customer']] += invoices[iid]['total']
        for rnd in ROUNDINGS:
            drafts, skipped = draft(dict(ts, entries=month_entries), lo, hi, group='project-task',
                                    round_up_minutes=rnd, include_billed=True)
            drafted_by_customer = {d['customer']: d['total'] for d in drafts}
            customers = set(real_by_customer) | set(drafted_by_customer)
            c['blind_customers'] = len(customers)
            c[f'blind_round_up_{rnd}m_customer_total_matches'] = sum(
                1 for k in customers if real_by_customer.get(k) == drafted_by_customer.get(k))
        c['blind_customers_with_time_but_no_invoice'] = sum(1 for k in customers if k not in real_by_customer)
        c['blind_customers_invoiced_without_time'] = sum(1 for k in customers if k not in drafted_by_customer)
        # Exact matches under one rounding policy applied to every invoice.
        for rnd in ROUNDINGS:
            hits = 0
            for iid in real:
                es = by_invoice.get(iid, [])
                if not es:
                    continue
                drafts, _ = draft(dict(ts, entries=es), '0000-01-01', '9999-12-31', group='project',
                                  round_up_minutes=rnd, include_billed=True)
                hits += sum(d['total'] for d in drafts) == invoices[iid]['total']
            c[f'policy_round_up_{rnd}m_exact'] = hits
        results[month] = {'counts': dict(sorted(c.items())), 'exact_by_variant': dict(sorted(variant_hits.items()))}

        n = c['real_invoices']
        print(f'== {month}: {n} real invoices ({c["found_by_time_entries"]} found by their time entries, '
              f'{c["found_by_period_only"]} by period only)')
        print(f'  exact total from time x rate:      {pct(c["exact"], n)}')
        print(f'  hours match, amount differs:       {pct(c["hours_match_amount_differs"], n)}')
        print(f'  hours differ:                      {pct(c["hours_differ"], n)}')
        print(f'  not from time at all:              {pct(c["not_from_time"], n)}')
        for k, v in sorted(c.items()):
            if ':' in k:
                print(f'    {k}: {v}')
        if variant_hits:
            print('  exact matches by variant: ' + ', '.join(f'{k} {v}' for k, v in sorted(variant_hits.items())))
        print('  one rounding policy for every invoice, exact: '
              + ', '.join(f'up to {r}m {c[f"policy_round_up_{r}m_exact"]}' for r in ROUNDINGS))
        print(f'  blind test ({c["blind_customers"]} customers), totals matching: '
              + ', '.join(f'up to {r}m {c[f"blind_round_up_{r}m_customer_total_matches"]}' for r in ROUNDINGS))

    if a.json_out:
        with open(a.json_out, 'w') as fh:
            json.dump(results, fh, indent=2, sort_keys=True)


if __name__ == '__main__':
    main()

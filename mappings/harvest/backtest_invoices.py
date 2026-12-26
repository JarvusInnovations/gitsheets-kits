#!/usr/bin/env python3
"""Back-test the mapped invoices against Harvest's, and against time and its billed rates.

Reads an imported timesheet repository and ledger repository (load.sh output)
and prints counts and shares only: no names, no amounts.

    python3 -I mappings/harvest/backtest_invoices.py <out-dir>/repo <out-dir>/ledger \
        [--mirror <mirror-repo> [--branch <name>]] [--all | --month 2026-01 ...]

1. Fidelity (with --mirror): every ledger invoice is compared with the Harvest
   invoice it came from (by origin), read from the mirror. Its total must equal
   Harvest's amount to the cent, and each line's quantity, unit price and
   amount must be what Harvest froze, never recomputed from time. Each
   mismatch class is counted, and so are Harvest invoices that did not map.

2. Drafting from time (with --all, or per --month): for each real invoice it
   drafts from exactly the time entries Harvest billed on it (each entry names
   its invoice), each priced at its billed rate (tools/rates.py, BilledRates:
   the invoice line that lists it, else its billed_rate; an entry whose rate
   is unknown is left out). Billed time is never priced from Rate records. It
   tries every combination of grouping (project, project-task, person, entry,
   all) and per-entry rounding (none, or up to 6, 15 or 30 minutes), and
   classifies it:

   - exact: some variant's total equals the real total
   - hours match, amount differs: the billed minutes equal the real invoice's
     hour lines, but no variant's total matches; the reasons found are counted
   - hours differ: billed minutes and invoiced hours disagree
   - not from time: no time entry names the invoice (fixed fees, retainers,
     expenses, products)
   - credit note: kind = credit; counted, never drafted from time

   The fidelity check compares credit notes like any invoice, and counts them.

3. Payments (with --mirror): for every Harvest invoice, the sum of the ledger
   payments on its ledger invoice against what Harvest says was paid (amount
   less due_amount), to the cent, with each disagreement counted by kind; the
   Harvest payments that did not map, by reason; and Harvest's state (paid,
   open, closed) against the settlement derived from the ledger payments
   (settled, outstanding, overpaid).

   --all classifies every invoice once. --month takes the invoices that bill a
   billable entry dated in the month or whose period overlaps it, and also
   runs the blind test a producer would face: draft each customer's month from
   all of its billable time (billed time at its billed rate, unbilled time
   from Rate records) and compare with the real invoices.
"""
import argparse
import collections
import json
import os
import sys
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tools'))
sys.path.insert(0, HERE)
from draft_invoices import GROUPS, build_invoices, load_timesheet, names_of, read_records  # noqa: E402
from rates import BilledRates  # noqa: E402
from check_payments import settlement  # noqa: E402
from harvest_to_timesheet import Mirror, MirrorError  # noqa: E402

ROUNDINGS = (0, 6, 15, 30)


def month_bounds(m):
    y, mo = map(int, m.split('-'))
    nxt = f'{y + (mo == 12):04d}-{(mo % 12) + 1:02d}-01'
    import datetime
    last = (datetime.date.fromisoformat(nxt) - datetime.timedelta(days=1)).isoformat()
    return f'{m}-01', last


def pct(n, d):
    return f'{n} ({100 * n / d:.0f}%)' if d else f'{n}'


def cents(value):
    """Harvest's decimal amount in cents, and whether it was whole cents."""
    exact = Decimal(str(value)) * 100
    c = exact.to_integral_value(rounding=ROUND_HALF_UP)
    return int(c), c == exact


def fidelity(invoices, mirror):
    """Compare every ledger invoice with the Harvest invoice it came from."""
    c = collections.Counter()
    vendor = {f"harvest:invoices/{r['id']}": r for r in mirror.sheet('invoices')}
    mapped = {r['origin']: r for r in invoices.values() if str(r.get('origin', '')).startswith('harvest:invoices/')}
    c['vendor_invoices'] = len(vendor)
    c['mapped_invoices'] = len(mapped)
    for org, v in vendor.items():
        if org not in mapped:
            c['not_mapped:' + ('no lines' if not v.get('line_items') else 'other')] += 1
    for org, r in sorted(mapped.items()):
        v = vendor.get(org)
        if v is None:
            c['mismatch:no Harvest invoice with this origin'] += 1
            continue
        c['compared'] += 1
        classes = set()
        credit = r.get('kind') == 'credit'
        if credit:
            c['credit_notes_compared'] += 1
        if credit != (Decimal(str(v['amount'])) < 0):
            classes.add('kind differs from the sign of Harvest\'s total')
        total, _ = cents(v['amount'])
        if r['total'] == total:
            c['total_matches_to_the_cent'] += 1
            if credit:
                c['credit_notes_total_matches_to_the_cent'] += 1
        else:
            classes.add('total differs')
        if r['subtotal'] + r['tax'] != r['total']:
            classes.add('subtotal plus tax differs from total')
        tax = cents(v.get('tax_amount', 0))[0] + cents(v.get('tax2_amount', 0))[0]
        if r['tax'] != tax:
            classes.add('tax differs')
        lines = [l for l in r['lines'] if l.get('x_harvest_kind') != 'Discount' or 'quantity' in l]
        items = v.get('line_items', [])
        if len(lines) != len(items):
            classes.add('line count differs')
        for l, li in zip(lines, items):
            if Decimal(str(l.get('quantity', 0))) != Decimal(str(li['quantity'])):
                classes.add('line quantity differs')
            unit, whole = cents(li['unit_price'])
            if not whole:
                classes.add('line unit price has fractions of a cent (kept rounded; amount exact)')
            elif l.get('unit_amount') != unit:
                classes.add('line unit price differs')
            if l['amount'] != cents(li['amount'])[0]:
                classes.add('line amount differs')
        if classes:
            c['with_a_mismatch'] += 1
        for k in classes:
            c['mismatch:' + k] += 1
    return c


def payments_fidelity(invoices, payments, vendor_invoices, vendor_payments):
    """Compare, for every Harvest invoice, the sum of the ledger payments that
    apply to its ledger invoice with what Harvest says was paid (amount less
    due_amount), to the cent; and tally Harvest's state against the
    settlement derived from the ledger payments. Counts only."""
    c = collections.Counter()
    mapped = {r['origin']: r for r in invoices.values() if str(r.get('origin', '')).startswith('harvest:invoices/')}
    paid = collections.defaultdict(int)
    origins = set()
    for p in payments:
        paid[p['invoice']] += p['amount']
        origins.add(p.get('origin'))
    c['vendor_payments'] = len(vendor_payments)
    c['mapped_payments'] = len(payments)
    for vp in vendor_payments:
        if f"harvest:invoices/{vp['invoice_id']}/payments/{vp['id']}" not in origins:
            c['payment_not_mapped:' + ('its invoice did not map' if f"harvest:invoices/{vp['invoice_id']}" not in mapped
                                       else 'other')] += 1
    for v in vendor_invoices:
        c['vendor_invoices'] += 1
        r = mapped.get(f"harvest:invoices/{v['id']}")
        if r is None:
            c['invoice_not_mapped'] += 1
            continue
        c['compared'] += 1
        want = cents(v['amount'])[0] - cents(v['due_amount'])[0]
        got = paid.get(r['id'], 0)
        if got == want:
            c['paid_amount_agrees_to_the_cent'] += 1
        else:
            c['disagrees:' + ('mapped payments short of what Harvest says was paid' if abs(got) < abs(want)
                              else 'mapped payments more than what Harvest says was paid')] += 1
        c[f"state:{v['state']} -> {settlement(r['total'], got) if r['status'] == 'sent' else r['status']}"] += 1
    return c


def priced(ts, entries):
    """(customer, entry, rate) for the billable entries among these: billed
    time at its billed rate (BilledRates), time not yet billed from Rate
    records. Entries with no customer or no rate are left out."""
    client_of = {p['id']: p.get('client') for p in ts['projects']}
    out = []
    for e in entries:
        if not e.get('billable') or not client_of.get(e.get('project')):
            continue
        if e.get('billed') is True:
            r = ts['billed_rates'].resolve(e)[1]
        else:
            r = ts['rate_index'].resolve(e)
        if r:
            out.append((client_of[e['project']], e, r))
    return out


def redraft(ts, entries, date_from, date_to, group, round_up_minutes):
    return build_invoices(priced(ts, entries), ts['names'], date_from, date_to, group, round_up_minutes)


def classify(ts, invoices, by_invoice, iid, c, variant_hits):
    """Draft one real invoice from the entries Harvest billed on it; count its class."""
    r = invoices[iid]
    if r.get('kind') == 'credit':
        c['credit_note'] += 1
        return
    es = by_invoice.get(iid, [])
    kinds = {l.get('x_harvest_kind', '') for l in r['lines']}
    if not es:
        c['not_from_time'] += 1
        for k in sorted(kinds):
            c[f'not_from_time_has_line_kind:{k}'] += 1
        return
    d_lo, d_hi = min(e['date'] for e in es), max(e['date'] for e in es)
    matched = None
    for rnd in ROUNDINGS:
        for g in GROUPS:
            drafts = redraft(ts, es, d_lo, d_hi, g, rnd)
            if sum(dr['total'] for dr in drafts) == r['total']:
                matched = (rnd, g)
                break
        if matched:
            break
    if matched:
        c['exact'] += 1
        variant_hits[f'round_up_{matched[0]}m/{matched[1]}'] += 1
        return
    hour_lines = [l for l in r['lines'] if l.get('unit') == 'hour']
    real_hours = sum(Decimal(str(l.get('quantity', 0))) for l in hour_lines)
    hours_by_round = {}
    for rnd in ROUNDINGS:
        mins = 0
        for e in es:
            m = e['minutes']
            if rnd and m > 0:
                m = -(-m // rnd) * rnd
            mins += m
        hours_by_round[rnd] = Decimal(mins) / 60
    tol = Decimal('0.01') * max(1, len(hour_lines))
    if any(abs(h - real_hours) <= tol for h in hours_by_round.values()):
        c['hours_match_amount_differs'] += 1
        reasons = []
        if kinds - {'Service'}:
            reasons.append('other line kinds on the invoice (' + ', '.join(sorted(kinds - {'Service'})) + ')')
        if any(l['amount'] < 0 for l in r['lines']):
            reasons.append('negative line (discount or drawdown)')
        rates_used = {l.get('unit_amount') for l in hour_lines}
        drafted_rates = {r['amount'] for _c, _e, r in priced(ts, es)}
        if rates_used - drafted_rates:
            reasons.append('a line rate no time entry was billed at (manual rate)')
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


def policy_hits(ts, invoices, by_invoice, real, c):
    """Exact matches under one rounding policy applied to every invoice."""
    for rnd in ROUNDINGS:
        hits = 0
        for iid in real:
            es = by_invoice.get(iid, [])
            if not es:
                continue
            drafts = redraft(ts, es, '0000-01-01', '9999-12-31', 'project', rnd)
            hits += sum(d['total'] for d in drafts) == invoices[iid]['total']
        c[f'policy_round_up_{rnd}m_exact'] = hits


def print_drafting(label, c, variant_hits, blind=True):
    n = c['real_invoices']
    print(f'== {label}: {n} real invoices' + (f' ({c["found_by_time_entries"]} found by their time entries, '
                                               f'{c["found_by_period_only"]} by period only)' if blind else ''))
    print(f'  exact total from time x rate:      {pct(c["exact"], n)}')
    print(f'  billed entries with no known rate: {c["billed_entries_rate_unknown"]}')
    print(f'  hours match, amount differs:       {pct(c["hours_match_amount_differs"], n)}')
    print(f'  hours differ:                      {pct(c["hours_differ"], n)}')
    print(f'  not from time at all:              {pct(c["not_from_time"], n)}')
    print(f'  credit notes (not drafted):        {pct(c["credit_note"], n)}')
    for k, v in sorted(c.items()):
        if ':' in k:
            print(f'    {k}: {v}')
    if variant_hits:
        print('  exact matches by variant: ' + ', '.join(f'{k} {v}' for k, v in sorted(variant_hits.items())))
    print('  one rounding policy for every invoice, exact: '
          + ', '.join(f'up to {r}m {c[f"policy_round_up_{r}m_exact"]}' for r in ROUNDINGS))
    if blind:
        print(f'  blind test ({c["blind_customers"]} customers), totals matching: '
              + ', '.join(f'up to {r}m {c[f"blind_round_up_{r}m_customer_total_matches"]}' for r in ROUNDINGS))


def print_payments(c):
    print(f'== payments: {c["mapped_payments"]} of {c["vendor_payments"]} Harvest payments mapped; '
          f'{c["compared"]} mapped invoices compared ({c["vendor_invoices"]} in the mirror)')
    print(f'  paid amount agrees to the cent:    {pct(c["paid_amount_agrees_to_the_cent"], c["compared"])}')
    for k, v in sorted(c.items()):
        if k.startswith(('disagrees:', 'payment_not_mapped:')):
            print(f'    {k}: {v}')
    print('  Harvest state -> settlement derived from the ledger payments:')
    for k, v in sorted(c.items()):
        if k.startswith('state:'):
            print(f'    {k[6:]}: {v}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('timesheet')
    ap.add_argument('ledger')
    ap.add_argument('--mirror', help='the Harvest mirror the import came from, for the fidelity check')
    ap.add_argument('--branch', help='the mirror branch (default HEAD)')
    ap.add_argument('--all', action='store_true', help='classify every invoice once')
    ap.add_argument('--month', action='append', default=[])
    ap.add_argument('--json-out')
    a = ap.parse_args()
    if not (a.mirror or a.all or a.month):
        ap.error('give --mirror, --all or at least one --month')

    ts = load_timesheet(a.timesheet)
    invoices = {r['id']: r for r in read_records(a.ledger, 'invoices')}
    ts['billed_rates'] = BilledRates(invoices.values())
    ts['names'] = names_of(ts)
    unknown = sum(1 for e in ts['entries'] if e.get('billed') is True and ts['billed_rates'].resolve(e)[1] is None)
    by_invoice = collections.defaultdict(list)
    for e in ts['entries']:
        if e.get('invoice') in invoices:
            by_invoice[e['invoice']].append(e)

    results = {}
    if a.mirror:
        try:
            mirror = Mirror(a.mirror, a.branch or 'HEAD')
        except MirrorError as err:
            sys.exit(f'error: {err}')
        c = fidelity(invoices, mirror)
        results['fidelity'] = dict(sorted(c.items()))
        print(f'== fidelity: {c["compared"]} mapped invoices compared with Harvest\'s '
              f'({c["vendor_invoices"]} in the mirror)')
        print(f'  total matches to the cent:         {pct(c["total_matches_to_the_cent"], c["compared"])}')
        print(f'  with any mismatch:                 {pct(c["with_a_mismatch"], c["compared"])}')
        print(f'  credit notes matching to the cent: {c["credit_notes_total_matches_to_the_cent"]} of {c["credit_notes_compared"]}')
        for k, v in sorted(c.items()):
            if ':' in k:
                print(f'    {k}: {v}')
        c = payments_fidelity(invoices, read_records(a.ledger, 'payments'), mirror.sheet('invoices'),
                              mirror.sheet('invoice-payments'))
        results['payments'] = dict(sorted(c.items()))
        print_payments(c)

    if a.all:
        c = collections.Counter()
        variant_hits = collections.Counter()
        real = sorted(invoices)
        c['real_invoices'] = len(real)
        c['billed_entries_rate_unknown'] = unknown
        for iid in real:
            classify(ts, invoices, by_invoice, iid, c, variant_hits)
        policy_hits(ts, invoices, by_invoice, real, c)
        results['all'] = {'counts': dict(sorted(c.items())), 'exact_by_variant': dict(sorted(variant_hits.items()))}
        print_drafting('every invoice', c, variant_hits, blind=False)

    for month in a.month:
        lo, hi = month_bounds(month)
        month_entries = [e for e in ts['entries'] if lo <= e['date'] <= hi and e.get('billable')]
        referenced = {e['invoice'] for e in month_entries if e.get('invoice') in invoices}
        by_period = {i for i, r in invoices.items()
                     if 'period' in r and r['period']['start'] <= hi and r['period']['end'] >= lo}
        real = sorted(referenced | by_period)
        c = collections.Counter()
        c['real_invoices'] = len(real)
        c['billed_entries_rate_unknown'] = sum(1 for e in month_entries if e.get('billed') is True
                                              and ts['billed_rates'].resolve(e)[1] is None)
        c['found_by_time_entries'] = len(referenced)
        c['found_by_period_only'] = len(by_period - referenced)
        variant_hits = collections.Counter()
        for iid in real:
            classify(ts, invoices, by_invoice, iid, c, variant_hits)

        # Blind test: one draft per customer for the month, from all billable
        # time, under each rounding policy.
        real_by_customer = collections.defaultdict(int)
        for iid in real:
            real_by_customer[invoices[iid]['customer']] += invoices[iid]['total']
        customers = set(real_by_customer)
        for rnd in ROUNDINGS:
            drafts = redraft(ts, month_entries, lo, hi, 'project-task', rnd)
            drafted_by_customer = {d['customer']: d['total'] for d in drafts}
            customers = set(real_by_customer) | set(drafted_by_customer)
            c['blind_customers'] = len(customers)
            c[f'blind_round_up_{rnd}m_customer_total_matches'] = sum(
                1 for k in customers if real_by_customer.get(k) == drafted_by_customer.get(k))
        c['blind_customers_with_time_but_no_invoice'] = sum(1 for k in customers if k not in real_by_customer)
        c['blind_customers_invoiced_without_time'] = sum(1 for k in customers if k not in drafted_by_customer)
        policy_hits(ts, invoices, by_invoice, real, c)
        results[month] = {'counts': dict(sorted(c.items())), 'exact_by_variant': dict(sorted(variant_hits.items()))}
        print_drafting(month, c, variant_hits)

    if a.json_out:
        with open(a.json_out, 'w') as fh:
            json.dump(results, fh, indent=2, sort_keys=True)


if __name__ == '__main__':
    main()

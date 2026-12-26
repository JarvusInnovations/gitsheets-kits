#!/usr/bin/env python3
"""Draft invoices from Timesheet records and Rate records.

A reference producer for gitsheets.io/ledger/invoice/v1: it reads a timesheet
repository's working tree (time entries, projects, tasks, people, rates) and
writes one draft invoice per customer for a period, as JSON Lines ready for
`gitsheets upsert invoices -` in a ledger repository.

    python3 -I tools/draft_invoices.py timesheet/ --from 2027-01-01 --to 2027-01-31 \
        [--customer acme] [--group project-task] [--round-up-minutes 0]
        [--require-done-through]

What goes on a draft:

- Every time entry dated in the period whose project belongs to the customer,
  that is billable, and that is not yet billed. A project's customer is its
  client's customer field, or the client's own id when it has none
  (specs/customers.md).
  Correcting entries (negative minutes) are included and net out inside
  their line. Time already billed is never priced again: its rate is on the
  invoice line that billed it (tools/rates.py, BilledRates).
- Only on projects billed hourly (billing.method = hourly, or no billing
  stated). A fixed_fee project gets no time lines: its fee is an invoice line
  a person adds. A none project gets nothing. The billable time skipped on
  each is counted (entries and minutes) in the report.
- Each entry is priced with the rate the Rate contract's resolution order
  picks for it (tools/rates.py). An entry with no rate, or whose rate is
  ambiguous, is left off and reported.
- Entries are grouped into lines by --group: project, project-task (the
  default), person, entry (one line per entry) or all (one line). Entries
  in one group with different rates make one line per rate: a line that
  lists time entries has a single rate.
- quantity is the entries' minutes as hours, rounded half up to 0.01;
  amount is quantity times the rate, rounded half up to a whole minor unit.
  --round-up-minutes N first rounds each entry up to a multiple of N
  minutes, for organisations that bill rounded time.

With --require-done-through it refuses to draft a period that someone with
billable time in it has not finished (their done-through date is before the
period's last day).

Standard library only (Python 3.11+). Prints a summary of what it left out
to stderr.
"""
import argparse
import collections
import json
import os
import sys
import tomllib
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rates import Rates  # noqa: E402  (the lookup rule lives in tools/rates.py)

GROUPS = ('project', 'project-task', 'person', 'entry', 'all')


def sheet_config(repo, sheet):
    cfg = os.path.join(repo, '.gitsheets', f'{sheet}.toml')
    if not os.path.exists(cfg):
        return None
    with open(cfg, 'rb') as fh:
        return tomllib.load(fh)['gitsheet']


def parse_markdown(text, body_field):
    """A markdown record: TOML frontmatter between +++ lines, then the body.
    The file's final newline belongs to the file, not the body."""
    if not text.startswith('+++\n'):
        raise ValueError('markdown record without +++ frontmatter')
    end = text.index('\n+++\n', 3)
    record = tomllib.loads(text[4:end + 1])
    body = text[end + 5:]
    if body.startswith('\n'):
        body = body[1:]
    if body.endswith('\n'):
        body = body[:-1]
    record[body_field] = body
    return record


def read_records(repo, sheet):
    """Records of a sheet, in sorted path order, from TOML files or, for a
    markdown sheet, .md files with the body under the configured field.
    Attachment directories are passed over."""
    cfg = sheet_config(repo, sheet)
    if not cfg:
        return []
    root = os.path.join(repo, cfg.get('root', '.'))
    fmt = cfg.get('format', {})
    ext = {'markdown': '.md', 'mdx': '.mdx'}.get(fmt.get('type'), '.toml')
    if not os.path.isdir(root):
        return []
    paths = []
    for dp, dns, fns in os.walk(root):
        dns.sort()
        paths.extend(os.path.join(dp, f) for f in fns if f.endswith(ext))
    out = []
    for p in sorted(paths):
        if ext == '.toml':
            with open(p, 'rb') as fh:
                out.append(tomllib.load(fh))
        else:
            with open(p, encoding='utf-8', newline='') as fh:
                out.append(parse_markdown(fh.read(), fmt['body']))
    return out


def half_up(value, exp='1'):
    return value.quantize(Decimal(exp), rounding=ROUND_HALF_UP)


def entry_minutes(entry, round_up_minutes):
    m = entry['minutes']
    if round_up_minutes and m > 0:
        m = -(-m // round_up_minutes) * round_up_minutes
    return m


def describe(group, key, names, entries):
    project, task, person, entry = key
    if group == 'project':
        return names['projects'].get(project, project)
    if group == 'project-task':
        p = names['projects'].get(project, project)
        return f"{p}: {names['tasks'].get(task, task)}" if task else p
    if group == 'person':
        return names['people'].get(person, person)
    if group == 'entry':
        # One line per entry: the entry's notes, as written for the client.
        return entries[0].get('notes') or f"{names['people'].get(person, person)}, {entries[0]['date']}"
    return 'Services'


def group_key(group, e):
    if group == 'project':
        return (e.get('project'), None, None, None)
    if group == 'project-task':
        return (e.get('project'), e.get('task'), None, None)
    if group == 'person':
        return (None, None, e['person'], None)
    if group == 'entry':
        return (e.get('project'), e.get('task'), e['person'], e['id'])
    return (None, None, None, None)


def names_of(ts):
    return {
        'projects': {p['id']: p['name'] for p in ts['projects']},
        'tasks': {t['id']: t['name'] for t in ts['tasks']},
        'people': {p['id']: p['name'] for p in ts['people']},
    }


def customer_of_project(ts):
    """Project id -> the ledger customer billed for its time: the project's
    client's customer, or the client's own id. Projects with no client are
    left out."""
    clients = {c['id']: c for c in ts.get('clients', [])}
    out = {}
    for p in ts['projects']:
        if p.get('client'):
            out[p['id']] = clients.get(p['client'], {}).get('customer') or p['client']
    return out


def build_invoices(priced, names, date_from, date_to, group='project-task', round_up_minutes=0):
    """Draft invoices from priced entries. priced is a list of (customer,
    entry, rate), where rate is a dict with amount and currency. Entries are
    grouped into lines by group, with one line per rate within a group."""
    # customer -> currency -> (group key, unit amount) -> [entries]
    buckets = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(list)))
    for cust, e, r in priced:
        buckets[cust][r['currency']][(group_key(group, e), r['amount'])].append(e)

    invoices = []
    for client in sorted(buckets):
        for cur in sorted(buckets[client]):
            lines = []
            for (key, unit) in sorted(buckets[client][cur], key=lambda k: (tuple(x or '' for x in k[0]), k[1])):
                es = buckets[client][cur][(key, unit)]
                mins = sum(entry_minutes(e, round_up_minutes) for e in es)
                if mins == 0:
                    continue
                qty = half_up(Decimal(mins) / 60, '0.01')
                line = {
                    'description': describe(group, key, names, es),
                    'quantity': float(qty),
                    'unit': 'hour',
                    'unit_amount': unit,
                    'amount': int(half_up(qty * unit)),
                    'time_entries': sorted(e['id'] for e in es),
                }
                if key[0] and group in ('project', 'project-task', 'entry'):
                    line['project'] = key[0]
                lines.append(line)
            if not lines:
                continue
            subtotal = sum(l['amount'] for l in lines)
            inv_id = f'draft-{client}-{date_from}' + ('' if len(buckets[client]) == 1 else f'-{cur.lower()}')
            invoices.append({
                'id': inv_id,
                'customer': client,
                'status': 'draft',
                'period': {'start': date_from, 'end': date_to},
                'currency': cur,
                'lines': lines,
                'subtotal': subtotal,
                'tax': 0,
                'total': subtotal,
            })
    return invoices


def draft(ts, date_from, date_to, customer=None, group='project-task', round_up_minutes=0, entry_filter=None):
    """Draft invoices for a period from billable time not yet billed, priced
    from Rate records. ts is the dict load_timesheet returns. entry_filter, if
    given, is a predicate an entry must also pass."""
    projects = {p['id']: p for p in ts['projects']}
    customer_of = customer_of_project(ts)
    rates = ts['rate_index']
    skipped = collections.Counter()
    priced = []
    for e in ts['entries']:
        if not (date_from <= e['date'] <= date_to):
            continue
        if entry_filter and not entry_filter(e):
            continue
        if not e.get('billable'):
            continue
        if e.get('billed'):
            skipped['already_billed'] += 1
            continue
        client = customer_of.get(e.get('project'))
        if not client:
            skipped['no_customer'] += 1
            continue
        if customer and client != customer:
            continue
        method = (projects[e['project']].get('billing') or {}).get('method', 'hourly')
        if method != 'hourly':
            label = 'fixed_fee_project' if method == 'fixed_fee' else 'project_not_billed_from_time'
            skipped[label] += 1
            skipped[label + '_minutes'] += e['minutes']
            continue
        outcome, r = rates.lookup(e)
        if not r:
            skipped['ambiguous_rate' if outcome == 'ambiguous' else 'no_rate'] += 1
            continue
        priced.append((client, e, r))
    return build_invoices(priced, names_of(ts), date_from, date_to, group, round_up_minutes), skipped


def load_timesheet(repo):
    ts = {s: read_records(repo, s) for s in ('people', 'clients', 'projects', 'tasks', 'rates')}
    ts['entries'] = read_records(repo, 'time-entries')
    ts['rate_index'] = Rates(ts['rates'])
    return ts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet', help='a timesheet repository working tree')
    ap.add_argument('--from', dest='date_from', required=True, help='first day, YYYY-MM-DD')
    ap.add_argument('--to', dest='date_to', required=True, help='last day, YYYY-MM-DD')
    ap.add_argument('--customer', help='one ledger customer id; default all')
    ap.add_argument('--group', choices=GROUPS, default='project-task')
    ap.add_argument('--round-up-minutes', type=int, default=0)
    ap.add_argument('--require-done-through', action='store_true',
                    help="refuse unless everyone with billable time in the period is done through its last day")
    a = ap.parse_args(argv)
    ts = load_timesheet(a.timesheet)
    if a.require_done_through:
        through = {r['person']: r['through'] for r in read_records(a.timesheet, 'done-through')}
        client_of = customer_of_project(ts)
        people = {e['person'] for e in ts['entries']
                  if a.date_from <= e['date'] <= a.date_to and e.get('billable')
                  and (not a.customer or client_of.get(e.get('project')) == a.customer)}
        open_ = sorted(p for p in people if through.get(p, '') < a.date_to)
        if open_:
            sys.exit(f"refused: not done through {a.date_to}: " + ', '.join(
                f"{p} (through {through[p]})" if p in through else f"{p} (nothing stated)" for p in open_))
    invoices, skipped = draft(ts, a.date_from, a.date_to, a.customer, a.group, a.round_up_minutes)
    for inv in invoices:
        print(json.dumps(inv, sort_keys=True, ensure_ascii=False))
    print(f'drafted {len(invoices)} invoice(s); left out: '
          + (', '.join(f'{k} {v}' for k, v in sorted(skipped.items())) or 'nothing')
          + (f'; rate conflicts: {ts["rate_index"].conflicts}' if ts['rate_index'].conflicts else ''),
          file=sys.stderr)


if __name__ == '__main__':
    main()

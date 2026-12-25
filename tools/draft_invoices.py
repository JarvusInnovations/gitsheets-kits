#!/usr/bin/env python3
"""Draft invoices from Timesheet records and Rate records.

A reference producer for gitsheets.io/ledger/invoice/v1: it reads a timesheet
repository's working tree (time entries, projects, tasks, people, rates) and
writes one draft invoice per customer for a period, as JSON Lines ready for
`gitsheets upsert invoices -` in a ledger repository.

    python3 -I tools/draft_invoices.py timesheet/ --from 2027-01-01 --to 2027-01-31 \
        [--customer acme] [--group project-task] [--round-up-minutes 0] [--include-billed]
        [--require-done-through]

What goes on a draft:

- Every time entry dated in the period whose project belongs to the customer
  (the project's client), that is billable, and that is not yet billed
  (unless --include-billed). Correcting entries (negative minutes) are
  included and net out inside their line.
- Each entry is priced with the rate the Rate contract's resolution order
  picks for it. An entry with no rate is left off and reported.
- Entries are grouped into lines by --group: project, project-task (the
  default), person, entry (one line per entry) or all (one line). Entries
  in one group with different rates make one line per rate.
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

GROUPS = ('project', 'project-task', 'person', 'entry', 'all')

# The Rate contract's resolution order: most specific scope first.
SCOPE_ORDER = (
    ('project', 'task', 'person'),
    ('project', 'task'), ('project', 'person'), ('task', 'person'),
    ('project',), ('task',), ('person',),
    (),
)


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


class Rates:
    """Rate records indexed for the contract's resolution order."""

    def __init__(self, rates):
        self.by_scope = collections.defaultdict(list)
        self.conflicts = 0
        for r in rates:
            scope = tuple(f for f in ('project', 'task', 'person') if f in r)
            key = (scope, tuple(r[f] for f in scope))
            self.by_scope[key].append(r)
        for key, rs in self.by_scope.items():
            rs.sort(key=lambda r: (r.get('starts_on', ''), r['id']))
            starts = [r.get('starts_on', '') for r in rs]
            self.conflicts += len(starts) - len(set(starts))

    def resolve(self, entry):
        """The rate record that prices this entry, or None."""
        for scope in SCOPE_ORDER:
            if any(f not in entry for f in scope):
                continue
            rs = self.by_scope.get((scope, tuple(entry[f] for f in scope)))
            if not rs:
                continue
            current = None
            for r in rs:  # sorted by starts_on: keep the latest that has begun
                if r.get('starts_on', '') <= entry['date']:
                    current = r
            if current and current.get('ends_on', '9999-12-31') >= entry['date']:
                return current
        return None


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


def draft(ts, date_from, date_to, customer=None, group='project-task', round_up_minutes=0,
          include_billed=False, entry_filter=None):
    """Draft invoices for a period. ts is the dict load_timesheet returns.
    entry_filter, if given, is a predicate an entry must also pass."""
    projects = {p['id']: p for p in ts['projects']}
    names = {
        'projects': {k: v['name'] for k, v in projects.items()},
        'tasks': {t['id']: t['name'] for t in ts['tasks']},
        'people': {p['id']: p['name'] for p in ts['people']},
    }
    rates = ts['rate_index']
    skipped = collections.Counter()
    # customer -> currency -> (group key, rate id) -> [entries]
    buckets = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(list)))
    rate_of = {}
    for e in ts['entries']:
        if not (date_from <= e['date'] <= date_to):
            continue
        if entry_filter and not entry_filter(e):
            continue
        if not e.get('billable'):
            continue
        if e.get('billed') and not include_billed:
            skipped['already_billed'] += 1
            continue
        client = projects.get(e.get('project'), {}).get('client')
        if not client:
            skipped['no_customer'] += 1
            continue
        if customer and client != customer:
            continue
        r = rates.resolve(e)
        if not r:
            skipped['no_rate'] += 1
            continue
        rate_of[r['id']] = r
        buckets[client][r['currency']][(group_key(group, e), r['id'])].append(e)

    invoices = []
    for client in sorted(buckets):
        for cur in sorted(buckets[client]):
            lines = []
            for (key, rid) in sorted(buckets[client][cur], key=lambda k: (tuple(x or '' for x in k[0]), k[1])):
                es = buckets[client][cur][(key, rid)]
                mins = sum(entry_minutes(e, round_up_minutes) for e in es)
                if mins == 0:
                    continue
                unit = rate_of[rid]['amount']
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
    return invoices, skipped


def load_timesheet(repo):
    ts = {s: read_records(repo, s) for s in ('people', 'projects', 'tasks', 'rates')}
    ts['entries'] = read_records(repo, 'time-entries')
    ts['rate_index'] = Rates(ts['rates'])
    return ts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('timesheet', help='a timesheet repository working tree')
    ap.add_argument('--from', dest='date_from', required=True, help='first day, YYYY-MM-DD')
    ap.add_argument('--to', dest='date_to', required=True, help='last day, YYYY-MM-DD')
    ap.add_argument('--customer', help='one customer (client id); default all')
    ap.add_argument('--group', choices=GROUPS, default='project-task')
    ap.add_argument('--round-up-minutes', type=int, default=0)
    ap.add_argument('--include-billed', action='store_true')
    ap.add_argument('--require-done-through', action='store_true',
                    help="refuse unless everyone with billable time in the period is done through its last day")
    a = ap.parse_args(argv)
    ts = load_timesheet(a.timesheet)
    if a.require_done_through:
        through = {r['person']: r['through'] for r in read_records(a.timesheet, 'done-through')}
        client_of = {p['id']: p.get('client') for p in ts['projects']}
        people = {e['person'] for e in ts['entries']
                  if a.date_from <= e['date'] <= a.date_to and e.get('billable')
                  and (not a.customer or client_of.get(e.get('project')) == a.customer)}
        open_ = sorted(p for p in people if through.get(p, '') < a.date_to)
        if open_:
            sys.exit(f"refused: not done through {a.date_to}: " + ', '.join(
                f"{p} (through {through[p]})" if p in through else f"{p} (nothing stated)" for p in open_))
    invoices, skipped = draft(ts, a.date_from, a.date_to, a.customer, a.group,
                              a.round_up_minutes, a.include_billed)
    for inv in invoices:
        print(json.dumps(inv, sort_keys=True, ensure_ascii=False))
    print(f'drafted {len(invoices)} invoice(s); left out: '
          + (', '.join(f'{k} {v}' for k, v in sorted(skipped.items())) or 'nothing')
          + (f'; rate conflicts: {ts["rate_index"].conflicts}' if ts['rate_index'].conflicts else ''),
          file=sys.stderr)


if __name__ == '__main__':
    main()

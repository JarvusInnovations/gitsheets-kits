#!/usr/bin/env python3
"""Map a Harvest mirror into Timesheet, Rate and Invoice contract records.

Input: a Harvest mirror, a gitsheets repository holding Harvest's records in
Harvest's own shape (one sheet per kind of record, nested objects flattened
to parent_child keys, nulls left out), read at one branch or commit and never
written:

    users/<slug>.toml
    clients/<id>.toml
    projects/<client_id>/<id>.toml
    tasks/<id>.toml
    time-entries/<user_slug>/<YYYY>/<MM>/<DD>/<id>.toml
    invoices/<YYYY>/<id>.toml            (PDF at invoices/<YYYY>/<id>/invoice.pdf)

Sheet roots come from the mirror's .gitsheets/<sheet>.toml. Before reading
anything it runs validate-mirror.sh on the same branch, and refuses to map a
mirror that does not validate against harvestapp.com/harvest/*/v1.

Output, in <out-dir>: one JSON Lines file per sheet,

    timesheet:  people, clients, projects, tasks, rates, time-entries
    ledger:     customers, invoices

plus invoice-pdfs.tsv (record path, PDF path in the mirror) and report.json
with counts. Load them with load.sh.

Time: minutes = Harvest's raw hours x 60, rounded half up (away from zero for
negative hours). rounded_hours is never read. Running timers, zero-hour
entries and entries that round to zero minutes are skipped and counted.
Negative hours are carried as negative minutes, or with
--negative-hours refuse, left out and listed by Harvest id in report.json.

Re-import: with --existing <timesheet-repo> (and --existing-ledger
<ledger-repo>), every record whose origin is already in that repository keeps
the id it has there, so a rename in Harvest changes the record's fields, never
its id or path. New records get keys that do not collide with existing ones.

The mapping is deterministic: the same mirror commit (and the same existing
repositories) give byte-identical output. Records are read in sorted path
order and nothing depends on the clock, the host or the time zone.

Usage: python3 -I harvest_to_timesheet.py <mirror-repo> <out-dir> [--branch <name>]
           [--negative-hours carry|refuse]
           [--existing <timesheet-repo>] [--existing-ledger <ledger-repo>]
validate-mirror.sh needs gitsheets-axi (set SHEETS_AXI). Otherwise standard
library only (Python 3.11+).
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys
import tomllib
import unicodedata
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
VALIDATE = os.path.join(HERE, 'validate-mirror.sh')
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tools'))
from draft_invoices import Rates, read_records  # noqa: E402

SYSTEM = 'harvest'
MAX_SLUG = 60

# Harvest reports a user's zone by its Rails name; the contract uses IANA.
RAILS_TO_IANA = {
    'Eastern Time (US & Canada)': 'America/New_York',
    'Central Time (US & Canada)': 'America/Chicago',
    'Mountain Time (US & Canada)': 'America/Denver',
    'Arizona': 'America/Phoenix',
    'Pacific Time (US & Canada)': 'America/Los_Angeles',
    'Alaska': 'America/Juneau',
    'Hawaii': 'Pacific/Honolulu',
    'Atlantic Time (Canada)': 'America/Halifax',
    'London': 'Europe/London',
    'Dublin': 'Europe/Dublin',
    'Lisbon': 'Europe/Lisbon',
    'Paris': 'Europe/Paris',
    'Berlin': 'Europe/Berlin',
    'Amsterdam': 'Europe/Amsterdam',
    'Madrid': 'Europe/Madrid',
    'Rome': 'Europe/Rome',
    'UTC': 'Etc/UTC',
}

# Fields on a time entry that carry money or budgets. They never reach a time
# entry; rates are rebuilt as Rate records from billable_rate.
ENTRY_MONEY_FIELDS = {
    'billable_rate', 'cost_rate', 'task_assignment_hourly_rate', 'user_assignment_hourly_rate',
    'task_assignment_budget', 'user_assignment_budget', 'budgeted',
}

# Harvest projects bill by one dimension; it decides a rate's scope.
BILL_BY_SCOPE = {'Project': ('project',), 'Tasks': ('project', 'task'), 'People': ('project', 'person')}

ISSUES = collections.Counter()


def slugify(text):
    """Lowercase ASCII words joined by hyphens, at most MAX_SLUG characters,
    cut at a word boundary."""
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    text = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')
    if len(text) > MAX_SLUG:
        ISSUES['key_shortened_from_long_name'] += 1
        cut = text[:MAX_SLUG + 1]
        text = cut[:cut.rfind('-')] if '-' in cut else text[:MAX_SLUG]
    return text or 'unnamed'


class MirrorError(Exception):
    pass


class Mirror:
    """A Harvest mirror read at one commit, from git objects: the working tree
    is never read and nothing is written."""

    def __init__(self, repo, ref='HEAD'):
        self.repo = repo
        try:
            self.commit = self._git('rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}').decode().strip()
        except subprocess.CalledProcessError:
            raise MirrorError(f'not a commit in the mirror: {ref}')
        self.blobs = {}
        for item in self._git('ls-tree', '-r', '-z', '--full-tree', self.commit).split(b'\0'):
            if not item:
                continue
            meta, path = item.split(b'\t', 1)
            _mode, kind, sha = meta.split()
            if kind == b'blob':
                self.blobs[path.decode()] = sha.decode()

    def _git(self, *args, stdin=None):
        return subprocess.run(['git', '-C', self.repo, *args], input=stdin, check=True,
                              capture_output=True).stdout

    def has(self, path):
        return path in self.blobs

    def read(self, paths):
        """The contents of these files, as text, in the same order."""
        if not paths:
            return []
        out = self._git('cat-file', '--batch', stdin=''.join(self.blobs[p] + '\n' for p in paths).encode())
        texts, i = [], 0
        for _ in paths:
            nl = out.index(b'\n', i)
            size = int(out[i:nl].split()[2])
            texts.append(out[nl + 1:nl + 1 + size].decode('utf-8'))
            i = nl + 1 + size + 1
        return texts

    def sheet(self, name):
        """All records of a sheet, in sorted path order; [] when the mirror lacks it."""
        cfg = f'.gitsheets/{name}.toml'
        if cfg not in self.blobs:
            return []
        root = tomllib.loads(self.read([cfg])[0])['gitsheet'].get('root', '.').strip('/')
        prefix = '' if root in ('', '.') else root + '/'
        paths = sorted(p for p in self.blobs
                       if p.startswith(prefix) and p.endswith('.toml') and not p.startswith('.gitsheets/'))
        return [tomllib.loads(t) for t in self.read(paths)]


def validate_mirror(repo, branch):
    """Run validate-mirror.sh; refuse to go on unless every record conforms."""
    r = subprocess.run([VALIDATE, repo] + (['--branch', branch] if branch else []),
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit('refused: the mirror does not validate against harvestapp.com/harvest/*/v1 '
                 f'(validate-mirror.sh exit {r.returncode}); nothing was mapped')
    return r.stdout.splitlines()


def origin(kind, hid):
    return f'{SYSTEM}:{kind}/{hid}'


def drop_none(d):
    return {k: v for k, v in d.items() if v is not None and v != {} and v != ''}


def cents(value, counter_key):
    exact = Decimal(str(value)) * 100
    c = exact.to_integral_value(rounding=ROUND_HALF_UP)
    if c != exact:
        ISSUES[counter_key] += 1
    return int(c)


def hours_to_minutes(hours):
    """Harvest's raw decimal hours as whole minutes: hours x 60, rounded half
    up, away from zero for negative hours. Returns (minutes, exact minutes)."""
    exact = hours * 60
    return int(exact.to_integral_value(rounding=ROUND_HALF_UP)), exact


class Existing:
    """Ids already given to origins in a repository being re-imported into."""

    def __init__(self, repo, sheets):
        self.by_origin = {s: {} for s in sheets}
        if not repo:
            return
        for s in sheets:
            for r in read_records(repo, s):
                if 'origin' in r:
                    self.by_origin[s][r['origin']] = r['id']

    def keys(self, sheet, records, kind, derive):
        """Map Harvest id -> key. Existing records keep their id; the rest get
        derive(record), or derive(record)-<harvest id> when that is taken.
        Records are handled in Harvest id order, so with no existing
        repository the lowest id keeps the plain slug."""
        known = self.by_origin[sheet]
        keys = {}
        taken = set(known.values())
        for r in records:
            k = known.get(origin(kind, r['id']))
            if k:
                keys[r['id']] = k
                ISSUES[f'{sheet}_kept_existing_id'] += 1
        for r in sorted(records, key=lambda r: r['id']):
            if r['id'] in keys:
                continue
            k = derive(r)
            if k in taken:
                k = f"{k}-{r['id']}"
                ISSUES[f'{sheet}_key_collisions'] += 1
            keys[r['id']] = k
            taken.add(k)
        return keys


def derive_rates(entries, projects, person_key, project_key, task_key, existing):
    """Rebuild dated Rate records from the rate Harvest stamped on each
    billable entry. Scope comes from the project's bill_by; a new record starts
    on each date the stamped rate changes. On a day with several rates for one
    scope, the most frequent wins and the others are counted as conflicts."""
    bill_by = {p['id']: p.get('bill_by') for p in projects}
    series = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    meta = {}
    for e in entries:
        if not e.get('billable'):
            continue
        if 'billable_rate' not in e:
            ISSUES['billable_entry_without_rate_snapshot'] += 1
            continue
        scope = BILL_BY_SCOPE.get(bill_by.get(e['project_id']))
        if not scope:
            ISSUES['rate_snapshot_on_project_not_billed_by_time'] += 1
            continue
        sk = (e['project_id'],
              e['task_id'] if 'task' in scope else None,
              e['user_id'] if 'person' in scope else None)
        series[sk][e['spent_date']][(cents(e['billable_rate'], 'rate_not_whole_cents'),
                                     e.get('client_currency', 'USD'))] += 1
        if sk not in meta:
            meta[sk] = (e.get('task_assignment_id') if 'task' in scope else
                        e.get('user_assignment_id') if 'person' in scope else None)
    known = existing.by_origin['rates']
    out = []
    for sk in sorted(series, key=lambda k: tuple(-1 if x is None else x for x in k)):
        pid, tid, uid = sk
        current = None
        for day in sorted(series[sk]):
            counts = series[sk][day]
            (amount, cur), n = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            ISSUES['rate_snapshot_conflicts_same_day'] += sum(counts.values()) - n
            if current == (amount, cur):
                continue
            current = (amount, cur)
            if tid is not None:
                src = f'projects/{pid}/task_assignments/{meta[sk]}'
            elif uid is not None:
                src = f'projects/{pid}/user_assignments/{meta[sk]}'
            else:
                src = f'projects/{pid}'
            org = f'{SYSTEM}:{src}@{day}'
            rid = known.get(org) or '-'.join(
                ['harvest', f'p{pid}'] + ([f't{tid}'] if tid is not None else [])
                + ([f'u{uid}'] if uid is not None else []) + [day.replace('-', '')])
            out.append(drop_none({
                'id': rid,
                'amount': amount,
                'currency': cur,
                'project': project_key.get(pid),
                'task': task_key.get(tid) if tid is not None else None,
                'person': person_key.get(uid) if uid is not None else None,
                'starts_on': day,
                'origin': org,
            }))
    return out


def invoice_keys(invoices, existing):
    """Keys for the invoices that map (a negative total is a credit, not an
    invoice), from the invoice number."""
    positive = [r for r in invoices if Decimal(str(r['amount'])) >= 0]
    ISSUES['invoice_negative_total_not_mapped'] += len(invoices) - len(positive)
    return positive, existing.keys('invoices', positive, 'invoices', lambda r: slugify(r['number']))


def match_lines(line_idx, lines, entries):
    """Attribute a project's billed entries to its Service lines when there
    are several: group the entries by task, by person or by both, and accept
    the first grouping whose group totals equal the lines' quantities one to
    one, comparing raw hours exactly, then minutes with the quantity in
    minutes. rounded_hours is never used. Returns {line index: [entry ids]}
    or None. entries are (id, task id, user id, raw hours, minutes)."""
    measures = (lambda q: q, 3), (lambda q: (q * 60).to_integral_value(rounding=ROUND_HALF_UP), 4)
    for keyf in (lambda e: e[1], lambda e: e[2], lambda e: (e[1], e[2])):
        for to_measure, i_measure in measures:
            groups = collections.defaultdict(list)
            for e in entries:
                groups[keyf(e)].append(e)
            if len(groups) != len(line_idx):
                continue
            free = {k: sum(Decimal(e[i_measure]) for e in g) for k, g in groups.items()}
            got = {}
            for i in line_idx:
                q = to_measure(Decimal(str(lines[i].get('quantity', 0))))
                k = next((k for k, v in sorted(free.items(), key=lambda kv: str(kv[0])) if v == q), None)
                if k is None:
                    break
                got[i] = sorted(e[0] for e in groups[k])
                del free[k]
            else:
                return got
    return None


def map_invoices(positive, inv_key, mirror, client_key, project_key, entries_by_invoice):
    """Harvest invoices as ledger invoice records."""
    out, pdfs = [], []
    for r in sorted(positive, key=lambda r: r['id']):
        lines = []
        service_lines_by_project = collections.defaultdict(list)
        for li in r.get('line_items', []):
            line = drop_none({
                'description': li.get('description') or li.get('kind') or 'Line',
                'quantity': float(li['quantity']) if li.get('quantity') is not None else None,
                'unit': 'hour' if li.get('kind') == 'Service' else 'each',
                'unit_amount': cents(li['unit_price'], 'line_unit_price_not_whole_cents'),
                'amount': cents(li['amount'], 'line_amount_not_whole_cents'),
                'project': project_key.get(li.get('project_id')),
                'x_harvest_kind': li.get('kind'),
            })
            if li.get('kind') == 'Service' and li.get('project_id'):
                service_lines_by_project[li['project_id']].append(len(lines))
            lines.append(line)
        disc = cents(r.get('discount_amount', 0), 'discount_not_whole_cents')
        if disc:
            lines.append({'description': 'Discount', 'amount': -disc, 'x_harvest_kind': 'Discount'})
            ISSUES['invoice_discount_as_line'] += 1
        # Attach billed time entries to the one Service line for their project.
        unattributed = []
        for pid, es in sorted(entries_by_invoice.get(r['id'], {}).items(), key=lambda kv: str(kv[0])):
            idx = service_lines_by_project.get(pid, [])
            if len(idx) == 1:
                lines[idx[0]]['time_entries'] = sorted(e[0] for e in es)
                ISSUES['invoice_entries_attributed_one_line_per_project'] += len(es)
                continue
            got = match_lines(idx, lines, es) if idx else None
            if got:
                for i, eids in got.items():
                    lines[i]['time_entries'] = eids
                ISSUES['invoice_entries_attributed_by_matching_hours'] += len(es)
            else:
                unattributed.extend(e[0] for e in es)
                ISSUES['invoice_entries_not_attributable_to_a_line'] += len(es)
        if not lines:
            ISSUES['invoice_without_lines_not_mapped'] += 1
            continue
        subtotal = sum(l['amount'] for l in lines)
        tax = cents(r.get('tax_amount', 0), 'tax_not_whole_cents') + cents(r.get('tax2_amount', 0), 'tax_not_whole_cents')
        total = cents(r['amount'], 'total_not_whole_cents')
        if subtotal + tax != total:
            ISSUES['invoice_total_ne_subtotal_plus_tax'] += 1
        rec = drop_none({
            'id': inv_key[r['id']],
            'number': r['number'],
            'customer': client_key.get(r['client_id']),
            # A Harvest draft was never issued; every other state was.
            'status': 'draft' if r.get('state') == 'draft' else 'sent',
            'issued_on': r['issue_date'],
            'due_on': r['due_date'],
            'sent_on': r['sent_at'][:10] if r.get('sent_at') else None,
            'period': ({'start': r['period_start'], 'end': r['period_end']}
                       if r.get('period_start') and r.get('period_end') else None),
            'currency': r['currency'],
            'lines': lines,
            'subtotal': subtotal,
            'tax': tax,
            'total': total,
            'notes': r.get('notes'),
            'origin': origin('invoices', r['id']),
            'x_harvest': drop_none({
                'state': r.get('state'),
                'paid_on': r.get('paid_date'),
                'subject': r.get('subject'),
                'purchase_order': r.get('purchase_order'),
                'payment_term': r.get('payment_term'),
                'retainer_id': r.get('retainer_id'),
                'estimate_id': r.get('estimate_id'),
                'unattributed_time_entries': sorted(unattributed) or None,
                'created_at': r.get('created_at'),
                'updated_at': r.get('updated_at'),
            }),
        })
        if not rec.get('customer'):
            ISSUES['invoice_customer_missing'] += 1
        out.append(rec)
        pdf = f"invoices/{r['issue_date'][:4]}/{r['id']}/invoice.pdf"
        if mirror.has(pdf):
            pdfs.append((f"{rec['customer']}/{rec['id']}", pdf))
    return out, pdfs


def main(repo, out, branch=None, negative_hours='carry', existing_repo=None, existing_ledger=None):
    issues = ISSUES
    validation = validate_mirror(repo, branch)
    try:
        mirror = Mirror(repo, branch or 'HEAD')
    except MirrorError as err:
        sys.exit(f'error: {err}')
    ex = Existing(existing_repo, ('people', 'clients', 'projects', 'tasks', 'rates', 'time-entries'))
    exl = Existing(existing_ledger, ('customers', 'invoices'))

    users = mirror.sheet('users')
    clients = mirror.sheet('clients')
    projects = mirror.sheet('projects')
    tasks = mirror.sheet('tasks')
    entries = mirror.sheet('time-entries')
    invoices = mirror.sheet('invoices')

    person_key = ex.keys('people', users, 'users',
                         lambda u: u.get('slug') or slugify(f"{u.get('first_name', '')} {u.get('last_name', '')}"))
    client_key = ex.keys('clients', clients, 'clients', lambda r: slugify(r['name']))
    project_key = ex.keys('projects', projects, 'projects', lambda r: slugify(r['name']))
    task_key = ex.keys('tasks', tasks, 'tasks', lambda r: slugify(r['name']))
    entry_key = ex.keys('time-entries', entries, 'time_entries', lambda e: f"{SYSTEM}-{e['id']}")
    positive_invoices, inv_key = invoice_keys(invoices, exl)

    people = []
    for u in users:
        tz = RAILS_TO_IANA.get(u.get('timezone'))
        if u.get('timezone') and not tz:
            issues['person_timezone_unmapped'] += 1
        people.append(drop_none({
            'id': person_key[u['id']],
            'name': f"{u.get('first_name', '')} {u.get('last_name', '')}".strip() or person_key[u['id']],
            'email': u.get('email'),
            'timezone': tz,
            'active': u.get('is_active'),
            'origin': origin('users', u['id']),
            'x_harvest': drop_none({
                'is_contractor': u.get('is_contractor'),
                'weekly_capacity_seconds': u.get('weekly_capacity'),
                'timezone': u.get('timezone') if not tz else None,
                'created_at': u.get('created_at'),
                'updated_at': u.get('updated_at'),
            }),
        }))

    out_clients = [drop_none({
        'id': client_key[r['id']],
        'name': r['name'],
        'active': r.get('is_active'),
        'origin': origin('clients', r['id']),
        'x_harvest': drop_none({
            'currency': r.get('currency'),
            'address': r.get('address'),
            'created_at': r.get('created_at'),
            'updated_at': r.get('updated_at'),
        }),
    }) for r in clients]

    project_client = {}
    out_projects = []
    for r in projects:
        project_client[r['id']] = r.get('client_id')
        if r.get('client_id') is not None and r['client_id'] not in client_key:
            issues['project_client_missing'] += 1
        out_projects.append(drop_none({
            'id': project_key[r['id']],
            'name': r['name'],
            'client': client_key.get(r.get('client_id')),
            'code': r.get('code'),
            'billable': r.get('is_billable'),
            'starts_on': r.get('starts_on'),
            'ends_on': r.get('ends_on'),
            'active': r.get('is_active'),
            'origin': origin('projects', r['id']),
            'x_harvest': drop_none({
                'notes': r.get('notes'),
                'bill_by': r.get('bill_by'),
                'is_fixed_fee': r.get('is_fixed_fee'),
                'created_at': r.get('created_at'),
                'updated_at': r.get('updated_at'),
            }),
        }))

    out_tasks = [drop_none({
        'id': task_key[r['id']],
        'name': r['name'],
        'billable': r.get('billable_by_default'),
        'active': r.get('is_active'),
        'origin': origin('tasks', r['id']),
        'x_harvest': drop_none({
            'is_default': r.get('is_default'),
            'created_at': r.get('created_at'),
            'updated_at': r.get('updated_at'),
        }),
    }) for r in tasks]

    out_entries = []
    mapped = []          # the Harvest entries that were carried
    skipped = collections.Counter()
    skipped_x60 = collections.defaultdict(Decimal)
    refused_negative = []
    drift_net = drift_abs = Decimal(0)
    entries_by_invoice = collections.defaultdict(lambda: collections.defaultdict(list))

    def skip(reason, e):
        skipped[reason] += 1
        skipped_x60[reason] += Decimal(str(e['hours'])) * 60

    for e in sorted(entries, key=lambda e: e['id']):
        hours = Decimal(str(e['hours']))
        # Only finished time is a time entry: an open timer's hours are still growing.
        if e.get('is_running'):
            skip('timer_running', e)
            continue
        if hours == 0:
            skip('zero_hours', e)
            continue
        if hours < 0 and negative_hours == 'refuse':
            skip('negative_hours_refused', e)
            refused_negative.append(e['id'])
            continue
        if e['user_id'] not in person_key:
            skip('person_missing', e)
            continue
        if e.get('project_id') not in project_key:
            skip('project_missing', e)
            continue
        minutes, exact = hours_to_minutes(hours)
        if minutes == 0:
            skip('rounds_to_zero_minutes', e)
            continue
        if minutes != exact:
            issues['hours_not_whole_minutes'] += 1
            drift_net += minutes - exact
            drift_abs += abs(minutes - exact)
        if hours < 0:
            issues['negative_hours_carried_as_negative_minutes'] += 1
        if hours > 24:
            issues['over_24_hours'] += 1
        if e.get('task_id') not in task_key:
            issues['entry_task_missing'] += 1
        if e.get('client_id') != project_client.get(e.get('project_id')):
            issues['entry_client_differs_from_project_client'] += 1
        if e.get('is_billed') and not e.get('invoice_id'):
            issues['billed_without_invoice'] += 1
        if e.get('is_locked') and not (e.get('approval_status') == 'approved' or e.get('is_billed')):
            issues['locked_for_other_reasons'] += 1
        ext_ref = drop_none({
            'service': e.get('external_reference_service'),
            'id': e.get('external_reference_id'),
            'group_id': e.get('external_reference_group_id'),
            'account_id': e.get('external_reference_account_id'),
            'permalink': e.get('external_reference_permalink'),
        })
        if ext_ref:
            issues['external_reference_kept'] += 1
        eid = entry_key[e['id']]
        if e.get('invoice_id'):
            entries_by_invoice[e['invoice_id']][e.get('project_id')].append(
                (eid, e.get('task_id'), e.get('user_id'), hours, minutes))
        mapped.append(e)
        out_entries.append(drop_none({
            'id': eid,
            'person': person_key[e['user_id']],
            'date': e['spent_date'],
            'minutes': minutes,
            'project': project_key[e['project_id']],
            'task': task_key.get(e.get('task_id')),
            'notes': e.get('notes'),
            'billable': e.get('billable'),
            # billed with no invoice: billed outside any invoice record (marked billed by hand).
            'billed': e.get('is_billed'),
            # The ledger invoice's id when the invoice maps; otherwise a reference to Harvest's.
            'invoice': (inv_key.get(e['invoice_id']) or origin('invoices', e['invoice_id'])) if e.get('invoice_id') else None,
            'origin': origin('time_entries', e['id']),
            'x_harvest': drop_none({
                'approval_status': e.get('approval_status'),
                'is_locked': e.get('is_locked'),
                'locked_reason': e.get('locked_reason'),
                'started_time': e.get('started_time'),
                'ended_time': e.get('ended_time'),
                'external_reference': ext_ref,
                'created_at': e.get('created_at'),
                'updated_at': e.get('updated_at'),
            }),
        }))

    # Rates come only from the rates Harvest stamped on carried entries; an
    # entry without a stamp contributes none.
    rates = derive_rates(mapped, projects, person_key, project_key, task_key, ex)

    # How well the derived rates reproduce Harvest's own stamp on each entry.
    idx = Rates(rates)
    by_id = {e['id']: e for e in entries}
    for oe in out_entries:
        he = by_id[int(oe['origin'].rsplit('/', 1)[1])]
        if not oe.get('billable'):
            continue
        r = idx.resolve(oe)
        if 'billable_rate' not in he:
            # No stamp: the mapping made no rate for it. Count whether the Rate
            # contract would still price it from another entry's stamp.
            issues['rate_check_unstamped_billable_priced_by_resolution' if r
                   else 'rate_check_unstamped_billable_left_unpriced'] += 1
            continue
        want = int((Decimal(str(he['billable_rate'])) * 100).to_integral_value(rounding=ROUND_HALF_UP))
        if r is None:
            issues['rate_check_no_rate_resolved'] += 1
        elif r['amount'] == want:
            issues['rate_check_matches_snapshot'] += 1
        else:
            issues['rate_check_differs_from_snapshot'] += 1
    issues['rate_conflicts_same_scope_same_start'] += idx.conflicts

    customers = [drop_none({'id': client_key[r['id']], 'name': r['name'], 'origin': origin('clients', r['id'])})
                 for r in clients]
    out_invoices, pdfs = map_invoices(positive_invoices, inv_key, mirror, client_key, project_key, entries_by_invoice)
    issues['invoice_pdf_available'] += len(pdfs)

    sheets = [('people', people), ('clients', out_clients), ('projects', out_projects),
              ('tasks', out_tasks), ('rates', rates), ('time-entries', out_entries),
              ('customers', customers), ('invoices', out_invoices)]
    os.makedirs(out, exist_ok=True)
    counts = {}
    for sheet, rows in sheets:
        rows = sorted(rows, key=lambda r: r['id'])
        with open(os.path.join(out, f'{sheet}.jsonl'), 'w', encoding='utf-8') as fh:
            for r in rows:
                fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + '\n')
        counts[sheet] = len(rows)
    with open(os.path.join(out, 'invoice-pdfs.tsv'), 'w') as fh:
        for rec_path, pdf in sorted(pdfs):
            fh.write(f'{rec_path}\t{pdf}\n')

    by_year = collections.defaultdict(lambda: {'entries': 0, 'hours': Decimal(0)})
    for e in entries:
        y = by_year[e['spent_date'][:4]]
        y['entries'] += 1
        y['hours'] += Decimal(str(e['hours']))
    mapped_by_year = collections.defaultdict(lambda: {'entries': 0, 'minutes': 0, 'hours_x60': Decimal(0)})
    minutes_of = {oe['origin']: oe['minutes'] for oe in out_entries}
    for e in mapped:
        y = mapped_by_year[e['spent_date'][:4]]
        y['entries'] += 1
        y['minutes'] += minutes_of[origin('time_entries', e['id'])]
        y['hours_x60'] += Decimal(str(e['hours'])) * 60
    all_x60 = sum((Decimal(str(e['hours'])) * 60 for e in entries), Decimal(0))
    mapped_x60 = sum((v['hours_x60'] for v in mapped_by_year.values()), Decimal(0))
    mapped_minutes = sum(oe['minutes'] for oe in out_entries)
    dropped_money = collections.Counter(k for e in entries for k in e if k in ENTRY_MONEY_FIELDS)
    report = {
        'mirror': {'commit': mirror.commit, 'validation': validation},
        'input': {'users': len(users), 'clients': len(clients), 'projects': len(projects),
                  'tasks': len(tasks), 'time_entries': len(entries), 'invoices': len(invoices)},
        'output': counts,
        'time_entries': {
            'in_mirror': len(entries),
            'mapped': len(out_entries),
            'skipped': dict(sorted(skipped.items())),
            'negative_hours': negative_hours,
            'refused_negative_hours_ids': sorted(refused_negative) if negative_hours == 'refuse' else None,
            'mirror_hours_x60_all': str(all_x60),
            'mirror_hours_x60_mapped': str(mapped_x60),
            'mapped_minutes': mapped_minutes,
            'rounding_drift_net_minutes': str(drift_net),
            'rounding_drift_abs_minutes': str(drift_abs),
            'skipped_hours_x60': {k: str(v) for k, v in sorted(skipped_x60.items())},
        },
        'issues': dict(sorted(issues.items())),
        'money_fields_on_entries_not_copied': dict(sorted(dropped_money.items())),
        'input_by_year': {y: {'entries': v['entries'], 'hours': str(v['hours'])}
                          for y, v in sorted(by_year.items())},
        'mapped_by_year': {y: {'entries': v['entries'], 'minutes': v['minutes'], 'hours_x60': str(v['hours_x60'])}
                           for y, v in sorted(mapped_by_year.items())},
    }
    if report['time_entries']['refused_negative_hours_ids'] is None:
        del report['time_entries']['refused_negative_hours_ids']
    with open(os.path.join(out, 'report.json'), 'w') as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write('\n')
    summary = {k: report[k] for k in ('input', 'output', 'issues')}
    summary['time_entries'] = {k: v for k, v in report['time_entries'].items() if k != 'refused_negative_hours_ids'}
    json.dump(summary, sys.stdout, indent=2, sort_keys=True)
    print()
    if refused_negative:
        print(f'refused {len(refused_negative)} negative-hour entries (--negative-hours refuse); '
              'their Harvest ids are in report.json', file=sys.stderr)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('mirror', help='a Harvest mirror: a gitsheets repository')
    ap.add_argument('out')
    ap.add_argument('--branch', help='the mirror branch to read (default: HEAD)')
    ap.add_argument('--negative-hours', choices=('carry', 'refuse'), default='carry',
                    help='carry negative hours as negative minutes (default), or refuse those entries and list their ids')
    ap.add_argument('--existing', help='a timesheet repository to re-import into')
    ap.add_argument('--existing-ledger', help='a ledger repository to re-import into')
    a = ap.parse_args()
    main(a.mirror, a.out, a.branch, a.negative_hours, a.existing, a.existing_ledger)

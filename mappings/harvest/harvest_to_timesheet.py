#!/usr/bin/env python3
"""Map a Harvest mirror into Timesheet, Invoice and Payment contract records.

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
    invoice-payments/<invoice_id>/<id>.toml
    user-cost-rates/<user_slug>/<id>.toml
    company/<account_id>.toml            (the account's currency, for cost rates)
    project-task-assignments/<project_id>/<id>.toml
    project-user-assignments/<project_id>/<id>.toml
    export-runs/<run_id>.toml            (the date of the latest export run)

Sheet roots come from the mirror's .gitsheets/<sheet>.toml. Before reading
anything it runs validate-mirror.sh on the same branch, and refuses to map a
mirror that does not validate against harvestapp.com/harvest/*/v1.

Output, in <out-dir>: one JSON Lines file per sheet,

    timesheet:  people, clients, projects, tasks, rates, time-entries
    ledger:     customers, invoices, payments

plus invoice-pdfs.tsv (record path, PDF path in the mirror) and report.json
with counts. Load them with load.sh.

Time: minutes = Harvest's raw hours x 60, rounded half up (away from zero for
negative hours). rounded_hours is never read. Running timers, zero-hour
entries and entries that round to zero minutes are skipped and counted.
Negative hours are carried as negative minutes, or with
--negative-hours refuse, left out and listed by Harvest id in report.json.

Payments map onto the ledger invoice their invoice became, in its currency;
a payment whose invoice did not map is counted and left out. Cost rates keep
Harvest's dated history, as the cost_rates list on each person, in the
company record's currency.

Rates: nothing is derived from stamps. Harvest assigns billable rates by
person, task or project, any of which changes over time, so the rate it
stamped on each entry does not determine one rule set. The stamp of a billed
entry is copied, unchanged, into the billing extension's billed_rate; a stamp
on time not yet billed is not carried. The rates Harvest is configured with
today (project, task assignment or user assignment, by the project's bill_by)
are copied as they stand into Rate records, on active projects only, with no
starts_on (since always): a starting price list for time not yet billed. On
re-import a changed rate starts on the date of the mirror's latest export run. Each project's bill_by, fixed fee and budget become its
billing table; budgets that do not fit stay in x_harvest. report.json counts what the rate rules
(tools/rates.py) give every mapped entry: the billed rate's source, the
billable lookup for unbilled time, and the cost rate.

build() does all of it in memory and returns the records and the report, so a
check on a real mirror can run without writing a record anywhere; main()
writes them.

Re-import: with --existing <timesheet-repo> (and --existing-ledger
<ledger-repo>), every record whose origin is already in that repository keeps
the id it has there, so a rename in Harvest changes the record's fields, never
its id or path. New records get keys that do not collide with any record there,
imported or not. This script only maps: sync/run.py import (or reconcile) is
what brings the records into a workspace without losing edits made there, and
it passes --previous, the mirror commit last imported.

The mapping is deterministic: the same mirror commit (and the same existing
repositories) give byte-identical output. Records are read in sorted path
order and nothing depends on the clock, the host or the time zone.

Usage: python3 -I harvest_to_timesheet.py <mirror-repo> <out-dir> [--branch <name>]
           [--negative-hours carry|refuse]
           [--existing <timesheet-repo>] [--existing-ledger <ledger-repo>]
           [--previous <commit>] [--unsettled <file>]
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
import unicodedata
from decimal import Decimal, ROUND_HALF_UP

HERE = os.path.dirname(os.path.abspath(__file__))
VALIDATE = os.path.join(HERE, 'validate-mirror.sh')
sys.path.insert(0, os.path.join(HERE, '..', '..', 'tools'))
from draft_invoices import read_records  # noqa: E402
from rates import AMBIGUOUS, ONE, CostRates, Rates  # noqa: E402
from check_rates import tally  # noqa: E402
sys.path.insert(0, os.path.join(HERE, '..', '..', 'sync'))
from synclib import Tree, rev  # noqa: E402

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

# Fields on a time entry that carry money or budgets and never reach a time
# entry. Cost rates come from the user-cost-rates sheet (cost_rate is only
# checked against them). billable_rate is not listed: on a billed entry it is
# copied into billed_rate.
ENTRY_MONEY_FIELDS = {
    'cost_rate', 'task_assignment_hourly_rate', 'user_assignment_hourly_rate',
    'task_assignment_budget', 'user_assignment_budget', 'budgeted',
}

ISSUES = collections.Counter()
# The consumed mirror records the mapping leaves out, each with its reason
# (skipped.jsonl): a sync module's claimed-exactly-once check reads them.
SKIPPED = []
# Changes a re-import may not make on its own, because the workspace changed the
# same thing (conflicts.jsonl, written with --previous).
CONFLICTS = []


def skipped(kind, hid, reason):
    SKIPPED.append({'ref': origin(kind, hid), 'reason': reason})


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


class Mirror(Tree):
    """A Harvest mirror read at one commit, from git objects: the working tree
    is never read and nothing is written. sheet(name) gives all records of a
    sheet in sorted path order, [] when the mirror lacks it (the shared
    library's Tree)."""

    def __init__(self, repo, ref='HEAD'):
        commit = rev(repo, ref) if os.path.isdir(repo) else None
        if not commit:
            raise MirrorError(f'not a commit in the mirror: {ref}')
        super().__init__(repo, commit)
        self.commit = commit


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
        self.ids = {s: set() for s in sheets}   # every id in use, whoever made the record
        if not repo:
            return
        for s in sheets:
            for r in read_records(repo, s):
                self.ids[s].add(r['id'])
                if 'origin' in r:
                    self.by_origin[s][r['origin']] = r['id']

    def keys(self, sheet, records, kind, derive):
        """Map Harvest id -> key. Existing records keep their id; the rest get
        derive(record), or derive(record)-<harvest id> when that is taken.
        Records are handled in Harvest id order, so with no existing
        repository the lowest id keeps the plain slug."""
        known = self.by_origin[sheet]
        keys = {}
        taken = set(self.ids[sheet])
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


def is_credit(r):
    """Harvest has no credit-note type: a credit note is an invoice whose
    total is negative."""
    return Decimal(str(r['amount'])) < 0


def invoice_keys(invoices, existing):
    """Keys for every invoice, credit notes included, from the invoice number."""
    return existing.keys('invoices', invoices, 'invoices', lambda r: slugify(r['number']))


def map_invoices(invoices, inv_key, mirror, client_key, project_key):
    """Harvest invoices as ledger invoice records. Harvest records which
    invoice billed a time entry, never which line, so no line names time
    entries: each entry names its invoice instead. A negative total is a
    credit note (kind = credit); Harvest records no invoice it offsets, so
    credits is never set (retainer_id, when present, names a retainer, not an
    invoice, and is kept in x_harvest)."""
    out, pdfs = [], []
    for r in sorted(invoices, key=lambda r: r['id']):
        lines = []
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
            lines.append(line)
        disc = cents(r.get('discount_amount', 0), 'discount_not_whole_cents')
        if disc:
            lines.append({'description': 'Discount', 'amount': -disc, 'x_harvest_kind': 'Discount'})
            ISSUES['invoice_discount_as_line'] += 1
        if not lines:
            ISSUES['invoice_without_lines_not_mapped'] += 1
            continue
        subtotal = sum(l['amount'] for l in lines)
        tax = cents(r.get('tax_amount', 0), 'tax_not_whole_cents') + cents(r.get('tax2_amount', 0), 'tax_not_whole_cents')
        total = cents(r['amount'], 'total_not_whole_cents')
        if subtotal + tax != total:
            ISSUES['invoice_total_ne_subtotal_plus_tax'] += 1
        credit = is_credit(r)
        if credit:
            ISSUES['invoice_credit_notes_mapped'] += 1
        rec = drop_none({
            'id': inv_key[r['id']],
            'kind': 'credit' if credit else None,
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


def map_payments(payments, invoices, inv_key, mapped_invoice, existing):
    """Harvest invoice payments as ledger payment records, on the ledger
    invoice their invoice became and in its currency. A payment whose invoice
    did not map (no lines) or is not in the mirror is counted and left out."""
    by_id = {r['id']: r for r in invoices}
    known = existing.by_origin['payments']
    out = []
    for p in sorted(payments, key=lambda p: p['id']):
        inv = by_id.get(p['invoice_id'])
        if inv is None:
            ISSUES['payment_invoice_missing'] += 1
            skipped('invoices', f"{p['invoice_id']}/payments/{p['id']}", 'payment_invoice_missing')
            continue
        if p['invoice_id'] not in mapped_invoice:
            ISSUES['payment_invoice_not_mapped'] += 1
            skipped('invoices', f"{p['invoice_id']}/payments/{p['id']}", 'payment_invoice_not_mapped')
            continue
        org = origin('invoices', f"{p['invoice_id']}/payments/{p['id']}")
        amount = cents(p['amount'], 'payment_amount_not_whole_cents')
        if amount == 0:
            ISSUES['payment_zero_amount'] += 1
        elif amount < 0:
            ISSUES['payment_negative_amount'] += 1
        out.append(drop_none({
            'id': known.get(org) or f"{SYSTEM}-{p['id']}",
            'invoice': inv_key[p['invoice_id']],
            'amount': amount,
            'currency': inv['currency'],
            'paid_on': p['paid_date'],
            'recorded_at': p['created_at'],
            'method': p.get('payment_gateway_name'),
            'reference': p.get('transaction_id'),
            'notes': p.get('notes'),
            'origin': org,
            'x_harvest': drop_none({
                'paid_at': p.get('paid_at'),
                'recorded_by': p.get('recorded_by'),
                'recorded_by_email': p.get('recorded_by_email'),
                'payment_gateway_id': p.get('payment_gateway_id'),
                'updated_at': p.get('updated_at'),
            }),
        }))
    return out


def map_cost_rates(cost_rates, person_key, currency):
    """Harvest user cost rates as each person's cost_rates list (person id ->
    items, in Harvest id order), keeping Harvest's dated history: start_date
    and end_date become starts_on and ends_on. Harvest's cost rates carry no
    currency; they are in the account's (company) currency, and without one
    none is mapped."""
    out = collections.defaultdict(list)
    for r in sorted(cost_rates, key=lambda r: r['id']):
        if not currency:
            ISSUES['cost_rate_without_account_currency'] += 1
            skipped('users', f"{r['user_id']}/cost_rates/{r['id']}", 'cost_rate_without_account_currency')
            continue
        if r['user_id'] not in person_key:
            ISSUES['cost_rate_person_missing'] += 1
            skipped('users', f"{r['user_id']}/cost_rates/{r['id']}", 'cost_rate_person_missing')
            continue
        out[person_key[r['user_id']]].append(drop_none({
            'amount': cents(r['amount'], 'cost_rate_not_whole_cents'),
            'currency': currency,
            'starts_on': r.get('start_date'),
            'ends_on': r.get('end_date'),
            'origin': origin('users', f"{r['user_id']}/cost_rates/{r['id']}"),
            'x_harvest': drop_none({'created_at': r.get('created_at'), 'updated_at': r.get('updated_at')}),
        }))
    return out


def billed_rate(e, client_currency):
    """The rate Harvest stamped on a billed entry, copied unchanged into the
    billing extension's billed_rate (amount in cents, the entry's client
    currency, else its client's). None for an entry that is not billed or has
    no stamp; each case is counted."""
    stamped = 'billable_rate' in e
    if not e.get('is_billed'):
        if stamped:
            ISSUES['stamped_rate_on_unbilled_entry_not_carried'] += 1
        return None
    if not stamped:
        ISSUES['billed_entry_without_stamped_rate'] += 1
        return None
    cur = e.get('client_currency') or client_currency.get(e.get('client_id'))
    if not cur:
        ISSUES['stamped_rate_without_currency'] += 1
        return None
    ISSUES['billed_rate_carried'] += 1
    return {'amount': cents(e['billable_rate'], 'stamped_rate_not_whole_cents'), 'currency': cur}


def project_billing(r, currency):
    """A Harvest project's billing table, or None. is_fixed_fee gives
    fixed_fee (fee in the company's currency); otherwise bill_by Project,
    Tasks or People give hourly and none gives none. budget_by project and
    project_cost become a budget of minutes or money; the rest do not fit
    and stay in x_harvest. hourly and fixed_fee need billable = true: a
    project that contradicts that gets no table, counted."""
    if r.get('is_fixed_fee'):
        method = 'fixed_fee'
    elif r.get('bill_by') in ('Project', 'Tasks', 'People'):
        method = 'hourly'
    else:
        method = 'none'
    ISSUES[f'project_billing_{method}'] += 1
    if method != 'none' and r.get('is_billable') is not True:
        ISSUES['project_billing_contradicts_billable_left_out'] += 1
        return None
    b = {'method': method}
    if method == 'fixed_fee':
        if r.get('fee') is not None and currency:
            b['fee'] = {'amount': cents(r['fee'], 'fee_not_whole_cents'), 'currency': currency}
            ISSUES['project_fixed_fee_with_fee'] += 1
        else:
            ISSUES['project_fixed_fee_without_fee'] += 1
    period = 'month' if r.get('budget_is_monthly') else 'project'
    by = r.get('budget_by')
    if by == 'project':
        if r.get('budget') is not None:
            minutes, exact = hours_to_minutes(Decimal(str(r['budget'])))
            if minutes != exact:
                ISSUES['budget_hours_not_whole_minutes'] += 1
            b['budget'] = {'minutes': minutes, 'period': period}
            ISSUES[f'project_budget_minutes_{period}'] += 1
        else:
            ISSUES['project_budget_value_missing'] += 1
    elif by == 'project_cost':
        if r.get('cost_budget') is not None and currency:
            b['budget'] = {'amount': cents(r['cost_budget'], 'budget_not_whole_cents'), 'currency': currency,
                           'period': period}
            ISSUES[f'project_budget_amount_{period}'] += 1
        else:
            ISSUES['project_budget_value_missing'] += 1
    elif by in ('person', 'task', 'task_fees'):
        ISSUES[f'project_budget_by_{by}_kept_in_x_harvest'] += 1
    return b


def starting_rates(projects, task_assignments, user_assignments, users, project_key, task_key, person_key,
                   client_currency, run_date, existing_rates, previous=None, unsettled=(), conflicts=None):
    """Harvest's current rates on active projects, copied as they stand into
    Rate records with no starts_on (since always, as Harvest would price
    unbilled time today): the project's hourly_rate
    (bill_by Project), each task assignment's (Tasks), each user assignment's,
    or the user's default_hourly_rate when the assignment has
    use_default_rates (People). Nothing is derived from stamps. With
    existing_rates (re-import), a vendor record whose latest existing rate
    has the same amount gets no new record, and a changed one gets a new
    record starting on the export run's date.

    previous ({origin: amount}, what Harvest was configured with at the last
    import) tells a change in Harvest from one made in the workspace: a rate
    Harvest did not change gets no new record, whatever the workspace holds,
    and one changed on both sides goes to conflicts, not to the records. A
    rate in unsettled is such a conflict still open."""
    latest = {}
    for r in existing_rates:
        base, _, day = r.get('origin', '').partition('@')
        if base.startswith(f'{SYSTEM}:projects/') and (base not in latest or day > latest[base][0]):
            latest[base] = (day, r['amount'])
    default_rate = {u['id']: u.get('default_hourly_rate') for u in users}
    tas = collections.defaultdict(list)
    for a in task_assignments:
        tas[a['project_id']].append(a)
    uas = collections.defaultdict(list)
    for a in user_assignments:
        uas[a['project_id']].append(a)
    out = []

    def add(p, src, value, task=None, person=None, tag='', notes=None):
        scope = 'project' + ('_task' if task else '') + ('_person' if person else '')
        if value is None:
            ISSUES[f'starting_rate_without_value_{scope}'] += 1
            return
        cur = client_currency.get(p.get('client_id'))
        if not cur:
            ISSUES['starting_rate_without_currency'] += 1
            return
        amount = cents(value, 'starting_rate_not_whole_cents')
        base = f'{SYSTEM}:{src}'
        rid, org, starts = f"harvest-p{p['id']}{tag}", base, None
        both = base in unsettled
        if previous is not None and base in previous and not both and \
                not (base in latest and latest[base][1] == amount):
            if previous[base] == amount:
                ISSUES['starting_rate_unchanged_in_harvest_differs_here'] += 1
                return
            # Harvest's rate changed; so did ours, or it was removed.
            both = base not in latest or latest[base][1] != previous[base]
        if base in latest:
            if latest[base][1] == amount:
                ISSUES['starting_rate_unchanged_kept_existing'] += 1
                return
            # A rate changed since the last import takes over from the export run's date.
            if not run_date:
                ISSUES['starting_rate_changed_without_export_run'] += 1
                return
            rid, org, starts = f"{rid}-{run_date.replace('-', '')}", f'{base}@{run_date}', run_date
            ISSUES['starting_rate_changed_dated_by_export_run'] += 1
        rec = drop_none({
            'id': rid,
            'amount': amount,
            'currency': cur,
            'project': project_key[p['id']],
            'task': task,
            'person': person,
            'starts_on': starts,
            'notes': notes,
            'origin': org,
        })
        if both:
            ISSUES['starting_rate_changed_on_both_sides'] += 1
            conflicts.append({'sheet': 'rates', 'ref': base, 'fields': ['amount'], 'record': rec,
                              'reason': 'the rate changed here and in the source'})
            return
        ISSUES[f'starting_rate_{scope}'] += 1
        out.append(rec)

    for p in sorted(projects, key=lambda p: p['id']):
        if p.get('bill_by') not in ('Project', 'Tasks', 'People'):
            continue
        if not p.get('is_active'):
            ISSUES['starting_rates_skipped_archived_project'] += 1
            continue
        if p['bill_by'] == 'Project':
            add(p, f"projects/{p['id']}", p.get('hourly_rate'))
        elif p['bill_by'] == 'Tasks':
            for a in sorted(tas[p['id']], key=lambda a: a['id']):
                if a['task_id'] not in task_key:
                    ISSUES['starting_rate_task_missing'] += 1
                    continue
                add(p, f"projects/{p['id']}/task_assignments/{a['id']}", a.get('hourly_rate'),
                    task=task_key[a['task_id']], tag=f"-t{a['task_id']}")
        else:
            for a in sorted(uas[p['id']], key=lambda a: a['id']):
                if a['user_id'] not in person_key:
                    ISSUES['starting_rate_person_missing'] += 1
                    continue
                default = a.get('use_default_rates') is True
                add(p, f"projects/{p['id']}/user_assignments/{a['id']}",
                    default_rate.get(a['user_id']) if default else a.get('hourly_rate'),
                    person=person_key[a['user_id']], tag=f"-u{a['user_id']}",
                    notes='The user\'s default rate: the assignment uses default rates.' if default else None)
    return out


def configured_rates(mirror):
    """{origin: amount} of the starting rates a mirror gives with nothing imported yet."""
    kept = ISSUES.copy()
    projects, tasks, users = (mirror.sheet(s) for s in ('projects', 'tasks', 'users'))
    rates = starting_rates(projects, mirror.sheet('project-task-assignments'), mirror.sheet('project-user-assignments'),
                           users, *({r['id']: str(r['id']) for r in rs} for rs in (projects, tasks, users)),
                           {r['id']: r.get('currency') for r in mirror.sheet('clients')}, None, [])
    ISSUES.clear()
    ISSUES.update(kept)
    return {r['origin']: r['amount'] for r in rates}


def build(mirror, negative_hours='carry', existing_repo=None, existing_ledger=None, validation=None, previous=None,
          unsettled=()):
    """Map a mirror in memory. Returns (sheets, pdfs, report): sheets is a list
    of (sheet name, records). previous is the mirror at the last import, or
    None. Nothing is written."""
    ISSUES.clear()
    SKIPPED.clear()
    CONFLICTS.clear()
    issues = ISSUES
    ex = Existing(existing_repo, ('people', 'clients', 'projects', 'tasks', 'time-entries'))
    exl = Existing(existing_ledger, ('customers', 'invoices', 'payments'))

    users = mirror.sheet('users')
    clients = mirror.sheet('clients')
    projects = mirror.sheet('projects')
    tasks = mirror.sheet('tasks')
    entries = mirror.sheet('time-entries')
    invoices = mirror.sheet('invoices')
    payments = mirror.sheet('invoice-payments')
    user_cost_rates = mirror.sheet('user-cost-rates')
    company = mirror.sheet('company')
    account_currency = company[0].get('currency') if company else None
    task_assignments = mirror.sheet('project-task-assignments')
    user_assignments = mirror.sheet('project-user-assignments')
    runs = mirror.sheet('export-runs')
    run_date = max((r['started_at'] for r in runs if r.get('started_at')), default='')[:10] or None

    person_key = ex.keys('people', users, 'users',
                         lambda u: u.get('slug') or slugify(f"{u.get('first_name', '')} {u.get('last_name', '')}"))
    client_key = ex.keys('clients', clients, 'clients', lambda r: slugify(r['name']))
    project_key = ex.keys('projects', projects, 'projects', lambda r: slugify(r['name']))
    task_key = ex.keys('tasks', tasks, 'tasks', lambda r: slugify(r['name']))
    entry_key = ex.keys('time-entries', entries, 'time_entries', lambda e: f"{SYSTEM}-{e['id']}")
    inv_key = invoice_keys(invoices, exl)
    # An invoice with no line items and no discount has no lines and does not map.
    mapped_invoice = {r['id'] for r in invoices
                      if r.get('line_items') or Decimal(str(r.get('discount_amount', 0))) != 0}
    for r in invoices:
        if r['id'] not in mapped_invoice:
            SKIPPED.append({'ref': origin('invoices', r['id']), 'reason': 'invoice_without_lines'})

    cost_rates_of = map_cost_rates(user_cost_rates, person_key, account_currency)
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
            'cost_rates': cost_rates_of.get(person_key[u['id']]) or None,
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

    client_currency = {r['id']: r.get('currency') for r in clients}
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
            'billing': project_billing(r, account_currency),
            'active': r.get('is_active'),
            'origin': origin('projects', r['id']),
            'x_harvest': drop_none({
                'notes': r.get('notes'),
                'bill_by': r.get('bill_by'),
                'is_fixed_fee': r.get('is_fixed_fee'),
                'budget_by': r.get('budget_by'),
                # Budgets the kit's budget does not fit, kept as Harvest recorded them.
                'budget': r.get('budget') if r.get('budget_by') in ('person', 'task', 'task_fees') else None,
                'cost_budget': r.get('cost_budget') if r.get('budget_by') in ('person', 'task', 'task_fees') else None,
                'cost_budget_include_expenses': (r.get('cost_budget_include_expenses')
                                                 if r.get('budget_by') == 'project_cost' else None),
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

    def skip(reason, e):
        skipped[reason] += 1
        SKIPPED.append({'ref': origin('time_entries', e['id']), 'reason': reason})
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
            # Billing extension: the ledger invoice's id when the invoice maps; otherwise a reference to Harvest's.
            'invoice': ((inv_key[e['invoice_id']] if e['invoice_id'] in mapped_invoice else origin('invoices', e['invoice_id']))
                        if e.get('invoice_id') else None),
            # Billing extension: the rate Harvest stamped, on billed time only.
            'billed_rate': billed_rate(e, client_currency),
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

    by_id = {e['id']: e for e in entries}

    rates = starting_rates(projects, task_assignments, user_assignments, users, project_key, task_key, person_key,
                           client_currency, run_date, read_records(existing_repo, 'rates') if existing_repo else [],
                           configured_rates(previous) if previous else None, unsettled, CONFLICTS)

    # Cost rates come from Harvest's dated cost-rate history. Each entry also
    # carries the cost rate Harvest stamped on it when it was saved: count how
    # often the history gives that stamp back.
    cidx = CostRates(people)
    for oe in out_entries:
        he = by_id[int(oe['origin'].rsplit('/', 1)[1])]
        outcome, r = cidx.lookup(oe['person'], oe['date'])
        if 'cost_rate' not in he:
            issues['cost_check_unstamped_' + ('has_cost_rate' if outcome == ONE else 'no_cost_rate')] += 1
        elif outcome == AMBIGUOUS:
            issues['cost_check_ambiguous'] += 1
        elif r is None:
            issues['cost_check_no_cost_rate_resolved'] += 1
        elif r['amount'] == int((Decimal(str(he['cost_rate'])) * 100).to_integral_value(rounding=ROUND_HALF_UP)):
            issues['cost_check_matches_snapshot'] += 1
        else:
            issues['cost_check_differs_from_snapshot'] += 1
    issues['cost_rate_conflicts_same_person_same_start'] += cidx.conflicts

    # One ledger customer per client, with the same key: the client names no
    # customer (faithful import). Harvest's address is one free-text field, so
    # it stays in x_harvest rather than being parsed into billing_address.
    customers = [drop_none({
        'id': client_key[r['id']],
        'name': r['name'],
        'active': r.get('is_active'),
        'currency': r.get('currency'),
        'origin': origin('clients', r['id']),
        'x_harvest': drop_none({'address': r.get('address')}),
    }) for r in clients]
    out_invoices, pdfs = map_invoices(invoices, inv_key, mirror, client_key, project_key)
    issues['invoice_pdf_available'] += len(pdfs)
    out_payments = map_payments(payments, invoices, inv_key, mapped_invoice, exl)
    lookup, _ambiguous = tally(out_entries, rates if not existing_repo else
                               rates + read_records(existing_repo, 'rates'), people, out_invoices)
    active_projects = {project_key[p['id']] for p in projects if p.get('is_active')}
    ridx = Rates(rates if not existing_repo else rates + read_records(existing_repo, 'rates'))
    active_lookup = collections.Counter(
        ridx.lookup(oe)[0] for oe in out_entries
        if oe.get('billable') and oe.get('billed') is not True and oe['project'] in active_projects)

    sheets = [('people', people), ('clients', out_clients), ('projects', out_projects),
              ('tasks', out_tasks), ('rates', rates), ('time-entries', out_entries), ('customers', customers), ('invoices', out_invoices),
              ('payments', out_payments)]
    sheets = [(sheet, sorted(rows, key=lambda r: r['id'])) for sheet, rows in sheets]
    counts = {sheet: len(rows) for sheet, rows in sheets}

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
                  'tasks': len(tasks), 'time_entries': len(entries), 'invoices': len(invoices),
                  'invoice_payments': len(payments), 'user_cost_rates': len(user_cost_rates)},
        'output': counts,
        'rate_lookup': {
            'entries': lookup['entries'],
            'billable_entries': sum(1 for oe in out_entries if oe.get('billable')),
            'billed_entries': lookup['billed_entries'],
            'billed_rate': {k: lookup['billed_' + k] for k in ('line', 'entry', 'unknown')},
            'unbilled_billable_entries': lookup['unbilled_billable_entries'],
            'billable_rate': {k: lookup['billable_' + k] for k in ('one', 'none', 'ambiguous')},
            'billable_rate_on_active_projects': {k: active_lookup[k] for k in ('one', 'none', 'ambiguous')},
            'starting_rates_from_export_run': run_date,
            'cost_rate': {k: lookup['cost_' + k] for k in ('one', 'none', 'ambiguous')},
            'people_with_cost_rates': sum(1 for p in people if p.get('cost_rates')),
            'cost_rate_items': sum(len(p.get('cost_rates', [])) for p in people),
        },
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
    return sheets, pdfs, report


def main(repo, out, branch=None, negative_hours='carry', existing_repo=None, existing_ledger=None, previous=None,
         unsettled=()):
    validation = validate_mirror(repo, branch)
    try:
        mirror = Mirror(repo, branch or 'HEAD')
        before = Mirror(repo, previous) if previous else None
    except MirrorError as err:
        sys.exit(f'error: {err}')
    sheets, pdfs, report = build(mirror, negative_hours, existing_repo, existing_ledger, validation, before,
                                 unsettled)
    refused_negative = report['time_entries'].get('refused_negative_hours_ids') or []
    os.makedirs(out, exist_ok=True)
    for sheet, rows in sheets:
        with open(os.path.join(out, f'{sheet}.jsonl'), 'w', encoding='utf-8') as fh:
            for r in rows:
                fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + '\n')
    with open(os.path.join(out, 'invoice-pdfs.tsv'), 'w') as fh:
        for rec_path, pdf in sorted(pdfs):
            fh.write(f'{rec_path}\t{pdf}\n')
    with open(os.path.join(out, 'report.json'), 'w') as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write('\n')
    with open(os.path.join(out, 'skipped.jsonl'), 'w', encoding='utf-8') as fh:
        for s in sorted(SKIPPED, key=lambda s: (s['ref'], s['reason'])):
            fh.write(json.dumps(s, sort_keys=True) + '\n')
    if previous:
        with open(os.path.join(out, 'conflicts.jsonl'), 'w', encoding='utf-8') as fh:
            for c in CONFLICTS:
                fh.write(json.dumps(c, sort_keys=True, ensure_ascii=False) + '\n')
    summary = {k: report[k] for k in ('input', 'output', 'issues', 'rate_lookup')}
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
    ap.add_argument('--previous', help='the mirror commit last imported into --existing')
    ap.add_argument('--unsettled', help='a file of rate origins, one per line, whose conflict is still open')
    a = ap.parse_args()
    unsettled = ()
    if a.unsettled:
        with open(a.unsettled) as fh:
            unsettled = set(fh.read().split())
    main(a.mirror, a.out, a.branch, a.negative_hours, a.existing, a.existing_ledger, a.previous, unsettled)

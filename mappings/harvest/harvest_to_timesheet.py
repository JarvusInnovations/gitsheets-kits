#!/usr/bin/env python3
"""Map a Harvest export into Timesheet v1 contract records.

Input: a directory laid out like a gitsheets export of the Harvest v2 API, one
TOML file per record:

    users/<slug>.toml
    clients/<id>.toml
    projects/<client_id>/<id>.toml
    tasks/<id>.toml
    time-entries/<user_slug>/<YYYY>/<MM>/<DD>/<id>.toml

Each file holds the Harvest API object flattened to top-level fields (for
example project_id, task_name, user_assignment_hourly_rate), as described in
mappings/harvest/README.md.

Output: one JSON Lines file per contract sheet (people, clients, projects,
tasks, time-entries) in the output directory, plus report.json with counts.
Load them into a gitsheets repository with load.sh.

The mapping is deterministic: the same export gives byte-identical output.
Records are read in sorted order, keys are derived only from the export, and
nothing depends on the clock, the host or the time zone.

Usage: python3 -I harvest_to_timesheet.py <export-dir> <out-dir>
Standard library only (Python 3.11+).
"""
import collections
import json
import os
import re
import sys
import tomllib
import unicodedata
from decimal import Decimal, ROUND_HALF_EVEN

SYSTEM = 'harvest'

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

APPROVAL_TO_STATUS = {'unsubmitted': 'open', 'submitted': 'submitted', 'approved': 'approved'}

# Harvest fields that carry money or budgets. Never copied: they stay in the
# export, reachable through each record's origin.
MONEY_FIELDS = {
    'billable_rate', 'cost_rate', 'task_assignment_hourly_rate', 'user_assignment_hourly_rate',
    'task_assignment_budget', 'user_assignment_budget', 'budgeted', 'hourly_rate', 'budget',
    'cost_budget', 'cost_budget_include_expenses', 'fee', 'default_hourly_rate', 'amount',
    'over_budget_notification_percentage', 'over_budget_notification_date', 'notify_when_over_budget',
    'show_budget_to_all', 'budget_is_monthly', 'budget_by', 'bill_by', 'fee_schedule', 'is_fixed_fee',
}


MAX_SLUG = 60


def slugify(text):
    """Lowercase ASCII words joined by hyphens, at most MAX_SLUG characters,
    cut at a word boundary."""
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode()
    text = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')
    if len(text) > MAX_SLUG:
        cut = text[:MAX_SLUG + 1]
        text = cut[:cut.rfind('-')] if '-' in cut else text[:MAX_SLUG]
    return text or 'unnamed'


def load_sheet(root, name):
    """All records of a sheet directory, in sorted path order."""
    base = os.path.join(root, name)
    paths = []
    for dp, dns, fns in os.walk(base):
        dns.sort()
        paths.extend(os.path.join(dp, f) for f in fns if f.endswith('.toml'))
    out = []
    for p in sorted(paths):
        with open(p, 'rb') as fh:
            out.append(tomllib.load(fh))
    return out


def assign_keys(records, name_of):
    """Slug keys from names; on a collision, every record after the lowest
    Harvest id gets -<id> appended. Lowest-id-wins keeps earlier keys stable
    when a later export adds a namesake."""
    by_slug = collections.defaultdict(list)
    for r in records:
        by_slug[slugify(name_of(r))].append(r['id'])
        if len(re.sub(r'[^a-z0-9]+', '-', name_of(r).lower()).strip('-')) > MAX_SLUG:
            ISSUES['key_shortened_from_long_name'] += 1
    keys, collisions = {}, 0
    for slug, ids in by_slug.items():
        ids.sort()
        keys[ids[0]] = slug
        for i in ids[1:]:
            keys[i] = f'{slug}-{i}'
            collisions += 1
    return keys, collisions


def origin(kind, hid):
    return f'{SYSTEM}:{kind}/{hid}'


def drop_none(d):
    return {k: v for k, v in d.items() if v is not None and v != {} and v != ''}


def hours_to_seconds(hours, issues):
    exact = Decimal(str(hours)) * 3600
    secs = exact.to_integral_value(rounding=ROUND_HALF_EVEN)
    if secs != exact:
        issues['hours_not_whole_seconds'] += 1
    return int(secs)


ISSUES = collections.Counter()


def main(src, out):
    issues = ISSUES
    counts = {}

    users = load_sheet(src, 'users')
    clients = load_sheet(src, 'clients')
    projects = load_sheet(src, 'projects')
    tasks = load_sheet(src, 'tasks')
    entries = load_sheet(src, 'time-entries')

    # people: Harvest users. The export already carries a slug per user; when it
    # does not, derive one from the name.
    if all('slug' in u for u in users):
        person_key = {u['id']: u['slug'] for u in users}
    else:
        person_key, c = assign_keys(users, lambda u: f"{u['first_name']} {u['last_name']}")
        issues['person_key_collisions'] += c
    people = []
    for u in sorted(users, key=lambda u: person_key[u['id']]):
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

    client_key, c = assign_keys(clients, lambda r: r['name'])
    issues['client_key_collisions'] += c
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
    }) for r in sorted(clients, key=lambda r: client_key[r['id']])]

    project_key, c = assign_keys(projects, lambda r: r['name'])
    issues['project_key_collisions'] += c
    project_client = {}
    out_projects = []
    for r in sorted(projects, key=lambda r: project_key[r['id']]):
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
                'created_at': r.get('created_at'),
                'updated_at': r.get('updated_at'),
            }),
        }))

    task_key, c = assign_keys(tasks, lambda r: r['name'])
    issues['task_key_collisions'] += c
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
    }) for r in sorted(tasks, key=lambda r: task_key[r['id']])]

    out_entries = []
    for e in sorted(entries, key=lambda e: e['id']):
        if e['user_id'] not in person_key:
            issues['entry_person_missing'] += 1
            continue
        if e.get('project_id') not in project_key:
            issues['entry_project_missing'] += 1
        if e.get('task_id') not in task_key:
            issues['entry_task_missing'] += 1
        if e.get('client_id') != project_client.get(e.get('project_id')):
            issues['entry_client_differs_from_project_client'] += 1
        hours = e['hours']
        if hours < 0:
            issues['negative_hours'] += 1
        if hours == 0:
            issues['zero_hours'] += 1
        if hours > 24:
            issues['over_24_hours'] += 1
        running = bool(e.get('is_running'))
        start = None
        if running:
            issues['running_timer'] += 1
            start = e.get('timer_started_at')
            if not start:
                issues['running_timer_without_start'] += 1
                running = False
            # Time counted before the current run; Harvest's hours also holds
            # the run so far, which is not yet a finished amount.
            seconds = hours_to_seconds(e.get('hours_without_timer', hours), issues)
        else:
            seconds = hours_to_seconds(hours, issues)
        if e.get('started_time') and not running:
            issues['wall_clock_times_without_zone'] += 1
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
        status = APPROVAL_TO_STATUS.get(e.get('approval_status'))
        if e.get('approval_status') and not status:
            issues['approval_status_unmapped'] += 1
        out_entries.append(drop_none({
            'id': f"{SYSTEM}-{e['id']}",
            'person': person_key[e['user_id']],
            'date': e['spent_date'],
            'seconds': seconds,
            'start': start,
            'project': project_key.get(e.get('project_id')),
            'task': task_key.get(e.get('task_id')),
            'notes': e.get('notes'),
            'billable': e.get('billable'),
            'status': status,
            'billed': e.get('is_billed'),
            'invoice': origin('invoices', e['invoice_id']) if e.get('invoice_id') else None,
            'origin': origin('time_entries', e['id']),
            'x_harvest': drop_none({
                'rounded_hours': e.get('rounded_hours'),
                'is_locked': e.get('is_locked'),
                'locked_reason': e.get('locked_reason'),
                'started_time': e.get('started_time'),
                'ended_time': e.get('ended_time'),
                'external_reference': ext_ref,
                'created_at': e.get('created_at'),
                'updated_at': e.get('updated_at'),
            }),
        }))

    os.makedirs(out, exist_ok=True)
    for sheet, rows in [('people', people), ('clients', out_clients), ('projects', out_projects),
                        ('tasks', out_tasks), ('time-entries', out_entries)]:
        with open(os.path.join(out, f'{sheet}.jsonl'), 'w', encoding='utf-8') as fh:
            for r in rows:
                fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + '\n')
        counts[sheet] = len(rows)

    # Totals by year on the input side, for comparison after loading.
    by_year = collections.defaultdict(lambda: {'entries': 0, 'hours': Decimal(0)})
    for e in entries:
        y = by_year[e['spent_date'][:4]]
        y['entries'] += 1
        y['hours'] += Decimal(str(e['hours']))
    dropped_money = collections.Counter()
    for e in entries:
        for k in e:
            if k in MONEY_FIELDS:
                dropped_money[k] += 1
    report = {
        'input': {'users': len(users), 'clients': len(clients), 'projects': len(projects),
                  'tasks': len(tasks), 'time_entries': len(entries)},
        'output': counts,
        'issues': dict(sorted(issues.items())),
        'money_fields_dropped_from_entries': dict(sorted(dropped_money.items())),
        'input_by_year': {y: {'entries': v['entries'], 'hours': str(v['hours'])}
                          for y, v in sorted(by_year.items())},
    }
    with open(os.path.join(out, 'report.json'), 'w') as fh:
        json.dump(report, fh, indent=2, sort_keys=True)
        fh.write('\n')
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    print()


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])

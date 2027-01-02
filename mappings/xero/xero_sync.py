#!/usr/bin/env python3
"""Mirror one Xero organisation into a gitsheets branch (specs/sync-modules.md, *The Xero module*).

    xero_sync.py mirror <repo> --branch <branch> [--env-file <file>] [--layout <file>]
                        [--full] [--since <time>] [--remove] [--dry-run]
    xero_sync.py validate <repo> --branch <branch>
    xero_sync.py import-ledger <repo> --branch <branch> --file <export.xlsx>
                        [--from <date> --to <date>] [--replace] [--dry-run]
    xero_sync.py authorise --env-file <file> [--client-id <id>] [--redirect-uri <uri>] [--scope <scope>]...

mirror sends Xero nothing but GET requests, and the POST that renews its
access. Every collection becomes one sheet, every record one TOML file, as
Xero sent it but for the one rule in mirror_value (sync/mirror.py). All of it
is one commit, or none when nothing changed. After the first run, collections
that Xero pages are asked only for what changed since the last commit.

  --env-file   the credentials file; default $XERO_ENV_FILE
  --layout     file every sheet anew by this layout file; default: as the mirror
               has them, and layout.toml for a sheet it does not have yet
  --full       ask for every record, also the unchanged ones
  --since      ask for what changed since this UTC time, no later than the mirror's own
  --remove     take out records a whole list no longer returns and Xero answers 404 for
  --dry-run    read, report, write nothing

import-ledger asks Xero nothing. It reads the report "General Ledger Detail" as
a person exported it to Excel (ledger_export.py, README.md), and adds its
journals to the mirror, as one commit or none.

  --from, --to  the report's first and last day, as 2026-12-31, when its
                heading words the period in a way this does not read
  --replace     where the mirror differs from the export, within the export's
                period, take the export; without it a difference is reported,
                nothing is written, and the exit code is 1

Exit 0 up to date; 1 stopped or failed, nothing written, and the next run goes
on from what was read; 2 usage; 5 up to date but for a collection the mirror
has read before and Xero now refuses. One never read is named and exits 0.
"""
import argparse
import collections
import datetime
import hashlib
import os
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, '..', '..', 'sync')]
import api  # noqa: E402
import ledger_export  # noqa: E402
import mirror  # noqa: E402
import synclib as sl  # noqa: E402

BASES = {'accounting': 'api.xro/2.0', 'files': 'files.xro/1.0', 'assets': 'assets.xro/1.0', 'projects': 'projects.xro/2.0'}
NAMES = ('XERO_CLIENT_ID', 'XERO_CLIENT_SECRET', 'XERO_REFRESH_TOKEN')
UTC = '%Y-%m-%dT%H:%M:%SZ'
LEDGER, EXPORTS = 'general-ledger-journals', 'general-ledger-exports'
MARGIN = 300  # seconds asked for again, for clocks that differ and records saved while a run read

# How each resource of the manifest is read. list: the field its records come
# in, default the resource's own name, None for a bare array. page: records per
# page; a resource without it answers whole, in one call. size_param: how the
# page size is asked for, None where Xero fixes it. since: it can answer
# only what changed. variants: one read per set of parameters. Four decimals
# (unitdp) are asked for wherever Xero documents them; else it rounds to two.
FOUR = {'unitdp': 4}
ALL = {'includeArchived': 'true'}
HOW = {
    'Organisation': {'list': 'Organisations'},
    'TrackingCategories': {'params': ALL},
    'Items': {'params': FOUR},
    'Contacts': {'page': 1000, 'since': True, 'params': ALL},
    'Invoices': {'page': 1000, 'since': True, 'params': {**FOUR, **ALL}},
    'CreditNotes': {'page': 1000, 'since': True, 'params': FOUR},
    'Quotes': {'page': 100, 'size_param': None, 'since': True},
    'PurchaseOrders': {'page': 1000, 'since': True},
    'LinkedTransactions': {'page': 100, 'size_param': None},
    'Payments': {'page': 1000, 'since': True},
    'Prepayments': {'page': 1000, 'since': True, 'params': FOUR},
    'Overpayments': {'page': 1000, 'since': True, 'params': FOUR},
    'BankTransactions': {'page': 1000, 'since': True, 'params': FOUR},
    'BankTransfers': {'params': {'includeDeleted': 'true'}},
    'ManualJournals': {'page': 1000, 'since': True},
    'Receipts': {'params': FOUR},
    'Files': {'api': 'files', 'list': 'Items', 'page': 100, 'size_param': 'pagesize'},
    'Folders': {'api': 'files', 'list': None},
    'Assets': {'api': 'assets', 'list': 'items', 'page': 200,
               'variants': [{'status': s} for s in ('DRAFT', 'REGISTERED', 'DISPOSED')]},
    'projects': {'api': 'projects', 'list': 'items', 'page': 50},
}
NO_ADDRESS = ('Organisation', 'Currencies', 'PaymentServices')  # no record can be asked for by id
# Read-only. Journals and PaymentServices need scopes an app may not be able to
# get, and asking for one it cannot have fails the whole consent: --scope adds them.
SCOPES = ['offline_access', *(f'accounting.{s}.read' for s in (
    'settings', 'contacts', 'invoices', 'payments', 'banktransactions', 'manualjournals', 'budgets')),
    'files.read', 'assets.read', 'projects.read']


def log(message):
    print(message, file=sys.stderr, flush=True)


def limits(headers):
    left = headers.get('X-DayLimit-Remaining') or ''
    return int(left) if left.isdigit() else None, (headers.get('X-Rate-Limit-Problem') or '').lower()


def base_url(name, default):
    return api.check_url(os.environ.get(name) or default)


def resource_url(how, resource):
    return f'{base_url("XERO_API_URL", "https://api.xero.com")}/{BASES[how.get("api", "accounting")]}/{resource}'


def connect(env_file):
    if not env_file:
        raise sl.SyncError('name the credentials file with --env-file or XERO_ENV_FILE', 2)
    env = api.EnvFile(env_file)
    client = api.Client(env, base_url('XERO_IDENTITY_URL', 'https://identity.xero.com') + '/connect/token', NAMES, limits, log=log)
    tenant = env.read().get('XERO_TENANT_ID') or os.environ.get('XERO_TENANT_ID')
    if not tenant:
        orgs = [c['tenantId'] for c in client.get(base_url('XERO_API_URL', 'https://api.xero.com') + '/connections')
                if c.get('tenantType') == 'ORGANISATION']
        if len(orgs) != 1:
            raise sl.SyncError(f'this authorisation reaches {len(orgs)} organisations; set XERO_TENANT_ID to the one to mirror', 2)
        tenant = orgs[0]
    client.headers['Xero-Tenant-Id'] = tenant
    return client


def api_sheets(manifest):
    """The sheets the mirror step reads: not those filled from a person's export."""
    return {name: s for name, s in manifest.sheets.items() if s.get('read_from') != 'export'}


def read_pages(client, url, how, resource, params, headers):
    """Every record in the order sent, and the count Xero says there are (None
    when it gives none). A list with no count ends only at an empty page: a
    short page is not proof, because Xero may give fewer than were asked for."""
    field = how.get('list', resource)
    size, out, page = how.get('page'), [], 0
    while True:
        page += 1
        q = dict(params)
        if size:
            q['page'] = page
            if how.get('size_param', 'pageSize'):
                q[how.get('size_param', 'pageSize')] = size
        body = client.get(url, q, headers)
        if body is None:  # 304: nothing changed
            return out, None
        records = body if field is None else body.get(field)
        if not isinstance(records, list):  # never read as an empty list
            raise sl.SyncError(f'{resource}: the answer has no list {field or ""}; nothing was written')
        if size and records and records == out[-len(records):]:
            raise sl.SyncError(f'{resource}: page {page} repeats the page before it; nothing was written')
        out += records
        info = {} if field is None else body.get('pagination') or {}
        total = info.get('itemCount', None if field is None else body.get('TotalCount'))
        if not size or not records or (total is not None and len(out) >= total):
            return out, total


def read_journals(client, url, after):
    """Journals never change, and are numbered: ask from the last number held."""
    out = []
    while True:
        records = (client.get(url, {'offset': after}) or {}).get('Journals')
        if records is None:
            raise sl.SyncError('Journals: the answer has no list Journals; nothing was written')
        if not records:
            return out
        last = max(int(r['JournalNumber']) for r in records)
        if last <= after:
            raise sl.SyncError(f'Journals: no progress past number {after}; nothing was written')
        out += records
        after = last


def read_collection(client, sheet, since, last_journal):
    resource, key = sheet['resource'], sheet['key']
    how = HOW.get(resource, {})
    url = resource_url(how, resource)
    since = since if how.get('since') else None
    headers = {'If-Modified-Since': since.rstrip('Z')} if since else {}
    read = mirror.Read(sheet['name'], resource, key, complete=not since)
    try:
        if resource == 'Journals':
            read.records, read.complete = read_journals(client, url, last_journal), not last_journal
            return read
        # A list that changes while its pages are read can repeat a record or
        # leave one out, so it is read once more before the run gives up.
        for attempt in (1, 2):
            records, problem = [], None
            for variant in how.get('variants', [{}]):
                got, total = read_pages(client, url, how, resource, {**how.get('params', {}), **variant}, headers)
                if total is not None and total != len(got):
                    problem = f'read {len(got)} records but Xero counts {total}'
                records += got
            twice = [k for k, n in collections.Counter(str(r.get(key)) for r in records).items() if n > 1]
            if twice:
                problem = f'{len(twice)} id(s) came more than once, such as {twice[0]}'
            if not problem:
                read.records = records
                return read
            log(f'{resource}: {problem}' + ('; reading again' if attempt == 1 else ''))
        raise sl.SyncError(f'{resource}: {problem}, twice; nothing was written')
    except api.Refused as err:
        read.records, read.http_status, read.reason = None, err.status, err.reason
    return read


def confirm_gone(client, sheet, read, tree):
    """Which mirrored records a whole list left out Xero no longer has: each is
    asked for by its id, and only a 404 counts. A list that answers in one call
    and has no address per record is taken at its word, unless it is empty."""
    resource, key = sheet['resource'], sheet['key']
    how = HOW.get(resource, {})
    missing = {str(r[key]) for r in tree.sheet(sheet['name'])} - {str(r[key]) for r in read.records}
    if resource in NO_ADDRESS:
        return sorted(missing) if read.records else []
    gone = []
    for k in sorted(missing):
        try:
            client.get(f'{resource_url(how, resource)}/{urllib.parse.quote(k, safe="")}')
        except api.Refused as err:
            if err.status == 404:
                gone.append(k)
    return gone


def cmd_mirror(a):
    manifest = sl.load_manifest(HERE)
    sheets = api_sheets(manifest)
    layout = mirror.read_layout(a.layout, sheets) if a.layout else None
    if a.full and a.since:
        raise sl.SyncError('--full and --since do not go together', 2)
    tip = sl.rev(a.repo, f'refs/heads/{a.branch}')
    if not tip:
        raise sl.SyncError(f'no branch {a.branch} in the mirror; start one with init-mirror')
    sl.require_axi()
    state = mirror.read_state(a.repo, a.branch)
    if a.since:
        try:
            a.since = datetime.datetime.strptime(a.since, UTC).strftime(UTC)
        except ValueError:
            raise sl.SyncError('--since is a UTC time such as 2027-01-31T00:00:00Z', 2)
    tree = sl.Tree(a.repo, tip)
    client = connect(a.env_file)
    keep = mirror.Resume(a.repo, f'xero-{a.branch}', tip,
                         {'full': a.full, 'since': a.since, 'organisation': hashlib.sha256(client.headers['Xero-Tenant-Id'].encode()).hexdigest()},
                         datetime.datetime.now(datetime.timezone.utc).strftime(UTC))
    if keep.resumed:
        log(f'going on with the run started {keep.started}')
    reads = []
    for sheet in sheets.values():
        name, read = sheet['name'], keep.get(sheet['name'])
        if read is None:
            since, held = state.get(name, {}).get('read_through'), 0
            if since:
                since = (datetime.datetime.strptime(since, UTC) - datetime.timedelta(seconds=MARGIN)).strftime(UTC)
                if a.since and HOW.get(sheet['resource'], {}).get('since'):
                    if a.since > since:
                        raise sl.SyncError(f'--since is later than {since}, which {name} was read up to; changes between would be missed', 2)
                    since = a.since
            if sheet['resource'] == 'Journals' and since and not a.full:
                held = max((int(r['JournalNumber']) for r in tree.sheet(name)), default=0)
            read = read_collection(client, sheet, None if a.full else since, held)
            if any(r.get(sheet['key']) in (None, '') for r in read.records or []):
                # Before it is kept, or every later run would stop at the same answer.
                raise sl.SyncError(f'{name}: a record has no {sheet["key"]}; nothing was written')
            if name != 'organisation':  # asked for in every run, so the check below is of these credentials
                keep.put(read)
            log(f'{name}: ' + (f'refused, HTTP {read.http_status} ({read.reason})' if read.records is None
                               else f'{len(read.records)} records' + ('' if read.complete else ' changed')))
        if name == 'organisation':
            if not read.records:
                raise sl.SyncError('Xero does not say which organisation these credentials reach; nothing was written')
            ids = {r[sheet['key']] for r in tree.sheet(name)}
            if ids and ids != {r[sheet['key']] for r in read.records}:
                keep.clear()
                raise sl.SyncError('these credentials reach another organisation than the one this mirror holds; nothing was written')
        reads.append(read)
    if a.remove:
        for sheet, read in zip(sheets.values(), reads):
            if read.complete and read.records is not None:
                read.gone = confirm_gone(client, sheet, read, tree)
    s = client.stats
    log(f'calls {s["calls"]}, retries {s["retries"]}, waits {s["waits"]} ({s["seconds_waited"]}s)'
        + (f', left today {client.day_left}' if client.day_left is not None else ''))
    # Whatever comes of the write, the next run asks Xero again.
    keep.clear()
    _commit, report = mirror.write_mirror(a.repo, a.branch, reads, keep.started, 'sync: mirror of Xero',
                                          mirror.read_layout(os.path.join(HERE, 'layout.toml'), manifest.sheets),
                                          layout, a.remove, a.dry_run)
    print('\n'.join(report))
    lost = [r.sheet for r in reads if r.records is None and 'read_through' in state.get(r.sheet, {})]
    if lost:
        log(f'xero: LOST ACCESS to {", ".join(lost)}; the records read before are kept as they were')
    return 5 if lost else 0


def cmd_import_ledger(a):
    if bool(a.first) != bool(a.last):
        raise sl.SyncError('--from and --to go together', 2)
    for day in filter(None, (a.first, a.last)):
        try:
            good = datetime.date.fromisoformat(day).isoformat() == day
        except ValueError:
            good = False
        if not good:
            raise sl.SyncError('--from and --to are dates such as 2026-12-31', 2)
    try:
        with open(a.file, 'rb') as fh:
            data = fh.read()
    except OSError as err:
        raise sl.SyncError(f'{a.file}: {err.strerror}', 2)
    tip = sl.rev(a.repo, f'refs/heads/{a.branch}')
    if not tip:
        raise sl.SyncError(f'no branch {a.branch} in the mirror; start one with init-mirror')
    export = ledger_export.read_export(data, os.path.basename(a.file), a.first, a.last)
    about, tree = export.about, sl.Tree(a.repo, tip)
    log(f'{about["report"]}, {export.first} to {export.last}: {about["journals"]} journals, {about["lines"]} lines; every journal balances '
        'and every account adds up to the report\'s own total')

    def plain(name):
        return ' '.join(name.split()).casefold()
    earlier = tree.sheet(EXPORTS)
    names = [r[f] for r in tree.sheet('organisation') for f in ('Name', 'LegalName') if r.get(f)] or [r['organisation'] for r in earlier]
    if names and plain(about['organisation']) not in map(plain, names):
        raise sl.SyncError('the export is of another organisation than the one this mirror holds. If it was renamed in Xero, run mirror first '
                           'and export again; nothing was written')

    added = mirror.read_state(a.repo, a.branch).get(LEDGER, {}).get('fields', {})
    held = {r['JournalID']: {f: v for f, v in r.items() if f not in added} for r in tree.sheet(LEDGER)}
    changed, gone = ledger_export.compare(export, held, mirror.same_record)
    if changed:
        fields = collections.Counter(f for fs in changed.values() for f in fs)
        log(f'{len(changed)} journal(s) the mirror holds are different in the export: {some(changed)}')
        log('  in ' + ', '.join(f'{f} ({n})' for f, n in sorted(fields.items())))
    if gone:
        log(f'{len(gone)} journal(s) the mirror holds in this period are not in the export: {some(gone)}')
    if (changed or gone) and not a.replace:
        raise sl.SyncError('nothing was written. A document edited or voided in Xero can do this, and so can an export with other columns. '
                           'If the export is the one to keep, run again with --replace')
    # An export read before keeps its record, whatever the file is called now.
    about = next((r for r in earlier if r['sha256'] == about['sha256']), about)
    manifest = sl.load_manifest(HERE)
    reads = [mirror.Read(LEDGER, manifest.sheets[LEDGER]['resource'], 'JournalID', export.journals, complete=bool(gone), gone=gone),
             mirror.Read(EXPORTS, manifest.sheets[EXPORTS]['resource'], 'sha256', [about], complete=False)]
    _commit, report = mirror.write_mirror(
        a.repo, a.branch, reads, datetime.datetime.now(datetime.timezone.utc).strftime(UTC),
        'ledger: Xero\'s General Ledger Detail, exported by a person\n\n'
        f'Not read from the API. {export.first} to {export.last}, file sha256\n{about["sha256"]}',
        mirror.read_layout(os.path.join(HERE, 'layout.toml'), manifest.sheets), remove=bool(gone), dry_run=a.dry_run)
    print('\n'.join(report))
    return 0


def some(ids, most=10):
    ids = list(ids)
    return ', '.join(ids[:most]) + (f' and {len(ids) - most} more' if len(ids) > most else '')


def cmd_validate(a):
    if not sl.rev(a.repo, f'refs/heads/{a.branch}'):
        raise sl.SyncError(f'no branch {a.branch} in the mirror', 2)
    keys = {s['name']: s['key'] for s in sl.load_manifest(HERE).sheets.values()}
    lines, good = mirror.validate_mirror(a.repo, a.branch, {**keys, mirror.STATE_SHEET: 'sheet'})
    print('\n'.join(lines))
    return 0 if good else 1


def cmd_authorise(a):
    api.authorise(api.EnvFile(a.env_file), NAMES,
                  base_url('XERO_LOGIN_URL', 'https://login.xero.com') + '/identity/connect/authorize',
                  base_url('XERO_IDENTITY_URL', 'https://identity.xero.com') + '/connect/token',
                  a.client_id, a.redirect_uri, SCOPES + a.scope)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('mirror')
    p.add_argument('repo')
    p.add_argument('--branch', required=True)
    p.add_argument('--env-file', default=os.environ.get('XERO_ENV_FILE'))
    p.add_argument('--layout')
    p.add_argument('--full', action='store_true')
    p.add_argument('--since')
    p.add_argument('--remove', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(fn=cmd_mirror)
    p = sub.add_parser('validate')
    p.add_argument('repo')
    p.add_argument('--branch', required=True)
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser('import-ledger')
    p.add_argument('repo')
    p.add_argument('--branch', required=True)
    p.add_argument('--file', required=True)
    p.add_argument('--from', dest='first')
    p.add_argument('--to', dest='last')
    p.add_argument('--replace', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(fn=cmd_import_ledger)
    p = sub.add_parser('authorise')
    p.add_argument('--env-file', required=True)
    p.add_argument('--client-id')
    p.add_argument('--redirect-uri', default='http://localhost:5297/callback')
    p.add_argument('--scope', action='append', default=[])
    p.set_defaults(fn=cmd_authorise)
    a = ap.parse_args()
    try:
        return a.fn(a)
    except sl.SyncError as err:
        log(f'xero: {err}')
        return err.code


if __name__ == '__main__':
    sys.exit(main())

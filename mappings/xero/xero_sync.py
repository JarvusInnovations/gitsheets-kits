#!/usr/bin/env python3
"""Mirror one Xero organisation into a gitsheets branch (specs/sync-modules.md, *The Xero module*).

    xero_sync.py mirror <repo> --branch <branch> [--env-file <file>] [--layout <file>]
                        [--full] [--since <time>] [--remove] [--dry-run]
    xero_sync.py validate <repo> --branch <branch>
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
  --remove     take out records a complete list no longer returns
  --dry-run    read, report, write nothing

Exit 0 up to date (also with collections Xero refused, each named); 1 stopped
or failed, nothing written, and the next run goes on from what was read; 2 usage.
"""
import argparse
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'sync'))
import api  # noqa: E402
import mirror  # noqa: E402
import synclib as sl  # noqa: E402

BASES = {'accounting': 'api.xro/2.0', 'files': 'files.xro/1.0', 'assets': 'assets.xro/1.0', 'projects': 'projects.xro/2.0'}
NAMES = ('XERO_CLIENT_ID', 'XERO_CLIENT_SECRET', 'XERO_REFRESH_TOKEN')
UTC = '%Y-%m-%dT%H:%M:%SZ'
MARGIN = 300  # seconds asked for again, for clocks that differ and records saved while a run read

# How each resource of the manifest is read. list: the field its records come
# in, default the resource's own name, None for a bare array. page: records per
# page; a resource without it answers whole, in one call. since: it can answer
# only what changed. variants: one read per set of parameters. Four decimals
# (unitdp) are asked for wherever Xero documents them; else it rounds to two.
FOUR = {'unitdp': 4}
ALL = {'includeArchived': 'true'}
HOW = {
    'Organisation': {'list': 'Organisations'},
    'TrackingCategories': {'params': ALL},
    'Items': {'params': FOUR},
    'Contacts': {'page': 1000, 'since': True, 'params': ALL},
    'Invoices': {'page': 1000, 'since': True, 'params': FOUR},
    'CreditNotes': {'page': 1000, 'since': True, 'params': FOUR},
    'Quotes': {'page': 1000, 'since': True},
    'PurchaseOrders': {'page': 1000, 'since': True},
    'LinkedTransactions': {'page': 100, 'size_param': None},
    'Payments': {'page': 1000, 'since': True},
    'Prepayments': {'page': 1000, 'since': True, 'params': FOUR},
    'Overpayments': {'page': 1000, 'since': True, 'params': FOUR},
    'BankTransactions': {'page': 1000, 'since': True, 'params': FOUR},
    'ManualJournals': {'page': 1000, 'since': True},
    'Receipts': {'params': FOUR},
    'Files': {'api': 'files', 'list': 'Items', 'page': 100, 'size_param': 'pagesize'},
    'Folders': {'api': 'files', 'list': None},
    'Assets': {'api': 'assets', 'list': 'items', 'page': 200,
               'variants': [{'status': s} for s in ('DRAFT', 'REGISTERED', 'DISPOSED')]},
    'projects': {'api': 'projects', 'list': 'items', 'page': 50},
}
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


def read_pages(client, url, how, resource, params, headers, key):
    """Every record, and the count Xero says there are (None when it gives none)."""
    field = how.get('list', resource)
    size, out, page = how.get('page'), {}, 0
    while True:
        page += 1
        q = dict(params)
        if size:
            q['page'] = page
            if how.get('size_param', 'pageSize'):
                q[how.get('size_param', 'pageSize')] = size
        body = client.get(url, q, headers)
        if body is None:  # 304: nothing changed
            return list(out.values()), None
        records = body if field is None else body.get(field)
        if not isinstance(records, list):  # never read as an empty list
            raise sl.SyncError(f'{resource}: the answer has no list {field or ""}; nothing was written')
        known = len(out)
        for r in records:
            if r.get(key) in (None, ''):
                raise sl.SyncError(f'{resource}: a record has no {key}; nothing was written')
            out[str(r[key])] = r
        info = {} if field is None else body.get('pagination') or {}
        total = info.get('itemCount', None if field is None else body.get('TotalCount'))
        if not size:
            return list(out.values()), None
        if total is not None:
            done = page * (info.get('pageSize') or body.get('PerPage') or size) >= total
        else:
            done = len(records) < size
        if done or not records:
            return list(out.values()), total
        if len(out) == known:
            raise sl.SyncError(f'{resource}: page {page} repeats the records before it; nothing was written')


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
    url = f'{base_url("XERO_API_URL", "https://api.xero.com")}/{BASES[how.get("api", "accounting")]}/{resource}'
    since = since if how.get('since') else None
    headers = {'If-Modified-Since': since.rstrip('Z')} if since else {}
    read = mirror.Read(sheet['name'], resource, key, complete=not since)
    try:
        if resource == 'Journals':
            read.records, read.complete = read_journals(client, url, last_journal), not last_journal
            return read
        read.records = []
        for variant in how.get('variants', [{}]):
            for attempt in (1, 2):
                records, total = read_pages(client, url, how, resource, {**how.get('params', {}), **variant}, headers, key)
                if total is None or total == len(records):
                    break
                if attempt == 2:
                    raise sl.SyncError(f'{resource}: read {len(records)} records but Xero counts {total}, twice; '
                                       'nothing was written, run again')
                log(f'{resource}: read {len(records)} records but Xero counts {total}; reading again')
            read.records += records
    except api.Refused as err:
        read.records, read.http_status, read.reason = None, err.status, err.reason
    return read


def cmd_mirror(a):
    manifest = sl.load_manifest(HERE)
    layout = mirror.read_layout(a.layout, manifest.sheets) if a.layout else None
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
    keep = mirror.Resume(a.repo, f'xero-{a.branch}', tip, {'full': a.full, 'since': a.since},
                         datetime.datetime.now(datetime.timezone.utc).strftime(UTC))
    if keep.resumed:
        log(f'going on with the run started {keep.started}')
    reads = []
    for sheet in manifest.sheets.values():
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
            keep.put(read)
            log(f'{name}: ' + (f'refused, HTTP {read.http_status} ({read.reason})' if read.records is None
                               else f'{len(read.records)} records' + ('' if read.complete else ' changed')))
        if name == 'organisation' and read.records:
            ids = {r[sheet['key']] for r in tree.sheet(name)}
            if ids and ids != {r[sheet['key']] for r in read.records}:
                keep.clear()
                raise sl.SyncError('these credentials reach another organisation than the one this mirror holds; nothing was written')
        reads.append(read)
    s = client.stats
    log(f'calls {s["calls"]}, retries {s["retries"]}, waits {s["waits"]} ({s["seconds_waited"]}s)'
        + (f', left today {client.day_left}' if client.day_left is not None else ''))
    if all(r.records is None for r in reads):
        raise sl.SyncError('Xero refused every collection; nothing was written')
    _commit, report = mirror.write_mirror(a.repo, a.branch, reads, keep.started, 'sync: mirror of Xero',
                                          mirror.read_layout(os.path.join(HERE, 'layout.toml'), manifest.sheets),
                                          layout, a.remove, a.dry_run)
    keep.clear()
    print('\n'.join(report))
    return 0


def cmd_validate(a):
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

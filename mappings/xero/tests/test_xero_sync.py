#!/usr/bin/env python3
"""Tests for the Xero module and the shared code under it (sync/api.py,
sync/mirror.py), against an invented Xero on this machine (fake_xero.py): no
network, no real record.

    python3 -I mappings/xero/tests/test_xero_sync.py
    SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" python3 -I mappings/xero/tests/test_xero_sync.py
"""
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path[:0] = [HERE, os.path.join(KIT, 'sync')]
import fake_xero as fx  # noqa: E402
import mirror  # noqa: E402
import synclib as sl  # noqa: E402

for who in ('AUTHOR', 'COMMITTER'):
    os.environ[f'GIT_{who}_NAME'], os.environ[f'GIT_{who}_EMAIL'] = 'test', 'test@example.invalid'
B = 'mirror/xero'
SECRETS = ('refresh-', 'access-', 'client-1', 'tenant-1')


class Rule(unittest.TestCase):
    def test_what_toml_cannot_hold(self):
        got = mirror.mirror_value({'a': None, 'b': {'c': None, 'd': 5.0}, 'e': [1, None], 'f': [1, 'x'], 'g': [1, 2.5],
                                   'h': 2**60, 'i': [], 'j': [{'k': None}], 'l': True})
        self.assertEqual(got, {'b': {'d': 5}, 'e': '[1, null]', 'f': '[1, "x"]', 'g': [1, 2.5], 'h': str(2**60),
                               'i': [], 'j': [{}], 'l': True})

    def test_the_schema_is_what_the_records_show(self):
        self.assertTrue(mirror.same_record({'a': [{'b': 1}, {'b': 2}]}, {'a': [{'b': 2}, {'b': 1}]}))
        self.assertFalse(mirror.same_record({'a': [1, 2]}, {'a': [1, 3]}))
        s = mirror.infer_schema([{'a': 1, 'b': [{'c': 'x'}]}, {'a': '1'}])
        self.assertEqual((s['required'], s['properties']['a']['type'], s['properties']['b']['items']['required']),
                         (['a'], ['number', 'string'], ['c']))
        self.assertIs(s['additionalProperties'], False)


    def test_date_parts(self):
        for value, year, month in (('/Date(1767225599000+0000)/', '2025', '12'), ('2026-03-04T05:06:07.89', '2026', '03'),
                                   ('/Date(-1000)/', '1969', '12'), (None, 'none', 'none')):
            self.assertEqual((mirror.date_part(value, 'year'), mirror.date_part(value, 'month')), (year, month))
        for bad in ('soon', '2026-03-04T05:06:07+05:00'):
            with self.assertRaises(sl.SyncError):
                mirror.date_part(bad, 'year')


class Sync(unittest.TestCase):
    def setUp(self):
        self.x = fx.FakeXero()
        self.addCleanup(self.x.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.repo = os.path.join(self.tmp, 'repo')
        self.env = os.path.join(self.tmp, 'xero.env')
        self.write_env('# kept\nXERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN=refresh-0\nXERO_TENANT_ID=tenant-1\n')
        subprocess.run(['git', 'init', '-q', '-b', 'data', self.repo], check=True)
        self.run_py('init-mirror', 'xero', self.repo)

    def write_env(self, text):
        with open(self.env, 'w', opener=lambda p, f: os.open(p, f, 0o600)) as fh:
            fh.write(text)

    def run_py(self, *args, code=0, stdin=None, script='sync/run.py'):
        env = {k: v for k, v in os.environ.items() if not k.startswith('XERO_')}
        r = subprocess.run([sys.executable, '-I', os.path.join(KIT, script), *args], capture_output=True, text=True, input=stdin,
                           env={**env, 'XERO_API_URL': self.x.url, 'XERO_IDENTITY_URL': self.x.url, 'XERO_LOGIN_URL': self.x.url})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        if 'authorise' not in args:
            for s in SECRETS:
                self.assertNotIn(s, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def sync(self, *args, code=0):
        return self.run_py('mirror', 'xero', self.repo, '--', '--env-file', self.env, *args, code=code)

    def commits(self):
        return int(sl.git(self.repo, 'rev-list', '--count', B))

    def tree(self):
        return sl.Tree(self.repo, B)

    def paths(self, sheet):
        return [p for p, _r in self.tree().sheet_files(sheet)]

    def put(self, files):
        tip = sl.rev(self.repo, B)
        sl.move_branch(self.repo, B, sl.commit_tree(self.repo, sl.write_tree(self.repo, tip, files), [tip], 'by hand'), tip)

    def test_the_first_sync_and_the_next(self):
        out = self.sync()
        self.assertEqual(self.commits(), 2)
        self.assertEqual({m for m, *_ in self.x.requests}, {'GET', 'POST'})
        self.assertEqual([r[1] for r in self.x.requests if r[0] == 'POST'], ['/connect/token'])
        t = self.tree()
        self.assertEqual({s: len(t.sheet(s)) for s in ('organisation', 'accounts', 'bank-transactions', 'journals', 'files',
                                                       'files-folders', 'assets', 'contacts')},
                         {'organisation': 1, 'accounts': 2, 'bank-transactions': 5, 'journals': 150, 'files': 3,
                          'files-folders': 1, 'assets': 2, 'contacts': 1})
        self.assertIn(f'bank-transactions/2026/01/{fx.uid(100)}.toml', self.paths('bank-transactions'))
        self.assertIn(f'journals/2026/01/{fx.uid(201)}.toml', self.paths('journals'))
        rec = {r['BankTransactionID']: r for r in t.sheet('bank-transactions')}[fx.uid(100)]
        self.assertEqual((rec.pop('date_year'), rec.pop('date_month')), ('2026', '01'))
        self.assertEqual(rec, mirror.mirror_value({k: v for k, v in self.x.data['BankTransactions'][0].items() if k != '_updated'}))
        self.assertEqual(self.x.gets('BankTransactions')[0][2]['unitdp'], '4')
        # Refusals are printed, recorded and in the commit message.
        self.assertIn('receipts: REFUSED, HTTP 401 (scope not granted)', out)
        self.assertIn('expense-claims: REFUSED, HTTP 403', out)
        state = {r['sheet']: r for r in t.sheet('sync-collections')}
        self.assertEqual((state['receipts']['status'], state['receipts']['http_status']), ('refused', 401))
        self.assertNotIn('read_through', state['receipts'])
        self.assertIsNone(t.sheet_config('receipts'))
        self.assertIn('receipts: refused', sl.git(self.repo, 'log', '-1', '--format=%B', B).decode())
        self.assertIn('bank-transactions: 5 records, all valid', self.run_py('validate', 'xero', self.repo, '--ref', B))
        self.assertFalse(os.path.exists(os.path.join(self.repo, '.git', 'sync', 'xero-mirror-xero')))

        # Nothing changed: no commit, and paged collections are asked only for changes.
        self.x.requests.clear()
        self.assertIn('nothing changed', self.sync())
        self.assertEqual(self.commits(), 2)
        self.assertIn('If-Modified-Since', {k.title() for k in self.x.gets('BankTransactions')[0][3]})
        self.assertEqual(self.x.gets('Journals')[0][2]['offset'], '450')

        # One record changed and one new, with a field no record had: one commit.
        self.x.data['BankTransactions'][0].update(Total=11, Fee='1', _updated='2999-01-01T00:00:00')
        self.x.data['BankTransactions'].append(fx.bank_transaction(9, _updated='2999-01-01T00:00:00'))
        self.x.data['Journals'].append({'JournalID': fx.uid(999), 'JournalNumber': 451, 'JournalDate': '2027-02-03T00:00:00'})
        out = self.sync()
        self.assertIn('bank-transactions: read 2, added 1, changed 1, moved 0 (changes only)', out)
        self.assertIn('total: 2 added, 1 changed, 0 moved', sl.git(self.repo, 'log', '-1', '--format=%B', B).decode())
        self.assertEqual((self.commits(), len(self.tree().sheet('bank-transactions')), len(self.tree().sheet('journals'))), (3, 6, 151))
        self.assertEqual(sl.git(self.repo, 'rev-list', '--merges', '--count', B), b'0\n')
        self.assertIn(f'journals/2027/02/{fx.uid(999)}.toml', self.paths('journals'))
        self.assertIn('every id is at one path', out)
        self.run_py('validate', 'xero', self.repo, '--ref', B)
        # A record edited by hand into the wrong shape does not validate, and an id at two paths stops the next sync.
        account = self.paths('accounts')[0]
        self.put({account: b'AccountID = 5\n'})
        self.assertIn('accounts: 2 records, not valid (VALIDATION_FAILED)', self.run_py('validate', 'xero', self.repo, '--ref', B, code=1))
        self.put({account: None, 'invoices/copy.toml': b'InvoiceID = "a"\n', 'invoices/a.toml': b'InvoiceID = "a"\n'})
        self.assertIn('invoices: a is at two paths', self.sync(code=1))

    def test_the_layout_files_records_and_the_key_stays(self):
        layout = os.path.join(self.tmp, 'layout.toml')
        with open(layout, 'w') as fh:
            fh.write('[sheets.bank-transactions]\npath = "${{ BankAccount.AccountID }}/${{ date_year }}/${{ BankTransactionID }}"\n'
                     'fields = { date_year = "Date:year" }\n')
        self.sync()
        self.sync('--layout', layout)
        want = sorted(f'bank-transactions/{r["BankAccount"]["AccountID"]}/2026/{r["BankTransactionID"]}.toml' for r in self.x.data['BankTransactions'])
        self.assertEqual((self.paths('bank-transactions'), self.commits()), (want, 3))
        # The mirror keeps its layout, and a record whose folder changes moves.
        self.x.data['BankTransactions'][0]['BankAccount']['AccountID'] = fx.uid(12)
        self.assertIn('bank-transactions: read 5, added 0, changed 0, moved 1', self.sync('--full'))
        self.assertIn(f'bank-transactions/{fx.uid(12)}/2026/{fx.uid(100)}.toml', self.paths('bank-transactions'))
        self.assertEqual(len(self.paths('bank-transactions')), 5)
        # A template that puts two records at one path is refused.
        with open(layout, 'w') as fh:
            fh.write('[sheets.bank-transactions]\npath = "${{ Type }}"\n')
        self.assertIn('share a path', self.sync('--layout', layout, code=1))
        with open(layout, 'w') as fh:
            fh.write('[sheets.nonsense]\npath = "x"\n')
        self.sync('--layout', layout, code=2)
        self.assertEqual(self.commits(), 4)

    def test_a_date_that_changes_moves_the_record(self):
        rows = self.x.data['BankTransactions']
        rows[1]['Date'], rows[2]['Date'] = None, '/Date(32482944000000+0000)/'
        self.sync()
        at = {p.rsplit('/', 1)[1]: p for p in self.paths('bank-transactions')}
        self.assertEqual([at[f'{fx.uid(100 + n)}.toml'].split('/')[1:3] for n in (1, 2)], [['none', 'none'], ['2999', '05']])
        self.assertIn(f'contacts/{fx.uid(500)}.toml', self.paths('contacts'))

        def moves(n, date, to):
            old = next(p for p in self.paths('bank-transactions') if fx.uid(100 + n) in p)
            rows[n].update(Date=date, _updated='2999-01-01T00:00:00')
            before = self.commits()
            self.assertIn('total: 0 added, 0 changed, 1 moved', self.sync('--dry-run'))
            self.assertEqual(self.commits(), before)
            self.assertIn('bank-transactions: read 1, added 0, changed 0, moved 1', self.sync())
            rows[n]['_updated'] = '2000-01-01T00:00:00'
            new = f'bank-transactions/{to}/{fx.uid(100 + n)}.toml'
            self.assertEqual([p for p in self.paths('bank-transactions') if fx.uid(100 + n) in p], [new])
            self.assertEqual((self.commits(), len(self.paths('bank-transactions'))), (before + 1, 5))
            touched = sl.git(self.repo, 'diff', '--no-renames', '--name-status', f'{B}~1', B, '--', 'bank-transactions').decode()
            self.assertEqual(sorted(touched.split('\n')[:-1]), sorted([f'D\t{old}', f'A\t{new}']))
            self.assertIn('0 added, 0 changed, 1 moved', sl.git(self.repo, 'log', '-1', '--format=%B', B).decode())
        moves(0, '/Date(1772323200000+0000)/', '2026/03')
        moves(0, None, 'none/none')

        # Pulled again from scratch, every record is at the same path.
        first, again = self.repo, os.path.join(self.tmp, 'again')
        subprocess.run(['git', 'init', '-q', '-b', 'data', again], check=True)
        self.run_py('init-mirror', 'xero', again)
        self.repo = again
        self.sync()
        a, b = sl.Tree(first, B), self.tree()
        drop = {p for p in a.blobs if p.startswith('sync-collections/')}
        self.assertEqual({p: s for p, s in a.blobs.items() if p not in drop}, {p: s for p, s in b.blobs.items() if p not in drop})

    def test_records_no_longer_returned(self):
        self.sync()
        self.x.data['Accounts'].pop()
        gone = self.x.data['BankTransactions'].pop()
        self.assertIn('accounts: read 1, added 0, changed 0, moved 0, no longer returned 1 (0 removed, 1 kept)', self.sync())
        self.assertEqual((self.commits(), len(self.tree().sheet('accounts'))), (2, 2))
        self.assertIn('dry run', self.sync('--full', '--remove', '--dry-run'))
        self.assertEqual(self.commits(), 2)
        self.sync('--full', '--remove')
        self.assertEqual((len(self.tree().sheet('accounts')), len(self.tree().sheet('bank-transactions'))), (1, 4))
        self.assertNotIn(f'bank-transactions/{gone["BankTransactionID"]}.toml', self.paths('bank-transactions'))
        # A list that leaves out a record Xero still has does not remove it.
        whole = self.x.page
        self.x.page = lambda res, q, since: {'Accounts': []} if res == 'Accounts' else whole(res, q, since)
        self.assertIn('accounts: read 0, added 0, changed 0, moved 0, no longer returned 1 (0 removed, 1 kept)', self.sync('--full', '--remove'))
        self.assertEqual(len(self.tree().sheet('accounts')), 1)
        # Once Xero has none, an empty list does not stand in the way.
        self.x.data['Accounts'].clear()
        self.assertIn('no longer returned 1 (1 removed, 0 kept)', self.sync('--full', '--remove'))

    def test_a_list_with_no_count_is_read_to_its_end(self):
        self.x.data['Quotes'] = [{'QuoteID': fx.uid(600 + n), 'Date': '2026-02-03T00:00:00'} for n in range(5)]
        self.sync()
        self.assertEqual(len(self.tree().sheet('quotes')), 5)
        self.assertNotIn('pageSize', self.x.gets('Quotes')[0][2])
        self.assertIn('nothing changed', self.sync('--full', '--remove'))
        self.assertEqual(len(self.tree().sheet('quotes')), 5)

    def test_an_id_twice_in_a_pull(self):
        self.x.data['TaxRates'] = [{'TaxType': 'T1', 'Name': 'One'}, {'TaxType': 'T1', 'Name': 'Two'}]
        self.assertIn('TaxRates: 1 id(s) came more than once, such as T1, twice', self.sync(code=1))
        self.x.data['TaxRates'] = []
        self.x.data['BankTransactions'].append(dict(self.x.data['BankTransactions'][0], Total=99))  # on another page
        self.assertIn('BankTransactions: 1 id(s) came more than once', self.sync(code=1))
        self.assertEqual(self.commits(), 1)
        with self.assertRaises(sl.SyncError):
            mirror._by_key([{'id': 1}, {'id': 1}], 'id', 's')

    def test_archived_and_deleted_records_are_asked_for(self):
        self.sync()
        for res, flag in (('Invoices', 'includeArchived'), ('Contacts', 'includeArchived'), ('TrackingCategories', 'includeArchived'),
                          ('BankTransfers', 'includeDeleted')):
            self.assertEqual(self.x.gets(res)[0][2][flag], 'true')

    def test_a_stopped_run_does_not_go_on_with_another_organisation(self):
        self.x.tenants.append('tenant-2')
        self.x.once = {'BankTransfers': [(429, {'Retry-After': '40000', 'X-Rate-Limit-Problem': 'day'})]}
        self.sync(code=1)
        self.write_env(f'XERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN={self.x.token}\nXERO_TENANT_ID=tenant-2\n')
        self.x.requests.clear()
        self.assertNotIn('going on with the run', self.sync())
        self.assertTrue(self.x.gets('Accounts'))
        self.assertEqual([r['OrganisationID'] for r in self.tree().sheet('organisation')], [fx.uid(2)])

    def test_a_record_with_no_id_is_not_kept_for_the_next_run(self):
        self.sync()
        good = self.x.data['Accounts'][0].pop('AccountID')
        self.assertIn('accounts: a record has no AccountID', self.sync('--full', '--remove', code=1))
        self.x.data['Accounts'][0]['AccountID'] = good
        self.assertIn('nothing changed', self.sync('--full', '--remove'))

    def test_a_malformed_date_is_named(self):
        for bad in ('soon', '/Date(99999999999999999999+0000)/'):
            self.x.data['BankTransactions'][0]['Date'] = bad
            self.assertIn(f'bank-transactions: record {fx.uid(100)} has no readable date in Date', self.sync(code=1))
        self.x.data['BankTransactions'][0]['Date'] = '2026-01-01T00:00:00'
        self.sync()

    def test_after_a_failed_write_the_next_run_asks_again(self):
        good = self.x.data['Accounts'][0].pop('AccountID')
        self.assertIn('accounts: a record has no AccountID', self.sync(code=1))
        self.x.data['Accounts'][0]['AccountID'] = good
        self.sync()
        self.assertEqual(len(self.tree().sheet('accounts')), 2)

    def test_a_stopped_run_goes_on(self):
        self.x.day_left = 25
        self.x.on_get = lambda res: setattr(self.x, 'day_left', self.x.day_left - 1)
        self.assertIn('calls are left today', self.sync(code=1))
        self.assertEqual(self.commits(), 1)
        asked = {r[1] for r in self.x.gets()}
        self.assertNotIn('Journals', asked)
        folder = os.path.join(self.repo, '.git', 'sync', 'xero-mirror-xero')
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
        self.x.requests.clear()
        self.x.day_left, self.x.on_get = 4000, None
        self.assertIn('going on with the run', self.sync())
        self.assertNotIn('Accounts', {r[1] for r in self.x.gets()})
        self.assertEqual((self.commits(), len(self.tree().sheet('accounts'))), (2, 2))

    def test_limits_and_errors(self):
        self.x.once = {'Accounts': [(429, {'Retry-After': '1', 'X-Rate-Limit-Problem': 'minute'})], 'Users': [(503, {})], 'Items': [(401, {})]}
        out = self.sync()
        self.assertIn('waiting 1s: the API is limiting calls (minute limit)', out)
        self.assertIn('retries 2', out)
        self.assertEqual(self.x.renewals, 2)
        self.x.once = {'Accounts': [(429, {'Retry-After': '40000', 'X-Rate-Limit-Problem': 'day'})]}
        self.assertIn('asks to wait 40000s (day limit)', self.sync(code=1))
        self.x.once = {'Accounts': [(400, {})]}
        self.assertIn('Accounts: HTTP 400', self.sync(code=1))
        self.x.miscount = 1
        self.assertIn('Xero counts', self.sync('--full', code=1))
        self.assertEqual(self.commits(), 2)

    def test_a_refusal_later_keeps_the_records(self):
        self.sync()
        self.x.refuse['Accounts'] = (403, {})
        self.assertIn('accounts: REFUSED, HTTP 403 (not permitted); the mirror keeps 2', self.sync(code=5))
        state = {r['sheet']: r for r in self.tree().sheet('sync-collections')}['accounts']
        self.assertEqual((state['status'], state['records'], 'read_through' in state), ('refused', 2, True))
        self.assertEqual(len(self.tree().sheet('accounts')), 2)
        out = self.sync(code=5)
        self.assertIn('nothing changed', out)
        self.assertIn('LOST ACCESS to accounts', out)

    def test_the_refresh_token_is_saved_before_the_next_call(self):
        seen = []

        def look(_res):
            with open(self.env) as fh:
                seen.append(re.search('XERO_REFRESH_TOKEN=(.*)', fh.read()).group(1) == self.x.token)
        self.x.on_get = look
        self.sync()
        self.assertTrue(seen and all(seen))
        with open(self.env) as fh:
            self.assertEqual(fh.read(), '# kept\nXERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN=refresh-1\nXERO_TENANT_ID=tenant-1\n')
        self.assertEqual(stat.S_IMODE(os.stat(self.env).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(self.tmp)), ['repo', 'xero.env'])

    def test_credentials_that_do_not_work(self):
        self.write_env('XERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN=spent\n')
        self.assertIn('HTTP 400 (invalid_grant)', self.sync(code=1))
        self.assertEqual(self.x.gets(), [])
        self.write_env('XERO_CLIENT_ID=client-1\n')
        self.sync(code=2)
        # With no organisation named, the only one is used; another one's mirror is refused.
        self.write_env(f'XERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN={self.x.token}\n')
        self.sync()
        self.x.data['Organisation'] = [{**fx.ORG, 'OrganisationID': fx.uid(2)}]
        self.assertIn('another organisation', self.sync(code=1))
        self.assertEqual(self.commits(), 2)

    def test_since(self):
        self.sync()
        self.x.data['BankTransactions'][0].update(Total=7, _updated='2026-06-01T00:00:00')
        self.assertIn('nothing changed', self.sync())
        self.assertIn('changed 1', self.sync('--since', '2026-05-01T00:00:00Z'))
        self.sync('--since', '2999-01-01T00:00:00Z', code=2)

    def test_it_only_mirrors(self):
        self.assertIn('it only mirrors', self.run_py('status', 'xero'))
        self.sync()
        self.assertIn('only mirrors', self.run_py('map', 'xero', self.repo, os.path.join(self.tmp, 'out'), '--ref', B, code=2))

    def test_authorise(self):
        env = os.path.join(self.tmp, 'new.env')
        p = subprocess.Popen([sys.executable, '-I', os.path.join(KIT, 'mappings/xero/xero_sync.py'), 'authorise', '--env-file', env,
                              '--client-id', 'client-9'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                             env={**os.environ, 'XERO_IDENTITY_URL': self.x.url})
        text = ''
        while 'state=' not in text:
            text += p.stdout.readline()
        self.assertIn('accounting.settings.read', text)
        out, _ = p.communicate('http://localhost:5297/callback?code=c&state=' + re.search(r'state=([\w-]+)', text).group(1) + '\n')
        self.assertEqual((p.returncode, 'refresh-1' in out), (0, False))
        self.assertEqual(self.x.requests[0][2]['grant_type'], 'authorization_code')
        with open(env) as fh:
            self.assertEqual(fh.read(), 'XERO_CLIENT_ID=client-9\nXERO_REFRESH_TOKEN=refresh-1\n')
        self.assertEqual(stat.S_IMODE(os.stat(env).st_mode), 0o600)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=1).result
    print('== all tests passed' if result.wasSuccessful() else '== FAILED')
    sys.exit(0 if result.wasSuccessful() else 1)

#!/usr/bin/env python3
"""Tests for import-ledger: Xero's report "General Ledger Detail", from a small
Excel file made here. The company, its accounts and every amount are invented.

    python3 -I mappings/xero/tests/test_ledger_export.py
    SHEETS_AXI="npx -y -p gitsheets-axi@latest gitsheets-axi" python3 -I mappings/xero/tests/test_ledger_export.py
"""
import datetime
import decimal
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path[:0] = [HERE, os.path.join(KIT, 'sync'), os.path.join(KIT, 'mappings', 'xero')]
import fake_xero as fx  # noqa: E402
import ledger_export as le  # noqa: E402
import synclib as sl  # noqa: E402

for who in ('AUTHOR', 'COMMITTER'):
    os.environ[f'GIT_{who}_NAME'], os.environ[f'GIT_{who}_EMAIL'] = 'test', 'test@example.invalid'
B = 'mirror/xero'
LEDGER, EXPORTS = 'general-ledger-journals', 'general-ledger-exports'
COLUMNS = ['Date', 'Account Code', 'Source', 'Description', 'Journal ID', 'Debit', 'Credit', 'Running Balance', 'Shop']
TILL, SALES, KITES, WEAR = '- Till 1', '200 - Sales', '710 - Kites', '711 - Less Wear on Kites'
PERIOD = 'For the period January 1, 2026 to March 31, 2026'


def line(day, journal, account, debit=None, credit=None, source='Receive Money', **more):
    serial = (datetime.date.fromisoformat(day) - datetime.date(1899, 12, 30)).days
    return {'account': account, 'Date': str(serial), 'Journal ID': str(journal), 'Source': source, 'Debit': debit or '0',
            'Credit': credit or '0', 'Running Balance': '0', 'Account Code': account.split(' - ')[0] if ' - ' in account else None, **more}


def books():
    """Three journals: a sale split over two shops, one with no Source (as depreciation has none), and a small one."""
    return [line('2026-01-05', 7, TILL, debit='30.3000', Description='Kites & string'),
            line('2026-01-05', 7, SALES, credit='10.1', Shop='North'), line('2026-01-05', 7, SALES, credit='20.2000', Shop='South'),
            line('2026-02-28', 9, KITES, debit='1.5000', source=None), line('2026-02-28', 9, WEAR, credit='1.5000', source=None),
            line('2026-03-01', 12, TILL, debit='0.1'), line('2026-03-01', 12, SALES, credit='0.1', Shop='North')]


def report(lines, columns=COLUMNS, period=PERIOD, organisation='Example Kites', totals=None):
    """The rows of the report, grouped by account, each {header: text}. totals: {account: (debit, credit)} that are wrong on purpose."""
    D, out = decimal.Decimal, [{0: 'General Ledger Detail'}, {0: organisation}, {0: period}, {}, dict(enumerate(columns)), {}]

    def row(label, debit='0', credit='0'):
        return {0: label, **{columns.index(k): v for k, v in (('Debit', debit), ('Credit', credit), ('Journal ID', '0')) if k in columns[1:]}}
    for account in sorted({x['account'] for x in lines}):
        mine = [x for x in lines if x['account'] == account]
        net = sum(D(x['Debit']) - D(x['Credit']) for x in mine)
        sums = (totals or {}).get(account) or (str(max(net, D(0))), str(max(-net, D(0))))
        out += [{0: account}, row('Opening Balance'), *({columns.index(k): v for k, v in x.items() if k in columns and v} for x in mine),
                {0: f'Total {account}', columns.index('Debit'): '0'}, row('Net movement', *sums), row('Closing Balance', *sums), {}]
    return [*out, row('Total')]


def xlsx(path, rows):
    """An Excel file with those rows: text as shared strings, numbers as they are written."""
    strings, body = {}, []
    for n, row in enumerate(rows, 1):
        cells = []
        for i, v in sorted(row.items()):
            number = v.replace('.', '', 1).lstrip('-').isdigit()
            value = v if number else strings.setdefault(v, len(strings))
            cells.append(f'<c r="{chr(65 + i)}{n}"' + ('' if number else ' t="s"') + f'><v>{value}</v></c>')
        body.append(f'<row r="{n}">{"".join(cells)}<c r="Z{n}" s="1"/></row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, 'w') as z:
        for name, text in (('xl/workbook.xml', f'<workbook {ns}><workbookPr/></workbook>'),
                           ('xl/sharedStrings.xml', f'<sst {ns}>' + ''.join(f'<si><t>{escape(s)}</t></si>' for s in strings) + '</sst>'),
                           ('xl/worksheets/sheet1.xml', f'<worksheet {ns}><sheetData>{"".join(body)}</sheetData></worksheet>')):
            z.writestr(zipfile.ZipInfo(name), text)  # no time of day: the same rows are the same file
    return path


class Ledger(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.repo = os.path.join(self.tmp, 'repo')
        subprocess.run(['git', 'init', '-q', '-b', 'data', self.repo], check=True)
        self.run_py('sync/run.py', 'init-mirror', 'xero', self.repo)

    def run_py(self, script, *args, code=0, **env):
        r = subprocess.run([sys.executable, '-I', os.path.join(KIT, script), *args], capture_output=True, text=True,
                           env={**{k: v for k, v in os.environ.items() if not k.startswith('XERO_')}, **env})
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def file(self, lines, name='export.xlsx', **how):
        return xlsx(os.path.join(self.tmp, name), report(lines, **how))

    def load(self, path, *args, code=0):
        before = sl.rev(self.repo, B)
        out = self.run_py('mappings/xero/xero_sync.py', 'import-ledger', self.repo, '--branch', B, '--file', path, *args, code=code)
        if code:
            self.assertEqual(sl.rev(self.repo, B), before)
            self.assertIn('nothing was written', out)
        return out

    def commits(self):
        return int(sl.git(self.repo, 'rev-list', '--count', B))

    def held(self):
        return dict(sl.Tree(self.repo, B).sheet_files(LEDGER))

    def test_one_record_per_journal(self):
        path = self.file(books())
        self.assertIn(f'{LEDGER}: read 3, added 3', self.load(path))
        held = self.held()
        self.assertEqual(sorted(held), [f'{LEDGER}/2026/01/7.toml', f'{LEDGER}/2026/02/9.toml', f'{LEDGER}/2026/03/12.toml'])
        self.assertEqual(held[f'{LEDGER}/2026/01/7.toml'], {
            'JournalID': '7', 'Date': '2026-01-05', 'Source': 'Receive Money', 'date_year': '2026', 'date_month': '01', 'JournalLines': [
                {'Account': TILL, 'Description': 'Kites & string', 'Debit': '30.3000', 'Credit': '0'},
                {'Account': SALES, 'AccountCode': '200', 'Debit': '0', 'Credit': '10.1', 'OtherColumns': {'Shop': 'North'}},
                {'Account': SALES, 'AccountCode': '200', 'Debit': '0', 'Credit': '20.2000', 'OtherColumns': {'Shop': 'South'}}]})
        # A line with no Source is a posting, and the record has no Source.
        wear = held[f'{LEDGER}/2026/02/9.toml']
        self.assertEqual(('Source' in wear, [x['Account'] for x in wear['JournalLines']]), (False, [KITES, WEAR]))
        # The mirror says what the sheet was made from.
        with open(path, 'rb') as fh:
            data = fh.read()
        (about,) = sl.Tree(self.repo, B).sheet(EXPORTS)
        self.assertEqual(about, {
            'sha256': hashlib.sha256(data).hexdigest(), 'file': 'export.xlsx', 'bytes': len(data), 'report': 'General Ledger Detail',
            'obtained': 'exported by a person from Xero\'s screens; not read from the API', 'organisation': 'Example Kites',
            'period_from': '2026-01-01', 'period_to': '2026-03-31', 'columns': COLUMNS, 'journals': 3, 'lines': 7})
        self.assertIn('Not read from the API', sl.git(self.repo, 'log', '-1', '--format=%B', B).decode())
        self.assertIn(f'{LEDGER}: 3 records, all valid', self.run_py('sync/run.py', 'validate', 'xero', self.repo, '--ref', B))
        # The same file again, also under another name, is no commit.
        self.assertIn('nothing changed', self.load(path))
        os.rename(path, path + '.copy.xlsx')
        self.assertIn('nothing changed', self.load(path + '.copy.xlsx'))
        self.assertEqual(self.commits(), 2)

    def test_columns_in_any_order(self):
        self.load(self.file(books()))
        before = self.held()
        mixed = ['Shop', 'Credit', 'Journal ID', 'Description', 'Date', 'Running Balance', 'Debit', 'Source', 'Account Code']
        self.assertIn(f'{LEDGER}: read 3, added 0, changed 0', self.load(self.file(books(), 'mixed.xlsx', columns=mixed)))
        self.assertEqual(self.held(), before)

    def test_a_missing_column_is_named(self):
        for missing in le.ESSENTIAL:
            columns = [c for c in COLUMNS if c != missing]
            rows = report(books()) if missing in ('Debit', 'Credit') else report(books(), columns=columns)
            if missing in ('Debit', 'Credit'):
                del rows[4][COLUMNS.index(missing)]
            self.assertIn(f'the export has no column {missing}: tick it', self.load(xlsx(os.path.join(self.tmp, 'm.xlsx'), rows), code=1))

    def test_what_does_not_add_up_is_refused(self):
        bad = books()
        bad[0]['Debit'] = '30.31'
        self.assertIn('journal 7 does not balance: its debits less its credits are 0.01', self.load(self.file(bad), code=1))
        self.assertIn(f'{TILL}: its lines add up to 30.4000 but the report says 30.5', self.load(self.file(books(), totals={TILL: ('30.5', '0')}), code=1))
        # Three times a tenth is exact: no float came near it.
        tenths = [*(line('2026-01-02', 3, TILL, debit='0.1') for _ in range(3)), line('2026-01-02', 3, SALES, credit='0.3')]
        self.load(self.file(tenths))

    def test_rows_it_does_not_know_are_refused(self):
        def changed(change):
            rows = report(books())
            change(rows)
            return self.load(xlsx(os.path.join(self.tmp, 'c.xlsx'), rows), code=1)
        first = next(i for i, r in enumerate(report(books())) if r.get(4) == '12')
        self.assertIn(f'row {first + 1} is a posting with no Journal ID', changed(lambda r: r[first].pop(4)))
        self.assertIn(f'row {first + 1} is neither a posting nor a total', changed(lambda r: r[first].update({0: '1 March'})))
        self.assertIn(f'row {first + 1} has an amount that is not a number', changed(lambda r: r[first].update({5: 'ten'})))
        self.assertIn(f'row {first + 1} has a value in a column with no header', changed(lambda r: r[first].update({11: 'x'})))
        self.assertIn('journal 12 has lines of more than one date or source', changed(lambda r: r[first].update({2: 'Spend Money'})))
        self.assertIn('the file is cut short', changed(lambda r: r.__delitem__(slice(-5, None))))
        self.assertIn('under no account', changed(lambda r: r.pop(6)))
        self.assertIn('two columns are called Source', changed(lambda r: r[4].update({8: 'Source'})))
        self.assertIn('outside the report\'s period', self.load(self.file(books(), period='1 January 2026 to 28 February 2026'), code=1))
        with open(os.path.join(self.tmp, 'report.pdf'), 'wb') as fh:
            fh.write(b'%PDF-1.7')
        self.assertIn('not an Excel file', self.load(fh.name, code=1))

    def test_a_period_it_cannot_read_is_asked_for(self):
        path = self.file(books(), period='Quarter 1')
        self.assertIn('give it with --from and --to', self.load(path, code=1))
        self.load(path, '--from', '2026-01-01', '--to', '2026-03-31')
        for text, want in (('For the period 1 Jan 2026 to 31 Dec 2026', ('2026-01-01', '2026-12-31')), ('February 30, 2026 to May 1, 2026', None)):
            self.assertEqual(le._period(text), want)

    def test_a_longer_export_adds_its_new_journals(self):
        self.load(self.file(books()))
        more = [*books(), line('2026-04-02', 15, TILL, debit='4'), line('2026-04-02', 15, SALES, credit='4', Shop='East')]
        longer = self.file(more, 'longer.xlsx', period='For the period January 1, 2026 to April 30, 2026')
        self.assertIn('dry run', self.load(longer, '--dry-run'))
        self.assertEqual(self.commits(), 2)
        self.assertIn(f'{LEDGER}: read 4, added 1, changed 0, moved 0', self.load(longer))
        touched = sl.git(self.repo, 'diff', '--name-status', f'{B}~1', B, '--', LEDGER).decode()
        self.assertEqual(touched, f'A\t{LEDGER}/2026/04/15.toml\n')
        self.assertEqual(len(sl.Tree(self.repo, B).sheet(EXPORTS)), 2)
        # The shorter one again changes nothing: what is after its period is not missing from it.
        self.assertIn('nothing changed', self.load(self.file(books())))

    def test_a_difference_is_reported_and_waits_for_replace(self):
        self.load(self.file(books()))
        # A document edited in Xero: journal 12 is gone and 14 is in its place. Journal 7 has another description and day.
        new = [x for x in books() if x['Journal ID'] != '12']
        for x in new[:3]:
            x['Date'] = str(int(x['Date']) + 31)
        new[0]['Description'] = 'Kites'
        new += [line('2026-02-01', 14, TILL, debit='0.2'), line('2026-02-01', 14, SALES, credit='0.2', Shop='North')]
        path = self.file(new, 'new.xlsx', period='January 1, 2026 to March 31, 2026')
        out = self.load(path, code=1)
        self.assertIn('1 journal(s) the mirror holds are different in the export: 7\n', out)
        self.assertIn('in Date (1), Description (1)', out)
        self.assertIn('1 journal(s) the mirror holds in this period are not in the export: 12\n', out)
        out = self.load(path, '--replace')
        self.assertIn(f'{LEDGER}: read 3, added 1, changed 0, moved 1, no longer returned 1 (1 removed, 0 kept)', out)
        self.assertEqual(sorted(self.held()), [f'{LEDGER}/2026/02/{n}.toml' for n in (14, 7, 9)])
        # Outside the export's period nothing is taken out.
        self.load(self.file([line('2026-03-01', 20, TILL, debit='1'), line('2026-03-01', 20, SALES, credit='1')],
                            'march.xlsx', period='March 1, 2026 to March 31, 2026'), '--replace')
        self.assertEqual(len(self.held()), 4)
        self.run_py('sync/run.py', 'validate', 'xero', self.repo, '--ref', B)

    def test_another_organisation(self):
        self.load(self.file(books()))
        self.assertIn('another organisation', self.load(self.file(books(), 'other.xlsx', organisation='Example Boats'), code=1))

    def test_beside_the_api(self):
        x = fx.FakeXero()
        self.addCleanup(x.close)
        env = os.path.join(self.tmp, 'xero.env')
        with open(env, 'w', opener=lambda p, f: os.open(p, f, 0o600)) as fh:
            fh.write('XERO_CLIENT_ID=client-1\nXERO_REFRESH_TOKEN=refresh-0\nXERO_TENANT_ID=tenant-1\n')

        def sync(*args):
            return self.run_py('sync/run.py', 'mirror', 'xero', self.repo, '--', '--env-file', env, *args, XERO_API_URL=x.url, XERO_IDENTITY_URL=x.url)
        self.load(self.file(books()))
        before = self.held()
        self.assertNotIn('general-ledger', sync())
        self.assertFalse(x.gets('GeneralLedgerDetail'))
        self.assertIn('nothing changed', sync('--full', '--remove'))
        self.assertEqual(self.held(), before)
        self.assertIn('nothing changed', self.load(self.file(books())))
        self.assertIn('another organisation', self.load(self.file(books(), organisation='Example Boats'), code=1))
        self.run_py('sync/run.py', 'validate', 'xero', self.repo, '--ref', B)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=1).result
    print('== all tests passed' if result.wasSuccessful() else '== FAILED')
    sys.exit(0 if result.wasSuccessful() else 1)

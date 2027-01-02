"""Reading Xero's report "General Ledger Detail", exported to Excel by a person
(specs/sync-modules.md, *The Xero module*; how to export it: README.md).

    read_export       the file's bytes as an Export: its journals, checked, and
                      what the report says of itself
    compare           an export's journals against the ones the mirror holds

The report is a list of accounts. Each has a row with its name alone, an opening
balance, one row per posting, and its totals. This turns it round: one record
per journal, with its lines. Standard library only. No amount is ever a float.
"""
import collections
import dataclasses
import datetime
import decimal
import hashlib
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from synclib import SyncError

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
# Xero's own columns, and the field each becomes. Any other is a tracking
# category, or one Xero added since, and is kept under its header.
JOURNAL_FIELDS = {'Journal ID': 'JournalID', 'Date': 'Date', 'Source': 'Source'}
LINE_FIELDS = {'Account': 'AccountName', 'Account Code': 'AccountCode', 'Account Type': 'AccountType', 'Description': 'Description',
               'Invoice Number': 'InvoiceNumber', 'Reference': 'Reference', 'Debit': 'Debit', 'Credit': 'Credit', 'Gross': 'Gross',
               'Net': 'Net', 'Tax': 'Tax', 'Tax Rate': 'TaxRate', 'Tax Rate Name': 'TaxRateName', 'Related account': 'RelatedAccount'}
LEFT_OUT = 'Running Balance'
ESSENTIAL = ('Date', 'Source', 'Journal ID', 'Debit', 'Credit')
KNOWN = {*JOURNAL_FIELDS, *LINE_FIELDS, LEFT_OUT}
NET = 'Net movement'
TOTALS = ('Opening Balance', NET, 'Closing Balance', 'Total')
MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']


@dataclasses.dataclass
class Export:
    journals: list
    about: dict        # the record of the export itself
    first: str         # the report's period, as ISO dates
    last: str


# -------------------------------------------------------------------- xlsx ----

def _text(el):
    """The text of a string item, without the reading aids (rPh) beside it."""
    return ''.join(t.text or '' for t in [*el.findall(NS + 't'), *el.findall(f'{NS}r/{NS}t')])


def _rows(data):
    """The rows of the only worksheet that are not empty, each as (row number,
    {column letters: text}), and the day Excel's day numbers count from. A number
    is the text the file holds, as it stands there."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            sheets = [n for n in names if re.fullmatch(r'xl/worksheets/[^/]+\.xml', n)]
            if len(sheets) != 1:
                raise SyncError(f'the file has {len(sheets)} worksheets, not the one Xero exports; nothing was written')
            strings = []
            if 'xl/sharedStrings.xml' in names:
                strings = [_text(si) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall(NS + 'si')]
            props = ET.fromstring(z.read('xl/workbook.xml')).find(NS + 'workbookPr')
            mac = props is not None and props.get('date1904') in ('1', 'true')
            rows = []
            with z.open(sheets[0]) as fh:
                for _event, el in ET.iterparse(fh):
                    if el.tag != NS + 'row':
                        continue
                    cells = {}
                    for c in el.findall(NS + 'c'):
                        v, kind = c.find(NS + 'v'), c.get('t')
                        if kind == 'inlineStr':
                            value = _text(c.find(NS + 'is'))
                        elif v is None or v.text is None:
                            continue
                        else:
                            value = strings[int(v.text)] if kind == 's' else v.text
                        if value.strip():
                            cells[re.match('[A-Z]+', c.get('r')).group()] = value
                    if cells:
                        rows.append((int(el.get('r')), cells))
                    el.clear()
            return rows, datetime.datetime(1904, 1, 1) if mac else datetime.datetime(1899, 12, 30)
    except (zipfile.BadZipFile, ET.ParseError, KeyError, IndexError, AttributeError, TypeError, ValueError):
        raise SyncError('this is not an Excel file (.xlsx) as Xero exports it; nothing was written')


def _column(letters):
    return len(letters), letters  # the order of columns: Z before AA


# ------------------------------------------------------------------ values ----

def _number(text):
    try:
        n = decimal.Decimal(text)
    except (decimal.InvalidOperation, TypeError):
        return None
    return n if n.is_finite() else None


def _amount(text, row):
    n = decimal.Decimal(0) if text is None else _number(text)
    if n is None:
        raise SyncError(f'row {row} has an amount that is not a number; nothing was written')
    return n


def _when(serial, epoch):
    """An Excel day number as ISO 8601; a fraction is a time of day, and is kept."""
    whole, part = divmod(serial, 1)
    at = epoch + datetime.timedelta(days=int(whole), seconds=round(part * 86400))
    return at.isoformat() if part else at.date().isoformat()


def _day(text):
    """The ISO date of "31 December 2027", "December 31, 2027" or a short form; None for other text."""
    words = re.findall(r'[A-Za-z]+|\d+', text)
    if len(words) != 3 or not words[2].isdigit() or len(words[2]) != 4:
        return None
    day, month = words[:2] if words[0].isdigit() else words[1::-1]
    found = [n for n, name in enumerate(MONTHS, 1) if len(month) >= 3 and name.startswith(month.lower())]
    if not found or not day.isdigit():
        return None
    try:
        return datetime.date(int(words[2]), found[0], int(day)).isoformat()
    except ValueError:
        return None


def _period(text):
    """(first, last) of "For the period January 1, 2026 to December 31, 2026", or None."""
    m = re.fullmatch(r'(?:for the period )?(.+?) to (.+)', text.strip(), re.I)
    days = m and (_day(m[1]), _day(m[2]))
    return days if days and all(days) else None


# ------------------------------------------------------------------ report ----

def _header(rows):
    """(index, {column letters: header}) of the header row."""
    for i, (_n, cells) in enumerate(rows):
        names = {c: ' '.join(v.split()) for c, v in cells.items()}
        if len(KNOWN & set(names.values())) >= 3:
            break
    else:
        raise SyncError('no header row with Xero\'s columns was found. Is this the report "General Ledger Detail"? Nothing was written')
    missing = [name for name in ESSENTIAL if name not in names.values()]
    if missing:
        raise SyncError(f'the export has no column {", ".join(missing)}: tick {"it" if len(missing) == 1 else "them"} under Columns in Xero '
                        'and export again; nothing was written')
    twice = [name for name, n in collections.Counter(names.values()).items() if n > 1]
    if twice:
        raise SyncError(f'two columns are called {", ".join(twice)}, and nothing tells them apart; nothing was written')
    return i, names


def _postings(rows, names, epoch):
    """[(row number, account, {header: text})] in the report's order. Every row
    must be one this knows, and every account must add up to its own total."""
    column = {name: c for c, name in names.items()}
    first = min(names, key=_column)
    out, account, net = [], None, None  # net: what the open account's lines add up to
    for n, cells in rows:
        label = ' '.join(cells[min(cells, key=_column)].split())
        serial = _number(cells.get(column['Date']))
        debit, credit = cells.get(column['Debit']), cells.get(column['Credit'])
        if set(cells) == {first}:
            if net is not None:
                raise SyncError(f'row {n}: {account} has no "{NET}" row to check its lines against; nothing was written')
            account, net = cells[first], decimal.Decimal(0)
        elif serial is not None:
            if net is None:
                raise SyncError(f'row {n} is under no account: group the report by Account Code & Name in Xero and export again; nothing was written')
            if set(cells) - set(names):
                raise SyncError(f'row {n} has a value in a column with no header; nothing was written')
            values = {name: cells[c] for c, name in names.items() if c in cells}
            if not re.fullmatch('0*[1-9][0-9]*', values.get('Journal ID', '')):
                raise SyncError(f'row {n} is a posting with no Journal ID; nothing was written')
            if debit is None and credit is None:
                raise SyncError(f'row {n} is a posting with no amount; nothing was written')
            net += _amount(debit, n) - _amount(credit, n)
            try:
                values['Date'] = _when(serial, epoch)
            except (OverflowError, ValueError):
                raise SyncError(f'row {n} has a date that cannot be read; nothing was written')
            out.append((n, account, values))
        elif label == NET and net is not None:
            want = _amount(debit, n) - _amount(credit, n)
            if net != want:
                raise SyncError(f'{account}: its lines add up to {net} but the report says {want} (row {n}); nothing was written')
            net = None
        elif not (label in TOTALS or label.startswith('Total ')) or cells.get(column['Journal ID'], '0') != '0':
            raise SyncError(f'row {n} is neither a posting nor a total this knows; nothing was written')
    if net is not None:
        raise SyncError(f'{account} has no "{NET}" row: the file is cut short; nothing was written')
    if not out:
        raise SyncError('the export holds no posting; nothing was written')
    return out


def _journals(postings, names):
    own = [name for name in names.values() if name not in KNOWN]
    grouped = collections.defaultdict(list)
    for posting in postings:
        grouped[posting[2]['Journal ID']].append(posting)
    out = []
    for number, lines in sorted(grouped.items(), key=lambda x: int(x[0])):
        if len({(v['Date'], v.get('Source')) for _n, _a, v in lines}) > 1:
            raise SyncError(f'journal {number} has lines of more than one date or source; nothing was written')
        off = sum(_amount(v.get('Debit'), n) - _amount(v.get('Credit'), n) for n, _a, v in lines)
        if off:
            raise SyncError(f'journal {number} does not balance: its debits less its credits are {off}. Export all accounts, with no filter; '
                            'nothing was written')
        record = {field: lines[0][2][name] for name, field in JOURNAL_FIELDS.items() if name in lines[0][2]}
        record['JournalLines'] = []
        for _n, account, v in lines:
            line = {'Account': account, **{field: v[name] for name, field in LINE_FIELDS.items() if name in v}}
            others = {name: v[name] for name in own if name in v}
            record['JournalLines'].append({**line, **({'OtherColumns': others} if others else {})})
        out.append(record)
    return out


def read_export(data, name, first=None, last=None):
    """data: the file's bytes. name: its name. first, last: the report's period,
    for a file that words it in a way this does not read."""
    rows, epoch = _rows(data)
    at, names = _header(rows)
    above = [cells[min(cells, key=_column)].strip() for _n, cells in rows[:at]]
    worded = next((t for t in above if _period(t)), None)
    if first is None:
        if worded is None:
            raise SyncError('the period in the report\'s heading could not be read: give it with --from and --to; nothing was written')
        first, last = _period(worded)
    heading = [t for t in above if t != worded]
    if len(heading) < 2:
        raise SyncError('the heading does not say which organisation the report is of; nothing was written')
    postings = _postings(rows[at + 1:], names, epoch)
    outside = [n for n, _a, v in postings if not first <= v['Date'][:10] <= last]
    if outside:
        raise SyncError(f'row {outside[0]} is dated outside the report\'s period, {first} to {last}; nothing was written')
    journals = _journals(postings, names)
    about = {'sha256': hashlib.sha256(data).hexdigest(), 'file': name, 'bytes': len(data),
             'obtained': 'exported by a person from Xero\'s screens; not read from the API',
             'report': heading[0], 'organisation': heading[1], 'period_from': first, 'period_to': last,
             'columns': [names[c] for c in sorted(names, key=_column)], 'journals': len(journals), 'lines': len(postings)}
    return Export(journals, about, first, last)


# -------------------------------------------------------------- comparison ----

def differing(a, b):
    """The fields in which two records of one journal differ, the lines taken in any order."""
    out = {f for f in ('Date', 'Source') if a.get(f) != b.get(f)}
    lines = [r['JournalLines'] for r in (a, b)]
    out |= {f for f in {f for rows in lines for x in rows for f in x}
            if collections.Counter(str(x.get(f)) for x in lines[0]) != collections.Counter(str(x.get(f)) for x in lines[1])}
    return out or {'JournalLines'}


def compare(export, held, same):
    """held: {journal id: record} in the mirror, without the fields its layout
    adds. Returns ({id: fields that differ}, [ids in the export's period that the
    export does not have]), each in the order of the numbers."""
    new = {r['JournalID']: r for r in export.journals}
    changed = {k: differing(held[k], r) for k, r in new.items() if k in held and not same(held[k], r)}
    gone = sorted((k for k, r in held.items() if k not in new and export.first <= r['Date'][:10] <= export.last), key=int)
    return changed, gone

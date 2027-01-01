"""Writing what an API returned to a mirror branch, for any module that reads
one (specs/sync-modules.md, *Raw mirrors*). Nothing here knows a vendor.

    mirror_value      a JSON value as TOML can hold it: the one conversion rule
    infer_schema      the JSON Schema of a sheet, from its records
    read_layout       the layout file: where each sheet's records are filed
    write_mirror      records of many sheets as one commit, or none
    validate_mirror   every record against its sheet's own schema
    Resume            finished reads kept between runs, so a stopped run goes on

Standard library only, with git and gitsheets-axi through synclib.
"""
import collections
import dataclasses
import datetime
import json
import os
import re
import shutil
import subprocess
import tomllib

import synclib as sl
from synclib import SyncError

STATE_SHEET = 'sync-collections'
UNIQUE = 'every id is at one path in its sheet'


# -------------------------------------------------------------- conversion ----

def _kind(v):
    if isinstance(v, bool):
        return 'boolean'
    return {int: 'number', float: 'number', str: 'string', list: 'array', dict: 'object'}[type(v)]


def mirror_value(value, changes=None, at=''):
    """The one conversion rule. A field whose value is null is left out, at any
    depth. A list that holds a null, or values of more than one kind, and a
    whole number too large to keep exactly, are kept as their JSON text.
    Everything else is kept as it is; 5.0 and 5 are one number. changes counts
    what the rule did, by field."""
    changes = collections.Counter() if changes is None else changes
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            where = f'{at}.{k}' if at else k
            if v is None:
                changes[f'{where} (null, left out)'] += 1
            else:
                out[k] = mirror_value(v, changes, where)
        return out
    if isinstance(value, list):
        if None in value or len({_kind(v) for v in value}) > 1:
            changes[f'{at} (list kept as JSON text)'] += 1
            return json.dumps(value, ensure_ascii=False)
        return [mirror_value(v, changes, at + '[]') for v in value]
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if type(value) is int and abs(value) >= 2**53:
        changes[f'{at} (number kept as JSON text)'] += 1
        return json.dumps(value)
    return value


def same_record(a, b):
    """Equal, or different only in the order of lists. An API may give the
    records inside a record, such as an invoice's payments, in another order
    each time; that is no change."""
    def ordered(v):
        if isinstance(v, dict):
            return {k: ordered(x) for k, x in v.items()}
        if isinstance(v, list):
            return sorted((ordered(x) for x in v), key=lambda x: json.dumps(x, sort_keys=True))
        return v
    return a == b or ordered(a) == ordered(b)


def infer_schema(values):
    """The JSON Schema every one of these values satisfies: the kinds seen, the
    fields every object has, and no other fields."""
    kinds = sorted({_kind(v) for v in values})
    schema = {'type': kinds[0] if len(kinds) == 1 else kinds}
    objects = [v for v in values if isinstance(v, dict)]
    if objects:
        fields = collections.defaultdict(list)
        for o in objects:
            for k, v in o.items():
                fields[k].append(v)
        required = sorted(k for k, v in fields.items() if len(v) == len(objects))
        if required:
            schema['required'] = required
        schema['additionalProperties'] = False
        schema['properties'] = {k: infer_schema(v) for k, v in sorted(fields.items())}
    items = [x for v in values if isinstance(v, list) for x in v]
    if items:
        schema['items'] = infer_schema(items)
    return schema


def _config(root, path, records):
    """A sheet config, as TOML text."""
    lines = []

    def table(name, value):
        lines.append(f'[{name}]')
        for k, v in value.items():
            if not isinstance(v, dict):
                lines.append(f'{_key(k)} = {json.dumps(v, ensure_ascii=False)}')
        lines.append('')
        for k, v in value.items():
            if isinstance(v, dict):
                table(f'{name}.{_key(k)}', v)
    table('gitsheet', {'root': root, 'path': path, **({'schema': infer_schema(records)} if records else {})})
    return '\n'.join(lines).encode()


def _key(k):
    return k if re.fullmatch(r'[A-Za-z0-9_-]+', k) else json.dumps(k, ensure_ascii=False)


# ------------------------------------------------------------------ layout ----

def default_path(key):
    return f'${{{{ {key} }}}}'


@dataclasses.dataclass
class Filing:
    """Where a sheet's records are filed. fields: {name: "<source field>:year"
    or ":month"}, facts taken from a date the vendor sent, stored on the record
    under that name so that the path can be made of them."""
    path: str
    fields: dict = dataclasses.field(default_factory=dict)


def read_layout(path, sheets):
    """{sheet: Filing} from a layout file: [sheets.<name>] with path and fields."""
    try:
        with open(path, 'rb') as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise SyncError(f'layout: {err}', 2)
    if set(data) - {'sheets'}:
        raise SyncError('layout: only [sheets.<name>] tables are allowed', 2)
    out = {}
    for name, entry in data.get('sheets', {}).items():
        if name not in sheets:
            raise SyncError(f'layout: this module has no sheet {name}', 2)
        fields = entry.get('fields', {}) if isinstance(entry, dict) else None
        if not isinstance(fields, dict) or set(entry) - {'path', 'fields'} or not isinstance(entry.get('path'), str):
            raise SyncError(f'layout: [sheets.{name}] takes path, a template, and fields, a table', 2)
        for f, source in fields.items():
            if not re.fullmatch(r'[a-z][a-z0-9_]*', f) or not re.fullmatch(r'[\w.]+:(year|month)', str(source)):
                raise SyncError(f'layout: {name}.{f} must be a lower-case name set to "<field>:year" or "<field>:month"', 2)
        out[name] = Filing(entry['path'], fields)
    return out


def date_part(value, part):
    """The UTC year or month (two digits) of a date as APIs write it: ISO 8601,
    or /Date(<milliseconds>+0000)/. "none" when there is no date."""
    if value in (None, ''):
        return 'none'
    m = re.fullmatch(r'/Date\((-?\d+)(?:[+-]\d{4})?\)/', str(value))
    iso = re.match(r'(\d{4})-(\d{2})-\d{2}(?:$|[T ][\d:.]+(?:Z|\+00:?00)?$)', str(value))
    if m:
        when = datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=int(m.group(1)))
        year, month = f'{when.year:04d}', f'{when.month:02d}'
    elif iso:
        year, month = iso.groups()
    else:
        raise SyncError('layout: a field a date part is taken from holds something that is not a UTC date')
    return year if part == 'year' else month


def _add_fields(record, fields, sheet, key):
    for name, source in fields.items():
        where, part = source.split(':')
        value = record
        for step in where.split('.'):
            value = value.get(step) if isinstance(value, dict) else None
        if name in record:
            raise SyncError(f'layout: {sheet} already has a field {name}')
        try:
            record = {**record, name: date_part(value, part)}
        except (SyncError, OverflowError):
            raise SyncError(f'{sheet}: record {record.get(key)} has no readable date in {where}, which its path needs; nothing was written')
    return record


# ----------------------------------------------------------------- writing ----

@dataclasses.dataclass
class Read:
    """What one collection answered. records is None when the API refused it.
    complete: every record it holds, not only what changed since a time."""
    sheet: str
    resource: str
    key: str
    records: list | None = None
    complete: bool = True
    http_status: int | None = None
    reason: str | None = None
    gone: list = dataclasses.field(default_factory=list)  # ids the vendor is known not to have any more


def read_state(repo, branch):
    """{sheet: its record in the state sheet} at the branch's tip."""
    return {r['sheet']: r for r in sl.Tree(repo, f'refs/heads/{branch}').sheet(STATE_SHEET)}


def _by_key(records, key, sheet):
    out = {}
    for r in records:
        if r.get(key) in (None, ''):
            raise SyncError(f'{sheet}: a record has no {key}; nothing was written')
        if str(r[key]) in out:
            raise SyncError(f'{sheet}: {r[key]} came twice in one pull; nothing was written')
        out[str(r[key])] = r
    return out


def write_mirror(repo, branch, reads, started, subject, default, layout=None, remove=False, dry_run=False):
    """Bring the branch up to what was read, as one commit on its tip; no commit
    when nothing changed. Returns (commit or None, report lines).

    default: {sheet: Filing} for a sheet the mirror does not have yet.
    layout: {sheet: Filing}, the whole layout, given to file the mirror anew;
    None keeps the layout the mirror has. In both, a sheet not named is filed
    by the vendor's id alone.
    remove: take out records a complete read did not return and lists as gone."""
    ref = f'refs/heads/{branch}'
    tip = sl.rev(repo, ref)
    if not tip:
        raise SyncError(f'no branch {branch} in the mirror; start one with init-mirror')
    sl.require_axi()
    tree = sl.Tree(repo, tip)
    if tree.sheet_config(STATE_SHEET) is None:
        raise SyncError(f'{branch} has no {STATE_SHEET} sheet; start the mirror with init-mirror')
    before = {r['sheet']: r for r in tree.sheet(STATE_SHEET)}
    files, upserts, expected, old_paths, rows, state, report = {}, {}, {}, {}, {}, {}, []
    keys = {r.sheet: r.key for r in reads}
    for r in reads:
        prior = before.get(r.sheet, {})
        cfg = tree.sheet_config(r.sheet)
        old_path = cfg['path'] if cfg else None
        old = Filing(old_path, prior.get('fields', {}))
        filing = old
        if layout is not None or not cfg:
            filing = (default if layout is None else layout).get(r.sheet, Filing(default_path(r.key)))
        refile = cfg is not None and filing != old
        rules = collections.Counter()
        incoming = _by_key([_add_fields(mirror_value(x, rules), filing.fields, r.sheet, r.key) for x in r.records or []], r.key, r.sheet)
        now = {'sheet': r.sheet, 'resource': r.resource, 'status': 'refused' if r.records is None else 'ok',
               'records': prior.get('records', 0)}
        if filing.fields and (cfg or r.records is not None):
            now['fields'] = filing.fields
        if r.records is None:
            now.update(http_status=r.http_status, reason=r.reason)
            report.append(f'{r.sheet}: REFUSED, HTTP {r.http_status} ({r.reason}); the mirror keeps {now["records"]} record(s)')
        state[r.sheet] = now
        if r.records is None and not refile:
            continue
        held = {}
        if cfg and (incoming or r.complete or refile):
            for p, rec in tree.sheet_files(r.sheet):
                k = str(rec.get(r.key))
                if k in held:
                    raise SyncError(f'{r.sheet}: {k} is at two paths in the mirror; nothing was written')
                if refile:
                    rec = _add_fields({f: v for f, v in rec.items() if f not in old.fields}, filing.fields, r.sheet, r.key)
                held[k] = (p, rec)
        changed = [k for k, rec in incoming.items() if k not in held or not same_record(held[k][1], rec)]
        missing = set(held) - set(incoming) if r.complete and r.records is not None else set()
        gone = missing & set(r.gone) if remove else set()
        merged = {k: rec for k, (_p, rec) in held.items() if k not in gone}
        merged.update({k: incoming[k] for k in changed})
        if merged or held:
            now['records'] = len(merged)
        note = '' if r.complete else ' (changes only)'
        if missing:
            note += f', no longer returned {len(missing)} ({len(gone)} removed, {len(missing) - len(gone)} kept)'
        if refile:
            note += ', filed by a new layout'
        rows[r.sheet] = _Row(len(incoming), {k for k in changed if k not in held}, {k for k in changed if k in held}, set(), note)
        report.append(rows[r.sheet])
        report += [f'  {field}: {n}' for field, n in sorted(rules.items()) if 'null' not in field]
        if cfg and not (changed or refile or gone):
            continue
        files[f'.gitsheets/{r.sheet}.toml'] = _config(r.sheet, filing.path, list(merged.values()))
        leave = held if refile else [k for k in [*changed, *gone] if k in held]
        files.update({held[k][0]: None for k in leave})
        upserts[r.sheet] = list(merged.values()) if refile else [incoming[k] for k in changed]
        expected[r.sheet] = merged
        old_paths[r.sheet] = {k: held[k][0] for k in (held if refile else changed) if k in held and k in merged}
    strip = ('read_through',)
    same = all({k: v for k, v in before.get(s, {}).items() if k not in strip} == now for s, now in state.items())
    if not files and same:
        _verify(tree, {}, keys)
        return None, _lines(rows, report) + [UNIQUE, 'nothing changed']
    for s, now in state.items():
        if now['status'] == 'ok':
            now['read_through'] = started
        elif 'read_through' in before.get(s, {}):
            now['read_through'] = before[s]['read_through']

    base = sl.commit_tree(repo, sl.write_tree(repo, tip, files), [tip], 'staged\n')
    with sl.temp_branch(repo, base) as stage:
        for sheet, records in upserts.items():
            sl.upsert(repo, stage, sheet, records, 'staged')
        sl.upsert(repo, stage, STATE_SHEET, list(state.values()), 'staged')
        new = sl.rev(repo, f'refs/heads/{stage}', 'tree')
    paths = _verify(sl.Tree(repo, new), expected, keys)
    for sheet, old in old_paths.items():
        rows[sheet].moved = {k for k, p in old.items() if paths[sheet][k] != p}
    report = _lines(rows, report) + [_total(rows), UNIQUE]
    if dry_run:
        return None, report + ['dry run: nothing was written']
    refused = [f'{s}: refused, HTTP {n["http_status"]}' for s, n in state.items() if n['status'] == 'refused']
    message = '\n'.join([subject, '', _total(rows), '', *(rows[s].text(s) for s in upserts), *refused, ''])
    commit = sl.commit_tree(repo, new, [tip], message)
    sl.move_branch(repo, branch, commit, tip)
    return commit, report + [f'{branch} at {commit}']


@dataclasses.dataclass
class _Row:
    """What a sync did to one sheet. A record that moved is not also counted as changed."""
    read: int
    added: set
    updated: set
    moved: set
    note: str

    def text(self, sheet):
        return f'{sheet}: read {self.read}, added {len(self.added)}, changed {len(self.updated - self.moved)}, ' \
               f'moved {len(self.moved)}{self.note}'


def _lines(rows, report):
    names = {id(row): sheet for sheet, row in rows.items()}
    return [x if isinstance(x, str) else x.text(names[id(x)]) for x in report]


def _total(rows):
    added, moved = (sum(len(getattr(r, f)) for r in rows.values()) for f in ('added', 'moved'))
    return f'total: {added} added, {sum(len(r.updated - r.moved) for r in rows.values())} changed, {moved} moved'


def _verify(tree, expected, keys):
    """Read back every sheet: no id is at two paths, and a sheet that was
    written holds the records it should. Returns {sheet: {id: path}}."""
    paths = {}
    for sheet, key in keys.items():
        got, paths[sheet] = {}, {}
        for path, rec in tree.sheet_files(sheet):
            k = str(rec.get(key))
            if k in got:
                raise SyncError(f'{sheet}: {k} is at two paths; nothing was written')
            got[k], paths[sheet][k] = rec, path
        want = expected.get(sheet)
        if want is None:
            continue
        if len(got) < len(want):
            raise SyncError(f'{sheet}: {len(want) - len(got)} record(s) share a path with another; its path template '
                            'must give every record a path of its own; nothing was written')
        bad = sorted({f for k in want for f in {*want[k], *got.get(k, {})} if want[k].get(f) != got.get(k, {}).get(f)})
        if bad:
            raise SyncError(f'{sheet}: what was written does not read back the same in {", ".join(bad)}; nothing was written')
    return paths


# -------------------------------------------------------------- validation ----

def validate_mirror(repo, branch, keys):
    """Check every sheet's records against the schema in its own config, with
    gitsheets, and that no key is on two paths. Returns (lines, all good)."""
    tree = sl.Tree(repo, f'refs/heads/{branch}')
    lines, good = [], True
    for sheet in tree.sheet_names():
        records = tree.sheet(sheet)
        key = keys.get(sheet)
        problem = None
        if key and len({str(r.get(key)) for r in records}) != len(records):
            problem = f'{key} is not unique'
        elif records and 'schema' not in tree.sheet_config(sheet):
            problem = 'the sheet has no schema'
        else:
            r = subprocess.run(sl.axi() + ['--branch', branch, 'check', sheet], cwd=repo, capture_output=True, text=True)
            if r.returncode or f'records: {len(records)}' not in r.stdout.splitlines():
                # The tool's own message can quote a value, so only its code is shown.
                code = re.search(r'^code: (\S+)', r.stdout, re.M)
                problem = f'not valid ({code.group(1) if code else "gitsheets-axi reads another number of records"})'
        good = good and not problem
        lines.append(f'{sheet}: {len(records)} records, {problem or "all valid"}')
    return lines, good


# ------------------------------------------------------------------ resume ----

class Resume:
    """Reads that finished, kept in the repository's git folder until the run
    that needed them ends, so a stopped run does not ask for them again. They
    are used again only at the same branch tip with the same options."""

    def __init__(self, repo, name, tip, options, started):
        common = sl.git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir').decode().strip()
        self.dir = os.path.join(common, 'sync', re.sub(r'[^A-Za-z0-9._-]', '-', name))
        want = {'tip': tip, 'options': options}
        state = self._load('run')
        self.resumed = bool(state) and {k: state.get(k) for k in want} == want
        self.started = state['started'] if self.resumed else started
        if not self.resumed:
            self.clear()
            os.makedirs(self.dir, mode=0o700)
            self._save('run', {**want, 'started': started})

    def _load(self, name):
        try:
            with open(os.path.join(self.dir, name + '.json')) as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _save(self, name, value):
        path = os.path.join(self.dir, name + '.json')
        with open(path + '.tmp', 'w', opener=lambda p, f: os.open(p, f, 0o600)) as fh:
            json.dump(value, fh)
        os.replace(path + '.tmp', path)

    def get(self, sheet):
        d = self._load('read-' + sheet)
        return Read(**d) if d else None

    def put(self, read):
        """A refusal is not kept: the next run asks again."""
        if read.records is not None:
            self._save('read-' + read.sheet, dataclasses.asdict(read))

    def clear(self):
        shutil.rmtree(self.dir, ignore_errors=True)

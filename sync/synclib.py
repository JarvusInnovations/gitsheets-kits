"""The shared library for sync modules (specs/sync-modules.md).

Standard library only (Python 3.11+), plus the tools the kit already uses: git
and gitsheets-axi (set SHEETS_AXI to override). Nothing here reads a
credential: a manifest names its credentials, and only the module's own
commands read them.

    manifests     load_manifest, find_module, validate_schema
    git           Tree, rev, temp_branch, write_tree, init_mirror, reconcile_commit
    sources       declared_ref, render_declaration, standing_at, read_state, render_state,
                  states_in, read_import, render_import
    references    Ref, parse_ref, format_ref, Resolver, references_in
    checks        check_lineage, check_references, check_claims
    paging        stub_get, fetch_pages
    gitsheets     require_axi, upsert, delete, fresh_rollups
"""
import contextlib
import dataclasses
import itertools
import json
import os
import re
import shlex
import subprocess
import tempfile
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
SCHEMA_PATH = os.path.join(HERE, 'module.schema.json')
MANIFEST = 'module.toml'
SOURCES_DIR = '.gitsheets/sources'   # gitsheets' own declarations
STATE_DIR = '.sync'                  # the kit's state, which gitsheets does not read
IMPORTS_DIR = '.sync/imports'
TRAILER = 'Reconciled'
TMP_PREFIX = 'sync-tmp/'


class SyncError(Exception):
    """A failure the runner reports. code is the runner's exit code."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


# ------------------------------------------------------------------ schema ----

def validate_schema(value, schema, root=None, at='$'):
    """The JSON Schema keywords module.schema.json uses: type, const, enum,
    pattern, minLength, minItems, required, properties, additionalProperties,
    items, $ref (local), allOf, if/then/else and not. Returns a list of
    messages, empty when the value conforms."""
    root = schema if root is None else root
    errs = []
    if '$ref' in schema:
        node = root
        for part in schema['$ref'].lstrip('#/').split('/'):
            node = node[part]
        return validate_schema(value, node, root, at)
    types = {'object': dict, 'array': list, 'string': str, 'boolean': bool}
    t = schema.get('type')
    if t == 'integer':
        if not isinstance(value, int) or isinstance(value, bool):
            return [f'{at}: is not of type integer']
    elif t and not isinstance(value, types[t]):
        return [f'{at}: is not of type {t}']
    if 'const' in schema and value != schema['const']:
        errs.append(f'{at}: must be {json.dumps(schema["const"])}')
    if 'enum' in schema and value not in schema['enum']:
        errs.append(f'{at}: must be one of {", ".join(json.dumps(e) for e in schema["enum"])}')
    if isinstance(value, str):
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            errs.append(f'{at}: {json.dumps(value)} does not match {schema["pattern"]}')
        if len(value) < schema.get('minLength', 0):
            errs.append(f'{at}: is too short')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            errs.append(f'{at}: needs at least {schema["minItems"]} item(s)')
        if 'items' in schema:
            for i, v in enumerate(value):
                errs += validate_schema(v, schema['items'], root, f'{at}[{i}]')
    if isinstance(value, dict):
        for k in schema.get('required', []):
            if k not in value:
                errs.append(f'{at}: {k} is required')
        props = schema.get('properties', {})
        for k, v in value.items():
            if k in props:
                errs += validate_schema(v, props[k], root, f'{at}.{k}')
            elif schema.get('additionalProperties') is False:
                errs.append(f'{at}: {k} is not allowed')
    for sub in schema.get('allOf', []):
        errs += validate_schema(value, sub, root, at)
    if 'if' in schema:
        branch = 'then' if not validate_schema(value, schema['if'], root, at) else 'else'
        if branch in schema:
            errs += validate_schema(value, schema[branch], root, at)
    if 'not' in schema and not validate_schema(value, schema['not'], root, at):
        errs.append(f'{at}: must not match {json.dumps(schema["not"])}')
    return errs


# --------------------------------------------------------------- manifests ----

@dataclasses.dataclass
class Manifest:
    data: dict
    dir: str

    id = property(lambda self: self.data['id'])
    direction = property(lambda self: self.data['direction'])
    system = property(lambda self: self.data.get('system'))
    commands = property(lambda self: self.data['commands'])
    mirror = property(lambda self: self.data['mirror'])
    produces = property(lambda self: self.data.get('map', {}).get('produces', []))
    consumes = property(lambda self: self.data.get('map', {}).get('consumes', []))

    @property
    def added(self):
        """The fields the mapping gained after records were first brought in with it, as <sheet>.<field>."""
        return sorted(f'{p["sheet"]}.{f}' for p in self.produces for f in p.get('added', ()))

    @property
    def sheets(self):
        return {s['name']: s for s in self.mirror['sheets']}

    def key_of(self, sheet):
        return self.sheets.get(sheet, {}).get('key', 'id')

    def command(self, step):
        """The argument list of a step, its first item made absolute."""
        if step not in self.commands:
            raise SyncError(f'{self.id}: no {step} command', 2)
        cmd = list(self.commands[step])
        cmd[0] = os.path.join(self.dir, cmd[0])
        return cmd

    @property
    def mirror_branch(self):
        return self.mirror.get('branch') or f'mirror/{self.id}'


def module_dirs():
    paths = [p for p in os.environ.get('SYNC_MODULES_PATH', '').split(':') if p]
    return paths + [os.path.join(KIT, 'mappings')]


def find_module(module_id):
    for base in module_dirs():
        d = os.path.join(base, module_id)
        if os.path.isfile(os.path.join(d, MANIFEST)):
            return d
    raise SyncError(f'no module {module_id} (looked in {", ".join(module_dirs())})', 2)


def load_manifest(module_or_dir):
    """Load and check a manifest: by module id, or by its directory or file."""
    if os.path.isdir(module_or_dir):
        d = module_or_dir
    elif os.path.isfile(module_or_dir):
        d = os.path.dirname(os.path.abspath(module_or_dir))
    else:
        d = find_module(module_or_dir)
    d = os.path.abspath(d)
    path = os.path.join(d, MANIFEST)
    try:
        with open(path, 'rb') as fh:
            data = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise SyncError(f'{path}: {err}', 2)
    with open(SCHEMA_PATH) as fh:
        schema = json.load(fh)
    errs = validate_schema(data, schema)
    if not errs and data['id'] != os.path.basename(d):
        errs.append(f'$.id: {data["id"]} is not the directory name {os.path.basename(d)}')
    # The schema says so too; the library holds it whatever the schema says.
    if data.get('direction') == 'pull' and 'push' in (data.get('commands') or {}):
        errs.append('$.commands: a pull module has no push command')
    if not errs:
        for step, cmd in data['commands'].items():
            if not os.path.isfile(os.path.join(d, cmd[0])):
                errs.append(f'$.commands.{step}: no file {cmd[0]} in the module')
    if errs:
        raise SyncError(f'{path} does not conform to sync/module.schema.json:\n  ' + '\n  '.join(errs), 2)
    return Manifest(data, d)


# --------------------------------------------------------------------- git ----

def git(repo, *args, input=None, env=None, check=True):
    r = subprocess.run(['git', '-C', repo, *args], input=input, capture_output=True,
                       env={**os.environ, **(env or {})})
    if check and r.returncode != 0:
        raise SyncError(f'git {" ".join(args[:2])}: {r.stderr.decode().strip()}')
    return r.stdout


def rev(repo, ref, kind='commit'):
    """The full id a ref names, or None."""
    r = subprocess.run(['git', '-C', repo, 'rev-parse', '--verify', '--quiet', f'{ref}^{{{kind}}}'],
                       capture_output=True, text=True)
    return r.stdout.strip() or None


def is_ancestor(repo, a, b):
    return subprocess.run(['git', '-C', repo, 'merge-base', '--is-ancestor', a, b],
                          capture_output=True).returncode == 0


class Tree:
    """A commit's or tree's files, read from git objects: no working tree is read
    and nothing is written."""

    def __init__(self, repo, treeish, prefix=''):
        self.repo = repo
        self.id = treeish
        self.blobs = {}
        lead = prefix.rstrip('/') + '/' if prefix else ''
        r = subprocess.run(['git', '-C', repo, 'ls-tree', '-r', '-z', '--full-tree', treeish], capture_output=True)
        if r.returncode != 0:
            if prefix:
                return  # the folder is not in that commit
            raise SyncError(f'not a tree or commit in {repo}: {treeish}')
        for item in r.stdout.split(b'\0'):
            if not item:
                continue
            meta, path = item.split(b'\t', 1)
            _mode, kind, sha = meta.split()
            if kind == b'blob':
                self.blobs[lead + path.decode()] = sha.decode()

    def has(self, path):
        return path in self.blobs

    def read(self, paths):
        """The contents of these files, as text, in the same order."""
        if not paths:
            return []
        out = git(self.repo, 'cat-file', '--batch', input=''.join(self.blobs[p] + '\n' for p in paths).encode())
        texts, i = [], 0
        for _ in paths:
            nl = out.index(b'\n', i)
            size = int(out[i:nl].split()[2])
            texts.append(out[nl + 1:nl + 1 + size].decode('utf-8'))
            i = nl + 1 + size + 1
        return texts

    def sheet_names(self):
        return sorted(p[len('.gitsheets/'):-len('.toml')] for p in self.blobs
                      if re.fullmatch(r'\.gitsheets/[^/]+\.toml', p))

    def sheet_config(self, name):
        cfg = f'.gitsheets/{name}.toml'
        if cfg not in self.blobs:
            return None
        return tomllib.loads(self.read([cfg])[0]).get('gitsheet', {})

    def sheet_root(self, name):
        cfg = self.sheet_config(name)
        if cfg is None:
            return None
        root = cfg.get('root', '.').strip('/')
        return '' if root in ('', '.') else root

    def sheet_files(self, name):
        """[(path, record)] of a sheet's TOML records, in sorted path order; []
        when the tree has no config for it."""
        root = self.sheet_root(name)
        if root is None:
            return []
        prefix = root + '/' if root else ''
        paths = sorted(p for p in self.blobs
                       if p.startswith(prefix) and p.endswith('.toml') and not p.startswith('.gitsheets/'))
        return list(zip(paths, (tomllib.loads(t) for t in self.read(paths))))

    def sheet(self, name):
        return [r for _p, r in self.sheet_files(name)]


_tmp = itertools.count()


@contextlib.contextmanager
def temp_branch(repo, commit):
    """A branch pointing at a commit, for tools that read by branch name only,
    deleted afterwards."""
    name = f'{TMP_PREFIX}{os.getpid()}-{next(_tmp)}'
    git(repo, 'update-ref', f'refs/heads/{name}', commit, '0' * 40)
    try:
        yield name
    finally:
        git(repo, 'update-ref', '-d', f'refs/heads/{name}', check=False)


def write_tree(repo, base, files):
    """A tree: base (a tree-ish, or None for empty) with files set (path ->
    bytes, or the id of a blob already there) or removed (path -> None). Uses a private index; the repository's
    index and working tree are not touched."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {'GIT_INDEX_FILE': os.path.join(tmp, 'index')}
        if base:
            git(repo, 'read-tree', base, env=env)
        lines = []
        for path, content in sorted(files.items()):
            if content is None:
                lines.append(f'0 {"0" * 40}\t{path}\0')
            else:
                sha = content if isinstance(content, str) else \
                    git(repo, 'hash-object', '-w', '--stdin', input=content).decode().strip()
                lines.append(f'100644 {sha}\t{path}\0')
        git(repo, 'update-index', '-z', '--index-info', input=''.join(lines).encode(), env=env)
        return git(repo, 'write-tree', env=env).decode().strip()


def commit_tree(repo, tree, parents, message):
    args = ['commit-tree', tree]
    for p in parents:
        args += ['-p', p]
    return git(repo, *args, input=message.encode()).decode().strip()


def move_branch(repo, branch, new, old):
    """Move a branch from old to new; refused if it no longer points at old."""
    r = subprocess.run(['git', '-C', repo, 'update-ref', '-m', 'sync', f'refs/heads/{branch}', new, old or '0' * 40],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SyncError(f'{branch} moved while the reconcile ran; nothing was changed')


def init_mirror(repo, branch, configs_dir, message):
    """A new mirror line: a root commit holding the sheet configs as .gitsheets/."""
    if rev(repo, f'refs/heads/{branch}'):
        raise SyncError(f'{branch} exists already; a mirror line starts only once', 2)
    files = {}
    for dp, _dns, fns in os.walk(configs_dir):
        for f in fns:
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, configs_dir).replace(os.sep, '/')
            with open(full, 'rb') as fh:
                files[f'.gitsheets/{rel}'] = fh.read()
    tree = write_tree(repo, None, files)
    commit = commit_tree(repo, tree, [], message)
    move_branch(repo, branch, commit, None)
    return commit


def reconcile_commit(repo, branch, tip, tree, pins, subject, body=''):
    """The reconcile commit: tree, parents tip then each pinned mirror commit,
    one Reconciled trailer per source. Moves branch from tip to it."""
    trailers = '\n'.join(f'{TRAILER}: {src}={sha}' for src, sha in sorted(pins.items()))
    message = f'{subject}\n\n{body.strip()}\n\n{trailers}\n' if body.strip() else f'{subject}\n\n{trailers}\n'
    commit = commit_tree(repo, tree, [tip] + [sha for _src, sha in sorted(pins.items())], message)
    move_branch(repo, branch, commit, tip)
    return commit


# ----------------------------------------------------------------- sources ----

# A source has two files on the working branch. gitsheets owns the declaration,
# .gitsheets/sources/<name>.toml, one [source] table with the ref the mirror is
# published at. The kit owns the state, .sync/<name>.toml. Before gitsheets read
# declarations the kit kept its state at the declaration's path; a file there
# with no [source] table is that older form. It is still read, and the next
# reconcile of its source writes both files in its place.

def source_path(name):
    return f'{SOURCES_DIR}/{name}.toml'


def state_path(name):
    return f'{STATE_DIR}/{name}.toml'


def is_older_state(data):
    return 'source' not in data and 'module' in data


def declared_ref(tree, name):
    """The ref a source is declared at, or None: no declaration, or the older state."""
    p = source_path(name)
    data = tomllib.loads(tree.read([p])[0]) if tree.has(p) else {}
    return data.get('source', {}).get('ref')


def render_declaration(ref):
    """A declaration as gitsheets writes it."""
    return f'[source]\nref = {_toml_str(ref)}\n'.encode()


def standing_at(repo, commit, name):
    """The mirror commit a source stands at, as gitsheets reads it: the nearest
    trailer on the first-parent line. None when it was never reconciled."""
    for _sha, _parents, pins in _log(repo, commit, '--first-parent'):
        if name in pins:
            return pins[name]
    return None


def _toml_str(s):
    return json.dumps(s, ensure_ascii=False)


def _render(head, skipped, state, added):
    head = {**head, **({'added': sorted(added)} if added else {})}
    lines = [f'{k} = {_toml_str(v)}' for k, v in sorted(head.items())]
    for (sheet, ref), c in sorted(state.conflicts.items() if state else ()):
        lines += ['', '[[conflicts]]', f'kind = {_toml_str(c["kind"])}', f'ref = {_toml_str(ref)}',
                  f'sheet = {_toml_str(sheet)}']
        if c['base']:
            lines += ['', '[conflicts.base]'] + [f'{_toml_str(k)} = {_toml_str(v)}' for k, v in sorted(c['base'].items())]
    for (sheet, ref), base in sorted(state.gone.items() if state else ()):
        lines += ['', '[[gone]]', f'base = {_toml_str(base)}', f'ref = {_toml_str(ref)}', f'sheet = {_toml_str(sheet)}']
    for s in sorted(skipped, key=lambda s: (s['ref'], s['reason'])):
        lines += ['', '[[skipped]]', f'reason = {_toml_str(s["reason"])}', f'ref = {_toml_str(s["ref"])}']
    return ('\n'.join(lines) + '\n').encode()


def render_state(name, module, reconciled, skipped=(), state=None, added=()):
    """A state file, canonical: keys sorted; what a reconcile left open
    (state, a threeway.State) and skipped sorted by ref. added are the fields
    the mapping gained later that have been brought in (Manifest.added)."""
    return _render({'module': module, 'name': name, 'reconciled': reconciled}, skipped, state, added)


def import_path(name):
    return f'{IMPORTS_DIR}/{name}.toml'


def render_import(name, module, imported, state=None, added=()):
    """An import file: which commit of a mirror kept in another repository the
    workspace was last brought up to. Like the state file it is outside .gitsheets/,
    because every rollup record is stamped with that folder's tree. Not a state file: nothing in this
    repository holds that commit, so no reference can resolve through it."""
    return _render({'module': module, 'name': name, 'imported': imported}, (), state, added)


def read_import(tree, name):
    p = import_path(name)
    return tomllib.loads(tree.read([p])[0]) if tree.has(p) else None


def read_state(tree, name):
    """A source's state file, in either place; None when nothing was reconciled."""
    for p in (state_path(name), source_path(name)):
        if tree.has(p):
            data = tomllib.loads(tree.read([p])[0])
            if p == state_path(name) or is_older_state(data):
                return data
    return None


def _names_in(tree, folder):
    return [m.group(1) for p in sorted(tree.blobs)
            for m in [re.fullmatch(re.escape(folder) + r'/([^/]+)\.toml', p)] if m]


def declared_in(tree):
    """{name: ref} for every source gitsheets reads in a tree."""
    refs = {n: declared_ref(tree, n) for n in _names_in(tree, SOURCES_DIR)}
    return {n: r for n, r in refs.items() if r}


def states_in(tree):
    """{name: state file} for every source whose records a tree holds. A source
    only attached, with gitsheets' own reconcile, has none."""
    names = sorted({*_names_in(tree, STATE_DIR), *_names_in(tree, SOURCES_DIR)})
    return {n: s for n in names for s in [read_state(tree, n)] if s is not None}


# -------------------------------------------------------------- references ----

@dataclasses.dataclass(frozen=True)
class Ref:
    """A stable reference to a mirror record. Its value is (source, sheet,
    key); parts names the parent ids an older-spelling path carried, which are
    checked but are not part of the value. Only parse_ref and format_ref know
    how a reference is spelled."""
    source: str
    sheet: str
    key: str
    parts: tuple = dataclasses.field(default=(), compare=False)


def format_ref(ref):
    """The canonical spelling: <source>:<sheet>:<key>."""
    return f'{ref.source}:{ref.sheet}:{ref.key}'


class Resolver:
    """Reads both spellings for a set of sources: {source name: Manifest}."""

    def __init__(self, sources):
        self.sources = sources
        self.patterns = {}
        for name, m in sources.items():
            pats = []
            for s in m.mirror['sheets']:
                rx = ''.join(f'/(?P<{seg[1:-1]}>[^/]+)' if seg.startswith('{') else '/' + re.escape(seg)
                             for seg in s['resource'].split('/'))[1:]
                pats.append((s['name'], re.compile(rx + r'/(?P<__key>[^/]+)')))
            self.patterns[name] = pats

    def source_for(self, prefix):
        if prefix in self.sources:
            return prefix
        hits = [n for n, m in self.sources.items() if m.system == prefix]
        return hits[0] if len(hits) == 1 else None

    def parse(self, text):
        return parse_ref(text, self)


def parse_ref(text, resolver=None):
    """A Ref, or None when the text is not a reference to a known source.

    <source>:<sheet>:<key>          canonical (two or more colons; the key is the rest)
    <system>:<resource path>/<id>   the older spelling (one colon and a slash),
                                    resolved through each mirror sheet's resource;
                                    a suffix from @ on is a qualifier, not the key
    """
    if not isinstance(text, str) or ':' not in text:
        return None
    if text.count(':') >= 2:
        source, sheet, key = text.split(':', 2)
        if not (source and sheet and key):
            return None
        if resolver is not None and source not in resolver.sources:
            return None
        return Ref(source, sheet, key)
    prefix, path = text.split(':', 1)
    if '/' not in path or resolver is None:
        return None
    source = resolver.source_for(prefix)
    if source is None:
        return None
    path = path.split('@', 1)[0]
    hits = []
    for sheet, rx in resolver.patterns[source]:
        m = rx.fullmatch(path)
        if m:
            parts = tuple(sorted((k, v) for k, v in m.groupdict().items() if k != '__key'))
            hits.append(Ref(source, sheet, m.group('__key'), parts))
    return hits[0] if len(hits) == 1 else None


def references_in(record, at=''):
    """[(where, text)]: every origin value in a record, at any depth."""
    out = []
    if isinstance(record, dict):
        for k, v in record.items():
            if k == 'origin' and isinstance(v, str):
                out.append((at + 'origin', v))
            elif isinstance(v, (dict, list)):
                out += references_in(v, f'{at}{k}.')
    elif isinstance(record, list):
        for i, v in enumerate(record):
            out += references_in(v, f'{at[:-1]}[{i}].')
    return out


# ------------------------------------------------------------------ checks ----

def _manifests_for(sources):
    out, errs = {}, []
    for name, src in sources.items():
        try:
            out[name] = load_manifest(src.get('module', ''))
        except SyncError as err:
            errs.append(f'source {name}: {err}')
    return out, errs


class _Index:
    """Records of one sheet at a pinned tree, by key."""

    def __init__(self, tree, manifest):
        self.tree, self.manifest, self.cache = tree, manifest, {}

    def sheet(self, name):
        if name not in self.cache:
            if self.tree.sheet_config(name) is None:
                self.cache[name] = None
            else:
                key = self.manifest.key_of(name)
                self.cache[name] = {str(r[key]): r for r in self.tree.sheet(name) if key in r}
        return self.cache[name]


def _pinned(repo, sources):
    pins, errs = {}, []
    for name, src in sources.items():
        sha = src.get('reconciled', '')
        if not re.fullmatch(r'[0-9a-f]{40}', sha) or not rev(repo, sha):
            errs.append(f'source {name}: pins {sha or "nothing"}, which is not a commit in this repository')
            continue
        pins[name] = sha
    return pins, errs


def check_references(repo, tree):
    """Every reference to a declared source resolves at its pinned commit.
    Returns (counts, errors)."""
    sources = states_in(tree)
    manifests, errs = _manifests_for(sources)
    pins, perrs = _pinned(repo, {n: s for n, s in sources.items() if n in manifests})
    errs += perrs
    resolver = Resolver({n: manifests[n] for n in pins})
    idx = {n: _Index(Tree(repo, sha), manifests[n]) for n, sha in pins.items()}
    counts = {'checked': 0, 'resolved': 0, 'not_a_source': 0}
    for sheet in tree.sheet_names():
        for path, rec in tree.sheet_files(sheet):
            for where, text in references_in(rec):
                ref = resolver.parse(text)
                if ref is None:
                    counts['not_a_source'] += 1
                    continue
                counts['checked'] += 1
                problem = _resolve(idx[ref.source], ref)
                if problem:
                    errs.append(f'{path} {where} {text}: {problem} at {ref.source}@{pins[ref.source][:12]}')
                else:
                    counts['resolved'] += 1
    return counts, errs


def _resolve(index, ref):
    records = index.sheet(ref.sheet)
    if records is None:
        return f'no sheet {ref.sheet}'
    rec = records.get(ref.key)
    if rec is None:
        return f'no record {ref.key} in {ref.sheet}'
    for field, value in ref.parts:
        if str(rec.get(field)) != value:
            return f'record {ref.key} in {ref.sheet} has {field} {rec.get(field)}, not {value}'
    return None


def check_claims(repo, tree):
    """For every source, every record of every consumed mirror sheet at the
    pinned commit is claimed by exactly one record of each claiming sheet, or
    skipped with a reason. Returns (report rows, errors)."""
    sources = states_in(tree)
    manifests, errs = _manifests_for(sources)
    pins, perrs = _pinned(repo, {n: s for n, s in sources.items() if n in manifests})
    errs += perrs
    resolver = Resolver({n: manifests[n] for n in pins})
    working = {}

    def refs_of(sheet):
        if sheet not in working:
            working[sheet] = [(p, ref) for p, rec in tree.sheet_files(sheet)
                              for _w, text in references_in(rec) for ref in [resolver.parse(text)] if ref]
        return working[sheet]

    rows = []
    for name, sha in pins.items():
        m = manifests[name]
        index = _Index(Tree(repo, sha), m)
        skipped = {}
        for s in sources[name].get('skipped', []):
            ref = resolver.parse(s.get('ref'))
            if ref is None or ref.source != name:
                errs.append(f'source {name}: skipped {s.get("ref")!r} is not a reference to this source')
            elif not s.get('reason'):
                errs.append(f'source {name}: skipped {s["ref"]} has no reason')
            elif ref in skipped:
                errs.append(f'source {name}: {s["ref"]} is skipped twice')
            else:
                skipped[ref] = s['reason']
                problem = _resolve(index, ref)
                if problem:
                    errs.append(f'source {name}: skipped {s["ref"]}: {problem}')
        for c in m.consumes:
            records = index.sheet(c['sheet']) or {}
            for claimer in c['claimed_by']:
                counts = {}
                for _p, ref in refs_of(claimer):
                    if ref.source == name and ref.sheet == c['sheet']:
                        counts[ref.key] = counts.get(ref.key, 0) + 1
                row = {'source': name, 'sheet': c['sheet'], 'claimed_by': claimer, 'records': len(records),
                       'claimed': 0, 'skipped': 0, 'unclaimed': 0, 'claimed_twice': 0, 'claimed_and_skipped': 0}
                for key in sorted(records, key=lambda k: (len(k), k)):
                    n, sk = counts.get(key, 0), Ref(name, c['sheet'], key) in skipped
                    label = format_ref(Ref(name, c['sheet'], key))
                    if n == 1 and not sk:
                        row['claimed'] += 1
                    elif n == 0 and sk:
                        row['skipped'] += 1
                    elif n == 0:
                        row['unclaimed'] += 1
                        errs.append(f'{label}: claimed by no {claimer} record and not skipped')
                    elif sk:
                        row['claimed_and_skipped'] += 1
                        errs.append(f'{label}: claimed by a {claimer} record and also skipped')
                    else:
                        row['claimed_twice'] += 1
                        errs.append(f'{label}: claimed by {n} {claimer} records')
                rows.append(row)
    return rows, errs


def _log(repo, branch, *options):
    """[(commit, parents, {source: pinned commit})] for every commit on branch."""
    out = git(repo, 'log', '--format=%H%x00%P%x00%(trailers:key=' + TRAILER + ',valueonly,separator=%x1f)%x1e',
              *options, branch).decode()
    rows = []
    for rec in out.split('\x1e'):
        rec = rec.strip('\n')
        if not rec:
            continue
        sha, parents, trailers = rec.split('\x00')
        pins = {}
        for t in filter(None, (x.strip() for x in trailers.split('\x1f'))):
            src, _, val = t.partition('=')
            pins[src.strip()] = val.strip()
        rows.append((sha, parents.split(), pins))
    return rows


def check_lineage(repo, branch):
    """Reconcile commits on branch: parent, trailer and pin agree; only working
    files change; pins never move without a reconcile; every pin at the tip is
    reachable from it. A commit of gitsheets' own reconcile moves a source and
    no record, so it leaves the pin where it was. Returns (counts, errors)."""
    tip = rev(repo, f'refs/heads/{branch}') or rev(repo, branch)
    if not tip:
        raise SyncError(f'no branch {branch}', 2)
    errs, counts = [], {'commits': 0, 'reconcile_commits': 0}

    def pins_at(commit):
        tree = Tree(repo, f'{commit}:{STATE_DIR}', STATE_DIR)
        tree.blobs |= Tree(repo, f'{commit}:{SOURCES_DIR}', SOURCES_DIR).blobs
        return {n: s.get('reconciled') for n, s in states_in(tree).items()}

    log = _log(repo, tip)
    # The ids of both folders in every commit, in one batch, so that only
    # commits that change one are read.
    wanted = sorted({c for sha, parents, _p in log for c in [sha, *parents]})
    asked = [(c, d) for c in wanted for d in (STATE_DIR, SOURCES_DIR)]
    out = git(repo, 'cat-file', '--batch-check', input=''.join(f'{c}:{d}\n' for c, d in asked).encode())
    folder = {}
    for (c, _d), line in zip(asked, out.decode().splitlines()):
        folder.setdefault(c, []).append(None if line.endswith('missing') else line.split()[0])
    for sha, parents, pins in log:
        counts['commits'] += 1
        short = sha[:12]
        if not pins:
            if parents and all(folder[sha] != folder[p] for p in parents):
                now = pins_at(sha)
                before = [pins_at(p) for p in parents]
                for name, val in now.items():
                    if not any(b.get(name) == val for b in before):
                        errs.append(f'{short}: moves the pin of {name} with no {TRAILER} trailer')
            continue
        counts['reconcile_commits'] += 1
        tree = Tree(repo, sha)
        now, before = pins_at(sha), pins_at(parents[0]) if parents else {}
        for src, mirror in sorted(pins.items()):
            if mirror not in parents[1:]:
                errs.append(f'{short}: {TRAILER} {src}={mirror[:12]} is not one of its extra parents')
            if not tree.has(source_path(src)):
                errs.append(f'{short}: reconciles {src}, but has no {source_path(src)}')
            if now.get(src) not in (mirror, before.get(src)):
                errs.append(f'{short}: {TRAILER} {src}={mirror[:12]}, but {state_path(src)} pins '
                            f'{str(now.get(src))[:12]}')
        for p in parents[1:]:
            if p not in pins.values():
                errs.append(f'{short}: extra parent {p[:12]} is named by no {TRAILER} trailer')
        if parents:
            roots = [r for r in (tree.sheet_root(n) for n in tree.sheet_names()) if r is not None]
            changed = git(repo, 'diff-tree', '-r', '--no-commit-id', '--name-only', '-z', parents[0], sha)
            mirror_trees = [Tree(repo, m) for m in pins.values() if rev(repo, m)]
            for path in filter(None, changed.decode().split('\0')):
                if path.startswith((SOURCES_DIR + '/', STATE_DIR + '/')):
                    continue
                if not any(r == '' or path.startswith(r + '/') for r in roots) or path.startswith('.gitsheets/'):
                    errs.append(f'{short}: changes {path}, which is not a working record')
                elif any(mt.blobs.get(path) == tree.blobs.get(path) for mt in mirror_trees if path in tree.blobs):
                    errs.append(f'{short}: brings the mirror file {path} into the working tree')
    for name, val in pins_at(tip).items():
        if not val or not rev(repo, val):
            errs.append(f'tip: {name} pins {val or "nothing"}, which is not in this repository')
        elif not is_ancestor(repo, val, tip):
            errs.append(f'tip: {name} pins {val[:12]}, which is not reachable from the tip')
    return counts, errs


# ------------------------------------------------------------------ paging ----

def stub_get(stub_dir, url, log=None):
    """The offline stub mode: (status, body) for a URL from
    <stub_dir>/<resource>/page-<n>.json, or the status in page-<n>.status; a
    missing page is a 404. The resource is the URL's path after its version
    segment (/v2/ and the like), or after the host."""
    if log:
        with open(log, 'a') as fh:
            fh.write(url + '\n')
    path = re.sub(r'^[a-z]+://[^/]+/', '', url)
    path = re.sub(r'^v[0-9]+/', '', path)
    res, _, query = path.partition('?')
    m = re.search(r'(?:^|&)page=([0-9]+)', query)
    base = os.path.join(stub_dir, res, f'page-{m.group(1) if m else 1}')
    if os.path.isfile(base + '.status'):
        with open(base + '.status') as fh:
            return int(fh.read().strip()), b''
    if os.path.isfile(base + '.json'):
        with open(base + '.json', 'rb') as fh:
            return 200, fh.read()
    return 404, b''


def fetch_pages(get, url, items, next_link, total=None, same_origin=True):
    """Every item of a paged JSON list. get(url) -> (status, body); items(page)
    -> list; next_link(page) -> url or None; total(first page) -> the count it
    announces, checked at the end. Any status but 200 raises SyncError."""
    out, announced, page_no = [], None, 0
    base = re.match(r'^[a-z]+://[^/]+/', url)
    while url:
        if same_origin and base and not url.startswith(base.group(0)):
            raise SyncError(f'refusing to follow a next link off {base.group(0)}')
        page_no += 1
        status, body = get(url)
        if status != 200:
            raise SyncError(f'GET {url} (page {page_no}) returned HTTP {status}; nothing was written')
        page = json.loads(body)
        if announced is None and total is not None:
            announced = total(page)
        out += items(page)
        url = next_link(page)
    if announced is not None and len(out) != announced:
        raise SyncError(f'fetched {len(out)} records but the first page announced {announced}; nothing was written')
    return out


# --------------------------------------------------------------- gitsheets ----

def axi():
    return shlex.split(os.environ.get('SHEETS_AXI', 'gitsheets-axi'))


MIN_AXI = (2, 22)


def require_axi():
    """Refuse to write records with a gitsheets-axi older than the kit is tested with."""
    try:
        out = subprocess.run(axi() + ['--version'], capture_output=True, text=True).stdout
    except OSError as err:
        raise SyncError(f'cannot run gitsheets-axi: {err}', 2)
    m = re.search(r'(\d+)\.(\d+)\.\d+', out)
    if not m or tuple(map(int, m.groups())) < MIN_AXI:
        raise SyncError(f'gitsheets-axi {".".join(map(str, MIN_AXI))} or later is needed, found '
                        f'{m.group(0) if m else "no version"}; nothing was changed', 2)


def upsert(repo, branch, sheet, records, message):
    """Upsert records into a sheet on a named branch: one commit, none when
    nothing changed. Records are validated by the sheet's config."""
    data = ''.join(json.dumps(r, sort_keys=True, ensure_ascii=False, default=lambda d: d.isoformat()) + '\n' for r in records)
    if not data:
        return
    _axi_write(repo, ['--branch', branch, 'upsert', sheet, '--message', message], data, f'{sheet}: the upsert was refused')


def delete(repo, branch, sheet, paths, message):
    """Delete records by path within their sheet, in one commit. Refused while
    another record still refers to one of them."""
    if paths:
        _axi_write(repo, ['--branch', branch, 'delete', sheet, '--stdin', '--message', message],
                   ''.join(p + '\n' for p in paths), f'{sheet}: the delete was refused')


def fresh_rollups(repo, tip, tree):
    """tree with its rollups recomputed. gitsheets stamps each rollup record
    with the tree of .gitsheets/, so declaring a source there leaves them all stale."""
    t = Tree(repo, tree)
    rollups = [n for n in t.sheet_names() if 'rollup' in t.sheet_config(n)]
    if not rollups:
        return tree
    with temp_branch(repo, commit_tree(repo, tree, [tip], 'staged\n')) as b:
        for name in rollups:
            _axi_write(repo, ['--branch', b, 'rollup', name, '--message', 'rollups'], '', f'{name}: the rollup failed')
        return rev(repo, f'refs/heads/{b}', 'tree')


def _axi_write(repo, args, data, refused):
    r = subprocess.run(axi() + args, cwd=repo, input=data.encode(), capture_output=True)
    if r.returncode != 0:
        out = (r.stdout + r.stderr).decode()
        why = '; '.join(line[7:] for line in out.splitlines() if line.startswith('error: ')) or out.strip()
        raise SyncError(f'{refused}: {why}')

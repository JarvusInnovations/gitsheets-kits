#!/usr/bin/env python3
"""Run any sync module by id, without knowing its vendor (specs/sync-modules.md).

    python3 -I sync/run.py status <module> [<workspace> --source <name> [--branch <name>]]
    python3 -I sync/run.py init-mirror <module> <repo> [--branch <name>]
    python3 -I sync/run.py mirror <module> <repo> [--branch <name>] [-- <module options>]
    python3 -I sync/run.py validate <module> <repo> --ref <commit-ish>
    python3 -I sync/run.py map <module> <repo> <out-dir> --ref <commit-ish> [--source <name>] [--existing <dir>]
    python3 -I sync/run.py reconcile <module> <workspace> --source <name> --mirror <commit-ish> [--branch <name>]
                                 [--base <commit-ish>] [--dry-run] [--apply-deletions]
                                 [--take-source <ref>]... [--keep-local <ref>]...
    python3 -I sync/run.py import <module> <workspace> --source <name> --mirror-repo <repo> --mirror <commit-ish>
                                 [the options of reconcile]
    python3 -I sync/run.py push <module> <workspace> --source <name> --changes <file>
                                 [--branch <name>] [--mirror-branch <name>] [--dry-run]
    python3 -I sync/run.py check <workspace> [--branch <name>]

The working branch (--branch) defaults to data. A commit-ish is resolved to a
commit id once; nothing stored names a branch.

Exit 0 done; 1 the step failed or a check found failures, and nothing was
moved; 2 usage, unknown module or a manifest that does not conform; 3 a push
was written but the re-mirror does not show it; 4 refused: a push for a pull
module, or a change set with no approval; 5 a mirror was brought up to date but
for a collection the vendor no longer lets it read.

Standard library only (Python 3.11+), with git and gitsheets-axi.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import io
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import synclib as sl  # noqa: E402
import threeway  # noqa: E402
from synclib import SyncError  # noqa: E402

WORKING = 'data'


def say(*lines):
    for line in lines:
        print(line)


LOST = 5


def run_step(manifest, step, args):
    """Run a module command; its exit 2 is a usage error, any other failure 1.
    Returns 0, or LOST from a mirror step that did its work but lost a collection."""
    r = subprocess.run(manifest.command(step) + args)
    if r.returncode == 0 or (step == 'mirror' and r.returncode == LOST):
        return r.returncode
    if r.returncode == 2:
        raise SyncError(f'{manifest.id} {step}: usage error (exit 2)', 2)
    raise SyncError(f'{manifest.id} {step}: failed (exit {r.returncode})', 1)


def load_mapping(module):
    """The manifest of a module that maps; one that only mirrors is refused."""
    m = sl.load_manifest(module)
    if 'map' not in m.commands:
        raise SyncError(f'{m.id} only mirrors: it maps nothing, so there are no records to bring in. '
                        'Attach its mirror with gitsheets-axi reconcile', 2)
    return m


def resolve(repo, ref, what):
    sha = sl.rev(repo, ref)
    if not sha:
        raise SyncError(f'{what} {ref} is not a commit in {repo}', 2)
    return sha


def repo_dir(path):
    if not os.path.isdir(path) or subprocess.run(['git', '-C', path, 'rev-parse', '--git-dir'],
                                                  capture_output=True).returncode != 0:
        raise SyncError(f'not a git repository: {path}', 2)
    return os.path.abspath(path)


def working_tip(repo, branch):
    tip = sl.rev(repo, f'refs/heads/{branch}')
    if not tip:
        raise SyncError(f'no working branch {branch} in {repo}', 2)
    return tip


# ---------------------------------------------------------------- commands ----

def cmd_status(a):
    m = sl.load_manifest(a.module)
    say(f'module: {m.id} ({m.data["vendor"]})',
        f'direction: {m.direction}',
        f'mirror: {m.mirror["mode"]}' + (f', watermark in {m.mirror["watermark_sheet"]}'
                                          if m.mirror.get('watermark_sheet') else ''),
        f'schemas: {m.mirror["schemas"]["source"]}',
        f'mirror sheets: {len(m.sheets)} ({", ".join(m.sheets)})',
        f'produces: {", ".join(p["sheet"] for p in m.produces) or "nothing, it only mirrors"}',
        f'consumes: {", ".join(c["sheet"] for c in m.consumes) or "nothing"}',
        f'credentials (names only): {", ".join(m.data.get("credentials", [])) or "none"}',
        f'push: {"yes" if "push" in m.commands else "no"}')
    if not a.workspace:
        return 0
    repo = repo_dir(a.workspace)
    if not a.source:
        raise SyncError('status with a workspace needs --source', 2)
    tip = working_tip(repo, a.branch)
    tree = sl.Tree(repo, tip)
    src = sl.read_state(tree, a.source)
    ref = sl.declared_ref(tree, a.source)
    if ref:
        say(f'source {a.source}: declared at {ref}')
    if src is None:
        say(f'source {a.source}: not reconciled yet on {a.branch}')
        return 0
    pin = src.get('reconciled', '')
    say(f'source {a.source}: module {src.get("module")}, pinned to {pin}',
        f'pinned commit reachable from {a.branch}: {"yes" if pin and sl.is_ancestor(repo, pin, tip) else "NO"}',
        f'skipped: {len(src.get("skipped", []))}')
    conv = sl.rev(repo, f'refs/heads/{m.mirror_branch}')
    if conv and pin and sl.rev(repo, pin):
        ahead = sl.git(repo, 'rev-list', '--count', f'{pin}..{conv}').decode().strip()
        say(f'{m.mirror_branch} (conventional branch): {ahead} mirror commit(s) past the pin')
    return 0


def cmd_init_mirror(a):
    m = sl.load_manifest(a.module)
    repo = repo_dir(a.repo)
    branch = a.branch or m.mirror_branch
    configs = os.path.join(m.dir, m.mirror['sheet_configs'])
    if not os.path.isdir(configs):
        raise SyncError(f'{m.id}: no sheet configs at {m.mirror["sheet_configs"]}', 2)
    commit = sl.init_mirror(repo, branch, configs, f'chore(mirror): start the {m.id} mirror\n')
    say(f'mirror started: {branch} at {commit}')
    return 0


def cmd_mirror(a):
    m = sl.load_manifest(a.module)
    repo = repo_dir(a.repo)
    return run_step(m, 'mirror', [repo, '--branch', a.branch or m.mirror_branch] + a.rest)


def cmd_validate(a):
    m = sl.load_manifest(a.module)
    repo = repo_dir(a.repo)
    sha = resolve(repo, a.ref, 'mirror')
    with sl.temp_branch(repo, sha) as b:
        run_step(m, 'validate', [repo, '--branch', b])
    return 0


def cmd_map(a):
    m = load_mapping(a.module)
    repo = repo_dir(a.repo)
    sha = resolve(repo, a.ref, 'mirror')
    if os.path.exists(a.out) and os.listdir(a.out):
        raise SyncError(f'{a.out} is not empty', 2)
    with sl.temp_branch(repo, sha) as b:
        run_step(m, 'map', [repo, a.out, '--branch', b, '--source', a.source or m.id]
                 + (['--existing', a.existing] if a.existing else []))
    return 0


def export_tree(repo, commit, into):
    """A commit's files in a folder, from git objects: the workspace's working
    tree is not used."""
    data = sl.git(repo, 'archive', '--format=tar', commit)
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(into, filter='data')


def read_jsonl(path):
    with open(path, encoding='utf-8') as fh:
        return [json.loads(line) for line in fh if line.strip()]


def options(a):
    return {'take': set(a.take_source), 'keep': set(a.keep_local), 'delete': a.apply_deletions}


def run_map(m, repo, commit, out, source, existing, previous=None, unsettled=None):
    with sl.temp_branch(repo, commit) as b:
        run_step(m, 'map', [repo, out, '--branch', b, '--source', source, '--existing', existing]
                 + (['--previous', previous] if previous else [])
                 + (['--unsettled', unsettled] if unsettled else []))


def lines_of(out, name):
    f = os.path.join(out, name)
    return read_jsonl(f) if os.path.exists(f) else []


def not_yet_given(m, src):
    """The fields the mapping gained that the state or import file src does not say were brought in."""
    return [f for f in m.added if f not in (src or {}).get('added', ())]


def bring_in(m, source, repo, tip, mrepo, mirror, base, before, opts, strict, new_fields=()):
    """Bring the records a mirror commit maps to onto a workspace commit, three
    ways (threeway.py), on a temporary branch: the real run and the dry run are
    the same work, and only the caller's last step differs. mrepo is the
    repository holding the mirror, which may be the workspace's. new_fields are
    those of not_yet_given. Returns
    (tree, skipped, state for the next run, rows, lines)."""
    sl.require_axi()
    wtree = sl.Tree(repo, tip)
    produced = [p['sheet'] for p in m.produces]
    for p in m.produces:
        cfg = wtree.sheet_config(p['sheet'])
        if cfg is None:
            raise SyncError(f'the working branch has no sheet config for {p["sheet"]} (.gitsheets/{p["sheet"]}.toml)')
        if p['contract'] not in cfg.get('implements', []):
            if strict:
                raise SyncError(f'the working branch: {p["sheet"]} does not implement {p["contract"]}')
            say(f'note: {p["sheet"]} does not implement {p["contract"]}; its own config still validates every record')

    resolver = sl.Resolver({source: m})
    ours, foreign = {}, {}
    for sheet in produced:
        root = wtree.sheet_root(sheet)
        lead = len(root) + 1 if root else 0
        ours[sheet], foreign[sheet] = {}, set()
        for path, rec in wtree.sheet_files(sheet):
            if resolver.parse(rec.get('origin')) is None:
                foreign[sheet].add(rec.get('id'))
            else:
                ours[sheet].setdefault(rec['origin'], []).append((path[lead:-len('.toml')], rec))
    held = sum(len(c) for recs in ours.values() for c in recs.values())
    if held and not base:
        raise SyncError(f'the workspace holds {held} record(s) from {source}, but not which mirror commit they came '
                        'from, so an edit made here cannot be told from a change in the source. Name that commit '
                        'with --base; nothing was changed', 2)
    if base and not sl.is_ancestor(mrepo, base, mirror):
        raise SyncError(f'{source}: the last mirror commit {base[:12]} is not an ancestor of {mirror[:12]}: '
                        'the mirror was rewritten; nothing was changed')

    after = threeway.State()
    with tempfile.TemporaryDirectory(prefix='sync-') as tmp:
        with sl.temp_branch(mrepo, mirror) as mb:
            run_step(m, 'validate', [mrepo, '--branch', mb])
        existing = os.path.join(tmp, 'existing')
        os.mkdir(existing)
        export_tree(repo, tip, existing)
        unsettled = None
        refs = sorted(ref for (_s, ref), c in before.conflicts.items() if c['kind'] == 'mapping')
        if refs:
            unsettled = os.path.join(tmp, 'unsettled')
            with open(unsettled, 'w') as fh:
                fh.writelines(r + '\n' for r in refs)
        new = os.path.join(tmp, 'new')
        run_map(m, mrepo, mirror, new, source, existing, base, unsettled)
        old = new
        if base and base != mirror:
            old = os.path.join(tmp, 'old')
            run_map(m, mrepo, base, old, source, existing, base)
        skipped = lines_of(new, 'skipped.jsonl')
        for s in skipped:
            if not isinstance(s.get('ref'), str) or not isinstance(s.get('reason'), str) or not s['reason']:
                raise SyncError(f'{m.id} map: a skipped line needs ref and reason: {s}')
        left_out = {resolver.parse(s['ref']): s['reason'] for s in skipped}
        index = sl._Index(sl.Tree(mrepo, mirror), m)

        def gone(ref):
            r = resolver.parse(ref)
            if r in left_out:
                return f'the source\'s record is no longer mapped ({left_out[r]})'
            return 'deleted in the source' if sl._resolve(index, r) else None

        def mapped(folder, sheet):
            f = os.path.join(folder, f'{sheet}.jsonl')
            if not os.path.exists(f):
                raise SyncError(f'{m.id} map wrote no {sheet}.jsonl')
            out = {}
            for r in read_jsonl(f):
                if resolver.parse(r.get('origin')) is None:
                    raise SyncError(f'{m.id} map: a {sheet} record has no origin naming {source}: {r.get("id")}')
                if r['origin'] in out:
                    raise SyncError(f'{m.id} map: two {sheet} records claim {r["origin"]}')
                out[r['origin']] = r
            return out

        for c in lines_of(new, 'conflicts.jsonl'):
            if c.get('sheet') not in produced or not c.get('ref') or not c.get('reason') or not c.get('record'):
                raise SyncError(f'{m.id} map: a conflicts line needs sheet, ref, reason and record')
        plans = {}
        for p in m.produces:
            sheet = p['sheet']
            theirs = mapped(new, sheet)
            plans[sheet] = threeway.plan_sheet(
                sheet, mapped(old, sheet) if base else {}, theirs, ours[sheet], foreign[sheet], gone, before, after,
                units=p.get('together', ()), first=not base,
                new_fields=[f for f in p.get('added', ()) if f'{sheet}.{f}' in new_fields],
                module_conflicts=[c for c in lines_of(new, 'conflicts.jsonl') if c['sheet'] == sheet], **opts)

        known = {ref for recs in ours.values() for ref in recs} | {ref for _s, ref in before.conflicts} | \
            {s['ref'] for p in plans.values() for s in p.skipped} | \
            {ref for p in plans.values() for _c, ref, _d in p.lines}
        for ref in sorted((opts['take'] | opts['keep']) - known):
            raise SyncError(f'{ref} names no record of this import', 2)

        with sl.temp_branch(repo, tip) as stage:
            for sheet, plan in plans.items():
                write_sheet(repo, stage, sheet, plan, source)
            # Records that refer to others are produced last, so they go first.
            for sheet in reversed(produced):
                sl.delete(repo, stage, sheet, plans[sheet].remove, f'chore({sheet}): deletions from {source}')
            tree = sl.rev(repo, f'refs/heads/{stage}', 'tree')

    # Whatever the plan said, the result holds no more than one record per
    # source record, except the copies already reported as a conflict.
    result = sl.Tree(repo, tree)
    for sheet in produced:
        seen = {}
        for path, rec in result.sheet_files(sheet):
            if resolver.parse(rec.get('origin')) is not None:
                seen.setdefault(rec['origin'], []).append(path)
        for ref, paths in seen.items():
            if len(paths) > 1 and len(ours[sheet].get(ref, [])) < 2:
                raise SyncError(f'{sheet}: {ref} would be in the workspace twice ({", ".join(paths)}); nothing was changed')
    rows = [(sheet, plans[sheet].counts, len(foreign[sheet])) for sheet in produced]
    lines = [(cat, sheet, ref, detail) for sheet in produced for cat, ref, detail in plans[sheet].lines]
    extra = {}
    for plan in plans.values():
        for s in plan.skipped:
            extra[s['ref']] = s
    return tree, skipped + list(extra.values()), after, rows, lines


def write_sheet(repo, stage, sheet, plan, source):
    """Upsert a sheet's records, then take the old file away from each one whose
    path changed, carrying its attachments along."""
    if not plan.write:
        return
    ref = f'refs/heads/{stage}'
    start = sl.rev(repo, ref)
    sl.upsert(repo, stage, sheet, plan.write, f'chore({sheet}): records from {source}')
    if not plan.old_paths:
        return
    tree = sl.Tree(repo, ref)
    root = tree.sheet_root(sheet)
    lead = root + '/' if root else ''
    changed = sl.git(repo, 'diff-tree', '-r', '--no-commit-id', '--name-only', '--diff-filter=AM', '-z', start, ref)
    paths = {p for p in changed.decode().split('\0') if p.startswith(lead) and p.endswith('.toml')}
    paths |= {f'{lead}{p}.toml' for olds in plan.old_paths.values() for p in olds}
    paths = sorted(p for p in paths if tree.has(p))
    now, by_id = {}, {}
    for path, text in zip(paths, tree.read(paths)):
        rec = tomllib.loads(text)
        name = path[len(lead):-len('.toml')]
        now[rec.get('id'), threeway.digest(rec)] = name
        if name not in plan.old_paths.get(rec.get('id'), ()):
            by_id[rec.get('id')] = name
    stale, files = [], {}
    for rec in plan.write:
        olds = plan.old_paths.get(rec['id'])
        if not olds:
            continue
        # By content; if gitsheets wrote a value in another form, the one new path
        # holding the id, or else the only path there was.
        new = now.get((rec['id'], threeway.digest(rec))) or by_id.get(rec['id']) or (olds[0] if len(olds) == 1 else None)
        if new is None:
            raise SyncError(f'{sheet}: cannot find {rec["id"]} where it was just written; nothing was changed')
        for old in olds:
            if old == new:
                continue
            stale.append(old)
            for p, sha in tree.blobs.items():
                if p.startswith(f'{lead}{old}/') and not p.endswith('.toml'):
                    files.setdefault(f'{lead}{new}/' + p[len(f'{lead}{old}/'):], sha)
        if new not in olds:
            plan.note('moved', rec['origin'], f'{olds[0]} -> {new}')
    files = {p: sha for p, sha in files.items() if not tree.has(p)}
    if files:
        tip = sl.rev(repo, ref)
        sl.move_branch(repo, stage, sl.commit_tree(repo, sl.write_tree(repo, tip, files), [tip], 'attachments\n'), tip)
    sl.delete(repo, stage, sheet, stale, f'chore({sheet}): old paths of records that moved')


NEEDS_A_PERSON = ('conflicts', 'deletions waiting')


def print_report(rows, lines, everything):
    for cat, sheet, ref, detail in lines:
        if everything or cat in NEEDS_A_PERSON:
            say(f'  {cat}: {sheet} {ref}' + (f': {detail}' if detail else ''))
    for sheet, counts, foreign in rows:
        say(f'{sheet}: ' + ', '.join(f'{counts[c]} {c}' for c in threeway.CATEGORIES)
            + f', {foreign} not from this source')
    total = {c: sum(counts[c] for _s, counts, _f in rows) for c in threeway.CATEGORIES}
    say('total: ' + ', '.join(f'{total[c]} {c}' for c in threeway.CATEGORIES)
        + f', {sum(f for _s, _c, f in rows)} not from this source')
    if total['conflicts']:
        say('conflicts are left as they are here, and reported by every run until settled: edit the record to agree, '
            'or run again with --keep-local <reference> or --take-source <reference>')
    if total['deletions waiting']:
        say('nothing was deleted for a deletion that is waiting: run again with --apply-deletions to delete them')


def pinned(src, field, m, source, a):
    """The mirror commit a state or import file names, or --base without one."""
    if src is not None and src.get('module') != m.id:
        raise SyncError(f'source {source} is fed by module {src.get("module")}, not {m.id}', 2)
    if src is not None and a.base:
        raise SyncError(f'{source}: the workspace records its last mirror commit, {src.get(field)}; '
                        '--base is only for a workspace that does not', 2)
    return src.get(field) if src else None


def declaration(repo, tree, source, m, named, mirror):
    """The ref to declare a source at, or None when it is declared already. It
    is the branch or tag --mirror names, else the module's conventional branch."""
    ref = sl.declared_ref(tree, source)
    if ref:
        at = sl.rev(repo, ref)
        if at and not sl.is_ancestor(repo, mirror, at):
            raise SyncError(f'{source}: {mirror[:12]} is not in {ref}, where .gitsheets/sources/{source}.toml says '
                            'its mirror is; nothing was changed', 2)
        return None
    full = sl.git(repo, 'rev-parse', '--symbolic-full-name', named, check=False).decode().strip()
    # A remote's branch is declared by the name it has there.
    full = re.sub(r'^refs/remotes/[^/]+/', 'refs/heads/', full)
    if full.startswith(('refs/heads/', 'refs/tags/')):
        return full
    usual = f'refs/heads/{m.mirror_branch}'
    if sl.rev(repo, usual) and sl.is_ancestor(repo, mirror, usual):
        return usual
    raise SyncError(f'{source}: no branch to declare it at. Name the mirror by its branch or tag, not by commit', 2)


def cmd_reconcile(a):
    m = load_mapping(a.module)
    repo = repo_dir(a.workspace)
    mirror = resolve(repo, a.mirror, 'mirror')
    tip = working_tip(repo, a.branch)
    wtree = sl.Tree(repo, tip)
    src = sl.read_state(wtree, a.source)
    imp = None if src else sl.read_import(wtree, a.source)
    pin = pinned(src, 'reconciled', m, a.source, a) if src else pinned(imp, 'imported', m, a.source, a)
    opts = options(a)
    ref = declaration(repo, wtree, a.source, m, a.mirror, mirror)
    stands = sl.standing_at(repo, tip, a.source)
    if stands and not (sl.rev(repo, stands) and sl.is_ancestor(repo, stands, mirror)):
        raise SyncError(f'{a.source}: {a.branch} stands at {stands[:12]}, which is not an ancestor of {mirror[:12]}; '
                        'nothing was changed')
    new_fields = not_yet_given(m, src or imp)
    if src and not ref and pin == mirror and not new_fields and not any(opts.values()):
        say(f'{a.source}: already reconciled to {mirror}; nothing to do')
        return 0
    if pin and not sl.rev(repo, pin):
        raise SyncError(f'{a.source}: the last mirror commit {pin[:12]} is not in this repository; nothing was changed')
    last = pin or (resolve(repo, a.base, 'mirror') if a.base else None)
    base = sl.git(repo, 'merge-base', tip, mirror, check=False).decode().strip() or None
    changed = sl.git(repo, 'diff', '--name-only', base, mirror).decode().split() if base else \
        list(sl.Tree(repo, mirror).blobs)
    say(f'{a.source}: reconciling {mirror}',
        f'last reconciled mirror commit (merge base): {base or "none"}',
        f'mirror files changed since: {len(changed)}')
    if last and new_fields:
        say(f'fields the mapping gained, brought in now: {", ".join(new_fields)}')
    # Declared first, so that the older form of the file is gone before gitsheets
    # writes, and the rollups are stamped with the final .gitsheets/.
    start = tip
    if ref:
        start = sl.commit_tree(repo, sl.write_tree(repo, tip, {sl.source_path(a.source): sl.render_declaration(ref)}),
                               [tip], 'declared\n')
    tree, skipped, state, rows, lines = bring_in(m, a.source, repo, start, repo, mirror, last,
                                                 threeway.State.read(src or imp), opts, strict=True,
                                                 new_fields=new_fields)
    print_report(rows, lines, a.dry_run)
    files = {sl.state_path(a.source): sl.render_state(a.source, m.id, mirror, skipped, state, m.added)}
    if imp:
        files[sl.import_path(a.source)] = None
    tree = sl.fresh_rollups(repo, tip, sl.write_tree(repo, tree, files))

    result = sl.Tree(repo, tree)
    refs, errs = sl.check_references(repo, result)
    crows, cerrs = sl.check_claims(repo, result)
    print_checks(refs, errs, crows, cerrs)
    if errs or cerrs:
        raise SyncError(f'{a.source}: the reconcile was refused; {a.branch} is unchanged')
    if a.dry_run:
        say(f'dry run: nothing was written; {a.branch} is unchanged')
        return 0
    if tree == sl.rev(repo, tip, 'tree'):
        say(f'{a.source}: nothing changed')
        return 0
    body = (f'{m.id} mirror commit {mirror}.\n'
            f'{len(changed)} mirror file(s) changed since {base or "the start"}; '
            f'{len(skipped)} record(s) skipped.')
    commit = sl.reconcile_commit(repo, a.branch, tip, tree, {a.source: mirror},
                                 f'chore(sync): reconcile {a.source} to {mirror[:12]}', body)
    say(f'reconciled: {a.branch} at {commit}')
    note_checkout(repo, a.branch)
    return 0


def cmd_import(a):
    m = load_mapping(a.module)
    repo, mrepo = repo_dir(a.workspace), repo_dir(a.mirror_repo)
    mirror = resolve(mrepo, a.mirror, 'mirror')
    tip = working_tip(repo, a.branch)
    wtree = sl.Tree(repo, tip)
    if wtree.has(sl.source_path(a.source)) or sl.read_state(wtree, a.source) is not None:
        raise SyncError(f'{a.branch} reconciles {a.source} from a mirror in its own repository: use reconcile', 2)
    imp = sl.read_import(wtree, a.source)
    pin = pinned(imp, 'imported', m, a.source, a)
    if pin and not sl.rev(mrepo, pin):
        raise SyncError(f'{a.source}: the last mirror commit {pin[:12]} is not in {a.mirror_repo}; nothing was changed')
    last = pin or (resolve(mrepo, a.base, 'mirror') if a.base else None)
    say(f'{a.source}: importing {mirror}', f'last imported mirror commit: {last or "none"}')
    new_fields = not_yet_given(m, imp)
    if last and new_fields:
        say(f'fields the mapping gained, brought in now: {", ".join(new_fields)}')
    with tempfile.TemporaryDirectory(prefix='sync-') as tmp:
        # The mirror's repository is only ever read: the temporary branches
        # the module reads by are made in a clone that shares its objects.
        clone = os.path.join(tmp, 'mirror')
        r = subprocess.run(['git', 'clone', '-q', '--shared', '--no-checkout', mrepo, clone], capture_output=True, text=True)
        if r.returncode != 0:
            raise SyncError(f'cannot read the mirror: {r.stderr.strip()}')
        tree, _skipped, state, rows, lines = bring_in(m, a.source, repo, tip, clone, mirror, last,
                                                      threeway.State.read(imp), options(a), strict=False,
                                                      new_fields=new_fields)
    print_report(rows, lines, a.dry_run)
    if a.dry_run:
        say(f'dry run: nothing was written; {a.branch} is unchanged')
        return 0
    tree = sl.write_tree(repo, tree, {sl.import_path(a.source): sl.render_import(a.source, m.id, mirror, state, m.added)})
    if tree == sl.rev(repo, tip, 'tree'):
        say(f'{a.source}: nothing changed')
        return 0
    commit = sl.commit_tree(repo, tree, [tip], f'chore(sync): import {a.source} from {mirror[:12]}\n\n'
                                               f'{m.id} mirror commit {mirror}.\n')
    sl.move_branch(repo, a.branch, commit, tip)
    say(f'imported: {a.branch} at {commit}')
    note_checkout(repo, a.branch)
    return 0


def note_checkout(repo, branch):
    if sl.git(repo, 'symbolic-ref', '-q', 'HEAD', check=False).decode().strip() == f'refs/heads/{branch}':
        say(f'note: {branch} is checked out; its files on disk were not touched')


def print_checks(refs, errs, rows, cerrs):
    say(f'references: {refs["checked"]} checked, {refs["resolved"]} resolve, '
        f'{refs["checked"] - refs["resolved"]} do not; {refs["not_a_source"]} name no declared source')
    for e in errs:
        say(f'  {e}')
    for r in rows:
        say(f'claims {r["source"]}:{r["sheet"]} by {r["claimed_by"]}: {r["records"]} records, '
            f'{r["claimed"]} claimed once, {r["skipped"]} skipped, {r["unclaimed"]} unclaimed, '
            f'{r["claimed_twice"]} claimed more than once, {r["claimed_and_skipped"]} claimed and skipped')
    for e in cerrs:
        say(f'  {e}')


def cmd_check(a):
    repo = repo_dir(a.workspace)
    tip = working_tip(repo, a.branch)
    counts, lerrs = sl.check_lineage(repo, a.branch)
    say(f'lineage: {counts["commits"]} commits in its history, {counts["reconcile_commits"]} reconcile commits, '
        f'{len(lerrs)} problem(s)')
    for e in lerrs:
        say(f'  {e}')
    tree = sl.Tree(repo, tip)
    states = sl.states_in(tree)
    for name in sorted({*sl.declared_in(tree), *states}):
        stands, pin = sl.standing_at(repo, tip, name), states.get(name, {}).get('reconciled')
        if name not in states:
            say(f'source {name}: at {stands}, attached only: none of its records are brought in')
        elif stands != pin:
            say(f'source {name}: at {stands}, but its records are from {pin}: reconcile it to bring in the rest')
        if name in states and not sl.declared_ref(tree, name):
            say(f'source {name}: its state is in the older form, which gitsheets refuses: the next reconcile rewrites it')
    refs, errs = sl.check_references(repo, tree)
    rows, cerrs = sl.check_claims(repo, tree)
    print_checks(refs, errs, rows, cerrs)
    if lerrs or errs or cerrs:
        say('check: FAILED')
        return 1
    say('check: ok')
    return 0


def cmd_push(a):
    m = sl.load_manifest(a.module)
    if m.direction != 'pull-push' or 'push' not in m.commands:
        raise SyncError(f'{m.id} is a {m.direction} module: it never writes to the vendor', 4)
    repo = repo_dir(a.workspace)
    try:
        with open(a.changes) as fh:
            cs = json.load(fh)
    except (OSError, ValueError) as err:
        raise SyncError(f'cannot read the change set: {err}', 2)
    approved = cs.get('approved')
    if not isinstance(approved, dict) or not all(approved.get(k) for k in ('by', 'at', 'working_commit')):
        raise SyncError('the change set is not approved: it needs approved.by, approved.at and '
                        'approved.working_commit; nothing was pushed', 4)
    if cs.get('source') != a.source:
        raise SyncError(f'the change set is for source {cs.get("source")}, not {a.source}', 2)
    tip = working_tip(repo, a.branch)
    approved_at = sl.rev(repo, approved['working_commit'])
    if not approved_at or not sl.is_ancestor(repo, approved_at, tip):
        raise SyncError(f'the change set was approved at {approved["working_commit"]}, which is not on '
                        f'{a.branch}; nothing was pushed', 4)
    src = sl.read_state(sl.Tree(repo, tip), a.source)
    if src is None or src.get('module') != m.id:
        raise SyncError(f'{a.branch} has no source {a.source} fed by {m.id}', 2)
    changes = cs.get('changes')
    if not isinstance(changes, list) or not changes:
        raise SyncError('the change set has no changes', 2)
    for c in changes:
        if c.get('op') not in ('create', 'update') or c.get('sheet') not in m.sheets or \
                not isinstance(c.get('fields'), dict) or (c['op'] == 'update' and not c.get('key')):
            raise SyncError(f'not a valid change: {json.dumps(c)}', 2)

    with tempfile.TemporaryDirectory(prefix='sync-') as tmp:
        receipt = os.path.join(tmp, 'receipt.jsonl')
        run_step(m, 'push', [repo, '--changes', os.path.abspath(a.changes), '--receipt', receipt]
                 + (['--dry-run'] if a.dry_run else []))
        if a.dry_run:
            say('dry run: nothing was pushed, and nothing was mirrored')
            return 0
        lines = read_jsonl(receipt) if os.path.exists(receipt) else []
        say(f'pushed: {len(lines)} of {len(changes)} change(s) written; mirroring to prove them')
        mbranch = a.mirror_branch or m.mirror_branch
        run_step(m, 'mirror', [repo, '--branch', mbranch])
    head = sl.rev(repo, f'refs/heads/{mbranch}')
    index = sl._Index(sl.Tree(repo, head), m)
    fails = []
    if len(lines) != len(changes):
        fails.append(f'{len(changes)} change(s) in the set, {len(lines)} in the receipt')
    for r in lines:
        recs = index.sheet(r.get('sheet', ''))
        rec = (recs or {}).get(str(r.get('key')))
        label = f'{r.get("sheet")}:{r.get("key")}'
        if rec is None:
            fails.append(f'{label}: not in the mirror at {head[:12]}')
            continue
        for k, v in (r.get('expect') or {}).items():
            if rec.get(k) != v:
                fails.append(f'{label}: {k} is {json.dumps(rec.get(k))} in the mirror, expected {json.dumps(v)}')
    if fails:
        say(f'push NOT PROVEN: the re-mirror at {head} does not show what was pushed')
        for f in fails:
            say(f'  {f}')
        return 3
    say(f'push proven: every change is in the mirror at {head}')
    return 0


def three_way(p):
    p.add_argument('--base', help='the mirror commit the workspace was last brought up to, when it does not record one')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--apply-deletions', action='store_true')
    p.add_argument('--take-source', action='append', default=[], metavar='REF')
    p.add_argument('--keep-local', action='append', default=[], metavar='REF')


def main(argv):
    ap = argparse.ArgumentParser(prog='sync/run.py', description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='command', required=True)

    p = sub.add_parser('status')
    p.add_argument('module')
    p.add_argument('workspace', nargs='?')
    p.add_argument('--source')
    p.add_argument('--branch', default=WORKING)
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser('init-mirror')
    p.add_argument('module')
    p.add_argument('repo')
    p.add_argument('--branch')
    p.set_defaults(fn=cmd_init_mirror)

    p = sub.add_parser('mirror')
    p.add_argument('module')
    p.add_argument('repo')
    p.add_argument('--branch')
    p.add_argument('rest', nargs=argparse.REMAINDER)
    p.set_defaults(fn=cmd_mirror)

    p = sub.add_parser('validate')
    p.add_argument('module')
    p.add_argument('repo')
    p.add_argument('--ref', required=True)
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser('map')
    p.add_argument('module')
    p.add_argument('repo')
    p.add_argument('out')
    p.add_argument('--ref', required=True)
    p.add_argument('--source')
    p.add_argument('--existing')
    p.set_defaults(fn=cmd_map)

    p = sub.add_parser('reconcile')
    p.add_argument('module')
    p.add_argument('workspace')
    p.add_argument('--source', required=True)
    p.add_argument('--mirror', required=True)
    p.add_argument('--branch', default=WORKING)
    three_way(p)
    p.set_defaults(fn=cmd_reconcile)

    p = sub.add_parser('import')
    p.add_argument('module')
    p.add_argument('workspace')
    p.add_argument('--source', required=True)
    p.add_argument('--mirror-repo', required=True)
    p.add_argument('--mirror', required=True)
    p.add_argument('--branch', default=WORKING)
    three_way(p)
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser('push')
    p.add_argument('module')
    p.add_argument('workspace')
    p.add_argument('--source', required=True)
    p.add_argument('--changes', required=True)
    p.add_argument('--branch', default=WORKING)
    p.add_argument('--mirror-branch')
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(fn=cmd_push)

    p = sub.add_parser('check')
    p.add_argument('workspace')
    p.add_argument('--branch', default=WORKING)
    p.set_defaults(fn=cmd_check)

    a = ap.parse_args(argv)  # argparse exits 2 on a usage error
    if getattr(a, 'rest', None) and a.rest[0] == '--':
        a.rest = a.rest[1:]
    try:
        return a.fn(a)
    except SyncError as err:
        print(f'sync: {err}', file=sys.stderr)
        return err.code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

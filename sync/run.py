#!/usr/bin/env python3
"""Run any sync module by id, without knowing its vendor (specs/sync-modules.md).

    python3 -I sync/run.py status <module> [<workspace> --source <name> [--branch <name>]]
    python3 -I sync/run.py init-mirror <module> <repo> [--branch <name>]
    python3 -I sync/run.py mirror <module> <repo> [--branch <name>] [-- <module options>]
    python3 -I sync/run.py validate <module> <repo> --ref <commit-ish>
    python3 -I sync/run.py map <module> <repo> <out-dir> --ref <commit-ish> [--source <name>] [--existing <dir>]
    python3 -I sync/run.py reconcile <module> <workspace> --source <name> --mirror <commit-ish> [--branch <name>]
    python3 -I sync/run.py push <module> <workspace> --source <name> --changes <file>
                                 [--branch <name>] [--mirror-branch <name>] [--dry-run]
    python3 -I sync/run.py check <workspace> [--branch <name>]

The working branch (--branch) defaults to data. A commit-ish is resolved to a
commit id once; nothing stored names a branch.

Exit 0 done; 1 the step failed or a check found failures, and nothing was
moved; 2 usage, unknown module or a manifest that does not conform; 3 a push
was written but the re-mirror does not show it; 4 refused: a push for a pull
module, or a change set with no approval.

Standard library only (Python 3.11+), with git and gitsheets-axi.
"""
import argparse
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import io

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import synclib as sl  # noqa: E402
from synclib import SyncError  # noqa: E402

WORKING = 'data'


def say(*lines):
    for line in lines:
        print(line)


def run_step(manifest, step, args):
    """Run a module command; its exit 2 is a usage error, any other failure 1."""
    r = subprocess.run(manifest.command(step) + args)
    if r.returncode == 0:
        return
    if r.returncode == 2:
        raise SyncError(f'{manifest.id} {step}: usage error (exit 2)', 2)
    raise SyncError(f'{manifest.id} {step}: failed (exit {r.returncode})', 1)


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
        f'produces: {", ".join(p["sheet"] for p in m.produces)}',
        f'consumes: {", ".join(c["sheet"] for c in m.consumes)}',
        f'credentials (names only): {", ".join(m.data.get("credentials", [])) or "none"}',
        f'push: {"yes" if "push" in m.commands else "no"}')
    if not a.workspace:
        return 0
    repo = repo_dir(a.workspace)
    if not a.source:
        raise SyncError('status with a workspace needs --source', 2)
    tip = working_tip(repo, a.branch)
    src = sl.read_source(sl.Tree(repo, tip), a.source)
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
    run_step(m, 'mirror', [repo, '--branch', a.branch or m.mirror_branch] + a.rest)
    return 0


def cmd_validate(a):
    m = sl.load_manifest(a.module)
    repo = repo_dir(a.repo)
    sha = resolve(repo, a.ref, 'mirror')
    with sl.temp_branch(repo, sha) as b:
        run_step(m, 'validate', [repo, '--branch', b])
    return 0


def cmd_map(a):
    m = sl.load_manifest(a.module)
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


def cmd_reconcile(a):
    m = sl.load_manifest(a.module)
    repo = repo_dir(a.workspace)
    mirror = resolve(repo, a.mirror, 'mirror')
    tip = working_tip(repo, a.branch)
    wtree = sl.Tree(repo, tip)
    src = sl.read_source(wtree, a.source)
    if src is not None and src.get('module') != m.id:
        raise SyncError(f'source {a.source} is fed by module {src.get("module")}, not {m.id}', 2)
    pin = src.get('reconciled') if src else None
    if pin == mirror:
        say(f'{a.source}: already reconciled to {mirror}; nothing to do')
        return 0
    if pin and not (sl.rev(repo, pin) and sl.is_ancestor(repo, pin, mirror)):
        raise SyncError(f'{a.source}: the pinned commit {pin[:12]} is not an ancestor of {mirror[:12]}: '
                        'the mirror was rewritten; nothing was changed')
    base = sl.git(repo, 'merge-base', tip, mirror, check=False).decode().strip() or None
    changed = sl.git(repo, 'diff', '--name-only', base, mirror).decode().split() if base else \
        list(sl.Tree(repo, mirror).blobs)
    say(f'{a.source}: reconciling {mirror}',
        f'last reconciled mirror commit (merge base): {base or "none"}',
        f'mirror files changed since: {len(changed)}')

    for p in m.produces:
        cfg = wtree.sheet_config(p['sheet'])
        if cfg is None:
            raise SyncError(f'{a.branch} has no sheet config for {p["sheet"]} (.gitsheets/{p["sheet"]}.toml)')
        if p['contract'] not in cfg.get('implements', []):
            raise SyncError(f'{a.branch}: {p["sheet"]} does not implement {p["contract"]}')

    with tempfile.TemporaryDirectory(prefix='sync-') as tmp:
        with sl.temp_branch(repo, mirror) as mb:
            run_step(m, 'validate', [repo, '--branch', mb])
            existing = os.path.join(tmp, 'existing')
            os.mkdir(existing)
            export_tree(repo, tip, existing)
            out = os.path.join(tmp, 'out')
            run_step(m, 'map', [repo, out, '--branch', mb, '--source', a.source, '--existing', existing])
        skipped = read_jsonl(os.path.join(out, 'skipped.jsonl')) if os.path.exists(os.path.join(out, 'skipped.jsonl')) else []
        for s in skipped:
            if not isinstance(s.get('ref'), str) or not isinstance(s.get('reason'), str) or not s['reason']:
                raise SyncError(f'{m.id} map: a skipped line needs ref and reason: {s}')
        with sl.temp_branch(repo, tip) as stage:
            for p in m.produces:
                f = os.path.join(out, f'{p["sheet"]}.jsonl')
                if not os.path.exists(f):
                    raise SyncError(f'{m.id} map wrote no {p["sheet"]}.jsonl')
                records = read_jsonl(f)
                sl.upsert(repo, stage, p['sheet'], records, f'chore({p["sheet"]}): reconcile from {a.source}')
                say(f'{p["sheet"]}: {len(records)} records mapped')
            staged = sl.rev(repo, f'refs/heads/{stage}')
        source_file = sl.render_source(a.source, m.id, mirror, skipped)
        tree = sl.write_tree(repo, staged, {sl.source_path(a.source): source_file})

    result = sl.Tree(repo, tree)
    refs, errs = sl.check_references(repo, result)
    rows, cerrs = sl.check_claims(repo, result)
    print_checks(refs, errs, rows, cerrs)
    if errs or cerrs:
        raise SyncError(f'{a.source}: the reconcile was refused; {a.branch} is unchanged')
    body = (f'{m.id} mirror commit {mirror}.\n'
            f'{len(changed)} mirror file(s) changed since {base or "the start"}; '
            f'{len(skipped)} record(s) skipped.')
    commit = sl.reconcile_commit(repo, a.branch, tip, tree, {a.source: mirror},
                                 f'chore(sync): reconcile {a.source} to {mirror[:12]}', body)
    say(f'reconciled: {a.branch} at {commit}')
    if sl.git(repo, 'symbolic-ref', '-q', 'HEAD', check=False).decode().strip() == f'refs/heads/{a.branch}':
        say(f'note: {a.branch} is checked out; its files on disk were not touched')
    return 0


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
    src = sl.read_source(sl.Tree(repo, tip), a.source)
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
    p.set_defaults(fn=cmd_reconcile)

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

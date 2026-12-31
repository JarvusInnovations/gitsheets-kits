#!/usr/bin/env python3
"""A test double for the sync module interface: an invented bookkeeping vendor.

The vendor is a folder, $FAKE_BOOKS_VENDOR/<sheet>/<key>.json (contacts and
invoices); nothing touches a network. Every step follows the calling
convention in specs/sync-modules.md:

    fake_books.py mirror <repo> --branch <branch>
    fake_books.py validate <repo> --branch <branch>
    fake_books.py map <repo> <out-dir> --branch <ref> [--source <name>] [--existing <dir>]
                      [--previous <commit>] [--unsettled <file>]
    fake_books.py push <workspace> --changes <file> --receipt <file> [--dry-run]
    fake_books.py generate-schemas

The mirror is full-replace: each run writes every record the vendor holds, as
one commit (none when nothing changed). The map turns each contact into a
ledger customer whose origin is <source>:contacts:<id>, and skips archived
contacts. A push writes creates and updates to the vendor folder; with
FAKE_BOOKS_DROP=1 it reports them written but keeps none, the way a vendor
that silently drops a write would.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', '..', 'sync'))
import synclib as sl  # noqa: E402

SHEETS = {'contacts': 'contact', 'invoices': 'invoice'}


def vendor():
    d = os.environ.get('FAKE_BOOKS_VENDOR')
    if not d:
        sys.exit('fake-books: set FAKE_BOOKS_VENDOR')
    return d


def vendor_records(sheet):
    d = os.path.join(vendor(), sheet)
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        with open(os.path.join(d, f)) as fh:
            out.append(json.load(fh))
    return sorted(out, key=lambda r: r['id'])


def toml(record):
    def val(v):
        if isinstance(v, bool):
            return 'true' if v else 'false'
        if isinstance(v, int):
            return str(v)
        return json.dumps(v, ensure_ascii=False)
    return ''.join(f'{k} = {val(v)}\n' for k, v in sorted(record.items()))


def path_of(sheet, r):
    return f'contacts/{r["id"]}.toml' if sheet == 'contacts' else f'invoices/{r["contact_id"]}/{r["id"]}.toml'


def cmd_mirror(a):
    tip = sl.rev(a.repo, f'refs/heads/{a.branch}')
    if not tip:
        print(f'fake-books: no branch {a.branch}; start one with init-mirror', file=sys.stderr)
        return 1
    tree = sl.Tree(a.repo, tip)
    files = {p: None for p in tree.blobs if p.startswith(('contacts/', 'invoices/'))}
    for sheet in SHEETS:
        for r in vendor_records(sheet):
            files[path_of(sheet, r)] = toml(r).encode()
    new = sl.write_tree(a.repo, tip, files)
    if new == sl.rev(a.repo, tip, 'tree'):
        print('mirror: nothing changed')
        return 0
    commit = sl.commit_tree(a.repo, new, [tip], 'chore(mirror): replace from books\n')
    sl.move_branch(a.repo, a.branch, commit, tip)
    print(f'mirror: {a.branch} at {commit}')
    return 0


def schema_of(sheet):
    with open(os.path.join(HERE, 'schemas', SHEETS[sheet], 'v1.json')) as fh:
        return json.load(fh)


def cmd_validate(a):
    tree = sl.Tree(a.repo, a.branch)
    bad = 0
    for sheet in SHEETS:
        recs = tree.sheet(sheet)
        invalid = sum(1 for r in recs if sl.validate_schema(r, schema_of(sheet)))
        bad += invalid
        print(f'{sheet}: {len(recs)} records, {len(recs) - invalid} valid, {invalid} invalid')
    return 1 if bad else 0


def cmd_map(a):
    tree = sl.Tree(a.repo, a.branch)
    known = {}
    if a.existing and os.path.isdir(os.path.join(a.existing, 'customers')):
        import tomllib
        for f in sorted(os.listdir(os.path.join(a.existing, 'customers'))):
            with open(os.path.join(a.existing, 'customers', f), 'rb') as fh:
                r = tomllib.load(fh)
            if 'origin' in r:
                known[r['origin']] = r['id']
    customers, skipped = [], []
    for c in tree.sheet('contacts'):
        ref = sl.format_ref(sl.Ref(a.source, 'contacts', str(c['id'])))
        if c.get('archived'):
            skipped.append({'ref': ref, 'reason': 'archived'})
            continue
        customers.append({'id': known.get(ref, f'books-{c["id"]}'), 'name': c['display_name'], 'origin': ref})
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, 'customers.jsonl'), 'w') as fh:
        fh.writelines(json.dumps(r, sort_keys=True) + '\n' for r in customers)
    with open(os.path.join(a.out, 'skipped.jsonl'), 'w') as fh:
        fh.writelines(json.dumps(r, sort_keys=True) + '\n' for r in skipped)
    return 0


def cmd_push(a):
    if not os.environ.get('FAKE_BOOKS_TOKEN'):
        print('fake-books: set FAKE_BOOKS_TOKEN', file=sys.stderr)
        return 1
    with open(a.changes) as fh:
        changes = json.load(fh)['changes']
    receipt = []
    for c in changes:
        sheet = c['sheet']
        d = os.path.join(vendor(), sheet)
        if c['op'] == 'create':
            key = max([r['id'] for r in vendor_records(sheet)] + [0]) + 1
            record = {**c['fields'], 'id': key}
        else:
            key = int(c['key'])
            p = os.path.join(d, f'{key}.json')
            if not os.path.exists(p):
                print(f'fake-books: no {sheet} {key} at the vendor', file=sys.stderr)
                break
            with open(p) as fh:
                record = {**json.load(fh), **c['fields']}
        if a.dry_run:
            print(f'would {c["op"]} {sheet} {key}')
            continue
        if not os.environ.get('FAKE_BOOKS_DROP'):
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f'{key}.json'), 'w') as fh:
                json.dump(record, fh)
        receipt.append({'op': c['op'], 'sheet': sheet, 'key': str(key), 'expect': c['fields']})
    if not a.dry_run:
        with open(a.receipt, 'w') as fh:
            fh.writelines(json.dumps(r, sort_keys=True) + '\n' for r in receipt)
    return 0 if len(receipt) == len(changes) or a.dry_run else 1


def cmd_generate(_a):
    with open(os.path.join(HERE, 'vendor-schema.json')) as fh:
        published = json.load(fh)
    for name, spec in sorted(published.items()):
        schema = {'type': 'object', 'required': spec['required'],
                  'properties': {f: {'type': t} for f, t in sorted(spec['fields'].items())}}
        os.makedirs(os.path.join(HERE, 'schemas', name), exist_ok=True)
        with open(os.path.join(HERE, 'schemas', name, 'v1.json'), 'w') as fh:
            json.dump(schema, fh, indent=2, sort_keys=True)
            fh.write('\n')
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('mirror')
    p.add_argument('repo')
    p.add_argument('--branch', required=True)
    p.set_defaults(fn=cmd_mirror)
    p = sub.add_parser('validate')
    p.add_argument('repo')
    p.add_argument('--branch', required=True)
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser('map')
    p.add_argument('repo')
    p.add_argument('out')
    p.add_argument('--branch', required=True)
    p.add_argument('--source', default='fake-books')
    p.add_argument('--existing')
    p.add_argument('--previous')   # each customer comes from one contact, so neither is needed
    p.add_argument('--unsettled')
    p.set_defaults(fn=cmd_map)
    p = sub.add_parser('push')
    p.add_argument('workspace')
    p.add_argument('--changes', required=True)
    p.add_argument('--receipt', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.set_defaults(fn=cmd_push)
    p = sub.add_parser('generate-schemas')
    p.set_defaults(fn=cmd_generate)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == '__main__':
    main()

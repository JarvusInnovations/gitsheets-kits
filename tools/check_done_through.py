#!/usr/bin/env python3
"""Check that finished time stays finished.

A person's done-through date says every day up to and including it is
finished. This checks a change to a timesheet repository against the rules
the Done-through contract states but JSON Schema cannot:

1. no time entry dated on or before the person's done-through date is added,
   changed or removed, unless it is a correcting entry (it has `corrects`);
   a change to only the billing fields `billed`, `invoice` and `billed_rate`
   (accepting or voiding an invoice, or an import bringing in billed
   history) is allowed;
2. an entry may not move from after the date to on or before it;
3. a done-through date does not move back;
4. a billed entry (billed = true before the change, from the billing
   extension gitsheets.io/timesheet/time-entry-billing/v1) is not changed or
   removed, whatever its date, except its billing fields (voiding the
   invoice). Fix one with a correcting entry.

The date that applies is the one before the change: moving the date forward
and adding that week's entries in one change is the normal way to submit.

    python3 -I tools/check_done_through.py <repo> [--from <commit>] [--to <commit>]

--from defaults to HEAD; with no --to, the working tree is checked against it.
Exits 1 and lists each violation, or exits 0. Standard library only.
"""
import argparse
import os
import subprocess
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from draft_invoices import parse_markdown, sheet_config  # noqa: E402

BILLING_FIELDS = {'billed', 'invoice', 'billed_rate'}


def git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], check=True, capture_output=True).stdout


def sheet_files(repo, sheet, rev):
    """{path: record} for a sheet at a commit, or in the working tree when rev is None."""
    cfg = sheet_config(repo, sheet)
    if not cfg:
        return {}
    root = cfg.get('root', '.').strip('/')
    fmt = cfg.get('format', {})
    ext = {'markdown': '.md', 'mdx': '.mdx'}.get(fmt.get('type'), '.toml')

    def parse(text):
        return parse_markdown(text, fmt['body']) if ext != '.toml' else tomllib.loads(text)

    out = {}
    if rev is None:
        base = os.path.join(repo, root)
        for dp, _, fns in os.walk(base):
            for f in fns:
                if f.endswith(ext):
                    p = os.path.join(dp, f)
                    with open(p, encoding='utf-8', newline='') as fh:
                        out[os.path.relpath(p, repo)] = parse(fh.read())
        return out
    try:
        names = git(repo, 'ls-tree', '-r', '--name-only', rev, '--', root).decode().splitlines()
    except subprocess.CalledProcessError:
        return {}
    for n in names:
        if n.endswith(ext):
            out[n] = parse(git(repo, 'show', f'{rev}:{n}').decode())
    return out


def by_id(files):
    return {r['id']: r for r in files.values() if 'id' in r}


def check(repo, rev_from='HEAD', rev_to=None):
    before = by_id(sheet_files(repo, 'time-entries', rev_from))
    after = by_id(sheet_files(repo, 'time-entries', rev_to))
    th_before = {r['person']: r['through'] for r in sheet_files(repo, 'done-through', rev_from).values()}
    th_after = {r['person']: r['through'] for r in sheet_files(repo, 'done-through', rev_to).values()}
    problems = []

    def finished(e):
        t = th_before.get(e['person'])
        return t is not None and e['date'] <= t

    for person, t in sorted(th_before.items()):
        if person in th_after and th_after[person] < t:
            problems.append(f'{person}: done-through moved back from {t} to {th_after[person]}')
        if person not in th_after:
            problems.append(f'{person}: done-through record removed (was {t})')
    for i in sorted(set(before) | set(after)):
        old, new = before.get(i), after.get(i)
        if old == new:
            continue
        if new is not None and 'corrects' in new or old is not None and new is None and 'corrects' in old:
            continue  # correcting entries may always be added, changed or removed
        if old is None:
            if finished(new):
                problems.append(f'{i}: added on {new["date"]}, on or before {new["person"]}\'s done-through '
                                f'{th_before[new["person"]]} (add a correcting entry instead)')
            continue
        if new is None:
            if old.get('billed') is True:
                problems.append(f'{i}: removed after it was billed')
            elif finished(old):
                problems.append(f'{i}: removed from {old["date"]}, on or before {old["person"]}\'s done-through '
                                f'{th_before[old["person"]]}')
            continue
        changed = {k for k in set(old) | set(new) if old.get(k) != new.get(k)}
        if changed <= BILLING_FIELDS:
            continue
        if old.get('billed') is True:
            problems.append(f'{i}: changed ({", ".join(sorted(changed))}) after it was billed '
                            '(add a correcting entry instead)')
            continue
        if finished(old) or finished(new):
            who = new['person'] if finished(new) else old['person']
            problems.append(f'{i}: changed ({", ".join(sorted(changed))}) on or before {who}\'s done-through '
                            f'{th_before[who]}')
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('repo')
    ap.add_argument('--from', dest='rev_from', default='HEAD')
    ap.add_argument('--to', dest='rev_to')
    a = ap.parse_args(argv)
    problems = check(a.repo, a.rev_from, a.rev_to)
    for p in problems:
        print(p)
    if problems:
        sys.exit(1)
    print('done-through: ok')


if __name__ == '__main__':
    main()

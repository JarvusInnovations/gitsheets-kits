#!/usr/bin/env python3
"""Tests for the sync module library (sync/synclib.py), with no network and
no gitsheets: manifests against their schema, both reference spellings, the
stub mode and paging, source and state files, and the lineage, reference and
claimed-exactly-once checks on repositories built with git plumbing, and the
three-way comparison (sync/threeway.py).

    python3 -I tests/test_sync_lib.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(KIT, 'sync'))
os.environ['SYNC_MODULES_PATH'] = os.path.join(HERE, 'sync-modules')
for k, v in {'GIT_AUTHOR_NAME': 'test', 'GIT_AUTHOR_EMAIL': 'test@example.invalid',
             'GIT_COMMITTER_NAME': 'test', 'GIT_COMMITTER_EMAIL': 'test@example.invalid'}.items():
    os.environ[k] = v
import synclib as sl  # noqa: E402
import threeway as tw  # noqa: E402

with open(sl.SCHEMA_PATH) as fh:
    SCHEMA = json.load(fh)


def manifest_data(module):
    with open(os.path.join(sl.find_module(module), 'module.toml'), 'rb') as fh:
        return tomllib.load(fh)


class ManifestSchema(unittest.TestCase):
    def test_real_and_test_double_manifests_conform(self):
        found = sorted(d for base in sl.module_dirs() if os.path.isdir(base) for d in os.listdir(base)
                       if os.path.isfile(os.path.join(base, d, 'module.toml')))
        self.assertTrue({'harvest', 'xero', 'fake-books', 'fake-pull'} <= set(found), found)
        for m in found:
            self.assertEqual(sl.validate_schema(manifest_data(m), SCHEMA), [], m)
            self.assertEqual(sl.load_manifest(m).id, m)

    def refused(self, change, expect):
        d = manifest_data('harvest')
        change(d)
        errs = sl.validate_schema(d, SCHEMA)
        self.assertTrue(errs, f'accepted: {expect}')
        self.assertTrue(any(expect in e for e in errs), errs)

    def test_refusals(self):
        self.refused(lambda d: d.pop('direction'), 'direction is required')
        self.refused(lambda d: d.update(direction='push'), 'must be one of')
        self.refused(lambda d: d['commands'].update(push=['sync.sh']), 'must not match')
        self.refused(lambda d: d['mirror']['schemas'].update(source='generated'), 'generate is required')
        self.refused(lambda d: d['mirror']['schemas'].update(generate=['x']), 'must not match')
        self.refused(lambda d: d.update(credentials=['token=abc123']), 'does not match')
        self.refused(lambda d: d.update(credentials={'HARVEST_ACCESS_TOKEN': 'abc'}), 'is not of type array')
        self.refused(lambda d: d['mirror'].pop('watermark_sheet'), 'watermark_sheet is required')
        self.refused(lambda d: d['mirror'].update(mode='sometimes'), 'must be one of')
        self.refused(lambda d: d['map'].pop('consumes'), 'consumes is required')
        self.refused(lambda d: d['mirror']['sheets'][0].update(resource='a//b'), 'does not match')
        self.refused(lambda d: d['commands'].pop('map'), 'map is required')
        self.refused(lambda d: d.pop('map'), 'must not match')
        self.refused(lambda d: d['mirror']['schemas'].pop('contracts'), 'contracts is required')
        self.refused(lambda d: d['mirror']['schemas'].update(source='inferred'), 'must not match')
        self.refused(lambda d: d['mirror']['sheets'][0].pop('contract'), 'contract is required')
        self.refused(lambda d: d.update(interface=2), 'must be 1')
        self.refused(lambda d: d.update(secret='x'), 'secret is not allowed')
        self.refused(lambda d: d['map']['produces'][0].update(added=['x.y']), 'does not match')

    def test_pull_push_needs_a_push_command(self):
        d = manifest_data('fake-books')
        del d['commands']['push']
        self.assertTrue(sl.validate_schema(d, SCHEMA))

    def test_library_refuses_a_pull_module_with_push_and_a_wrong_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod = os.path.join(tmp, 'harvest')
            shutil.copytree(sl.find_module('harvest'), mod, ignore=shutil.ignore_patterns('tests', '__pycache__'))
            with open(os.path.join(mod, 'module.toml')) as fh:
                text = fh.read()
            with open(os.path.join(mod, 'module.toml'), 'w') as fh:
                fh.write(text.replace('map = ["map.sh"]', 'map = ["map.sh"]\npush = ["sync.sh"]'))
            with self.assertRaises(sl.SyncError) as cm:
                sl.load_manifest(mod)
            self.assertEqual(cm.exception.code, 2)
            self.assertIn('pull', str(cm.exception))
            other = os.path.join(tmp, 'other')
            os.rename(mod, other)
            with open(os.path.join(other, 'module.toml'), 'w') as fh:
                fh.write(text)
            with self.assertRaises(sl.SyncError) as cm:
                sl.load_manifest(other)
            self.assertIn('not the directory name', str(cm.exception))


class References(unittest.TestCase):
    def setUp(self):
        self.r = sl.Resolver({'harvest': sl.load_manifest('harvest'), 'books': sl.load_manifest('fake-books')})

    def test_both_spellings_are_one_value(self):
        pairs = [('harvest:time_entries/5001', 'harvest:time-entries:5001'),
                 ('harvest:invoices/9001/payments/8101', 'harvest:invoice-payments:8101'),
                 ('harvest:users/11/cost_rates/7102', 'harvest:user-cost-rates:7102'),
                 ('harvest:projects/102/user_assignments/4002', 'harvest:project-user-assignments:4002'),
                 ('harvest:projects/101', 'harvest:projects:101')]
        for older, canonical in pairs:
            a, b = self.r.parse(older), self.r.parse(canonical)
            self.assertIsNotNone(a, older)
            self.assertEqual(a, b, older)
            self.assertEqual(sl.format_ref(a), canonical)

    def test_older_spelling_carries_parent_ids_and_drops_a_qualifier(self):
        a = self.r.parse('harvest:invoices/9001/payments/8101')
        self.assertEqual(a.parts, (('invoice_id', '9001'),))
        q = self.r.parse('harvest:projects/102/user_assignments/4002@2026-04-25')
        self.assertEqual(q, sl.Ref('harvest', 'project-user-assignments', '4002'))

    def test_canonical_key_may_hold_colons(self):
        self.assertEqual(sl.parse_ref('books:contacts:a:b').key, 'a:b')

    def test_not_references(self):
        for text in ('acme', 'harvest:', 'nowhere:time_entries/1', 'harvest:no_such/1', 'other:sheet:1', 42, None):
            self.assertIsNone(self.r.parse(text), text)
        self.assertIsNone(sl.parse_ref('harvest:time_entries/1'))  # no resolver: the older spelling needs one

    def test_system_resolves_to_a_source_of_another_name(self):
        r = sl.Resolver({'timekeeping': sl.load_manifest('harvest')})
        self.assertEqual(r.parse('harvest:time_entries/5001'), sl.Ref('timekeeping', 'time-entries', '5001'))

    def test_references_in_a_record_at_any_depth(self):
        rec = {'origin': 'harvest:users/11', 'cost_rates': [{'origin': 'harvest:users/11/cost_rates/7101'}],
               'x_harvest': {'note': 'harvest:users/12'}}
        self.assertEqual([t for _w, t in sl.references_in(rec)],
                         ['harvest:users/11', 'harvest:users/11/cost_rates/7101'])


class Paging(unittest.TestCase):
    def test_stub_pages_totals_and_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'things'))
            api = 'https://api.example.invalid/v1'
            pages = {1: {'things': [{'id': 1}, {'id': 2}], 'total': 3, 'next': f'{api}/things?page=2'},
                     2: {'things': [{'id': 3}], 'total': 3, 'next': None}}
            for n, body in pages.items():
                with open(os.path.join(tmp, 'things', f'page-{n}.json'), 'w') as fh:
                    json.dump(body, fh)
            log = os.path.join(tmp, 'log')

            def get(url):
                return sl.stub_get(tmp, url, log)

            got = sl.fetch_pages(get, f'{api}/things?per_page=2', lambda p: p['things'], lambda p: p['next'],
                                 lambda p: p['total'])
            self.assertEqual([t['id'] for t in got], [1, 2, 3])
            with open(log) as fh:
                self.assertEqual(fh.read().split(), [f'{api}/things?per_page=2', f'{api}/things?page=2'])
            self.assertEqual(sl.stub_get(tmp, f'{api}/missing')[0], 404)
            with open(os.path.join(tmp, 'things', 'page-2.status'), 'w') as fh:
                fh.write('429\n')
            with self.assertRaisesRegex(sl.SyncError, r'\(page 2\) returned HTTP 429'):
                sl.fetch_pages(get, f'{api}/things', lambda p: p['things'], lambda p: p['next'])
            os.remove(os.path.join(tmp, 'things', 'page-2.status'))
            with self.assertRaisesRegex(sl.SyncError, 'announced 5'):
                sl.fetch_pages(get, f'{api}/things', lambda p: p['things'], lambda p: p['next'], lambda p: 5)
            with self.assertRaisesRegex(sl.SyncError, 'refusing to follow'):
                sl.fetch_pages(get, f'{api}/things', lambda p: p['things'],
                               lambda p: 'https://elsewhere.invalid/x' if p['next'] else None)


def toml(rec):
    return ''.join(f'{k} = {json.dumps(v)}\n' for k, v in sorted(rec.items())).encode()


class Workspace:
    """A repository with a books mirror line and a data branch, built with
    plumbing. Sheets are plain TOML with their configs."""

    def __init__(self, tmp):
        self.repo = tmp
        subprocess.run(['git', 'init', '-q', '-b', 'main', tmp], check=True)
        self.mirror = []
        self.data = None

    def mirror_commit(self, contacts):
        files = {'.gitsheets/contacts.toml': b"[gitsheet]\nroot = 'contacts'\npath = '${{ id }}'\n"}
        for c in contacts:
            files[f'contacts/{c["id"]}.toml'] = toml(c)
        tree = sl.write_tree(self.repo, None, files)
        c = sl.commit_tree(self.repo, tree, self.mirror[-1:], 'mirror\n')
        self.mirror.append(c)
        return c

    def data_tree(self, customers, pin=None, skipped=(), base=None):
        files = {'.gitsheets/customers.toml': b"[gitsheet]\nroot = 'customers'\npath = '${{ id }}'\n"}
        for c in customers:
            files[f'customers/{c["id"]}.toml'] = toml(c)
        if pin:
            files[sl.source_path('books')] = sl.render_declaration('refs/heads/mirror/books')
            files[sl.state_path('books')] = sl.render_state('books', 'fake-books', pin, skipped)
        return sl.write_tree(self.repo, None, files)

    def commit_data(self, tree, parents=None, message='work\n'):
        parents = parents if parents is not None else ([self.data] if self.data else [])
        self.data = sl.commit_tree(self.repo, tree, parents, message)
        subprocess.run(['git', '-C', self.repo, 'update-ref', 'refs/heads/data', self.data], check=True)
        return self.data

    def reconcile(self, customers, mirror, skipped=()):
        tree = self.data_tree(customers, mirror, skipped)
        return self.commit_data(tree, [self.data, mirror], f'reconcile\n\nReconciled: books={mirror}\n')


C = [{'id': 1, 'display_name': 'One'}, {'id': 2, 'display_name': 'Two'},
     {'id': 3, 'display_name': 'Three', 'archived': True}]


def cust(n, ref=None):
    return {'id': f'books-{n}', 'name': f'N{n}', 'origin': ref or f'books:contacts:{n}'}


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.w = Workspace(self.tmp)
        self.w.commit_data(self.w.data_tree([]))
        self.m1 = self.w.mirror_commit(C)
        self.skip3 = [{'ref': 'books:contacts:3', 'reason': 'archived'}]
        self.w.reconcile([cust(1), cust(2)], self.m1, self.skip3)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def tree(self, treeish=None):
        return sl.Tree(self.tmp, treeish or self.w.data)

    def claims(self, tree):
        rows, errs = sl.check_claims(self.tmp, sl.Tree(self.tmp, tree))
        return rows[0], errs

    def test_claims_clean_with_a_skip(self):
        row, errs = self.claims(self.w.data)
        self.assertEqual(errs, [])
        self.assertEqual((row['records'], row['claimed'], row['skipped']), (3, 2, 1))

    def test_claims_unclaimed(self):
        row, errs = self.claims(self.w.data_tree([cust(1)], self.m1, self.skip3))
        self.assertEqual(row['unclaimed'], 1)
        self.assertEqual(errs, ['books:contacts:2: claimed by no customers record and not skipped'])

    def test_claims_double_claimed(self):
        row, errs = self.claims(self.w.data_tree([cust(1), cust(2), {**cust(9), 'origin': 'books:contacts:2'}],
                                                 self.m1, self.skip3))
        self.assertEqual(row['claimed_twice'], 1)
        self.assertEqual(errs, ['books:contacts:2: claimed by 2 customers records'])

    def test_claims_claimed_and_skipped(self):
        row, errs = self.claims(self.w.data_tree([cust(1), cust(2), cust(3)], self.m1, self.skip3))
        self.assertEqual(row['claimed_and_skipped'], 1)

    def test_claims_unclaimed_without_a_reason(self):
        _row, errs = self.claims(self.w.data_tree([cust(1), cust(2)], self.m1,
                                                  [{'ref': 'books:contacts:3', 'reason': ''}]))
        self.assertTrue(any('has no reason' in e for e in errs), errs)
        self.assertTrue(any('books:contacts:3: claimed by no' in e for e in errs), errs)

    def test_references_resolve_at_the_pin_only(self):
        counts, errs = sl.check_references(self.tmp, self.tree())
        self.assertEqual((counts['checked'], errs), (2, []))
        m2 = self.w.mirror_commit(C + [{'id': 4, 'display_name': 'Four'}])
        early = self.w.data_tree([cust(1), cust(2), cust(4)], self.m1, self.skip3)
        _c, errs = sl.check_references(self.tmp, sl.Tree(self.tmp, early))
        self.assertEqual(len(errs), 1)
        self.assertIn('customers/books-4.toml origin books:contacts:4: no record 4 in contacts', errs[0])
        moved = self.w.data_tree([cust(1), cust(2), cust(4)], m2, self.skip3)
        self.assertEqual(sl.check_references(self.tmp, sl.Tree(self.tmp, moved))[1], [])

    def test_references_fail_when_the_pin_moves_past_a_deleted_record(self):
        m2 = self.w.mirror_commit([C[0], C[2]])
        _c, errs = sl.check_references(self.tmp, sl.Tree(self.tmp, self.w.data_tree([cust(1), cust(2)], m2)))
        self.assertEqual(len(errs), 1)
        self.assertIn('books:contacts:2: no record 2', errs[0])

    def test_lineage_clean_and_merge_base(self):
        m2 = self.w.mirror_commit(C + [{'id': 4, 'display_name': 'Four'}])
        self.w.reconcile([cust(1), cust(2), cust(4)], m2, self.skip3)
        counts, errs = sl.check_lineage(self.tmp, 'data')
        self.assertEqual(errs, [])
        self.assertEqual(counts['reconcile_commits'], 2)
        m3 = self.w.mirror_commit(C)
        base = sl.git(self.tmp, 'merge-base', 'data', m3).decode().strip()
        self.assertEqual(base, m2)

    def test_lineage_pin_moved_without_a_trailer(self):
        m2 = self.w.mirror_commit(C)
        self.w.commit_data(self.w.data_tree([cust(1), cust(2)], m2, self.skip3))
        _c, errs = sl.check_lineage(self.tmp, 'data')
        self.assertTrue(any('moves the pin of books with no Reconciled trailer' in e for e in errs), errs)

    def test_lineage_trailer_names_no_parent(self):
        m2 = self.w.mirror_commit(C)
        self.w.commit_data(self.w.data_tree([cust(1), cust(2)], m2, self.skip3), [self.w.data],
                           f'reconcile\n\nReconciled: books={m2}\n')
        _c, errs = sl.check_lineage(self.tmp, 'data')
        self.assertTrue(any('is not one of its extra parents' in e for e in errs), errs)
        self.assertTrue(any('not reachable from the tip' in e for e in errs), errs)

    def test_lineage_trailer_and_pin_disagree(self):
        m2, m3 = self.w.mirror_commit(C), self.w.mirror_commit(C)
        self.w.commit_data(self.w.data_tree([cust(1), cust(2)], m2, self.skip3), [self.w.data, m3],
                           f'reconcile\n\nReconciled: books={m3}\n')
        _c, errs = sl.check_lineage(self.tmp, 'data')
        self.assertTrue(any('pins' in e and 'Reconciled books=' in e for e in errs), errs)

    def test_lineage_a_source_moved_by_gitsheets_keeps_the_pin(self):
        m2 = self.w.mirror_commit(C)
        self.w.commit_data(self.w.data_tree([cust(1), cust(2)], self.m1, self.skip3), [self.w.data, m2],
                           f'Reconcile books\n\nReconciled: books={m2}\n')
        self.assertEqual(sl.check_lineage(self.tmp, 'data')[1], [])
        self.assertEqual(sl.standing_at(self.tmp, self.w.data, 'books'), m2)
        self.assertEqual(sl.read_state(self.tree(), 'books')['reconciled'], self.m1)

    def test_lineage_a_reconcile_without_a_declaration(self):
        m2 = self.w.mirror_commit(C)
        tree = sl.write_tree(self.tmp, self.w.data_tree([cust(1), cust(2)], m2, self.skip3),
                             {sl.source_path('books'): None})
        self.w.commit_data(tree, [self.w.data, m2], f'reconcile\n\nReconciled: books={m2}\n')
        _c, errs = sl.check_lineage(self.tmp, 'data')
        self.assertTrue(any('has no .gitsheets/sources/books.toml' in e for e in errs), errs)

    def test_the_older_place_of_the_state_is_still_read(self):
        older = {sl.source_path('books'): sl.render_state('books', 'fake-books', self.m1, self.skip3),
                 sl.state_path('books'): None}
        tree = sl.write_tree(self.tmp, self.w.data_tree([cust(1), cust(2)], self.m1, self.skip3), older)
        self.w.data = sl.git(self.tmp, 'rev-parse', 'data^').decode().strip()
        self.w.commit_data(tree, [self.w.data, self.m1], f'reconcile\n\nReconciled: books={self.m1}\n')
        t = self.tree()
        self.assertEqual((sl.read_state(t, 'books')['reconciled'], sl.declared_ref(t, 'books')), (self.m1, None))
        self.assertEqual((list(sl.states_in(t)), sl.declared_in(t)), (['books'], {}))
        self.assertEqual(self.claims(self.w.data)[1], [])
        # Moving it to its own file is no move of the pin.
        self.w.commit_data(self.w.data_tree([cust(1), cust(2)], self.m1, self.skip3))
        self.assertEqual(sl.check_lineage(self.tmp, 'data')[1], [])

    def test_lineage_mirror_files_in_the_working_tree(self):
        m2 = self.w.mirror_commit(C)
        files = {f'contacts/{c["id"]}.toml': toml(c) for c in C}
        tree = sl.write_tree(self.tmp, self.w.data_tree([cust(1), cust(2)], m2, self.skip3), files)
        self.w.commit_data(tree, [self.w.data, m2], f'reconcile\n\nReconciled: books={m2}\n')
        _c, errs = sl.check_lineage(self.tmp, 'data')
        self.assertTrue(any('changes contacts/1.toml, which is not a working record' in e for e in errs), errs)

    def test_state_file_round_trip(self):
        text = sl.render_state('books', 'fake-books', self.m1, [{'ref': 'b', 'reason': 'x'}, {'ref': 'a', 'reason': 'y'}])
        data = tomllib.loads(text.decode())
        self.assertEqual(data['reconciled'], self.m1)
        self.assertEqual([s['ref'] for s in data['skipped']], ['a', 'b'])
        self.assertEqual(sl.read_state(self.tree(), 'books')['module'], 'fake-books')
        self.assertEqual(sl.declared_in(self.tree()), {'books': 'refs/heads/mirror/books'})



class ThreeWay(unittest.TestCase):
    B = {'id': 'a', 'origin': 'v:x:1', 'n': 1, 'm': 2, 'x': {'at': 'then', 'k': [1, 2]}}

    def merge(self, ours, theirs, **kw):
        return tw.merge_record(self.B, {**self.B, **ours}, {**self.B, **theirs}, **kw)

    def test_fields_changed_on_different_sides_merge(self):
        m = self.merge({'n': 5, 'mine': True}, {'m': 6, 'x': {'at': 'now', 'k': [1, 2]}})
        self.assertEqual(m.conflicts, [])
        self.assertEqual(m.record, {**self.B, 'n': 5, 'mine': True, 'm': 6, 'x': {'at': 'now', 'k': [1, 2]}})
        self.assertEqual((m.taken, m.local), (['m', 'x.at'], ['mine', 'n']))

    def test_a_field_removed_on_one_side_is_removed(self):
        theirs = {k: v for k, v in self.B.items() if k != 'n'}
        self.assertNotIn('n', tw.merge_record(self.B, {**self.B, 'm': 9}, theirs).record)

    def test_same_change_on_both_sides_and_float_spelling_are_no_conflict(self):
        self.assertEqual(self.merge({'n': 7}, {'n': 7.0}).conflicts, [])

    def test_a_conflict_leaves_the_record_and_keeps_the_base_of_every_waiting_change(self):
        m = self.merge({'n': 5}, {'n': 6, 'm': 3})
        self.assertEqual((m.record['n'], m.record['m'], m.conflicts), (5, 2, ['n']))
        self.assertEqual(m.base, {'n': tw.digest(1), 'm': tw.digest(2)})
        # The next run's base is the source's version; the kept digests still say what changed.
        theirs = {**self.B, 'n': 6, 'm': 3}
        again = tw.merge_record(theirs, {**self.B, 'n': 5}, theirs, held=m.base)
        self.assertEqual((again.conflicts, again.base), (['n'], m.base))
        agreed = tw.merge_record(theirs, {**self.B, 'n': 6}, theirs, held=m.base)
        self.assertEqual((agreed.conflicts, agreed.record), ([], theirs))

    def test_fields_that_go_together(self):
        self.assertEqual(self.merge({'n': 5}, {'m': 6}, units=[['n', 'm']]).conflicts, ['m', 'n'])
        self.assertEqual(self.merge({'n': 5}, {}, units=[['n', 'm']]).conflicts, [])

    def test_a_table_against_a_value_is_a_conflict(self):
        self.assertTrue(self.merge({'x': 'flat'}, {'x': {'at': 'now', 'k': [1, 2]}}).conflicts)

    def test_an_unknown_base_never_overwrites(self):
        self.assertEqual(tw.merge_record(None, self.B, {**self.B, 'n': 2}).conflicts, ['n'])

    def plan(self, theirs, ours, base=None, **kw):
        after = tw.State()
        p = tw.plan_sheet('s', base or {}, theirs, ours, kw.pop('foreign', set()), lambda ref: kw.get('gone'),
                          kw.pop('before', tw.State()), after, **{k: v for k, v in kw.items() if k != 'gone'})
        return p, after

    def test_a_waiting_deletion_still_knows_later_whether_it_was_edited(self):
        r = self.B['origin']
        _p, after = self.plan({}, {r: [('a', self.B)]}, {r: self.B}, gone='deleted')
        for ours, delete, removed in ((self.B, True, ['a']), ({**self.B, 'n': 9}, True, []), (self.B, False, [])):
            p, _a = self.plan({}, {r: [('a', ours)]}, gone='deleted', before=after, delete=delete)
            self.assertEqual(p.remove, removed)

    def test_an_id_held_by_a_record_made_here_is_not_overwritten(self):
        r = self.B['origin']
        p, after = self.plan({r: self.B}, {}, first=True, foreign={'a'})
        self.assertEqual((p.write, p.counts['conflicts'], p.skipped[0]['reason']), ([], 1, 'id_taken_in_workspace'))
        # Once the id is free the record comes in: it was never here to be deleted.
        p, _a = self.plan({r: self.B}, {}, {r: self.B}, before=after)
        self.assertEqual(p.write, [self.B])

    def test_a_record_in_the_workspace_twice_is_left_until_told(self):
        r = self.B['origin']
        twice = {r: [('old/a', self.B), ('new/a', self.B)]}
        p, _a = self.plan({r: self.B}, twice, {r: self.B})
        self.assertEqual((p.write, p.remove, p.counts['conflicts']), ([], [], 1))
        p, _a = self.plan({r: self.B}, twice, {r: self.B}, take={r})
        self.assertEqual((p.write, p.old_paths), ([self.B], {'a': ['old/a', 'new/a']}))

    def test_a_field_the_mapping_gained_comes_in_once(self):
        r = self.B['origin']
        new = {**self.B, 'k': ['p', 'q']}   # what both mirror commits map to now

        def after(ours, **kw):
            p, _a = self.plan({r: new}, {r: [('a', ours)]} if ours else {}, {r: new}, **kw)
            return p
        # Without new_fields the gained field looks like one removed here, and stays out.
        self.assertEqual(after(self.B).write, [])
        p = after({**self.B, 'n': 9}, new_fields=['k'])
        self.assertEqual((p.write, p.counts['merged']), ([{**new, 'n': 9}], 1))
        p = after({**self.B, 'k': ['mine']}, new_fields=['k'])
        self.assertEqual((p.write, p.counts['conflicts']), ([], 1))
        # A record deleted here is not in conflict because its mapping grew.
        p = after(None, new_fields=['k'])
        self.assertEqual((p.write, p.counts['deleted here'], p.counts['conflicts']), ([], 1, 0))

    def test_a_gained_field_waits_with_a_conflict_and_comes_in_once_it_is_settled(self):
        r = self.B['origin']
        new = {**self.B, 'n': 6, 'k': ['p']}
        p, after = self.plan({r: new}, {r: [('a', {**self.B, 'n': 5})]}, {r: {**self.B, 'k': ['p']}}, new_fields=['k'])
        self.assertEqual((p.write, p.counts['conflicts']), ([], 1))
        p, _a = self.plan({r: new}, {r: [('a', {**self.B, 'n': 6})]}, {r: new}, before=after)
        self.assertEqual(p.write, [new])

    def test_the_gained_fields_are_written_to_both_files(self):
        m = sl.load_manifest('harvest')
        self.assertIn('projects.tasks', m.added)
        for text in (sl.render_import('b', 'harvest', '0' * 40, added=m.added),
                     sl.render_state('b', 'harvest', '0' * 40, added=m.added)):
            self.assertEqual(tomllib.loads(text.decode())['added'], m.added)
        self.assertNotIn(b'added', sl.render_state('b', 'fake-books', '0' * 40))

    def test_open_state_round_trips_through_the_files(self):
        st = tw.State({('s', 'v:x:1'): {'kind': 'fields', 'base': {'x.at': 'd1', 'n': ''}},
                       ('s', 'v:x:2'): {'kind': 'id-taken', 'base': {}}}, {('s', 'v:x:3'): 'd2'})
        for text in (sl.render_import('b', 'fake-books', '0' * 40, st),
                     sl.render_state('b', 'fake-books', '0' * 40, [{'ref': 'r', 'reason': 'x'}], st)):
            self.assertEqual(tw.State.read(tomllib.loads(text.decode())), st)


if __name__ == '__main__':
    result = unittest.main(exit=False, verbosity=1).result
    print('== all tests passed' if result.wasSuccessful() else '== FAILED')
    sys.exit(0 if result.wasSuccessful() else 1)

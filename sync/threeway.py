"""Bringing a mirror's mapped records into a workspace without losing work
(specs/sync-modules.md, "Bringing records in").

Every record that came from the source is compared three ways: the mapping of
the mirror commit the workspace was last brought up to (base), the mapping of
the new one (theirs), and the workspace's own record (ours). merge_record and
plan_sheet are pure: they read and write no repository.

A base value is only ever compared, so it is held as a digest. That is what
lets the workspace's state file carry the base of an unsettled conflict from
one run to the next without a second copy of the record.
"""
import collections
import dataclasses
import hashlib
import json

ABSENT = ''        # the digest of a field that is not there
UNKNOWN = '?'      # a base nobody recorded: equal to nothing

CATEGORIES = ('added', 'updated', 'merged', 'deleted', 'moved', 'unchanged', 'local edits kept',
              'deleted here', 'conflicts', 'deletions waiting')


def _norm(v):
    """A value as it compares: TOML and JSON spell a whole float differently."""
    if isinstance(v, bool) or v is None or isinstance(v, (int, str)):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else v
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_norm(x) for x in v]
    return v.isoformat() if hasattr(v, 'isoformat') else str(v)


def digest(v):
    text = json.dumps(_norm(v), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def flatten(record, at=()):
    """{path tuple: value}: tables are walked, lists and scalars are values."""
    out = {}
    for k, v in record.items():
        if isinstance(v, dict) and v:
            out.update(flatten(v, at + (k,)))
        else:
            out[at + (k,)] = v
    return out


def unflatten(flat):
    out = {}
    for path, v in flat.items():
        node = out
        for k in path[:-1]:
            node = node.setdefault(k, {})
        node[path[-1]] = v
    return out


def dotted(path):
    return '.'.join(path)


@dataclasses.dataclass
class Merge:
    record: dict      # the merged record; ours, untouched, when there is a conflict
    conflicts: list   # the fields both sides changed, dotted
    base: dict        # with a conflict: {field: digest of its base} for every source change not applied
    taken: list       # the fields taken from the source
    local: list       # the fields only the workspace changed


def merge_record(base, ours, theirs, units=(), held=None):
    """Merge one record field by field. base is a record, or None when unknown.
    held gives base digests that override base's: those of a conflict still
    open. units are lists of top-level fields that mean something only
    together: a unit both sides changed is a conflict, whichever of its fields
    each changed."""
    held = held or {}
    b = {p: digest(v) for p, v in flatten(base or {}).items()}
    o, t = flatten(ours), flatten(theirs)
    od = {p: digest(v) for p, v in o.items()}
    td = {p: digest(v) for p, v in t.items()}
    paths = sorted(set(b) | set(o) | set(t))
    unknown = ABSENT if base is not None else UNKNOWN

    def base_of(p):
        return held.get(dotted(p), b.get(p, unknown))

    taken, local, conflicts = set(), set(), set()
    for p in paths:
        bv, ov, tv = base_of(p), od.get(p, ABSENT), td.get(p, ABSENT)
        if ov == tv:
            continue
        if bv == tv:
            local.add(p)
        elif bv == ov:
            taken.add(p)
        else:
            conflicts.add(p)
    # A table on one side and a value on the other cannot be combined.
    result = {p for p in paths if (p in t if p in taken else p in o)}
    for p in taken:
        for q in result:
            short, long = sorted((p, q), key=len)
            if p != q and len(short) < len(long) and long[:len(short)] == short:
                conflicts.add(p)
    for unit in units:
        inside = {p for p in paths if p[0] in unit}
        if inside & (taken | conflicts) and inside & (local | conflicts):
            conflicts |= inside & (taken | local)
    taken -= conflicts
    if conflicts:
        waiting = {p for p in conflicts | taken if base_of(p) != td.get(p, ABSENT)}
        return Merge(ours, sorted(map(dotted, conflicts)), {dotted(p): base_of(p) for p in sorted(waiting)}, [],
                     sorted(map(dotted, local - conflicts)))
    merged = {p: (t[p] if p in taken else o[p]) for p in result}
    return Merge(unflatten(merged), [], {}, sorted(map(dotted, taken)), sorted(map(dotted, local)))


@dataclasses.dataclass
class State:
    """What a workspace remembers of its last import besides the pin, by
    (sheet, ref): open conflicts, and records whose source record is gone."""
    conflicts: dict = dataclasses.field(default_factory=dict)   # -> {'kind': ..., 'base': {field: digest}}
    gone: dict = dataclasses.field(default_factory=dict)        # -> digest of the record as last imported

    @classmethod
    def read(cls, data):
        s = cls()
        for c in (data or {}).get('conflicts', []):
            s.conflicts[c['sheet'], c['ref']] = {'kind': c['kind'], 'base': dict(c.get('base', {}))}
        for d in (data or {}).get('gone', []):
            s.gone[d['sheet'], d['ref']] = d['base']
        return s


@dataclasses.dataclass
class Plan:
    write: list = dataclasses.field(default_factory=list)       # records to upsert
    remove: list = dataclasses.field(default_factory=list)      # paths to delete
    old_paths: dict = dataclasses.field(default_factory=dict)   # id -> the paths a written record has now
    lines: list = dataclasses.field(default_factory=list)       # (category, ref, detail)
    skipped: list = dataclasses.field(default_factory=list)     # {'ref', 'reason'}: mapped, but not in the workspace
    counts: collections.Counter = dataclasses.field(default_factory=collections.Counter)

    def note(self, category, ref=None, detail=''):
        self.counts[category] += 1
        if ref:
            self.lines.append((category, ref, detail))


def plan_sheet(sheet, base, theirs, ours, foreign_ids, gone, before, after, units=(), take=(), keep=(),
               delete=False, first=False, module_conflicts=(), new_fields=()):
    """What to do with one sheet.

    base, theirs   {ref: record} as the two mirror commits map
    ours           {ref: [(path, record)]}: the workspace's records from this source
    foreign_ids    ids held by the workspace's other records, which are never touched
    gone(ref)      why the source no longer has a record for ref, or None while it does
    before, after  the State read, and the one being built for the next run
    first          nothing was ever imported from this source: every record is new
    new_fields     fields the mapping gained that this workspace was never given:
                   the base is compared without them, so they come in as a
                   change in the source does
    """
    mapped_base = base
    if new_fields:
        base = {ref: {k: v for k, v in r.items() if k not in new_fields} for ref, r in base.items()}
    plan = Plan()

    def conflict(ref, kind, detail, fields=None, store=True):
        plan.note('conflicts', ref, detail)
        if store:
            after.conflicts[sheet, ref] = {'kind': kind, 'base': fields or {}}

    for ref in sorted(set(theirs) | set(ours), key=lambda r: (len(r), r)):
        t, copies, b = theirs.get(ref), ours.get(ref, []), base.get(ref)
        was = before.conflicts.get((sheet, ref))
        if len(copies) > 1:
            if t is not None and ref in take:
                plan.write.append(t)
                plan.old_paths[t['id']] = [p for p, _r in copies]
                plan.note('updated', ref, f'{len(copies)} copies replaced by the source\'s record')
            else:
                conflict(ref, 'copies', f'in the workspace {len(copies)} times: ' + ', '.join(p for p, _r in copies),
                         store=False)
            continue
        if t is None:
            why = gone(ref)
            if why is None:
                plan.note('unchanged')   # the source has it, and its mapping leaves the record as it is
                continue
            path, o = copies[0]
            last = digest(b) if b is not None else before.gone.get((sheet, ref), UNKNOWN)
            clean = digest(o) == last
            if ref in take or (delete and clean and ref not in keep):
                plan.remove.append(path)
                plan.note('deleted', ref, why)
                continue
            after.gone[sheet, ref] = last
            if clean or ref in keep:
                plan.note('deletions waiting', ref, why)
            else:
                conflict(ref, 'gone', f'{why}, and ' + ('it is not known whether it was edited here' if last == UNKNOWN
                                                        else 'edited here'), store=False)
            continue
        if not copies:
            if t['id'] in foreign_ids:
                conflict(ref, 'id-taken', f'its id {t["id"]} belongs to a record not from this source')
                plan.skipped.append({'ref': ref, 'reason': 'id_taken_in_workspace'})
                continue
            fresh = first or b is None or (was and was['kind'] == 'id-taken')
            open_here = was and was['kind'] == 'deleted-here'
            if ref in take or (fresh and not open_here):
                plan.write.append(t)
                plan.note('added', ref)
            elif ref not in keep and (open_here or digest(mapped_base[ref]) != digest(t)):
                conflict(ref, 'deleted-here', 'deleted here, and changed in the source')
                plan.skipped.append({'ref': ref, 'reason': 'deleted_in_workspace'})
            else:
                plan.note('deleted here', ref)
                plan.skipped.append({'ref': ref, 'reason': 'deleted_in_workspace'})
            continue
        path, o = copies[0]
        if digest(o) == digest(t):
            plan.note('unchanged')
            continue
        if ref in keep:
            plan.note('local edits kept', ref)
            continue
        if ref in take:
            plan.write.append(t)
            plan.old_paths[t['id']] = [path]
            plan.note('updated', ref, 'the source\'s record taken whole')
            continue
        m = merge_record(b, o, t, units, was['base'] if was and was['kind'] == 'fields' else None)
        if m.conflicts:
            conflict(ref, 'fields', 'changed here and in the source: ' + ', '.join(m.conflicts), m.base)
        elif not m.taken:
            plan.note('local edits kept', ref, ', '.join(m.local))
        else:
            plan.write.append(m.record)
            plan.old_paths[m.record['id']] = [path]
            detail = ', '.join(m.taken)
            plan.note('merged' if m.local else 'updated', ref,
                      detail + (f' (kept from here: {", ".join(m.local)})' if m.local else ''))

    for c in module_conflicts:
        ref = c['ref']
        if ref in keep:
            plan.note('local edits kept', ref, ', '.join(c.get('fields', [])))
        elif ref in take:
            plan.write.append(c['record'])
            plan.note('added', ref)
        else:
            conflict(ref, 'mapping', c['reason'])
    return plan

"""The rate lookup rule (specs/payments-and-rates.md), for billable rates
(gitsheets.io/timesheet/rate/v1) and cost rates (gitsheets.io/timesheet/cost-rate/v1).

Records are grouped by their exact scope. Within a group the current record on
a date is the one with the latest starts_on on or before it (absent counts as
earliest); it applies unless its ends_on is before the date. A billable rate is
the applying record of the most specific matching group, in SCOPE_ORDER; a cost
rate is the applying record of the person's own group. A lookup gives one
record, none, or is ambiguous: two records of the winning group tie on the
latest starts_on. Standard library only.
"""
import collections

# The billable rate's resolution order: most specific scope first.
SCOPE_ORDER = (
    ('project', 'task', 'person'),
    ('project', 'task'), ('project', 'person'), ('task', 'person'),
    ('project',), ('task',), ('person',),
    (),
)

ONE, NONE, AMBIGUOUS = 'one', 'none', 'ambiguous'


def _current(records, date):
    """(record, tied) for one scope group on a date: the record with the latest
    starts_on on or before the date, if it applies, and whether another record
    of the group has that same starts_on. (None, False) when none applies."""
    started = [r for r in records if r.get('starts_on', '') <= date]
    if not started:
        return None, False
    latest = max(r.get('starts_on', '') for r in started)
    top = [r for r in started if r.get('starts_on', '') == latest]
    if all(r.get('ends_on', '9999-12-31') < date for r in top):
        return None, False
    return top[0], len(top) > 1


class _Groups:
    def __init__(self, records, fields):
        self.by_scope = collections.defaultdict(list)
        self.conflicts = 0
        for r in records:
            scope = tuple(f for f in fields if f in r)
            self.by_scope[(scope, tuple(r[f] for f in scope))].append(r)
        for rs in self.by_scope.values():
            rs.sort(key=lambda r: (r.get('starts_on', ''), r['id']))
            starts = [r.get('starts_on', '') for r in rs]
            self.conflicts += len(starts) - len(set(starts))


class Rates(_Groups):
    """Billable Rate records indexed for the resolution order."""

    def __init__(self, rates):
        super().__init__(rates, ('project', 'task', 'person'))

    def lookup(self, entry):
        """(outcome, record): outcome is ONE, NONE or AMBIGUOUS; record is the
        rate for ONE, else None."""
        for scope in SCOPE_ORDER:
            if any(f not in entry for f in scope):
                continue
            rs = self.by_scope.get((scope, tuple(entry[f] for f in scope)))
            if not rs:
                continue
            r, tied = _current(rs, entry['date'])
            if r is None:
                continue
            return (AMBIGUOUS, None) if tied else (ONE, r)
        return NONE, None

    def resolve(self, entry):
        """The rate record that prices this entry, or None (also when the
        lookup is ambiguous)."""
        return self.lookup(entry)[1]


class CostRates(_Groups):
    """Cost-rate records, one group per person."""

    def __init__(self, cost_rates):
        super().__init__(cost_rates, ('person',))

    def lookup(self, person, date):
        rs = self.by_scope.get((('person',), (person,)))
        if not rs:
            return NONE, None
        r, tied = _current(rs, date)
        if r is None:
            return NONE, None
        return (AMBIGUOUS, None) if tied else (ONE, r)

    def resolve(self, person, date):
        return self.lookup(person, date)[1]

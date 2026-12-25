#!/usr/bin/env python3
"""Author the Timesheet v1 contract documents as interchange JSON.

Run: python3 -I tools/build-contracts.py <outdir>   (or tools/vendor-contracts.sh)
Each document is then adopted with `gitsheets contracts adopt`, which renders
the canonical TOML that is the published, identity-bearing form.
"""
import json, os, sys

HOST = 'gitsheets.io/timesheet'
KEY = '^[a-z0-9]+(-[a-z0-9]+)*$'
ORIGIN = '^[a-z][a-z0-9+.-]*:[^\\s]+$'


def key(desc):
    return {'type': 'string', 'pattern': KEY, 'minLength': 1, 'maxLength': 128, 'description': desc}


def origin():
    return {
        'type': 'string', 'pattern': ORIGIN,
        'description': ('Where this record came from, when it was created in another system: '
                        '<system>:<that system\'s id>, for example harvest:time_entries/123 or '
                        'toggl:time_entries/456. The part before the first colon names the system in '
                        'lowercase; the rest is opaque to this contract. Leave it out for records '
                        'created here. Importers use it to find a record again on re-import.'),
    }


def active():
    return {'type': 'boolean', 'description': 'False when the record is archived and should not be offered for new time. Absent means active.'}


def doc(name, title, description, required, properties, extra=None):
    d = {
        '$schema': 'http://json-schema.org/draft-07/schema#',
        '$id': f'https://{HOST}/{name}/v1',
        'title': title,
        'description': description,
        'type': 'object',
        'required': required,
        'properties': properties,
    }
    if extra:
        d.update(extra)
    return d

EXT = (' Fields not defined here are allowed; name your own with an x_ prefix '
       '(x_<namespace>_<name>, or a table x_<namespace>) so a later contract version can never collide with them.')

time_entry = doc(
    'time-entry', 'Time entry',
    ('One block of time one person spent on one day. The amount of time is seconds; start and end '
     'are optional detail. A record with start and no end and no seconds is a running timer.' + EXT),
    ['id', 'person', 'date'],
    {
        'id': key('Stable identifier of this entry, unique in its sheet and never reused. Apps generate a '
                  'lowercase ULID; importers may derive one from the source id (harvest-123).'),
        'person': key('The person who did the work: the id of a person record.'),
        'date': {'type': 'string', 'format': 'date',
                 'description': ('The calendar day the time counts toward, in the person\'s own local '
                                 'time, as YYYY-MM-DD. It is the day of start when there is one, even if '
                                 'the work ran past midnight.')},
        'seconds': {'type': 'integer',
                    'description': ('How much time, in whole seconds (one hour is 3600). This is the '
                                    'amount that is totalled, approved and billed; when start and end are '
                                    'also present it may be less than end minus start (breaks). Negative '
                                    'only on a correcting entry that reverses time already counted. '
                                    'May be absent only while a timer is running; on a running timer it '
                                    'is the time already counted before the current run.')},
        'start': {'type': 'string', 'format': 'date-time',
                  'description': 'When the work started, as an RFC 3339 instant with its UTC offset (2027-01-04T09:00:00-05:00). Optional.'},
        'end': {'type': 'string', 'format': 'date-time',
                'description': 'When the work stopped, RFC 3339 with offset. Requires start. Absent with start present means the timer is running.'},
        'project': key('The project the time was spent on: the id of a project record. Optional in the contract; an organisation may require it in its own sheet schema.'),
        'task': key('What kind of work it was: the id of a task record. Optional.'),
        'notes': {'type': 'string', 'description': 'Free-text description of the work, as the person wrote it.'},
        'billable': {'type': 'boolean',
                     'description': ('Whether this time may be charged to a client. Absent means not '
                                     'stated (treat as not billable). Rates and amounts are out of scope '
                                     'for this contract.')},
        'tags': {'type': 'array', 'uniqueItems': True,
                 'items': {'type': 'string', 'minLength': 1},
                 'description': 'Free-form labels.'},
        'status': {'type': 'string', 'enum': ['open', 'submitted', 'approved', 'rejected'],
                   'description': ('Where the entry is in review. open (the default when absent): the '
                                   'person may still change it. submitted: sent for approval. approved: '
                                   'accepted, and should not be edited. rejected: sent back to the person.')},
        'billed': {'type': 'boolean',
                   'description': ('True once this time has been put on an invoice. A billed entry should '
                                   'not be edited; change it with a correcting entry instead.')},
        'invoice': {'type': 'string', 'minLength': 1,
                    'description': 'A reference to the invoice this time was billed on, in the same <system>:<id> form as origin, or any identifier the organisation uses. Optional; billed can be true without it.'},
        'corrects': key('On a correcting entry: the id of the entry it adjusts.'),
        'origin': origin(),
    },
    {
        # A running timer (start, no end) is the only record allowed to omit seconds.
        # if/else rather than anyOf so a failure reads "seconds is a required property".
        'if': {'required': ['start'], 'not': {'required': ['end']}},
        'else': {'required': ['seconds']},
        'dependencies': {'end': ['start']},
    },
)

person = doc(
    'person', 'Person',
    'Someone who records time.' + EXT,
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier, used as the person field of time entries and in file paths (ana-lima). Never reused for someone else.'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'email': {'type': 'string', 'format': 'email', 'description': 'Contact email. Optional.'},
        'timezone': {'type': 'string', 'minLength': 1,
                     'description': 'IANA time zone the person keeps their days in (America/New_York). The date of their entries is a day in this zone.'},
        'active': active(),
        'origin': origin(),
    },
)

client = doc(
    'client', 'Client',
    'An organisation that work is done for.' + EXT,
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier (acme).'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'active': active(),
        'origin': origin(),
    },
)

project = doc(
    'project', 'Project',
    'A body of work that time is recorded against, usually for one client.' + EXT,
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier (acme-website-rebuild).'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'client': key('The client the project is for: the id of a client record. Absent for internal work.'),
        'code': {'type': 'string', 'minLength': 1, 'description': 'Short code the organisation uses for the project, such as a job number. Optional.'},
        'billable': {'type': 'boolean', 'description': 'Default for new time entries on this project. Each entry records its own billable value; this is only the starting point.'},
        'starts_on': {'type': 'string', 'format': 'date', 'description': 'First day of the project, YYYY-MM-DD. Optional.'},
        'ends_on': {'type': 'string', 'format': 'date', 'description': 'Last day of the project, YYYY-MM-DD. Optional.'},
        'active': active(),
        'origin': origin(),
    },
)

task = doc(
    'task', 'Task',
    ('A kind of work, such as Design or Meetings. A task with no project can be used on any project; '
     'a task with a project belongs to that project only.' + EXT),
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier (design).'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'project': key('If set, the task can only be used on this project. Absent: usable on every project.'),
        'billable': {'type': 'boolean', 'description': 'Default for new time entries with this task. Each entry records its own billable value.'},
        'active': active(),
        'origin': origin(),
    },
)

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for n, d in [('time-entry', time_entry), ('person', person), ('client', client), ('project', project), ('task', task)]:
    with open(os.path.join(out, f'{n}.v1.json'), 'w') as fh:
        json.dump(d, fh, indent=2, sort_keys=True)
        fh.write('\n')
    print(n)

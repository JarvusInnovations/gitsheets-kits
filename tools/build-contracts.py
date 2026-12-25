#!/usr/bin/env python3
"""Author the contract documents (Timesheet v1, Rate v1, Invoice v1) as interchange JSON.

Run: python3 -I tools/build-contracts.py <outdir>   (or tools/vendor-contracts.sh)
Each document is then adopted with `gitsheets contracts adopt`, which renders
the canonical TOML that is the published, identity-bearing form.
"""
import json, os, sys

HOST = 'gitsheets.io/timesheet'
LEDGER = 'gitsheets.io/ledger'
CURRENCY = '^[A-Z]{3}$'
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


def doc(name, title, description, required, properties, extra=None, host=HOST):
    d = {
        '$schema': 'http://json-schema.org/draft-07/schema#',
        '$id': f'https://{host}/{name}/v1',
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
    ('One finished block of time one person spent on one day. The amount of time is seconds; '
     'start and end are optional detail.' + EXT),
    ['id', 'person', 'date', 'seconds'],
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
                                    'amount that is totalled and billed; when start and end are also '
                                    'present it may be less than end minus start (breaks). Negative only on '
                                    'a correcting entry that reverses time already counted; such an entry '
                                    'should name the entry it adjusts in corrects.')},
        'start': {'type': 'string', 'format': 'date-time',
                  'description': ('When the work began, as an RFC 3339 instant with its UTC offset '
                                  '(2027-01-04T09:00:00-05:00). Optional. On its own it says only that the '
                                  'work began at that time.')},
        'end': {'type': 'string', 'format': 'date-time',
                'description': 'When the work stopped, RFC 3339 with offset. Optional; requires start.'},
        'project': key('The project the time was spent on: the id of a project record. Optional in the contract; an organisation may require it in its own sheet schema.'),
        'task': key('What kind of work it was: the id of a task record. Optional.'),
        'notes': {'type': 'string',
                  'description': ('A short description of the work, written so it can be given to the client '
                                  'as is: it may appear on an invoice line or in a progress report. A private '
                                  'work log belongs in an extension field. No maximum length.')},
        'billable': {'type': 'boolean',
                     'description': ('Whether this time may be charged to a client. Absent means not '
                                     'stated (treat as not billable). What it is charged at is a rate '
                                     '(gitsheets.io/timesheet/rate/v1), never part of the entry.')},
        'tags': {'type': 'array', 'uniqueItems': True,
                 'items': {'type': 'string', 'minLength': 1},
                 'description': 'Free-form labels.'},
        'billed': {'type': 'boolean',
                   'description': ('True once this time is on an invoice. A billed entry should not be '
                                   'edited; change it with a correcting entry instead.')},
        'invoice': {'type': 'string', 'minLength': 1,
                    'description': ('The invoice this time was billed on: the id of an invoice record '
                                    '(gitsheets.io/ledger/invoice/v1), or a <system>:<id> reference to an '
                                    'invoice kept elsewhere. Optional; billed can be true without it.')},
        'corrects': key('On a correcting entry: the id of the entry it adjusts. Recommended whenever seconds is negative, but not required: time imported from elsewhere may carry corrections with no link.'),
        'origin': origin(),
    },
    {'dependencies': {'end': ['start']}},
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


day = doc(
    'day', 'Day',
    ("One person's statement about one of their days: whether that day's time entries are complete. "
     'Optional, and kept beside the entries, never around them: entries stay the record of time. '
     'A day with no Day record is not stated, which is never an error and never means done. A day '
     'with no entries can be done (a day off). Done is not an approval and starts no review. A week, '
     'a month or any period is complete when each of its days is done.' + EXT),
    ['person', 'date', 'done'],
    {
        'person': key('Whose day: the id of a person record. With date, the identity of the record.'),
        'date': {'type': 'string', 'format': 'date',
                 'description': "The day, YYYY-MM-DD, in the person's own local time, as time entries use it."},
        'done': {'type': 'boolean',
                 'description': ("True: the person, or a tool acting for them, says this day's entries are "
                                 'complete. False: said to be still open. Marking a day done changes no entry, '
                                 'and the contract does not stop an entry being added afterwards (an app may warn).')},
        'note': {'type': 'string', 'description': 'Free text about the day, such as "Public holiday".'},
        'done_at': {'type': 'string', 'format': 'date-time',
                    'description': 'When it was marked done, RFC 3339 with offset.'},
        'done_by': {'type': 'string', 'minLength': 1,
                    'description': ('Who or what marked it: a person id when a person did, otherwise the name '
                                    'of the tool or agent (timesheet-bot).')},
        'origin': origin(),
    },
)


def date(desc):
    return {'type': 'string', 'format': 'date', 'description': desc}


def currency():
    return {'type': 'string', 'pattern': CURRENCY,
            'description': 'ISO 4217 currency code in capitals (USD, EUR). Every amount on the record is in this currency.'}


def minor(desc, minimum=None):
    d = {'type': 'integer', 'description': desc + ' Integer minor units of the currency (cents for USD: 1250 is 12.50).'}
    if minimum is not None:
        d['minimum'] = minimum
    return d


def period(desc):
    return {'type': 'object', 'required': ['start', 'end'], 'description': desc,
            'properties': {'start': date('First day covered, YYYY-MM-DD.'),
                           'end': date('Last day covered, YYYY-MM-DD (inclusive).')}}


rate = doc(
    'rate', 'Rate',
    ('What one hour of billable time is charged at, from a date, for a scope. A rate names any of '
     'project, task and person; the ones it leaves out match everything, so a rate with none of them is '
     'the default for all time. To price a billable time entry, take the rates whose dates cover the '
     "entry's date and whose every named scope matches the entry, then pick the most specific: a rate "
     'naming more of project, task and person beats one naming fewer; between rates naming the same number, '
     'one naming project beats one that does not, then one naming task; between rates with the same '
     'scope, the later starts_on wins. Two rates with the same scope and the same starts_on are a data '
     'error. An entry with no matching rate has no price.' + EXT),
    ['id', 'amount', 'currency'],
    {
        'id': key('Stable identifier of this rate (ana-2027 or acme-website-rebuild-design).'),
        'amount': minor('The charge for one hour.', minimum=0),
        'currency': currency(),
        'project': key('Applies only to time on this project: the id of a project record.'),
        'task': key('Applies only to time with this task: the id of a task record.'),
        'person': key('Applies only to time recorded by this person: the id of a person record.'),
        'starts_on': date('First day the rate applies, YYYY-MM-DD. Absent: since always.'),
        'ends_on': date('Last day the rate applies, YYYY-MM-DD (inclusive). Absent: until replaced. A later rate with the same scope replaces it from its own starts_on whether or not this is set.'),
        'notes': {'type': 'string', 'description': 'Why this rate exists, for people.'},
        'origin': origin(),
    },
)

invoice_line = {
    'type': 'object',
    'required': ['description', 'amount'],
    'description': 'One line of the invoice.',
    'properties': {
        'description': {'type': 'string', 'minLength': 1, 'description': 'What the line charges for, as the customer reads it.'},
        'quantity': {'type': 'number', 'description': 'How many units, for example 12.5 (hours). Optional for a flat charge.'},
        'unit': {'type': 'string', 'minLength': 1, 'description': 'What quantity counts: hour, day, month, each.'},
        'unit_amount': minor('The charge for one unit.'),
        'amount': minor('The line total, and the amount that counts: normally quantity times unit_amount, rounded half up to a whole minor unit. Negative for a deduction shown on the invoice, such as a discount or a prepayment drawn down.'),
        'period': period('The days this line covers, when they differ from the invoice period.'),
        'project': key('The project this line bills, when there is one.'),
        'time_entries': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string', 'pattern': KEY},
                         'description': 'The time entries this line bills, by id (gitsheets.io/timesheet/time-entry/v1).'},
        'refs': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string', 'pattern': ORIGIN},
                 'description': 'Other things this line bills, as <system>:<id> references (an expense, a milestone).'},
    },
}

invoice = doc(
    'invoice', 'Invoice',
    ('A bill to a customer. The ledger owns invoice records; any producer (a timesheet tool, an invoice '
     'generator, a person) submits one as a draft, and it becomes sent when it is issued. A sent invoice '
     'is not edited: a correction is a new invoice or a ledger journal. Whether it is paid is derived '
     'from the ledger transactions that settle it, never stored. The rendered document the customer '
     'received is a gitsheets attachment on the record named invoice.pdf.' + EXT),
    ['id', 'customer', 'status', 'currency', 'lines', 'subtotal', 'tax', 'total'],
    {
        'id': key('Stable identifier, never renamed. Ledger transactions settle the invoice by this id.'),
        'number': {'type': 'string', 'minLength': 1, 'description': 'The invoice number the customer sees. Required once sent. May equal id.'},
        'customer': key('Who is billed: the id of a customer record in the ledger.'),
        'project': key('The project the invoice is for, when it is for one.'),
        'status': {'type': 'string', 'enum': ['draft', 'sent', 'void'],
                   'description': ('draft: submitted, not yet issued; may change. sent: issued to the customer; '
                                   'frozen. void: cancelled after issue; kept, and counts nowhere.')},
        'issued_on': date('The invoice date, YYYY-MM-DD. Required once sent.'),
        'due_on': date('When payment is due, YYYY-MM-DD. Required once sent.'),
        'sent_on': date('When it was sent to the customer, YYYY-MM-DD, if different from issued_on.'),
        'period': period('The days the invoice covers.'),
        'currency': currency(),
        'lines': {'type': 'array', 'minItems': 1, 'items': invoice_line,
                  'description': 'What is charged, in order.'},
        'subtotal': minor('The sum of the line amounts.'),
        'tax': minor('Total tax charged; 0 when none.', minimum=0),
        'total': minor('What the customer owes: subtotal plus tax. Never negative: money owed back to a customer is a credit, recorded in the ledger, not an invoice.', minimum=0),
        'notes': {'type': 'string', 'description': 'Text printed on the invoice for the customer.'},
        'origin': origin(),
    },
    {
        'if': {'properties': {'status': {'const': 'draft'}}},
        'else': {'required': ['number', 'issued_on', 'due_on']},
    },
    host=LEDGER,
)

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for n, d in [('time-entry', time_entry), ('person', person), ('client', client), ('project', project),
             ('task', task), ('day', day), ('rate', rate), ('invoice', invoice)]:
    with open(os.path.join(out, f'{n}.v1.json'), 'w') as fh:
        json.dump(d, fh, indent=2, sort_keys=True)
        fh.write('\n')
    print(n)

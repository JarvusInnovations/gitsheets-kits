#!/usr/bin/env python3
"""Author the contract documents (Timesheet v1, Rate v1, Invoice, Payment and Customer v1) as interchange JSON.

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


def date(desc):
    return {'type': 'string', 'format': 'date', 'description': desc}


def currency(desc='ISO 4217 currency code in capitals (USD, EUR). Every amount on the record is in this currency.'):
    return {'type': 'string', 'pattern': CURRENCY, 'description': desc}


def minor(desc, minimum=None):
    d = {'type': 'integer', 'description': desc + ' Integer minor units of the currency (cents for USD: 1250 is 12.50).'}
    if minimum is not None:
        d['minimum'] = minimum
    return d


def period(desc):
    return {'type': 'object', 'required': ['start', 'end'], 'description': desc,
            'properties': {'start': date('First day covered, YYYY-MM-DD.'),
                           'end': date('Last day covered, YYYY-MM-DD (inclusive).')}}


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
    ('One finished block of time one person spent on one day, on one project. The amount of time is '
     'whole minutes; start and end are optional detail. Only finished time is recorded: a running timer '
     'is not an entry, and an app writes the entry when the timer stops. Billing state is not part of it: '
     'a sheet that tracks it also implements the extension gitsheets.io/timesheet/time-entry-billing/v1, '
     'which defines billed and invoice; do not use those two names for anything else.' + EXT),
    ['id', 'person', 'date', 'minutes', 'project'],
    {
        'id': key('Stable identifier of this entry, unique in its sheet and never reused. Apps generate a '
                  'lowercase ULID; importers may derive one from the source id (harvest-123).'),
        'person': key('The person who did the work: the id of a person record.'),
        'date': {'type': 'string', 'format': 'date',
                 'description': ('The calendar day the time counts toward, in the person\'s own local '
                                 'time, as YYYY-MM-DD. It is the day of start when there is one, even if '
                                 'the work ran past midnight.')},
        'minutes': {'type': 'integer', 'not': {'const': 0},
                    'description': ('How much time, in whole minutes (one hour is 60). This is the amount '
                                    'that is totalled and billed; when start and end are also present it may '
                                    'be less than end minus start (breaks). Never zero. Negative only on a '
                                    'correcting entry, one that takes back time already counted; such an '
                                    'entry should name the entry it adjusts in corrects.')},
        'start': {'type': 'string', 'format': 'date-time',
                  'description': ('When the work began, as an RFC 3339 instant with its UTC offset '
                                  '(2027-01-04T09:00:00-05:00). Optional. On its own it says only that the '
                                  'work began at that time.')},
        'end': {'type': 'string', 'format': 'date-time',
                'description': 'When the work stopped, RFC 3339 with offset. Optional; requires start.'},
        'project': key('The project the time was spent on: the id of a project record. Every entry names one.'),
        'task': key('What kind of work it was: the id of a task record. Optional.'),
        'notes': {'type': 'string',
                  'description': ('A short description of the work, written so it can be given to the client '
                                  'as is: it may appear on an invoice line or in a progress report. A private '
                                  'work log belongs in an extension field. No maximum length.')},
        'billable': {'type': 'boolean',
                     'description': ('Whether this time may be charged to a client. Absent means not '
                                     'stated (treat as not billable). Time not yet billed is priced from rates '
                                     '(gitsheets.io/timesheet/rate/v1). What billed time was charged at is the '
                                     'unit_amount of the invoice line that lists it, or, for imported history, '
                                     'billed_rate (gitsheets.io/timesheet/time-entry-billing/v1).')},
        'tags': {'type': 'array', 'uniqueItems': True,
                 'items': {'type': 'string', 'minLength': 1},
                 'description': 'Free-form labels.'},
        'corrects': key('On a correcting entry: the id of the entry it adjusts. Recommended whenever minutes is negative, but not required: time imported from elsewhere may carry corrections with no link.'),
        'origin': origin(),
    },
    {'dependencies': {'end': ['start']}},
)

# An optional extension contract: a sheet that keeps billing state on its
# entries implements it beside time-entry/v1. It is the pattern for any
# workflow that layers its own state onto core records.
time_entry_billing = doc(
    'time-entry-billing', 'Time entry billing',
    ('Optional extension to gitsheets.io/timesheet/time-entry/v1: whether an entry has been billed, on '
     'which invoice, and, for imported history, at what rate. A sheet adopts it beside the core contract (implements = [time-entry/v1, '
     'time-entry-billing/v1]) and every record must then satisfy both. The core contract says what the '
     'time was; this says what billing did with it. It is the pattern for other workflows that layer their '
     'own state onto time entries, such as approval or payroll export: a small contract of its own, '
     'adopted by the sheets that want it. Rules a tool enforces, beyond this schema: an entry listed in a '
     'sent invoice line\'s time_entries carries billed = true and names that invoice; no entry is listed on '
     'two invoices; a billed entry is not edited, and is changed only by a correcting entry; an entry with '
     'billed_rate that a ledger invoice line lists has that line\'s rate. The rate of a billed entry is the '
     'unit_amount of the sent ledger invoice line that lists it, in that invoice\'s currency; otherwise its '
     'billed_rate; otherwise unknown.'),
    [],
    {
        'billed': {'type': 'boolean',
                   'description': ('True once this time is billed. With invoice, it was billed on that '
                                   'invoice. Without invoice, it was billed outside any invoice record, for '
                                   'example marked billed by hand in the system it came from. A billed entry '
                                   'should not be edited; change it with a correcting entry instead.')},
        'invoice': {'type': 'string', 'minLength': 1,
                    'description': ('The invoice this time was billed on: the id of an invoice record '
                                    '(gitsheets.io/ledger/invoice/v1), or a <system>:<id> reference to an '
                                    'invoice kept elsewhere. Set only with billed = true; a billed entry '
                                    'without it was billed outside any invoice.')},
        'billed_rate': {
            'type': 'object', 'required': ['amount', 'currency'],
            'description': ('The rate per hour this entry was billed at, as recorded by the system it was '
                            'imported from: written only by importers, for billed history from a system whose '
                            'invoice lines do not say which entries they cover. Set only with billed = true. '
                            'The kit\'s own tools never write it: for time billed on a ledger invoice line '
                            'that lists the entry, the rate is that line\'s unit_amount. A rate the source '
                            'recorded on time not yet billed is not carried; time not yet billed is priced '
                            'from rates (gitsheets.io/timesheet/rate/v1).'),
            'properties': {
                'amount': minor('The charge for one hour.', minimum=0),
                'currency': currency('The currency of amount: an ISO 4217 code in capitals (USD, EUR).'),
            },
        },
    },
    {'dependencies': {
        'invoice': {'required': ['billed'], 'properties': {'billed': {'const': True}}},
        'billed_rate': {'required': ['billed'], 'properties': {'billed': {'const': True}}},
    }},
)
del time_entry_billing['required']

person = doc(
    'person', 'Person',
    ('Someone who records time, and what an hour of their time costs the organisation (cost_rates).' + EXT),
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier, used as the person field of time entries and in file paths (ana-lima). Never reused for someone else.'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'email': {'type': 'string', 'format': 'email', 'description': 'Contact email. Optional.'},
        'timezone': {'type': 'string', 'minLength': 1,
                     'description': 'IANA time zone the person keeps their days in (America/New_York). The date of their entries is a day in this zone.'},
        'cost_rates': {
            'type': 'array',
            'description': ("What an hour of this person's time costs the organisation, as a dated history. To find "
                            'the cost on a date, the current item is the one with the latest starts_on on or before '
                            'the date (absent starts_on counts as earliest), and it applies unless its ends_on is '
                            'before the date. A later item replaces an earlier one from its own starts_on. Two items '
                            'with the same starts_on are a data error: the lookup is ambiguous and a tool reports it '
                            'rather than picking one. With no applying item the cost is unknown. What an hour is '
                            'charged at is a different contract, gitsheets.io/timesheet/rate/v1.'),
            'items': {
                'type': 'object', 'required': ['amount', 'currency'],
                'properties': {
                    'amount': minor('The cost of one hour.', minimum=0),
                    'currency': currency('The currency of amount: an ISO 4217 code in capitals (USD, EUR).'),
                    'starts_on': date('First day this cost rate applies, YYYY-MM-DD. Absent: since always.'),
                    'ends_on': date('Last day it applies, YYYY-MM-DD (inclusive). Absent: until replaced. A later item '
                                    'replaces it from its own starts_on whether or not this is set.'),
                    'notes': {'type': 'string', 'description': 'Why this cost rate exists, for people.'},
                    'origin': origin(),
                },
            },
        },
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
        'customer': key('The ledger customer billed for this client\'s work: the id of a customer record '
                        '(gitsheets.io/ledger/customer/v1). Absent: the customer with the same id as the client. '
                        'Meaningful only where a ledger is present; a timesheet does not need one.'),
        'active': active(),
        'origin': origin(),
    },
)

MONEY_CUR = 'The currency of amount: an ISO 4217 code in capitals (USD, EUR).'

project = doc(
    'project', 'Project',
    ('A body of work that time is recorded against, usually for one client, and how it is billed (billing). '
     'billing.method hourly or fixed_fee requires billable = true; none goes with either value: with billable = '
     'false the time is not billable, with billable = true it may be marked billable but is not invoiced from '
     'time. A project with no billing states no method; a producer treats it as hourly.' + EXT),
    ['id', 'name'],
    {
        'id': key('Stable, human-readable identifier (acme-website-rebuild).'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show.'},
        'client': key('The client the project is for: the id of a client record. Absent for internal work.'),
        'code': {'type': 'string', 'minLength': 1, 'description': 'Short code the organisation uses for the project, such as a job number. Optional.'},
        'billable': {'type': 'boolean', 'description': 'Default for new time entries on this project. Each entry records its own billable value; this is only the starting point. Must be true when billing.method is hourly or fixed_fee.'},
        'starts_on': {'type': 'string', 'format': 'date', 'description': 'First day of the project, YYYY-MM-DD. Optional.'},
        'ends_on': {'type': 'string', 'format': 'date', 'description': 'Last day of the project, YYYY-MM-DD. Optional.'},
        'billing': {
            'type': 'object', 'required': ['method'],
            'description': 'How the project is billed. Optional.',
            'properties': {
                'method': {'type': 'string', 'enum': ['hourly', 'fixed_fee', 'none'],
                           'description': ('hourly: billable time is priced from rates (gitsheets.io/timesheet/rate/v1) by '
                                           'their lookup rule, whichever scope applies. fixed_fee: billed a fixed fee, an '
                                           'invoice line a person adds; time is not priced. none: not billed from time.')},
                'fee': {'type': 'object', 'required': ['amount', 'currency'],
                        'description': 'The fixed fee. Only with method fixed_fee, and optional there.',
                        'properties': {'amount': minor('The fee.', minimum=0), 'currency': currency(MONEY_CUR)}},
                'budget': {
                    'type': 'object', 'required': ['period'],
                    'description': 'A budget: minutes, or amount with currency, exactly one of the two, over a period.',
                    'properties': {
                        'minutes': {'type': 'integer', 'minimum': 0, 'description': 'A budget of time, in whole minutes.'},
                        'amount': minor('A budget of money.', minimum=0),
                        'currency': currency(MONEY_CUR),
                        'period': {'type': 'string', 'enum': ['project', 'month'],
                                   'description': 'project: over the whole project. month: resets each month.'},
                    },
                    'oneOf': [
                        {'required': ['minutes'], 'not': {'anyOf': [{'required': ['amount']}, {'required': ['currency']}]}},
                        {'required': ['amount', 'currency'], 'not': {'required': ['minutes']}},
                    ],
                },
            },
            'if': {'properties': {'method': {'const': 'fixed_fee'}}},
            'else': {'not': {'required': ['fee']}},
        },
        'active': active(),
        'origin': origin(),
    },
    {'if': {'required': ['billing'], 'properties': {'billing': {'properties': {'method': {'enum': ['hourly', 'fixed_fee']}}}}},
     'then': {'required': ['billable'], 'properties': {'billable': {'const': True}}}},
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


done_through = doc(
    'done-through', 'Done through',
    ("The date up to which one person's time is finished. One record per person. Every day up to and "
     'including through is complete, including days with no entries, which count as no time. With no '
     'record, nothing is stated as finished. Rules a tool or check enforces, beyond this schema: through '
     'only moves forward in normal use; no time entry dated on or before through is added, changed or '
     'removed except a correcting entry (one with corrects) and the billing fields billed and invoice '
     '(gitsheets.io/timesheet/time-entry-billing/v1); a '
     'period is complete for a person when through is on or after its last day.' + EXT),
    ['person', 'through'],
    {
        'person': key('Whose time: the id of a person record. The identity of this record.'),
        'through': {'type': 'string', 'format': 'date',
                    'description': "The last finished day, YYYY-MM-DD, in the person's own local time."},
        'updated_at': {'type': 'string', 'format': 'date-time',
                       'description': 'When through was last moved, RFC 3339 with offset.'},
        'origin': origin(),
    },
)


rate = doc(
    'rate', 'Rate',
    ('What one hour of billable time is charged at, from a date, for a scope. A rate names any of '
     'project, task and person; the ones it leaves out match everything, so a rate with none of them is '
     'the default for all time. To price a billable time entry, take the rates whose dates cover the '
     "entry's date and whose every named scope matches the entry, then pick the most specific: a rate "
     'naming more of project, task and person beats one naming fewer; between rates naming the same number, '
     'one naming project beats one that does not, then one naming task; between rates with the same '
     'scope, the later starts_on wins. Two rates with the same scope and the same starts_on are a data '
     'error. An entry with no matching rate has no price. Rates are the price list an organisation maintains for '
     'time not yet billed; they are never used to price time already billed, and never rebuilt from the history '
     'of what was billed (that rate is on the invoice line, or billed_rate on an imported entry). What an hour '
     "costs the organisation is the person record's cost_rates (gitsheets.io/timesheet/person/v1)." + EXT),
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
    'description': ('One line of the invoice. A line that lists time_entries has a single rate: it carries quantity '
                    'and unit_amount, unit_amount applies to every entry it lists, and amount is quantity times '
                    'unit_amount, rounded half up. Entries billed at different rates go on separate lines.'),
    'properties': {
        'description': {'type': 'string', 'minLength': 1, 'description': 'What the line charges for, as the customer reads it.'},
        'quantity': {'type': 'number', 'description': 'How many units, for example 12.5 (hours). Optional for a flat charge.'},
        'unit': {'type': 'string', 'minLength': 1, 'description': 'What quantity counts: hour, day, month, each.'},
        'unit_amount': minor('The charge for one unit. On a line that lists time_entries, the rate every one of them was billed at.'),
        'amount': minor('The line total, and the amount that counts: normally quantity times unit_amount, rounded half up to a whole minor unit. Negative for a deduction shown on the invoice, such as a discount or a prepayment drawn down.'),
        'period': period('The days this line covers, when they differ from the invoice period.'),
        'project': key('The project this line bills, when there is one: the id of a timesheet project '
                       '(gitsheets.io/timesheet/project/v1), meaningful only where a timesheet is present.'),
        'time_entries': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string', 'pattern': KEY},
                         'description': ('The time entries this line bills, by id (gitsheets.io/timesheet/time-entry/v1): the '
                                         'lineage a producer records at billing time, when it knows which entries make up '
                                         'the line. Every entry listed is billed at the line\'s unit_amount. Once the invoice is sent, each one carries billed = true and names this '
                                         'invoice (gitsheets.io/timesheet/time-entry-billing/v1). Leave it out when that is not known, as in an import from a system that '
                                         'records only which invoice an entry was billed on: the entries still name the '
                                         'invoice.')},
        'refs': {'type': 'array', 'uniqueItems': True, 'items': {'type': 'string', 'pattern': ORIGIN},
                 'description': 'Other things this line bills, as <system>:<id> references (an expense, a milestone).'},
    },
}

invoice = doc(
    'invoice', 'Invoice',
    ('A bill to a customer. The ledger owns invoice records; any producer (a timesheet tool, an invoice '
     'generator, a person) submits one as a draft, and it becomes sent when it is issued. A sent invoice '
     'is not edited: a correction is a new invoice, a credit note (kind = credit) or a ledger journal. Whether it is paid is derived '
     'from the ledger transactions that settle it, never stored. The rendered document the customer '
     'received is a gitsheets attachment on the record named invoice.pdf. A line that lists time entries has a '
     'single rate, its unit_amount; entries billed at different rates go on separate lines.' + EXT),
    ['id', 'customer', 'status', 'currency', 'lines', 'subtotal', 'tax', 'total'],
    {
        'id': key('Stable identifier, never renamed. Ledger transactions settle the invoice by this id.'),
        'number': {'type': 'string', 'minLength': 1, 'description': 'The invoice number the customer sees. Required once sent. May equal id.'},
        'customer': key('Who is billed: the id of a customer record in the ledger (gitsheets.io/ledger/customer/v1).'),
        'project': key('The project the invoice is for, when it is for one: the id of a timesheet project '
                       '(gitsheets.io/timesheet/project/v1), meaningful only where a timesheet is present.'),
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
        'kind': {'type': 'string', 'enum': ['invoice', 'credit'],
                 'description': ('invoice (the default when absent): the customer owes total, which is zero or '
                                 'more. credit: a credit note, a document issued to the customer that gives money '
                                 'back or reduces what they owe; its total is zero or less, and its lines carry '
                                 'the negative amounts as issued. It is settled in the ledger like an invoice, '
                                 'by a refund or by applying it to another invoice.')},
        'credits': key('On a credit note: the id of the invoice it offsets, when it offsets one. Optional: a '
                       'credit can stand alone, for example a refund of prepaid funds.'),
        'tax': minor('Total tax charged; 0 when none. Zero or less on a credit note.'),
        'total': minor('What the customer owes: subtotal plus tax. Zero or more on an invoice; zero or less on a credit note (kind = credit).'),
        'notes': {'type': 'string', 'description': 'Text printed on the invoice for the customer.'},
        'origin': origin(),
    },
    {
        'if': {'properties': {'status': {'const': 'draft'}}},
        'else': {'required': ['number', 'issued_on', 'due_on']},
        'allOf': [{
            'description': 'A credit note totals zero or less; an invoice zero or more.',
            'if': {'required': ['kind'], 'properties': {'kind': {'const': 'credit'}}},
            'then': {'properties': {'total': {'maximum': 0}, 'tax': {'maximum': 0}}},
            'else': {'properties': {'total': {'minimum': 0}, 'tax': {'minimum': 0}}},
        }],
        'dependencies': {'credits': {'required': ['kind'], 'properties': {'kind': {'const': 'credit'}}}},
    },
    host=LEDGER,
)

customer = doc(
    'customer', 'Customer',
    ('Who an invoice bills (gitsheets.io/ledger/invoice/v1 names it in customer), with the billing details an '
     'invoice needs. A timesheet client (gitsheets.io/timesheet/client/v1) may name the customer billed for its '
     'work; one that does not is billed as the customer with its own id.' + EXT),
    ['id', 'name'],
    {
        'id': key('Stable identifier, never renamed. Invoices name the customer by it.'),
        'name': {'type': 'string', 'minLength': 1, 'description': 'Name to show and to print on an invoice.'},
        'active': active(),
        'billing_address': {
            'type': 'object', 'required': ['lines'],
            'description': 'Where invoices are addressed.',
            'properties': {
                'lines': {'type': 'array', 'minItems': 1, 'items': {'type': 'string', 'minLength': 1},
                          'description': 'Street lines, in order.'},
                'locality': {'type': 'string', 'minLength': 1, 'description': 'City or town.'},
                'region': {'type': 'string', 'minLength': 1, 'description': 'State, province or region.'},
                'postal_code': {'type': 'string', 'minLength': 1, 'description': 'Postal or ZIP code.'},
                'country': {'type': 'string', 'pattern': '^[A-Z]{2}$', 'description': 'ISO 3166-1 alpha-2 code in capitals (US).'},
            },
        },
        'billing_contact': {
            'type': 'object', 'minProperties': 1,
            'description': 'Who receives invoices.',
            'properties': {
                'name': {'type': 'string', 'minLength': 1, 'description': 'Their name.'},
                'email': {'type': 'string', 'format': 'email', 'description': 'Where invoices are sent.'},
            },
        },
        'payment_terms_days': {'type': 'integer', 'minimum': 0,
                               'description': 'Days from issue to due date. A producer may use it to set due_on.'},
        'currency': currency('The currency the customer is invoiced in by default: an ISO 4217 code in capitals (USD).'),
        'notes': {'type': 'string', 'description': 'Text for people.'},
        'origin': origin(),
    },
    host=LEDGER,
)

payment = doc(
    'payment', 'Payment',
    ('Money received against one invoice, or paid back on a credit note: the ledger transaction that settles an '
     'invoice (gitsheets.io/ledger/invoice/v1). Whether an invoice is paid is derived from its payments, never stored '
     'on it: for a sent invoice, paid is the sum of its payments\' amounts and the balance is its total less paid; it '
     'is settled when the balance is zero, outstanding when the balance has the same sign as the total, and overpaid '
     'when it has the opposite sign. Rules a tool enforces, beyond this schema: the invoice exists; the payment\'s '
     'currency equals the invoice\'s; no payment applies to a draft or void invoice. A payment split across several '
     'invoices is one payment record per invoice. A write-off is not a payment.' + EXT),
    ['id', 'invoice', 'amount', 'currency', 'paid_on', 'recorded_at'],
    {
        'id': key('Stable identifier, never renamed.'),
        'invoice': key('The invoice this payment applies to: the id of an invoice record.'),
        'amount': minor('The amount paid. Positive for money received; negative for money paid back on a credit note; '
                        'zero is allowed, as imported histories contain it.'),
        'currency': currency(),
        'paid_on': date('The day the money was received (or paid back), YYYY-MM-DD.'),
        'recorded_at': {'type': 'string', 'format': 'date-time',
                        'description': 'When the payment was recorded, RFC 3339 with offset.'},
        'method': {'type': 'string', 'minLength': 1,
                   'description': "How it was paid, in the payer's or processor's words: check, ACH, card, a gateway's name. Optional."},
        'reference': {'type': 'string', 'minLength': 1,
                      'description': "An outside reference for the payment: the processor's transaction id, a check number. Optional."},
        'notes': {'type': 'string', 'description': 'Text for people.'},
        'origin': origin(),
    },
    host=LEDGER,
)

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for n, d in [('time-entry', time_entry), ('person', person), ('client', client), ('project', project),
             ('task', task), ('done-through', done_through), ('rate', rate), ('invoice', invoice),
             ('time-entry-billing', time_entry_billing), ('payment', payment), ('customer', customer)]:
    with open(os.path.join(out, f'{n}.v1.json'), 'w') as fh:
        json.dump(d, fh, indent=2, sort_keys=True)
        fh.write('\n')
    print(n)

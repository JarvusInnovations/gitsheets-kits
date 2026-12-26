#!/usr/bin/env python3
"""Author the thin Harvest vendor contracts (harvestapp.com/harvest/*/v1) as interchange JSON.

Run: python3 -I tools/build-harvest-contracts.py <outdir>   (or tools/vendor-contracts.sh)

A vendor contract describes a Harvest API v2 object in the shape a sync mirrors
it: nested objects flattened to parent_child keys (client.id is client_id,
user_assignment.hourly_rate is user_assignment_hourly_rate), arrays such as an
invoice's line_items kept as arrays of flattened objects, and fields the API
returned as null left out. It is thin: only the fields a mapping reads are
described, typed, and required where Harvest always sends them. Every other
field passes through.
"""
import json, os, sys

HOST = 'harvestapp.com/harvest'
CURRENCY = '^[A-Z]{3}$'

MIRROR = (' The record is the Harvest API v2 object as a sync mirrors it: nested objects flattened to '
          'parent_child keys (client.id becomes client_id), arrays kept as arrays of flattened objects, '
          'and fields the API returned as null left out. Only the fields a mapping reads are described '
          'here; every other field Harvest sends passes through unchecked.')


def doc(name, title, description, required, properties, extra=None):
    d = {
        '$schema': 'http://json-schema.org/draft-07/schema#',
        '$id': f'https://{HOST}/{name}/v1',
        'title': title,
        'description': description + MIRROR,
        'type': 'object',
        'required': required,
        'properties': properties,
    }
    if extra:
        d.update(extra)
    return d


def hid(what):
    return {'type': 'integer', 'description': f'Harvest\'s numeric id of {what}.'}


def ref(what):
    return {'type': 'integer', 'description': f'The Harvest id of {what} (flattened from the nested object).'}


def text(desc):
    return {'type': 'string', 'description': desc}


def flag(desc):
    return {'type': 'boolean', 'description': desc}


def num(desc):
    return {'type': 'number', 'description': desc}


def date(desc):
    return {'type': 'string', 'format': 'date', 'description': desc + ' YYYY-MM-DD.'}


def stamp(desc):
    return {'type': 'string', 'format': 'date-time', 'description': desc + ' RFC 3339, in UTC.'}


def money(desc):
    return num(desc + ' A decimal amount in the record\'s currency, as Harvest sends it.')


def currency(desc):
    return {'type': 'string', 'pattern': CURRENCY, 'description': desc + ' ISO 4217 code (USD).'}


def timestamps():
    return {'created_at': stamp('When the record was created in Harvest.'),
            'updated_at': stamp('When the record last changed in Harvest.')}


def billed_when_invoiced(what):
    return {
        'if': {'required': ['invoice_id']},
        'then': {'properties': {'is_billed': {'const': True}}},
        'description': f'A {what} that names an invoice is billed.',
    }


APPROVAL = {'type': 'string', 'enum': ['unsubmitted', 'submitted', 'approved'],
            'description': 'Where the record stands in Harvest\'s approval workflow.'}

time_entry = doc(
    'time-entry', 'Harvest time entry',
    'One Harvest time entry (GET /v2/time_entries).',
    ['id', 'spent_date', 'user_id', 'client_id', 'project_id', 'task_id', 'task_assignment_id',
     'user_assignment_id', 'hours', 'hours_without_timer', 'rounded_hours', 'is_running', 'billable',
     'is_billed', 'is_locked', 'approval_status', 'created_at', 'updated_at'],
    {
        'id': hid('the time entry'),
        'spent_date': date('The day the time counts toward.'),
        'user_id': ref('the user who tracked the time'),
        'user_slug': text('Added by the mirror, not sent by Harvest: the slug of the user record, so a mirror '
                          'can file entries by person.'),
        'client_id': ref('the client'),
        'project_id': ref('the project'),
        'task_id': ref('the task'),
        'task_assignment_id': ref('the project\'s task assignment'),
        'user_assignment_id': ref('the project\'s user assignment'),
        'hours': num('The tracked time in decimal hours, as entered or timed, before any rounding. This is the '
                     'authoritative amount and the one a mapping reads. Negative and zero values occur. While '
                     'is_running is true it includes the open timer run and is still growing.'),
        'hours_without_timer': num('The tracked hours saved before the open timer run. Equal to hours when no '
                                   'timer is running.'),
        'rounded_hours': num('Not authoritative: a view Harvest computes on every read from the account\'s current '
                             'rounding setting, not a stored fact. It changes retroactively when that setting '
                             'changes, even on locked and invoiced entries, so it need not match what was billed. '
                             'What was billed is on the invoice\'s line items.'),
        'is_running': flag('True when a timer is still open on this entry: hours is still growing and the entry '
                           'is not finished. A mirror taken at that moment holds a partial amount.'),
        'timer_started_at': stamp('When the open timer run started. Present while is_running is true.'),
        'started_time': text('Wall-clock start as Harvest shows it (for example 8:00am), with no date or zone.'),
        'ended_time': text('Wall-clock end as Harvest shows it, with no date or zone.'),
        'notes': text('The entry\'s notes, byte for byte. Absent when empty.'),
        'billable': flag('Whether the time may be billed.'),
        'billable_rate': money('The billable hourly rate Harvest stamped on the entry when it was saved. Absent '
                               'on non-billable entries and on some billable ones.'),
        'is_billed': flag('True once the entry is billed: on a Harvest invoice, or marked billed by hand. A '
                          'billed entry may have no invoice_id.'),
        'invoice_id': ref('the invoice that billed the entry; absent when it is not on an invoice'),
        'is_locked': flag('True when Harvest will not let the entry be edited (approved, invoiced, archived '
                          'project or closed period).'),
        'locked_reason': text('Why the entry is locked, in Harvest\'s words. Present when is_locked is true.'),
        'approval_status': APPROVAL,
        'external_reference_service': text('The integration the entry was tracked from, when any.'),
        'external_reference_id': text('The integration\'s own id for the item.'),
        'external_reference_group_id': text('The integration\'s group id.'),
        'external_reference_account_id': text('The integration\'s account id.'),
        'external_reference_permalink': text('A link to the item in the integration.'),
        **timestamps(),
    },
    {'allOf': [
        billed_when_invoiced('time entry'),
        {'if': {'properties': {'is_running': {'const': True}}},
         'then': {'required': ['timer_started_at']},
         'description': 'A running entry says when its timer started.'},
    ]},
)

user = doc(
    'user', 'Harvest user',
    'One Harvest user (GET /v2/users).',
    ['id', 'first_name', 'last_name', 'email', 'is_active', 'is_contractor', 'timezone', 'weekly_capacity',
     'created_at', 'updated_at'],
    {
        'id': hid('the user'),
        'slug': text('Added by the mirror, not sent by Harvest: a stable kebab-case key for the person.'),
        'first_name': text('First name.'),
        'last_name': text('Last name.'),
        'email': text('Email address.'),
        'is_active': flag('False once the user is archived.'),
        'is_contractor': flag('Whether the user is a contractor.'),
        'timezone': text('The user\'s time zone as a Rails zone name (Eastern Time (US & Canada)), not IANA.'),
        'weekly_capacity': {'type': 'integer', 'description': 'Hours the user is expected to work a week, in seconds.'},
        'default_hourly_rate': money('The user\'s current default billable rate per hour; a user assignment with use_default_rates = true bills at it. Today\'s value only.'),
        **timestamps(),
    },
)

client = doc(
    'client', 'Harvest client',
    'One Harvest client (GET /v2/clients).',
    ['id', 'name', 'is_active', 'currency', 'created_at', 'updated_at'],
    {
        'id': hid('the client'),
        'name': text('The client\'s name. It can change; the id does not.'),
        'is_active': flag('False once the client is archived.'),
        'currency': currency('The currency the client is invoiced in.'),
        'address': text('Postal address, free text.'),
        **timestamps(),
    },
)

project = doc(
    'project', 'Harvest project',
    'One Harvest project (GET /v2/projects).',
    ['id', 'name', 'client_id', 'is_active', 'is_billable', 'is_fixed_fee', 'bill_by', 'created_at', 'updated_at'],
    {
        'id': hid('the project'),
        'name': text('The project\'s name. It can change; the id does not.'),
        'client_id': ref('the client'),
        'code': text('The project code.'),
        'is_active': flag('False once the project is archived.'),
        'is_billable': flag('Whether the project is billable.'),
        'is_fixed_fee': flag('Whether the project is billed as a fixed fee.'),
        'bill_by': {'type': 'string', 'enum': ['Project', 'Tasks', 'People', 'none'],
                    'description': 'Where billable rates come from: one project rate, per task, per person, or none.'},
        'hourly_rate': money('The project\'s current rate per hour, used when bill_by is Project. Today\'s value only.'),
        'fee': money('The fixed fee, on a fixed-fee project.'),
        'budget_by': {'type': 'string', 'enum': ['project', 'project_cost', 'task', 'task_fees', 'person', 'none'],
                      'description': ('What the budget counts: project hours (budget), project cost (cost_budget), '
                                      'hours per task, fees per task, hours per person, or no budget.')},
        'budget': num('The budget in hours, when budget_by is project (or per task or person, set on the assignments).'),
        'cost_budget': money('The budget in money, when budget_by is project_cost.'),
        'budget_is_monthly': flag('Whether the budget resets every month.'),
        'starts_on': date('The project\'s start date.'),
        'ends_on': date('The project\'s end date.'),
        'notes': text('Project notes.'),
        **timestamps(),
    },
)

task = doc(
    'task', 'Harvest task',
    'One Harvest task (GET /v2/tasks).',
    ['id', 'name', 'is_active', 'billable_by_default', 'is_default', 'created_at', 'updated_at'],
    {
        'id': hid('the task'),
        'name': text('The task\'s name. It can change; the id does not.'),
        'is_active': flag('False once the task is archived.'),
        'billable_by_default': flag('Whether the task is billable when added to a project.'),
        'is_default': flag('Whether the task is added to new projects.'),
        **timestamps(),
    },
)


def line_items(what, with_project):
    props = {
        'id': hid('the line item'),
        'kind': text('The item category (Service, Product, and any the account defines).'),
        'description': text('The line text the customer reads.'),
        'quantity': num(f'How many units, frozen when the {what} was made.'),
        'unit_price': money(f'The price of one unit, frozen when the {what} was made.'),
        'amount': money(f'The line total, frozen when the {what} was made.'),
    }
    if with_project:
        props['project_id'] = ref('the project the line bills, when it bills one')
        props['quantity']['description'] += (' These line items are the authoritative billed quantities: they do '
                                             'not change when time entries or the rounding setting change later.')
    return {'type': 'array',
            'description': f'The {what}\'s lines, in order.',
            'items': {'type': 'object', 'required': ['id', 'kind', 'description', 'quantity', 'unit_price', 'amount'],
                      'properties': props}}


invoice = doc(
    'invoice', 'Harvest invoice',
    ('One Harvest invoice (GET /v2/invoices), with its line items. The line items\' quantity, unit_price and '
     'amount are frozen when the invoice is made and are the authoritative billed amounts.'),
    ['id', 'number', 'client_id', 'state', 'issue_date', 'due_date', 'currency', 'amount', 'due_amount', 'tax_amount',
     'tax2_amount', 'discount_amount', 'payment_term', 'line_items', 'created_at', 'updated_at'],
    {
        'id': hid('the invoice'),
        'number': text('The invoice number the customer sees.'),
        'client_id': ref('the client billed'),
        'state': {'type': 'string', 'enum': ['draft', 'open', 'paid', 'closed'],
                  'description': 'draft: not sent; open: sent and unpaid; paid; closed: written off or closed unpaid.'},
        'issue_date': date('The invoice date.'),
        'due_date': date('When payment is due.'),
        'sent_at': stamp('When it was sent.'),
        'paid_date': date('When it was paid in full.'),
        'period_start': date('First day of the period billed.'),
        'period_end': date('Last day of the period billed.'),
        'currency': currency('The currency of every amount on the invoice.'),
        'amount': money('The invoice total, after discount and tax.'),
        'due_amount': money('What is still owed: amount less the payments recorded against it. Negative when it was '
                            'overpaid. Not zero on a closed invoice that was written off.'),
        'tax_amount': money('First tax.'),
        'tax2_amount': money('Second tax.'),
        'discount_amount': money('Discount taken off the line total.'),
        'subject': text('The invoice subject line.'),
        'notes': text('Notes printed on the invoice.'),
        'purchase_order': text('The customer\'s purchase order number.'),
        'payment_term': text('The payment term (net 30, upon receipt, custom).'),
        'retainer_id': ref('the retainer the invoice draws on'),
        'estimate_id': ref('the estimate the invoice came from'),
        'line_items': line_items('invoice', with_project=True),
        **timestamps(),
    },
)

expense = doc(
    'expense', 'Harvest expense',
    'One Harvest expense (GET /v2/expenses).',
    ['id', 'spent_date', 'user_id', 'client_id', 'project_id', 'expense_category_id', 'units', 'total_cost',
     'billable', 'is_billed', 'is_locked', 'approval_status', 'created_at', 'updated_at'],
    {
        'id': hid('the expense'),
        'spent_date': date('The day the expense was incurred.'),
        'user_id': ref('the user who logged it'),
        'client_id': ref('the client'),
        'project_id': ref('the project'),
        'expense_category_id': ref('the expense category'),
        'units': num('Quantity, for a unit-priced category; 1 otherwise.'),
        'total_cost': money('What the expense cost.'),
        'notes': text('The expense\'s notes.'),
        'billable': flag('Whether the expense may be billed.'),
        'is_billed': flag('True once billed. A billed expense may have no invoice_id.'),
        'invoice_id': ref('the invoice that billed the expense; absent when it is not on an invoice'),
        'is_locked': flag('True when Harvest will not let the expense be edited.'),
        'approval_status': APPROVAL,
        'receipt_file_name': text('The receipt\'s file name, when a receipt is attached.'),
        **timestamps(),
    },
    {'allOf': [billed_when_invoiced('expense')]},
)

estimate = doc(
    'estimate', 'Harvest estimate',
    'One Harvest estimate (GET /v2/estimates), with its line items.',
    ['id', 'number', 'client_id', 'state', 'issue_date', 'currency', 'amount', 'tax_amount', 'tax2_amount',
     'discount_amount', 'line_items', 'created_at', 'updated_at'],
    {
        'id': hid('the estimate'),
        'number': text('The estimate number the customer sees.'),
        'client_id': ref('the client'),
        'state': {'type': 'string', 'enum': ['draft', 'sent', 'accepted', 'declined'],
                  'description': 'Where the estimate stands.'},
        'issue_date': date('The estimate date.'),
        'sent_at': stamp('When it was sent.'),
        'accepted_at': stamp('When it was accepted.'),
        'declined_at': stamp('When it was declined.'),
        'currency': currency('The currency of every amount on the estimate.'),
        'amount': money('The estimate total, after discount and tax.'),
        'tax_amount': money('First tax.'),
        'tax2_amount': money('Second tax.'),
        'discount_amount': money('Discount taken off the line total.'),
        'subject': text('The estimate subject line.'),
        'notes': text('Notes printed on the estimate.'),
        'line_items': line_items('estimate', with_project=False),
        **timestamps(),
    },
)

invoice_payment = doc(
    'invoice-payment', 'Harvest invoice payment',
    ('One payment recorded against a Harvest invoice (GET /v2/invoices/{invoice_id}/payments). It is in its '
     'invoice\'s currency, which the payment does not repeat.'),
    ['id', 'invoice_id', 'amount', 'paid_at', 'paid_date', 'created_at', 'updated_at'],
    {
        'id': hid('the payment'),
        'invoice_id': {'type': 'integer', 'description': ('Added by the mirror, not sent by Harvest in the payment: '
                                                          'the Harvest id of the invoice it was listed under.')},
        'amount': money('The amount paid. Negative for money paid back on an invoice with a negative total (a '
                        'credit note); zero occurs.'),
        'paid_at': stamp('When it was paid, as Harvest records it.'),
        'paid_date': date('The day it was paid.'),
        'recorded_by': text('The name of the person who recorded it, as text: not a user id.'),
        'recorded_by_email': text('That person\'s email address.'),
        'notes': text('Notes on the payment.'),
        'transaction_id': text('The payment processor\'s transaction id, when it has one.'),
        'payment_gateway_id': ref('the payment gateway, for a payment made online'),
        'payment_gateway_name': text('The payment gateway\'s name, for a payment made online.'),
        **timestamps(),
    },
)

user_cost_rate = doc(
    'user-cost-rate', 'Harvest user cost rate',
    ('One of a user\'s cost rates, what an hour of their time costs the account (GET /v2/users/{user_id}/cost_rates). '
     'A user\'s cost rates form a dated history: the first has no start_date (since always), the current one has no '
     'end_date, and each start_date is the day after the previous end_date. A cost rate carries no currency: it is in '
     'the account\'s currency (the company record).'),
    ['id', 'user_id', 'amount', 'created_at', 'updated_at'],
    {
        'id': hid('the cost rate'),
        'user_id': {'type': 'integer', 'description': ('Added by the mirror, not sent by Harvest in the cost rate: the '
                                                       'Harvest id of the user it belongs to.')},
        'user_slug': text('Added by the mirror, not sent by Harvest: the slug of the user record, so a mirror can '
                          'file cost rates by person.'),
        'amount': money('The cost of one hour.'),
        'start_date': date('The first day it applies. Absent: since always.'),
        'end_date': date('The last day it applies, inclusive. Absent: until replaced.'),
        **timestamps(),
    },
)

task_assignment = doc(
    'project-task-assignment', 'Harvest project task assignment',
    ('One task assigned to a project (GET /v2/projects/{project_id}/task_assignments), with the mirror\'s project_id. '
     'On a project billed by task, hourly_rate is that task\'s current rate there.'),
    ['id', 'project_id', 'task_id', 'is_active', 'created_at', 'updated_at'],
    {
        'id': hid('the task assignment'),
        'project_id': ref('the project'),
        'task_id': ref('the task'),
        'is_active': flag('False once the assignment is archived.'),
        'billable': flag('Whether time with this task on this project is billable by default.'),
        'hourly_rate': money('The task\'s current rate per hour on this project. Today\'s value only.'),
        'budget': num('The task\'s budget on this project.'),
        **timestamps(),
    },
)

user_assignment = doc(
    'project-user-assignment', 'Harvest project user assignment',
    ('One user assigned to a project (GET /v2/projects/{project_id}/user_assignments), with the mirror\'s project_id. '
     'On a project billed by person, the user\'s rate there is hourly_rate, or, when use_default_rates is true, the '
     'user\'s default_hourly_rate.'),
    ['id', 'project_id', 'user_id', 'is_active', 'use_default_rates', 'created_at', 'updated_at'],
    {
        'id': hid('the user assignment'),
        'project_id': ref('the project'),
        'user_id': ref('the user'),
        'is_active': flag('False once the assignment is archived.'),
        'use_default_rates': flag('True when the user bills at their default_hourly_rate on this project, not hourly_rate.'),
        'hourly_rate': money('The user\'s current rate per hour on this project. Today\'s value only.'),
        'budget': num('The user\'s budget on this project.'),
        **timestamps(),
    },
)

company = doc(
    'company', 'Harvest company',
    'The Harvest account\'s settings (GET /v2/company), one record. A mapping reads only its currency.',
    ['currency'],
    {
        'account_id': {'type': 'integer', 'description': 'Added by the mirror, not sent by Harvest: the account\'s id.'},
        'currency': currency('The account\'s currency: the currency of amounts that carry none, such as cost rates.'),
    },
)

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
for n, d in [('time-entry', time_entry), ('user', user), ('client', client), ('project', project),
             ('task', task), ('invoice', invoice), ('expense', expense), ('estimate', estimate),
             ('invoice-payment', invoice_payment), ('user-cost-rate', user_cost_rate), ('company', company),
             ('project-task-assignment', task_assignment), ('project-user-assignment', user_assignment)]:
    with open(os.path.join(out, f'harvest-{n}.v1.json'), 'w') as fh:
        json.dump(d, fh, indent=2, sort_keys=True)
        fh.write('\n')
    print(f'harvest {n}')

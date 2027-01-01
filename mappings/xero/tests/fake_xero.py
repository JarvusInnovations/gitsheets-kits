"""An invented Xero: an organisation held in memory behind a local HTTP server.
Every name, id and amount here is made up."""
import http.server
import json
import threading
import urllib.parse


def uid(n):
    return f'00000000-0000-4000-8000-{n:012d}'


ORG = {'OrganisationID': uid(1), 'Name': 'Example Kites', 'BaseCurrency': 'USD', 'LineOfBusiness': None}


def bank_transaction(n, account=1, amount=10.0, **more):
    return {'BankTransactionID': uid(100 + n), 'Type': 'SPEND', 'Date': '/Date(1767225600000+0000)/', 'Total': amount,
            'BankAccount': {'AccountID': uid(10 + account), 'Name': f'Till {account}'}, 'Reference': None,
            'LineItems': [{'Description': 'String', 'UnitAmount': 0.1234, 'Tracking': []}],
            'UpdatedDateUTC': 'x', '_updated': '2000-01-01T00:00:00', **more}


class FakeXero:
    def __init__(self):
        self.data = {
            'Organisation': [ORG],
            'Accounts': [{'AccountID': uid(11), 'Code': '090', 'Name': 'Till 1'}, {'AccountID': uid(12), 'Code': None, 'Name': 'Till 2'}],
            'Contacts': [{'ContactID': uid(500), 'Name': 'Ana Example'}],
            'BankTransactions': [bank_transaction(n, account=1 + n % 2) for n in range(5)],
            'Journals': [{'JournalID': uid(200 + n), 'JournalNumber': n * 3, 'JournalDate': '/Date(1767225600000+0000)/'} for n in range(1, 151)],
            'Folders': [{'Id': uid(300), 'Name': 'Inbox'}],
            'Files': [{'Id': uid(301 + n), 'Name': f'{n}.pdf', 'Size': 9} for n in range(3)],
            'Assets': [{'assetId': uid(400), 'assetStatus': 'DRAFT'}, {'assetId': uid(401), 'assetStatus': 'DISPOSED'}],
        }
        self.refuse = {'Receipts': (401, {'WWW-Authenticate': 'Bearer error="insufficent_scope"'}), 'ExpenseClaims': (403, {})}
        self.tenants = ['tenant-1']
        self.once = {}         # resource: [(status, headers)] answered first, one per call
        self.token = 'refresh-0'
        self.renewals = 0
        self.day_left = 4000
        self.page_size = 2     # smaller than asked for, to make pages
        self.miscount = 0
        self.requests = []     # (method, resource, query, headers)
        self.on_get = None
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def answer(self, status, body=None, headers=None):
                data = b'' if body is None else json.dumps(body).encode()
                self.send_response(status)
                for k, v in {'Content-Length': str(len(data)), 'X-DayLimit-Remaining': str(fake.day_left), **(headers or {})}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers['Content-Length'])).decode()))
                fake.requests.append(('POST', self.path, form, dict(self.headers)))
                if form.get('refresh_token', fake.token) != fake.token:
                    return self.answer(400, {'error': 'invalid_grant'})
                fake.renewals += 1
                fake.token = f'refresh-{fake.renewals}'
                self.answer(200, {'access_token': f'access-{fake.renewals}', 'refresh_token': fake.token, 'expires_in': 1800})

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if not self.headers.get('User-Agent', '').startswith('gitsheets-kits'):
                    return self.answer(404)  # something else on this machine, trying the port
                res, _, one = u.path.split('/', 3)[-1].partition('/') if u.path != '/connections' else ('connections', '', '')
                fake.requests.append(('GET', res + (f'/{one}' if one else ''), q, dict(self.headers)))
                if fake.on_get:
                    fake.on_get(res)
                if self.headers.get('Authorization') != f'Bearer access-{fake.renewals}':
                    return self.answer(401)
                if res == 'connections':
                    return self.answer(200, [{'tenantId': 'tenant-1', 'tenantType': 'ORGANISATION'}])
                if self.headers.get('Xero-Tenant-Id') not in fake.tenants:
                    return self.answer(403)
                if one:
                    return self.answer(200 if any(one in r.values() for r in fake.data.get(res, [])) else 404, {})
                if fake.once.get(res):
                    status, headers = fake.once[res].pop(0)
                    return self.answer(status, None, headers)
                if res in fake.refuse:
                    return self.answer(fake.refuse[res][0], None, fake.refuse[res][1])
                if self.headers['Xero-Tenant-Id'] == 'tenant-2' and res == 'Organisation':
                    return self.answer(200, {'Organisations': [{**ORG, 'OrganisationID': uid(2)}]})
                self.answer(200, fake.page(res, q, self.headers.get('If-Modified-Since')))

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def page(self, res, q, since):
        rows = self.data.get(res, [])
        if since:
            rows = [r for r in rows if r.get('_updated', '') > since]
        rows = [{k: v for k, v in r.items() if k != '_updated'} for r in rows]
        if res == 'Folders':
            return rows
        if res == 'Journals':
            return {'Journals': [r for r in rows if r['JournalNumber'] > int(q['offset'])][:100]}
        if res == 'Assets':
            rows = [r for r in rows if r['assetStatus'] == q['status']]
        if res == 'Organisation':
            return {'Organisations': rows}
        if 'page' not in q:
            return {res: rows}
        at = (int(q['page']) - 1) * self.page_size
        out = {{'Files': 'Items', 'Assets': 'items', 'projects': 'items'}.get(res, res): rows[at:at + self.page_size]}
        if res in ('Quotes', 'LinkedTransactions'):  # Xero gives these no count
            return out
        if res == 'Files':
            return {**out, 'TotalCount': len(rows), 'PerPage': self.page_size}
        return {**out, 'pagination': {'page': int(q['page']), 'pageSize': self.page_size, 'itemCount': len(rows) + self.miscount}}

    def gets(self, res=None):
        return [r for r in self.requests if r[0] == 'GET' and res in (None, r[1])]

    def close(self):
        self.server.shutdown()
        self.server.server_close()

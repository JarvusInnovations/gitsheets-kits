"""A read-only client for an OAuth 2 JSON API that rotates its refresh token
and limits its calls (specs/sync-modules.md, *Reading an API*). Nothing here
knows a vendor. No credential is ever printed or put in a message.

    EnvFile    credentials in a file, updated atomically
    Client     GET only, with the limits, waits and retries
    Refused    the API will not give this resource to this authorisation
    authorise  the one-time consent (authorisation code with PKCE)
"""
import base64
import collections
import contextlib
import fcntl
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from synclib import SyncError


class Refused(Exception):
    def __init__(self, status, reason):
        super().__init__(f'HTTP {status} ({reason})')
        self.status, self.reason = status, reason


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the Authorization header to another address."""

    def redirect_request(self, *_a):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def check_url(url):
    """Credentials go only to https, or to this machine (tests)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'https' and u.hostname not in ('127.0.0.1', 'localhost'):
        raise SyncError('an API address must be https', 2)
    return url.rstrip('/')


# ------------------------------------------------------------- credentials ----

class EnvFile:
    """NAME=value lines. Comments and other lines are kept as they are."""

    def __init__(self, path):
        self.path = os.path.realpath(os.path.expanduser(path))

    def read(self):
        out = {}
        try:
            with open(self.path, encoding='utf-8') as fh:
                text = fh.read()
        except OSError as err:
            raise SyncError(f'cannot read the credentials file: {err.strerror}', 2)
        for line in text.splitlines():
            m = re.match(r'\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*$', line)
            if m:
                v = m.group(2)
                out[m.group(1)] = v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in '"\'' else v
        return out

    @contextlib.contextmanager
    def updating(self):
        """Yields a function that saves {name: value}: a new file written beside
        the old one, flushed to disk and renamed over it, mode 600. The new file
        is made first, so a folder that cannot be written is found out before
        a token is spent. Two processes never update at once."""
        folder = os.path.dirname(self.path)
        lock = os.open(folder, os.O_RDONLY)
        tmp = None
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                fd, tmp = tempfile.mkstemp(prefix='.' + os.path.basename(self.path) + '.', dir=folder)
            except OSError as err:
                raise SyncError(f'cannot write beside the credentials file: {err.strerror}', 2)

            def save(values):
                nonlocal tmp
                lines = []
                if os.path.exists(self.path):
                    with open(self.path, encoding='utf-8') as fh:
                        lines = fh.read().splitlines()
                for name, value in values.items():
                    at = [i for i, line in enumerate(lines) if re.match(rf'\s*(?:export\s+)?{name}\s*=', line)]
                    if at:
                        lines[at[-1]] = f'{name}={value}'
                    else:
                        lines.append(f'{name}={value}')
                with open(fd, 'w', encoding='utf-8', closefd=False) as fh:
                    fh.write('\n'.join(lines) + '\n')
                    fh.flush()
                    os.fsync(fd)
                os.replace(tmp, self.path)
                tmp = None
                os.fsync(lock)
            try:
                yield save
            finally:
                os.close(fd)
        finally:
            if tmp:
                os.unlink(tmp)
            os.close(lock)


def _post_token(url, client_id, client_secret, form):
    headers = {'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded'}
    if client_secret:
        headers['Authorization'] = 'Basic ' + base64.b64encode(f'{client_id}:{client_secret}'.encode()).decode()
    else:
        form = {**form, 'client_id': client_id}
    req = urllib.request.Request(url, urllib.parse.urlencode(form).encode(), headers, method='POST')
    try:
        with _open(req, timeout=60) as res:
            return json.load(res)
    except urllib.error.HTTPError as err:
        try:
            code = json.loads(err.read()).get('error')
        except (ValueError, AttributeError):
            code = None
        code = code if isinstance(code, str) and re.fullmatch(r'[a-z_]{1,40}', code) else 'no error code'
        raise SyncError(f'the token request was refused: HTTP {err.code} ({code}); a person may have to authorise again')
    except (OSError, ValueError, http.client.HTTPException) as err:
        raise SyncError(f'the token request failed: {type(err).__name__}')


# ------------------------------------------------------------------ client ----

class Client:
    """names: the variables holding the client id, secret, and refresh token.
    limit(headers) -> (calls left today or None, name of the limit a 429 hit)."""

    def __init__(self, env, token_url, names, limit, per_minute=60, day_reserve=20, retries=5, log=print):
        self.env, self.token_url, self.names, self.limit = env, token_url, names, limit
        self.per_minute, self.day_reserve, self.retries, self.log = per_minute, day_reserve, retries, log
        self.headers = {}
        self.stats = collections.Counter()
        self.day_left = None
        self._token, self._expires = None, 0
        self._sent = collections.deque()

    def refresh(self):
        """Spend the refresh token and save the one that replaces it, before
        any other call: the old one stops working."""
        cid, secret, rt = self.names
        with self.env.updating() as save:
            # Read inside the lock: another process may have just replaced it.
            have = {**{k: os.environ.get(k) for k in (cid, secret)}, **self.env.read()}
            if not have.get(rt):
                raise SyncError(f'{rt} is not in the credentials file. It is replaced on every use, so it must be '
                                'in a file this module can write, not only in the environment', 2)
            if not have.get(cid):
                raise SyncError(f'{cid} is not set', 2)
            token = _post_token(self.token_url, have[cid], have.get(secret),
                                {'grant_type': 'refresh_token', 'refresh_token': have[rt]})
            new = token.get('refresh_token')
            if new and new != have[rt]:
                save({rt: new})
                self.stats['rotations'] += 1
                self.log('refresh token replaced and saved')
        self._token = token['access_token']
        self._expires = time.monotonic() + float(token.get('expires_in', 1800)) - 120

    def _wait(self, seconds, why):
        self.log(f'waiting {seconds:.0f}s: {why}')
        self.stats['waits'] += 1
        self.stats['seconds_waited'] += round(seconds)
        time.sleep(seconds)

    def _pace(self):
        """Never more than per_minute calls in any 60 seconds."""
        now = time.monotonic()
        while self._sent and now - self._sent[0] >= 60:
            self._sent.popleft()
        if len(self._sent) >= self.per_minute:
            self._wait(60 - (now - self._sent[0]) + 0.1, f'{self.per_minute} calls in the last minute')
        self._sent.append(time.monotonic())

    def get(self, url, params=None, headers=None):
        """The JSON body, or None for a 304. Raises Refused for a 401,
        403 or 404, SyncError when the run has to stop."""
        if params:
            url += '?' + urllib.parse.urlencode(params)
        what = urllib.parse.urlsplit(url).path
        renewed = False
        for attempt in range(self.retries + 1):
            if self.day_left is not None and self.day_left < self.day_reserve:
                raise SyncError(f'only {self.day_left} calls are left today; stopped. Run again after the daily reset '
                                'to go on from here')
            if not self._token or time.monotonic() > self._expires:
                self.refresh()
            self._pace()
            self.stats['calls'] += 1
            req = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'gitsheets-kits sync',
                                                       **self.headers, **(headers or {}),
                                                       'Authorization': f'Bearer {self._token}'}, method='GET')
            delay = min(60, 2 ** attempt)
            try:
                with _open(req, timeout=120) as res:
                    self.day_left = self.limit(res.headers)[0]
                    return json.load(res)
            except urllib.error.HTTPError as err:
                left, hit = self.limit(err.headers)
                self.day_left = self.day_left if left is None else left
                if err.code == 304:
                    return None
                if err.code == 429:
                    after = err.headers.get('Retry-After') or ''
                    delay = int(after) if after.isdigit() else delay
                    if hit == 'day' or delay > 600:
                        raise SyncError(f'the API asks to wait {delay}s ({hit or "unknown"} limit); stopped. Run again '
                                        'after that to go on from here')
                    why = f'the API is limiting calls ({hit or "unknown"} limit)'
                elif err.code >= 500:
                    why = f'HTTP {err.code}'
                elif err.code == 401 and 'scope' in (err.headers.get('WWW-Authenticate') or '').lower():
                    raise Refused(401, 'scope not granted')
                elif err.code == 401 and not renewed:
                    renewed = True
                    self.refresh()
                    continue
                elif 300 <= err.code < 400:
                    raise SyncError(f'GET {what}: HTTP {err.code}, a redirect, which is not followed')
                elif err.code in (401, 403, 404):
                    raise Refused(err.code, {401: 'not authorised', 403: 'not permitted', 404: 'not found'}[err.code])
                else:  # a request the API cannot accept is a fault here, not a refusal
                    raise SyncError(f'GET {what}: HTTP {err.code}; nothing was written')
            except ValueError:
                raise SyncError(f'GET {what}: the answer is not JSON')
            except (OSError, http.client.HTTPException) as err:
                why = type(err).__name__
            if attempt == self.retries:
                raise SyncError(f'GET {what}: {why}, after {attempt + 1} tries; run again to go on from here')
            self.stats['retries'] += 1
            self._wait(delay, why)


# --------------------------------------------------------------- authorise ----

def authorise(env, names, authorize_url, token_url, client_id, redirect_uri, scopes):
    """Print the consent address, take the address the browser was sent to from
    stdin, exchange its code (PKCE) and save the client id and refresh token."""
    known = env.read() if os.path.exists(env.path) else {}
    cid, secret, rt = names
    client_id = client_id or known.get(cid) or os.environ.get(cid)
    if not client_id:
        raise SyncError('no client id: pass --client-id', 2)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    state = secrets.token_urlsafe(16)
    print('Open this address, sign in, choose one organisation and allow access:\n\n' + authorize_url + '?'
          + urllib.parse.urlencode({'response_type': 'code', 'client_id': client_id, 'redirect_uri': redirect_uri,
                                    'scope': ' '.join(scopes), 'state': state, 'code_challenge': challenge,
                                    'code_challenge_method': 'S256'}, quote_via=urllib.parse.quote)
          + '\n\nThe browser then goes to an address that may not load. Paste that whole address here:', flush=True)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(sys.stdin.readline().strip()).query))
    if q.get('error'):
        raise SyncError('consent was not given')
    if q.get('state') != state or not q.get('code'):
        raise SyncError('that is not the address this run asked for; start again')
    with env.updating() as save:
        token = _post_token(token_url, client_id, known.get(secret) or os.environ.get(secret),
                            {'grant_type': 'authorization_code', 'code': q['code'], 'redirect_uri': redirect_uri,
                             'code_verifier': verifier})
        if not token.get('refresh_token'):
            raise SyncError('no refresh token came back; the offline_access scope is needed')
        save({cid: client_id, rt: token['refresh_token']})
    print('authorised; the refresh token is saved in the credentials file')

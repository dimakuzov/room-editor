"""OAuth 2.1 for the chat connector: authorization server and token check in one, standard library only.

Follows the MCP authorization specification 2026-07-28 (and the older ones back to 2025-03-26): protected resource
metadata (RFC 9728), server metadata (RFC 8414), PKCE S256, resource indicators (RFC 8707), `iss` in the answer (RFC 9207),
Client ID Metadata Documents and, for older clients, dynamic registration (RFC 7591).

Nobody gets a token without the one-time code that the user opens in the bridge window. Only the apps in TRUSTED can
be connected, so an authorization can never be sent to an unknown address and no unknown address is ever fetched.
Tokens are random and only their SHA-256 is stored.
"""
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from objects import write_atomic

SCOPES = {'rooms:read': 'see your rooms, the furniture and the last commands', 'rooms:write': 'change furniture, coverings, trims and doors'}
CODE_SECONDS, CODE_ATTEMPTS, CODE_INTERVAL = 600, 5, 1.0       # the code in the bridge window
GRANT_CODE_SECONDS, ACCESS_SECONDS, REFRESH_SECONDS, REFRESH_GRACE = 60, 3600, 90 * 86400, 60
MAX_GRANTS = 10
# Where an authorization may be sent, and the name shown for it.
TRUSTED = [(re.compile(r'https://claude\.(ai|com)/api/mcp/auth_callback'), 'Claude'),
           (re.compile(r'https://chatgpt\.com/(connector_platform_oauth_redirect|connector/oauth/[A-Za-z0-9_-]{1,100})'), 'ChatGPT')]
LOOPBACK = re.compile(r'http://(localhost|127\.0\.0\.1|\[::1\])(:\d{1,5})?(/[A-Za-z0-9._~/-]{0,100})?')
DOCUMENT = re.compile(r'https://(claude\.ai|claude\.com|chatgpt\.com)/oauth/[A-Za-z0-9._/-]{1,150}')
# Used when the document cannot be loaded, for example because this Python has no certificates. The addresses are the ones
# that Anthropic and OpenAI document, or that their programs really send (Codex 0.180).
KNOWN = {'https://claude.ai/oauth/mcp-oauth-client-metadata': ['https://claude.ai/api/mcp/auth_callback'],
         'https://claude.ai/oauth/claude-code-client-metadata': ['http://localhost/callback', 'http://127.0.0.1/callback'],
         'https://chatgpt.com/oauth/client.json': ['https://chatgpt.com/connector_platform_oauth_redirect'],
         'https://chatgpt.com/oauth/codex/client.json': ['http://127.0.0.1/callback', 'http://localhost/callback']}
LOCAL = {'https://claude.ai/oauth/claude-code-client-metadata': 'Claude Code', 'https://chatgpt.com/oauth/codex/client.json': 'ChatGPT on the computer (Codex)'}
log = logging.getLogger('bridge')


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def is_loopback(uri):
    return bool(LOOPBACK.fullmatch(uri))


def app_name(uri, client=None):
    """Name of the app behind a redirect address, or None when it is not trusted."""
    if not isinstance(uri, str) or len(uri) > 300:
        return None
    return next((n for r, n in TRUSTED if r.fullmatch(uri)), LOCAL.get(client, 'a local program') if is_loopback(uri) else None)


def same_redirect(wanted, registered):
    """Exact, except for the port of a loopback address (RFC 8252, 7.3)."""
    if is_loopback(wanted) and is_loopback(registered):
        return LOOPBACK.sub(r'\1\3', wanted) == LOOPBACK.sub(r'\1\3', registered)
    return wanted == registered


def form(text):
    """Parameters of a query or a form. A repeated parameter is an error (OAuth 2.1, 3.1)."""
    d = {}
    for k, v in urllib.parse.parse_qsl(text, keep_blank_values=True, max_num_fields=30):
        if k in d and d[k] != v:
            raise ValueError('repeated parameter')
        d[k] = v
    return d


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_document(url):
    context = ssl.create_default_context()
    if os.path.exists('/etc/ssl/cert.pem'):         # Python from python.org comes without certificates
        context.load_verify_locations('/etc/ssl/cert.pem')
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=context))
    with opener.open(urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'RoomViewer'}), timeout=5) as r:
        data = r.read(65537)
    if len(data) > 65536:
        raise ValueError('the document is too big')
    return json.loads(data)


class OAuthError(Exception):
    def __init__(self, error, text, status=400):
        super().__init__(text)
        self.error, self.status = error, status


class OAuth:
    def __init__(self, path, clock=time.time, fetch=fetch_document):
        self.path, self.clock, self.fetch, self.lock = path, clock, fetch, threading.RLock()
        self.base = None                # public address, known when the funnel is open
        self.code, self.attempts, self.expires, self.last_try = None, 0, 0.0, 0.0
        self.codes, self.documents, self.fetches = {}, {}, []
        self.secret, self.grants = secrets.token_hex(32), []
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            self.secret, self.grants = d['secret'], d['grants']
        else:
            self._save()

    def _save(self):
        write_atomic(self.path, json.dumps(dict(secret=self.secret, grants=self.grants), indent=1))

    # --- for the bridge window ---

    @property
    def resource(self):
        return self.base + '/mcp'

    def open_code(self):
        with self.lock:
            self.code, self.expires, self.attempts = '%08d' % secrets.randbelow(10 ** 8), self.clock() + CODE_SECONDS, 0
            return self.code

    def connected(self):
        with self.lock:
            now = self.clock()
            return [g['app'] for g in self.grants if g['refresh_expires'] > now]

    def revoke_all(self):
        with self.lock:
            n, self.grants, self.codes, self.code = len(self.grants), [], {}, None
            self._save()
            return n

    # --- metadata ---

    def resource_metadata(self):
        return dict(resource=self.resource, authorization_servers=[self.base], scopes_supported=list(SCOPES), bearer_methods_supported=['header'], resource_name='Room Viewer')

    def server_metadata(self):
        return dict(issuer=self.base, authorization_endpoint=self.base + '/oauth/authorize', token_endpoint=self.base + '/oauth/token',
                    registration_endpoint=self.base + '/oauth/register', revocation_endpoint=self.base + '/oauth/revoke', scopes_supported=list(SCOPES),
                    response_types_supported=['code'], response_modes_supported=['query'], grant_types_supported=['authorization_code', 'refresh_token'],
                    token_endpoint_auth_methods_supported=['none'], revocation_endpoint_auth_methods_supported=['none'], code_challenge_methods_supported=['S256'],
                    client_id_metadata_document_supported=True, authorization_response_iss_parameter_supported=True)

    def challenge(self, error=None, text=None, scope=None):
        """Value of WWW-Authenticate."""
        parts = ['error="%s"' % error, 'error_description="%s"' % text] if error else []
        return 'Bearer ' + ', '.join(parts + ['resource_metadata="%s/.well-known/oauth-protected-resource/mcp"' % self.base, 'scope="%s"' % (scope or ' '.join(SCOPES))])

    # --- clients ---

    def register(self, body):
        """Dynamic registration without storage: the client id carries the signed redirect addresses."""
        try:
            d = json.loads(body)
            uris = d['redirect_uris']
            good = isinstance(uris, list) and 0 < len(uris) <= 5 and all(isinstance(u, str) for u in uris)
        except (ValueError, KeyError, TypeError, RecursionError):
            good = False
        if not good:
            raise OAuthError('invalid_client_metadata', 'redirect_uris must be a list of 1 to 5 addresses')
        unknown = [u for u in uris if not app_name(u)]
        if unknown:
            log.warning('CONNECTOR registration refused, unknown redirect address %r', unknown[0][:120])
            raise OAuthError('invalid_redirect_uri', 'only Claude, ChatGPT and local programs can be connected')
        payload = b64(json.dumps(uris).encode())
        log.info('CONNECTOR registration: %s', ', '.join(uris))
        return dict(client_id='rv1.%s.%s' % (payload, self._sign(payload)), client_id_issued_at=int(self.clock()), redirect_uris=uris,
                    grant_types=['authorization_code', 'refresh_token'], response_types=['code'], token_endpoint_auth_method='none')

    def _sign(self, payload):
        return hmac.new(self.secret.encode(), payload.encode(), hashlib.sha256).hexdigest()

    def redirects(self, client):
        """Registered redirect addresses of a client."""
        if not isinstance(client, str) or len(client) > 2500:
            raise OAuthError('invalid_client', 'unknown client')
        if client.startswith('rv1.'):
            _, payload, mark = (client.split('.') + ['', ''])[:3]
            if not hmac.compare_digest(self._sign(payload).encode(), mark.encode()):
                raise OAuthError('invalid_client', 'unknown client')
            return json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        if not DOCUMENT.fullmatch(client) or '..' in client or '//' in client[8:]:
            log.warning('CONNECTOR refused, unknown client %r', client[:120])
            raise OAuthError('invalid_client', 'only Claude and ChatGPT can be connected')
        with self.lock:
            now = self.clock()
            until, uris = self.documents.get(client, (0, None))
            if now < until:
                if uris is None:
                    raise OAuthError('invalid_client', 'the description of the client cannot be loaded, try again in a minute')
                return uris
            self.fetches = [t for t in self.fetches if now - t < 60]
            if len(self.fetches) >= 10:
                raise OAuthError('temporarily_unavailable', 'too many requests, try again in a minute', 429)
            self.fetches.append(now)
        try:
            d = self.fetch(client)
            uris = d['redirect_uris']
            if d['client_id'] != client or not isinstance(uris, list) or not all(isinstance(u, str) for u in uris):
                raise ValueError('its client_id or redirect_uris are wrong')
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
            uris = KNOWN.get(client)
            log.warning('CONNECTOR client description %s cannot be used (%s: %s)%s', client, type(e).__name__, e, ', using the built-in one' if uris else '')
        with self.lock:
            if len(self.documents) > 50:
                self.documents.clear()
            self.documents[client] = (self.clock() + (3600 if uris else 60), uris)
        if uris is None:
            raise OAuthError('invalid_client', 'the description of the client cannot be loaded, try again in a minute')
        return uris

    # --- authorization ---

    def _is_resource(self, value):
        u = urllib.parse.urlsplit(value)
        return '%s://%s%s' % (u.scheme.lower(), u.netloc.lower(), u.path.rstrip('/')) in (self.base.lower(), self.resource.lower()) and not u.query and not u.fragment

    def check_request(self, d):
        """Raises OAuthError before the redirect address is trusted. Returns (redirect error or None, scopes)."""
        uri = d.get('redirect_uri', '')
        if not app_name(uri) or not any(same_redirect(uri, r) for r in self.redirects(d.get('client_id'))):
            log.warning('CONNECTOR authorization refused, redirect address %r does not belong to the client', uri[:120])
            raise OAuthError('invalid_request', 'the redirect address does not belong to the app')
        wanted = [s for s in d.get('scope', '').split() if s in SCOPES] or list(SCOPES)
        if d.get('response_type') != 'code':
            return 'unsupported_response_type', wanted
        if d.get('code_challenge_method') != 'S256' or not re.fullmatch(r'[A-Za-z0-9_-]{43}', d.get('code_challenge', '')) or len(d.get('state', '')) > 2000:
            return 'invalid_request', wanted
        if d.get('resource') and not self._is_resource(d['resource']):
            return 'invalid_target', wanted
        return None, wanted

    def answer(self, d, **result):
        """Address that brings the browser back to the app."""
        q = dict(result, iss=self.base, **({'state': d['state']} if 'state' in d else {}))
        return d['redirect_uri'] + '?' + urllib.parse.urlencode(q)

    def approve(self, d, scopes):
        """Checks the code from the bridge window. Returns (address, None) or (None, text for the page)."""
        given = re.sub(r'\s', '', d.get('window_code', ''))
        with self.lock:
            now = self.clock()
            if self.code is None or now >= self.expires:
                self.code = None
                log.warning('CONNECTOR a connection was requested, but no code is open. bridge/service.sh chat opens one.')
                return None, 'No code is open. Ask your assistant for a new one, on the computer with the bridge: bridge/service.sh chat'
            if now - self.last_try < CODE_INTERVAL:
                return None, 'Too fast, try again.'
            self.last_try = now
            if not hmac.compare_digest(given.encode(), self.code.encode()):
                self.attempts += 1
                left = CODE_ATTEMPTS - self.attempts
                log.warning('CONNECTOR wrong code, %d attempts left', left)
                if left <= 0:
                    self.code = None
                    return None, 'Wrong code. Ask your assistant for a new one.'
                return None, 'Wrong code, %d attempts left.' % left
            self.code = None
            code = secrets.token_urlsafe(32)
            self.codes = {k: v for k, v in self.codes.items() if v['expires'] > now - 600}
            self.codes[digest(code)] = dict(client=d['client_id'], redirect=d['redirect_uri'], challenge=d['code_challenge'], scopes=scopes,
                                            resource=self.resource, expires=now + GRANT_CODE_SECONDS, grant=None)
            log.info('CONNECTOR approved for %s with %s', app_name(d['redirect_uri'], d['client_id']), ' '.join(scopes))
            return self.answer(d, code=code), None

    # --- tokens ---

    def _issue(self, g):
        access, refresh, now = secrets.token_urlsafe(32), secrets.token_urlsafe(32), self.clock()
        # Requests that are still on their way with the last access token are accepted for a moment.
        g['last'] = [g['access'], min(g['access_expires'], now + REFRESH_GRACE)] if 'access' in g else ['', 0]
        g.update(access=digest(access), access_expires=now + ACCESS_SECONDS, refresh=digest(refresh), refresh_expires=now + REFRESH_SECONDS, used=int(now))
        self._save()
        return dict(access_token=access, token_type='Bearer', expires_in=ACCESS_SECONDS, refresh_token=refresh, scope=' '.join(g['scopes']))

    def _drop(self, gid, why):
        self.grants = [g for g in self.grants if g['id'] != gid]
        self._save()
        log.warning('CONNECTOR access withdrawn: %s', why)

    def token(self, d):
        kind, client = d.get('grant_type'), d.get('client_id')
        if d.get('resource') and not self._is_resource(d['resource']):
            raise OAuthError('invalid_target', 'unknown resource')
        with self.lock:
            now = self.clock()
            if kind == 'authorization_code':
                c = self.codes.get(digest(d.get('code', '')))
                if not c:
                    raise OAuthError('invalid_grant', 'unknown code')
                if c['grant'] is not None:          # somebody else may have seen it (OAuth 2.1, 4.1.3)
                    self._drop(c['grant'], 'an authorization code was used twice')
                    raise OAuthError('invalid_grant', 'the code was used already')
                verifier = d.get('code_verifier', '')
                good = re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', verifier) and hmac.compare_digest(b64(hashlib.sha256(verifier.encode()).digest()), c['challenge'])
                if now >= c['expires'] or client != c['client'] or d.get('redirect_uri', c['redirect']) != c['redirect'] or not good:
                    log.warning('CONNECTOR token refused: the code is expired or does not belong to the client')
                    raise OAuthError('invalid_grant', 'the code is expired or does not belong to this client')
                g = dict(id=secrets.token_hex(8), app=app_name(c['redirect'], client), client=client, scopes=c['scopes'], resource=c['resource'], created=int(now), previous=None, rotated=0)
                c['grant'] = g['id']
                self.grants = sorted(self.grants, key=lambda x: x['used'])[-(MAX_GRANTS - 1):] + [g]
                log.info('CONNECTED: %s', g['app'])
                return self._issue(g)
            if kind == 'refresh_token':
                h = digest(d.get('refresh_token', ''))
                g = next((g for g in self.grants if h in (g['refresh'], g['previous'])), None)
                if not g or now >= g['refresh_expires'] or client != g['client'] or g['resource'] != self.resource:
                    raise OAuthError('invalid_grant', 'the access has ended, connect again')
                if h == g['previous'] and now - g['rotated'] > REFRESH_GRACE:       # a lost answer may be repeated for a short time
                    self._drop(g['id'], 'an old refresh token of %s was used again' % g['app'])
                    raise OAuthError('invalid_grant', 'the access has ended, connect again')
                if h == g['refresh']:
                    g['previous'], g['rotated'] = h, now
                return self._issue(g)
        raise OAuthError('unsupported_grant_type', 'authorization_code or refresh_token')

    def revoke(self, d):
        h = digest(d.get('token', ''))
        with self.lock:
            g = next((g for g in self.grants if h in (g['refresh'], g['access'])), None)
            if g and d.get('client_id', g['client']) == g['client']:
                self._drop(g['id'], '%s has disconnected' % g['app'])

    def grant(self, headers):
        """The grant behind a bearer token, or None."""
        m = re.fullmatch(r'[Bb]earer ([A-Za-z0-9_-]{20,100})', headers.get('Authorization') or '')
        if not m:
            return None
        h = digest(m.group(1))
        with self.lock:
            now = self.clock()
            return next((dict(g) for g in self.grants if g['resource'] == self.resource and
                         any(hmac.compare_digest(a, h) and now < until for a, until in ([g['access'], g['access_expires']], g['last']))), None)


STYLE = ('body{font:17px/1.45 -apple-system,system-ui,sans-serif;max-width:26em;margin:3em auto;padding:0 1em;color:#1c1c1e;background:#fff}'
         'input[type=text]{font:600 26px ui-monospace,monospace;letter-spacing:.12em;width:100%;padding:.4em;box-sizing:border-box;border:1px solid #8e8e93;border-radius:10px}'
         'button{font:inherit;padding:.6em 1.2em;border-radius:10px;border:0;margin:1em .5em 0 0}.go{background:#0a60ff;color:#fff}.bad{color:#c00}'
         '@media(prefers-color-scheme:dark){body{color:#f2f2f7;background:#1c1c1e}input[type=text]{background:#2c2c2e;color:#fff}.bad{color:#ff8078}}')
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()


def page(content, form_target=None):
    """(headers, body). The browser may send the form only to this server and on to the app that asked."""
    csp = "default-src 'none'; style-src 'sha256-%s'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'%s" % (STYLE_HASH, ' ' + form_target if form_target else '')
    head = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Room Viewer</title><style>%s</style>' % STYLE
    return {'Content-Type': 'text/html; charset=utf-8', 'Content-Security-Policy': csp, 'X-Frame-Options': 'DENY', 'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff'}, (head + content + '</html>').encode()


def consent_page(d, scopes, problem=None):
    uri = urllib.parse.urlsplit(d['redirect_uri'])
    fields = ('client_id', 'redirect_uri', 'response_type', 'code_challenge', 'code_challenge_method', 'state', 'scope', 'resource')
    hidden = ''.join('<input type="hidden" name="%s" value="%s">' % (k, html.escape(d[k], True)) for k in fields if k in d)
    local = '<p class="bad">This is a program on the device where you see this page, not a website. Any program there could claim this name, so continue only if you have just started the sign-in yourself.</p>' if is_loopback(d['redirect_uri']) else ''
    return page('<h1>Connect %s?</h1><p>It will be able to:</p><ul>%s</ul><p>The access is sent to <b>%s</b>.</p>%s'
                '<p>Continue only if you are adding the connector right now. A page on your computer shows the code. Type it here:</p>%s'
                '<form method="post" action="/oauth/authorize">%s<input type="text" name="window_code" inputmode="numeric" autocomplete="off" maxlength="12" autofocus aria-label="Code from the page on your computer">'
                '<button class="go" name="do" value="connect">Connect</button><button name="do" value="cancel">Cancel</button></form>'
                % (html.escape(app_name(d['redirect_uri'], d['client_id'])), ''.join('<li>%s</li>' % html.escape(SCOPES[s]) for s in scopes), html.escape(uri.netloc), local,
                   '<p class="bad">%s</p>' % html.escape(problem) if problem else '', hidden), '%s://%s' % (uri.scheme, uri.netloc))

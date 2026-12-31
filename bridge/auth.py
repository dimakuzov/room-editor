"""Pairing by a one-time code and verification of signed requests.

Signed text:  RV1 \\n METHOD \\n PATH \\n BRIDGE_ID \\n TIME \\n NONCE \\n SHA256(body)
The private key never leaves the Secure Enclave of the iPhone; this side stores only the public key.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import p256
from objects import write_atomic

CODE_SECONDS, CODE_ATTEMPTS, CODE_INTERVAL = 300, 5, 1.0
CLOCK_WINDOW = 120
NONCE = re.compile(r'[0-9a-f]{32}')


def signed_text(method, path, bridge_id, stamp, nonce, body):
    return '\n'.join(('RV1', method, path, bridge_id, stamp, nonce, hashlib.sha256(body).hexdigest())).encode()


class Rejected(Exception):
    """reason goes to the local log only, public is what the client may know."""

    def __init__(self, reason, public='unauthorized', status=401):
        super().__init__(reason)
        self.reason, self.public, self.status = reason, public, status


class Auth:
    def __init__(self, path, clock=time.time):
        self.path, self.clock, self.started = path, clock, clock()
        self.lock = threading.Lock()
        self.nonces, self.code, self.attempts = {}, None, 0
        self.expires = self.last_try = 0.0
        self.key, self.device = None, None
        self.bridge_id = secrets.token_hex(16)
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
            self.bridge_id = d['bridge_id']
            if d.get('public_key'):
                self.key, self.device = p256.parse_key(base64.b64decode(d['public_key'])), d.get('device')
        else:
            self._save(None)

    def _save(self, public_key):
        write_atomic(self.path, json.dumps(dict(bridge_id=self.bridge_id, public_key=public_key, device=self.device)))

    def open_pairing(self):
        with self.lock:
            self.code, self.expires, self.attempts = '%06d' % secrets.randbelow(10 ** 6), self.clock() + CODE_SECONDS, 0
            return self.code

    def _headers(self, headers):
        stamp, nonce, sig = (headers.get('X-RV-' + k) or '' for k in ('Time', 'Nonce', 'Signature'))
        if not re.fullmatch(r'[0-9]{1,12}', stamp) or not NONCE.fullmatch(nonce) or not 0 < len(sig) <= 100:
            raise Rejected('missing or malformed signature headers')
        try:
            return stamp, nonce, base64.b64decode(sig, validate=True)
        except ValueError:
            raise Rejected('the signature is not base64')

    def pair(self, method, path, headers, body):
        """Binds the key of the phone that knows the code. Any earlier phone loses access."""
        stamp, nonce, sig = self._headers(headers)
        with self.lock:
            now = self.clock()
            if self.code is None:
                raise Rejected('pairing request while pairing is closed', 'pairing_closed', 403)
            if now >= self.expires:
                self.code = None
                raise Rejected('the pairing code has expired', 'pairing_closed', 403)
            if now - self.last_try < CODE_INTERVAL:
                raise Rejected('pairing attempts too fast', 'too_fast', 429)
            self.last_try = now
            try:
                d = json.loads(body)
                code, device = d['code'], str(d['device'])
                raw = base64.b64decode(d['public_key'], validate=True)
                key = p256.parse_key(raw)
                good = isinstance(code, str) and hmac.compare_digest(code.encode(), self.code.encode())
            except (ValueError, KeyError, TypeError):
                good = False
            if not good:
                self.attempts += 1
                left = CODE_ATTEMPTS - self.attempts
                if left <= 0:
                    self.code = None
                raise Rejected('wrong pairing code, %d attempts left' % left, 'wrong_code' if left > 0 else 'pairing_closed', 403)
            if not p256.verify(key, signed_text(method, path, 'pair', stamp, nonce, body), sig):
                raise Rejected('the phone could not prove that it holds the key')
            self.code, self.key, self.nonces = None, key, {}
            self.device = device[:60] if device.isprintable() else 'iPhone'
            self._save(base64.b64encode(raw).decode())
            return self.bridge_id

    def check(self, method, path, headers, body):
        """Cheap checks first, then the signature. Raises Rejected."""
        stamp, nonce, sig = self._headers(headers)
        with self.lock:
            now, key = self.clock(), self.key
            if key is None:
                raise Rejected('no phone is paired yet')
            # Nonces live in memory, so everything signed before this start is refused as well.
            if abs(now - int(stamp)) > CLOCK_WINDOW or int(stamp) <= int(self.started):
                raise Rejected('the request time differs by %.0f s' % (int(stamp) - now), 'clock')
            if nonce in self.nonces:
                raise Rejected('replayed request')
        if not p256.verify(key, signed_text(method, path, self.bridge_id, stamp, nonce, body), sig):
            raise Rejected('wrong signature')
        with self.lock:
            if nonce in self.nonces or key != self.key:
                raise Rejected('replayed request')
            self.nonces[nonce] = now
            if len(self.nonces) > 2000:
                self.nonces = {n: t for n, t in self.nonces.items() if now - t <= 2 * CLOCK_WINDOW + 10}

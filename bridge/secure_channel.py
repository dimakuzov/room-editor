"""End-to-end encryption between phone and computer: the Noise protocol, pattern Noise_NNpsk0_25519_ChaChaPoly_SHA256.

https://noiseprotocol.org/noise.html, revision 34. Both sides prove that they know the 32-byte key from the QR code, and
every connection gets new keys, so a key that leaks later does not open earlier traffic. X25519 and ChaCha20-Poly1305
come from the package "cryptography" (OpenSSL), on the phone from CryptoKit. The app has the same code.
tests/test_relay.py compares it with an independent implementation.
"""
import hashlib
import hmac

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

NAME = b'Noise_NNpsk0_25519_ChaChaPoly_SHA256'
MAX_PLAIN = 65535 - 16


class NoiseError(Exception):
    """Wrong key, or a message that was changed, repeated, lost or put in another order."""


def _hkdf(key, data, n):
    temp, out, last = hmac.digest(key, data, 'sha256'), [], b''
    for i in range(1, n + 1):
        last = hmac.digest(temp, last + bytes([i]), 'sha256')
        out.append(last)
    return out


class Cipher:
    """One direction. The counter is not sent, so nothing can be repeated or left out."""

    def __init__(self, key):
        self.aead, self.n = ChaCha20Poly1305(key), 0

    def _nonce(self):
        self.n += 1
        return bytes(4) + (self.n - 1).to_bytes(8, 'little')

    def encrypt(self, plain, ad=b''):
        return self.aead.encrypt(self._nonce(), plain, ad)

    def decrypt(self, data, ad=b''):
        try:
            return self.aead.decrypt(self._nonce(), data, ad)
        except (InvalidTag, ValueError):
            raise NoiseError('the message cannot be decrypted') from None


class Handshake:
    """The phone: write(), then read(). The computer: read(), then write(). After that `split()` gives (sending, receiving)."""

    def __init__(self, psk, prologue, initiator, private=None):
        self.h = self.ck = hashlib.sha256(NAME).digest()
        self._mix_hash(prologue)
        self.initiator, self.psk = initiator, psk
        self.private = private or X25519PrivateKey.generate()       # a fixed one only in tests
        self.cipher, self.remote = None, None

    def _mix_hash(self, data):
        self.h = hashlib.sha256(self.h + data).digest()

    def _mix_key(self, data):
        self.ck, key = _hkdf(self.ck, data, 2)
        self.cipher = Cipher(key)

    def _psk(self):
        self.ck, t, key = _hkdf(self.ck, self.psk, 3)
        self._mix_hash(t)
        self.cipher = Cipher(key)

    def _ephemeral(self, public):
        self._mix_hash(public)
        self._mix_key(public)

    def _dh(self):
        try:
            self._mix_key(self.private.exchange(self.remote))
        except ValueError:
            raise NoiseError('bad key exchange') from None

    def write(self, payload=b''):
        if self.initiator:
            self._psk()
        public = self.private.public_key().public_bytes_raw()
        self._ephemeral(public)
        if not self.initiator:
            self._dh()
        data = self.cipher.encrypt(payload, self.h)
        self._mix_hash(data)
        return public + data

    def read(self, message):
        if len(message) < 48:
            raise NoiseError('the first message is too short')
        if not self.initiator:
            self._psk()
        self.remote = X25519PublicKey.from_public_bytes(message[:32])
        self._ephemeral(message[:32])
        if self.initiator:
            self._dh()
        payload = self.cipher.decrypt(message[32:], self.h)
        self._mix_hash(message[32:])
        return payload

    def split(self):
        a, b = (Cipher(k) for k in _hkdf(self.ck, b'', 2))
        return (a, b) if self.initiator else (b, a)

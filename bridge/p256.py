"""ECDSA P-256 / SHA-256 signature verification in pure Python (macOS Python has no elliptic curves built in).
Only public data is processed here, so constant-time arithmetic is not needed. Never use it for signing."""
import hashlib

P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)
ZERO = (0, 1, 0)        # Jacobian point at infinity


def parse_key(raw):
    """65 bytes: 0x04, x, y. Raises ValueError unless it is a point on the curve."""
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError('not an uncompressed P-256 key')
    x, y = int.from_bytes(raw[1:33], 'big'), int.from_bytes(raw[33:], 'big')
    if x >= P or y >= P or (y * y - (x * x * x - 3 * x + B)) % P:
        raise ValueError('the point is not on the curve')
    return x, y


def _double(p):
    x, y, z = p
    if not z or not y:
        return ZERO
    zz, yy = z * z % P, y * y % P
    m, s = 3 * (x - zz) * (x + zz) % P, 4 * x * yy % P
    nx = (m * m - 2 * s) % P
    return nx, (m * (s - nx) - 8 * yy * yy) % P, 2 * y * z % P


def _add(p, q):
    if not p[2]:
        return q
    if not q[2]:
        return p
    z1, z2 = p[2] * p[2] % P, q[2] * q[2] % P
    u1, u2 = p[0] * z2 % P, q[0] * z1 % P
    s1, s2 = p[1] * z2 * q[2] % P, q[1] * z1 * p[2] % P
    h, r = (u2 - u1) % P, (s2 - s1) % P
    if not h:
        return ZERO if r else _double(p)
    hh = h * h % P
    hhh, v = h * hh % P, u1 * hh % P
    nx = (r * r - hhh - 2 * v) % P
    return nx, (r * (v - nx) - s1 * hhh) % P, h * p[2] * q[2] % P


def verify(key, message, signature):
    """key: result of parse_key, signature: 64 bytes r || s."""
    if len(signature) != 64:
        return False
    r, s = int.from_bytes(signature[:32], 'big'), int.from_bytes(signature[32:], 'big')
    if not (0 < r < N and 0 < s < N):
        return False
    w = pow(s, -1, N)
    u, v = int.from_bytes(hashlib.sha256(message).digest(), 'big') * w % N, r * w % N
    g, q = (G[0], G[1], 1), (key[0], key[1], 1)
    both, acc = _add(g, q), ZERO
    for i in range(255, -1, -1):
        acc = _double(acc)
        a, b = u >> i & 1, v >> i & 1
        if a or b:
            acc = _add(acc, both if a and b else g if a else q)
    return bool(acc[2]) and acc[0] * pow(acc[2] * acc[2], -1, P) % P % N == r

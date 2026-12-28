"""Two-step sign-in for Forge itself (missing-features list, 2026-12-23): a six-digit code from an authenticator app
(TOTP, RFC 6238: HMAC-SHA1, 30-second steps), and ten one-time recovery codes for a lost phone.

The secret is kept sealed (AES-GCM under the platform's key, `platform_integrations_crypto`), never returned after
setup. A code is accepted one step either side of now, and never twice: the last step used is kept on the login, so a
code seen over someone's shoulder is spent. Recovery codes are kept as SHA-256 hashes and each works once.

Password sign-in asks for the code once it is on. Google, Microsoft and SSO sign-ins leave the second step to that
provider, where the organisation already sets it.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote

from services import platform_integrations_crypto as crypto

STEP = 30
DIGITS = 6
WINDOW = 1
RECOVERY_CODES = 10
ISSUER = "Forge"
_SEAL = "two_step"


def new_secret() -> str:
    """160 random bits, base32 without padding: what an authenticator app is given."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    s = secret.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def code_at(secret: str, step: int) -> str:
    mac = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    n = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** DIGITS)
    return str(n).zfill(DIGITS)


def step_now(at: float | None = None) -> int:
    return int((time.time() if at is None else at) // STEP)


def check(secret: str, code: str, *, last_step: int | None, at: float | None = None) -> int | None:
    """The step the code belongs to, if it is right and newer than the last one used; else None."""
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(code) != DIGITS:
        return None
    now = step_now(at)
    for s in range(now - WINDOW, now + WINDOW + 1):
        if hmac.compare_digest(code_at(secret, s), code):
            return s if last_step is None or s > last_step else None
    return None


def link(secret: str, email: str) -> str:
    """The otpauth:// address an authenticator app reads, from a QR code or pasted."""
    label = quote(f"{ISSUER}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}&algorithm=SHA1&digits={DIGITS}&period={STEP}"


def seal(secret: str) -> dict[str, str]:
    ct, iv = crypto.encrypt(_SEAL, secret)
    return {"ct": ct, "iv": iv}


def unseal(sealed: dict[str, Any] | None) -> str | None:
    if not sealed or not sealed.get("ct"):
        return None
    try:
        return crypto.decrypt(_SEAL, sealed["ct"], sealed["iv"])
    except crypto.CryptoError:
        return None


def _hash(code: str) -> str:
    return hashlib.sha256("".join(ch for ch in code.lower() if ch.isalnum()).encode()).hexdigest()


def new_recovery_codes() -> tuple[list[str], list[str]]:
    """Ten codes shown once (`abcd-efgh`), and their hashes, which are what is kept."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" + "".join(secrets.choice(alphabet) for _ in range(4))
             for _ in range(RECOVERY_CODES)]
    return codes, [_hash(c) for c in codes]


def use_recovery(hashes: list[str] | None, code: str) -> list[str] | None:
    """The hashes left after spending `code`, or None if it is not one of them."""
    h = _hash(code or "")
    left = list(hashes or [])
    for i, x in enumerate(left):
        if hmac.compare_digest(x, h):
            return left[:i] + left[i + 1:]
    return None

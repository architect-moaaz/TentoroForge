"""Secrets Data Studio keeps — a source's connection details, each app's
Studio key — sealed under the platform's master secret (AES-GCM, the same
sealing integration keys use). Never returned by a route, never logged.
"""
from __future__ import annotations

import json
import secrets as _secrets
from typing import Any

_PURPOSE = "data-studio"


class NoMasterSecret(RuntimeError):
    """The platform has no FORGE_INTEGRATIONS_SECRET, so nothing can be sealed."""


def mint() -> str:
    return _secrets.token_urlsafe(32)


def seal(value: Any) -> str:
    from services.platform_integrations_crypto import CryptoError, encrypt
    try:
        ct, iv = encrypt(_PURPOSE, json.dumps(value))
    except CryptoError as exc:
        raise NoMasterSecret("The platform cannot keep secrets yet: its FORGE_INTEGRATIONS_SECRET is not set.") from exc
    return f"{iv}.{ct}"


def unseal(sealed: str | None) -> Any:
    if not sealed:
        return None
    from services.platform_integrations_crypto import CryptoError, decrypt
    iv, _, ct = sealed.partition(".")
    try:
        return json.loads(decrypt(_PURPOSE, ct, iv))
    except (CryptoError, ValueError):
        return None

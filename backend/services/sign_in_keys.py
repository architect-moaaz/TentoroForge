"""An application's own sign-in keys, kept apart from its organisation's.

The platform's credential store is one row per (organisation, provider, key),
and a sign-in provider's keys are named by its entry (`SSO_GOOGLE_CLIENT_ID`):
two applications of one organisation that both sign in with Google would read
one value under one name, so the Google client registered for one app was
pushed to every other (its callbacks are not registered there, and its
consent screen names the wrong product). Keys saved from an app's own
settings are therefore rows under the provider `signin:<project short id>`,
read by that application alone.

THE ORGANISATION'S ROWS STILL COUNT. An app whose keys were set on the
organisation's Integrations page (`app:<integration slug>`, DITANS before
2026-12-18) keeps signing in exactly as before: an app's own keys for an
entry replace the organisation's for THAT entry only, and an entry the app
has none of its own for reads the organisation's.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: Rows an application owns: `signin:<project short id>`.
SCOPE_PREFIX = "signin:"

_ENTRY_KEY = re.compile(r"^SSO_([A-Z0-9_]+?)_(ISSUER|CLIENT_ID|CLIENT_SECRET)$")


def scope_for(short_id: str) -> str:
    """The provider an application's own sign-in rows are kept under."""
    return f"{SCOPE_PREFIX}{short_id}"


def is_scoped(provider: Any) -> bool:
    """A row some application owns (whichever it is)."""
    return str(provider or "").startswith(SCOPE_PREFIX)


def entry_of(key: str) -> str | None:
    """`SSO_OKTA_2_CLIENT_ID` → `OKTA_2`: the entry a name belongs to."""
    m = _ENTRY_KEY.match(str(key or ""))
    return m.group(1) if m else None


def split_rows(rows: Iterable[Any], scope: str | None) -> tuple[list[Any], list[Any]]:
    """(the organisation's rows, this application's own). Another
    application's own rows are in neither: they are never read here."""
    org: list[Any] = []
    own: list[Any] = []
    for row in rows:
        provider = getattr(row, "provider", "")
        if not is_scoped(provider):
            org.append(row)
        elif scope and provider == scope:
            own.append(row)
    return org, own


def overlay(org: dict[str, Any], own: dict[str, Any]) -> dict[str, Any]:
    """The organisation's values with the application's own over them, BY
    ENTRY: an app that set its own Google client never mixes it with the
    organisation's Google secret."""
    mine = {entry_of(k) for k in own if entry_of(k)}
    out = {k: v for k, v in org.items() if entry_of(k) is None or entry_of(k) not in mine}
    out.update(own)
    return out


async def scope_for_output_dir(db: Any, output_dir: Any) -> str | None:
    """The scope of the project at `output_dir`, by the column (a project's
    folder need not be named after its short id); None when unknown."""
    if not output_dir:
        return None
    try:
        from sqlalchemy import select

        from models.project import Project
        res = await db.execute(select(Project.short_id).where(Project.output_dir == str(output_dir).rstrip("/")))
        short_id = res.scalars().first()
    except Exception:  # noqa: BLE001 — unknown: only the organisation's rows are read
        return None
    return scope_for(short_id) if isinstance(short_id, str) and short_id else None


__all__ = ["SCOPE_PREFIX", "entry_of", "is_scoped", "overlay", "scope_for", "scope_for_output_dir", "split_rows"]

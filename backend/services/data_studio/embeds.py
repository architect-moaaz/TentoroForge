"""A Data Studio board on one of the organisation's app pages (plan 2026-12-22-data-studio-bi.md §4.4, phase 5).

For what one app can't work out by itself (several apps, outside data, calculations), a board goes on an app page as a
frame. The app says who is signed in — `<embed>|<email>|<expiry>` signed with the app's own Data Studio key
(`templates/app-foundation/src/lib/studio-embed.ts`), the key Studio already carries to that app's door — and Studio
shows that person their own rows:

- each app's rows through that app's door, as that person, exactly as a Studio member's are (`slices.for_person`);
- a dataset's rows only when its source is shared with them in Studio (so a person who is only in the app sees none);
- or, when the board was set to show everyone the same numbers, its owner's.

Never everything because of who the app says it is: an organisation owner signed in to the app sees what the apps
let them see, not every row — an app's signature cannot raise anyone above its own rules.

Only the app the board was placed on can open it. A placement can be turned off at once.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Any

#: The most ahead an app's signature may say it lasts — its own life is 300 seconds; a little room for clock drift.
SIGNATURE_MAX = 900
#: How long the frame may keep reading after it opened, before the app's page must be opened again.
GRANT_SECONDS = 8 * 3600


class Refused(Exception):
    """Why the frame can't open, in words."""


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def app_signature(key: str, embed: str, email: str, exp: int) -> str:
    """What the app signs (lib/studio-embed.ts `signEmbed`), as the app does it."""
    who = email.strip().lower()
    sig = _b64(hmac.new(key.encode(), f"{embed}|{who}|{exp}".encode(), hashlib.sha256).digest())
    return f"v1.{_b64(who.encode())}.{exp}.{sig}"


def read_app_signature(key: str, embed: str, token: str, now: float | None = None) -> str:
    """The email the app signed for this placement; Refused when it isn't the app's, is for another, or is old."""
    now = time.time() if now is None else now
    try:
        v, who_b, exp_s, sig = token.split(".")
        email, exp = _unb64(who_b).decode("utf-8"), int(exp_s)
    except (ValueError, UnicodeDecodeError):
        raise Refused("This board's address is not right. Open the app's page again.") from None
    if v != "v1" or not hmac.compare_digest(app_signature(key, embed, email, exp), token):
        raise Refused("This board's address was not made by its app. Open the app's page again.")
    if exp <= now:
        raise Refused("This board's address is old. Open the app's page again.")
    if exp > now + SIGNATURE_MAX:
        raise Refused("This board's address says it lasts too long. Check the app server's clock.")
    if "@" not in email:
        raise Refused("The app did not say who is signed in.")
    return email


def _secret() -> bytes:
    from services.data_studio import links as L
    return L._secret()


def grant(embed: str, email: str, now: float | None = None) -> str:
    """What the frame keeps for the rest of its life: this placement, this person, until when — signed by Studio."""
    exp = int((time.time() if now is None else now) + GRANT_SECONDS)
    who = email.strip().lower()
    sig = _b64(hmac.new(_secret(), f"embed|{embed}|{who}|{exp}".encode(), hashlib.sha256).digest())
    return f"g1.{_b64(who.encode())}.{exp}.{sig}"


def read_grant(embed: str, token: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    try:
        v, who_b, exp_s, sig = token.split(".")
        email, exp = _unb64(who_b).decode("utf-8"), int(exp_s)
    except (ValueError, UnicodeDecodeError):
        raise Refused("Open the app's page again to see this board.") from None
    want = _b64(hmac.new(_secret(), f"embed|{embed}|{email}|{exp}".encode(), hashlib.sha256).digest())
    if v != "g1" or not hmac.compare_digest(want, sig):
        raise Refused("Open the app's page again to see this board.")
    if exp <= now:
        raise Refused("This board has been open a long time. Open the app's page again.")
    return email


async def reader(db: Any, org_id: Any, email: str) -> Any:
    """The person the app named, as a reader: their own rows in each app; never every row."""
    from sqlalchemy import func, select

    from models.auth import PlatformUser
    from services.data_studio import runner as R

    user = (await db.execute(select(PlatformUser).where(func.lower(PlatformUser.email) == email.lower()))).scalar_one_or_none()
    who = None
    if user is not None:
        who = (await R.reader_for_user(db, org_id, user.id)).who      # their Studio shares, for datasets
    return R.Reader(email=email, sees_all=False, who=who)


def view(e: Any, name: str | None = None) -> dict[str, Any]:
    return {"id": str(e.id), "item_id": str(e.item_id), "item_name": name, "app": e.app, "page_id": e.page_id,
            "on": e.revoked_at is None, "opens": e.opens or 0,
            "last_opened_at": e.last_opened_at.isoformat() if e.last_opened_at else None,
            "created_at": e.created_at.isoformat() if e.created_at else None,
            "snippet": snippet(str(e.id), name or "Data Studio board")}


def snippet(embed: str, title: str) -> str:
    t = title.replace("\\", "\\\\").replace('"', '\\"').replace("{", "").replace("}", "")[:120]
    return f'<StudioBoard embed="{embed}" title="{t}" />'


def page_ops(model: dict[str, Any], embed: str, title: str) -> list[dict[str, Any]]:
    """The editor's ops that put the frame at the end of the page's first element."""
    roots = model.get("roots") or []
    if not roots:
        raise Refused("This page draws nothing yet, so there is nowhere to put the board.")
    return [{"op": "addImport", "source": "@/components/StudioBoard", "names": ["StudioBoard"]},
            {"op": "insert", "parentId": roots[0]["id"], "index": None, "jsx": snippet(embed, title)}]

"""Where a published application tells an identity provider to send people back.

`NEXTAUTH_URL` is left unset on a publish (NextAuth reads Vercel's own host),
except when the Blueprint declares a sign-in through an identity provider:
then the application must know its address before its first request, and the
address must be the one registered at the provider. That is the project's
production alias, `https://<name>.vercel.app`, which exists before any
deployment does. The redirect to register is `<address>/api/auth/callback/<id>`.
"""
from __future__ import annotations

import json
from pathlib import Path


def sso_declared(output_dir: str | Path) -> bool:
    for blueprint in (Path(output_dir).parent / ".forge" / "blueprint" / "current.json",
                      Path(output_dir) / ".forge" / "blueprint" / "current.json"):
        if blueprint.is_file():
            doc = json.loads(blueprint.read_text("utf-8"))
            from services.blueprint.projection import sign_in_policy
            return bool(sign_in_policy(doc)["sso"])
    return False


def production_alias(project_name: str) -> str:
    return f"https://{project_name}.vercel.app"


def main_domain(output_dir: str | Path) -> str:
    """`https://<name>` for the app's main address when it is live; else its
    Tentoro address when that is live; else "".

    On its own domain the app must know that address: left unset, NextAuth
    builds its callbacks from Vercel's per-deployment host, and a person who
    signs in at app.acme.com is sent somewhere else to finish."""
    for blueprint in (Path(output_dir).parent / ".forge" / "blueprint" / "current.json",
                      Path(output_dir) / ".forge" / "blueprint" / "current.json"):
        if blueprint.is_file():
            doc = json.loads(blueprint.read_text("utf-8"))
            live = [e for e in ((doc.get("deployment") or {}).get("domains") or [])
                    if isinstance(e, dict) and e.get("status") == "live" and e.get("name")]
            # A MAIN ADDRESS ON ITS WAY LEAVES THE TENTORO ONE IN CHARGE, as the
            # domain watch has it (`DomainService.main_address`). DITANS named
            # app.ditans.health its main address before its DNS pointed at
            # Vercel; the next publishes pinned sign-in to <name>.vercel.app
            # and registered the Stripe webhook there, while people used
            # ditans-health.apps.tentoro.ai (2026-12-18).
            main = next((e for e in live if e.get("main")), None) or next(
                (e for e in live if e.get("kind") == "tentoro"), None)
            return f"https://{main['name']}" if main else ""
    return ""


def published_address(output_dir: str | Path, project_name: str) -> str:
    """The address to pin: the live main domain; else the production alias
    when a provider needs one; else "" (NextAuth reads Vercel's own host)."""
    main = main_domain(output_dir)
    if main:
        return main
    return production_alias(project_name) if sso_declared(output_dir) else ""


def stable_address(output_dir: str | Path, project_name: str, alias: str = "") -> str:
    """THE APP'S OWN ADDRESS, the one people are given: its live main domain;
    else the production alias Vercel reports (or `<name>.vercel.app`). The
    per-deployment address Vercel also mints is frozen at that build — a
    tester kept the first publish's and saw a fault fixed in the second
    (pcn4owv7, 2026-10-15); it belongs in the history, not in the toolbar."""
    main = main_domain(output_dir)
    if main:
        return main
    alias = str(alias or "").strip()
    if alias:
        return alias if alias.startswith("http") else f"https://{alias}"
    return production_alias(project_name)


def callback_addresses(address: str, entry_ids: list[str]) -> list[str]:
    return [f"{address.rstrip('/')}/api/auth/callback/{eid}" for eid in entry_ids]


def _domains(output_dir: str | Path) -> list[dict]:
    for blueprint in (Path(output_dir).parent / ".forge" / "blueprint" / "current.json",
                      Path(output_dir) / ".forge" / "blueprint" / "current.json"):
        if blueprint.is_file():
            doc = json.loads(blueprint.read_text("utf-8"))
            return [e for e in ((doc.get("deployment") or {}).get("domains") or [])
                    if isinstance(e, dict) and str(e.get("name") or "").strip()]
    return []


def short_id_of(output_dir: str | Path) -> str:
    """The project's short id, by its `output_dir` column; else the folder's
    name (a project's folder is named after its short id unless made by hand)."""
    try:
        from services.figma.integrations import _run, _session_on_this_loop

        async def look() -> str:
            from sqlalchemy import select

            from models.project import Project
            async with _session_on_this_loop() as db:
                got = (await db.execute(select(Project.short_id).where(
                    Project.output_dir == str(output_dir).rstrip("/")))).scalars().first()
            return str(got or "")
        found = _run(look())
        if found:
            return found
    except Exception:  # noqa: BLE001 — no store: the folder's name
        pass
    root = Path(output_dir)
    return (root.parent if root.name == "app" else root).name


def app_addresses(output_dir: str | Path, short_id: str = "") -> list[dict[str, str]]:
    """EVERY ADDRESS THE APP SIGNS PEOPLE IN AT, each with what to call it:
    the Test side's fixed address; the live app's (its main domain once live,
    else the production alias a publish pins `NEXTAUTH_URL` to); and each of
    its other domains (`deployment.domains`), live or on its way. A provider
    sends a person back only to an address registered with it, so all of
    them are registered before any of them is needed."""
    from services.deploy.environments import test_alias
    from services.deploy.vercel_provider import _slugify
    slug = _slugify(short_id or short_id_of(output_dir))
    live = main_domain(output_dir) or production_alias(slug)
    out = [{"kind": "test", "label": "Test", "address": f"https://{test_alias(slug)}"},
           {"kind": "production", "label": "Live", "address": live}]
    seen = {a["address"] for a in out}
    for e in _domains(output_dir):
        address = f"https://{str(e['name']).strip().lower()}"
        if address in seen:
            continue
        seen.add(address)
        label = "Tentoro address" if e.get("kind") == "tentoro" else "Custom domain"
        if e.get("status") != "live":
            label += " (not live yet)"
        out.append({"kind": "domain", "label": label, "address": address})
    return out


def callbacks_for(output_dir: str | Path, entry_id: str, short_id: str = "") -> list[dict[str, str]]:
    """The redirect to register at the provider for each of the app's addresses."""
    return [{**a, "url": callback_addresses(a["address"], [entry_id])[0]} for a in app_addresses(output_dir, short_id)]


__all__ = ["app_addresses", "callback_addresses", "callbacks_for", "main_domain", "production_alias", "published_address",
           "short_id_of", "sso_declared", "stable_address"]

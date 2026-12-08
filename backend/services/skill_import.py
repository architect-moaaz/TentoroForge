"""Fetching one skill from GitHub, for an organisation's own library.

Only github.com is ever contacted, and only for what the person's address
names: the platform builds each request from validated parts (owner, repo,
commit, folder) and never follows a redirect, so an address cannot send it
anywhere else. The platform's own GitHub credentials are never sent. What comes
back is checked like any imported text (`services.skills.skill_from_text`)
before it is kept.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from services import skills as sk

logger = logging.getLogger(__name__)

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
_HEADERS = {"User-Agent": "tentoro-forge-skills", "Accept": "application/vnd.github+json"}
TIMEOUT = httpx.Timeout(10.0, connect=5.0)


async def _get(client: httpx.AsyncClient, url: str, *, limit: int | None = None) -> httpx.Response | None:
    """One GET. None on a network failure; a redirect is a refusal."""
    try:
        resp = await client.get(url, headers=_HEADERS, follow_redirects=False)
    except httpx.HTTPError as exc:
        logger.info("[skills] GitHub unreachable: %s", exc)
        return None
    if limit is not None and len(resp.content) > limit:
        raise sk.SkillError(f"That SKILL.md is over {limit // 1000} KB — too long to follow.")
    return resp


async def place(fields: dict[str, Any], *, chosen_category: str = "") -> dict[str, Any]:
    """Decide which agents read an imported skill. An admin who picked a category has decided
    where it belongs: the router's rules do the rest. Otherwise a model reads the skill and
    proposes a category and agents (`services.skill_classify`, every answer checked); with no
    usable answer the router's rules stand, and a skill they cannot place is Smith's alone."""
    if chosen_category:
        return fields
    from services import skill_classify
    placed = await asyncio.to_thread(skill_classify.classify, fields["name"], fields["description"], fields["body"])
    if placed:
        fields["category"], fields["agents"], _why = placed
    return fields


async def fetch(url: str, *, slug: str = "", category: str = "", client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """The fields of an `OrgSkill` for the skill at `url`. Raises `SkillError`."""
    target = sk.parse_github_url(url)
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT)
    try:
        ref = target.ref
        repo = await _get(client, f"{API}/repos/{target.owner}/{target.repo}")
        if repo is not None and repo.status_code == 404:
            raise sk.SkillError("That repository was not found, or it is private. Only public repositories can be used.")
        if not ref and repo is not None and repo.status_code == 200:
            ref = str(repo.json().get("default_branch") or "")
        ref = ref or "main"
        sha = ref
        commit = await _get(client, f"{API}/repos/{target.owner}/{target.repo}/commits/{ref}")
        if commit is not None and commit.status_code == 200:
            found = str(commit.json().get("sha") or "")
            if len(found) == 40:
                sha = found
        if len(sha) != 40 or not all(c in "0123456789abcdef" for c in sha):
            if commit is None:
                raise sk.SkillError("GitHub could not be reached. Try again in a moment.")
            if commit.status_code in (403, 429):
                raise sk.SkillError("GitHub is limiting requests right now. Try again in a few minutes.")
            raise sk.SkillError("That version could not be found on GitHub. Check the address and that the branch exists.")
        raw = await _get(client, f"{RAW}/{target.owner}/{target.repo}/{sha}/{target.raw_path}", limit=sk.MAX_IMPORT_BYTES)
        if raw is None:
            raise sk.SkillError("GitHub could not be reached. Try again in a moment.")
        if raw.status_code != 200:
            where = f"{target.owner}/{target.repo}" + (f"/{target.path}" if target.path else "")
            raise sk.SkillError(f"No SKILL.md was found at {where}. Open the skill's folder on GitHub and paste that address.")
        try:
            text = raw.content.decode("utf-8")
        except UnicodeDecodeError:
            raise sk.SkillError("That file is not text.") from None
        licence = ""
        lic = await _get(client, f"{API}/repos/{target.owner}/{target.repo}/license")
        if lic is not None and lic.status_code == 200:
            spdx = str((lic.json().get("license") or {}).get("spdx_id") or "")
            licence = "" if spdx in ("NOASSERTION", "null") else spdx
        source = f"https://github.com/{target.owner}/{target.repo}/tree/{sha}" + (f"/{target.path}" if target.path else "")
        fields = sk.skill_from_text(text, source_url=source, source_ref=sha, license_id=licence,
                                    author=target.owner, slug=slug, category=category)
        return await place(fields, chosen_category=category)
    finally:
        if own:
            await client.aclose()

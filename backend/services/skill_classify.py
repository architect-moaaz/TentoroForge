"""Placing a skill the platform has never seen: which category, and which agents.

The router (`services.skill_router`) decides from a skill's slug, name, tags and
category with fixed rules; that is exact for the library, whose every skill was
reviewed. A skill an organisation brings in later can be about anything, so when
the admin did not say where it belongs, a model READS it (name, description and the
start of its text) and answers from the registry of agents.

What the model says is only ever a PROPOSAL, checked before it is kept:
  - the category must be one of `CATEGORIES`;
  - every agent must be in `skill_router.AGENTS` (and never `smith`, who reads all);
  - at most `MAX_AGENTS`; an empty list is a valid answer (Smith applies it alone);
  - anything else, an error, a timeout or no model: no answer, and the caller falls
    back to the router's rules, which can only narrow, never invent.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from services import skill_library as lib
from services import skill_router as router

logger = logging.getLogger(__name__)

MAX_AGENTS = 4
_BODY_HEAD = 3500

_SYSTEM = """You file written guidance ("skills") for an app builder. The builder is a set of agents; each \
authors ONE part of an application and reads only the skills that are about that part. A skill read by the \
wrong agent is noise in every call that agent makes, so be strict: name an agent only when the skill's \
advice would change what THAT agent writes. Most skills fit one to three agents. A skill about work done \
outside the app (ads, deployment, code review, writing pull requests, running a business) fits none: answer \
an empty list.

Agents (name: what it writes):
{agents}

Categories: {categories}

Answer with ONE JSON object and nothing else:
{{"category": "<one category>", "agents": ["<agent>", ...], "reason": "<one short sentence>"}}"""


def _parse(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def checked(answer: Any) -> tuple[str, list[str], str] | None:
    """`(category, agents, reason)` when the proposal is acceptable, else None."""
    if not isinstance(answer, dict):
        return None
    category = answer.get("category")
    agents = answer.get("agents")
    if category not in lib.CATEGORIES or not isinstance(agents, list):
        return None
    if not all(isinstance(a, str) for a in agents):
        return None
    agents = list(dict.fromkeys(a for a in agents if a != "smith"))
    if len(agents) > MAX_AGENTS or any(a not in router.AGENTS for a in agents):
        return None
    return category, agents, str(answer.get("reason") or "")[:200]


def classify(name: str, description: str, body: str = "", *, model: str | None = None,
             timeout: float = 60.0) -> tuple[str, list[str], str] | None:
    """Ask the model where a skill belongs. None when it cannot be answered safely."""
    try:
        from services import llm_client
        system = _SYSTEM.format(
            agents="\n".join(f"- {a}: {d}" for a, d in router.AGENTS.items() if a != "smith"),
            categories=", ".join(lib.CATEGORIES))
        user = (f"Skill name: {name}\nDescription: {description}\n\nStart of its text:\n{(body or '')[:_BODY_HEAD]}")
        text = llm_client.complete(system=system, messages=[{"role": "user", "content": user}], model=model,
                                   max_tokens=600, temperature=0, timeout=timeout)
    except Exception:  # noqa: BLE001 — no model, no key, a timeout: the router's rules stand
        logger.info("[skills] could not classify %r with a model", name, exc_info=True)
        return None
    return checked(_parse(text))


__all__ = ["MAX_AGENTS", "checked", "classify"]

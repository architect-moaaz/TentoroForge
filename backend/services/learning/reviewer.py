"""The learning reviewer: takes the call the owner would otherwise take (plan §9A).

It reads the **evidence and the proof**, never the proposer's argument (the
cause the proposer wrote is left out of what it is shown), and decides:

    accept · accept at a narrower scope · send back to a lower rung · reject · send to the owner

The hard rules come first, in code. A lesson that breaks one is refused and the
model is not asked. Then the model decides, on its own instructions and, where
one is available, a different model from the proposer's.

It sends a case to the owner instead of deciding when its confidence is below
its bar, when the evidence conflicts (another lesson in force for the same
pattern says something else), or when a code change touches one of the five
areas that are always the owner's.

Its bar is versioned (`LearningReviewerCriteria`). A change that tightens it
goes in on its own; a change that relaxes it waits for the owner.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

from services.learning import hard_rules

logger = logging.getLogger(__name__)

REVIEWER_MODEL = os.environ.get("FORGE_LEARNING_REVIEWER_MODEL", "claude-opus-5-5")

CRITERIA_V1: dict[str, Any] = {
    "min_confidence": 0.7,
    "apps_for_a_lesson": 3,
    "orgs_above_one_org": 3,
    "require_proof": True,
    "owner_areas": ["sign_in_and_permissions", "tenancy", "payments", "forge_migrations", "secrets"],
}

#: Which way is stricter for each number in the criteria.
_STRICTER = {"min_confidence": "higher", "apps_for_a_lesson": "higher", "orgs_above_one_org": "higher"}

#: The five areas that always go to the owner, by what a change touches.
OWNER_AREAS = {
    "sign_in_and_permissions": re.compile(r"\b(auth|sign.?in|login|password|get_current_user|org_access|"
                                          r"permission|role|grant|two.?step|sso|saml|oidc)\b", re.I),
    "tenancy": re.compile(r"\b(tenan\w*|ownership scope|member scope|tenant check|row.?level|scope_to)\b", re.I),
    "payments": re.compile(r"\b(payment|gateway|checkout|stripe|refund|invoice|billing|payments/)\b", re.I),
    "forge_migrations": re.compile(r"\b(alembic|migration)\b", re.I),
    "secrets": re.compile(r"\b(secret|api.?key|\.env\b|encrypt\w*|token|credential)\b", re.I),
}


def owner_areas_touched(text: str) -> list[str]:
    return [name for name, pattern in OWNER_AREAS.items() if pattern.search(text or "")]


async def criteria(db) -> tuple[int, dict[str, Any]]:
    """The criteria in force; the first version is written on first use."""
    from sqlalchemy import select

    from models.learning import LearningReviewerCriteria

    row = (await db.execute(
        select(LearningReviewerCriteria).where(LearningReviewerCriteria.status == "in_force")
        .order_by(LearningReviewerCriteria.version.desc()).limit(1)
    )).scalar()
    if row is None:
        row = LearningReviewerCriteria(version=1, criteria=dict(CRITERIA_V1), change="initial", status="in_force",
                                       note="The first bar.")
        db.add(row)
        await db.flush()
    return row.version, dict(row.criteria or {})


def compare(old: dict[str, Any], new: dict[str, Any]) -> str:
    """'tighten' when nothing in `new` is looser than `old`, else 'relax'."""
    for key, way in _STRICTER.items():
        if key in new and key in old:
            if (way == "higher" and float(new[key]) < float(old[key])) or \
               (way == "lower" and float(new[key]) > float(old[key])):
                return "relax"
    if old.get("require_proof") and not new.get("require_proof", True):
        return "relax"
    if set(old.get("owner_areas") or []) - set(new.get("owner_areas") or old.get("owner_areas") or []):
        return "relax"
    return "tighten"


async def propose_criteria(db, new: dict[str, Any], *, by: str, note: str = "") -> Any:
    """A tightening goes in at once; a relaxing waits for the owner."""
    from sqlalchemy import func, select

    from models.learning import LearningReviewerCriteria

    version, old = await criteria(db)
    merged = {**old, **new}
    change = compare(old, merged)
    top = (await db.execute(select(func.max(LearningReviewerCriteria.version)))).scalar() or version
    row = LearningReviewerCriteria(version=top + 1, criteria=merged, change=change,
                                   status="in_force" if change == "tighten" else "waiting_for_owner",
                                   note=note or None, decided_by=by if change == "tighten" else None)
    if change == "tighten":
        current = await db.get(LearningReviewerCriteria, version)
        if current is not None:
            current.status = "replaced"
    db.add(row)
    await db.flush()
    return row


async def owner_decides_criteria(db, version: int, *, accept: bool, by: str) -> Any:
    from sqlalchemy import update

    from models.learning import LearningReviewerCriteria

    row = await db.get(LearningReviewerCriteria, version)
    if row is None or row.status != "waiting_for_owner":
        return row
    if accept:
        await db.execute(update(LearningReviewerCriteria).where(LearningReviewerCriteria.status == "in_force")
                         .values(status="replaced"))
        row.status = "in_force"
    else:
        row.status = "refused"
    row.decided_by = by
    await db.flush()
    return row


_PROMPT = """You review lessons for an application builder. A lesson changes how every future application is built,
so a wrong one does harm at scale. Decide from the evidence and the proof below, not from anyone's argument.

The lesson:
  says: {statement}
  rung: {rung} (how it is carried: {carrier_kind})
  scope: {scope}
  components: {components}

The evidence: seen {events} times in {apps} applications across {orgs} organisations ({contributing} contribute).
Examples, in generalised words:
{examples}

The proof: {proof}
The hard rules (all passed): {rules}

Choose one decision:
  accept: the lesson is right, general and safe at this scope.
  accept_narrower: right, but only for one organisation.
  lower_rung: right in substance, but carried too heavily; a lighter rung would do.
  reject: wrong, too specific, or not worth what it costs every build.

Reply with JSON only:
{{"decision": "accept|accept_narrower|lower_rung|reject",
  "confidence": 0.0,
  "checked": [{{"item": "...", "passed": true}}],
  "reasons": "two or three sentences, as a person would write them"}}"""


def _ask_model(version: dict[str, Any], examples: list[dict[str, Any]], results: list[Any]) -> dict[str, Any] | None:
    from services.learning.causes import _example_lines

    evidence = version.get("evidence") or {}
    try:
        from services.llm_client import complete

        raw = complete(model=REVIEWER_MODEL, max_tokens=700, content=_PROMPT.format(
            statement=version.get("statement"), rung=version.get("rung"),
            carrier_kind=(version.get("carrier") or {}).get("kind"), scope=json.dumps(version.get("scope") or {}),
            components=", ".join(version.get("components") or []), events=evidence.get("events", 0),
            apps=evidence.get("apps", 0), orgs=evidence.get("orgs", 0),
            contributing=evidence.get("contributing_orgs", 0), examples=_example_lines(examples),
            proof=json.dumps(version.get("proof") or {})[:1500],
            rules=", ".join(r.rule for r in results)))
    except Exception:  # noqa: BLE001
        logger.info("[learning] the reviewer model could not run", exc_info=True)
        return None
    m = re.search(r"\{.*\}", str(raw or ""), re.S)
    try:
        doc = json.loads(m.group(0)) if m else {}
    except ValueError:
        return None
    if doc.get("decision") not in ("accept", "accept_narrower", "lower_rung", "reject"):
        return None
    return doc


def _by_rules(version: dict[str, Any], crit: dict[str, Any]) -> dict[str, Any]:
    """The reviewer with no model: accept what clears the bar on evidence and proof alone."""
    evidence = version.get("evidence") or {}
    enough = int(evidence.get("apps") or 0) >= int(crit.get("apps_for_a_lesson", 3))
    proven = bool((version.get("proof") or {}).get("passed"))
    return {
        "decision": "accept" if enough and proven else "reject",
        "confidence": 0.72 if enough and proven else 0.8,
        "checked": [{"item": f"seen in at least {crit.get('apps_for_a_lesson', 3)} apps", "passed": enough},
                    {"item": "its proof passed", "passed": proven}],
        "reasons": ("Enough apps show it and its proof passed." if enough and proven else
                    "Not enough apps show it, or its proof did not pass."),
    }


async def _first_for_cell(db, scope: dict[str, Any], lesson_id: str) -> str | None:
    """A lesson for a domain, or a type in a domain, that has no lesson in force yet: the owner sees the first."""
    level = scope.get("level")
    if level not in ("domain", "type_domain"):
        return None
    from services.learning import releases

    for other, version in await releases.in_force(db):
        s = version.scope or {}
        if other.id != lesson_id and s.get("level") == level and s.get("domain") == scope.get("domain") \
                and (level == "domain" or s.get("type") == scope.get("type")):
            return None
    return " in ".join(str(scope[k]).replace("_", " ") for k in ("type", "domain") if scope.get(k))


async def review(db, lesson: Any, version: Any, *, examples: list[dict[str, Any]], use_model: bool = True,
                 known_names: list[str] | None = None, replay_cases: int = 0,
                 conflicting: list[str] | None = None) -> Any:
    """Decide one lesson version before rollout, and record the call."""
    from models.learning import LearningReview
    from services.learning.lessons import to_dict

    crit_version, crit = await criteria(db)
    shown = to_dict(lesson, version)
    shown.pop("cause", None)  # the proposer's argument is not the reviewer's to read
    evidence = shown.get("evidence") or {}
    results = hard_rules.check(shown, contributing_orgs=int(evidence.get("contributing_orgs") or 0),
                               replay_cases=replay_cases, known_names=known_names or [])
    relied_on = {"evidence": evidence.get("examples") or [], "pattern": evidence.get("pattern"),
                 "proof": shown.get("proof") or {}}
    base = dict(lesson_id=lesson.id, version=version.version, stage="before_rollout", relied_on=relied_on,
                hard_rules=[r.as_dict() for r in results], criteria_version=crit_version)

    if not hard_rules.passed(results):
        failed = [r for r in results if not r.passed]
        decision = "lower_rung" if [r.rule for r in failed] == ["business_rule_is_a_question_or_a_check"] else "reject"
        row = LearningReview(**base, decision=decision, confidence=1.0, model=None,
                             checked=[{"item": r.rule, "passed": r.passed} for r in results],
                             reasons="Refused by the hard rules: " + "; ".join(f"{r.rule} ({r.detail})" for r in failed))
        db.add(row)
        await db.flush()
        return row

    doc = _ask_model(shown, examples, results) if use_model else None
    model = REVIEWER_MODEL if doc else None
    doc = doc or _by_rules(shown, crit)
    confidence = max(0.0, min(1.0, float(doc.get("confidence") or 0.0)))
    carrier_text = json.dumps(shown.get("carrier") or {}) + " " + (shown.get("statement") or "")
    areas = owner_areas_touched(carrier_text) if (shown.get("carrier") or {}).get("kind") == "pr" else []
    new_cell = await _first_for_cell(db, shown.get("scope") or {}, lesson.id)
    why_sent = ("sensitive_area" if areas else "conflicting_evidence" if conflicting else
                "new_kind_of_app" if new_cell else
                "low_confidence" if confidence < float(crit.get("min_confidence", 0.7)) else None)
    row = LearningReview(
        **base, decision="to_owner" if why_sent else doc["decision"], confidence=confidence, model=model,
        checked=list(doc.get("checked") or [])[:20] + [{"item": r.rule, "passed": True} for r in results],
        reasons=str(doc.get("reasons") or "")[:2000] + (
            f" Sent to you: it touches {', '.join(areas)}." if areas else
            f" Sent to you: it conflicts with {', '.join(conflicting or [])}." if conflicting else
            f" Sent to you: it would be the first lesson for {new_cell}." if new_cell else
            " Sent to you: my confidence is below the bar." if why_sent else ""),
        sent_to_owner=bool(why_sent), why_sent=why_sent,
    )
    if why_sent:
        row.relied_on = {**relied_on, "would_have": doc["decision"]}
    db.add(row)
    await db.flush()
    return row


async def overrule(db, review_id: Any, *, decision: str, by: str, reasons: str = "") -> Any:
    """The super admin undoes, reverses or narrows a call. The overrule is itself a call,
    and counts against the reviewer's record."""
    from models.learning import LearningReview

    original = await db.get(LearningReview, review_id)
    if original is None:
        return None
    original.outcome = "overruled"
    row = LearningReview(lesson_id=original.lesson_id, version=original.version, stage="overrule",
                         decision=decision, confidence=1.0, by=by, overrules=original.id,
                         reasons=reasons or f"Overruled by the super admin: {decision}.",
                         relied_on={"review": str(original.id)})
    db.add(row)
    await db.flush()
    return row


async def record(db) -> dict[str, Any]:
    """How often the reviewer was right: accepted lessons later rolled back, reworked or overruled."""
    from sqlalchemy import select

    from models.learning import LearningReview

    rows = (await db.execute(select(LearningReview).where(LearningReview.stage != "overrule"))).scalars().all()
    accepted = [r for r in rows if r.decision in ("accept", "accept_narrower")]
    undone = [r for r in accepted if r.outcome in ("rolled_back", "reworked", "overruled")]
    by_decision: dict[str, int] = {}
    for r in rows:
        by_decision[r.decision] = by_decision.get(r.decision, 0) + 1
    calibration: dict[str, dict[str, int]] = {}
    for r in accepted:
        band = "0.9+" if (r.confidence or 0) >= 0.9 else "0.8–0.9" if (r.confidence or 0) >= 0.8 else "below 0.8"
        c = calibration.setdefault(band, {"accepted": 0, "undone": 0})
        c["accepted"] += 1
        c["undone"] += 1 if r in undone else 0
    return {
        "decisions": len(rows), "by_decision": by_decision, "accepted": len(accepted), "undone": len(undone),
        "accuracy": round(1 - len(undone) / len(accepted), 3) if accepted else None,
        "sent_to_owner": sum(1 for r in rows if r.sent_to_owner),
        "waiting": sum(1 for r in rows if r.sent_to_owner and not r.owner_decision),
        "calibration": calibration,
        "at": datetime.now(timezone.utc).isoformat(),
    }


DRIFT_SAMPLE = 5


async def drift_check(db, *, sample: int = DRIFT_SAMPLE, use_model: bool = True, now: Any = None) -> dict[str, int]:
    """Weekly: a sample of last week's accepted calls, reviewed again blind by a fresh run.
    A disagreement goes to the owner; it changes nothing on its own."""
    import random
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from models.learning import LearningLesson, LearningLessonVersion, LearningReview

    now = now or datetime.now(timezone.utc)
    rows = (await db.execute(select(LearningReview).where(
        LearningReview.stage == "before_rollout", LearningReview.decision.in_(("accept", "accept_narrower")),
        LearningReview.at >= now - timedelta(days=7)))).scalars().all()
    picked = random.Random(now.strftime("%G-%V")).sample(rows, min(sample, len(rows)))
    out = {"looked": 0, "disagreed": 0}
    for past in picked:
        lesson = await db.get(LearningLesson, past.lesson_id)
        version = (await db.execute(select(LearningLessonVersion).where(
            LearningLessonVersion.lesson_id == past.lesson_id,
            LearningLessonVersion.version == past.version))).scalar()
        if lesson is None or version is None:
            continue
        fresh = await review(db, lesson, version, examples=[], use_model=use_model)
        fresh.stage = "drift"
        out["looked"] += 1
        same = fresh.decision == past.decision or (fresh.decision == "to_owner"
                                                   and (fresh.relied_on or {}).get("would_have") == past.decision)
        if not same:
            fresh.sent_to_owner, fresh.why_sent = True, "drift"
            fresh.reasons = (f"A fresh review would have said {fresh.decision.replace('_', ' ')} where the first "
                             f"said {past.decision.replace('_', ' ')}. " + (fresh.reasons or ""))[:2000]
            fresh.overrules = past.id
            out["disagreed"] += 1
        else:
            fresh.reasons = "A fresh review agreed. " + (fresh.reasons or "")
    await db.flush()
    return out

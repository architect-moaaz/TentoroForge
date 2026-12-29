"""A fault seen in enough apps becomes a lesson: its cause found upstream, placed
on a rung at a scope, proven, decided by the reviewer, and released. Builds that
start after the release read it; builds already running keep the release they pinned."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from services.learning import events, signatures

NOW = datetime.now(timezone.utc)


async def _seed(db, *, check="Navigation↔Page", words="the orders page is not reachable from navigation",
                node="page_contracts", orgs=None, apps=("a1", "a2", "a3"), kind="build.repair"):
    from models.learning import LearningEvent

    orgs = orgs or [uuid.uuid4() for _ in apps]
    sig = signatures.for_finding(node, check, words)
    for i, (app, org) in enumerate(zip(apps, orgs)):
        db.add(LearningEvent(at=NOW - timedelta(hours=i + 1), kind=kind, signature=sig, app=app, org_id=org,
                             component="pages", node=f"{node}:PAGE-{i}", outcome="repaired",
                             payload={"check": check, "shape": signatures.shape_of(words), "reason": words}))
    await db.commit()
    return sig


@pytest.mark.asyncio
async def test_a_fault_in_three_organisations_goes_in_force_for_everyone(test_db, tmp_path):
    from sqlalchemy import select

    from database import async_session
    from models.learning import KnowledgeRelease, LearningPattern, LearningReview
    from services.learning import knowledge, lessons, patterns, pipeline, releases

    async with async_session() as db:
        sig = await _seed(db)
        await patterns.rebuild(db)
        await db.commit()
        out = await pipeline.propose(db, use_model=False)
        [done] = out["lessons"]
        assert done["status"] == "in_force" and done["decision"] == "accept", out
        lesson, version = await lessons.current(db, done["lesson"])
        assert (version.rung, version.scope["level"], version.carrier["kind"]) == ("check", "platform", "check")
        assert version.carrier["node"] == "page_contracts"
        assert "orders" not in version.statement.lower()
        assert version.approved_by == "reviewer" and version.proof["passed"] is True
        pattern = (await db.execute(select(LearningPattern).where(LearningPattern.signature == sig))).scalar()
        assert pattern.status == "in_force" and pattern.lesson_id == lesson.id
        [review] = (await db.execute(select(LearningReview))).scalars().all()
        assert review.decision == "accept" and review.criteria_version == 1
        assert all(r["passed"] for r in review.hard_rules)
        assert "cause" not in str(review.relied_on)  # the reviewer never read the proposer's argument
        release = await db.get(KnowledgeRelease, out["release"])
        assert release.entries == [{"lesson": lesson.id, "version": version.version}]
        assert events.current_release() == release.id
        assert [l["lesson"] for l in releases.load(release.id)["lessons"]] == [lesson.id]
        # Ran twice, nothing new: no second lesson for the same pattern.
        assert (await pipeline.propose(db, use_model=False))["proposed"] == 0
        # Staged: the canary gets it first, every other app keeps the stable release.
        assert release.rollout == "canary"
    assert knowledge.checks_for("page_contracts:PAGE-7", tmp_path) == []
    events.set_current_release(release.id)  # it went through its stages (services.learning.rollout)
    # Read by the observer of that step, in a new build of any app, and noted as used.
    assert knowledge.checks_for("page_contracts:PAGE-7", tmp_path) == [
        "Every page must be reachable from the navigation of each role that uses it."]
    assert knowledge.checks_for("entity_fields", tmp_path) == []
    assert knowledge.used(tmp_path)["observer:page_contracts"]["lessons"] == [lesson.id]


@pytest.mark.asyncio
async def test_a_fault_in_one_organisation_stays_with_it(test_db):
    from database import async_session
    from services.learning import lessons, patterns, pipeline

    org = uuid.uuid4()
    async with async_session() as db:
        await _seed(db, orgs=[org, org, org], check="Observer↔Requirement",
                    words="The list omits the status column the requirement asks for")
        await patterns.rebuild(db)
        await db.commit()
        [done] = (await pipeline.propose(db, use_model=False))["lessons"]
        _lesson, version = await lessons.current(db, done["lesson"])
        assert done["status"] == "in_force"
        assert version.scope == {"level": "org", "org_id": str(org)}
        assert version.rung == "skill" and "page_design" in version.carrier["agents"]


@pytest.mark.asyncio
async def test_too_few_organisations_cannot_teach_everyone(test_db):
    """No organisation behind it, so it would be for everyone: refused by the hard rules."""
    from database import async_session
    from models.learning import LearningEvent
    from services.learning import lessons, patterns, pipeline

    sig = signatures.for_finding("page_contracts", "Navigation↔Page", "page is not reachable")
    async with async_session() as db:
        for app in ("a1", "a2", "a3"):
            db.add(LearningEvent(at=NOW, kind="build.repair", signature=sig, app=app, component="pages",
                                 node="page_contracts", payload={"check": "Navigation↔Page",
                                                                 "shape": "is not reachable"}))
        await db.commit()
        await patterns.rebuild(db)
        await db.commit()
        [done] = (await pipeline.propose(db, use_model=False))["lessons"]
        assert done["status"] == "rejected" and done["decision"] == "reject"
        lesson, _v = await lessons.current(db, done["lesson"])
        assert lesson.status == "rejected"
    assert events.current_release() == 1


@pytest.mark.asyncio
async def test_a_platform_fault_is_drafted_as_a_pull_request_for_the_owner(test_db):
    from database import async_session
    from models.learning import LearningEvent
    from services.learning import lessons, patterns, pipeline

    sig = signatures.for_text("the platform restarted while it ran")
    async with async_session() as db:
        for i, app in enumerate(("a1", "a2", "a3")):
            db.add(LearningEvent(at=NOW, kind="build.run", signature=sig, app=app, org_id=uuid.uuid4(),
                                 outcome="crashed", payload={"error": "the platform restarted while it ran"}))
        await db.commit()
        await patterns.rebuild(db)
        await db.commit()
        [done] = (await pipeline.propose(db, use_model=False))["lessons"]
        lesson, version = await lessons.current(db, done["lesson"])
        assert version.rung == "platform_code" and lesson.status == "approved"
        assert version.proof["pr"]["ok"] is True
        assert "restart" in pipeline.pr_text(lesson.id)
    assert events.current_release() == 1  # code goes in when the owner merges it, not by release


@pytest.mark.asyncio
async def test_a_running_build_keeps_its_release(test_db, tmp_path):
    from database import async_session
    from services.learning import patterns, pipeline

    app = tmp_path / "app-running"
    events.pin_release(app, "run-1")
    assert events.pinned_release(app) == 1
    async with async_session() as db:
        await _seed(db)
        await patterns.rebuild(db)
        await db.commit()
        out = await pipeline.propose(db, use_model=False)
    assert events.current_release() == out["release"] == 2
    assert events.pinned_release(app) == 1

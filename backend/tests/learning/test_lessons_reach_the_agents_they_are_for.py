"""Each agent is handed the lessons for its part of the work, for this app only
(everywhere, its organisation, or itself), most specific first and at most twelve;
the observer checks what lessons made checks; taste and house rules reach those
who make what a person sees, in the order the person's words win."""
import json

import pytest

from services.learning import events, knowledge, releases

ORG, OTHER = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def _l(n, statement, *, agents=("page_design",), level="platform", apps=3, kind="skill", node=None, **scope):
    carrier = {"kind": kind, "agents": list(agents)} if kind != "check" else {"kind": "check", "node": node,
                                                                              "describe": statement}
    return {"lesson": f"L-{n:04d}", "version": 1, "statement": statement, "components": ["pages"],
            "rung": kind, "ladder": "build", "scope": {"level": level, **scope}, "carrier": carrier,
            "evidence": {"apps": apps}}


def _release(lessons, n=2):
    releases.write(n, {"id": n, "lessons": lessons})
    events.set_current_release(n)


def _app(tmp_path, **ctx):
    app = tmp_path / "app"
    (app / ".forge" / "knowledge").mkdir(parents=True)
    (app / knowledge.CONTEXT).write_text(json.dumps({"org_id": ORG, "project_id": "p1", **ctx}))
    return app


def test_an_agent_reads_its_own_lessons_for_this_app_only(tmp_path):
    from services import skills

    _release([
        _l(1, "Every action a requirement names needs a page where its person can do it.", apps=9),
        _l(2, "This organisation's lists show the newest first.", level="org", org_id=ORG),
        _l(3, "Another organisation's rule that must not show here.", level="org", org_id=OTHER),
        _l(4, "Rows must fit the fields they fill.", agents=("data_model",)),
        _l(5, "Every page must be reachable from the navigation.", kind="check", node="page_contracts"),
    ])
    app = _app(tmp_path)
    block = skills.block_for("page_design", app)
    assert "What Forge has learned" in block
    assert block.index("newest first") < block.index("Every action")  # the more specific first
    assert "Another organisation" not in block and "Rows must fit" not in block and "reachable" not in block
    assert "Rows must fit" in skills.block_for("data_model", app)
    assert knowledge.used(app)["page_design"]["lessons"] == ["L-0002", "L-0001"]
    assert knowledge.checks_for("page_contracts", app) == ["Every page must be reachable from the navigation."]
    assert skills.block_for("verification", app) == ""


def test_at_most_twelve_and_a_build_reads_the_release_it_pinned(tmp_path):
    _release([_l(i, f"Lesson number {i} for pages, in general words.", apps=i) for i in range(1, 20)], n=2)
    app = _app(tmp_path)
    assert len(knowledge.choose(releases.load(2), knowledge.context(app), agent="page_design")) == 12
    events.pin_release(app, "run-1", release_id=2)
    _release([_l(30, "A lesson that arrived mid-build.", agents=("page_design", "smith"))], n=3)
    block = knowledge.block_for("page_design", app)
    assert "arrived mid-build" not in block and "number 19" in block
    # Smith works after the build, on the release current now.
    assert "arrived mid-build" in knowledge.block_for("smith", app)


def test_taste_and_house_rules_reach_the_people_who_make_what_is_seen(tmp_path):
    _release([_l(1, "Every action a requirement names needs a page where its person can do it.")])
    app = _app(tmp_path, house_rules=[{"rule": "Use the organisation's plain, formal wording."}],
               taste=[{"rule": "Prefers roomy layouts with large headings."}])
    block = knowledge.block_for("page_design", app)
    assert block.index("house rules") < block.index("tends to want")
    assert "what the person asked wins" in block
    data = knowledge.block_for("data_model", app)
    assert "roomy" not in data and "formal wording" not in data
    smith = knowledge.block_for("smith", app)
    assert "roomy" in smith


def test_the_observer_is_told_what_lessons_made_checks():
    from services.blueprint.observer import critic_prompt

    system, user = critic_prompt({"output": {"x": 1}, "lessonChecks": ["Every page must be reachable."]})
    assert "Also check each of these" in system and "Every page must be reachable." in system
    assert "lessonChecks" not in user
    system, _ = critic_prompt({"output": {"x": 1}})
    assert "Also check" not in system


@pytest.mark.asyncio
async def test_taste_follows_the_person_and_shared_taste_becomes_a_house_rule(test_db):
    import uuid
    from datetime import datetime, timezone

    from database import async_session
    from models.learning import LearningEvent
    from models.org import Organization
    from services.learning import overlays

    org = uuid.uuid4()
    ana, ben = uuid.uuid4(), uuid.uuid4()
    async with async_session() as db:
        db.add(Organization(id=org, name="Northwind Traders", slug="northwind"))
        for person, words in ((ana, "make the headings bigger and bolder"),
                              (ben, "Make the headings bigger and bolder"),
                              (ana, "use softer colours on Northwind Traders pages")):
            db.add(LearningEvent(at=datetime.now(timezone.utc), kind="smith.turn", org_id=org, person_id=person,
                                 component="design", outcome="accepted",
                                 payload={"asked": words, "kind": "taste", "status": "resolved"}))
        db.add(LearningEvent(at=datetime.now(timezone.utc), kind="smith.turn", org_id=org, person_id=ben,
                             component="pages", payload={"asked": "the save button does nothing", "kind": "misread",
                                                         "status": "resolved"}))
        await db.commit()
        result = await overlays.rebuild(db)
        assert result["people"] == 2
        mine = [r["rule"] for r in await overlays.rules_for(db, "person", ana)]
        assert "Make the headings bigger and bolder" in mine
        assert not any("Northwind" in r for r in mine)  # a person's taste names no organisation
        assert [r["rule"] for r in await overlays.rules_for(db, "person", ben)] == ["Make the headings bigger and bolder"]
        house = await overlays.rules_for(db, "org", org)
        assert [(r["rule"], r["people"]) for r in house] == [("Make the headings bigger and bolder", 2)]
        assert (await overlays.rebuild(db))["changed"] == 0  # the same taste is not a new version

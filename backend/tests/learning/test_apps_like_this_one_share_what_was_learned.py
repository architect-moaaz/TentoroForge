"""Forge reads what kind of app each one is: its type, industry, users and traits.
A lesson holds where the apps it came from had those in common, and reaches a
new app of the same kind. A need people asked for after the build becomes a
question asked at the review before the next one. The super admin sees a grid
of kinds of app, and in each cell whether later apps needed fewer corrections."""
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.learning import events, knowledge, needs, placement, profiles, releases, scopes

NOW = datetime.now(timezone.utc)

HIRING = {
    "application": {"name": "Ward Hiring", "description": "Hiring for clinics: candidates apply to nurse jobs, "
                                                         "recruiters review each applicant."},
    "domainReference": {"domain": "healthcare", "subdomain": "hospital staffing"},
    "product": {"capabilities": [{"name": "Jobs", "description": "Post a job and review each candidate"}],
                "personas": [{"name": "Recruiter"}, {"name": "Candidate"}]},
    "roles": [{"id": "recruiter", "name": "Recruiter"}, {"id": "candidate", "name": "Candidate"}],
    "requirements": [{"id": "R1", "description": "A candidate applies to a job with a CV."}],
    "data": {"entities": [{"name": "Job", "fields": [{"name": "title", "type": "string"}]},
                          {"name": "Candidate", "fields": [{"name": "email", "type": "string"}]}]},
    "workflows": [{"name": "Screen", "trigger": {"kind": "db_change"},
                   "steps": [{"type": "action", "config": {"actionType": "db_update", "table": "candidates"}}]}],
    "pages": [{"route": "/jobs", "pattern": "list", "users": ["recruiter"],
               "data": {"primaryEntity": "Job"}}],
}


def _app(root: Path, name: str, doc: dict, *, org=None) -> tuple[Path, SimpleNamespace]:
    out = root / name
    (out / ".forge" / "blueprint" / "versions").mkdir(parents=True)
    (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps(doc))
    (out / ".forge" / "blueprint" / "versions" / "v1.json").write_text(json.dumps(doc))
    return out, SimpleNamespace(id=uuid.uuid4(), org_id=org or uuid.uuid4(), owner_id=uuid.uuid4(), name=name,
                                output_dir=str(out))


def test_a_blueprint_says_what_kind_of_app_it_is():
    got = profiles.for_context(profiles.derive(HIRING))
    assert "recruitment" in got["type"] and "healthcare" in got["domain"]
    assert "recruitment×healthcare" in got["type_domain"]
    assert not got["low_confidence"]
    assert profiles.said(got).startswith("Hiring and applications for healthcare")


def test_a_lesson_holds_where_its_apps_had_that_in_common():
    a = {"type": ["recruitment"], "domain": ["healthcare"], "type_domain": ["recruitment×healthcare"]}
    b = {"type": ["recruitment"], "domain": ["logistics"], "type_domain": ["recruitment×logistics"]}
    assert scopes.shared([a, a, a]) == {"level": "type_domain", "type": "recruitment", "domain": "healthcare"}
    assert scopes.shared([a, a, b]) == {"level": "type", "type": "recruitment"}
    assert scopes.shared([a, {"type": ["crm"], "domain": ["retail"], "type_domain": ["crm×retail"]}]) == \
        {"level": "platform"}
    one_org = [{"org_id": "o1", "contributes": True}] * 3
    assert scopes.choose(one_org, [a, a, a])["level"] == "org"  # one organisation's habit stays its own


def test_a_need_asked_for_after_the_build_becomes_a_gate_question():
    need = needs.of("can we export the candidates list to excel?")
    assert need is not None and need.key == "export"
    pattern = SimpleNamespace(kind="iteration", component="requirements", scope_hint={},
                              payload={"need": "export"}, signature=needs.signature(need), title="Asked for…")
    from services.learning.causes import Cause

    cause = Cause(text="They needed it and did not say so.", component="requirements", confidence=0.8, by="rules")
    placed = placement.place(pattern, cause, examples=[{"org_id": f"o{i}", "project_id": f"p{i}",
                                                        "payload": {"need": "export"}} for i in range(3)],
                             profiles=[{"type": ["recruitment"], "domain": ["healthcare"],
                                        "type_domain": ["recruitment×healthcare"]}] * 3)
    assert placed.ladder == "requirement" and placed.rung == "gate_question"
    assert placed.statement.startswith("Ask at the gate:")
    assert placed.carrier["kind"] == "gate_question" and placed.carrier["need"] == "export"
    assert placed.scope == {"level": "type_domain", "type": "recruitment", "domain": "healthcare"}


@pytest.mark.asyncio
async def test_a_new_app_of_a_known_kind_shows_its_profile_and_lessons_at_the_gate(test_db, tmp_path):
    from database import async_session

    releases.write(2, {"id": 2, "lessons": [
        {"lesson": "L-0001", "version": 1, "statement": "Ask at the gate: should lists export to a spreadsheet?",
         "rung": "gate_question", "ladder": "requirement",
         "scope": {"level": "type_domain", "type_domain": "recruitment×healthcare"},
         "carrier": {"kind": "gate_question", "need": "export",
                     "question": "Should people be able to export lists to a spreadsheet?"}},
        {"lesson": "L-0002", "version": 1, "statement": "Ask at the gate: should people get reminders?",
         "rung": "gate_question", "ladder": "requirement", "scope": {"level": "type", "type": "recruitment"},
         "carrier": {"kind": "gate_question", "need": "reminders", "question": "Should people get reminders?"}},
        {"lesson": "L-0003", "version": 1, "statement": "A lesson for shops only.", "rung": "skill",
         "scope": {"level": "type", "type": "ecommerce"}, "carrier": {"kind": "skill", "agents": ["page_design"]}},
    ]})
    events.set_current_release(2)
    out, project = _app(tmp_path, "hire1", HIRING)
    async with async_session() as db:
        await knowledge.adopt(out, project, db)
        await db.commit()
    view = knowledge.gate_view(out, super_admin=True)
    assert view["profile_said"].startswith("Hiring and applications for healthcare")
    assert [q["lesson"] for q in view["questions"]] == ["L-0001", "L-0002"]
    assert view["questions"][0]["add"] == needs.get("export").requirement
    assert view["lessons_used"]["count"] == 2 and view["lessons_used"]["by_scope"] == {"type_domain": 1, "type": 1}
    assert "lessons_used" not in knowledge.gate_view(out)  # the lessons themselves are for the super admin

    # The person's own words settle a need: it is no longer asked.
    doc = {**HIRING, "requirements": HIRING["requirements"] + [{"id": "R2", "description": "Recruiters export "
                                                                "the candidates list to a spreadsheet."}]}
    (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps(doc))
    later = knowledge.gate_view(out)
    assert [q["lesson"] for q in later["questions"]] == ["L-0002"]
    assert [s["lesson"] for s in later["settled"]] == ["L-0001"]


@pytest.mark.asyncio
async def test_unsure_what_the_app_is_it_uses_only_what_holds_everywhere_until_corrected(test_db, tmp_path):
    from database import async_session

    releases.write(2, {"id": 2, "lessons": [
        {"lesson": "L-0001", "version": 1, "statement": "For hiring apps.", "rung": "skill",
         "scope": {"level": "type", "type": "recruitment"}, "carrier": {"kind": "skill", "agents": ["page_design"]}},
        {"lesson": "L-0002", "version": 1, "statement": "For every app.", "rung": "skill",
         "scope": {"level": "platform"}, "carrier": {"kind": "skill", "agents": ["page_design"]}},
    ]})
    events.set_current_release(2)
    vague = {"application": {"name": "Thing", "description": "A tool."}}
    out, project = _app(tmp_path, "vague", vague)
    async with async_session() as db:
        await knowledge.adopt(out, project, db)
        assert knowledge.context(out)["profile"]["low_confidence"]
        assert [l["lesson"] for l in knowledge.pack(out)["lessons"]] == ["L-0002"]
        await profiles.correct(db, project, out, {"type": ["recruitment"]}, by=project.owner_id)
        await knowledge.resolve(db, out)
        await db.commit()
    assert knowledge.context(out)["profile"]["confirmed"]
    assert [l["lesson"] for l in knowledge.pack(out)["lessons"]] == ["L-0001", "L-0002"]


@pytest.mark.asyncio
async def test_the_learning_curve_is_drawn_for_a_cell(test_db, tmp_path):
    from database import async_session
    from models.learning import LearningAppProfile, LearningEvent
    from services.learning import knowledge_map

    async with async_session() as db:
        for i, rounds in enumerate((6, 5, 2, 1)):
            pid = uuid.uuid4()
            db.add(LearningAppProfile(project_id=pid, org_id=uuid.uuid4(), app=f"h{i}",
                                      type=[{"value": "recruitment", "confidence": 0.9}],
                                      domain=[{"value": "healthcare", "confidence": 0.9}],
                                      users=[{"value": "staff", "confidence": 0.8}],
                                      created_at=NOW - timedelta(days=10 - i)))
            for _ in range(rounds):
                db.add(LearningEvent(kind="iteration", project_id=pid, outcome="corrected", payload={}))
        await db.commit()
        grid = await knowledge_map.grid(db)
        [cell] = [c for c in grid["cells"] if (c["type"], c["domain"]) == ("recruitment", "healthcare")]
        assert cell["apps"] == 4
        got = await knowledge_map.cell(db, "recruitment", "healthcare")
    assert [p["rounds"] for p in got["curve"]] == [6, 5, 2, 1]
    assert got["curve_said"] == "Earlier apps took 5.5 rounds of corrections; later ones 1.5."
    assert got["users"] == [{"value": "staff", "apps": 4}]


@pytest.mark.asyncio
async def test_a_shape_three_organisations_built_and_kept_becomes_a_reference(test_db, tmp_path):
    from database import async_session
    from services.learning import reference

    from models.project import Project

    async with async_session() as db:
        for i in range(3):
            out, project = _app(tmp_path, f"r{i}", HIRING)
            db.add(Project(id=project.id, org_id=project.org_id, owner_id=project.owner_id, name=project.name,
                           output_dir=project.output_dir))
            await profiles.refresh(db, project, out)
        await db.commit()
        got = await reference.rebuild(db)
        assert got["patterns"] >= 1
        refs = await reference.for_profile(db, {"type": ["recruitment"], "domain": ["healthcare"],
                                                "type_domain": ["recruitment×healthcare"]})
    assert any(r["component"] == "workflows" and r["fragment"]["writes"] == ["candidate"] for r in refs)
    assert all(r["accepted_rate"] == 1.0 for r in refs)  # each was kept as first built


@pytest.mark.asyncio
async def test_an_organisation_that_leaves_takes_its_part_out(test_db, tmp_path):
    from database import async_session
    from models.learning import LearningAppProfile

    org = uuid.uuid4()
    async with async_session() as db:
        out, project = _app(tmp_path, "leaving", HIRING, org=org)
        await profiles.refresh(db, project, out)
        await db.commit()
        assert await db.get(LearningAppProfile, project.id) is not None
        await scopes.erase_org(db, org)
        assert await db.get(LearningAppProfile, project.id) is None

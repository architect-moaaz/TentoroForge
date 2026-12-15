"""A design's example rows stay apart, belong to whoever signs in, and come back with a rebuilt app (2026-12-07).

Three gaps the Ditans candidate flow hit, each closed by a script until now:
  * two "Annual flight" benefits of two jobs were one row (named by their label alone);
  * the nurse the screens are drawn for had an id of her own, so every "my …" page opened empty;
  * an app built again from the Blueprint had the import's record and none of its rows.
"""
from __future__ import annotations

import json

from services.blueprint.service import BlueprintService
from services.drawn.seed import SIGNED_IN, identities, record


def _svc(tmp_path):
    svc = BlueprintService.create(output_dir=str(tmp_path), app_id="s", name="S", domain="unknown")
    svc.doc["data"] = {
        "entities": [
            {"id": "ENTITY-001", "name": "Candidate", "table": "candidates", "status": "PROPOSED", "account": True,
             "fields": [{"name": "id", "type": "uuid"}, {"name": "displayName", "type": "string"}]},
            {"id": "ENTITY-002", "name": "Job", "table": "jobs", "status": "PROPOSED",
             "fields": [{"name": "id", "type": "uuid"}, {"name": "title", "type": "string"},
                        {"name": "city", "type": "string"}]},
            {"id": "ENTITY-003", "name": "JobBenefit", "table": "job_benefits", "status": "PROPOSED",
             "fields": [{"name": "id", "type": "uuid"}, {"name": "label", "type": "string"},
                        {"name": "jobId", "type": "uuid", "required": True}]},
            {"id": "ENTITY-004", "name": "Application", "table": "applications", "status": "PROPOSED",
             "fields": [{"name": "id", "type": "uuid"}, {"name": "jobId", "type": "uuid", "required": True},
                        {"name": "candidateId", "type": "uuid", "required": True},
                        {"name": "stage", "type": "string"}]}],
        "relationships": [
            {"from": "ENTITY-002", "fromField": "id", "kind": "one_to_many", "to": "ENTITY-003", "toField": "jobId"},
            {"from": "ENTITY-002", "fromField": "id", "kind": "one_to_many", "to": "ENTITY-004", "toField": "jobId"},
            {"from": "ENTITY-001", "fromField": "id", "kind": "one_to_many", "to": "ENTITY-004",
             "toField": "candidateId"}]}
    svc.save()
    (tmp_path / "app").mkdir()
    return svc


def _rows(tmp_path, table: str) -> list[dict]:
    return [r for f in sorted((tmp_path / "app/src/db/imports").glob("*.json"))
            for p in [json.loads(f.read_text())] if p["table"] == table for r in p["rows"]]


SEED = {
    "Candidate": [{"id": "me", "displayName": "Sara Ahmed"}],
    "Job": [{"id": "icu-1", "title": "ICU Nurse — Cardiac", "city": "Dubai"},
            {"id": "icu-2", "title": "ICU Nurse — Cardiac", "city": "Abu Dhabi"}],
    "JobBenefit": [{"label": "Annual flight", "jobId": "icu-1"}, {"label": "Annual flight", "jobId": "icu-2"}],
    "Application": [{"jobId": "icu-2", "candidateId": "me", "stage": "Offer"}],
}


def test_rows_named_alike_under_different_parents_stay_apart(tmp_path):
    svc = _svc(tmp_path)
    record(svc, SEED, page_id="PAGE-001", app_root=str(tmp_path / "app"))
    jobs = _rows(tmp_path, "jobs")
    assert len(jobs) == 2, "two jobs with one title are two jobs"
    benefits = _rows(tmp_path, "job_benefits")
    assert len(benefits) == 2 and {b["jobId"] for b in benefits} == {j["id"] for j in jobs}


def test_a_row_that_never_shared_its_name_keeps_its_identity():
    entity = {"id": "ENTITY-009", "name": "Plan", "fields": [{"name": "name", "type": "string", "unique": True}]}
    assert identities({"data": {"entities": [entity]}}, entity, [{"name": "Premium"}]) == ["name=premium"]


def test_the_person_drawn_is_whoever_signs_in(tmp_path):
    svc = _svc(tmp_path)
    record(svc, SEED, page_id="PAGE-001", app_root=str(tmp_path / "app"))
    (me,) = _rows(tmp_path, "candidates")
    assert me == {"id": SIGNED_IN, "displayName": "Sara Ahmed"}
    (application,) = _rows(tmp_path, "applications")
    assert application["candidateId"] == SIGNED_IN


def test_several_people_drawn_are_none_of_them_you(tmp_path):
    svc = _svc(tmp_path)
    record(svc, {"Candidate": [{"displayName": "A"}, {"displayName": "B"}]}, page_id="PAGE-001",
           app_root=str(tmp_path / "app"))
    assert SIGNED_IN not in {r["id"] for r in _rows(tmp_path, "candidates")}


def test_a_rebuilt_app_gets_its_example_rows_back(tmp_path):
    import shutil

    from services.smith.data_import import restore

    svc = _svc(tmp_path)
    app = tmp_path / "app"
    record(svc, SEED, page_id="PAGE-001", app_root=str(app))
    before = sorted(p.name for p in (app / "src/db/imports").glob("*.json"))
    shutil.rmtree(app)
    app.mkdir()                                          # a fresh app folder, built again from the Blueprint
    restored = restore(svc.doc, app)
    assert sorted(p.name for p in (app / "src/db/imports").glob("*.json")) == before
    assert len(restored) == len(before)
    assert restore(svc.doc, app) == [], "what the folder holds is left as it is"

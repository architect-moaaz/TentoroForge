"""An exempt role can still read only some rows: `readsFor` (2026-12-17).

DITANS's candidates were exempt from the organisation scope on jobs so they could
browse the job board, and so read every job: drafts, confidential ones, agency
fees, the manager's brief. Per exempt role a rule can now name the rows it reads:
those in the published states, and those one of its own records points at.
Writes keep the exemption. The engine half runs in run-ownership-tests.sh.
"""
import json
import subprocess
from pathlib import Path

from services.blueprint import projection

BACKEND = Path(__file__).resolve().parents[2]

DOC = {
    "data": {"entities": [
        {"id": "ENTITY-020", "name": "Job", "table": "jobs",
         "fields": [{"name": "id", "type": "uuid"}, {"name": "organisationId", "type": "string"},
                    {"name": "status", "type": "string"}]},
        {"id": "ENTITY-030", "name": "Application", "table": "applications",
         "fields": [{"name": "id", "type": "uuid"}, {"name": "candidateId", "type": "uuid"},
                    {"name": "jobId", "type": "uuid"}]},
        {"id": "ENTITY-031", "name": "SavedJob", "table": "saved_jobs",
         "fields": [{"name": "id", "type": "uuid"}, {"name": "candidateId", "type": "uuid"},
                    {"name": "jobId", "type": "uuid"}]},
    ]},
    "security": {"ownershipRules": [
        {"entity": "Job", "column": "organisationId", "kind": "scope", "scope": "member", "reads": "visitors",
         "unscopedRoles": ["Operations", "Candidate"],
         "readsFor": {"Candidate": {"where": {"status": "live"},
                                    "referencedBy": [{"entity": "Application", "column": "jobId"},
                                                     {"entity": "SavedJob", "column": "jobId"}]}}},
        {"entity": "Application", "column": "candidateId", "kind": "scope", "scope": "user"},
    ]},
}


def _jobs_rule(doc):
    return projection.ownership_rules(doc)["jobs"][0]


def test_the_rule_carries_what_the_role_reads_with_tables_for_the_records():
    assert _jobs_rule(DOC)["readsFor"] == {"Candidate": {
        "where": {"status": "live"},
        "referencedBy": [{"table": "applications", "column": "jobId"}, {"table": "saved_jobs", "column": "jobId"}]}}
    assert "Candidate" in _jobs_rule(DOC)["unscopedRoles"]   # writes keep the exemption


def test_a_role_named_with_nothing_still_narrows():
    doc = json.loads(json.dumps(DOC))
    doc["security"]["ownershipRules"][0]["readsFor"] = {"Candidate": {}}
    assert _jobs_rule(doc)["readsFor"] == {"Candidate": {}}


def test_without_it_the_rule_is_as_before():
    doc = json.loads(json.dumps(DOC))
    del doc["security"]["ownershipRules"][0]["readsFor"]
    assert "readsFor" not in _jobs_rule(doc)


def test_the_manifest_types_it(tmp_path):
    projection.project_ownership_rules(DOC, tmp_path)
    text = (tmp_path / "src" / "lib" / "ownership-rules.ts").read_text()
    assert "readsFor?: Record<string, { where?:" in text and '"referencedBy"' in text


def test_the_contract_and_the_rule_writer_know_it():
    contract = (BACKEND / "contracts" / "blueprint.schema.json").read_text(encoding="utf-8")
    assert '"readsFor"' in contract and '"referencedBy"' in contract
    from services.blueprint import executors
    import inspect
    assert "readsFor" in inspect.getsource(executors)


def test_the_engine_narrows_reads_and_its_suite_passes():
    engine = (BACKEND / "templates" / "runtime" / "data-engine.ts").read_text(encoding="utf-8")
    narrowed = engine.index('const narrowed = op === "read" && role && !inProcess ? rule.readsFor?.[role] : undefined;')
    assert narrowed < engine.index("if (role && (rule.unscopedRoles || []).includes(role)) continue;", narrowed)
    out = subprocess.run(["bash", str(BACKEND / "templates/runtime/__tests__/run-ownership-tests.sh")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr[-1500:]
    assert "readsFor: a candidate reads live openings and the ones they applied to" in out.stdout
    assert "readsFor: a process acting for the role reads as its exemption allows" in out.stdout

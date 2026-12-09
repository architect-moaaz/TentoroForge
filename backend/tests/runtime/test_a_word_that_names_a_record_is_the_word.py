"""A plain word in a step's where or values stays the word when it names a record.

A bare value is looked up as a variable (`{landlordId: "landlordId"}`). DITANS
"Record Interview Outcome" (FLOW-495) has an input called `interview`, so its
`{kind: "interview"}` on hiring processes compared `kind` with the interview row
and found nothing: the step that names the next interview stage never ran
(2026-12-09). A record stands for its id in an id column, and for nothing else.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

_BACKEND = Path(__file__).resolve().parents[2]
_ROOT = _BACKEND.parent
_INDEX = _BACKEND / "templates" / "runtime" / "workflows" / "index.ts"


def _tsx() -> Path | None:
    tsx = _ROOT / "node_modules" / ".bin" / "tsx"
    return tsx if tsx.exists() and shutil.which("node") else None


def _rule_source() -> str:
    src = _INDEX.read_text()
    bare = next(l for l in src.splitlines() if l.startswith("const _BARE_IDENT = "))
    rule = "export function _wordOrRecord(" + src.split("export function _wordOrRecord(", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
    return bare + "\n" + rule


@pytest.mark.skipif(_tsx() is None, reason="tsx is not installed")
def test_the_word_stays_the_word_and_a_record_is_its_id_only_in_an_id_column(tmp_path):
    script = tmp_path / "run.mts"
    script.write_text(_rule_source() + """
const interview = { id: "iv-1", title: "Panel" };
const text = { columnType: "PgText" }, uuid = { columnType: "PgUUID" };
console.log(JSON.stringify({
  word: _wordOrRecord("interview", interview, text, "kind"),
  uuidColumn: _wordOrRecord("interview", interview, uuid, "processStage"),
  idName: _wordOrRecord("interview", interview, undefined, "interviewId"),
  plainValue: _wordOrRecord("status", "open", text, "note"),
  template: _wordOrRecord("{{interview}}", interview, text, "kind"),
  literalWord: _wordOrRecord("live", "live", text, "status"),
}));
""")
    proc = subprocess.run([str(_tsx()), str(script)], cwd=_ROOT, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-800:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["word"] == "interview"                 # FLOW-495's `kind: "interview"`
    assert out["uuidColumn"] == "iv-1" and out["idName"] == "iv-1"
    assert out["plainValue"] == "open"                # a bare name of a plain value: unchanged dialect
    assert out["template"] == {"id": "iv-1", "title": "Panel"}  # a template asks for the value itself
    assert out["literalWord"] == "live"


def test_every_where_and_value_reads_a_bare_word_through_the_rule():
    src = _INDEX.read_text()
    where = src.split("export function _buildWhere(", 1)[1].split("\n}\n", 1)[0]
    assert "_wordOrRecord(ref, _resolveRef(ref, ctx), table[field], field)" in where          # equals
    assert "_wordOrRecord(op.value, _resolveRef(op.value, ctx), table[field], field)" in where  # comparisons
    assert "_wordOrRecord(x, _resolveRef(x, ctx), table[field], field)" in where             # one of a list
    values = src.split("export function _resolveValueMap(", 1)[1].split("\n}\n", 1)[0]
    assert "_wordOrRecord(ref, _resolveRef(ref, ctx), table?.[field], field)" in values

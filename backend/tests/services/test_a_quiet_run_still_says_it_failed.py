"""A quiet run still says it failed, unless the page says it (DITANS, 2026-12-21).

`useWorkflow(..., { silent: true })` hid the failure toast as well as the
success one. Most of DITANS's 154 silent runs read the answer and show their
own message, but 11 did not, so a failed "Mark all read" or background save
was a dead tap. `silent` now quiets success. A failure is still said unless
the page reads what the run answered or shows the hook's `error` itself.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from services.blueprint import ui_engineer

TEMPLATES = Path(ui_engineer.__file__).resolve().parents[2] / "templates"
WEB = TEMPLATES / "app-foundation/src/sdk/client.tsx"
NATIVE = TEMPLATES / "native/src/sdk/workflow.ts"


def _unless_read(path: Path) -> str:
    src = path.read_text()
    m = re.search(r"(?:export )?function unlessRead\(.*?\n}\n", src, re.S)
    assert m, f"unlessRead in {path.name}"
    return m.group(0).replace("export ", "", 1)


def _run_in_node(fn: str, body: str) -> list:
    repo = Path(ui_engineer.__file__).resolve().parents[3]
    candidates = [repo / "node_modules/typescript", repo / "frontend/node_modules/typescript",
                  *[p / "node_modules/typescript" for p in repo.parents]]
    ts = next((p for p in candidates if p.exists()), None)
    if ts is None or not shutil.which("node"):
        pytest.skip("no TypeScript to run with")
    script = (
        "const ts=require(process.argv[1]);"
        "const js=ts.transpileModule(process.argv[2],{compilerOptions:{module:1,target:99}}).outputText;"
        "const said=[];" "eval(js+process.argv[3]);"
        "setTimeout(()=>console.log(JSON.stringify(said)),20);"
    )
    proc = subprocess.run(["node", "-e", script, str(ts), fn, body], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip())


CASES = """
const out = {ok:false,result:{},error:'x'};
unlessRead(out, () => false, () => said.push('ignored'));
const r = unlessRead(out, () => false, () => said.push('read'));
if (!r.ok) {}
unlessRead(out, () => true, () => said.push('shown'));
(async () => { const a = await Promise.resolve(unlessRead(out, () => false, () => said.push('awaited'))); a.error; })();
"""


@pytest.mark.parametrize("path", [WEB, NATIVE], ids=["web", "native"])
def test_a_failure_nobody_reads_is_said_and_one_the_page_reads_is_not(path):
    assert _run_in_node(_unless_read(path), CASES) == ["ignored"]


@pytest.mark.parametrize("path", [WEB, NATIVE], ids=["web", "native"])
def test_the_hook_knows_when_the_page_shows_its_error(path):
    src = path.read_text()
    assert "get error() { shown.current = true; return error; }" in src
    assert "else return unlessRead(" in src
    assert "if (!options.silent) say();" in src

"""Every Node script the backend runs finds what it imports, in the image too.

On a developer's machine a bare `import ts from "typescript"` resolves from the
repository root's node_modules. The backend image has no repository root
above /app, so a script whose packages are not declared beside it, and
installed there by the Dockerfile, fails in the image only: the editor could
not read a page (@babel/parser, 2026-09-21), and the words reader could not
read an app's words (typescript, forge-v3 2026-12-28; the deploy's proof
caught it before the cutover).

The rule, read from the scripts' own code (the TypeScript parser, so an
import inside a template string of generated code is not one): a static
`import … from "<package>"` in a backend .mjs is declared in a package.json
in the script's own folder or one above it inside backend/, and the
Dockerfile runs `npm install` in that folder.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
DOCKERFILE = (BACKEND / "Dockerfile").read_text("utf-8")

_LIST = r"""
import ts from "typescript";
import { readFileSync } from "node:fs";
const out = {};
for (const f of JSON.parse(readFileSync(0, "utf-8"))) {
  const src = ts.createSourceFile(f, readFileSync(f, "utf-8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  out[f] = src.statements.filter(s => ts.isImportDeclaration(s)).map(s => s.moduleSpecifier.text);
}
process.stdout.write(JSON.stringify(out));
"""

# Not resolved from the script's folder, by design: page_shots finds playwright through FORGE_PLAYWRIGHT_MODULES.
_ELSEWHERE = {"scripts/page_shots.mjs"}


def _scripts() -> list[str]:
    files = subprocess.run(["git", "ls-files", "*.mjs"], cwd=BACKEND, capture_output=True, text=True, check=True).stdout.split()
    return [f for f in files if not f.startswith(("templates/", "tests/")) and f not in _ELSEWHERE]


def _imports() -> dict[str, list[str]]:
    scripts = _scripts()
    done = subprocess.run(["node", "--input-type=module", "-e", _LIST], input=json.dumps(scripts), cwd=BACKEND,
                          capture_output=True, text=True, timeout=120)
    if done.returncode:
        pytest.skip(f"no typescript to read the scripts with here: {done.stderr.strip()[-200:]}")
    return json.loads(done.stdout)


def _package(name: str) -> str:
    parts = name.split("/")
    return "/".join(parts[:2]) if name.startswith("@") else parts[0]


def _declared_in(script: str, package: str) -> Path | None:
    folder = (BACKEND / script).parent
    while True:
        pj = folder / "package.json"
        if pj.exists():
            deps = json.loads(pj.read_text("utf-8")).get("dependencies") or {}
            if package in deps:
                return folder
        if folder == BACKEND:
            return None
        folder = folder.parent


def _installed_by_the_image(folder: Path) -> bool:
    where = "/app/" + str(folder.relative_to(BACKEND)) if folder != BACKEND else "/app"
    return re.search(rf"RUN cd {re.escape(where)} && npm install\b", DOCKERFILE) is not None


def test_every_package_a_node_script_imports_is_declared_beside_it_and_installed_in_the_image():
    missing = []
    for script, names in _imports().items():
        for name in names:
            if name.startswith((".", "/", "node:")) or name in _NODE_BUILTINS:
                continue
            folder = _declared_in(script, _package(name))
            if folder is None:
                missing.append(f"{script}: {name} is declared in no package.json beside it")
            elif not _installed_by_the_image(folder):
                missing.append(f"{script}: {name} is declared in {folder.relative_to(BACKEND)}/package.json, "
                               "which the Dockerfile does not npm install")
    assert not missing, "\n".join(missing)


def test_the_words_reader_is_one_of_them():
    assert "typescript" in _imports()["services/drawn/words.mjs"]


_NODE_BUILTINS = {"fs", "path", "module", "url", "child_process", "os", "crypto", "util", "stream", "process",
                  "readline", "events", "assert", "http", "https", "zlib", "worker_threads", "buffer", "vm"}

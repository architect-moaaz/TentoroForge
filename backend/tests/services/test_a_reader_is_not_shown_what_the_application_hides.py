"""WHAT THE APPLICATION HIDES IS HIDDEN AT EVERY READ (2026-12-27).

An application keeps a copy of its employer's name, confidential because its
JOB is and only until the stage that job names. A mask reads the row's own
columns, so each page had to remember it, and /api/read, /api/data and the
export showed what a page left out. `src/lib/app-hooks/reads.ts` answers once
and the engine holds every read to it.

Found beside it: the export wrote out the whole table to any role that may read
one row of it, and the data route read the platform's own tables (the event
bus, everyone's notifications) for any signed-in person.

The behaviour is run on a real Postgres by `run-reads-hook-tests.sh`; here, that
the seam is asked everywhere and reaches every app.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from services.runtime_injector import APP_HOOK_FILES, place_app_hooks

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
HOOK = "src/lib/app-hooks/reads.ts"
ENGINE = (TEMPLATES / "runtime/data-engine.ts").read_text("utf-8")
OWN = "export const HIDEABLE = { a: ['b'] };\n"


def _function(name: str) -> str:
    start = re.search(rf"^(?:export )?(?:async )?function {name}\b", ENGINE, re.M).start()
    end = re.search(r"^}\n", ENGINE[start:], re.M).end()
    return ENGINE[start:start + end]


def test_the_default_hides_nothing():
    text = (TEMPLATES / "app-foundation" / HOOK).read_text("utf-8")
    assert "export const HIDEABLE: Record<string, readonly string[]> = {};" in text
    assert "return null;" in text


def test_every_function_that_hands_out_rows_asks():
    for name in ("create", "update", "remove", "findById", "findByIds", "query", "resolveSearch", "resolveSimilar",
                 "attachFkLabels", "rowsForExport", "hideFromReader"):
        assert "_hideOnRows(" in _function(name), name


def test_every_function_that_counts_or_groups_asks():
    for name in ("query", "computeSimple", "joinedCondition", "resolveSeries", "resolveQuery", "resolveSearch", "resolveSimilar"):
        body = _function(name)
        assert "_hidesFor(" in body and "_notHidden(" in body, name
    # and a sealed value is not totalled past it
    for name in ("computeSimple", "resolveSeries", "resolveQuery"):
        body = _function(name)
        assert body.count("_sealedColumn(") == body.count("_unlessHidden("), name


def test_an_app_gets_the_seam_and_keeps_its_own(tmp_path):
    from services.blueprint.assembly import SCAFFOLD_DEFAULTS
    assert HOOK in APP_HOOK_FILES and HOOK in SCAFFOLD_DEFAULTS
    assert HOOK in place_app_hooks(tmp_path)
    (tmp_path / HOOK).write_text(OWN)
    assert place_app_hooks(tmp_path) == []
    assert (tmp_path / HOOK).read_text() == OWN


def test_a_refresh_that_brings_the_engine_brings_what_it_imports(tmp_path):
    from services.smith.sync_app import refresh_engine
    (tmp_path / "src/lib").mkdir(parents=True)
    (tmp_path / "src/lib/data-engine.ts").write_text("// the engine this app was built with\n")
    (tmp_path / "src/app/api/notifications").mkdir(parents=True)
    (tmp_path / "src/app/api/notifications/route.ts").write_text("// and its notifications\n")
    changed = refresh_engine(tmp_path, None, complete=False)
    assert HOOK in changed and "src/app/api/notifications/route.ts" in changed
    assert "hideFromReader" in (tmp_path / "src/app/api/notifications/route.ts").read_text()


def test_a_publish_without_a_blueprint_beside_it_still_has_the_seam(tmp_path):
    from services.deploy.vercel_provider import _refresh_platform_files
    shutil.copytree(TEMPLATES / "app-foundation" / "src" / "app", tmp_path / "src" / "app")
    _refresh_platform_files(tmp_path)
    assert (tmp_path / "src/lib/data-engine.ts").is_file() and (tmp_path / HOOK).is_file()


def test_the_export_reads_through_the_engine():
    route = (TEMPLATES / "runtime/api-export/route.ts").read_text("utf-8")
    assert "rowsForExport(table, {" in route and "db.select()" not in route.split("export async function GET")[1]
    assert "accessConditions(name, rec, ctx, \"read\")" in _function("rowsForExport")


def test_the_platforms_own_tables_are_not_records():
    assert "if (isPlatformTable(getTableName(table as any))) return;" in _function("registerEntity")
    names = set()
    for f in (TEMPLATES / "runtime" / "db").glob("forge-*.schema.ts"):
        names |= set(re.findall(r'pgTable\(\s*"([a-z_]+)"', f.read_text("utf-8")))
    rule = re.compile(r"^_?forge_")
    assert names, "the platform's schemas are here"
    assert not [n for n in names if not rule.match(n) and n not in ("workflow_execution_log", "workflow_tasks")]

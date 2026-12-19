"""A table that lost a column and gained one does not stop the publish.

MEASURED ON DITANS'S PRODUCTION PUBLISH, 2026-12-17. Production had not been
published for weeks. Its `organisations` table still held
`signatory_confirm_token` (and its `_encrypted`/`_mask` twins), which the
definition had since removed, beside six columns the definition had added.
`drizzle-kit push` cannot tell that from a rename, so it asked "created or
renamed from …?". A build has no terminal: push crashed on
`promptColumnsConflicts`, exited 0 having applied nothing, and verify-schema
then listed 307 columns and tables that were never made (`staff_tasks` among
them). The deploy failed.

The answer was already known. Renames are written to `src/db/migrations.json`
and applied by prepare-schema before the push; whatever is left over is a
removal, and its values have just been copied to `forge_retired.rows`. So
prepare-schema finishes those removals itself, only where push would ask
(a removal beside an addition, for columns of one table, or for tables), and
push then has nothing to ask.
"""
from __future__ import annotations

import re
from pathlib import Path

SRC = (Path(__file__).resolve().parents[2]
       / "templates" / "app-foundation" / "src" / "db" / "prepare-schema.ts").read_text()


def _body(name: str) -> str:
    start = SRC.index(f"async function {name}(")
    end = SRC.index("\n}\n", start)
    return SRC[start:end]


def _main() -> str:
    return SRC[SRC.index("async function main()"):]


def test_prepare_schema_finishes_a_removal_push_would_ask_about():
    body = _body("finishRemovals")
    assert "DROP COLUMN" in body and "DROP TABLE" in body
    # Columns: only a table that both lost and gained one, where push asks.
    assert re.search(r"if \(!gone\.length \|\| !added\) continue;", body)
    # Tables: only when a declared table is missing too, where push asks.
    assert re.search(r"if \(undeclared\.length && missing\)", body)


def test_declared_means_what_push_reads_every_file_of_the_schema_folder():
    """The first trial on a copy of DITANS Production dropped forge_file_links
    and forge_device_tokens: their files sit in src/db/schema/ (push reads
    them) but the barrel does not export them. Judged from the barrel, a table
    with rows would have been emptied."""
    body = _body("finishRemovals")
    assert "await tablesPushSees()" in body and "if (!declared) return [];" in body
    sees = _body("tablesPushSees")
    assert 'path.resolve("src/db/schema")' in sees and "recursive: true" in sees
    # A file that cannot be read means nothing is judged a removal.
    assert sees.count("return null;") == 2


def test_the_platforms_own_tables_are_never_dropped():
    body = _body("finishRemovals")
    assert '!t.startsWith("_forge")' in body and '!t.startsWith("drizzle")' in body


def test_a_removal_is_finished_only_after_its_values_are_kept_and_nothing_was_refused():
    main = _main()
    kept = main.index("retired = await keepRetired(")
    finished = main.index("finished = await finishRemovals(")
    assert kept < finished
    guard = main.rindex("if (!blocked.length) {", 0, kept)
    assert guard < kept and main.index("}", finished) > finished


def test_renames_are_applied_before_anything_is_taken_as_a_removal():
    main = _main()
    assert main.index("renamed = await applyRenames(") < main.index("finished = await finishRemovals(")


def test_what_was_finished_is_said_in_the_build_log():
    main = _main()
    assert "removal(s) finished" in main
    assert "push would have asked" in main

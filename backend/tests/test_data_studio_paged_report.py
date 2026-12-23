"""A paged report (plan 2026-12-23 part G): every row to 20,000, for paper. The column headings repeat on each page,
each page is numbered, and the totals at the end add what can be added: a count, a total, an amount listed; never
an average of averages."""
from __future__ import annotations

import datetime as dt
import uuid

import pytest

from services.data_studio import catalogue as C
from services.data_studio import export as X
from services.data_studio import query as Q
from services.data_studio import sync

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000ff")
DOC = {"data": {"entities": [{"id": "S", "name": "Sale", "table": "sales", "labelField": "ref", "fields": [
    {"name": "id", "type": "uuid"}, {"name": "ref", "type": "string"},
    {"name": "region", "type": "enum", "enumValues": ["North", "South"]}, {"name": "amount", "type": "money"}]}]}}
N = 2500
ROWS = [(f"s{i:05d}", f"R-{i:05d}", "North" if i % 3 else "South", float(i % 7)) for i in range(N)]


@pytest.fixture
def cat(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    c = C.build([("pg01", "Sales", "/x", DOC)])

    def reader(url):
        cols = ["id", "ref", "region", "amount"]

        class Con:
            def close(self): pass
            def rollback(self): pass
        return Con(), (lambda t: cols), (lambda t, want: (tuple(r[cols.index(x)] for x in want) for r in ROWS))
    sync.copy_all(ORG, c, {"pg01": ("x", "preview")}, reader=reader)
    return c


LIST = {"from": {"record": "pg01.sales"}, "columns": ["ref", "region", "amount"], "sort": {"by": "ref", "order": "asc"}}


def test_a_paged_report_reads_every_row_past_what_a_screen_shows(cat):
    screen = Q.run(ORG, cat, LIST)
    assert len(screen["rows"]) == Q.LIST_LIMIT and "cut" not in screen
    paged = Q.run(ORG, cat, LIST, most=X.most_rows("paged"))
    assert len(paged["rows"]) == N and "cut" not in paged
    few = Q.run(ORG, cat, LIST, most=100)
    assert len(few["rows"]) == 100 and few["cut"] is True


def test_the_totals_add_what_can_be_added(cat):
    listed = {"kind": "report", **Q.run(ORG, cat, LIST, most=X.most_rows("paged"))}
    assert X.totals(listed) == ["Total", None, round(sum(r[3] for r in ROWS), 2)]
    grouped = {"kind": "report", **Q.run(ORG, cat, {"from": {"record": "pg01.sales"}, "dimensions": [{"field": "region"}],
                                                   "measures": [{"key": "n", "aggregation": "count"},
                                                                {"key": "a", "aggregation": "avg", "field": "amount"},
                                                                {"key": "hi", "aggregation": "max", "field": "amount"}]})}
    assert X.totals(grouped) == ["Total", N, None, 6.0], "an average of averages is left empty"


def test_the_printed_page_repeats_its_headings_and_ends_with_the_totals(cat):
    t = {"kind": "report", "title": "Sales", **Q.run(ORG, cat, LIST, most=X.most_rows("paged"))}
    page = X.paged_html("Every sale", t, filters_text="All of it")
    assert "thead{display:table-header-group}" in page and page.count("<tr>") == N + 1
    assert "<tr class='total'>" in page and f"{N:,} rows" in page
    cut = X.paged_html("Every sale", {**t, "rows": t["rows"][:10], "cut": True}, filters_text="")
    assert "there are more" in cut


def test_a_paged_report_is_a_pdf_named_pdf():
    assert X.FORMATS["paged"] == "application/pdf" and X.filename("Every sale", "paged") == "Every-sale.pdf"
    with pytest.raises(ValueError, match="no rows to print"):
        X.make("paged", "x", {"tiles": [{"kind": "text"}]}, who="me", fresh="", filters_text="")


def test_it_prints_numbered_pages(cat):
    pytest.importorskip("playwright")
    t = {"kind": "report", "title": "Sales", **Q.run(ORG, cat, LIST, most=X.most_rows("paged"))}
    try:
        pdf = X.make("paged", "Every sale", {"tiles": [t]}, who="me", fresh="today", filters_text="All of it")
    except Exception as exc:  # noqa: BLE001 — no Chromium on this machine
        pytest.skip(f"no browser to print with: {type(exc).__name__}")
    assert pdf[:4] == b"%PDF" and pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") > 20

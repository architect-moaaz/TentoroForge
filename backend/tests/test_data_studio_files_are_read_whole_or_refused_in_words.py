"""An uploaded file is read whole, or refused in words (2026-12-16).

Found by feeding it real-world and hostile files: five kinds of damaged file raised raw errors (a 500 to the person);
a repeated column name silently dropped a whole column of data; text saved by Excel (Windows-1252) turned into �."""
from __future__ import annotations

import io
import zipfile

import pytest

from services.data_studio import sources as S


@pytest.mark.parametrize("name,data", [
    ("damaged.xlsx", b"this is not a zip"), ("damaged.parquet", b"PAR1 not really"), ("damaged.json", b"{not json"),
    ("empty.json", b""), ("binary.csv", bytes(range(256)) * 50), ("deep.json", b"[" * 100_000 + b"]" * 100_000),
    ("renamed.xlsx", b"id,name\n1,a\n"), ("truncated.xlsx", b"PK\x03\x04" + b"\x00" * 30),
])
def test_a_file_that_cannot_be_read_is_a_problem_in_words(name, data):
    with pytest.raises(S.SourceProblem) as e:
        S.parse_file(name, data)
    assert "could not be read as" in str(e.value) and "Traceback" not in str(e.value)


def test_a_file_of_another_kind_is_refused_by_name():
    for n in ("virus.exe", "notes.docx", "data.sql", "archive.zip", "noextension"):
        with pytest.raises(S.SourceProblem, match="reads CSV, Excel, JSON and Parquet"):
            S.parse_file(n, b"x")


def test_a_zip_that_claims_gigabytes_is_refused_not_opened(monkeypatch):
    monkeypatch.setattr(S, "MAX_OPENED_BYTES", 100_000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * 5_000_000)       # a few KB packed, megabytes opened
    assert len(buf.getvalue()) < 20_000
    with pytest.raises(S.SourceProblem, match="far larger once opened"):
        S.parse_file("bomb.xlsx", buf.getvalue())


def test_a_repeated_column_name_keeps_every_column():
    t, _ = S.parse_file("dups.csv", b"amount,Amount,note,amount\n1,2,x,3\n4,5,y,6\n")
    table = t["dups"]
    assert table.column_names == ["amount", "Amount_2", "note", "amount_3"]
    assert table.to_pylist() == [{"amount": 1.0, "Amount_2": 2.0, "note": "x", "amount_3": 3.0},
                                 {"amount": 4.0, "Amount_2": 5.0, "note": "y", "amount_3": 6.0}]
    assert S._names(["", None, "a", "a"]) == ["column_1", "column_2", "a", "a_2"]


def test_an_empty_header_cell_gets_a_name_and_a_header_that_looks_like_another_stays_distinct():
    assert S._names(["a", "a_2", "a"]) == ["a", "a_2", "a_3"]          # the rename never lands on a name already there


def test_text_saved_by_excel_is_read_as_written():
    t, _ = S.parse_file("excel.csv", "name,city\nJosé,Zürich\nZoë,Köln\n".encode("cp1252"))
    assert t["excel"].to_pylist() == [{"name": "José", "city": "Zürich"}, {"name": "Zoë", "city": "Köln"}]
    u, _ = S.parse_file("utf.csv", "name\n日本語 José\n".encode("utf-8"))
    assert u["utf"].to_pylist() == [{"name": "日本語 José"}]
    v, _ = S.parse_file("bom.csv", b"\xef\xbb\xbfid,name\n1,a\n")
    assert v["bom"].column_names == ["id", "name"]                       # a byte-order mark is not part of the first name


def test_a_very_long_field_does_not_stop_the_file():
    t, _ = S.parse_file("long.csv", b"a,b\n" + b"x" * 200_000 + b",1\n")
    assert t["long"].num_rows == 1


def test_a_parquet_file_that_claims_too_many_rows_is_refused(monkeypatch):
    import pyarrow as pa
    import pyarrow.parquet as pq

    buf = io.BytesIO()
    pq.write_table(pa.table({"a": [1, 2, 3]}), buf)
    monkeypatch.setattr(S, "MAX_PARQUET_ROWS", 2)
    with pytest.raises(S.SourceProblem, match="more than 2 rows"):
        S.parse_file("big.parquet", buf.getvalue())
    monkeypatch.setattr(S, "MAX_PARQUET_ROWS", 10)
    assert S.parse_file("ok.parquet", buf.getvalue())[0]["ok"].num_rows == 3


def test_ordinary_files_still_read():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws.append(["city", "amount"])
    ws.append(["Köln", 10])
    ws.append(["Wien", 20])
    buf = io.BytesIO()
    wb.save(buf)
    t, _ = S.parse_file("sales.xlsx", buf.getvalue())
    assert t["sales"].to_pylist() == [{"city": "Köln", "amount": 10}, {"city": "Wien", "amount": 20}]
    j, _ = S.parse_file("rows.json", b'{"data": [{"a": 1, "b": {"c": 2}}]}')
    assert list(j.values())[0].num_rows == 1

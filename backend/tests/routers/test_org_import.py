"""A file of people is read, shown to the admin, and saved only as approved."""
import io
import json

import pytest

from services import org_import as I

pytestmark = pytest.mark.asyncio


def _xlsx(*rows, before=()):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in before:
        wb.active.append(r)
    ws = wb.create_sheet("Staff") if before else wb.active
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _rows(name, data, kind="people"):
    return I.read(kind, name, data if isinstance(data, bytes) else data.encode()).rows


PRIYA = {"first_name": "Priya", "last_name": "Sharma", "email": "priya@acme.com"}


@pytest.mark.parametrize("name,data", [
    ("a.csv", "First Name,Last Name,Email\nPriya,Sharma,priya@acme.com\n"),
    ("a.csv", 'Full Name;Work Email\n"Sharma, Priya";PRIYA@acme.com\n'),
    ("a.tsv", "Name\tE-mail\nPriya Sharma\tpriya@acme.com\n"),
    ("a.csv", "\ufeffName,Email\r\nPriya Sharma,priya@acme.com\r\n"),
    ("a.csv", "Name,Email\nPriya Sharma,priya@acme.com\n".encode("utf-16")),
    ("a.csv", "Priya Sharma,priya@acme.com\n"),
    ("a.txt", "Team list\n\n1. Priya Sharma - priya@acme.com\n"),
    ("a.txt", "Priya Sharma <priya@acme.com>\n"),
    ("a.txt", "Name: Priya Sharma\nEmail: priya@acme.com\n"),
    ("a.json", json.dumps({"people": [{"firstName": "Priya", "lastName": "Sharma", "email": "priya@acme.com"}]})),
    ("a.xlsx", _xlsx(["Acme staff"], [], ["Name", "Email ID"], ["Mrs Priya Sharma", "priya@acme.com"], before=(["Read me"],))),
])
async def test_the_same_person_whatever_the_file(name, data):
    assert _rows(name, data) == [PRIYA]


async def test_ids_from_excel_and_commas_in_cells_survive():
    assert _rows("a.xlsx", _xlsx(["Emp ID", "Name", "Email"], [1042.0, "A B", "a@b.co"]))[0]["employee_id"] == "1042"
    row = _rows("a.csv", 'Name,Email,Title\nA B,a@b.co,"Lead, Payroll"\n')[0]
    assert row["title"] == "Lead, Payroll"


@pytest.mark.parametrize("name,data", [
    ("a.csv", b""), ("a.pdf", b"%PDF-1.4 x"), ("a.xls", b"\xd0\xcf\x11\xe0rest"), ("a.xlsx", b"PK\x03\x04broken"),
    ("a.docx", b"PK\x03\x04broken"), ("a.bin", b"ab\x00\x01"), ("a.txt", b"hello, this is only a note"),
    ("a.json", b"[1, 2]"), ("a.json", b"[{"), ("a.csv", b"Name,Email\n"),
])
async def test_what_cannot_be_read_is_said(name, data):
    with pytest.raises(I.CannotRead):
        _rows(name, data)


async def test_the_limits():
    with pytest.raises(I.CannotRead):
        _rows("a.csv", b"x" * (I.MAX_BYTES + 1))
    many = "Name,Email\n" + "".join(f"A B,p{i}@a.co\n" for i in range(I.MAX_ROWS + 1))
    with pytest.raises(I.CannotRead):
        _rows("a.csv", many)


async def _read(c, org, data, kind="people", name="a.csv"):
    return await c.post(f"/api/orgs/{org}/import/{kind}/read", files={"file": (name, data)})


async def _save(c, org, rows, kind="people"):
    return await c.post(f"/api/orgs/{org}/import/{kind}/save", json={"rows": rows})


async def test_read_then_approve(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    await auth_client.post(f"{base}/departments", json={"name": "Human Resources"})
    r = await _read(auth_client, org_id, b"Emp ID,Name,Email,Dept,Team,Manager\nE1,Priya Sharma,priya@acme.com,HR,Core,\n"
                                         b"E2,Ravi Kumar,ravi@acme.com,Finance,Core,Priya Sharma\n")
    assert r.status_code == 200, r.text
    got = r.json()
    assert [x["action"] for x in got["rows"]] == ["add", "add"] and got["taken"]["employee_id"] == "Emp ID"
    hint = next(p for p in got["rows"][0]["problems"] if p["field"] == "department")
    assert hint["use"] == "Human Resources" and not hint["stops"]
    assert (await auth_client.get(f"{base}/people")).json() == []           # nothing saved by reading

    rows = [x["values"] for x in got["rows"]]
    rows[0]["department"] = "Human Resources"
    made = (await _save(auth_client, org_id, rows)).json()
    assert made == {"added": 2, "changed": 0, "same": 0, "departments": 1, "teams": 1}
    people = {p["email"]: p for p in (await auth_client.get(f"{base}/people")).json()}
    assert people["ravi@acme.com"]["manager_id"] == people["priya@acme.com"]["id"]
    assert people["priya@acme.com"]["employee_id"] == "E1" and len(people["priya@acme.com"]["team_ids"]) == 1
    depts = {d["name"]: d["id"] for d in (await auth_client.get(f"{base}/departments")).json()}
    assert set(depts) == {"Human Resources", "Finance"} and people["priya@acme.com"]["department_id"] == depts["Human Resources"]

    # The same file again changes nothing; a new title is one change, and an empty cell empties nothing.
    assert (await _save(auth_client, org_id, rows)).json()["same"] == 2
    again = await auth_client.post(f"{base}/import/people/check", json={"rows": [{"email": "priya@acme.com", "title": "Head"}]})
    assert again.json()["rows"][0]["action"] == "change" and again.json()["rows"][0]["changes"] == {"title": "Head"}
    await _save(auth_client, org_id, [{"email": "priya@acme.com", "title": "Head"}])
    now = next(p for p in (await auth_client.get(f"{base}/people")).json() if p["email"] == "priya@acme.com")
    assert (now["title"], now["employee_id"], now["first_name"]) == ("Head", "E1", "Priya")


async def test_a_row_that_must_be_settled_saves_nothing(auth_client, org_id):
    good = {"email": "a@b.co", "first_name": "A", "last_name": "B", "employee_id": "1"}
    for bad in ({**good, "employee_id": "2"}, {**good, "email": "c@b.co"}, {"first_name": "X", "last_name": "Y"},
                {**good, "email": "not-an-email", "employee_id": ""}, {"email": "z@b.co", "first_name": "Z"},
                {"email": "z@b.co", "first_name": "Z", "last_name": "Z", "manager": "z@b.co"}):
        r = await _save(auth_client, org_id, [good, bad])
        assert r.status_code == 422, bad
        assert any(p["stops"] for p in r.json()["rows"][1]["problems"]), bad
    assert (await auth_client.get(f"/api/orgs/{org_id}/people")).json() == []
    loop = [{"email": "a@b.co", "first_name": "A", "last_name": "A", "manager": "b@b.co"},
            {"email": "b@b.co", "first_name": "B", "last_name": "B", "manager": "a@b.co"}]
    assert (await _save(auth_client, org_id, loop)).status_code == 422


async def test_departments_teams_roles_and_groups(auth_client, org_id):
    base = f"/api/orgs/{org_id}"
    await _save(auth_client, org_id, [{"email": "a@b.co", "first_name": "A", "last_name": "B"}])
    for kind, data in (("departments", b"Department,Parent,Head\nHR,,a@b.co\nRecruitment,HR,\n"), ("teams", b"Team,Department,Lead\nCore,HR,A B\n"),
                       ("roles", b"- Auditor: checks the books\n- Buyer\n"), ("groups", b"Group,Members\nSafety,\"a@b.co; nobody@b.co\"\n")):
        r = await _read(auth_client, org_id, data, kind, "a.txt" if kind == "roles" else "a.csv")
        assert r.status_code == 200, (kind, r.text)
        saved = await _save(auth_client, org_id, [x["values"] for x in r.json()["rows"]], kind)
        assert saved.status_code == 200 and saved.json()["added"] == len(r.json()["rows"]), (kind, saved.text)
    depts = {d["name"]: d for d in (await auth_client.get(f"{base}/departments")).json()}
    assert depts["Recruitment"]["parent_id"] == depts["HR"]["id"] and depts["HR"]["head_person_id"]
    g = (await auth_client.get(f"{base}/groups")).json()[0]
    assert g["member_count"] == 1
    r = await _save(auth_client, org_id, [{"name": "HR", "parent": "Recruitment"}], "departments")
    assert r.status_code == 422


async def test_only_an_admin_and_only_these_lists(auth_client, org_id, client):
    assert (await _read(auth_client, org_id, b"Name\nx\n", "passwords")).status_code == 404
    assert (await _save(auth_client, org_id, [])).status_code == 422
    other = await client.post("/api/auth/signup", json={"email": "z@z.co", "name": "Z", "password": "Testpass123"})
    client.headers["Authorization"] = f"Bearer {other.json()['access_token']}"
    assert (await _read(client, org_id, b"Name,Email\nA B,a@b.co\n")).status_code in (403, 404)
    assert (await _save(client, org_id, [{"email": "a@b.co"}])).status_code in (403, 404)


@pytest.mark.parametrize("heading", ["E-mail Address", "e_mail", "EMail", "Email (work)", "Official E-Mail ID", "Where to write"])
def test_the_email_column_is_known_whatever_it_is_called(heading):
    """"E-mail Address" was left out as an unknown column, and every row then said it had no email (2026-12-29)."""
    from services import org_import
    sheet = org_import.read("people", "s.csv", f"Emp No,Full Name,{heading},Reporting Manager\n7,Priya Nair,priya@x.co,hana@x.co\n8,Omar Khan,omar@x.co,hana@x.co\n".encode())
    assert [r["email"] for r in sheet.rows] == ["priya@x.co", "omar@x.co"]
    assert sheet.rows[0]["employee_id"] == "7" and sheet.rows[0]["manager"] == "hana@x.co" and not sheet.unused


def test_two_columns_of_addresses_are_not_guessed_between():
    from services import org_import
    sheet = org_import.read("people", "s.csv", b"Full Name,Alpha,Beta\nPriya Nair,a@x.co,b@x.co\n")
    assert "email" not in sheet.rows[0] and sheet.unused == ["Alpha", "Beta"]

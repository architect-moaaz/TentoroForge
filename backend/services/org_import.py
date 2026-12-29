"""An organisation's people, departments, teams, roles and groups from a file.

Three steps, and nothing is saved before the last:
  read()    the file as rows, each cell under the field it was taken for
  review()  each row against the organisation: new, a change, already there,
            or something an admin must settle first, and why
  save()    the rows an admin approved, all of them or none

Excel, CSV (comma, semicolon, tab, pipe), JSON and plain text. Fixed rules, no
model call: the same file always reads the same way, and what could not be told
is said on the row for a person to settle, never guessed in silence.
"""
from __future__ import annotations

import csv
import datetime as dt
import difflib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from typing import Any

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.org import Department, OrgGroup, OrgGroupMember, OrgPerson, OrgRole, Team, TeamMember
from services import app_genre

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
_MAX_UNZIPPED = 80 * 1024 * 1024


class CannotRead(ValueError):
    """The file, in words for the person who chose it."""


#: kind → field → what its column is called, normalised (lower case, words). The first is the plain one.
COLUMNS: dict[str, dict[str, tuple[str, ...]]] = {
    "people": {
        "email": ("email", "email address", "work email", "official email", "mail", "email id", "mail id", "company email", "office email", "employee email",
                  "emp email", "business email", "corporate email", "primary email", "contact email", "work email address", "official email id",
                  "official email address", "company email address", "mail address", "login"),
        "first_name": ("first name", "firstname", "given name", "forename", "fname"),
        "last_name": ("last name", "lastname", "surname", "family name", "lname"),
        "name": ("name", "full name", "fullname", "employee name", "person", "employee", "staff name", "member name", "emp name", "name of employee", "display name"),
        "employee_id": ("employee id", "emp id", "id", "employee code", "emp code", "employee number", "emp no", "employee no", "staff id",
                        "staff no", "staff number", "badge", "badge number", "personnel number", "code", "empid", "id no", "id number"),
        "title": ("title", "job title", "designation", "position", "job", "role", "job role", "occupation"),
        "department": ("department", "dept", "department name", "dept name", "division", "function", "business unit"),
        "team": ("team", "team name", "squad", "teams"),
        "manager": ("manager", "manager email", "reports to", "reporting to", "reporting manager", "supervisor", "line manager",
                    "manager name", "reporting manager email", "supervisor email", "reports to email", "line manager email",
                    "manager email address", "reporting manager name", "reporting officer"),
    },
    "departments": {
        "name": ("name", "department", "department name", "dept", "dept name", "division"),
        "description": ("description", "about", "purpose", "details", "notes"),
        "parent": ("parent", "parent department", "under", "belongs to", "reports to", "part of"),
        "head": ("head", "head email", "head of department", "hod", "lead", "manager", "department head"),
    },
    "teams": {
        "name": ("name", "team", "team name", "squad"),
        "description": ("description", "about", "purpose", "details", "notes"),
        "department": ("department", "dept", "department name", "division"),
        "head": ("lead", "team lead", "lead email", "leader", "head", "manager"),
    },
    "roles": {
        "name": ("name", "role", "role name"),
        "description": ("description", "about", "purpose", "details", "notes", "responsibilities"),
    },
    "groups": {
        "name": ("name", "group", "group name"),
        "description": ("description", "about", "purpose", "details", "notes"),
        "members": ("members", "member emails", "emails", "people", "member"),
    },
}
KINDS = tuple(COLUMNS)
FIELDS: dict[str, tuple[str, ...]] = {
    "people": ("first_name", "last_name", "email", "employee_id", "title", "department", "team", "manager"),
    **{k: tuple(v) for k, v in COLUMNS.items() if k != "people"},
}
_LIMITS = {"first_name": 100, "last_name": 100, "employee_id": 64, "email": 255, "title": 255, "name": 255, "department": 255, "team": 255}
_EMAIL = re.compile(r"[A-Za-z0-9._%+'\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


@dataclass
class Sheet:
    """What was read: rows of field → text, and the line each came from."""
    rows: list[dict[str, str]]
    lines: list[int]
    #: field → the column's own heading, so an admin sees what was taken for what.
    taken: dict[str, str] = field(default_factory=dict)
    #: headings nothing was made of
    unused: list[str] = field(default_factory=list)


def _key(heading: Any) -> str:
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(heading or ""))
    # E-mail, e_mail and EMail are one word.
    return re.sub(r"\be mail", "email", re.sub(r"[^a-z0-9]+", " ", s.lower()).strip())


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))                          # Excel keeps the ID 1042 as 1042.0
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()[:10]
    if isinstance(v, (list, tuple)):
        return ", ".join(_cell(x) for x in v)
    if isinstance(v, dict):
        return _cell(v.get("email") or v.get("name") or "")
    return re.sub(r"\s+", " ", str(v).replace("\u00a0", " ").replace("\u200b", "")).strip()


# ── The file as a table ────────────────────────────────────────────────────

def _text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise CannotRead("This file's text could not be read. Save it again as CSV (UTF-8).") from exc
    if b"\x00" in data[:4096]:
        raise CannotRead("This is not a text or Excel file. Use Excel (.xlsx), CSV, JSON or a text file.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")   # what Excel on Windows saves a CSV as


def _workbook(data: bytes, kind: str) -> list[list[str]]:
    import openpyxl

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > _MAX_UNZIPPED:
                raise CannotRead("This workbook is too large to read. Keep only the list and try again.")
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except CannotRead:
        raise
    except Exception as exc:  # noqa: BLE001 — a damaged or locked workbook fails in many ways
        raise CannotRead("This Excel file could not be opened. If it has a password, remove it; else save it again as .xlsx.") from exc
    best: tuple[int, list[list[str]]] = (-1, [])
    try:
        for ws in book.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            rows = []
            for i, r in enumerate(ws.iter_rows(values_only=True)):
                if i > MAX_ROWS + 50:
                    break
                rows.append([_cell(c) for c in r[:100]])
            # The sheet whose headings say most of what is looked for; the first, between equals.
            score = _header(rows, kind)[1]
            if any(any(r) for r in rows) and score > best[0]:
                best = (score, rows)
    finally:
        book.close()
    return best[1]


def _delimited(text: str) -> list[list[str]] | None:
    """The text as a table, or None when it is not one."""
    lines = [l for l in text.splitlines() if l.strip()]
    best: tuple[float, str] | None = None
    for d in (",", ";", "\t", "|"):
        counts = [len(r) for r in csv.reader(io.StringIO("\n".join(lines[:40])), delimiter=d)]
        if not counts or max(counts) < 2:
            continue
        usual = max(set(counts), key=counts.count)
        if usual < 2:
            continue
        share = counts.count(usual) / len(counts)
        if best is None or (share, usual) > (best[0], 0) and share > best[0]:
            best = (share, d)
    if best is None or best[0] < 0.6:
        return None
    return [[_cell(c) for c in r] for r in csv.reader(io.StringIO(text), delimiter=best[1])]


def _takes(headings: list[str], kind: str) -> dict[int, str]:
    """column index → field. A heading's closest meaning wins, once per field."""
    ranked = []
    for i, h in enumerate(headings):
        # "Email (work)" is the email; a heading that means something whole is taken whole.
        for miss, k in enumerate(dict.fromkeys((_key(h), _key(re.sub(r"\(.*?\)", " ", str(h or "")))))):
            for f, names in COLUMNS[kind].items():
                if k in names:
                    ranked.append((names.index(k) + 100 * miss, i, f))
    out: dict[int, str] = {}
    for _, i, f in sorted(ranked):
        if i not in out and f not in out.values():
            out[i] = f
    return out


def _header(rows: list[list[str]], kind: str) -> tuple[int, int]:
    """Which row is the headings (a title often stands above them), and how many it names."""
    best = (-1, 0)
    for i, r in enumerate(rows[:20]):
        n = len(_takes(r, kind))
        # A list of data is not headings: an address is a value.
        if n > best[1] and not any(_EMAIL.fullmatch(c) for c in r):
            best = (i, n)
    return best


def read(kind: str, filename: str, data: bytes) -> Sheet:
    if kind not in COLUMNS:
        raise CannotRead("That cannot be uploaded here.")
    if not data.strip():
        raise CannotRead("This file is empty.")
    if len(data) > MAX_BYTES:
        raise CannotRead("This file is over 5 MB. Split it and upload the parts one at a time.")
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    if data[:4] == b"PK\x03\x04":
        if ext in ("docx", "pptx", "zip", "odt", "ods"):
            raise CannotRead("Use Excel (.xlsx), CSV, JSON or a text file. A Word list can be saved as Plain Text (.txt).")
        sheet = _from_table(kind, _workbook(data, kind))
    elif data[:4] == b"\xd0\xcf\x11\xe0":
        raise CannotRead("This is an old or password-protected Excel file. Open it and save it as .xlsx, without a password.")
    elif data[:4] == b"%PDF":
        raise CannotRead("A PDF cannot be read reliably. Use Excel (.xlsx), CSV, JSON or a text file.")
    else:
        text = _text(data)
        if ext == "json" or text.lstrip()[:1] in ("[", "{"):
            sheet = _from_json(kind, text)
        else:
            sheet = _from_blocks(kind, text)
            if sheet is None:
                table = _delimited(text)
                sheet = _from_table(kind, table, text) if table else _from_lines(kind, text)
    if not sheet.rows:
        raise CannotRead("Nothing to add was found in this file. The first row should name the columns, for example: "
                         + ", ".join(_say(f) for f in FIELDS[kind][:5]) + ".")
    if len(sheet.rows) > MAX_ROWS:
        raise CannotRead(f"This file has more than {MAX_ROWS:,} rows. Split it and upload the parts one at a time.")
    return sheet


def _say(f: str) -> str:
    return {"employee_id": "Employee ID", "head": "Head's email"}.get(f, f.replace("_", " ").capitalize())


def _from_table(kind: str, table: list[list[str]], text: str = "") -> Sheet:
    at, named = _header(table, kind)
    needs = {"name", "email", "first_name"} if kind == "people" else {"name"}
    takes = _takes(table[at], kind) if at >= 0 else {}
    if not named or not needs & set(takes.values()):
        # No headings: people can still be told by what the cells hold.
        return _from_values(table) if kind == "people" else _from_lines(kind, text or "\n".join(" - ".join(c for c in r if c) for r in table))
    heads = table[at]
    if kind == "people" and "email" not in takes.values():
        # Whatever it is called, a column of nothing but addresses is the email, when only one could be.
        columns = {i: [r[i] for r in table[at + 1:] if i < len(r) and r[i]] for i in range(len(heads)) if i not in takes}
        mails = [i for i, cells in columns.items() if cells and all(_EMAIL.fullmatch(c) for c in cells)]
        if len(mails) == 1:
            takes[mails[0]] = "email"
    out = Sheet([], [], {f: heads[i] for i, f in sorted(takes.items())}, [h for i, h in enumerate(heads) if h and i not in takes])
    for n, r in enumerate(table[at + 1:], start=at + 2):
        row = {f: r[i] for i, f in takes.items() if i < len(r) and r[i]}
        if row:
            out.rows.append(_named(kind, row))
            out.lines.append(n)
    return out


def _from_json(kind: str, text: str) -> Sheet:
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise CannotRead("This JSON file is not valid JSON.") from exc
    if isinstance(doc, dict):
        doc = doc.get(kind) if isinstance(doc.get(kind), list) else next((v for v in doc.values() if isinstance(v, list)), [doc])
    if not isinstance(doc, list) or not all(isinstance(x, (dict, str)) for x in doc):
        raise CannotRead("This JSON should be a list with one entry each.")
    doc = [{"name": x} if isinstance(x, str) else x for x in doc]
    heads = list(dict.fromkeys(k for x in doc for k in x))
    return _from_table(kind, [[str(h) for h in heads], *[[_cell(x.get(h)) for h in heads] for x in doc]])


def _from_blocks(kind: str, text: str) -> Sheet | None:
    """Name: Priya Sharma
       Email: priya@acme.com        … a blank line, or the first label again, starts the next."""
    pairs: list[tuple[int, str | None, str, str]] = []
    said = 0
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            pairs.append((n, None, "", ""))
            continue
        m = re.match(r"^\s*(?:[-*•]\s*)?([A-Za-z][A-Za-z .\-_]{1,30}?)\s*[:=]\s*(.*)$", line)
        f = next(iter(_takes([m.group(1)], kind).values()), None) if m else None
        if f:
            pairs.append((n, f, _cell(m.group(2)), m.group(1).strip()))
            said += 1
    lines = [l for l in text.splitlines() if l.strip()]
    if said < 2 or said < 0.6 * len(lines):
        return None
    out = Sheet([], [])
    row: dict[str, str] = {}
    at = 0

    def close() -> None:
        nonlocal row
        if row:
            out.rows.append(_named(kind, row))
            out.lines.append(at)
        row = {}

    for n, f, value, label in pairs:
        if f is None or f in row:
            close()
        if f:
            if not row:
                at = n
            if value:
                row[f] = value
            out.taken.setdefault(f, label)
    close()
    return out


def _from_lines(kind: str, text: str) -> Sheet:
    """One to a line. For people: "Priya Sharma - HR Manager - priya@acme.com"; for the rest: "Finance: pays the bills"."""
    table, lines = [], []
    for n, line in enumerate(text.splitlines(), start=1):
        s = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if not s:
            continue
        lines.append(n)
        if kind == "people":
            table.append([c for c in (_cell(c) for c in re.split(r"\s+[-–—]\s+|[|;,\t<>()]|\s{2,}", s)) if c])
        else:
            m = re.match(r"^(.+?)\s*(?::|\s[-–—]\s|\t|\|)\s*(.+)$", s)
            table.append([_cell(m.group(1)), _cell(m.group(2))] if m else [_cell(s)])
    if kind == "people":
        out = _from_values(table)
        out.lines = [lines[i - 1] for i in out.lines]
        return out
    # Prose is not a list of names.
    rows = [(r, n) for r, n in zip(table, lines) if len(r[0]) <= 80 and _key(r[0]) not in COLUMNS[kind]["name"]]
    return Sheet([{"name": r[0], **({"description": r[1]} if len(r) > 1 else {})} for r, _ in rows], [n for _, n in rows])


_ID = re.compile(r"^(?=.*\d)[A-Za-z]{0,6}[-_/#]?\d{1,10}$")
_PHONE = re.compile(r"^\+?[\d\s().\-]{8,}$")
_PERSON = re.compile(r"^[^\W\d_][\w'.\- ]*$")
_TITLE = re.compile(r"\b(?:manager|engineer|developer|director|officer|executive|analyst|assistant|associate|head|lead|intern|consultant|"
                    r"specialist|coordinator|administrator|designer|accountant|recruiter|supervisor|president|vp|c[etfo]o|architect|"
                    r"representative|partner|clerk|technician|operator|driver|nurse|teacher|trainer|senior|junior|chief|hr)\b", re.I)


def _from_values(table: list[list[str]]) -> Sheet:
    """People with no headings, told by what each cell holds. A row with no
    address is not taken for a person: a title, a note, a total."""
    out = Sheet([], [])
    for n, r in enumerate(table, start=1):
        row: dict[str, str] = {}
        rest = []
        for c in r:
            m = _EMAIL.search(c)
            if m and "email" not in row:
                row["email"] = m.group(0)
                left = _cell(re.sub(r"[<>()\[\]:]", " ", c.replace(m.group(0), " ")))
                if left and _key(left) not in ("email", "mail"):
                    rest.append(left)
            elif _ID.match(c) and "employee_id" not in row:
                row["employee_id"] = c
            elif c and not _PHONE.match(c):
                rest.append(c)
        if "email" not in row:
            continue
        # The name is what is left first that reads as one; what is a job is a job.
        name = next((c for c in rest if _PERSON.match(c) and not _TITLE.search(c) and not app_genre.department_kinds(c)), None)
        if name:
            row["name"] = name
            rest.remove(name)
        dept = next((c for c in rest if app_genre.department_kinds(c) and not _TITLE.search(re.sub(r"(?i)^hr$", "", c))), None)
        if dept:
            row["department"] = dept
            rest.remove(dept)
        if rest:
            row["title"] = rest[0]
        out.rows.append(_named("people", row))
        out.lines.append(n)
    return out


def _named(kind: str, row: dict[str, str]) -> dict[str, str]:
    """A person's one name as first and last."""
    if kind != "people":
        return row
    whole = row.pop("name", "")
    if whole and not (row.get("first_name") and row.get("last_name")):
        if whole.count(",") == 1:                       # "Sharma, Priya"
            last, first = (p.strip() for p in whole.split(","))
        else:
            parts = re.sub(r"^(?:mr|mrs|ms|miss|dr|prof)\.?\s+", "", whole, flags=re.I).split()
            first, last = " ".join(parts[:-1]) or whole, parts[-1] if len(parts) > 1 else ""
        row.setdefault("first_name", first)
        if last:
            row.setdefault("last_name", last)
    if row.get("email"):
        m = _EMAIL.search(row["email"])                 # "Priya <priya@acme.com>", "mailto:…"
        row["email"] = (m.group(0) if m else row["email"]).lower()
    return row


# ── Against the organisation ───────────────────────────────────────────────

@dataclass
class Known:
    """What the organisation has already."""
    departments: list[Department]
    teams: list[Team]
    people: list[OrgPerson]
    roles: list[OrgRole]
    groups: list[OrgGroup]

    @classmethod
    async def load(cls, db: AsyncSession, org_id: uuid.UUID) -> "Known":
        async def all_(t):
            return list((await db.execute(select(t).where(t.org_id == org_id))).scalars())
        return cls(await all_(Department), await all_(Team), await all_(OrgPerson), await all_(OrgRole), await all_(OrgGroup))

    def table(self, kind: str) -> list[Any]:
        return {"departments": self.departments, "teams": self.teams, "roles": self.roles, "groups": self.groups}[kind]


def _by_name(rows: list[Any]) -> dict[str, Any]:
    return {str(r.name).strip().lower(): r for r in rows}


def _problem(f: str, message: str, *, stops: bool = False, use: str | None = None) -> dict[str, Any]:
    return {"field": f, "message": message, "stops": stops, "use": use}


def _new_name(f: str, said: str, have: list[Any], what: str, in_file: set[str]) -> dict[str, Any] | None:
    """A department or team the organisation has not got: said, with the one it may be."""
    k = said.lower()
    if k in _by_name(have) or k in in_file:
        return None
    close = difflib.get_close_matches(k, list(_by_name(have)), n=1, cutoff=0.8)
    use = _by_name(have)[close[0]].name if close else None
    if use is None and what == "department":
        kinds = app_genre.department_kinds(said)
        same = [d.name for d in have if kinds and set(app_genre.department_kinds(d.name)) == set(kinds)]
        use = same[0] if len(same) == 1 else None
    return _problem(f, f"{said} is a new {what}; it will be created." + (f" Did you mean {use}?" if use else ""), use=use)


def _person_ref(said: str, by_email: dict[str, str], by_id: dict[str, str], by_name: dict[str, list[str]]) -> tuple[str | None, str | None]:
    """The address of the person a cell names (by address, ID or name), or why not."""
    m = _EMAIL.search(said)
    if m:
        e = m.group(0).lower()
        return (e, None) if e in by_email else (None, f"{e} is not in People or in this file.")
    if said.lower() in by_id:
        return by_id[said.lower()], None
    found = by_name.get(re.sub(r"\s+", " ", said.lower()), [])
    if len(found) == 1:
        return found[0], None
    return None, (f"More than one person is called {said}. Use the email instead." if found else f"{said} is not in People or in this file.")


def _refs(known: Known, rows: list[dict[str, str]]) -> tuple[dict, dict, dict]:
    by_email: dict[str, str] = {}
    by_id: dict[str, str] = {}
    by_name: dict[str, list[str]] = {}
    for email, eid, name in [(p.email, p.employee_id, f"{p.first_name} {p.last_name}") for p in known.people] + \
                            [(r.get("email", ""), r.get("employee_id"), f"{r.get('first_name', '')} {r.get('last_name', '')}") for r in rows]:
        e = str(email or "").lower()
        if not e:
            continue
        by_email[e] = e
        if eid:
            by_id[str(eid).lower()] = e
        n = re.sub(r"\s+", " ", name).strip().lower()
        if n and e not in by_name.setdefault(n, []):
            by_name[n].append(e)
    return by_email, by_id, by_name


def clean(kind: str, row: dict[str, Any]) -> dict[str, str]:
    """Only this kind's fields, trimmed; the address in lower case."""
    out = {f: _cell(row.get(f)) for f in FIELDS[kind]}
    if out.get("email"):
        out["email"] = out["email"].lower()
    return {k: v for k, v in out.items() if v}


def check(kind: str, rows: list[dict[str, Any]], known: Known) -> list[dict[str, Any]]:
    """Each row with what would happen to it: `action` is add | change | same,
    `changes` the fields a change would write, `problems` what to look at. A
    problem that `stops` must be settled (or the row left out) before saving."""
    rows = [clean(kind, r) for r in rows]
    seen: dict[str, int] = {}
    ids: dict[str, int] = {}
    out = []
    refs = _refs(known, rows if kind == "people" else [])
    people = {p.email.lower(): p for p in known.people}
    holders = {str(p.employee_id).lower(): p for p in known.people if p.employee_id}
    names = {r["name"].lower() for r in rows if r.get("name")}
    for i, r in enumerate(rows):
        bad: list[dict[str, Any]] = []
        for f, most in _LIMITS.items():
            if len(r.get(f, "")) > (100 if kind == "roles" and f == "name" else most):
                bad.append(_problem(f, f"{_say(f)} is too long.", stops=True))
        have: Any = None
        writes: dict[str, str] = {}
        if kind == "people":
            email = r.get("email", "")
            if not email:
                bad.append(_problem("email", "An email is needed: it is how the person is known.", stops=True))
            else:
                try:
                    validate_email(email, check_deliverability=False)
                except EmailNotValidError:
                    bad.append(_problem("email", f"{email} is not an email address.", stops=True))
            for f in ("first_name", "last_name"):
                if not r.get(f):
                    have_ = people.get(email)
                    if have_ is None:
                        bad.append(_problem(f, f"{_say(f)} is missing.", stops=True))
            if email in seen:
                bad.append(_problem("email", "The same email is on another row.", stops=True))
            elif email:
                seen[email] = i
            eid = r.get("employee_id", "").lower()
            if eid:
                holder = holders.get(eid)
                if holder is not None and holder.email.lower() != email:
                    bad.append(_problem("employee_id", f"The ID {r['employee_id']} is {holder.first_name} {holder.last_name}'s.", stops=True))
                if eid in ids:
                    bad.append(_problem("employee_id", "The same ID is on another row.", stops=True))
                else:
                    ids[eid] = i
            for f, table, what in (("department", known.departments, "department"), ("team", known.teams, "team")):
                if r.get(f) and (p := _new_name(f, r[f], table, what, set())):
                    bad.append(p)
            if r.get("manager"):
                who, why = _person_ref(r["manager"], *refs)
                if who == email and email:
                    bad.append(_problem("manager", "They cannot report to themselves.", stops=True))
                elif why:
                    bad.append(_problem("manager", why + " Left empty if saved as it is."))
            have = people.get(email)
            if have is not None:
                dept = {d.id: d.name for d in known.departments}.get(have.department_id, "")
                team = {t.id: t.name for t in known.teams}.get(have.team_id, "")
                boss = next((p.email for p in known.people if p.id == have.manager_id), "")
                now = {"first_name": have.first_name, "last_name": have.last_name, "employee_id": have.employee_id or "",
                       "title": have.title or "", "department": dept, "team": team}
                writes = {f: r[f] for f in now if r.get(f) and r[f].lower() != str(now[f]).strip().lower()}
                who = _person_ref(r["manager"], *refs)[0] if r.get("manager") else None
                if who and who != boss.lower():
                    writes["manager"] = who
        else:
            what = kind[:-1]
            name = r.get("name", "")
            if not name:
                bad.append(_problem("name", "A name is needed.", stops=True))
            elif name.lower() in seen:
                bad.append(_problem("name", "The same name is on another row.", stops=True))
            else:
                seen[name.lower()] = i
            have = _by_name(known.table(kind)).get(name.lower())
            if kind == "departments" and r.get("parent"):
                if r["parent"].lower() == name.lower():
                    bad.append(_problem("parent", "A department cannot be under itself.", stops=True))
                elif p := _new_name("parent", r["parent"], known.departments, "department", names):
                    bad.append(p)
            if kind == "teams" and r.get("department") and (p := _new_name("department", r["department"], known.departments, "department", set())):
                bad.append(p)
            if r.get("head"):
                _, why = _person_ref(r["head"], *refs)
                if why:
                    bad.append(_problem("head", why.replace(" or in this file", "") + " Left empty if saved as it is."))
            for m in _members(r.get("members", "")):
                _, why = _person_ref(m, *refs)
                if why:
                    bad.append(_problem("members", why.replace(" or in this file", "") + " Left out if saved as it is."))
            if have is not None:
                if r.get("description") and r["description"] != (have.description or ""):
                    writes["description"] = r["description"]
                depts = {d.id: d.name.lower() for d in known.departments}
                if kind == "departments" and r.get("parent") and r["parent"].lower() != depts.get(have.parent_id):
                    writes["parent"] = r["parent"]
                if kind == "teams" and r.get("department") and r["department"].lower() != depts.get(have.department_id):
                    writes["department"] = r["department"]
                held = {p.id: p.email.lower() for p in known.people}.get(getattr(have, "head_person_id", None) or getattr(have, "lead_person_id", None))
                who = _person_ref(r["head"], *refs)[0] if r.get("head") else None
                if who and who != held:
                    writes["head"] = who
                if r.get("members"):
                    writes["members"] = r["members"]
            del what
        out.append({"values": r, "action": "add" if have is None else "change" if writes else "same", "changes": writes, "problems": bad})
    if kind == "departments":
        _loops(out, known, "name", "parent", {d.name.lower(): next((x.name.lower() for x in known.departments if x.id == d.parent_id), None)
                                             for d in known.departments}, lambda s: s.lower(), "These departments would be under each other.")
    if kind == "people":
        at = {p.id: p.email.lower() for p in known.people}
        _loops(out, known, "email", "manager", {p.email.lower(): at.get(p.manager_id) for p in known.people},
               lambda s: _person_ref(s, *refs)[0], "They would end up reporting to each other.")
    return out


def _members(said: str) -> list[str]:
    return [m.strip() for m in re.split(r"[;,|\n]", said or "") if m.strip()]


def _loops(out: list[dict[str, Any]], known: Known, me: str, up: str, above: dict[str, str | None], ref: Any, says: str) -> None:
    for o in out:
        v = o["values"]
        if v.get(me) and v.get(up):
            above[v[me].lower()] = ref(v[up])
    for o in out:
        k = str(o["values"].get(me) or "").lower()
        if not k or not o["values"].get(up) or any(p["field"] == up and p["stops"] for p in o["problems"]):
            continue
        at, seen = above.get(k), set()
        while at and at not in seen:
            if at == k:
                o["problems"].append(_problem(up, says, stops=True))
                break
            seen.add(at)
            at = above.get(at)


async def review(db: AsyncSession, org_id: uuid.UUID, kind: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return check(kind, rows, await Known.load(db, org_id))


class NotReady(ValueError):
    """Rows an admin must settle first; nothing was saved."""

    def __init__(self, rows: list[dict[str, Any]]):
        super().__init__("Some rows need fixing before they can be saved. Nothing was saved.")
        self.rows = rows


async def save(db: AsyncSession, org_id: uuid.UUID, kind: str, rows: list[dict[str, Any]]) -> dict[str, int]:
    """The approved rows, all or none; the caller commits. Checked again here:
    the organisation may have changed since the review was drawn. An empty cell
    never empties what is there."""
    known = await Known.load(db, org_id)
    looked = check(kind, rows, known)
    if any(p["stops"] for o in looked for p in o["problems"]):
        raise NotReady(looked)
    made = {"added": 0, "changed": 0, "same": 0, "departments": 0, "teams": 0}
    depts, teams = _by_name(known.departments), _by_name(known.teams)

    async def dept(name: str | None) -> uuid.UUID | None:
        if not name:
            return None
        if name.lower() not in depts:
            d = Department(org_id=org_id, name=name)
            db.add(d)
            await db.flush()
            depts[name.lower()] = d
            made["departments"] += 1
        return depts[name.lower()].id

    if kind == "people":
        by_email = {p.email.lower(): p for p in known.people}
        in_teams = {(t, p) for t, p in (await db.execute(select(TeamMember.team_id, TeamMember.person_id).where(
            TeamMember.team_id.in_([t.id for t in known.teams])))).all()} if known.teams else set()
        refs = _refs(known, [o["values"] for o in looked])
        for o in looked:
            v = o["values"]
            made[{"add": "added", "change": "changed", "same": "same"}[o["action"]]] += 1
            p = by_email.get(v["email"])
            if p is None:
                p = OrgPerson(org_id=org_id, email=v["email"], first_name=v["first_name"], last_name=v["last_name"], is_active=True)
                db.add(p)
                by_email[v["email"]] = p
            for f in ("first_name", "last_name", "employee_id", "title"):
                if v.get(f):
                    setattr(p, f, v[f])
            if v.get("department"):
                p.department_id = await dept(v["department"])
            await db.flush()
            if v.get("team"):
                t = teams.get(v["team"].lower())
                if t is None:
                    t = Team(org_id=org_id, name=v["team"], department_id=p.department_id)
                    db.add(t)
                    await db.flush()
                    teams[v["team"].lower()] = t
                    made["teams"] += 1
                p.team_id = t.id
                if (t.id, p.id) not in in_teams:
                    in_teams.add((t.id, p.id))
                    db.add(TeamMember(team_id=t.id, person_id=p.id))
        for o in looked:                                  # once everybody is there to report to
            if o["values"].get("manager"):
                who = _person_ref(o["values"]["manager"], *refs)[0]
                if who:
                    by_email[o["values"]["email"]].manager_id = by_email[who].id
        await db.flush()
        return made

    refs = _refs(known, [])
    by_email = {p.email.lower(): p.id for p in known.people}
    have = _by_name(known.table(kind))
    model = {"departments": Department, "teams": Team, "roles": OrgRole, "groups": OrgGroup}[kind]
    for o in looked:
        v = o["values"]
        made[{"add": "added", "change": "changed", "same": "same"}[o["action"]]] += 1
        row = have.get(v["name"].lower())
        if row is None:
            row = model(org_id=org_id, name=v["name"])
            db.add(row)
            have[v["name"].lower()] = row
            if kind == "departments":
                depts[v["name"].lower()] = row
        if v.get("description"):
            row.description = v["description"]
        await db.flush()
    for o in looked:
        v = o["values"]
        row = have[v["name"].lower()]
        if kind == "departments" and v.get("parent"):
            row.parent_id = await dept(v["parent"])
        if kind == "teams" and v.get("department"):
            row.department_id = await dept(v["department"])
        who = by_email.get(_person_ref(v["head"], *refs)[0] or "") if v.get("head") else None
        if who:
            setattr(row, "head_person_id" if kind == "departments" else "lead_person_id", who)
        if v.get("members"):
            there = set((await db.execute(select(OrgGroupMember.person_id).where(OrgGroupMember.group_id == row.id))).scalars())
            for m in _members(v["members"]):
                pid = by_email.get(_person_ref(m, *refs)[0] or "")
                if pid and pid not in there:
                    there.add(pid)
                    db.add(OrgGroupMember(group_id=row.id, person_id=pid))
    await db.flush()
    return made


__all__ = ["CannotRead", "FIELDS", "KINDS", "NotReady", "Sheet", "check", "read", "review", "save"]

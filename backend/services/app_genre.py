"""Which departments an app belongs to, worked out from what the app is.

An HR portal is HR's, an expense tracker is Finance's. This reads the app's
name first and its description second, and answers with the lines of work it
found AND the words that said so, so an admin sees why an app was given to a
department and can overrule it (`services.app_access`).

Fixed words, no model call: the same app always gets the same answer, it costs
nothing, and it can be tested. The rules, in order:

1. The NAME decides when it names a line of work ("HR Portal"). A name with two
   ("Sales Invoice Tracker") belongs to both.
2. An app for the public (a shop, a booking site: customers browse, guests
   book) belongs to no department — closing a shop to the sales department would
   lock its customers out — unless its name says HR, finance, legal or security.
3. The DESCRIPTION decides when two or more different words agree, or when it
   says outright who it is for ("for the finance team").
4. Otherwise nothing is claimed: the app stays open to the organisation.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

LABELS: dict[str, str] = {
    "hr": "Human resources", "finance": "Finance", "sales": "Sales", "marketing": "Marketing",
    "it": "IT", "engineering": "Engineering", "operations": "Operations", "logistics": "Logistics",
    "procurement": "Procurement", "legal": "Legal", "support": "Customer support",
    "facilities": "Facilities", "production": "Production", "quality": "Quality", "security": "Security",
}

#: What an app of each line of work is called or does. Phrases where one word
#: means something else elsewhere: "leave" alone is in "leave a comment".
_APP: dict[str, tuple[str, ...]] = {
    "hr": ("hr", "hrms", "hris", "human resources?", "payroll", "recruit(?:er|ers|ing|ment)?", "hiring", "applicants?",
           "candidates?", "interviews?", "onboarding", "offboarding", "leave (?:requests?|management|tracker|portal|approvals?|balances?|app)",
           "time off", "pto", "attendance", "timesheets?", "performance (?:reviews?|appraisals?)", "appraisals?",
           "job (?:board|portal|openings?|postings?|applications?|vacanc(?:y|ies))", "careers?", "vacanc(?:y|ies)", "ats",
           "employee (?:directory|records?|engagement|portal|handbook|database|management)", "talent", "staffing", "people ops"),
    "finance": ("finance", "financial", "accounting", "accounts (?:payable|receivable)", "invoices?", "invoicing", "expenses?",
                "reimbursements?", "budgets?", "budgeting", "payroll", "ledger", "bookkeeping", "tax(?:es)?", "gst", "billing",
                "treasury", "audits?", "petty cash", "cash ?flow"),
    "sales": ("sales", "crm", "leads?", "deals?", "quotations?", "quotes?", "sales pipeline", "prospects?", "opportunit(?:y|ies)"),
    "marketing": ("marketing", "campaigns?", "newsletters?", "social media", "seo", "brand assets?", "content calendar", "ad spend"),
    "it": ("it (?:help ?desk|support|assets?|tickets?|service|inventory|portal|requests?)", "help ?desk", "asset management", "software licen[cs]es?",
           "device (?:inventory|management)", "sysadmin", "service desk", "itsm"),
    "engineering": ("engineering", "bug tracker", "bugs?", "sprints?", "release notes?", "code reviews?", "incident management", "devops"),
    "operations": ("operations", "ops", "work orders?", "sops?", "standard operating", "shift (?:planning|roster|schedul(?:e|ing))"),
    "logistics": ("logistics", "shipments?", "shipping", "fleet", "dispatch", "warehouses?", "warehousing", "freight", "deliver(?:y|ies) (?:tracking|tracker|routes?)",
                  "supply chain", "consignments?"),
    "procurement": ("procurement", "purchase (?:orders?|requests?|requisitions?)", "purchasing", "vendors?", "suppliers?", "tenders?", "rfqs?", "sourcing"),
    "legal": ("legal", "contracts?", "compliance", "litigation", "ndas?", "case management", "policy register"),
    "support": ("customer (?:support|service|care)", "support (?:desk|tickets?|portal)", "help ?desk", "complaints?", "call cent(?:er|re)"),
    "facilities": ("facilit(?:y|ies)", "meeting rooms?", "room booking", "visitor (?:log|management|register)", "building maintenance", "office maintenance", "housekeeping"),
    "production": ("manufacturing", "production (?:line|planning|floor|schedule|orders?)", "shop ?floor", "machine downtime", "bill of materials"),
    "quality": ("quality (?:control|assurance|checks?|inspections?)", "qa", "qc", "defects?", "non-?conformance", "ncr"),
    "security": ("security (?:guards?|incidents?|operations)", "access badges?", "gate pass(?:es)?", "infosec"),
}

#: What a department doing each line of work is called.
_DEPARTMENT: dict[str, tuple[str, ...]] = {
    "hr": ("hr", "human resources?", "human capital", "people", "people (?:ops|operations|team|and culture|& culture)", "talent(?: acquisition)?",
           "recruit(?:ing|ment)", "hiring", "personnel", "payroll", "learning (?:and|&) development", "staffing"),
    "finance": ("finance", "financial(?: \\w+)?", "accounts?", "accounting", "accounts (?:payable|receivable)", "treasury", "payroll", "billing", "audit", "tax", "fp&a"),
    "sales": ("sales", "business development", "bd", "bizdev", "revenue", "account management"),
    "marketing": ("marketing", "growth", "brand(?:ing)?", "communications?", "pr", "digital marketing", "content"),
    "it": ("it", "i\\.t\\.?", "information technology", "information systems", "infrastructure", "help ?desk", "service desk", "it (?:support|services|operations)", "systems"),
    "engineering": ("engineering", "development", "software(?: \\w+)?", "tech(?:nology)?", "r&d", "research (?:and|&) development", "devops", "product engineering"),
    "operations": ("operations", "ops", "business operations"),
    "logistics": ("logistics", "supply chain", "shipping", "warehouse", "warehousing", "transport(?:ation)?", "fleet", "dispatch", "distribution"),
    "procurement": ("procurement", "purchasing", "purchase", "sourcing", "vendor management", "supply chain"),
    "legal": ("legal", "compliance", "legal (?:and|&) compliance", "corporate affairs", "secretarial"),
    "support": ("support", "customer (?:support|service|care|success|experience)", "client services", "service", "call cent(?:er|re)"),
    "facilities": ("facilit(?:y|ies)(?: management)?", "administration", "admin", "office management", "maintenance", "housekeeping"),
    "production": ("production", "manufacturing", "plant", "shop ?floor", "assembly"),
    "quality": ("quality(?: \\w+)?", "qa", "qc", "qa/qc", "testing"),
    "security": ("security", "information security", "infosec", "cyber ?security"),
}

#: Never opened on a guess.
SENSITIVE = frozenset({"hr", "finance", "legal", "security"})

#: The public: people outside the organisation who use an app themselves.
_PUBLIC = (r"(?:customers?|guests?|patients?|pet owners?|shoppers?|buyers?|visitors?|students?|parents?|travell?ers?|diners?|"
           r"tenants?|residents?|subscribers?|the public|members (?:pay|book|subscribe))")
_PUBLIC_DOES = (r"(?:browses?|books?|buys?|orders?|reserves?|registers?|signs? ?up|subscribes?|pays?|places?|checks? ?out|shops?|"
                r"track their|see their|manage their)")
_PUBLIC_APP = re.compile(r"\b(?:e-?commerce|online (?:store|shop)|store ?front|web ?shop|marketplace|booking (?:site|website)|"
                         r"public (?:site|website)|landing page)\b", re.I)
_PUBLIC_ACTS = re.compile(rf"\b{_PUBLIC}\b[^.\n]{{0,40}}?\b{_PUBLIC_DOES}\b|\bmembers (?:pay|book|subscribe)\b", re.I)
#: What staff call a tool of their own.
_STAFF_NAME = re.compile(r"\b(?:dashboard|tracker|crm|admin|console|internal|management|manager|back ?office|pipeline|reports?|desk)\b", re.I)
_PUBLIC_NAME = re.compile(r"\b(?:shop|store|bakery|restaurant|caf[eé]|hotel|salon|yoga|gym|boutique)\b", re.I)


def _compile(words: Iterable[str]) -> list[re.Pattern[str]]:
    return [re.compile(rf"(?<![\w&]){w}(?![\w&])", re.I) for w in words]


_APP_RE = {k: _compile(v) for k, v in _APP.items()}
_DEPT_RE = {k: [re.compile(rf"^{w}$", re.I) for w in v] for k, v in _DEPARTMENT.items()}


@dataclass(frozen=True)
class Genre:
    #: The lines of work, strongest first; empty when none is claimed.
    kinds: tuple[str, ...] = ()
    #: The words that said so.
    because: tuple[str, ...] = ()
    #: For people outside the organisation (a shop, a booking site).
    public: bool = False
    #: "name" | "description" | "" — what decided.
    source: str = ""

    @property
    def label(self) -> str:
        return " and ".join(LABELS[k] for k in self.kinds)


def _found(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kind, patterns in _APP_RE.items():
        said: list[str] = []
        for p in patterns:
            m = p.search(text)
            if m and m.group(0).lower() not in said:
                said.append(m.group(0).lower())
        # "sales" and "sales pipeline" are one thing said once.
        said = [w for w in said if not any(w != o and re.search(rf"\b{re.escape(w)}\b", o) for o in said)]
        if said:
            out[kind] = said
    # "IT helpdesk" is IT's: a line of work whose every word sits inside a
    # longer phrase of another ("helpdesk") was not named in its own right.
    every = [(k, w) for k, ws in out.items() for w in ws]
    return {k: ws for k, ws in out.items()
            if not all(any(o != k and len(p) > len(w) and re.search(rf"\b{re.escape(w)}\b", p) for o, p in every) for w in ws)}


#: "for the finance team", "used by the HR department".
_FOR_TEAM = re.compile(r"\b(?:for|by|within|inside)\s+(?:the|our|a|an)?\s*([\w&/ ]{2,40}?)\s+(?:team|department|dept|staff|division)\b", re.I)


def _words(name: str) -> str:
    """A name as words: "HRPortal", "leave_tracker" and "Expense-Desk" too."""
    s = re.sub(r"[_\-/]+", " ", name or "")
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def classify(name: str, description: str = "") -> Genre:
    title, text = _words(name), re.sub(r"\s+", " ", description or "").strip()
    # "IT" is a department only in capitals; "it" is a word.
    named = _found(title)
    if re.search(r"(?<!\w)IT(?!\w)", title):
        named.setdefault("it", ["IT"])
    acts = _PUBLIC_ACTS.search(text) or _PUBLIC_APP.search(f"{title}. {text}")
    if named:
        kinds = tuple(sorted(named, key=lambda k: -len(named[k])))
        # A shop's own orders are not the sales department's. An app of a
        # sensitive line of work stays that department's whatever its
        # description says: an admin can open it, a guess must not.
        if acts and not SENSITIVE & set(named) and not _STAFF_NAME.search(title):
            return Genre(public=True, because=(acts.group(0).lower(),), source="description")
        return Genre(kinds=kinds, because=tuple(dict.fromkeys(w for k in kinds for w in named[k])), source="name")
    outright: dict[str, list[str]] = {}
    for m in _FOR_TEAM.finditer(text):
        for kind in department_kinds(m.group(1)):
            outright.setdefault(kind, []).append(m.group(0).strip().lower())
    if outright and not acts:
        return Genre(kinds=tuple(outright), because=tuple(dict.fromkeys(w for v in outright.values() for w in v)), source="description")
    if acts or _PUBLIC_NAME.search(title):
        why = acts.group(0) if acts else _PUBLIC_NAME.search(title).group(0)  # type: ignore[union-attr]
        return Genre(public=True, because=(why.lower(),), source="description" if acts else "name")
    said = {k: v for k, v in _found(text).items() if len(v) >= 2}
    if said:
        top = max(len(v) for v in said.values())
        kinds = tuple(k for k, v in said.items() if len(v) == top)
        return Genre(kinds=kinds, because=tuple(dict.fromkeys(w for k in kinds for w in said[k])), source="description")
    return Genre()


def department_kinds(name: str) -> tuple[str, ...]:
    """The lines of work a department of this name does ("People Ops" → hr)."""
    s = re.sub(r"\s+", " ", re.sub(r"\b(?:the|department|dept\.?|team|division|unit|group)\b", " ", name or "", flags=re.I)).strip(" .-")
    if not s:
        return ()
    if s == "it" and name.strip() == "it":            # the word, not the department
        return ()
    whole = tuple(k for k, ps in _DEPT_RE.items() if any(p.match(s) for p in ps))
    if whole:
        return whole
    # "HR & Payroll", "Finance and Accounts", "Sales/Marketing": each side.
    parts = [p.strip() for p in re.split(r"\s*(?:&|/|,|\+|\band\b|-)\s*", s) if p.strip()]
    # "HR India", "Finance APAC": a place after the work.
    heads = parts if len(parts) > 1 else [s.rsplit(" ", 1)[0]] if " " in s else []
    return tuple(dict.fromkeys(k for h in heads for k, ps in _DEPT_RE.items() if any(p.match(h) for p in ps)))


def departments_for(genre: Genre, app_name: str, departments: Iterable[Any]) -> list[Any]:
    """The organisation's departments the app belongs to: those doing its line
    of work, and any the app's own name names ("Logistics Board" → Logistics)."""
    title = _words(app_name)
    out = []
    for d in departments:
        dname = str(d.name or "").strip()
        said = bool(dname) and len(dname) > 2 and re.search(rf"(?<!\w){re.escape(dname)}(?!\w)", title, re.I)
        if said or (set(department_kinds(dname)) & set(genre.kinds)):
            out.append(d)
    return out


# ── An app's own words ─────────────────────────────────────────────────────

_CACHE: dict[str, tuple[float, str, str]] = {}


def _designed(output_dir: str | None) -> tuple[str, str]:
    """The name and description in the app's Blueprint, re-read when it changes."""
    if not output_dir:
        return "", ""
    path = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        at = path.stat().st_mtime
        hit = _CACHE.get(str(path))
        if hit and hit[0] == at:
            return hit[1], hit[2]
        app = (json.loads(path.read_text("utf-8")) or {}).get("application") or {}
        got = (at, str(app.get("name") or ""), str(app.get("description") or "")[:4000])
    except (OSError, ValueError, AttributeError):
        return "", ""
    if len(_CACHE) > 5000:
        _CACHE.clear()
    _CACHE[str(path)] = got
    return got[1], got[2]


def of_project(project: Any) -> Genre:
    """The project's genre: its own name and description, and its design's
    description where the project was given none."""
    text = str(getattr(project, "description", "") or "").strip()
    if not text:
        text = _designed(getattr(project, "output_dir", None))[1]
    return classify(str(getattr(project, "name", "") or ""), text)


__all__ = ["Genre", "LABELS", "classify", "department_kinds", "departments_for", "of_project"]

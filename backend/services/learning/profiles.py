"""What kind of app this is: type, domain, users, traits (plan §5.5, §12).

Read from the Blueprint by rules: the application's description, the domain
reference, the product's objectives and capabilities, the requirements, the
roles and personas, and the parts it has (payments, a phone app, languages…).
Values come from the taxonomy (`learning_taxonomy`), each with synonyms; the
seed below is general vocabulary, not any one organisation's. A domain the
taxonomy does not know is proposed for the super admin to approve.

The person confirms or corrects the profile at the gate. A correction is kept:
later readings of the Blueprint do not overwrite it.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from services.learning import events

DIMS = 64
LOW = 0.5

#: kind -> value -> (label, synonyms). Word stems; matched on word starts.
SEED: dict[str, dict[str, tuple[str, list[str]]]] = {
    "type": {
        "case_management": ("Case and request handling", ["case", "claim", "ticket", "request", "complaint",
                                                          "incident", "dispute", "appeal"]),
        "booking": ("Bookings and appointments", ["booking", "appointment", "reservation", "slot", "schedul"]),
        "marketplace": ("Marketplace", ["marketplace", "buyer", "seller", "vendor", "listing", "two-sided"]),
        "ecommerce": ("Online shop", ["shop", "store", "cart", "checkout", "catalog", "catalogue", "order"]),
        "crm": ("Customer relationships", ["crm", "lead", "contact", "deal", "pipeline", "prospect"]),
        "recruitment": ("Hiring and applications", ["recruit", "hiring", "candidate", "job", "vacanc",
                                                    "applicant", "talent"]),
        "portal": ("Portal for outside users", ["portal", "self-service", "self service"]),
        "back_office": ("Internal operations tool", ["back-office", "back office", "internal", "operations",
                                                     "admin panel"]),
        "content": ("Publishing and content", ["blog", "article", "publish", "content", "newsletter"]),
        "community": ("Community and membership", ["community", "membership", "forum", "club", "social network"]),
        "learning_platform": ("Courses and learning", ["course", "lesson", "student", "learner", "training",
                                                       "curriculum"]),
        "tracker": ("Tracking and inventory", ["inventory", "asset", "stock", "track", "fleet", "warehouse"]),
        "finance_tool": ("Money and accounts", ["invoice", "expense", "budget", "billing", "ledger", "payroll"]),
        "analytics": ("Reports and dashboards", ["dashboard", "report", "analytic", "kpi", "metric"]),
    },
    "domain": {
        "healthcare": ("Healthcare", ["health", "clinic", "patient", "hospital", "medical", "nurse", "physician",
                                      "pharma", "care home", "dental"]),
        "logistics": ("Logistics and transport", ["logistic", "freight", "shipping", "cargo", "delivery",
                                                  "transport", "courier", "supply chain"]),
        "finance": ("Finance and banking", ["bank", "finance", "fintech", "loan", "credit", "investment",
                                            "accounting"]),
        "insurance": ("Insurance", ["insur", "policyholder", "underwrit", "premium"]),
        "retail": ("Retail", ["retail", "shop", "merchant", "store"]),
        "hospitality": ("Hospitality", ["hotel", "hospitality", "guest", "restaurant", "resort"]),
        "travel": ("Travel", ["travel", "tour", "flight", "trip", "itinerar"]),
        "education": ("Education", ["school", "education", "university", "student", "teacher", "academ"]),
        "real_estate": ("Property", ["property", "real estate", "tenant", "landlord", "lease", "rental"]),
        "legal": ("Legal", ["legal", "law firm", "lawyer", "contract", "litigation", "compliance"]),
        "government": ("Public sector", ["government", "municipal", "council", "citizen", "public sector"]),
        "manufacturing": ("Manufacturing", ["manufactur", "factory", "production line", "assembly line"]),
        "construction": ("Construction", ["construction", "site", "contractor", "building project"]),
        "energy": ("Energy and utilities", ["energy", "utility", "solar", "power", "meter"]),
        "agriculture": ("Agriculture", ["farm", "agricultur", "crop", "livestock"]),
        "nonprofit": ("Non-profit", ["charity", "nonprofit", "non-profit", "donor", "volunteer", "ngo"]),
        "human_resources": ("People and HR", ["hr ", "human resource", "employee", "workforce", "leave",
                                              "onboarding", "staffing"]),
        "professional_services": ("Professional services", ["consult", "agency", "client project", "timesheet"]),
        "fitness": ("Fitness and wellbeing", ["fitness", "gym", "workout", "wellness", "wellbeing", "trainer"]),
        "food": ("Food and drink", ["food", "menu", "recipe", "kitchen", "beverage", "catering"]),
        "media": ("Media", ["media", "video", "podcast", "magazine", "broadcast"]),
    },
    "users": {
        "staff": ("Staff", ["staff", "employee", "handler", "agent", "officer", "operator", "clerk", "worker"]),
        "managers": ("Managers", ["manager", "supervisor", "lead", "approver", "director", "head of"]),
        "admins": ("Administrators", ["admin", "administrator", "owner"]),
        "customers": ("Customers", ["customer", "client", "buyer", "guest", "shopper", "claimant"]),
        "public": ("The public", ["public", "visitor", "anonymous", "citizen"]),
        "partners": ("Partners and suppliers", ["partner", "supplier", "vendor", "agency", "contractor", "carrier"]),
        "members": ("Members", ["member", "subscriber"]),
        "learners": ("Learners", ["student", "learner", "trainee", "pupil"]),
        "patients": ("Patients", ["patient"]),
        "job_seekers": ("Job seekers", ["candidate", "applicant", "job seeker"]),
    },
    "traits": {
        "payments": ("Takes payments", []),
        "phone_app": ("Has a phone app", []),
        "languages": ("More than one language", []),
        "public_pages": ("Pages anyone can open", []),
        "approvals": ("Approvals", []),
        "integrations": ("Connects to other systems", []),
        "schedules": ("Runs on a schedule", []),
        "several_portals": ("Several kinds of user, each with their own pages", []),
    },
}


def _words(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return " ".join(_words(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_words(v) for v in value)
    return str(value)


def texts(doc: Mapping[str, Any]) -> dict[str, str]:
    """The Blueprint's own words, by where they come from."""
    app = doc.get("application") or {}
    ref = doc.get("domainReference") or {}
    product = doc.get("product") or {}
    reqs = doc.get("requirements") or []
    if isinstance(reqs, Mapping):
        reqs = reqs.get("items") or reqs.get("list") or list(reqs.values())
    req_text = " ".join(_words((r or {}).get("description") if isinstance(r, Mapping) else r) for r in list(reqs)[:80])
    roles = doc.get("roles") or []
    return {
        "domain": f"{ref.get('domain') or ''} {ref.get('subdomain') or ''}",
        "about": f"{app.get('description') or ''} {_words(product.get('objectives'))} {ref.get('summary') or ''}",
        "capabilities": _words([(c or {}).get("description") for c in (product.get("capabilities") or [])
                                if isinstance(c, Mapping)]),
        "requirements": req_text,
        "people": " ".join(f"{_words((r or {}).get('name'))} {_words((r or {}).get('description'))}"
                           for r in roles if isinstance(r, Mapping))
                  + " " + _words([(p or {}).get("description") for p in (product.get("personas") or [])
                                  if isinstance(p, Mapping)]),
    }


def _hits(text: str, synonyms: Iterable[str]) -> int:
    text = f" {text.lower()} "
    return sum(len(re.findall(r"(?<![a-z])" + re.escape(s.lower()), text)) for s in synonyms if s)


_WEIGHT = {"type": {"about": 3, "capabilities": 2, "requirements": 1, "domain": 1},
           "domain": {"domain": 4, "about": 2, "capabilities": 1, "requirements": 1, "people": 1},
           "users": {"people": 3, "requirements": 1, "about": 1}}


def _rank(kind: str, vocab: Mapping[str, tuple[str, list[str]]], parts: Mapping[str, str],
          most: int) -> list[dict[str, Any]]:
    scores = {}
    for value, (_label, syns) in vocab.items():
        s = sum(w * _hits(parts.get(where, ""), syns) for where, w in _WEIGHT[kind].items())
        if s:
            scores[value] = s
    if not scores:
        return []
    top = max(scores.values())
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    out = []
    for value, s in ranked[:most]:
        if s < top * 0.5:
            break
        out.append({"value": value, "confidence": round(min(0.95, 0.35 + 0.1 * s) * (s / top), 2)})
    return out


def _traits(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    product = doc.get("product") or {}
    pages = doc.get("pages") or []
    roles = doc.get("roles") or []
    workflows = doc.get("workflows") or []
    found = []

    def has(v: Any) -> bool:
        return bool(v) and (not isinstance(v, Mapping) or any(bool(x) for x in v.values()))

    if has(doc.get("payments")):
        found.append("payments")
    mobile = doc.get("mobile") or {}
    if isinstance(mobile, Mapping) and (mobile.get("enabled") or mobile.get("screens") or mobile.get("native")):
        found.append("phone_app")
    if len([l for l in (product.get("languages") or []) if l]) >= 1:
        found.append("languages")
    if any(isinstance(p, Mapping) and (p.get("public") or str(p.get("access") or "").lower() in ("public", "anyone")
                                       or "public" in [str(r).lower() for r in (p.get("roles") or [])])
           for p in pages):
        found.append("public_pages")
    if has(doc.get("approvals")) or any("approv" in _words(w).lower() for w in workflows[:40]):
        found.append("approvals")
    if has(doc.get("integrations")):
        found.append("integrations")
    if any(isinstance(w, Mapping) and str((w.get("trigger") or {}).get("kind") or (w.get("trigger") or {}).get("type")
                                          or "") in ("schedule", "cron")
           for w in workflows):
        found.append("schedules")
    if len([r for r in roles if isinstance(r, Mapping)]) >= 4:
        found.append("several_portals")
    return [{"value": t, "confidence": 0.9} for t in found]


_REGIONS = {"middle_east": ["uae", "saudi", "gulf", "qatar", "dubai", "riyadh", "middle east", "gcc", "kuwait",
                            "bahrain", "oman"],
            "europe": ["europe", "uk ", "united kingdom", "germany", "france", "eu "],
            "north_america": ["united states", "usa", "canada", "us-based"],
            "asia": ["india", "singapore", "asia", "japan", "china"],
            "africa": ["africa", "nigeria", "kenya", "egypt"]}


def _region(parts: Mapping[str, str]) -> str | None:
    text = " ".join(parts.values())
    best = max(((r, _hits(text, w)) for r, w in _REGIONS.items()), key=lambda kv: kv[1])
    return best[0] if best[1] else None


def embed(text: str) -> list[float]:
    """64 numbers from the words: enough to say which apps read alike."""
    vec = [0.0] * DIMS
    for w in re.findall(r"[a-z]{4,}", text.lower()):
        h = int(hashlib.md5(w.encode()).hexdigest()[:8], 16)
        vec[h % DIMS] += 1.0 if (h >> 8) & 1 else -1.0
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / n, 4) for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def derive(doc: Mapping[str, Any], vocab: Mapping[str, Mapping[str, tuple[str, list[str]]]] | None = None
           ) -> dict[str, Any]:
    vocab = vocab or SEED
    parts = texts(doc)
    return {
        "type": _rank("type", vocab["type"], parts, 2),
        "domain": _rank("domain", vocab["domain"], parts, 2),
        "users": _rank("users", vocab["users"], parts, 5),
        "traits": _traits(doc),
        "region": _region(parts),
        "embedding": embed(" ".join(parts.values())),
        "domain_said": (doc.get("domainReference") or {}).get("domain") or "",
    }


def for_context(facets: Mapping[str, Any], *, confirmed: bool = False) -> dict[str, Any]:
    """The profile as `knowledge.applies` reads it: plain value lists, plus the cells."""
    def values(k: str) -> list[str]:
        return [f["value"] for f in facets.get(k) or [] if isinstance(f, Mapping) and f.get("value")]

    types, domains = values("type"), values("domain")
    top = [f.get("confidence") or 0 for k in ("type", "domain") for f in (facets.get(k) or [])[:1]]
    confidence = 1.0 if confirmed else (round(min(top), 2) if len(top) == 2 else 0.0)
    return {"type": types, "domain": domains, "type_domain": [f"{t}×{d}" for t in types for d in domains],
            "users": values("users"), "traits": values("traits"), "region": facets.get("region"),
            "confidence": confidence, "low_confidence": confidence < LOW, "confirmed": confirmed}


def said(profile: Mapping[str, Any], vocab: Mapping[str, Mapping[str, tuple[str, list[str]]]] | None = None) -> str:
    """"A case and request handling app for logistics and transport, used by staff and managers"."""
    vocab = vocab or SEED

    def label(kind: str, v: str) -> str:
        return (vocab.get(kind, {}).get(v) or (v.replace("_", " "),))[0]

    t = " and ".join(label("type", v) for v in profile.get("type") or []) or "An app"
    d = " and ".join(label("domain", v) for v in profile.get("domain") or [])
    u = ", ".join(label("users", v).lower() for v in (profile.get("users") or [])[:4])
    return f"{t}{' for ' + d.lower() if d else ''}{', used by ' + u if u else ''}"


# ── the taxonomy ──────────────────────────────────────────────────────────


async def vocabulary(db) -> dict[str, dict[str, tuple[str, list[str]]]]:
    """Approved values, the seed written on first use."""
    from sqlalchemy import select

    from models.learning import LearningTaxonomy

    rows = (await db.execute(select(LearningTaxonomy))).scalars().all()
    if not rows:
        for kind, values in SEED.items():
            for value, (label, syns) in values.items():
                db.add(LearningTaxonomy(kind=kind, value=value, label=label, synonyms=syns, status="approved"))
        await db.flush()
        rows = (await db.execute(select(LearningTaxonomy))).scalars().all()
    out: dict[str, dict[str, tuple[str, list[str]]]] = {k: {} for k in SEED}
    for r in rows:
        if r.status == "approved":
            out.setdefault(r.kind, {})[r.value] = (r.label, list(r.synonyms or []) or [r.value.replace("_", " ")])
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:40]


async def propose(db, kind: str, said_: str) -> str | None:
    """A word the taxonomy lacks, put to the super admin. Never one that names anyone."""
    from models.learning import LearningTaxonomy
    from services.learning.hard_rules import names_in
    from services.learning.overlays import known_names

    words = re.sub(r"\(.*?\)", "", said_ or "").strip()
    if not words or len(words) > 60 or names_in(words, await known_names(db)):
        return None
    value = _slug(words.split("&")[0].split(" and ")[0])
    if not value:
        return None
    row = await db.get(LearningTaxonomy, (kind, value))
    if row is None:
        db.add(LearningTaxonomy(kind=kind, value=value, label=words[:120], synonyms=[words.lower()[:60]],
                                status="proposed", proposed_from=1))
    elif row.status == "proposed":
        row.proposed_from = int(row.proposed_from or 0) + 1
    await db.flush()
    return value


# ── one app's profile ──────────────────────────────────────────────────────


def _doc(output_dir: str | Path) -> tuple[dict[str, Any] | None, float]:
    import json

    path = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")), path.stat().st_mtime
    except (OSError, ValueError):
        return None, 0.0


async def refresh(db, project: Any, output_dir: str | Path, *, known_mtime: float | None = None
                  ) -> dict[str, Any] | None:
    """Read the app's profile from its Blueprint when the Blueprint changed. Returns the context form."""
    from models.learning import LearningAppProfile

    pid = getattr(project, "id", None)
    row = await db.get(LearningAppProfile, pid) if pid else None
    doc, mtime = _doc(output_dir)
    if doc is None:
        return for_context(_facets(row), confirmed=bool(row and row.confirmed_by_person)) if row else None
    if row is not None and known_mtime is not None and abs(mtime - known_mtime) < 1e-6:
        return {**for_context(_facets(row), confirmed=row.confirmed_by_person), "_mtime": mtime}
    vocab = await vocabulary(db)
    facets = derive(doc, vocab)
    if not facets["domain"] and facets["domain_said"]:
        await propose(db, "domain", facets["domain_said"])
    if row is None:
        row = LearningAppProfile(project_id=pid, org_id=getattr(project, "org_id", None),
                                 app=Path(output_dir).name)
        db.add(row)
    if not row.confirmed_by_person:
        row.type, row.domain, row.users = facets["type"], facets["domain"], facets["users"]
    row.traits, row.region, row.embedding = facets["traits"], facets["region"], facets["embedding"]
    await db.flush()
    events.record("profile.derived", output_dir=output_dir, project_id=pid, org_id=getattr(project, "org_id", None),
                  outcome="ok", payload={k: [f["value"] for f in facets[k]] for k in ("type", "domain", "users")})
    return {**for_context(_facets(row), confirmed=row.confirmed_by_person), "_mtime": mtime}


def _facets(row: Any) -> dict[str, Any]:
    return {"type": row.type or [], "domain": row.domain or [], "users": row.users or [],
            "traits": row.traits or [], "region": row.region}


async def correct(db, project: Any, output_dir: str | Path | None, change: Mapping[str, list[str]], *,
                  by: Any = None) -> dict[str, Any]:
    """The person's own words for what the app is. Kept over every later reading."""
    from models.learning import LearningAppProfile

    vocab = await vocabulary(db)
    pid = getattr(project, "id", None)
    row = await db.get(LearningAppProfile, pid)
    if row is None:
        row = LearningAppProfile(project_id=pid, org_id=getattr(project, "org_id", None),
                                 app=Path(output_dir).name if output_dir else None)
        db.add(row)
    before = for_context(_facets(row))
    for kind in ("type", "domain", "users", "traits"):
        if kind in change:
            known = vocab.get(kind, {})
            values = []
            for v in change[kind] or []:
                v = _slug(str(v))
                if v and (v in known or await propose(db, kind, str(v).replace("_", " ")) == v):
                    values.append(v)
            setattr(row, kind, [{"value": v, "confidence": 1.0} for v in values])
    row.confirmed_by_person = True
    await db.flush()
    after = for_context(_facets(row), confirmed=True)
    events.record("profile.corrected", output_dir=output_dir, project_id=pid, org_id=getattr(project, "org_id", None),
                  person_id=by, outcome="corrected",
                  payload={"before": {k: before[k] for k in ("type", "domain", "users", "traits")},
                           "after": {k: after[k] for k in ("type", "domain", "users", "traits")}})
    if output_dir:
        from services.learning import knowledge

        ctx = knowledge.context(output_dir)
        org = getattr(project, "org_id", None)
        knowledge._write(Path(output_dir) / knowledge.CONTEXT, {
            "org_id": str(org) if org else None, "project_id": str(pid) if pid else None,
            **ctx, "profile": after})
    return after


async def similar(db, project_id: Any, *, k: int = 5) -> list[dict[str, Any]]:
    """Apps that read alike, the same type and domain first."""
    from sqlalchemy import select

    from models.learning import LearningAppProfile

    me = await db.get(LearningAppProfile, project_id)
    if me is None:
        return []
    mine = for_context(_facets(me))
    out = []
    for r in (await db.execute(select(LearningAppProfile).where(LearningAppProfile.project_id != project_id))).scalars():
        theirs = for_context(_facets(r))
        same = len(set(mine["type_domain"]) & set(theirs["type_domain"]))
        out.append({"project_id": str(r.project_id), "app": r.app, "same_cell": bool(same),
                    "score": round(same + cosine(me.embedding or [], r.embedding or []), 3)})
    return sorted(out, key=lambda x: -x["score"])[:k]

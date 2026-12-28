"""What the organisation's apps keep, read from their Blueprints (spec §5).

Forge designed every app, so the meaning of its data is already written down:
each record type's description, each field's examples, allowed values, kind
(money, date, a choice) and sensitivity, and how record types refer to each
other. The catalogue is that, for every app in the organisation, in the words
Data Studio shows and the AI reads. Nothing here is guessed from data.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

#: Field types as Blueprints write them → what Studio calls them.
_KINDS: dict[str, str] = {
    "money": "money", "currency": "money",
    "number": "number", "integer": "number", "int": "number", "decimal": "number",
    "float": "number", "numeric": "number", "percent": "number", "rating": "number",
    "date": "date", "datetime": "time", "timestamp": "time", "time": "time",
    "boolean": "flag", "bool": "flag",
    "enum": "choice",
    "uuid": "id", "id": "id",
    "string": "text", "text": "text", "email": "text", "phone": "text", "url": "text",
    "image": "file", "file": "file", "document": "file",
    "country": "place", "countrycode": "place", "country_code": "place",
}
#: Types Studio never copies or offers: they hold nothing a person reads.
_PLACE_NAMES = {"country", "countrycode", "countryname", "nation", "billingcountry", "shippingcountry"}
_SKIP = {"vector", "embedding", "json", "jsonb", "object", "array", "location", "geo", "geopoint"}


def to_snake(name: str) -> str:
    """The app's column convention (`projection.to_snake`): fullName → full_name."""
    s = re.sub(r"(?<!^)(?=[A-Z])", "_", (name or "").strip())
    return re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower()


def words(name: str) -> str:
    """A field name as a person reads it: approvedPayoutAmount → Approved payout amount."""
    w = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", (name or "").strip()).replace("_", " ").strip().lower()
    w = re.sub(r"\bid$", "", w).strip() or w
    return w[:1].upper() + w[1:]


@dataclass
class Field:
    name: str           # the Blueprint's name, used in report objects
    column: str         # the column in the app's table
    label: str          # as a person reads it
    kind: str           # money | number | date | time | flag | choice | id | link | text | file
    sensitive: bool = False
    choices: list[str] = field(default_factory=list)
    links_to: str = ""  # record type key this field points at (kind "link")
    description: str = ""
    required: bool = False
    #: A field that is not a column but a confirmed link to the same thing in another app (spec §3.3): `via_mine` is the
    #: field of this record, `via_theirs` the field of `links_to`, that hold the same value. Never copied, never written.
    virtual: bool = False
    via_mine: str = ""
    via_theirs: str = ""


@dataclass
class RecordType:
    key: str            # "<app short id>.<table>" — unique across the organisation
    app: str            # app short id
    app_name: str
    entity_id: str
    name: str
    table: str
    description: str
    label_field: str
    fields: list[Field]
    #: A source table read in place: {"kind", "cfg", "table"}. Never sent to a page.
    live: dict[str, Any] | None = None
    #: A combined record (plan 2026-12-23 part A): the parts it reads as one, `combined.clean`'s "parts".
    union: list[dict[str, Any]] | None = None

    @property
    def label(self) -> str:
        """The record type as a person reads it: ClaimTimelineEvent → Claim timeline event."""
        return words(self.name)

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)


@dataclass
class Link:
    """One record type refers to another: `field` on `source` holds `target`'s id."""
    source: str
    field: str
    target: str


@dataclass
class App:
    short_id: str
    name: str
    output_dir: str
    records: list[RecordType]
    kind: str = "app"          # "app" (a Forge app) | "source" (an outside source's datasets)


@dataclass
class Catalogue:
    apps: list[App]
    links: list[Link]
    #: The organisation's agreed terms (spec §5.4), by lower-case name:
    #: `{"name", "definition", "record", "where": [...], "measure": {...} | None}`.
    terms: dict[str, dict[str, Any]] = field(default_factory=dict)

    def records(self) -> list[RecordType]:
        return [r for a in self.apps for r in a.records]

    def record(self, key: str) -> RecordType | None:
        return next((r for r in self.records() if r.key == key), None)

    def add_matches(self, matches: list[dict[str, Any]]) -> int:
        """Apply the organisation's confirmed cross-app links: each puts a field on both records that reads the other
        record's label through the value they share. Returns how many were applied; one that no longer fits (a record or
        field gone, a field that is sensitive, both in one app) is left out and the rest still apply."""
        done = 0
        for m in matches or []:
            ra, rb = self.record(str((m.get("a") or {}).get("record"))), self.record(str((m.get("b") or {}).get("record")))
            if ra is None or rb is None or ra.app == rb.app:
                continue
            fa, fb = ra.field(str((m.get("a") or {}).get("field"))), rb.field(str((m.get("b") or {}).get("field")))
            if fa is None or fb is None or fa.sensitive or fb.sensitive or fa.virtual or fb.virtual:
                continue
            name = "match_" + str(m.get("id") or "")[:8]
            for here, there, mine, theirs in ((ra, rb, fa, fb), (rb, ra, fb, fa)):
                if here.field(name) is None:
                    here.fields.append(Field(
                        name=name, column="", label=f"{there.label} ({there.app_name})", kind="link", links_to=there.key,
                        description=f"The same one in {there.app_name}, matched on {mine.label.lower()}.",
                        virtual=True, via_mine=mine.name, via_theirs=theirs.name))
                    self.links.append(Link(source=here.key, field=name, target=there.key))
            done += 1
        return done

    def as_dict(self) -> dict[str, Any]:
        out = {"apps": [asdict(a) for a in self.apps], "links": [asdict(l) for l in self.links]}
        for a in out["apps"]:
            for r in a["records"]:
                r.pop("live", None)          # connection details never leave the server
        return out


def _kind(f: dict, linked: bool) -> str | None:
    t = str(f.get("type") or "string").lower()
    if t in _SKIP:
        return None
    if linked:
        return "link"
    if f.get("enumValues") or f.get("options"):
        return "choice"
    got = _KINDS.get(t, "text")
    # a text field called "country" holds places (the map draws it); a Blueprint may also say so with the type
    if got == "text" and re.sub(r"[^a-z]", "", str(f.get("name") or "").lower()) in _PLACE_NAMES:
        return "place"
    return got


def from_blueprint(short_id: str, app_name: str, output_dir: str, doc: dict) -> tuple[App, list[Link]]:
    """One app's record types and the links between them."""
    data = doc.get("data") or {}
    entities = [e for e in data.get("entities") or []
                if isinstance(e, dict) and e.get("status") != "DEPRECATED" and e.get("name")]
    by_id = {str(e.get("id")): e for e in entities}
    table_of = {str(e.get("id")): str(e.get("table") or to_snake(str(e["name"]))) for e in entities}
    key_of = {eid: f"{short_id}.{t}" for eid, t in table_of.items()}

    # field → the record type it points at, from the Blueprint's relationships.
    # WHICHEVER SIDE HOLDS `id` IS THE ONE POINTED AT. Blueprints write the
    # same link both ways round: Claimsdesk as {from: Carrier, fromField: id,
    # to: Claim, toField: carrierId}, PLC Dashboard as {from: Member,
    # fromField: blocId, to: Bloc, toField: id}, both "one_to_many". Reading
    # the kind alone made PLC's own `id` columns into links (2026-12-09).
    points: dict[tuple[str, str], str] = {}
    for r in data.get("relationships") or []:
        if not isinstance(r, dict):
            continue
        src, dst = str(r.get("from") or ""), str(r.get("to") or "")
        ff, tf = str(r.get("fromField") or ""), str(r.get("toField") or "")
        if src not in by_id or dst not in by_id:
            continue
        if ff == "id" and tf and tf != "id":
            points[(dst, tf)] = src
        elif tf == "id" and ff and ff != "id":
            points[(src, ff)] = dst

    records, links = [], []
    for eid, e in by_id.items():
        fields = []
        for f in e.get("fields") or []:
            if not isinstance(f, dict) or not f.get("name"):
                continue
            target = points.get((eid, str(f["name"])))
            kind = _kind(f, bool(target))
            if kind is None:
                continue
            fields.append(Field(
                name=str(f["name"]), column=str(f.get("column") or to_snake(str(f["name"]))),
                label=words(str(f["name"])), kind=kind, sensitive=bool(f.get("sensitive")),
                choices=[str(v) for v in (f.get("enumValues") or f.get("options") or []) if v is not None][:40],
                links_to=key_of.get(target, "") if target else "",
                description=str(f.get("description") or "")[:200], required=bool(f.get("required"))))
            if target:
                links.append(Link(source=key_of[eid], field=str(f["name"]), target=key_of[target]))
        records.append(RecordType(
            key=key_of[eid], app=short_id, app_name=app_name, entity_id=eid, name=str(e["name"]),
            table=table_of[eid], description=str(e.get("description") or "")[:400],
            label_field=str(e.get("labelField") or ""), fields=fields))
    records.sort(key=lambda r: r.name.lower())
    return App(short_id=short_id, name=app_name, output_dir=output_dir, records=records), links


def build(apps: Iterable[tuple[str, str, str, dict]]) -> Catalogue:
    """The organisation's catalogue from `(short id, name, output dir, Blueprint)` per app."""
    out_apps, out_links = [], []
    for short_id, name, output_dir, doc in apps:
        app, links = from_blueprint(short_id, name, output_dir, doc or {})
        if app.records:
            out_apps.append(app)
            out_links.extend(links)
    out_apps.sort(key=lambda a: a.name.lower())
    return Catalogue(apps=out_apps, links=out_links)


def for_the_model(cat: Catalogue, *, examples: dict[str, list[str]] | None = None) -> str:
    """The catalogue as the AI reads it: compact, every name exact. Sensitive
    fields are listed by name only — the model never sees their values."""
    lines = []
    for r in cat.records():
        lines.append(f"## {r.key} — {r.label} ({r.app_name})" + (f": {r.description}" if r.description else ""))
        for f in r.fields:
            bits = [f.kind]
            if f.choices:
                bits.append("one of " + ", ".join(f.choices[:12]))
            if f.virtual:
                bits.append(f"the same one in {f.links_to}, matched on a value both keep; group or filter by it to bring in that app's names")
            elif f.links_to:
                bits.append("points at " + f.links_to)
            if f.sensitive:
                bits.append("sensitive: never shown or used")
            lines.append(f"- {f.name} ({'; '.join(bits)})")
    if any(f.links_to for r in cat.records() for f in r.fields):
        lines.append("")
        lines.append("A field of the record a link points at is written <link field>.<field>, at most two links "
                     "(customerId.tier, customerId.segmentId.owner); it works in dimensions, where, measures and columns, "
                     "and across a link to the same thing in another app.")
    if any(r.union for r in cat.records()):
        lines.append("A combined record reads several kinds of record from different apps as one; its came_from field "
                     "says which each row is.")
    return "\n".join(lines)

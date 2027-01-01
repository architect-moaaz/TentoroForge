"""Blueprint Service (PRD §97) — custody of the Living Application Blueprint.

Per §115 the source of truth runs:

    Approved User Intent  →  Living Blueprint  →  Generated Implementation

and per §120 anything that mutates application behaviour without passing
through the Blueprint is architecturally incorrect. This module is the "passing
through" — the only supported way to change an application's definition.

What it owns (all deterministic; no LLM calls here, per §116)
------------------------------------------------------------
* **Validation** against the generated contract in
  ``contracts/blueprint.schema.json``, which is emitted from the Zod source in
  ``packages/schema/src/blueprint``. One definition, two languages.
* **Identity** — every artifact gets its ID from :class:`IdAllocator`, so a
  re-run cannot renumber (§12).
* **Versioning** (§91) — an accepted change produces a new version, and the
  prior version is snapshotted so §93 rollback has something to restore.
* **Change history** (§92) — every mutation records the request, the RFC-6902
  diff, and which artifacts it touched.
* **Status transitions** (§22) — including ``mark_out_of_sync``, which is what
  §76 requires *instead of* silently repairing generated output.

What it deliberately does not do
--------------------------------
It does not decide *what* should change — that is Smith's job. It does not
repair. When something is inconsistent it records the inconsistency and lets
verification surface it; a service that quietly fixed things would recreate the
post-generation repair chain this architecture exists to replace.

Storage
-------
``<output_dir>/.forge/blueprint/current.json`` plus one snapshot per version
under ``versions/``. Note this is *not* ``.forge/blueprint.json`` — that path
belongs to the legacy :mod:`services.smith_blueprint` and the two must not
fight while both exist. Export (§83) copies ``current.json`` to the package
root as ``blueprint.json``.
"""
from __future__ import annotations

import json
import threading
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import jsonpatch
from jsonschema import Draft7Validator

from services.blueprint.ids import IdAllocator, is_valid_id, parse_id


def replace_file(tmp: Path, target: Path, *, tries: int = 12) -> None:
    """``os.replace(tmp, target)``, patient where Windows is.

    On Windows the swap is refused (`PermissionError`, WinError 5/32) for as long as anything else holds
    ``target`` open — the panel reading the Blueprint, a virus scanner, an editor. The hold lasts
    milliseconds, so a few short waits get through; without them a build's last step failed with
    "Access is denied" on a file nobody was writing (ToolShare, 2026-10-09). Everywhere else the first
    attempt is the only one, exactly as before."""
    import time

    from services.proc_compat import IS_WINDOWS

    for attempt in range(1, tries + 1):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if not IS_WINDOWS or attempt == tries:
                raise
            time.sleep(0.05 * attempt)

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "blueprint.schema.json"

#: §22. Terminal states still permit revival — a DEPRECATED artifact that comes
#: back reuses its own ID (see IdAllocator.allocate).
VALID_STATUSES = (
    "PROPOSED",
    "APPROVED",
    "PLANNED",
    "GENERATING",
    "IMPLEMENTED",
    "VERIFYING",
    "VERIFIED",
    "OUT_OF_SYNC",
    "FAILED",
    "DEPRECATED",
)

#: Sections that are a single object rather than a list of ID-bearing
#: artifacts. They carry no ``id`` and no ``status``, so they are written by
#: merge rather than by allocate-and-append.
SINGLETON_SECTIONS: frozenset[str] = frozenset({
    "product", "navigation", "designSystem", "security",
    "runtime", "database", "deployment", "completeness",
    # §34 — the whole app sketched once. One object per app, like designSystem.
    "composition",
    # §34 — this application's own component kit: its palette and its parts,
    # one object per app, written whole each time rather than part by part.
    "componentKit",
    # What a practitioner expects of such a product — written first, held to.
    "domainReference",
    # The application on a phone — one object per app, like designSystem.
    "mobile",
})

#: Lists whose members carry no id of their own, identified instead by a
#: composite of real fields. A relationship *is* its (from, to, kind) — giving
#: it a synthetic id would let the same edge be declared twice.
KEYED_LIST_SECTIONS: dict[str, tuple[str, ...]] = {
    "codeMap": ("artifact",),
    # One tree per page — re-authoring a page replaces its layout rather than
    # accumulating a second one for the same page.
    "pageLayouts": ("page",),
    # One page module per page, the same way.
    "pageCode": ("page",),
    # …and one native screen per page, the same way.
    "nativeCode": ("page",),
    # One converted view per drawn frame (or the shell, or a shared component).
    "drawnViews": ("key",),
    # One pair per phone drawing (its desktop twin beside it).
    "drawnPairs": ("phone",),
    "data.relationships": ("from", "to", "kind"),
    "data.constraints": ("entity", "kind", "expression"),
}

#: Blueprint sections holding a list of ID-bearing artifacts, and the prefix
#: each uses. Drives generic lookup/status operations.
ARTIFACT_SECTIONS: dict[str, str] = {
    "roles": "ROLE",
    "permissions": "PERM",
    "modules": "MODULE",
    "pages": "PAGE",
    "components": "CMP",
    "widgets": "WIDGET",
    "workflows": "FLOW",
    "flows": "JOURNEY",
    "businessRules": "RULE",
    "apis": "API",
    "integrations": "INT",
    "requirements": "REQ",
    "tests": "TEST",
    "decisions": "DEC",
}


class BlueprintInvalid(ValueError):
    """The Blueprint does not satisfy the generated JSON Schema contract."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(
            f"blueprint failed contract validation ({len(errors)} error(s)):\n  "
            + "\n  ".join(errors[:10])
        )


class ArtifactNotFound(KeyError):
    pass


class IdentityCollision(ValueError):
    """An ID is claimed by two different artifacts.

    Raised when :class:`IdAllocator` and the Blueprint document disagree about
    who owns an ID. The usual cause is a document loaded into an ``output_dir``
    whose ``.forge/ids.json`` never saw it: the counters start at zero and mint
    an ID the document is already using.

    §120 puts the Blueprint in charge and §76 forbids quiet repair, so this is
    a refusal rather than a merge — fusing the two artifacts would destroy one
    of them with no record that it ever existed.
    """


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_validator() -> Draft7Validator:
    if not CONTRACT_PATH.exists():
        raise FileNotFoundError(
            f"{CONTRACT_PATH} is missing. Generate it with:\n"
            "  npm run emit:blueprint-schema --workspace=packages/schema"
        )
    return Draft7Validator(json.loads(CONTRACT_PATH.read_text("utf-8")))


def empty_blueprint(*, app_id: str, name: str, domain: str, description: str = "") -> dict:
    """The minimum valid Blueprint. Every other section defaults."""
    return {
        "schemaVersion": "1",
        "version": 1,
        "state": "DISCOVERY",
        "application": {
            "id": app_id,
            "name": name,
            "domain": domain,
            "description": description,
        },
    }


def reference_fields() -> dict[str, set[str]]:
    """Which properties hold an artifact ID, derived from the contract.

    Found by their §12 pattern rather than hardcoded, so adding a reference to
    the schema makes it resolvable here automatically. Restricting rewriting to
    these fields is what stops a description that happens to mention
    "Candidate" being mangled into an ID.

    ``zodToJsonSchema`` folds identical subschemas into ``$ref`` pointers — the
    first ``EntityId`` becomes canonical and every other one refs it — so the
    pattern is usually one dereference away and a naive walk finds almost none.
    """
    contract = json.loads(CONTRACT_PATH.read_text("utf-8"))
    id_pattern = re.compile(r"\^[A-Z]+-")

    def deref(node: Any, depth: int = 0) -> Any:
        """Follow a local ``#/a/b/c`` pointer; bounded against a ref cycle."""
        while isinstance(node, dict) and "$ref" in node and depth < 10:
            ref = node["$ref"]
            if not ref.startswith("#/"):
                return node
            target: Any = contract
            for part in ref[2:].split("/"):
                if not isinstance(target, dict) or part not in target:
                    return node
                target = target[part]
            node, depth = target, depth + 1
        return node

    def holds_id(prop: Any) -> bool:
        prop = deref(prop)
        if not isinstance(prop, dict):
            return False
        pat = prop.get("pattern")
        if isinstance(pat, str) and id_pattern.match(pat):
            return True
        item = deref(prop.get("items")) if "items" in prop else None
        if isinstance(item, dict):
            ipat = item.get("pattern")
            return isinstance(ipat, str) and bool(id_pattern.match(ipat))
        return False

    out: dict[str, set[str]] = {}

    def scan(node: Any, section: str, depth: int = 0) -> None:
        """Recurse: references nest. ``navigation.tree[].children[].page`` is a
        page reference four levels down, and a top-level-only scan misses every
        one of them — which is how a nav tree full of routes reached the
        validator."""
        node = deref(node)
        if not isinstance(node, dict) or depth > 8:
            return
        for key, prop in (node.get("properties") or {}).items():
            if holds_id(prop):
                out.setdefault(section, set()).add(key)
                continue
            prop = deref(prop)
            if not isinstance(prop, dict):
                continue
            scan(prop, section, depth + 1)
            scan(deref(prop.get("items")) or {}, section, depth + 1)

    for section, node in (contract.get("properties") or {}).items():
        node = deref(node)
        if section == "data":
            for child, cnode in (node.get("properties") or {}).items():
                cnode = deref(cnode)
                scan(cnode.get("items", cnode), f"data.{child}")
        else:
            scan(node.get("items", node), section)
    return out


def resolve_batch_references(
    proposals: list[tuple[str, str, dict]], allocated: dict[str, str]
) -> None:
    """Rewrite in-batch references from natural keys to allocated IDs.

    An agent proposing six entities and eight relationships in one turn cannot
    reference the entities by ID — they do not have one until this layer
    assigns it, and inventing one is forbidden (§12/§116). So it references
    them by natural key or by name, and this closes the loop before validation.

    Mutates the proposal bodies in place. Values that resolve to nothing are
    left alone, so an unresolvable reference fails contract validation loudly
    rather than being silently dropped.
    """
    refs = reference_fields()

    def resolve(value: Any) -> Any:
        if isinstance(value, str):
            return allocated.get(value, value)
        if isinstance(value, list):
            return [resolve(v) for v in value]
        return value

    def walk(node: Any, fields: set[str], depth: int = 0) -> None:
        """Rewrite reference-typed keys wherever they appear in the body.

        Keyed on field name within the section rather than on a schema path:
        paths through arrays and ``$ref`` folding are awkward to track, and the
        names are already scoped to the section, so a stray match is unlikely.
        ``id`` is never rewritten — an artifact's own identity is assigned, not
        referenced.
        """
        if depth > 12:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                if key in fields and key != "id":
                    node[key] = resolve(value)
                else:
                    walk(value, fields, depth + 1)
        elif isinstance(node, list):
            for item in node:
                walk(item, fields, depth + 1)

    for section, _key, body in proposals:
        fields = refs.get(section, set())
        if fields:
            walk(body, fields)


@dataclass
class BlueprintService:
    """Load → mutate → validate → version → save, for one application."""

    output_dir: str
    doc: dict = field(default_factory=dict)
    _validator: Draft7Validator | None = field(default=None, repr=False, compare=False)
    #: THE DOCUMENT HAS ONE WRITER AND MANY READERS. The orchestrator applies
    #: results on its own thread while a dozen executor threads read `doc` to
    #: build their prompts; a `json.dumps` walking the document while an
    #: apply appends to it raises mid-walk, or worse, sends a torn prompt.
    #: Every apply takes this lock; anything that reads the document to build
    #: a prompt takes it for the read and releases it before the network call.
    #: Re-entrant, so a writer that calls its own readers does not deadlock.
    lock: Any = field(default_factory=threading.RLock, repr=False, compare=False)

    # -- paths --------------------------------------------------------------

    @property
    def root(self) -> Path:
        return Path(self.output_dir) / ".forge" / "blueprint"

    @property
    def current_path(self) -> Path:
        return self.root / "current.json"

    def version_path(self, version: int) -> Path:
        return self.root / "versions" / f"v{version}.json"

    # -- lifecycle ----------------------------------------------------------

    @classmethod
    def create(
        cls, *, output_dir: str | Path, app_id: str, name: str, domain: str,
        description: str = "",
    ) -> "BlueprintService":
        svc = cls(output_dir=str(output_dir))
        svc.doc = empty_blueprint(
            app_id=app_id, name=name, domain=domain, description=description
        )
        # WHAT THE PERSON CHOSE WHEN THEY CREATED THE APP (a website, or a website and a mobile app) becomes the
        # Blueprint's own field here, once; after this the Blueprint is the only truth.
        from services.blueprint import app_target, platform_plan
        app_target.apply(svc.doc, app_target.read(output_dir), platform_plan.native_roles(output_dir),
                         platform_plan.map_first_roles(output_dir))
        from services.blueprint import geofence_plan
        geofence_plan.apply(svc.doc, geofence_plan.read(output_dir))
        svc.validate()
        svc.save()
        return svc

    @classmethod
    def load(cls, *, output_dir: str | Path) -> "BlueprintService":
        svc = cls(output_dir=str(output_dir))
        p = svc.current_path
        if not p.exists():
            raise FileNotFoundError(f"no blueprint at {p}")
        try:
            svc.doc = json.loads(p.read_text("utf-8"))
        except json.JSONDecodeError as exc:
            # Never fall back to an empty Blueprint: that would silently
            # discard the application's definition and renumber everything.
            raise BlueprintInvalid([f"{p} is not valid JSON: {exc}"]) from exc
        # Vocabulary migrations are applied on load and persisted with the
        # next save; a document written before a vocabulary change still
        # loads, and validates, afterwards.
        from services.blueprint.migrations import migrate
        migrate(svc.doc)
        return svc

    def save(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.current_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.doc, indent=2, sort_keys=True), "utf-8")
        replace_file(tmp, self.current_path)
        return self.current_path

    # -- validation (§76) ---------------------------------------------------

    def validate(self) -> None:
        """Raise :class:`BlueprintInvalid` if the document breaks the contract."""
        if self._validator is None:
            self._validator = _load_validator()
        errors = sorted(self._validator.iter_errors(self.doc), key=lambda e: list(e.path))
        if errors:
            raise BlueprintInvalid(
                [f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}"
                 for e in errors]
            )
        # WHO KEEPS ACCOUNTS is never a role anyone can take at signup.
        from services.blueprint.account_model import keepers_refused
        said = keepers_refused(self.doc)
        if said:
            raise BlueprintInvalid(said)

    def is_valid(self) -> bool:
        try:
            self.validate()
            return True
        except BlueprintInvalid:
            return False

    # -- artifact access ----------------------------------------------------

    def artifacts(self, section: str) -> list[dict]:
        if section not in ARTIFACT_SECTIONS:
            raise KeyError(f"{section!r} is not an artifact section")
        return self.doc.setdefault(section, [])

    def find(self, artifact_id: str) -> tuple[str, dict]:
        """Return ``(section, artifact)``. Entities live under ``data``."""
        if not is_valid_id(artifact_id):
            raise ArtifactNotFound(f"malformed id: {artifact_id!r}")
        prefix, _ = parse_id(artifact_id)
        if prefix == "ENTITY":
            for ent in self.doc.get("data", {}).get("entities", []):
                if ent.get("id") == artifact_id:
                    return "data.entities", ent
            raise ArtifactNotFound(artifact_id)
        for section, sec_prefix in ARTIFACT_SECTIONS.items():
            if sec_prefix != prefix:
                continue
            for art in self.doc.get(section, []) or []:
                if art.get("id") == artifact_id:
                    return section, art
        raise ArtifactNotFound(artifact_id)

    def upsert(self, section: str, artifact: dict, *, natural_key: str) -> dict:
        """Insert or update one artifact, allocating its ID if it has none.

        The ID comes from :class:`IdAllocator` keyed on ``natural_key``, so
        calling this twice for the same artifact updates it rather than
        creating a duplicate — which is what makes re-generation idempotent.

        Three kinds of section, three write paths. Singleton sections
        (``database``, ``security``, …) are objects with no id and no status,
        so they merge; ``codeMap`` is a list keyed by ``artifact``; everything
        else is an ID-bearing artifact list.

        Raises :class:`IdentityCollision` when the allocator hands out an ID
        the document has already given to a different artifact — see that
        class for why that is a refusal and not a merge.
        """
        if section in SINGLETON_SECTIONS:
            current = self.doc.get(section)
            merged = {**current, **artifact} if isinstance(current, dict) else dict(artifact)
            self.doc[section] = merged
            return merged

        if section in KEYED_LIST_SECTIONS:
            keys = KEYED_LIST_SECTIONS[section]
            if "." in section:
                parent, child = section.split(".", 1)
                bucket = self.doc.setdefault(parent, {}).setdefault(child, [])
            else:
                bucket = self.doc.setdefault(section, [])

            def identity(d: dict) -> tuple:
                return tuple(d.get(k) for k in keys)

            for i, existing in enumerate(bucket):
                if identity(existing) == identity(artifact):
                    bucket[i] = {**existing, **artifact}
                    return bucket[i]
            bucket.append(dict(artifact))
            return bucket[-1]

        if section == "data.entities":
            prefix = "ENTITY"
            bucket = self.doc.setdefault("data", {}).setdefault("entities", [])
        else:
            prefix = ARTIFACT_SECTIONS[section]
            bucket = self.artifacts(section)

        # Raising inside the session skips its ``save()``, so a refusal leaves
        # the registry exactly as it was.
        with IdAllocator.session(output_dir=self.output_dir) as alloc:
            claimed = artifact.get("id")
            # Read before writing: after allocate/bind the registry can no
            # longer say who held the id a moment ago.
            already_bound = alloc.lookup(natural_key)
            if claimed:
                owner = alloc.key_for(claimed)
                if owner is not None and owner != natural_key:
                    raise IdentityCollision(
                        f"{section}: {claimed} belongs to {owner!r}, so "
                        f"{natural_key!r} cannot claim it; two artifacts "
                        "cannot share one identity. If this artifact's natural "
                        "identity changed, carry the id across with "
                        "IdAllocator.rebind()."
                    )
                alloc.bind(natural_key, claimed)
                artifact_id = claimed
            else:
                artifact_id = alloc.allocate(prefix, natural_key)
                # The allocator is monotonic and never re-issues, so an id it
                # has just minted cannot legitimately be in the document
                # already. When it is, the registry has fallen out of step with
                # the document and is minting over the top of it.
                if already_bound is None and any(
                    a.get("id") == artifact_id for a in bucket
                ):
                    raise IdentityCollision(
                        f"{section}: allocated {artifact_id} for new artifact "
                        f"{natural_key!r}, but the Blueprint already has an "
                        f"artifact with that id. The registry at "
                        f"{IdAllocator.path_for(self.output_dir)} is out of "
                        "step with the document — bind the ids the document "
                        "already uses into it (IdAllocator.bind, or "
                        "services.smith.smith.bootstrap) before upserting."
                    )

        merged = {**artifact, "id": artifact_id}
        merged.setdefault("status", "PROPOSED")
        if section == "widgets":
            self._key_widget(merged, bucket)
        for i, existing in enumerate(bucket):
            if existing.get("id") == artifact_id:
                bucket[i] = {**existing, **merged}
                return bucket[i]
        bucket.append(merged)
        return merged

    @staticmethod
    def _key_widget(merged: dict, bucket: list[dict]) -> None:
        """A widget's SDK handle is decided here, once, and stored as `key`.

        The generator (`app_sdk.widget_keys`) used to derive every key from
        the label at projection time, numbering collisions in document order,
        so any add, retire or reorder renumbered the neighbours and broke
        the pages written against them. Now: an update keeps the key the row
        already has; a new row gets the label derivation made unique against
        every live key; and, first, every live row still without a key is
        stamped with the key it reads by today, so this write freezes what
        the pages were written against rather than shifting it.
        """
        from services.blueprint.app_sdk import stamp_widget_keys, widget_keys, widget_sdk_key

        stamp_widget_keys({"widgets": bucket})
        existing = next((w for w in bucket if w.get("id") == merged["id"]), None)
        if merged.get("key"):
            return
        if existing is not None and existing.get("key"):
            merged["key"] = existing["key"]
            return
        taken = {k for wid, k in widget_keys({"widgets": bucket}).items() if wid != merged["id"]}
        merged["key"] = widget_sdk_key(merged, taken)

    # -- status (§22, §76) --------------------------------------------------

    def set_status(self, artifact_id: str, status: str, *, note: str | None = None) -> dict:
        if status not in VALID_STATUSES:
            raise ValueError(f"{status!r} is not a §22 artifact status")
        _, art = self.find(artifact_id)
        art["status"] = status
        if note is not None:
            art["syncNote"] = note
        elif status not in ("OUT_OF_SYNC", "FAILED"):
            art.pop("syncNote", None)
        return art

    def mark_out_of_sync(self, artifact_id: str, note: str) -> dict:
        """§76 — record that Blueprint and implementation disagree.

        This is the whole point of the architecture: divergence becomes a
        visible state on a named artifact instead of an invisible repair.
        """
        return self.set_status(artifact_id, "OUT_OF_SYNC", note=note)

    def out_of_sync(self) -> list[dict]:
        found: list[dict] = []
        for section in list(ARTIFACT_SECTIONS) + ["__entities__"]:
            items = (
                self.doc.get("data", {}).get("entities", [])
                if section == "__entities__"
                else self.doc.get(section, []) or []
            )
            found.extend(a for a in items if a.get("status") == "OUT_OF_SYNC")
        return found

    # -- change + versioning (§91, §92) -------------------------------------

    def commit(
        self,
        *,
        user_request: str,
        smith_interpretation: str = "",
        before: dict | None = None,
        affected: Iterable[str] = (),
        migrations: Iterable[str] = (),
        tests: Iterable[str] = (),
        verification: str = "skipped",
    ) -> dict:
        """Validate, snapshot the prior version, bump, and record history.

        ``before`` is the document as it was when this change began; pass
        :meth:`snapshot` taken before mutating. The RFC-6902 diff between the
        two becomes ``changeHistory[].blueprintDiff`` (§92).
        """
        self.validate()  # never version an invalid Blueprint

        prior = before if before is not None else {}
        prior_version = int(prior.get("version") or self.doc.get("version") or 1)

        # snapshot the *previous* state so §93 rollback has a target
        if before is not None:
            self._write_snapshot(prior_version, before)

        # DETACHED FROM THE DOCUMENT. `make_patch` does not copy: an op's
        # `value` is the very object it found in `self.doc`, so a later change
        # that mutates that subtree in place rewrites this already-recorded
        # diff — and the next save puts the newer values under the older
        # change. The history has to be what was true when it was written, so
        # the patch is copied out before it is kept.
        diff = (json.loads(json.dumps(jsonpatch.make_patch(prior or {}, self.doc).patch))
                if before is not None else [])
        new_version = prior_version + 1 if before is not None else prior_version

        record = {
            "version": new_version,
            "at": _now(),
            "userRequest": user_request,
            "smithInterpretation": smith_interpretation,
            "blueprintDiff": diff,
            "affectedArtifacts": list(affected),
            "migrations": list(migrations),
            "tests": list(tests),
            "verification": verification,
        }
        self.doc["version"] = new_version
        self.doc.setdefault("changeHistory", []).append(record)
        self.validate()
        self.save()
        # Thin the older snapshots only now: the record above is what a replay
        # needs to rebuild the versions whose files this drops.
        if before is not None:
            self.prune_versions()
        try:
            from services.learning.adapters import from_blueprint_commit
            from_blueprint_commit(self.root.parent.parent, version=new_version, entry=record)
        except Exception:  # noqa: BLE001 — the account of a commit never undoes it
            pass
        return record

    def snapshot(self) -> dict:
        """Deep copy of the current document, for passing to :meth:`commit`."""
        return json.loads(json.dumps(self.doc))

    def versions(self) -> list[int]:
        d = self.root / "versions"
        if not d.exists():
            return []
        out = []
        for p in d.glob("v*.json"):
            try:
                out.append(int(p.stem[1:]))
            except ValueError:
                continue
        return sorted(out)

    # -- how many snapshots are kept whole (§91, §93) -----------------------
    #
    # A snapshot used to be the WHOLE document, change history and all, and
    # the history is the larger half of a grown Blueprint: 56 MB of 95 MB on
    # the application that found this. Since the same list went into every
    # snapshot, the versions directory grew with the square of the number of
    # changes — 119 snapshots of one app came to 8.2 GB, and a UAT host filled
    # up. So the history is left out of a snapshot (`_write_snapshot`), and
    # older snapshots are thinned (`prune_versions`); anything thinned away is
    # replayed from `changeHistory[].blueprintDiff` on demand, so no version a
    # person could restore stops being restorable.

    #: Kept whole, newest first. An undo or a restore nearly always reaches
    #: into this window, where reading a file beats replaying patches.
    KEEP_RECENT = 10

    #: Older snapshots are thinned to every Nth, which is what bounds a
    #: replay: at most N-1 patches to apply.
    BASE_EVERY = 25

    def _write_snapshot(self, version: int, doc: dict) -> Path:
        """Store `doc` as the snapshot of `version`, minus its change history.

        No reader wants the stored copy of the history: `revert` and
        `restore_to` both put the CURRENT history back over the restored
        document, because an undo is itself a change and the trail has to keep
        both it and what it reversed. :meth:`document_at` does the same.
        """
        self.root.joinpath("versions").mkdir(parents=True, exist_ok=True)
        body = {k: v for k, v in doc.items() if k != "changeHistory"}
        path = self.version_path(version)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(body, indent=2, sort_keys=True), "utf-8")
        replace_file(tmp, path)
        return path

    def _history(self) -> list[dict]:
        return [h for h in (self.doc.get("changeHistory") or []) if isinstance(h, dict)]

    def _records_after(self, base: int, target: int) -> list[dict]:
        """The history records that carry `base` forward to `target`.

        Versions never go backwards in the history — an undo is appended, not
        rewound — so the last record naming a version is where that version
        ends. A commit made with no prior state records a version without
        advancing it, which is why the last matching index is the one to take.
        """
        hist = self._history()
        start, end = -1, None
        for i, h in enumerate(hist):
            v = int(h.get("version") or 0)
            if v <= base:
                start = i
            if v == target:
                end = i
        if end is None or end <= start:
            raise FileNotFoundError(
                f"version {target} cannot be rebuilt: the change history does "
                f"not reach it from the nearest kept snapshot (v{base})"
            )
        return hist[start + 1:end + 1]

    def _stored_snapshot(self, version: int) -> dict:
        """A snapshot file's document body, history dropped either way."""
        doc = json.loads(self.version_path(version).read_text("utf-8"))
        # Snapshots written before the history was left out still carry it.
        doc.pop("changeHistory", None)
        return doc

    def _replay_to(self, version: int) -> dict:
        """Rebuild `version` from the nearest earlier snapshot and the diffs.

        Ignores any file at `version`, so it can be used to check one.
        """
        kept = [v for v in self.versions() if v < version]
        if not kept:
            raise FileNotFoundError(f"no snapshot for version {version}")
        doc = self._stored_snapshot(kept[-1])
        for rec in self._records_after(kept[-1], version):
            patch = [op for op in (rec.get("blueprintDiff") or [])
                     if not str(op.get("path") or "").startswith("/changeHistory")]
            if not patch:
                continue
            # The history is not what is being rebuilt — `document_at` puts the
            # current one back — and `revert` rewrites `changeHistory` before
            # committing, so its diff carries ops against a list this base does
            # not have. Those ops are dropped above rather than applied.
            #
            # The PATCH is copied, not the document: `apply_patch` plants an
            # op's `value` object straight into the result, so applying the
            # history's own patch in place would hand the rebuilt document a
            # subtree that belongs to the record — and the next op would mutate
            # the record. The document is the big one, so it is the one that
            # gets mutated in place.
            doc = jsonpatch.apply_patch(
                doc, json.loads(json.dumps(patch)), in_place=True)
        # The diffs are made before `commit` bumps, so none of them carries the
        # version; it is stamped here so a rebuilt document compares equal to
        # the stored snapshot of the same version.
        doc["version"] = version
        return doc

    def _snapshot_at(self, version: int) -> dict:
        if self.version_path(version).is_file():
            return self._stored_snapshot(version)
        try:
            return self._replay_to(version)
        except FileNotFoundError:
            raise
        except Exception as exc:  # a diff that will not apply is not a snapshot
            raise FileNotFoundError(
                f"version {version} could not be rebuilt from the history: {exc}"
            ) from exc

    def document_at(self, version: int, *, with_history: bool = True) -> dict:
        """The document as it stood at `version` — read, or replayed.

        Raises :class:`FileNotFoundError` when neither is possible.

        It comes back carrying the CURRENT change history rather than the
        history as it stood then, which is what a restore wants: the trail
        keeps every change including the one being undone. Pass
        ``with_history=False`` to skip that (and the copy it costs) when only
        the definition is being read.
        """
        doc = self._snapshot_at(version)
        if with_history:
            doc["changeHistory"] = json.loads(json.dumps(self._history()))
        doc["version"] = version
        return doc

    def recoverable_versions(self) -> list[int]:
        """Every version a restore can reach: kept whole, or replayable.

        A version is replayable once a snapshot below it is kept and the
        history names it, and the oldest snapshot is never thinned, so this is
        every version the history records from that floor onwards.
        """
        kept = self.versions()
        if not kept:
            return []
        floor = kept[0]
        named = {int(h.get("version") or 0) for h in self._history()}
        return sorted(v for v in set(kept) | named if v >= floor)

    def prune_versions(self) -> list[int]:
        """Drop the snapshots the history can demonstrably rebuild.

        Returns the versions whose files were removed.

        A FILE IS ONLY DELETED WHEN A REPLAY REPRODUCES IT. Being outside the
        recent window is what makes a snapshot a candidate; reproducing it is
        what makes deleting it safe. The two are separate because the recorded
        diffs cannot simply be trusted: on applications versioned before the
        diffs were detached from the document, 511 of 669 adjacent versions did
        not replay — a later change had mutated the subtree an earlier diff
        pointed at. Thinning on the policy alone would have deleted history
        that nothing could bring back.

        So old applications keep their snapshots until their diffs are sound,
        and new ones thin from the start, with no flag to say which is which.
        """
        kept = self.versions()
        if len(kept) <= self.KEEP_RECENT:
            return []
        keep = ({kept[0]} | set(kept[-self.KEEP_RECENT:])
                | {v for v in kept if v % self.BASE_EVERY == 0})
        dropped = []
        for v in kept:
            if v in keep:
                continue
            try:
                if self._replay_to(v) != self._stored_snapshot(v):
                    continue
            except Exception:  # noqa: BLE001 — unrebuildable: the file stays
                continue
            try:
                self.version_path(v).unlink()
            except OSError:
                continue
            dropped.append(v)
        return dropped

    def compact_versions(self) -> dict:
        """Bring an existing versions directory under the policy above.

        Thins the snapshots, then rewrites the ones that stay without their
        change history — which is what an application versioned before this
        needs, since its kept snapshots each still hold a copy of the whole
        trail. Returns what it did, in bytes.
        """
        d = self.root / "versions"
        before = sum(p.stat().st_size for p in d.glob("v*.json")) if d.exists() else 0
        dropped = self.prune_versions()
        rewritten = []
        for v in self.versions():
            path = self.version_path(v)
            try:
                doc = json.loads(path.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if "changeHistory" not in doc:
                continue
            self._write_snapshot(v, doc)
            rewritten.append(v)
        after = sum(p.stat().st_size for p in d.glob("v*.json")) if d.exists() else 0
        return {"dropped": dropped, "rewritten": rewritten,
                "bytes_before": before, "bytes_after": after}

    def rollback(self, version: int) -> dict:
        """§93 — restore a previously saved version.

        A failed modification must never destroy the last working application,
        so the current document is snapshotted before being replaced.
        """
        restored = self.document_at(version)
        current_version = int(self.doc.get("version") or 1)
        self._write_snapshot(current_version, self.doc)
        self.doc = restored
        self.validate()
        self.save()
        return self.doc

    # -- export (§83) -------------------------------------------------------

    def export_to(self, package_root: str | Path) -> Path:
        """Copy ``current.json`` to ``<package>/blueprint.json`` for §83.

        The exported package carries machine-readable application context so a
        project can later be re-imported (§4.6).
        """
        dest = Path(package_root) / "blueprint.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.current_path, dest)
        return dest

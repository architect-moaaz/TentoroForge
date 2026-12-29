"""What Forge learns from: the event stream, and the knowledge releases builds pin.

Every build step, repair, review finding, runtime error, Smith turn, Blueprint
commit and model call becomes one `LearningEvent`. Events are scrubbed of personal
data before they are written (`services.learning.scrub`); large evidence lives in
the evidence store and the row keeps only its key.

A `KnowledgeRelease` is a fixed list of the lesson versions in force, tied to the
Forge commit it ran with. Builds pin one, so any result can be replayed, explained
or rolled back.

Tables are named `learning_*` rather than kept in a Postgres schema: the in-memory
test database cannot hold schemas, and one prefix keeps them together all the
same. No Postgres enums, no JSONB (plain JSON): the tables are what SQLite holds.
On Postgres the migration partitions `learning_events` by month.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from database import Base

EVENT_KINDS = (
    "build.node", "build.repair", "build.unrepaired", "build.failed", "build.run",
    "review.finding", "page.look",
    "runtime.error", "runtime.silent", "runtime.slow", "runtime.heal",
    "iteration", "smith.turn", "smith.correction", "gate.answer",
    "blueprint.commit", "model.call",
    "forge.pr", "forge.post_merge_bug",
    "lesson.used", "heal.applied", "heal.proven", "heal.kept", "heal.reverted", "heal.undone",
    "audit.buttons", "audit.accessibility", "app.session",
    "profile.derived", "profile.corrected", "gate.question", "experiment.arm", "lesson.reproved",
    "release.stage", "reviewer.drift",
)

OUTCOMES = ("ok", "accepted", "corrected", "repaired", "failed", "rolled_back", "open", "asked")


class LearningEvent(Base):
    __tablename__ = "learning_events"
    __table_args__ = (
        Index("ix_learning_events_at", "at"),
        Index("ix_learning_events_kind_at", "kind", "at"),
        Index("ix_learning_events_project_at", "project_id", "at"),
        Index("ix_learning_events_signature", "signature"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    #: The app's folder name: what every writer knows, even one with no database.
    app: Mapped[str | None] = mapped_column(String(64))
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    #: Who asked, for taste that follows a person. An id only; never a name or address.
    person_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    component: Mapped[str | None] = mapped_column(String(32))
    node: Mapped[str | None] = mapped_column(String(120))
    release_id: Mapped[int | None] = mapped_column(Integer)
    model: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(16))
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    ms: Mapped[int | None] = mapped_column(Integer)
    signature: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    evidence_key: Mapped[str | None] = mapped_column(String(200))
    #: The organisation's choice, copied when the row is written: may this event
    #: support lessons above the organisation's own scope?
    contributes: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class LearningEventCount(Base):
    """What an event row becomes after its detail ages out: a monthly count."""

    __tablename__ = "learning_event_counts"
    __table_args__ = (Index("ix_learning_event_counts_month", "month", "kind"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    month: Mapped[str] = mapped_column(String(7), nullable=False)  # "2026-12"
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    component: Mapped[str | None] = mapped_column(String(32))
    signature: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str | None] = mapped_column(String(16))
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(14, 6))


class KnowledgeRelease(Base):
    __tablename__ = "learning_releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    forge_commit: Mapped[str | None] = mapped_column(String(64))
    #: [{"lesson": "L-0001", "version": 3}, ...]
    entries: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: "canary" | "orgs" | "all" | "stopped" | "rolled_back"
    rollout: Mapped[str] = mapped_column(String(16), nullable=False, default="all")
    rollout_orgs: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    measures_at_release: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    stopped_reason: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)


PATTERN_STATUSES = ("no_lesson", "candidate", "in_force", "recurring_despite_lesson", "not_a_fault")


class LearningPattern(Base):
    """One fault seen again: every event with this signature (plan §5.2)."""

    __tablename__ = "learning_patterns"
    __table_args__ = (
        Index("ix_learning_patterns_signature", "signature", unique=True),
        Index("ix_learning_patterns_status", "status"),
        Index("ix_learning_patterns_component", "component"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    component: Mapped[str | None] = mapped_column(String(32))
    node: Mapped[str | None] = mapped_column(String(120))
    #: Generalised words: never an app's names, so it can stand at platform scope.
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    apps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    orgs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    contributing_orgs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    events_week: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    events_week_before: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: "new" | "rising" | "steady" | "falling" | "quiet"
    trend: Mapped[str] = mapped_column(String(16), nullable=False, default="new")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="no_lesson")
    has_stack: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lesson_id: Mapped[str | None] = mapped_column(String(16))
    lesson_in_force_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scope_hint: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    examples: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


LESSON_STATUSES = ("candidate", "proving", "approved", "in_force", "paused", "retired", "rejected")
BUILD_RUNGS = ("platform_code", "projection_rule", "check", "building_block", "skill", "prompt")
REQUIREMENT_RUNGS = ("platform_default", "type_default", "org_default", "gate_question", "agent_note")


class LearningLesson(Base):
    """One lesson: what Forge does differently now, and why (plan §5.3)."""

    __tablename__ = "learning_lessons"
    __table_args__ = (Index("ix_learning_lessons_status", "status"),)

    id: Mapped[str] = mapped_column(String(16), primary_key=True)  # "L-0001"
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="candidate")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    ladder: Mapped[str] = mapped_column(String(16), nullable=False, default="build")
    pattern_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    in_force_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: How many builds and turns were handed it, and when last.
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LearningLessonVersion(Base):
    """A lesson as it stood at one version. Never changed once written."""

    __tablename__ = "learning_lesson_versions"
    __table_args__ = (Index("ix_learning_lesson_versions_lesson", "lesson_id", "version", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lesson_id: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    cause: Mapped[str] = mapped_column(Text, nullable=False, default="")
    components: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rung: Mapped[str] = mapped_column(String(24), nullable=False)
    ladder: Mapped[str] = mapped_column(String(16), nullable=False, default="build")
    #: {"level": "platform"|"type"|"domain"|"org"|"app", "org_id": ..., "project_id": ..., ...}
    scope: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    applies_when: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    #: {"kind": "skill"|"check"|"pr"|"gate_question"|"default"|"note", ...}
    carrier: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    evidence: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    proof: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    replaces: Mapped[str | None] = mapped_column(String(16))
    proposed_by: Mapped[str | None] = mapped_column(String(64))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


REVIEW_STAGES = ("before_rollout", "rollout", "after_rollout", "code_merge", "overrule")
REVIEW_DECISIONS = ("accept", "accept_narrower", "lower_rung", "reject", "to_owner",
                    "go_on", "hold", "roll_back", "keep", "retire", "rework")


class LearningReview(Base):
    """One call the learning reviewer made, with everything it relied on (plan §9A)."""

    __tablename__ = "learning_reviews"
    __table_args__ = (Index("ix_learning_reviews_at", "at"), Index("ix_learning_reviews_lesson", "lesson_id"))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    lesson_id: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[int | None] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(16), nullable=False, default="before_rollout")
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3))
    relied_on: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    checked: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    hard_rules: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    reasons: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model: Mapped[str | None] = mapped_column(String(64))
    criteria_version: Mapped[int | None] = mapped_column(Integer)
    release_id: Mapped[int | None] = mapped_column(Integer)
    #: Sent to the owner instead of decided: why, and what the owner chose.
    sent_to_owner: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    why_sent: Mapped[str | None] = mapped_column(String(32))
    owner_decision: Mapped[str | None] = mapped_column(String(16))
    owner_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: What happened afterwards: "kept" | "rolled_back" | "reworked" | "overruled".
    outcome: Mapped[str | None] = mapped_column(String(16))
    overrules: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    by: Mapped[str | None] = mapped_column(String(64))


class LearningReviewerCriteria(Base):
    """The reviewer's bar, versioned like a lesson. Tightening goes in on its own;
    relaxing waits for the owner."""

    __tablename__ = "learning_reviewer_criteria"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    criteria: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    #: "initial" | "tighten" | "relax"
    change: Mapped[str] = mapped_column(String(16), nullable=False, default="initial")
    #: "in_force" | "waiting_for_owner" | "refused" | "replaced"
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="in_force")
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(64))


class LearningOverlay(Base):
    """House rules for an organisation, or one person's taste, one version at a time (plan §5.4).
    A person's overlay holds only taste: never an organisation's content, names or data."""

    __tablename__ = "learning_overlays"
    __table_args__ = (Index("ix_learning_overlays_owner", "scope", "owner_id", "version", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scope: Mapped[str] = mapped_column(String(8), nullable=False)  # "org" | "person"
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: [{"rule": "...", "component": "design", "from": [...event ids], "people": 2}]
    rules: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LearningWatch(Base):
    """A fix applied to a live app, watched before it is trusted (plan §10, step 6):
    24 hours or 200 sessions, whichever comes later. The same error again, or a new
    error in a file it touched, reverts it on its own."""

    __tablename__ = "learning_watches"
    __table_args__ = (Index("ix_learning_watches_status", "status"), Index("ix_learning_watches_project", "project_id"))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    app: Mapped[str | None] = mapped_column(String(64))
    commit: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_commit: Mapped[str | None] = mapped_column(String(64))
    signatures: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    files: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    exception_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    proof: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    until_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sessions_needed: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    sessions_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: "watching" | "kept" | "reverted" | "undone" | "revert_failed"
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="watching")
    reason: Mapped[str | None] = mapped_column(Text)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LearningReplayCase(Base):
    """One case a lesson must pass, kept so it can be run again (plan §5.8)."""

    __tablename__ = "learning_replay_cases"
    __table_args__ = (Index("ix_learning_replay_signature", "signature"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    #: "incident" | "iteration" | "statement" | "review"
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    signature: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    app: Mapped[str | None] = mapped_column(String(64))
    component: Mapped[str | None] = mapped_column(String(32))
    node: Mapped[str | None] = mapped_column(String(120))
    #: What the case runs on: an action, a Blueprint snapshot's key, a statement.
    inputs: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    inputs_key: Mapped[str | None] = mapped_column(String(200))
    expected: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    passed: Mapped[bool | None] = mapped_column(Boolean)
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class LearningAppProfile(Base):
    """What kind of app it is, for scoped learning (plan §5.5, §12).

    Each facet is a list of `{"value", "confidence"}`, values from the taxonomy.
    A person's correction at the gate sets `confirmed_by_person`; later
    derivations then keep their facets.
    """

    __tablename__ = "learning_app_profiles"

    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    app: Mapped[str | None] = mapped_column(String(64))
    type: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    domain: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    users: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    traits: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    region: Mapped[str | None] = mapped_column(String(32))
    confirmed_by_person: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: A small hashed bag of the requirements' words: enough to find similar apps.
    embedding: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(),
                                                 onupdate=func.now())


TAXONOMY_KINDS = ("type", "domain", "users", "traits")


class LearningTaxonomy(Base):
    """The words profiles may use, with their synonyms (plan §5.6). New values are proposed, then approved."""

    __tablename__ = "learning_taxonomy"

    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    synonyms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    #: "approved" | "proposed" | "refused"
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")
    proposed_from: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LearningReferencePattern(Base):
    """A part of a Blueprint that at least 3 organisations built alike (plan §5.7), anonymised by that."""

    __tablename__ = "learning_reference_patterns"
    __table_args__ = (Index("ix_learning_reference_cell", "type", "domain", "component"),)

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str | None] = mapped_column(String(64))
    domain: Mapped[str | None] = mapped_column(String(64))
    component: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    fragment: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    orgs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    apps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted_rate: Mapped[float | None] = mapped_column(Numeric(5, 3))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


EXPERIMENT_STATUSES = ("running", "won", "no_winner", "stopped")


class LearningExperiment(Base):
    """One setting tried on a share of builds (plan §5.9, §13)."""

    __tablename__ = "learning_experiments"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    #: e.g. "node:page_contracts.model" or "agent:ui_director.effort"
    setting: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    #: [{"name": "a", "value": ...}, ...]; the first is today's setting.
    arms: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    share: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False, default=0.1)
    #: "repairs" | "cost" | "failed"
    measure: Mapped[str] = mapped_column(String(32), nullable=False, default="repairs")
    budget_usd: Mapped[float] = mapped_column(Numeric(10, 2), nullable=False, default=20)
    spent_usd: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)
    min_runs: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

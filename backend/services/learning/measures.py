"""The numbers that say whether Forge is getting better.

Five measures, all over a window of days:

* **iterations to yes** — for each app built in the window, how many changes its
  people asked for after the first build finished, counting only misreads and
  missed expectations (`iteration_kinds.COUNTED`); the mean over those apps.
  Taste and changes of mind are reported beside it, never inside it.
* **Smith's fix rate** — of the turns where a person asked Smith to change or fix
  something, the share where Smith changed the app and the person's next message
  did not say it still wasn't right.
* **runtime errors** — occurrences recorded in the window, per app-week. Running
  apps do not yet report sessions, so "per 1,000 sessions" waits for the stream;
  the per-app-week figure is what this baseline can honestly compute.
* **repairs per build** — observer repairs in each build run, the mean.
* **cost per app** — what the model calls for one app cost in the window, the
  mean, split into building and Smith.

Everything here is pure: the inputs are plain records (`App`, `Message`, ...)
and the loaders that read them from the database and the app folders live in
`baseline_sources`. That keeps each rule testable on its own.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any, Iterable

from services.learning.iteration_kinds import COUNTED, is_complaint, is_control, sort_iteration

_JOB_SUFFIXES = ("-smith-turn", "-publish", "-smith-fix", "-self-heal", "-drafts", "-check")


def parse_at(value: Any) -> datetime | None:
    """A timestamp from a ledger, a Blueprint or the database, made aware (UTC)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


# ── records ────────────────────────────────────────────────────────────────


@dataclass
class Message:
    at: datetime
    role: str  # "user" | "assistant" | "system"
    content: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    kind: str = "chat"  # the conversation's message_type


@dataclass
class BuildRun:
    started: datetime | None
    ended: datetime | None
    repairs: int = 0
    failed: int = 0


@dataclass
class RuntimeError_:
    first_seen: datetime | None
    last_seen: datetime | None
    occurrences: int = 1


@dataclass
class App:
    key: str  # the app's folder name (its short id)
    messages: list[Message] = field(default_factory=list)
    runs: list[BuildRun] = field(default_factory=list)
    commits: list[datetime] = field(default_factory=list)
    errors: list[RuntimeError_] = field(default_factory=list)


@dataclass
class Turn:
    """One person's message and everything that answered it, until they spoke again."""

    asked: Message
    replies: list[Message]
    until: datetime | None
    commits: int = 0

    @property
    def changed(self) -> bool:
        if self.commits:
            return True
        for reply in self.replies:
            md = reply.meta or {}
            if md.get("edited_paths") or md.get("commit_hash") or md.get("commit"):
                return True
            if md.get("fixApplied") is True:
                return True
            verify = md.get("verify")
            if isinstance(verify, dict) and verify.get("resolved") is True:
                return True
        return self.ended == "resolved"

    @property
    def ended(self) -> str:
        """How Smith left the turn: the last reply's `status` (`resolved`, `asked`,
        `needs_user`, `failed`, `progress`, ...), or "" when no reply says."""
        for reply in reversed(self.replies):
            status = (reply.meta or {}).get("status")
            if status:
                return str(status)
        return ""

    @property
    def still_open(self) -> bool:
        """Smith asked something or was still working: the outcome is decided in a later turn."""
        return self.ended in ("asked", "progress", "in_progress") and not self.commits

    @property
    def by_smith(self) -> bool:
        """After the build, the chat is Smith: any reply from the assistant."""
        return any(r.role == "assistant" for r in self.replies)


# ── reading an app's folder ────────────────────────────────────────────────


def build_runs(output_dir: str | Path) -> list[BuildRun]:
    """The app's build runs from `.forge/runs`, leaving out Smith and job ledgers."""
    root = Path(output_dir) / ".forge" / "runs"
    if not root.is_dir():
        return []
    found: list[BuildRun] = []
    for path in sorted(root.glob("*.jsonl")):
        if path.stem.endswith(_JOB_SUFFIXES):
            continue
        started = ended = None
        repairs = failed = 0
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            name = event.get("event")
            if name == "run:start":
                started = parse_at(event.get("at"))
            elif name == "observer:repair":
                repairs += 1
            elif name == "node:failed":
                failed += 1
            elif name == "run:end":
                ended = parse_at(event.get("at"))
        found.append(BuildRun(started=started, ended=ended, repairs=repairs, failed=failed))
    return found


def blueprint_commits(output_dir: str | Path) -> list[datetime]:
    """When each Blueprint version was committed (from `changeHistory`)."""
    path = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    times = [parse_at(entry.get("at")) for entry in doc.get("changeHistory") or [] if isinstance(entry, dict)]
    return sorted(at for at in times if at)


# ── the rules ──────────────────────────────────────────────────────────────


def first_build_end(runs: Iterable[BuildRun]) -> datetime | None:
    ends = [run.ended for run in runs if run.ended]
    return min(ends) if ends else None


def turns(messages: Iterable[Message], commits: Iterable[datetime] = ()) -> list[Turn]:
    """Each person's chat message with the replies and Blueprint commits until their next one."""
    ordered = sorted(messages, key=lambda m: m.at)
    commit_times = sorted(commits)
    asked_at = [i for i, m in enumerate(ordered) if m.role == "user" and m.kind == "chat"]
    out: list[Turn] = []
    for n, i in enumerate(asked_at):
        end = asked_at[n + 1] if n + 1 < len(asked_at) else len(ordered)
        asked = ordered[i]
        until = ordered[end].at if end < len(ordered) else None
        replies = [m for m in ordered[i + 1:end] if m.role != "user"]
        made = sum(1 for at in commit_times if at > asked.at and (until is None or at <= until))
        out.append(Turn(asked=asked, replies=replies, until=until, commits=made))
    return out


def _in(at: datetime | None, since: datetime, until: datetime) -> bool:
    return at is not None and since <= at < until


def iterations(app: App, since: datetime, until: datetime) -> list[tuple[Turn, str]]:
    """The app's changes asked for after its first build, in the window, with their kind.

    A message is a change when the app changed in answer to it, or when it says
    the build is wrong or lacking (a misread or an unsaid expectation) even if
    nothing changed. Questions answered without a change are not iterations.
    """
    built = first_build_end(app.runs)
    if built is None:
        return []
    found = []
    for turn in turns(app.messages, app.commits):
        if turn.asked.at <= built or not _in(turn.asked.at, since, until):
            continue
        if is_control(turn.asked.content):
            continue
        kind = sort_iteration(turn.asked.content)
        if turn.changed or kind in COUNTED:
            found.append((turn, kind))
    return found


def smith_turns(app: App, since: datetime, until: datetime) -> list[tuple[Turn, bool]]:
    """Turns where a person asked Smith for a change, and whether Smith fixed it."""
    all_turns = turns(app.messages, app.commits)
    out = []
    for n, turn in enumerate(all_turns):
        if not turn.by_smith or not _in(turn.asked.at, since, until):
            continue
        if is_control(turn.asked.content) or turn.still_open:
            continue
        asked_for_change = turn.changed or sort_iteration(turn.asked.content) in COUNTED
        if not asked_for_change:
            continue
        following = all_turns[n + 1].asked.content if n + 1 < len(all_turns) else ""
        out.append((turn, turn.changed and not is_complaint(following)))
    return out


# ── the baseline ───────────────────────────────────────────────────────────


@dataclass
class Baseline:
    since: datetime
    until: datetime
    apps_built: int = 0
    iterations_to_yes: float | None = None
    iterations_by_kind: dict[str, int] = field(default_factory=dict)
    smith_change_turns: int = 0
    smith_fix_rate: float | None = None
    runtime_errors: int = 0
    runtime_errors_per_app_week: float | None = None
    build_runs: int = 0
    repairs_per_build: float | None = None
    apps_with_spend: int = 0
    cost_per_app_usd: float | None = None
    cost_per_app_build_usd: float | None = None
    cost_per_app_smith_usd: float | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out = dict(self.__dict__)
        out["since"] = self.since.isoformat()
        out["until"] = self.until.isoformat()
        return out


def _cost(row: dict[str, Any]) -> float:
    for key in ("est_cost_usd", "sdk_cost_usd"):
        try:
            value = float(row.get(key) or 0)
        except (TypeError, ValueError):
            value = 0.0
        if value:
            return value
    return 0.0


def baseline(apps: Iterable[App], usage: Iterable[dict[str, Any]], *, since: datetime,
             until: datetime) -> Baseline:
    """All five measures over the window."""
    apps = list(apps)
    out = Baseline(since=since, until=until)

    built = [a for a in apps if _in(first_build_end(a.runs), since, until)]
    out.apps_built = len(built)
    counted_per_app: list[int] = []
    kinds: dict[str, int] = {}
    for app in built:
        found = iterations(app, since, until)
        for _turn, kind in found:
            kinds[kind] = kinds.get(kind, 0) + 1
        counted_per_app.append(sum(1 for _t, k in found if k in COUNTED))
    out.iterations_by_kind = dict(sorted(kinds.items()))
    if counted_per_app:
        out.iterations_to_yes = round(mean(counted_per_app), 2)

    outcomes = [fixed for app in apps for _turn, fixed in smith_turns(app, since, until)]
    out.smith_change_turns = len(outcomes)
    if outcomes:
        out.smith_fix_rate = round(sum(outcomes) / len(outcomes), 3)

    weeks = max((until - since) / timedelta(days=7), 1 / 7)
    errors = 0
    live_apps = 0
    for app in apps:
        errors += sum(e.occurrences for e in app.errors if _in(e.last_seen or e.first_seen, since, until))
        built_at = first_build_end(app.runs)
        if (built_at is not None and built_at < until) or app.errors:
            live_apps += 1
    out.runtime_errors = errors
    if live_apps:
        out.runtime_errors_per_app_week = round(errors / live_apps / weeks, 3)
    out.notes.append("Runtime errors are per app-week: running apps do not report sessions yet.")

    runs = [r for app in apps for r in app.runs if _in(r.ended or r.started, since, until)]
    out.build_runs = len(runs)
    if runs:
        out.repairs_per_build = round(mean(r.repairs for r in runs), 2)

    spend: dict[str, dict[str, float]] = {}
    for row in usage:
        at = parse_at(row.get("ts"))
        key = str(row.get("project") or "")
        if not key or not _in(at, since, until):
            continue
        part = "smith" if row.get("kind") == "smith" else "build"
        bucket = spend.setdefault(key, {"build": 0.0, "smith": 0.0})
        bucket[part] += _cost(row)
    spend = {k: v for k, v in spend.items() if v["build"] or v["smith"]}
    out.apps_with_spend = len(spend)
    if spend:
        out.cost_per_app_build_usd = round(mean(v["build"] for v in spend.values()), 2)
        out.cost_per_app_smith_usd = round(mean(v["smith"] for v in spend.values()), 2)
        out.cost_per_app_usd = round(mean(v["build"] + v["smith"] for v in spend.values()), 2)
    return out


def to_markdown(b: Baseline) -> str:
    """The baseline as a dated table. Counts only: no app, person or organisation names."""

    def show(value: Any, unit: str = "") -> str:
        if value is None:
            return "not enough data"
        if isinstance(value, float) and unit == "%":
            return f"{value * 100:.1f}%"
        return f"{unit}{value}" if unit == "$" else f"{value}{unit}"

    kinds = ", ".join(f"{k} {v}" for k, v in b.iterations_by_kind.items()) or "none"
    rows = [
        ("Iterations to yes (misread + unsaid, per app built)", show(b.iterations_to_yes), f"{b.apps_built} apps built; all kinds: {kinds}"),
        ("Smith fix rate", show(b.smith_fix_rate, "%"), f"{b.smith_change_turns} turns that asked for a change"),
        ("Runtime errors per app-week", show(b.runtime_errors_per_app_week), f"{b.runtime_errors} occurrences"),
        ("Repairs per build", show(b.repairs_per_build), f"{b.build_runs} build runs"),
        ("Cost per app", show(b.cost_per_app_usd, "$"), f"build {show(b.cost_per_app_build_usd, '$')}, Smith {show(b.cost_per_app_smith_usd, '$')}; {b.apps_with_spend} apps"),
    ]
    lines = [
        f"Window: {b.since.date().isoformat()} to {b.until.date().isoformat()}",
        "",
        "| Measure | Value | Based on |",
        "|---|---|---|",
        *[f"| {a} | {v} | {n} |" for a, v, n in rows],
    ]
    if b.notes:
        lines += ["", *[f"- {note}" for note in b.notes]]
    return "\n".join(lines) + "\n"

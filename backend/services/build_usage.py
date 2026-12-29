"""Build-usage ledger — tokens + cost per agent phase per app build.

Every pipeline agent streams through ``sse_helpers.stream_agent_messages``;
its terminal ``ResultMessage`` carries ``total_cost_usd`` and ``usage``
(input/output/cache token counts). This module is the single sink for
those numbers: an append-only JSONL ledger plus the aggregation queries
the admin usage dashboard renders.

Design notes:
  * JSONL over a DB table — same pattern as fidelity_log / smith-outcomes:
    zero migration risk, survives DB resets, trivially greppable. The
    dashboard reads aggregates, not rows, so file-scan cost is fine at
    this volume (one row per agent phase per build).
  * ``record_usage`` NEVER raises — usage accounting must not be the
    thing that fails a build.
  * When the SDK reports cost (CLI-billed runs) we keep it; API-key runs
    report 0.0, so we also compute an estimate from the token counts and
    a per-model price table. The dashboard shows whichever is non-zero
    and labels estimates as such.
"""
from __future__ import annotations

import contextvars
import functools
import json
import logging
import os
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from typing import Any

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_LEDGER = _BACKEND_ROOT / "data" / "build-usage.jsonl"


def _ledger_path() -> Path:
    return Path(os.environ.get("FORGE_USAGE_LOG", str(_DEFAULT_LEDGER)))


# --------------------------------------------------------------------------- #
# Pricing (USD per million tokens). Matched by substring on the model id so
# dated ids ("claude-sonnet-4-5-20250929") hit their family row. cache_read
# is billed at 0.1x input; cache_write at 1.25x input (Anthropic standard).
# --------------------------------------------------------------------------- #
#: Exact model id -> (input $/MTok, output $/MTok). Checked before the
#: substring table so a current model is never priced by family guess.
#: Source: the claude-api reference (cached 2026-06-24). Prices move — when
#: they do, this table is the one place to correct.
_PRICING_EXACT: dict[str, tuple[float, float]] = {
    "claude-fable-5": (10.0, 50.0),
    "claude-mythos-5": (10.0, 50.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-opus-4-5": (5.0, 25.0),
    # $2 / $10 — cheaper than Sonnet 4.6, not the same row (claude-api reference, 2026-06).
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-sonnet-4-5": (3.0, 15.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
    "claude-3-opus-20240229": (15.0, 75.0),
}

#: Substring fallback for dated or unlisted ids within a known family.
#: NOTE the opus row: every current Opus is $5/$25, not the $15/$75 that
#: applied to Claude 3 Opus. Pricing the modern family by that old row
#: overstated every Opus call threefold.
_PRICING_PER_MTOK: list[tuple[str, float, float]] = [
    ("fable", 10.0, 50.0),
    ("mythos", 10.0, 50.0),
    ("opus", 5.0, 25.0),
    ("sonnet", 3.0, 15.0),
    ("haiku", 1.0, 5.0),
]
_DEFAULT_PRICE = (3.0, 15.0)  # unknown model → priced as sonnet-class


def is_priced(model: str | None) -> bool:
    """True when we hold a real price for this model.

    False means :func:`estimate_cost_usd` is returning a *placeholder*, not a
    measurement — every non-Anthropic model lands here. Report unpriced spend
    separately rather than folding a fabricated number into a total.
    """
    m = (model or "").lower()
    if m in _PRICING_EXACT:
        return True
    return any(needle in m for needle, _, _ in _PRICING_PER_MTOK)


def _price_for(model: str | None) -> tuple[float, float]:
    m = (model or "").lower()
    if m in _PRICING_EXACT:
        return _PRICING_EXACT[m]
    for needle, p_in, p_out in _PRICING_PER_MTOK:
        if needle in m:
            return (p_in, p_out)
    return _DEFAULT_PRICE


def estimate_cost_usd(model: str | None, usage: dict[str, Any] | None) -> float:
    """Token-count cost estimate. Zero when usage is absent/empty."""
    if not isinstance(usage, dict):
        return 0.0
    p_in, p_out = _price_for(model)
    inp = float(usage.get("input_tokens") or 0)
    out = float(usage.get("output_tokens") or 0)
    c_read = float(usage.get("cache_read_input_tokens") or 0)
    c_write = float(usage.get("cache_creation_input_tokens") or 0)
    cost = (
        inp * p_in
        + out * p_out
        + c_read * p_in * 0.1
        + c_write * p_in * 1.25
    ) / 1_000_000.0
    return round(cost, 6)


#: WHO IS SPENDING. The person whose request the calls serve and their
#: organisation, stamped on every row written while it is set, so spend can
#: be read per person and per organisation and not only per application
#: (2026-10-10: a $100 top-up read $19 and the ledger could not say whose
#: builds it was). Set by the request that starts the work (`acting`), and
#: carried into a run by `RunUsage` at its creation and into a pool's thread
#: by `carrying`, because worker threads do not inherit it.
_ACTOR: contextvars.ContextVar[dict[str, str] | None] = contextvars.ContextVar("forge_usage_actor", default=None)


@contextmanager
def acting(*, user: str = "", org: str = ""):
    """Every row written inside names `user` (an email) and `org` (an id)."""
    token = _ACTOR.set({"user": str(user or ""), "org": str(org or "")})
    try:
        yield
    finally:
        _ACTOR.reset(token)


def actor() -> dict[str, str]:
    """Who is spending right now, or nobody."""
    return dict(_ACTOR.get() or {})


def carrying(fn: Callable[..., Any]) -> Callable[..., Any]:
    """`fn`, run in a copy of the calling thread's context — the actor and
    the usage scope with it. A `ThreadPoolExecutor` runs its work in a bare
    context, so a row flushed from a worker thread named nobody. Each call
    gets its own copy: one context cannot be entered by two threads at once,
    and `pool.map` runs the calls side by side."""
    ctx = contextvars.copy_context()

    @functools.wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        return ctx.copy().run(fn, *args, **kwargs)
    return run


def record_usage(
    *,
    project: str,
    agent: str,
    model: str | None = None,
    usage: dict[str, Any] | None = None,
    sdk_cost_usd: float | None = None,
    duration_ms: int | None = None,
    num_turns: int | None = None,
    kind: str = "generation",
    phase: str = "",
    user: str = "",
    org: str = "",
) -> None:
    """Append one agent-phase usage entry. Fail-open: never raises.

    ``phase`` is what this call was FOR, to the person who owns the
    application: ``build`` while it is being made, ``change`` for anything
    asked for after it exists. Written per row so the two can be told apart
    by reading the ledger rather than by matching timestamps against run
    boundaries — runs overlap, and a guess about money is worse than no
    answer. Rows written before this existed carry no phase at all, and
    :mod:`services.smith.spend` reports them as unsplit rather than folding
    them into whichever side would look tidier.
    """
    try:
        usage = usage if isinstance(usage, dict) else {}
        who = actor()
        if not (org or who.get("org")):
            # WORK NOBODY ASKED FOR IN PERSON STILL HAS AN OWNER: a self-heal,
            # the checks after a build. Its organisation is the application's,
            # from the register, so its spend stays theirs even after the
            # application is deleted (services/app_register).
            from services.app_register import lookup
            org = lookup(str(project or "")).get("org", "")
        entry = {
            "ts": round(time.time(), 2),
            "project": str(project or "unknown"),
            "agent": str(agent or "agent"),
            "kind": kind,
            "phase": str(phase or ""),
            "user": str(user or who.get("user") or ""),
            "org": str(org or who.get("org") or ""),
            "model": model,
            "input_tokens": int(usage.get("input_tokens") or 0),
            "output_tokens": int(usage.get("output_tokens") or 0),
            "cache_read_tokens": int(usage.get("cache_read_input_tokens") or 0),
            "cache_write_tokens": int(usage.get("cache_creation_input_tokens") or 0),
            "sdk_cost_usd": round(float(sdk_cost_usd or 0.0), 6),
            "est_cost_usd": estimate_cost_usd(model, usage),
            "duration_ms": int(duration_ms or 0),
            "num_turns": int(num_turns or 0),
        }
        # A row with no tokens AND no cost is noise (synthetic results) —
        # skip so the dashboard's event counts mean something.
        if not (entry["input_tokens"] or entry["output_tokens"]
                or entry["sdk_cost_usd"]):
            return
        path = _ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        from services.learning.adapters import from_usage_row
        from_usage_row(entry)
    except Exception:  # noqa: BLE001 — accounting must never break a build
        logger.debug("[build-usage] record failed", exc_info=True)


# --------------------------------------------------------------------------- #
# Calls nobody records
# --------------------------------------------------------------------------- #
# A build node hands each reply's usage to `RunUsage.record`, which writes it
# here. Smith's turns, the page reviewer and the process trials never did: the
# ledger held the build and none of what came after, so "what does checking an
# app cost?" had no answer (2026-10-03). Every model client now hands each
# call's usage to the scope it runs in (`spent`); `RunUsage.record` claims the
# ones it writes itself (`claim`); when the scope ends, what nobody claimed is
# written under the scope's application, agent and phase. A call made outside
# any scope is left to whoever made it, as before — never written twice.

class _Scope:
    __slots__ = ("output_dir", "project", "agent", "phase", "kind", "spent", "claimed", "who")

    def __init__(self, *, output_dir: str, project: str, agent: str, phase: str, kind: str):
        self.output_dir, self.project, self.agent = output_dir, project, agent
        self.phase, self.kind = phase, kind
        self.spent: list[Any] = []
        self.claimed: set[int] = set()
        # Whose spend the scope's calls are, taken where the scope opens: the
        # flush may run on a thread that knows nobody.
        self.who: dict[str, str] = actor()


_SCOPE: contextvars.ContextVar[_Scope | None] = contextvars.ContextVar("forge_usage_scope", default=None)


def _project_of(output_dir: str) -> str:
    if not output_dir:
        return ""
    try:
        from services.smith.spend import _application
        return _application(output_dir)[0]
    except Exception:  # noqa: BLE001
        return Path(output_dir).name


@contextmanager
def usage_scope(*, agent: str, output_dir: str = "", project: str = "",
                phase: str = "", kind: str = "smith"):
    """Every model call made inside is written to the ledger when the scope
    ends, unless a `RunUsage` already wrote it. A scope inside another keeps
    its own calls, is named under the outer one (`process_trials:smith`) and
    takes its phase: a Smith turn the build starts is the build's spend."""
    outer = _SCOPE.get()
    if outer is not None:
        agent = f"{outer.agent}:{agent}"
        phase = phase or outer.phase
        output_dir = output_dir or outer.output_dir
        project = project or outer.project
    scope = _Scope(output_dir=str(output_dir or ""), project=project, agent=agent,
                   phase=phase or "change", kind=kind)
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)
        _flush(scope)


def spent(usage: Any, *, elapsed_s: float = 0.0) -> None:
    """A model client reporting one call's usage. Never raises."""
    scope = _SCOPE.get()
    if scope is not None and usage is not None:
        scope.spent.append((usage, elapsed_s))
    budget = _BUDGET.get()
    if budget is not None and usage is not None:
        try:
            budget.add(estimate_cost_usd(getattr(usage, "model", None), usage.as_ledger_dict()))
        except Exception:  # noqa: BLE001 — accounting never fails a call
            logger.debug("[build-usage] budget add failed", exc_info=True)


# --------------------------------------------------------------------------- #
# A run's ceiling
# --------------------------------------------------------------------------- #
# THE CHECK BEFORE WORK WAS THE ONLY ONE. A build or a turn may start when the
# organisation's balance and every limit cover what it is expected to cost
# (`services.credits.gate`); once started, retries, observer rounds and
# repairs stacked with nothing to stop them, and a Smith turn can make a
# hundred calls where the gate assumed $0.60 (audit, 2026-11-01). A run now
# carries what the gate found was left — the balance, or the nearest limit —
# and the first call made after the run has spent it is refused.

class RunBudgetSpent(RuntimeError):
    """The run has spent what its organisation's balance and limits allow."""


class RunBudget:
    __slots__ = ("limit_usd", "spent_usd", "_lock")

    def __init__(self, limit_usd: float):
        import threading

        self.limit_usd = float(limit_usd)
        self.spent_usd = 0.0
        self._lock = threading.Lock()

    def add(self, cost: float) -> None:
        with self._lock:
            self.spent_usd += float(cost or 0.0)

    def check(self) -> None:
        if self.spent_usd >= self.limit_usd:
            raise RunBudgetSpent(
                f"This stopped after spending ${self.spent_usd:.2f}, all that the organisation's balance "
                f"and spending limits allowed when it started (${self.limit_usd:.2f}). Add credit or raise "
                "the limit, then ask again to carry on.")


_BUDGET: contextvars.ContextVar[RunBudget | None] = contextvars.ContextVar("forge_run_budget", default=None)


@contextmanager
def run_budget(limit_usd: float | None):
    """Every model call inside counts against `limit_usd`; None is no ceiling.
    A run inside another (a turn a build starts) is the outer run's spend."""
    if limit_usd is None or _BUDGET.get() is not None:
        yield _BUDGET.get()
        return
    budget = RunBudget(limit_usd)
    token = _BUDGET.set(budget)
    try:
        yield budget
    finally:
        _BUDGET.reset(token)


def check_budget() -> None:
    """Raise `RunBudgetSpent` when the run in progress has spent its ceiling.
    Called by the model client before every call."""
    budget = _BUDGET.get()
    if budget is not None:
        budget.check()


def claim(usage: Any) -> None:
    """`RunUsage.record` wrote this call itself; the scope must not again."""
    scope = _SCOPE.get()
    if scope is not None and usage is not None:
        scope.claimed.add(id(usage))


def _flush(scope: _Scope) -> None:
    project = scope.project or _project_of(scope.output_dir) or "unknown"
    for usage, elapsed_s in scope.spent:
        if id(usage) in scope.claimed:
            continue
        try:
            record_usage(project=project, agent=scope.agent, model=getattr(usage, "model", None),
                         usage=usage.as_ledger_dict(), duration_ms=int(elapsed_s * 1000),
                         kind=scope.kind, phase=scope.phase,
                         user=scope.who.get("user", ""), org=scope.who.get("org", ""))
        except Exception:  # noqa: BLE001 — accounting never fails the work
            logger.debug("[build-usage] scope flush failed", exc_info=True)


def _entry_cost(e: dict[str, Any]) -> float:
    """SDK-reported cost wins when present; else the token estimate."""
    sdk = float(e.get("sdk_cost_usd") or 0.0)
    return sdk if sdk > 0 else float(e.get("est_cost_usd") or 0.0)


def read_ledger() -> list[dict[str, Any]]:
    path = _ledger_path()
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def usage_summary() -> dict[str, Any]:
    """Aggregates the dashboard renders. Empty ledger → zeroed shape."""
    entries = read_ledger()

    totals = {
        "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
        "cache_read_tokens": 0, "cache_write_tokens": 0,
        "events": 0, "projects": 0, "estimated_events": 0,
    }
    by_project: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                 "events": 0, "last_ts": 0.0})
    by_agent: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                 "events": 0})
    by_model: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0,
                 "events": 0})
    daily: dict[str, float] = defaultdict(float)

    for e in entries:
        cost = _entry_cost(e)
        inp = int(e.get("input_tokens") or 0)
        out = int(e.get("output_tokens") or 0)
        totals["cost_usd"] += cost
        totals["input_tokens"] += inp
        totals["output_tokens"] += out
        totals["cache_read_tokens"] += int(e.get("cache_read_tokens") or 0)
        totals["cache_write_tokens"] += int(e.get("cache_write_tokens") or 0)
        totals["events"] += 1
        if not float(e.get("sdk_cost_usd") or 0.0):
            totals["estimated_events"] += 1

        p = by_project[e.get("project") or "unknown"]
        p["cost_usd"] += cost; p["input_tokens"] += inp
        p["output_tokens"] += out; p["events"] += 1
        p["last_ts"] = max(p["last_ts"], float(e.get("ts") or 0))

        a = by_agent[e.get("agent") or "agent"]
        a["cost_usd"] += cost; a["input_tokens"] += inp
        a["output_tokens"] += out; a["events"] += 1

        m = by_model[e.get("model") or "unknown"]
        m["cost_usd"] += cost; m["input_tokens"] += inp
        m["output_tokens"] += out; m["events"] += 1

        day = datetime.fromtimestamp(
            float(e.get("ts") or 0), tz=timezone.utc).strftime("%Y-%m-%d")
        daily[day] += cost

    totals["cost_usd"] = round(totals["cost_usd"], 4)
    totals["projects"] = len(by_project)

    def _rows(d: dict, key_name: str) -> list[dict[str, Any]]:
        rows = [{key_name: k, **{kk: (round(vv, 4) if kk == "cost_usd" else vv)
                                 for kk, vv in v.items()}}
                for k, v in d.items()]
        rows.sort(key=lambda r: r["cost_usd"], reverse=True)
        return rows

    return {
        "totals": totals,
        "by_project": _rows(by_project, "project"),
        "by_agent": _rows(by_agent, "agent"),
        "by_model": _rows(by_model, "model"),
        "daily": sorted(
            ({"day": d, "cost_usd": round(c, 4)} for d, c in daily.items()),
            key=lambda r: r["day"],
        ),
    }

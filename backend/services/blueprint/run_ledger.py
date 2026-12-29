"""What a run planned, what it did, and where it stopped — on disk, as it goes.

`RunReport` already records completed, failed, skipped and blocked nodes with
reasons. It lives in memory for the length of the call and is then gone: a run
that ends abnormally leaves no trace of itself at all.

Three times in one night a build stopped mid-DAG and the only way to ask what
happened was archaeology — file mtimes, socket tables, thread counts, and
inferring the last node from which Blueprint sections were missing. Each answer
took the better part of an hour and one of them was wrong: a run that had ended
was read as a run that was hung, and the fix proposed for it (a timeout on the
model client) would have changed nothing.

    present : apis, codeMap, data, database, pageLayouts, pages, workflows …
    missing : tests, decisions, runtime, deployment, dependencies
    → "somewhere around integration or testing", six hours later

The ledger answers that in one file read.

APPEND-ONLY, FLUSHED PER LINE. The failure this exists to describe is a process
that stops without warning, so anything buffered until the end is lost exactly
when it is wanted. Each event is one JSON object on its own line, written and
flushed as it happens; a truncated final line means the process died mid-write,
which is itself worth knowing.

NOT the run registry. `services.run_registry` answers "is something happening
right now" for a page that just loaded, in memory, and forgets. This is the
record that outlives the run.

WATCHABLE WHILE IT HAPPENS. A ledger takes an optional `observer`, and every
line written to disk is handed to it as it goes. That is how the virtual office
animates: it is a second reader of this same account, not a second account. One
call site per event, so a node outcome added here reaches the screen without
anyone remembering to emit it twice — which is exactly how a picture of a run
drifts from the run.
"""

from __future__ import annotations

from contextlib import contextmanager

import json
import os
import time
from pathlib import Path
from typing import Any, Callable

#: One file per run under the project's own directory, so a ledger travels with
#: the output it describes rather than living in a log nobody exports.
LEDGER_DIR = ".forge/runs"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


class RunLedger:
    """Append-only record of one run.

    Every method is best-effort: a ledger that raises would take down the run
    it is describing, which is the opposite of the point. Failures to write are
    swallowed deliberately — the run is the work, this is the account of it.
    """

    def __init__(
        self,
        output_dir: str | Path,
        run_id: str,
        *,
        phase: str = "",
        observer: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.run_id = run_id
        self._output_dir = Path(output_dir)
        self.path = Path(output_dir) / LEDGER_DIR / f"{run_id}.jsonl"
        self._observer = observer
        self._t0 = time.monotonic()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except Exception:  # noqa: BLE001
            pass
        self._write({"event": "run:start", "phase": phase, "at": _now(),
                     "pid": os.getpid()})

    # ── writing ─────────────────────────────────────────────────────────
    def _write(self, obj: dict[str, Any]) -> None:
        obj.setdefault("elapsedMs", int((time.monotonic() - self._t0) * 1000))
        obj.setdefault("runId", self.run_id)
        if self._observer is not None:
            # Before the write, not after: the disk write fsyncs, and a watcher
            # that only hears about a node once the page cache has been forced
            # is a watcher that is always one node behind.
            try:
                self._observer(obj)
            except Exception:  # noqa: BLE001 — same contract as the file write
                pass
        try:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(obj, ensure_ascii=False) + "\n")
                fh.flush()
                # The whole point is surviving a process that stops without
                # warning, and a flush only reaches the OS buffer.
                os.fsync(fh.fileno())
        except Exception:  # noqa: BLE001 — never break the run being recorded
            pass
        # The same story, once more, for what Forge learns from. Heartbeats and
        # steps say nothing to learn from and are left out there.
        if obj.get("event") not in ("run:heartbeat", "turn:step", "plan", "node:start", "node:subject"):
            try:
                from services.learning.adapters import from_run_event
                from_run_event(self._output_dir, self.run_id, obj)
            except Exception:  # noqa: BLE001
                pass

    def planned(self, nodes: list[str], already: list[str] | None = None) -> None:
        """The plan, before anything runs.

        Written first so a run that dies in its opening seconds still says what
        it MEANT to do. "Which of the eighteen never started" is unanswerable
        without this, and it is the question every post-mortem opened with.
        """
        self._write({"event": "plan", "nodes": nodes, "total": len(nodes),
                     "alreadyComplete": already or [], "at": _now()})

    def heartbeat(self) -> None:
        """A pulse while a long step runs. A page-layout compose or an observer
        repair can go minutes between events, and the ledger is silent the whole
        time — so a live run looks dead to a status poll and to the restart
        guard, and a build that was still composing got killed as if it had
        crashed. This keeps the ledger's mtime fresh while the run is alive."""
        self._write({"event": "run:heartbeat", "at": _now()})

    def step(self, text: str) -> None:
        """What a turn is doing right now, one short line per step — what a
        progress note and a status answer read while the turn is long."""
        self._write({"event": "turn:step", "text": str(text or "")[:200], "at": _now()})

    def node_start(self, key: str, subjects: int = 1) -> None:
        self._write({"event": "node:start", "node": key, "subjects": subjects,
                     "at": _now()})

    def node_done(self, key: str, artifacts: int = 0) -> None:
        self._write({"event": "node:done", "node": key, "artifacts": artifacts,
                     "at": _now()})

    def node_subject(self, key: str, subject: str, index: int, total: int,
                     ok: bool = True, summary: str = "") -> None:
        """One artifact of a fanning-out node.

        "Which of the eighteen stopped it" was the question `node_failed`
        answered only in aggregate: a node that died on page twelve and one
        that died on page one left the same line. This is also what lets a
        watcher show progress through a node that takes eighteen model calls
        rather than a single silence.
        """
        self._write({"event": "node:subject", "node": key, "subject": subject,
                     "index": index, "total": total, "ok": ok, "at": _now(),
                     **({"summary": summary} if summary else {})})

    def page_look(self, key: str, subject: str, *, route: str, attempt: int, score: int,
                  verdict: str, issues: list[str], broken: int, shots: list[str]) -> None:
        """A page looked at as it was written (`page_look`): what the reviewer
        scored it, the first problems it named, and which screenshots exist —
        by name, never by bytes; the panel fetches the picture it wants."""
        self._write({"event": "page:look", "node": key, "subject": subject, "route": route,
                     "attempt": attempt, "score": score, "verdict": verdict,
                     "issues": list(issues)[:4], "broken": broken, "shots": list(shots), "at": _now()})

    def node_retry(self, key: str, subject: str, attempt: int, of: int,
                   reason: str) -> None:
        """A rejected proposal going round again (§103).

        Invisible before this: a node that succeeded on its second attempt and
        one that succeeded on its first were indistinguishable, so the cost of
        the retry loop could not be read off a run at all.
        """
        self._write({"event": "node:retry", "node": key, "subject": subject,
                     "attempt": attempt, "of": of,
                     "reason": str(reason)[:600], "at": _now()})

    def observed(self, key: str, subject: str, ok: bool, findings: int,
                 critic: str) -> None:
        """The observer's verdict on a node's outcome (§73). One line per
        subject, so a build can be read for which page the observer sent
        back and why."""
        self._write({"event": "observer:verdict", "node": key,
                     "subject": subject, "ok": ok, "findings": findings,
                     "critic": str(critic)[:200], "at": _now()})

    def repair(self, key: str, subject: str, round_: int, of: int,
               reason: str) -> None:
        """A subject going back to its author with the observer's brief."""
        self._write({"event": "observer:repair", "node": key,
                     "subject": subject, "round": round_, "of": of,
                     "reason": str(reason)[:600], "at": _now()})

    def unrepaired(self, key: str, subject: str, reason: str) -> None:
        """Every round spent and the subject still wrong: flagged, not fixed."""
        self._write({"event": "observer:unrepaired", "node": key,
                     "subject": subject, "reason": str(reason)[:600],
                     "at": _now()})

    def deferred(self, key: str, section: str, reason: str) -> None:
        """A finding the node that was judged cannot act on.

        Recorded rather than repaired: sending it back to that node's author
        spends a round asking for something outside its reach.
        """
        self._write({"event": "observer:deferred", "node": key,
                     "section": section, "reason": str(reason)[:600],
                     "at": _now()})

    def node_settled(self, key: str, subject: str, settled: list[str]) -> None:
        """The author's attempts ran out on a check that had a safe way
        through, and the build took it (`AuthorRefusal.settle`) instead of
        stopping. What was settled for, a line each."""
        self._write({"event": "node:settled", "node": key, "subject": subject,
                     "settled": [str(s)[:300] for s in settled][:20], "at": _now()})

    def node_failed(self, key: str, reason: str) -> None:
        self._write({"event": "node:failed", "node": key,
                     "reason": str(reason)[:600], "at": _now()})

    def node_blocked(self, key: str, reason: str) -> None:
        self._write({"event": "node:blocked", "node": key,
                     "reason": str(reason)[:600], "at": _now()})

    def node_stalled(self, key: str, subject: str, reason: str) -> None:
        """The API, not the author, failed a call; it is re-sent after a pause
        and the subject's attempts are untouched."""
        self._write({"event": "node:stalled", "node": key, "subject": subject,
                     "reason": reason[:400], "at": _now()})

    def run_paused(self, _key: str, reason: str) -> None:
        """The API cannot be paid. Nothing more is sent; what landed stays."""
        self._write({"event": "run:paused", "reason": reason[:600], "at": _now()})

    def node_skipped(self, key: str, unmet: str) -> None:
        self._write({"event": "node:skipped", "node": key, "unmet": unmet,
                     "at": _now()})

    def finish(self, report: Any) -> None:
        """The outcome. Absent from a ledger means the run did not reach it."""
        self._write({
            "event": "run:end", "at": _now(),
            "completed": list(getattr(report, "completed", []) or []),
            "failed": list(getattr(report, "failed", []) or []),
            "blocked": list(getattr(report, "blocked", []) or []),
            "skipped": list(getattr(report, "skipped", []) or []),
            "failedBecause": dict(getattr(report, "failed_because", {}) or {}),
            # A node that STOPPED TO ASK, and what it is waiting to be told.
            # `blocked` recorded only names, so a run held by §17's clarification
            # threshold and a run that died looked identical in the one file
            # that outlives the process.
            "blockedBecause": dict(getattr(report, "blocked_because", {}) or {}),
            "skippedBecause": dict(getattr(report, "skipped_because", {}) or {}),
            "repaired": list(getattr(report, "repaired", []) or []),
            "unrepaired": dict(getattr(report, "unrepaired", {}) or {}),
            # The API stopped answering, not the work: what is in `skipped`
            # under this reason is still to do, and nothing was lost.
            "pausedBecause": str(getattr(report, "paused_because", "") or ""),
        })

    def crashed(self, exc: BaseException) -> None:
        """The run raised out of the orchestrator. This is the line that was
        missing every time: a build stopped and nothing anywhere said why."""
        self._write({"event": "run:crashed", "at": _now(),
                     "error": f"{type(exc).__name__}: {str(exc)[:600]}"})


# ── reading ─────────────────────────────────────────────────────────────

def read(output_dir: str | Path, run_id: str) -> list[dict]:
    """Every event of one run, in order. A truncated last line is dropped —
    that is a process that died mid-write, and the lines before it stand."""
    path = Path(output_dir) / LEDGER_DIR / f"{run_id}.jsonl"
    out: list[dict] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return out


def runs(output_dir: str | Path) -> list[str]:
    """Run ids for a project, newest first."""
    d = Path(output_dir) / LEDGER_DIR
    try:
        return [p.stem for p in sorted(d.glob("*.jsonl"),
                                       key=lambda p: p.stat().st_mtime,
                                       reverse=True)]
    except OSError:
        return []


def explain(output_dir: str | Path, run_id: str | None = None) -> dict[str, Any]:
    """Where a run got to, and — if it is over — what stopped it.

    The question every post-mortem asked, answered from the file rather than
    from mtimes and missing Blueprint sections.

    A LIVE RUN AND A DEAD ONE ARE NOT DESCRIBED THE SAME WAY. Both leave nodes
    that started and never finished, and the first version called them
    `stoppedIn` regardless: four nodes running normally in a wave were reported
    as the place a healthy run had stopped. A diagnostic that reads "working"
    as "stopped" sends the next post-mortem exactly where the last one went
    wrong, which is the mistake this module exists to stop repeating.

    So `running` is either true or the run is over, and the unfinished nodes
    are named `inFlight` while it lives and `stoppedIn` once it cannot move.
    """
    ids = runs(output_dir)
    rid = run_id or (ids[0] if ids else None)
    if not rid:
        return {"found": False}

    events = read(output_dir, rid)
    planned: list[str] = []
    started: list[str] = []
    done: list[str] = []
    failed: dict[str, str] = {}
    ended: dict[str, Any] | None = None
    crashed: dict[str, Any] | None = None

    pid: int | None = None
    for e in events:
        kind = e.get("event")
        if kind == "run:start":
            pid = e.get("pid")
        if kind == "plan":
            planned = list(e.get("nodes") or [])
        elif kind == "node:start":
            started.append(e.get("node"))
        elif kind == "node:done":
            done.append(e.get("node"))
        elif kind in ("node:failed", "node:blocked"):
            failed[e.get("node")] = e.get("reason", "")
        elif kind == "run:end":
            ended = e
        elif kind == "run:crashed":
            crashed = e

    # A node that started and never finished is where the run stopped — the
    # single fact that took an hour to establish by hand, three times. But
    # only once the run is over; before that it is simply the work in hand.
    unfinished = [n for n in started if n not in done and n not in failed]

    # OVER, AND HOW WE KNOW. A run that ends records it. A run whose PROCESS
    # dies records nothing — which is the case this module exists for, and
    # "no end event" alone cannot tell the two apart.
    #
    # The pid is written at run:start, so liveness is a fact rather than a
    # timeout guessing at one. A pid that is gone cannot still be working.
    # (Reuse could in principle resurrect a dead run's number; on a local
    # single-host run that is remote, and the alternative — calling a run dead
    # because it has been quiet for N minutes — is a heuristic that would have
    # mislabelled `data_model` every single time it thought for nine.)
    over = bool(ended or crashed)
    if not over and pid:
        try:
            os.kill(pid, 0)          # signal 0: liveness only, no effect
        except ProcessLookupError:
            over = True              # the process is gone; so is the run
        except PermissionError:
            pass                     # alive, owned by someone else

    return {
        "found": True,
        "runId": rid,
        "running": not over,
        # How `over` was decided, because "the process is gone" and "the run
        # said it finished" are different facts and a reader should not have
        # to guess which one they are looking at.
        "endedBy": ("crash" if crashed else "outcome" if ended
                    else "process gone" if over else None),
        "planned": planned,
        "completed": done,
        "failed": failed,
        # Named for what they mean, so a caller cannot read a live wave as a
        # stall. Both keys always exist; the one that does not apply is empty.
        "inFlight": [] if over else unfinished,
        "stoppedIn": unfinished if over else [],
        # "Never started" is only a finding once nothing more can start.
        "neverStarted": ([n for n in planned if n not in started]
                         if over else []),
        # Not `planned - started`: a node can finish without this ledger having
        # seen it start (older runs, or a writer that missed the event), and
        # calling a finished node pending is worse than saying nothing.
        "pending": ([] if over else
                    [n for n in planned
                     if n not in started and n not in done and n not in failed]),
        "endedCleanly": bool(ended),
        "crashed": crashed,
        "events": len(events),
    }


#: What a ledger records, by how its name ends. Every long job writes one, so
#: the cutover gate and the lost-run watch can see it; anything not listed is
#: a build. One table, so a publish's ledger is never taken for a build that
#: "carry on" should resume.
JOB_SUFFIXES: dict[str, str] = {
    "-smith-turn": "turn", "-checks": "check", "-app-check": "check",
    "-publish": "publish", "-smith-fix": "fix", "-self-heal": "heal", "-drafts": "drafts",
}
#: The suffix a `TurnLedger` of each kind is written under.
_SUFFIX_OF = {"turn": "-smith-turn", "publish": "-publish", "fix": "-smith-fix", "heal": "-self-heal",
              "drafts": "-drafts"}


def ledger_kind(path: str | Path) -> str:
    """`turn`, `check`, `publish`, `fix`, `heal`, `drafts` or `build`."""
    stem = Path(path).name.removesuffix(".jsonl")
    for suffix, kind in JOB_SUFFIXES.items():
        if stem.endswith(suffix):
            return kind
    return "build"


class TurnLedger:
    """A Smith turn's own ledger: when it began, a pulse while it works, and
    how it ended.

    A turn wrote none. The run registry knew of it, in the memory of the one
    worker running it — so a panel whose stream dropped polled the other
    worker, found nothing, and said the turn "could not be picked back up"
    while it was still working; and a turn whose worker died left no trace at
    all (ihf6pjga, 2026-10-05). This is the account every worker can read,
    and a pulse that stops when its process does."""

    SUFFIX = "-smith-turn"

    def __init__(self, output_dir: str | Path, *, phase: str = "", kind: str = "turn") -> None:
        """`kind` is any of `_SUFFIX_OF`: a publish, a fix or a self-heal keeps
        the same pulse, so the cutover gate waits for it and the lost-run
        watch can say it was cut off. Only a turn is the project's turn
        (`run_registry.TURNS`)."""
        import threading
        self.kind = kind
        # Unique past the second: two turns begun in the same second (a chip
        # pressed twice) wrote one file, and each read the other's events.
        import uuid
        run_id = (time.strftime("%Y%m%d-%H%M%S", time.gmtime())
                  + f"-{uuid.uuid4().hex[:6]}" + _SUFFIX_OF.get(kind, self.SUFFIX))
        self.ledger = RunLedger(output_dir, run_id, phase=phase)
        self._stop = threading.Event()

        def pulse() -> None:
            while not self._stop.wait(20):
                self.ledger.heartbeat()
        threading.Thread(target=pulse, daemon=True, name="smith-turn-pulse").start()
        # Registered while it lives, so the loop inside can say its steps
        # (`run_registry.turn_step`) without being handed the ledger.
        self.key = str(Path(output_dir).resolve())
        if kind == "turn":
            from services import run_registry
            run_registry.TURNS[self.key] = self

    def step(self, text: str) -> None:
        self.ledger.step(text)

    def end(self, error: BaseException | None = None) -> None:
        """The turn's work returned, or raised `error`. Once only."""
        if self._stop.is_set():
            return
        self._stop.set()
        from services import run_registry
        if run_registry.TURNS.get(self.key) is self:
            run_registry.TURNS.pop(self.key, None)
        if error is not None:
            self.ledger.crashed(error)
        else:
            from types import SimpleNamespace
            self.ledger.finish(SimpleNamespace())


@contextmanager
def job_ledger(output_dir: str | Path | None, kind: str, *, phase: str = ""):
    """A long job's ledger for as long as the block runs: a pulse every 20 s,
    `run:end` when it returns, `run:crashed` when it raises. Without an
    `output_dir` (no app to write under) it records nothing."""
    if not output_dir:
        yield None
        return
    try:
        ledger = TurnLedger(output_dir, phase=phase, kind=kind)
    except OSError:                                   # a ledger that cannot be written never stops the job
        yield None
        return
    try:
        yield ledger
    except BaseException as exc:
        ledger.end(exc)
        raise
    else:
        ledger.end()


def with_ledger(output_dir: str | Path | None, kind: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`fn(*args, **kwargs)` inside `job_ledger(output_dir, kind)`: for work
    handed to a thread, so the ledger lives exactly as long as the work does
    (a cancelled request does not stop the thread, and must not end its
    ledger)."""
    with job_ledger(output_dir, kind):
        return fn(*args, **kwargs)


def own_open_ledgers(root: str | Path, *, within_s: float = 86400.0) -> list[Path]:
    """The ledgers this process opened and has not ended (written in the
    last `within_s`): the work a stop of this process would cut off."""
    out: list[Path] = []
    root = Path(root)
    if not root.is_dir():
        return out
    now, me = time.time(), os.getpid()
    for path in root.glob("*/.forge/runs/*.jsonl"):
        try:
            if now - path.stat().st_mtime > within_s:
                continue
            with path.open("r", encoding="utf-8") as fh:
                first = json.loads(fh.readline() or "{}")
            if int(first.get("pid") or 0) != me:
                continue
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 4096))
                tail = fh.read().decode("utf-8", "replace").strip().splitlines()
            last = str(json.loads(tail[-1]).get("event") or "") if tail else ""
        except (OSError, ValueError, TypeError):
            continue
        if last not in ("run:end", "run:crashed"):
            out.append(path)
    return out


def wait_for_own_jobs(root: str | Path, wait_s: float, *, poll_s: float = 2.0) -> list[Path]:
    """Wait until this process's open ledgers have ended, or `wait_s` passes.
    Returns what is still open then.

    A STOP CUT EVERY JOB OFF. Docker gave the backend ten seconds and nothing
    waited for the turn, check or publish under way; 13 checks and 11 turns
    were lost to restarts in a month (forge-v3, 2026-10). The cutover waits
    for them before it stops anything (`deploy/v3-cutover.sh`); this is the
    last, short wait for what started after it looked. What is still open at
    the end is closed by the next start (`run_registry.close_orphaned_ledgers`)
    and said to the person."""
    deadline = time.monotonic() + max(0.0, wait_s)
    open_now = own_open_ledgers(root)
    while open_now and time.monotonic() < deadline:
        time.sleep(poll_s)
        open_now = own_open_ledgers(root)
    return open_now

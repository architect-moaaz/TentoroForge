"""Whatever a heal and someone else do to an app at the same time, nobody's work is lost.

Random sequences over a few files: the heal writes, appends, replaces atomically,
removes, removes folders and renames, while a separate process appends, rewrites,
adds and removes files. Each sequence ends one way: put back (Smith asked), not
proven, applied, or killed and recovered (sometimes mid-write, sometimes with
more work by the other process before the restart). After it, always:

* a line the other process wrote, and did not take away itself, is still there;
* a file the heal removed or changed is back as it was, or named as left with
  its copy from before the heal kept;
* no line of the heal's stays in a file nobody was told about;
* a file nobody touched is as it was.

Each heal step is followed by the heal doing something else, as a real turn does,
so what the step left is recorded before the other process acts (the moment
before that is the one window the record has, and it is left out here).
"""
import asyncio
import contextvars
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from services.learning import events, guard, heal
from services.learning.heal import Outcome

SEQUENCES = int(os.environ.get("FORGE_HEAL_SEQUENCES") or 3000)
#: Seeds are SEED_BASE + n; and with WINDOW, a short random delay between each of the heal's write announcements
#: and the write, in which anyone else (the flusher, another thread) settles what it may.
SEED_BASE = int(os.environ.get("FORGE_HEAL_SEED_BASE") or 0)
WINDOW = bool(os.environ.get("FORGE_HEAL_WINDOW"))
_WINDOW_RND = random.Random(1)
#: With FLUSH_DELAY, the flusher runs every millisecond and is slowed at random points while it settles a file
#: (its stat, its copy, its hash), and the other writer is sometimes a thread of this process instead of the other
#: process. Those choices come from a second generator, so every seed's sequence is the same as without.
FLUSH_DELAY = bool(os.environ.get("FORGE_HEAL_FLUSH_DELAY"))
_FLUSH_RND = random.Random(2)


#: With FLUSH_DELAY, now and then another process appends to a file while the heal's write to it is being copied
#: (by the flusher or at the heal's next step), so that write cannot be told apart (unsure), and the heal may then
#: touch it again.
_SETTLING: dict = {"run": None, "writes": 0}


def _settling_copy(real):
    def copy2(src, dst, **kw):
        out = real(src, dst, **kw)
        run = _SETTLING["run"]
        if run is not None and "last" in Path(dst).parts and _FLUSH_RND.random() < 0.2:  # whoever settles it
            try:
                rel = str(Path(src).relative_to(run.out))
            except ValueError:
                return out
            if Path(src).is_file() and not Path(src).is_symlink():
                line = f"kit-settle-{run.seq}-{_SETTLING['writes']}"
                _SETTLING["writes"] += 1
                subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')",
                                str(src), line], check=True)
                run.theirs.setdefault(rel, set()).add(line)
                run.other_did = True
                run.tainted.add(rel)
        return out
    return copy2


def _slowed(fn):
    def slow(*a, **kw):
        if threading.current_thread().name == "forge-heal-record" and _FLUSH_RND.random() < 0.5:
            time.sleep(_FLUSH_RND.random() * 0.003)
        out = fn(*a, **kw)
        if threading.current_thread().name == "forge-heal-record" and _FLUSH_RND.random() < 0.3:
            time.sleep(_FLUSH_RND.random() * 0.003)
        return out
    return slow


def _window(event, args):
    if event not in guard._EVENTS or guard._TURN.get() is None or getattr(guard._local, "busy", False):
        return
    import time
    time.sleep(_WINDOW_RND.random() * 0.002)
    guard._local.busy = True
    try:
        for g in list(guard._ACTIVE.values()):
            for t in list(g._pending):
                g._flush(t, at_once=True, caller=None)
    finally:
        guard._local.busy = False
FILES = ["src/a.ts", "src/b.ts", "src/c.ts", "src/d/x.ts", "src/d/y.ts", "src/e.ts", "src/d2/x.ts"]
BUILT = ["src/a.ts", "src/b.ts", "src/c.ts", "src/d/x.ts", "src/d/y.ts"]

OTHER = r"""
import json, os, sys
from pathlib import Path
for line in sys.stdin:
    op = json.loads(line)
    p = Path(op["path"])
    did = True
    if op["op"] == "append":
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as fh:
            fh.write(op["line"] + "\n")
    elif op["op"] == "rewrite":
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(op["line"] + "\n")
    elif op["op"] == "remove":
        did = p.is_file()
        if did:
            p.unlink()
    print(json.dumps({"did": did}), flush=True)
"""


def _other_op(op: dict) -> bool:
    """`OTHER`'s operations, done in this process."""
    p, did = Path(op["path"]), True
    if op["op"] == "append":
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as fh:
            fh.write(op["line"] + "\n")
    elif op["op"] == "rewrite":
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(op["line"] + "\n")
    elif op["op"] == "remove":
        did = p.is_file()
        if did:
            p.unlink()
    return did


class _InProcess:
    """A thread of this process writing into the app, outside the heal's turn: nothing of its is the heal's."""

    def do(self, op: str, path: Path, line: str = "") -> bool:
        got: list[bool] = []
        t = threading.Thread(target=lambda: got.append(contextvars.Context().run(
            _other_op, {"op": op, "path": str(path), "line": line})))
        t.start()
        t.join(10)
        return got[0]


class _Other:
    """A separate process writing into the app: nothing of its is the heal's."""

    def __init__(self):
        self.proc = subprocess.Popen([sys.executable, "-c", OTHER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True)

    def do(self, op: str, path: Path, line: str = "") -> bool:
        self.proc.stdin.write(json.dumps({"op": op, "path": str(path), "line": line}) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())["did"]

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def _template(root: Path) -> Path:
    t = root / "template"
    for rel in BUILT:
        (t / rel).parent.mkdir(parents=True, exist_ok=True)
        (t / rel).write_text(f"built {rel}\nline two\nline three\n")
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                 ["add", "-A"], ["commit", "-qm", "built"]):
        subprocess.run(["git", *args], cwd=t, check=True, capture_output=True)
    return t


def _read(p: Path) -> str | None:
    try:
        return p.read_text()
    except (FileNotFoundError, IsADirectoryError):
        return None


def _state(out: Path) -> dict[str, str]:
    return {str(p.relative_to(out)): p.read_text() for p in sorted(out.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(out).parts}


class _Run:
    def __init__(self, out: Path, rnd: random.Random, other: _Other, seq: int):
        self.out, self.rnd, self.other, self.seq, self.n = out, rnd, other, seq, 0
        self.rnd2 = random.Random(-1 - seq)
        self.first: dict[str, str | None] = {}  # what each file held when the heal first touched it
        self.theirs: dict[str, set[str]] = {}  # lines the other process wrote and still has there
        self.other_did = False
        self.tainted: set[str] = set()  # files that hold, or may hold, something the other writer wrote
        self.half: str | None = None  # the file still open to write when the process was killed
        self.log: list[str] = []

    def _touch(self, rels):
        for rel in rels:
            self.first.setdefault(rel, _read(self.out / rel))

    def _line(self, who: str) -> str:
        self.n += 1
        return f"{who}-{self.seq}-{self.n}"

    def heal_step(self, g: guard.Guard):
        r, out = self.rnd, self.out
        kind = r.choice(["write", "append", "atomic", "remove", "rmtree", "rename", "rename_dir", "write"])
        rel = r.choice(FILES)
        p = out / rel
        if kind == "write":
            self._touch([rel])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(self._line("heal") + "\n")
        elif kind == "append":
            self._touch([rel])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text((_read(p) or "") + self._line("heal") + "\n")
        elif kind == "atomic":
            self._touch([rel, rel + ".tmp"])
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = out / (rel + ".tmp")
            tmp.write_text((_read(p) or "") + self._line("heal") + "\n")
            os.replace(tmp, p)
            if rel + ".tmp" in self.tainted:
                self.tainted.add(rel)
        elif kind == "remove" and p.is_file():
            self._touch([rel])
            os.remove(p)
        elif kind == "rmtree":
            d = out / r.choice(["src/d", "src/d2"])
            if d.is_dir():
                self._touch([str(f.relative_to(out)) for f in d.rglob("*") if f.is_file()])
                shutil.rmtree(d)
        elif kind == "rename" and p.is_file():
            to = r.choice([f for f in FILES if f != rel])
            if not (out / to).is_dir():
                self._touch([rel, to])
                (out / to).parent.mkdir(parents=True, exist_ok=True)
                os.rename(p, out / to)
                if rel in self.tainted:
                    self.tainted.add(to)
        elif kind == "rename_dir":
            a, b = r.sample(["src/d", "src/d2"], 2)
            if (out / a).is_dir() and not (out / b).exists():
                moved = [str(f.relative_to(out)) for f in (out / a).rglob("*") if f.is_file()]
                self._touch(moved + [m.replace(a + "/", b + "/", 1) for m in moved])
                os.rename(out / a, out / b)
                self.tainted |= {m.replace(a + "/", b + "/", 1) for m in moved if m in self.tainted}
        self.log.append(f"heal {kind} {rel}")
        os.listdir(out)  # the heal moves on

    def other_step(self):
        r = self.rnd
        rel = r.choice(FILES + ["src/kit.ts", "src/d/kit.ts"])
        p = self.out / rel
        if (self.out / rel).is_dir() or any((self.out / x).is_file() for x in Path(rel).parents if str(x) != "."):
            return
        kind = r.choice(["append", "append", "rewrite", "remove"])
        line = self._line("kit")
        writer = self.other
        if FLUSH_DELAY and self.rnd2.random() < 0.5:
            writer = _InProcess()
        did = writer.do(kind, p, line)
        self.log.append(f"other {kind} {rel} {line} did={did}")
        if did:
            self.other_did = True
            self.tainted.add(rel)
            if kind == "append":
                self.theirs.setdefault(rel, set()).add(line)
            elif kind == "rewrite":
                self.theirs[rel] = {line}
            else:
                self.theirs.pop(rel, None)


def _check_own(run: _Run, built: dict[str, str], why: dict[str, str], ending: str) -> None:
    """THE SECOND RULE. A file nobody else wrote (nor a file the heal moved into it) never keeps the heal's text
    after a heal that was not applied, and is never said to be someone else's. Only a write still under way when
    the process was killed is left as it is, on the safe side."""
    for rel in set(built) | set(run.first):
        if rel in run.tainted or rel == run.half or rel.endswith(".tmp") and rel[:-4] == run.half:
            continue
        text = _read(run.out / rel)
        assert "heal-" not in (text or ""), f"{ending}: the heal's own text stays in {rel}: {text!r}, {why.get(rel)!r}"
        assert "someone else" not in why.get(rel, ""), f"{ending}: {rel}, written by nobody else, is said to be: {why[rel]!r}"


def _check(run: _Run, built: dict[str, str], named: set[str], spare: Path, ending: str) -> int:
    """THE RULE. Every line the other writer still has in a file is in the app, or, only for a file the heal named,
    in one of that file's kept copies that the reason names (its copy from before the heal, what someone else left
    in it, or what they left in it earlier): returns how many lines were found only there. Every file the heal
    touched and did not name is as it was when the heal first touched it. No line of the heal's stays in a file it
    did not name; files nobody touched are as built."""
    out = run.out
    now = _state(out)
    only_kept = 0
    for rel, lines in run.theirs.items():
        held = now.get(rel, "")
        for line in lines:
            if line in held:
                continue
            kept = [_read(spare / where / rel) or "" for where in ("before-the-heal", "theirs")] + [
                _read(e / rel) or "" for e in spare.glob("earlier-*")]
            assert rel in named and any(line in k for k in kept), (
                f"{ending}: the other process's {line} in {rel} is gone ({held!r}), and in no copy the heal named")
            only_kept += 1
    for rel, first in run.first.items():
        if rel.endswith(".tmp") and first is None:
            continue
        if rel in named:
            if first is not None:
                kept = _read(spare / "before-the-heal" / rel)
                assert kept == first, f"{ending}: {rel} left without its copy from before the heal"
        elif rel not in run.theirs:
            assert now.get(rel) == first, f"{ending}: {rel} neither put back nor named: {now.get(rel)!r}"
    for rel, text in now.items():
        if rel not in named:
            assert "heal-" not in text, f"{ending}: the heal's line stays in {rel}, and nobody was told"
    for rel, text in built.items():
        if rel not in run.first and rel not in run.theirs and rel not in named and not run.other_did:
            assert now.get(rel) == text
    return only_kept


def test_random_heals_and_other_writers_never_lose_anyones_work(tmp_path, monkeypatch):
    if FLUSH_DELAY:
        monkeypatch.setattr(guard, "FLUSH_EVERY_S", 0.001)
        for name in ("_stat", "_sha"):
            monkeypatch.setattr(guard, name, _slowed(getattr(guard, name)))
        monkeypatch.setattr(guard.shutil, "copy2", _settling_copy(_slowed(guard.shutil.copy2)))
    if WINDOW and not getattr(_window, "on", False):
        guard._install()  # the guard's hook first
        sys.addaudithook(_window)
        _window.on = True
    template = _template(tmp_path)
    built = _state(template)
    other = _Other()
    told: list[dict] = []
    real_record = events.record

    def record(kind, **kw):
        if kind == "heal.interrupted":
            told.append(kw.get("payload") or {})
        return real_record(kind, **kw)

    monkeypatch.setattr(events, "record", record)

    def proven(passed):
        class P:
            def __init__(self):
                self.passed, self.why = passed, "" if passed else "the failing action still fails with the fix"

            def as_dict(self):
                return {"passed": self.passed}

        return lambda output_dir, batch, patch, **kw: P()

    async def apply(db, project_id, output_dir, batch, patch, proven_, *, why, before, touched, **kw):
        if guard.fingerprint(output_dir, list(touched)) != touched:
            return Outcome(why="changed since the proof")
        commit, said = guard.commit_patch(output_dir, patch, "smith(self-heal): random")
        return Outcome(applied=bool(commit), commit=commit, files=guard.files_of(patch), why=said)

    monkeypatch.setattr(heal, "_apply", apply)
    loop = asyncio.new_event_loop()
    counts: dict[str, int] = {}
    kept_only = {"sequences": 0, "lines": 0}  # their lines found only in a named kept copy
    unsure = {"left_unsure": 0, "touched_again": 0}  # sequences with an unsure file, and one the heal touched again
    try:
        only = [int(x) for x in os.environ.get("FORGE_HEAL_ONLY", "").split(",") if x.strip()]
        for seq in only or range(SEQUENCES):
            rnd = random.Random(SEED_BASE + seq)
            out = tmp_path / f"app-{seq}"
            shutil.copytree(template, out, symlinks=True)
            run = _Run(out, rnd, other, seq)
            _SETTLING["run"] = run
            ending = rnd.choice(["put_back", "not_proven", "applied", "killed", "killed_mid_write"])
            g = guard.Guard.take(out)
            half = None
            with g.recording("smith"):
                for _ in range(rnd.randint(1, 8)):
                    if rnd.random() < 0.6:
                        run.heal_step(g)
                    else:
                        run.other_step()
                if ending == "killed_mid_write":
                    rel = rnd.choice(FILES)
                    if not (out / rel).is_dir():
                        run._touch([rel])
                        (out / rel).parent.mkdir(parents=True, exist_ok=True)
                        run.half = rel
                        half = open(out / rel, "a")
                        half.write("heal-partial\n")
                        half.flush()
            _SETTLING["run"] = None  # the flusher has stopped
            gid = g.id
            spare = events.home() / "interrupted" / gid
            if any(rec.get("unsure") for rec in g.record.values()):
                unsure["left_unsure"] += 1
            if any(rec.get("moved") == "unsure" for rec in g.record.values()):
                unsure["touched_again"] += 1
            if ending.startswith("killed"):
                g.close(keep=True)  # the process is gone: what it held open stays half written
                for _ in range(rnd.randint(0, 2)):
                    run.other_step()  # someone works on before the restart
                told.clear()
                guard.recover(out)
                if half is not None:
                    half.close()
                named, why = set(), {}
                for payload in told:
                    for part in ("not_put_back", "put_back_to_what_others_left"):
                        why.update(payload.get(part) or {})
                named = set(why)
            elif ending == "put_back":
                heal.put_back(g)
                named, why = set(g.left_why), dict(g.left_why)
                g.close()
            else:
                monkeypatch.setattr(heal, "_prove", proven(ending == "applied"))
                before = _state(out)
                head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True, text=True).stdout
                result = loop.run_until_complete(heal.prove_and_apply(None, None, str(out), [{}], g, why="random"))
                named, why = set(g.left_why), dict(g.left_why)
                g.close()
                if ending == "applied" and not run.other_did and not g.others and not g.later:
                    if result.applied:
                        assert _state(out) == before, "an applied heal leaves the app as the heal made it"
                        assert not subprocess.run(["git", "status", "--porcelain"], cwd=out, capture_output=True,
                                                  text=True).stdout.strip(), "and all of it is in the commit"
                        counts["applied"] = counts.get("applied", 0) + 1
                        shutil.rmtree(out)
                        continue
                    assert result.why in ("no fix produced",) or "never been committed" in result.why, result.why
                if result.applied:
                    # Someone else worked meanwhile, but nothing of theirs is left changed: applied, and every line
                    # of theirs still there, and the commit holds only what the heal touched.
                    assert set(result.files) <= set(run.first), (seq, result.files, run.log)
                    for rel, lines in run.theirs.items():
                        assert all(line in (_read(out / rel) or "") for line in lines), (seq, rel, run.log)
                    counts["applied_beside_others"] = counts.get("applied_beside_others", 0) + 1
                    shutil.rmtree(out)
                    continue
                assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=out, capture_output=True,
                                      text=True).stdout == head
            counts[ending] = counts.get(ending, 0) + 1
            try:
                found = _check(run, built, named, spare, f"seq {seq} ({ending})")
                _check_own(run, built, why, f"seq {seq} ({ending})")
                if found:
                    kept_only["sequences"] += 1
                    kept_only["lines"] += found
            except AssertionError:
                print("seq", seq, "ending", ending, "named", sorted(named), "\n  " + "\n  ".join(run.log))
                for root in (out, spare, guard.home()):
                    for f in sorted(root.rglob("*")) if root.exists() else []:
                        if f.is_file() and ".git" not in f.parts:
                            print("  holds:", f, repr(f.read_text(errors="replace")[:200]))
                raise
            shutil.rmtree(out)
    finally:
        loop.close()
        other.close()
    assert not list(guard.home().iterdir()) if guard.home().exists() else True
    print("seeds", SEED_BASE, "to", SEED_BASE + SEQUENCES - 1, "window" if WINDOW else "",
          "flush delay" if FLUSH_DELAY else "", "sequences by ending:",
          counts, "their lines only in a named kept copy:", kept_only, "unsure:", unsure,
          "writes during the flusher's copy:", _SETTLING["writes"])
    assert sum(counts.values()) == (len(os.environ["FORGE_HEAL_ONLY"].split(",")) if os.environ.get("FORGE_HEAL_ONLY")
                                    else SEQUENCES)

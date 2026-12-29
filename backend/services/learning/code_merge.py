"""The reviewer merges a low-risk Forge code PR, deploys it in stages, and takes it back out (plan §9A).

Only pull requests learning opened are considered (their branch starts with
`learning/`), never a person's. Anything touching one of the five areas the
owner keeps (sign-in and permissions, tenancy, payments, Forge's own
migrations, secrets) is sent to the owner and never merged here, whatever else
holds. Every other PR is merged only when all of these hold:

1. the full CI suite passed;
2. the replay library passes: no lesson in force has a failing replay;
3. a second, independent code review found nothing;
4. the public-repository scan finds no organisation's name or slug;
5. a staged deploy is set up (canary, then all), each stage checked for health.

After the merge, the canary deploy is checked; then all. A stage that is not
healthy reverts the merge and deploys again. Each step is a review the super
admin sees, with what it checked.

The outside world is reached only through a `Runner`. `GhRunner` uses the `gh`
command and two commands the operator sets: `FORGE_LEARNING_DEPLOY_CMD`
(`{stage}` is replaced by canary or all) and `FORGE_LEARNING_HEALTH_CMD`
(exit 0 when healthy). With no deploy command, condition 5 cannot hold, and
the PR waits for the owner.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

logger = logging.getLogger(__name__)

BRANCH_PREFIX = "learning/"

#: Paths that are always one of the five areas, whatever the diff says.
AREA_PATHS = {
    "sign_in_and_permissions": re.compile(r"(^|/)(auth|sso|permissions?|org_access|roles?|grants?)[^/]*(/|\.py$|\.ts)"),
    "tenancy": re.compile(r"(tenan|ownership|member_scope|row_level)", re.I),
    "payments": re.compile(r"(^|/)(payments?|billing|gateways?|checkout)(/|_|\.)", re.I),
    "forge_migrations": re.compile(r"(^|/)alembic/"),
    "secrets": re.compile(r"(secret|\.env|encrypt|credential|keys?\.py)", re.I),
}


class Runner(Protocol):
    def pr(self, number: int) -> dict[str, Any]: ...
    def open_prs(self) -> list[int]: ...
    def checks(self, number: int) -> str: ...
    def merge(self, number: int) -> str: ...
    def revert(self, merge_commit: str, why: str) -> bool: ...
    def can_deploy(self) -> bool: ...
    def deploy(self, stage: str) -> tuple[bool, str]: ...
    def healthy(self, stage: str) -> tuple[bool, str]: ...


def _run(cmd: list[str] | str, *, shell: bool = False, timeout: int = 1800) -> tuple[int, str]:
    p = subprocess.run(cmd, shell=shell, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


@dataclass
class GhRunner:
    repo: str = field(default_factory=lambda: os.environ.get("FORGE_LEARNING_REPO", ""))
    deploy_cmd: str = field(default_factory=lambda: os.environ.get("FORGE_LEARNING_DEPLOY_CMD", ""))
    health_cmd: str = field(default_factory=lambda: os.environ.get("FORGE_LEARNING_HEALTH_CMD", ""))

    def _gh(self, *args: str) -> tuple[int, str]:
        return _run(["gh", *args, *(["--repo", self.repo] if self.repo else [])])

    def pr(self, number: int) -> dict[str, Any]:
        code, out = self._gh("pr", "view", str(number), "--json", "number,title,body,headRefName,files,state")
        if code != 0:
            raise RuntimeError(out[:300])
        doc = json.loads(out)
        _c, diff = self._gh("pr", "diff", str(number))
        return {"number": doc["number"], "title": doc.get("title") or "", "body": doc.get("body") or "",
                "branch": doc.get("headRefName") or "", "state": doc.get("state"),
                "files": [f.get("path") for f in doc.get("files") or []], "diff": diff}

    def open_prs(self) -> list[int]:
        code, out = self._gh("pr", "list", "--state", "open", "--json", "number,headRefName", "--limit", "100")
        if code != 0:
            return []
        return [int(p["number"]) for p in json.loads(out or "[]")
                if str(p.get("headRefName") or "").startswith(BRANCH_PREFIX)]

    def checks(self, number: int) -> str:
        code, out = self._gh("pr", "checks", str(number))
        if "pending" in out.lower() or "in_progress" in out.lower():
            return "pending"
        return "passed" if code == 0 else "failed"

    def merge(self, number: int) -> str:
        code, out = self._gh("pr", "merge", str(number), "--squash", "--delete-branch")
        if code != 0:
            raise RuntimeError(out[:300])
        _c, sha = self._gh("pr", "view", str(number), "--json", "mergeCommit", "-q", ".mergeCommit.oid")
        return sha.strip()

    def revert(self, merge_commit: str, why: str) -> bool:
        branch = f"{BRANCH_PREFIX}revert-{merge_commit[:8]}"
        steps = [["git", "fetch", "origin"], ["git", "switch", "-c", branch, "origin/HEAD"],
                 ["git", "revert", "--no-edit", merge_commit], ["git", "push", "-u", "origin", branch]]
        for step in steps:
            if _run(step)[0] != 0:
                return False
        code, _ = self._gh("pr", "create", "--head", branch, "--title", f"Revert {merge_commit[:8]}", "--body", why)
        return code == 0

    def can_deploy(self) -> bool:
        return bool(self.deploy_cmd and self.health_cmd)

    def deploy(self, stage: str) -> tuple[bool, str]:
        code, out = _run(self.deploy_cmd.replace("{stage}", shlex.quote(stage)), shell=True)
        return code == 0, out[-500:]

    def healthy(self, stage: str) -> tuple[bool, str]:
        code, out = _run(self.health_cmd.replace("{stage}", shlex.quote(stage)), shell=True, timeout=600)
        return code == 0, out[-500:]


def areas(pr: dict[str, Any]) -> list[str]:
    """Which of the five owner areas a PR touches: by its paths, then by what its diff says."""
    from services.learning.reviewer import owner_areas_touched

    found = {name for name, rx in AREA_PATHS.items() for path in pr.get("files") or [] if rx.search(path or "")}
    added = "\n".join(line[1:] for line in (pr.get("diff") or "").splitlines()
                      if line.startswith("+") and not line.startswith("+++"))
    found |= set(owner_areas_touched(added))
    return sorted(found)


def second_review_by_model(pr: dict[str, Any]) -> dict[str, Any]:
    """An independent read of the diff, the kind run on pull requests today."""
    from services.learning.reviewer import REVIEWER_MODEL
    from services.llm_client import complete

    try:
        raw = complete(model=REVIEWER_MODEL, max_tokens=1500, content=(
            "Review this pull request for correctness bugs only: anything that would make Forge or a generated "
            "app behave wrongly. Reply with JSON only: {\"findings\": [{\"file\": \"...\", \"problem\": \"...\"}]}"
            " — an empty list when you find nothing.\n\n" + (pr.get("diff") or "")[:60_000]))
        m = re.search(r"\{.*\}", str(raw or ""), re.S)
        return json.loads(m.group(0)) if m else {"findings": [{"problem": "the review gave no answer"}]}
    except Exception as exc:  # noqa: BLE001
        return {"findings": [{"problem": f"the review could not run: {exc}"}]}


async def _names(db) -> list[str]:
    """Every organisation's and app's name and slug: none may reach the public repository."""
    from services.learning.overlays import known_names

    return [n for n in await known_names(db) if len(str(n)) >= 3]


async def _replay_is_clean(db) -> tuple[bool, str]:
    from services.learning import releases, replay

    bad = []
    for lesson, _version in await releases.in_force(db):
        r = await replay.result_for(db, lesson.id)
        if r.get("cases") and (r.get("passed") != r.get("cases") or (r.get("library") or {}).get("regressions")):
            bad.append(lesson.id)
    return (not bad), (f"failing: {', '.join(bad)}" if bad else "every lesson in force passes its replay")


async def _record(db, number: int, stage: str, decision: str, reasons: str, checked: list[dict[str, Any]],
                  *, sent: str | None = None, extra: dict[str, Any] | None = None) -> Any:
    from models.learning import LearningReview

    row = LearningReview(lesson_id=None, version=None, stage=stage, decision=decision, confidence=1.0,
                         relied_on={"pr": number, **(extra or {})}, checked=checked, hard_rules=[],
                         reasons=reasons, model=None, by="reviewer", sent_to_owner=bool(sent), why_sent=sent)
    db.add(row)
    await db.flush()
    return row


async def consider(db, number: int, *, runner: Runner | None = None,
                   second_review: Callable[[dict[str, Any]], dict[str, Any]] = second_review_by_model
                   ) -> dict[str, Any]:
    """One learning PR: to the owner, left waiting, or merged, deployed in stages, and rolled back if it hurts."""
    from services.learning import events
    from services.learning.hard_rules import names_in

    runner = runner or GhRunner()
    pr = runner.pr(number)
    if not str(pr.get("branch") or "").startswith(BRANCH_PREFIX):
        return {"pr": number, "decision": "not_ours", "why": "only pull requests learning opened are considered"}
    touched = areas(pr)
    if touched:
        await _record(db, number, "code_merge", "to_owner", f"It touches {', '.join(touched)}: yours to merge.",
                      [{"item": "outside the five areas", "passed": False}], sent="sensitive_area",
                      extra={"areas": touched})
        return {"pr": number, "decision": "to_owner", "areas": touched}

    checked = []
    ci = runner.checks(number)
    checked.append({"item": "full CI passed", "passed": ci == "passed", "detail": ci})
    ok, said = await _replay_is_clean(db)
    checked.append({"item": "replay library passes", "passed": ok, "detail": said})
    review = second_review(pr)
    findings = list(review.get("findings") or [])
    checked.append({"item": "second review found nothing", "passed": not findings,
                    "detail": "; ".join(str(f.get("problem") or f) for f in findings[:3])})
    leaked = names_in(" ".join([pr.get("title") or "", pr.get("body") or "", pr.get("diff") or ""]), await _names(db))
    checked.append({"item": "no organisation named", "passed": not leaked,
                    "detail": f"{len(leaked)} name(s) found" if leaked else ""})
    checked.append({"item": "a staged deploy is set up", "passed": runner.can_deploy()})
    if not all(c["passed"] for c in checked):
        waiting = ci == "pending" and all(c["passed"] for c in checked if c["item"] != "full CI passed")
        decision = "hold" if waiting else "to_owner"
        missing = ", ".join(c["item"] for c in checked if not c["passed"])
        await _record(db, number, "code_merge", decision,
                      ("Waiting for CI." if waiting else f"Not merged: {missing}. Yours to look at."), checked,
                      sent=None if waiting else "merge_bar_not_met")
        return {"pr": number, "decision": decision, "checked": checked}

    sha = runner.merge(number)
    await _record(db, number, "code_merge", "merged", "Every condition held; merged.", checked, extra={"commit": sha})
    events.record("forge.pr", outcome="accepted", payload={"pr": number, "commit": sha, "by": "reviewer",
                                                           "files": (pr.get("files") or [])[:40]})
    for stage in ("canary", "all"):
        deployed, said = runner.deploy(stage)
        healthy, health = runner.healthy(stage) if deployed else (False, said)
        await _record(db, number, f"deploy_{stage}", "go_on" if healthy else "roll_back",
                      f"Deployed to {stage} and healthy." if healthy else f"Not healthy at {stage}: {health[:300]}",
                      [{"item": f"deployed to {stage}", "passed": deployed}, {"item": "healthy", "passed": healthy}],
                      extra={"commit": sha})
        if not healthy:
            reverted = runner.revert(sha, f"Rolled back: not healthy at {stage}.")
            redeployed = runner.deploy("all")[0] if reverted else False
            await _record(db, number, "rolled_back", "roll_back",
                          f"Rolled back on its own at {stage}" + ("" if reverted else "; the revert did not apply, "
                                                                   "so it needs you"),
                          [{"item": "reverted", "passed": reverted}, {"item": "redeployed", "passed": redeployed}],
                          sent=None if reverted else "rollback_failed", extra={"commit": sha})
            events.record("forge.post_merge_bug", outcome="rolled_back",
                          payload={"pr": number, "commit": sha, "stage": stage, "files": (pr.get("files") or [])[:40]})
            return {"pr": number, "decision": "rolled_back", "stage": stage, "reverted": reverted}
    return {"pr": number, "decision": "merged_and_deployed", "commit": sha}


async def consider_open(db, *, runner: Runner | None = None,
                        second_review: Callable[[dict[str, Any]], dict[str, Any]] = second_review_by_model
                        ) -> list[dict[str, Any]]:
    """Daily: every open learning PR not yet decided. One waiting for CI is looked at again."""
    import shutil

    from sqlalchemy import select

    from models.learning import LearningReview

    if runner is None:
        if not shutil.which("gh"):
            return []
        runner = GhRunner()
    decided = set()
    for r in (await db.execute(select(LearningReview).where(LearningReview.stage == "code_merge"))).scalars():
        if r.decision != "hold":
            decided.add(int((r.relied_on or {}).get("pr") or 0))
    out = []
    for number in runner.open_prs():
        if number in decided:
            continue
        try:
            out.append(await consider(db, number, runner=runner, second_review=second_review))
        except Exception as exc:  # noqa: BLE001 — one PR never stops the others
            logger.warning("[learning] PR %s not considered: %s", number, exc)
    return out

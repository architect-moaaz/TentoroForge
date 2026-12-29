"""New lessons reach a few apps first. A release that makes builds worse there
stops on its own and its lessons are paused. The reviewer merges only learning's
own low-risk Forge PRs, deploys them in stages and takes them back out when a
stage is unhealthy; anything in the five owner areas goes to the owner. A new
model re-proves the skill lessons. A setting can be tried on a share of builds.
Forge reads its own history for fixes that followed a merge."""
import json
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.learning import code_merge, events, releases

NOW = datetime.now(timezone.utc)


async def _in_force(db, n: int, statement: str, *, rung="skill", agents=("page_design",)):
    from services.learning import lessons

    lesson, version = await lessons.create(db, lessons.Draft(
        statement=statement, cause="seen in three apps", components=["pages"], rung=rung,
        scope={"level": "platform"}, carrier={"kind": "skill", "agents": list(agents), "body": statement}))
    lesson.status, lesson.in_force_at = "in_force", NOW
    await db.flush()
    return lesson


def test_an_app_gets_the_staged_release_only_while_its_stage_includes_it():
    events.set_current_release(5, rollout="canary", orgs=["o-canary"], stable=4, share=0.0)
    assert events.release_for("o-canary", "p1") == 5
    assert events.release_for("o-other", "p1") == 4
    events.set_current_release(5, rollout="orgs", orgs=[], stable=4, share=1.0)
    assert events.release_for("o-other", "p1") == 5
    events.set_current_release(5)
    assert events.release_for("o-other", "p1") == 5


@pytest.mark.asyncio
async def test_a_release_that_makes_builds_worse_in_canary_stops_on_its_own(test_db):
    from database import async_session
    from models.learning import LearningEvent, LearningLesson, LearningReview
    from services.learning import rollout

    async with async_session() as db:
        await _in_force(db, 1, "Every page says what it is for in its first line.")
        first = await releases.build(db)
        assert first.rollout == "canary"  # a new lesson is staged, even the first
        first.rollout = "all"  # it went through its stages
        events.set_current_release(first.id)
        stable = first.id
        new = await _in_force(db, 2, "Every list shows twelve rows at most.")
        staged = await releases.build(db)
        assert staged.rollout == "canary" and events._published()["stable"] == stable
        at = datetime.now(timezone.utc) + timedelta(minutes=1)
        for i in range(6):  # canary builds fail; stable builds pass
            db.add(LearningEvent(at=at, kind="build.run", outcome="failed", release_id=staged.id,
                                 payload={"run": f"c{i}", "end": "run:end"}))
            db.add(LearningEvent(at=at, kind="build.run", outcome="ok", release_id=stable,
                                 payload={"run": f"s{i}", "end": "run:end"}))
        await db.commit()
        out = await rollout.advance(db, now=at + timedelta(hours=1))
        assert out["decision"] == "roll_back" and "failed builds rose" in out["why"]
        assert out["paused"] == [new.id]
        assert events.current_release() == stable and events._published()["rollout"] == "all"
        assert (await db.get(LearningLesson, new.id)).status == "paused"
        [call] = [r for r in (await db.execute(__import__("sqlalchemy").select(LearningReview))).scalars()
                  if r.stage == "canary" and r.decision == "roll_back"]
        assert call.by == "watcher" and call.release_id == staged.id
        # Nothing new to stage: the next release goes to everyone with the paused lesson left out.
        again = await releases.build(db)
        assert again.rollout == "all" and new.id not in {e["lesson"] for e in again.entries}


@pytest.mark.asyncio
async def test_a_healthy_stage_goes_on_after_its_hours_and_builds(test_db):
    from database import async_session
    from models.learning import LearningEvent
    from services.learning import rollout

    async with async_session() as db:
        await _in_force(db, 1, "Every page says what it is for in its first line.")
        staged = await releases.build(db)
        at = datetime.now(timezone.utc) + timedelta(minutes=1)
        for i in range(rollout.MIN_BUILDS):
            db.add(LearningEvent(at=at, kind="build.run", outcome="ok", release_id=staged.id,
                                 payload={"run": f"c{i}", "end": "run:end"}))
        await db.commit()
        assert (await rollout.advance(db, now=at + timedelta(hours=1)))["decision"] == "waiting"
        out = await rollout.advance(db, now=at + timedelta(hours=rollout.MIN_HOURS + 1))
        assert out["decision"] == "go_on" and events._published()["rollout"] == "orgs"


class _Runner:
    """Stands in for gh, the deploy and the health check."""

    def __init__(self, pr: dict, *, healthy=("canary", "all"), ci="passed", deploy=True):
        self._pr, self.healthy_at, self.ci, self.deploy_ok = pr, set(healthy), ci, deploy
        self.merged, self.deployed, self.reverted = [], [], []

    def open_prs(self):
        return [self._pr["number"]]

    def pr(self, number):
        return self._pr

    def checks(self, number):
        return self.ci

    def merge(self, number):
        self.merged.append(number)
        return "abc123def456"

    def revert(self, sha, why):
        self.reverted.append(sha)
        return True

    def can_deploy(self):
        return self.deploy_ok

    def deploy(self, stage):
        self.deployed.append(stage)
        return True, "deployed"

    def healthy(self, stage):
        return (stage in self.healthy_at), ("ok" if stage in self.healthy_at else "500 on /health")


LOW_RISK = {"number": 7, "title": "A check that every page is reachable", "body": "From a pattern in many apps.",
            "branch": "learning/l-0001-reachable-pages",
            "files": ["backend/services/blueprint/checks/reachable.py", "backend/tests/test_reachable.py"],
            "diff": "+++ b/backend/services/blueprint/checks/reachable.py\n+def unreachable(pages, nav):\n"
                    "+    return [p for p in pages if p not in nav]\n"}


def _nothing_found(pr):
    return {"findings": []}


@pytest.mark.asyncio
async def test_a_low_risk_pr_is_merged_deployed_in_stages_and_rolled_back_on_a_regression(test_db):
    from database import async_session

    async with async_session() as db:
        good = _Runner(LOW_RISK)
        out = await code_merge.consider(db, 7, runner=good, second_review=_nothing_found)
        assert out["decision"] == "merged_and_deployed" and good.deployed == ["canary", "all"]

        bad = _Runner({**LOW_RISK, "number": 8}, healthy=())
        out = await code_merge.consider(db, 8, runner=bad, second_review=_nothing_found)
        assert out == {"pr": 8, "decision": "rolled_back", "stage": "canary", "reverted": True}
        assert bad.merged == [8] and bad.reverted == ["abc123def456"] and bad.deployed == ["canary", "all"]


@pytest.mark.asyncio
async def test_a_pr_in_an_owner_area_is_never_merged(test_db):
    from database import async_session

    sensitive = [
        {**LOW_RISK, "files": ["backend/auth/sso.py"]},
        {**LOW_RISK, "files": ["backend/alembic/versions/x1_add.py"]},
        {**LOW_RISK, "files": ["backend/services/payments/refunds.py"]},
        {**LOW_RISK, "diff": LOW_RISK["diff"] + "+    token = settings.api_key\n"},
        {**LOW_RISK, "diff": LOW_RISK["diff"] + "+    check the tenant before reading\n"},
    ]
    async with async_session() as db:
        for pr in sensitive:
            runner = _Runner(pr)
            out = await code_merge.consider(db, 7, runner=runner, second_review=_nothing_found)
            assert out["decision"] == "to_owner" and out["areas"], pr
            assert runner.merged == [] and runner.deployed == []


@pytest.mark.asyncio
async def test_without_every_condition_it_waits_or_goes_to_the_owner(test_db):
    from database import async_session

    async with async_session() as db:
        pending = _Runner(LOW_RISK, ci="pending")
        assert (await code_merge.consider(db, 7, runner=pending, second_review=_nothing_found))["decision"] == "hold"
        no_deploy = _Runner(LOW_RISK, deploy=False)
        assert (await code_merge.consider(db, 7, runner=no_deploy, second_review=_nothing_found))["decision"] \
            == "to_owner"
        found = _Runner(LOW_RISK)
        out = await code_merge.consider(db, 7, runner=found,
                                        second_review=lambda pr: {"findings": [{"problem": "off by one"}]})
        assert out["decision"] == "to_owner" and found.merged == []
        person = _Runner({**LOW_RISK, "branch": "feature/someones-work"})
        assert (await code_merge.consider(db, 7, runner=person))["decision"] == "not_ours"


@pytest.mark.asyncio
async def test_a_new_model_re_proves_the_skill_lessons_and_pauses_one_that_fails(test_db, monkeypatch):
    from database import async_session
    from models.learning import LearningLesson
    from services.blueprint import executors
    from services.learning import replay, retire

    async with async_session() as db:
        keeps = await _in_force(db, 1, "Every list says how many rows it holds.")
        fails = await _in_force(db, 2, "Every form names the record it writes.")
        await db.commit()
        assert retire.model_changed() is None  # the first look only records the models
        monkeypatch.setattr(executors, "AGENT_MODEL", "claude-next-model")

        async def fake_run(db, shown, *, use_model, judge, now):
            ok = shown["id"] != fails.id
            return {"replay": {"cases": 2, "passed": 2 if ok else 1, "not_run": 0},
                    "library": {"run": 1, "regressions": 0, "not_run": 0}}

        monkeypatch.setattr(replay, "run", fake_run)
        out = await retire.weekly(db, use_model=False)
        assert out["paused_after_model"] == 1
        assert (await db.get(LearningLesson, fails.id)).status == "paused"
        assert (await db.get(LearningLesson, keeps.id)).status == "in_force"
        assert retire.model_changed() is None  # proved on this model now


@pytest.mark.asyncio
async def test_a_lesson_nobody_was_handed_for_ninety_days_is_retired(test_db):
    from database import async_session
    from models.learning import LearningLesson
    from services.learning import retire

    async with async_session() as db:
        old = await _in_force(db, 1, "Every chart names its unit.")
        old.in_force_at = NOW - timedelta(days=120)
        retire.model_changed()
        await db.commit()
        assert (await retire.weekly(db, use_model=False))["unused"] == 1
        assert (await db.get(LearningLesson, old.id)).status == "retired"


@pytest.mark.asyncio
async def test_a_setting_is_tried_on_a_share_of_builds_and_the_better_arm_kept(test_db, tmp_path):
    from dataclasses import dataclass

    from database import async_session
    from models.learning import LearningEvent
    from services.learning import experiments

    async with async_session() as db:
        row = await experiments.start(db, "node:page_design.model",
                                      [{"name": "today", "value": "model-a"}, {"name": "try", "value": "model-b"}],
                                      share=1.0, min_runs=3)
        await db.commit()

        @dataclass
        class Client:
            model: str = "model-a"

        app = tmp_path / "app"
        (app / ".forge" / "knowledge").mkdir(parents=True)
        runs = {"today": [], "try": []}
        for i in range(40):
            (app / ".forge" / "knowledge" / "release.json").write_text(json.dumps({"run": f"r{i}"}))
            tuned = experiments.tune(Client(), "page_design", "page_designer", app)
            runs["try" if tuned.model == "model-b" else "today"].append(f"r{i}")
        assert len(runs["today"]) >= 3 and len(runs["try"]) >= 3
        assert experiments.tune(Client(), "data_model", "data_modeler", app).model == "model-a"  # not governed
        await events.flush(db)
        at = datetime.now(timezone.utc) + timedelta(minutes=1)
        for arm, rs in runs.items():
            for r in rs:
                db.add(LearningEvent(at=at, kind="build.run", outcome="ok", payload={"run": r, "end": "run:end"}))
                for _ in range(4 if arm == "today" else 1):
                    db.add(LearningEvent(at=at, kind="build.repair", node="page_design:PAGE-1",
                                         payload={"run": r}))
        await db.commit()
        out = await experiments.conclude(db)
        assert out["won"] == 1 and row.result["winner"] == "try"
        # Kept for every build after, in the experiment or not.
        (app / ".forge" / "knowledge" / "release.json").write_text(json.dumps({"run": "later"}))
        assert experiments.tune(Client(), "page_design", "page_designer", app).model == "model-b"


def test_forge_reads_the_fixes_that_followed_its_own_merges(tmp_path):
    from services.learning import forge_dev

    repo = tmp_path / "forge"
    repo.mkdir()

    def git(*a, at=None):
        env = {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at} if at else {}
        import os

        subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env={**os.environ, **env})

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    f = repo / "backend" / "services" / "blueprint" / "pages.py"
    f.parent.mkdir(parents=True)
    f.write_text("a = 1\n")
    day = (NOW - timedelta(days=5)).isoformat()
    git("add", "-A"), git("commit", "-qm", "start", at=day)
    git("switch", "-qc", "feature")
    f.write_text("a = 2\n")
    git("commit", "-qam", "change pages", at=day)
    git("switch", "-q", "main")
    git("merge", "--no-ff", "-q", "-m", "Merge pull request #12 from someone/feature", "feature",
        at=(NOW - timedelta(days=4)).isoformat())
    f.write_text("a = 3\n")
    git("commit", "-qam", "Fix the pages step after the merge", at=(NOW - timedelta(days=2)).isoformat())
    out = forge_dev.read(repo=repo)
    assert out == {"prs": 1, "post_merge_bugs": 1}
    assert forge_dev.read(repo=repo) == {"prs": 0, "post_merge_bugs": 0}  # read once
    assert forge_dev.part_of("backend/services/blueprint/pages.py") == "backend/services/blueprint"

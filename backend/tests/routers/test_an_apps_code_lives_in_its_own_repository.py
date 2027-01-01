"""Code & Git (2027-01-01): an app's code lives in its organisation's own GitHub repository.

An admin connects the organisation's GitHub (a personal access token here; the platform's GitHub App the same way)
and links the app to a repository, new or existing. Every Forge commit is pushed to the `forge` branch and one pull
request into the default branch is kept open with what changed and who changed it. A person's commit on the default
branch comes back into the app, the files it changed kept by hand so writing the app out again does not undo them; a
file both sides changed is reported, not overwritten. A publish can be made from any commit, exactly its files, the
app's folder left as it is. The token is never in the app's repo, a log line or an answer.

GitHub is a fake here (`FakeGitHub`), and its repositories are bare repos in a temporary folder: nothing leaves the
machine.
"""
from __future__ import annotations

import json
import logging
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from main import app
from services.git_repos import background, connections
from services.git_repos import github as gh
from services.git_repos import remote as R

pytestmark = pytest.mark.asyncio

TOKEN = "github_pat_11ACME0000corner0shop0token0abcd1234"


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


class FakeGitHub:
    """What Forge asks of GitHub, answered from bare repos under `root`."""

    def __init__(self, root: Path, token: str = TOKEN):
        self.root, self.token = root, token
        self.pulls: dict[str, list[dict]] = {}
        self.down = False

    def _repo_dir(self, full: str) -> Path:
        return self.root / f"{full}.git"

    def _check(self):
        if self.down:
            raise gh.GitHubError("GitHub could not be reached (ConnectError).")

    def me(self):
        self._check()
        return {"login": "acme-dev"}

    def make_bare(self, full: str) -> Path:
        d = self._repo_dir(full)
        d.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--quiet", "--bare", "-b", "main", str(d)], check=True)
        return d

    def _repo(self, full: str) -> gh.Repo:
        return gh.Repo(full_name=full, default_branch="main", html_url=f"https://github.com/{full}",
                       clone_url=str(self._repo_dir(full)))

    def get_repo(self, full):
        self._check()
        if not self._repo_dir(full).is_dir():
            raise gh.GitHubError("GitHub does not show this repository to the token", 404)
        return self._repo(full)

    def create_repo(self, owner, name, **_):
        self._check()
        self.make_bare(f"{owner}/{name}")
        return self._repo(f"{owner}/{name}")

    def clone_url(self, full):
        # Down, GitHub's git answers no more than its API does.
        return str(self.root / "unreachable" / f"{full}.git") if self.down else str(self._repo_dir(full))

    def list_pulls(self, full, *, head, base, state="open"):
        self._check()
        return [p for p in self.pulls.get(full, []) if p["head"] == head and p["base"] == base and p["state"] == state]

    def open_pull(self, full, *, head, base, title, body):
        self._check()
        n = sum(len(v) for v in self.pulls.values()) + 1
        pr = {"number": n, "head": head, "base": base, "title": title, "body": body, "state": "open",
              "html_url": f"https://github.com/{full}/pull/{n}"}
        self.pulls.setdefault(full, []).append(pr)
        return pr

    def update_pull(self, full, number, *, title=None, body=None):
        self._check()
        pr = next(p for p in self.pulls[full] if p["number"] == number)
        if body is not None:
            pr["body"] = body
        return pr


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch, tmp_path):
    for k, v in {"GIT_AUTHOR_NAME": "Forge Test", "GIT_AUTHOR_EMAIL": "forge@example.com",
                 "GIT_COMMITTER_NAME": "Forge Test", "GIT_COMMITTER_EMAIL": "forge@example.com",
                 "GIT_CONFIG_GLOBAL": str(tmp_path / "no-global-gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "a-test-secret-of-enough-length")


@pytest.fixture
def github(tmp_path, monkeypatch):
    fake = FakeGitHub(tmp_path / "github")
    monkeypatch.setattr(connections, "make_client", lambda token: fake)
    return fake


@pytest.fixture
def pushes(monkeypatch):
    """The background push is asked for, not run: the tests push when they say so."""
    asked: list[str] = []
    monkeypatch.setattr(background, "schedule", lambda folder: asked.append(str(folder)) or True)
    return asked


async def _commit(folder: Path, files: dict[str, str], message: str, actor: str = "smith") -> str:
    from services.git_service import git_commit
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text)
    sha = await git_commit(str(folder), message, actor=actor, paths=list(files))
    assert sha
    return sha


async def _app(org_id: str, owner_id: str, root: Path, short: str) -> tuple[str, Path]:
    from database import async_session
    from models.project import Project
    from services.git_service import git_init
    folder = root / short
    folder.mkdir(parents=True)
    await git_init(str(folder))
    await _commit(folder, {".gitignore": "node_modules/\n.next/\n.env\n", "app/package.json": "{}\n",
                           "app/src/app/page.tsx": "export default function Home() { return <h1>Corner Shop</h1>; }\n",
                           "app/src/lib/engine.ts": "export const engine = 1;\n"},
                  "build: Corner Shop", actor="generator")
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name="Corner Shop", output_dir=str(folder)))
        await db.commit()
    return str(pid), folder


@pytest_asyncio.fixture
async def shop(auth_client, org_id, tmp_path, github, pushes):
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    pid, folder = await _app(org_id, me, tmp_path / "apps", "cornershop1")
    r = await auth_client.put(f"/api/orgs/{org_id}/git/github", json={"token": TOKEN, "account": "acme"})
    assert r.status_code == 200, r.text
    pushes.clear()
    return SimpleNamespace(id=pid, folder=folder, org=org_id, base=f"/api/projects/{pid}/git")


def _hand_edit(github: FakeGitHub, tmp_path: Path, full: str, files: dict[str, str], message: str) -> str:
    """A person's commit on the default branch, made outside Forge (no Forge-Actor trailer)."""
    work = tmp_path / f"person-{uuid.uuid4().hex[:6]}"
    subprocess.run(["git", "clone", "--quiet", "-b", "main", str(github.clone_url(full)), str(work)], check=True)
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text)
    sh(work, "add", "-A")
    import os
    person = {**os.environ, "GIT_AUTHOR_NAME": "Pat Person", "GIT_AUTHOR_EMAIL": "pat@example.com",
              "GIT_COMMITTER_NAME": "Pat Person", "GIT_COMMITTER_EMAIL": "pat@example.com"}
    subprocess.run(["git", "-C", str(work), "commit", "--quiet", "-m", message], check=True, env=person)
    sh(work, "push", "--quiet", "origin", "main")
    return sh(work, "rev-parse", "HEAD")


async def test_a_new_repository_gets_the_app_and_one_pull_request_kept_current(auth_client, shop, github, pushes):
    r = await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop", "private": True}})
    assert r.status_code == 200, r.text
    link = r.json()["link"]
    assert link["repo"] == "acme/corner-shop" and link["forgeBranch"] == "forge" and link["defaultBranch"] == "main"
    assert pushes == [str(shop.folder)], "the first push is asked for in the background"
    bare = github.clone_url("acme/corner-shop")

    r = await auth_client.post(f"{shop.base}/push")
    assert r.status_code == 200 and r.json()["ok"], r.text
    head = sh(shop.folder, "rev-parse", "HEAD")
    assert sh(Path(bare), "rev-parse", "refs/heads/forge") == head
    assert sh(Path(bare), "rev-parse", "refs/heads/main") == head, "an empty repository's default branch starts there"
    assert r.json()["link"]["lastPushedSha"] == head and r.json()["link"]["prUrl"] is None, "nothing to merge yet"

    await _commit(shop.folder, {"app/src/app/page.tsx": "export default () => <h1>Corner Shop, open late</h1>;\n"},
                  "smith: say the shop is open late")
    r = await auth_client.post(f"{shop.base}/push")
    assert r.json()["ok"], r.text
    assert len(github.pulls["acme/corner-shop"]) == 1
    pr = github.pulls["acme/corner-shop"][0]
    assert pr["head"] == "forge" and pr["base"] == "main"
    assert "smith: say the shop is open late" in pr["body"] and "| smith |" in pr["body"]
    assert r.json()["link"]["prUrl"] == pr["html_url"] and r.json()["link"]["prNumber"] == pr["number"]

    await _commit(shop.folder, {"app/src/lib/engine.ts": "export const engine = 2;\n"}, "editor: save", actor="editor")
    r = await auth_client.post(f"{shop.base}/push")
    assert r.json()["ok"]
    assert len(github.pulls["acme/corner-shop"]) == 1, "the open pull request is updated, not a second one opened"
    body = github.pulls["acme/corner-shop"][0]["body"]
    assert "editor: save" in body and "smith: say the shop is open late" in body and "| editor |" in body
    assert sh(Path(bare), "rev-parse", "refs/heads/forge") == sh(shop.folder, "rev-parse", "HEAD")


async def test_an_existing_repository_with_its_own_history_is_joined_once(auth_client, shop, github, tmp_path):
    bare = github.make_bare("acme/shop-site")
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "--quiet", str(bare), str(seed)], check=True, capture_output=True)
    (seed / "README.md").write_text("# The shop\n")
    sh(seed, "add", "-A")
    sh(seed, "commit", "--quiet", "-m", "Start")
    sh(seed, "push", "--quiet", "origin", "HEAD:main")
    start = sh(seed, "rev-parse", "HEAD")

    r = await auth_client.post(f"{shop.base}/link", json={"repo": "https://github.com/acme/shop-site.git"})
    assert r.status_code == 200, r.text
    assert r.json()["link"]["lastImportedSha"] == start, "what was there before the link is not a change to bring in"
    r = await auth_client.post(f"{shop.base}/push")
    assert r.json()["ok"], r.text
    forge = sh(Path(bare), "rev-parse", "refs/heads/forge")
    assert subprocess.run(["git", "-C", str(bare), "merge-base", "--is-ancestor", start, forge]).returncode == 0
    assert len(github.pulls["acme/shop-site"]) == 1, "the two histories share an ancestor, so a PR can open"
    assert not (shop.folder / "README.md").exists(), "the app's files are kept as Forge has them"

    r = await auth_client.post(f"{shop.base}/pull")
    assert r.status_code == 200 and r.json()["result"]["came"] == [], "joining brought nothing in"


async def test_the_token_is_never_in_the_repo_a_log_or_an_answer(auth_client, shop, github, caplog):
    caplog.set_level(logging.DEBUG)
    r = await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    answers = [r.text]
    await _commit(shop.folder, {"app/src/app/page.tsx": "x\n"}, "smith: change")
    answers.append((await auth_client.post(f"{shop.base}/push")).text)
    answers.append((await auth_client.get(f"{shop.base}/link")).text)
    answers.append((await auth_client.get(f"/api/orgs/{shop.org}/git/github")).text)
    assert json.loads(answers[-1])["tokenHint"] == TOKEN[-4:]

    for text in answers:
        assert TOKEN not in text
    assert TOKEN not in caplog.text
    for config in (shop.folder / ".git" / "config", Path(github.clone_url("acme/corner-shop")) / "config"):
        assert TOKEN not in config.read_text()
    assert "remote" not in (shop.folder / ".git" / "config").read_text(), "no remote is written into the app's repo"
    marker = (shop.folder / ".git" / "forge-git-link.json").read_text()
    assert TOKEN not in marker

    from database import async_session
    from models.git_repository import GitConnection
    from sqlalchemy import select
    async with async_session() as db:
        row = (await db.execute(select(GitConnection))).scalars().one()
    assert TOKEN not in (row.token_ct or "") and connections.token_for(row) == TOKEN, "sealed, and opens to itself"

    # The header reaches git through its environment and nothing else.
    url = "https://github.com/acme/corner-shop.git"
    said = R.out(shop.folder, "config", "--get", "http.https://github.com/.extraheader", url=url, token=TOKEN)
    assert said.startswith("AUTHORIZATION: basic ")
    assert TOKEN not in (shop.folder / ".git" / "config").read_text()
    failed = subprocess.run(["git", "-C", str(shop.folder), "config", "--get", "credential.helper"], capture_output=True)
    assert failed.returncode != 0
    assert R.scrub(f"fatal: could not read from {TOKEN}", TOKEN) == "fatal: could not read from ***"


async def test_a_hand_edit_comes_back_kept_by_hand_and_a_sync_leaves_it(auth_client, shop, github, tmp_path,
                                                                        monkeypatch):
    await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    await auth_client.post(f"{shop.base}/push")
    hand = "export default () => <h1>Corner Shop — made by hand</h1>;\n"
    _hand_edit(github, tmp_path, "acme/corner-shop", {"app/src/app/page.tsx": hand}, "Reword the heading")

    r = await auth_client.post(f"{shop.base}/pull")
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert [(c["path"], c["action"], c["author"]) for c in result["came"]] == \
        [("app/src/app/page.tsx", "changed", "Pat Person")]
    assert result["conflicts"] == [] and [c["subject"] for c in result["commits"]] == ["Reword the heading"]
    assert (shop.folder / "app/src/app/page.tsx").read_text() == hand
    kept = json.loads((shop.folder / ".forge/kept-by-hand-files.json").read_text())["files"]
    assert list(kept) == ["app/src/app/page.tsx"] and kept["app/src/app/page.tsx"]["author"] == "Pat Person"
    assert r.json()["keptByHand"] == ["app/src/app/page.tsx"]
    assert "Forge-Actor: github" in sh(shop.folder, "log", "-1", "--format=%B")
    assert r.json()["link"]["lastImportedSha"] == sh(Path(github.clone_url("acme/corner-shop")), "rev-parse", "main")

    # Writing the app out again (as `catch_up` does) leaves the file kept by hand, and writes the rest.
    from services.smith import sync_app

    def project_everything(svc, app_root):
        for rel in ("src/app/page.tsx", "src/lib/engine.ts"):
            (Path(app_root) / rel).write_text("// written by the projection\n")
    monkeypatch.setattr(sync_app, "refresh_engine", lambda *a, **k: [])
    monkeypatch.setattr(sync_app, "refresh_frame", lambda *a, **k: [])
    monkeypatch.setattr(sync_app, "complete_imports", lambda *a, **k: [])
    monkeypatch.setattr(sync_app, "place_file_links", lambda *a, **k: [])
    monkeypatch.setattr("services.smith.reproject.everything", project_everything)
    monkeypatch.setattr("services.blueprint.schema_push.push_now", lambda root: {"applied": False, "reason": "no db"})
    monkeypatch.setattr("services.smith.file_edit.reapply", lambda root: None)
    out = sync_app.sync(SimpleNamespace(doc={}), str(shop.folder / "app"))
    assert (shop.folder / "app/src/app/page.tsx").read_text() == hand
    assert (shop.folder / "app/src/lib/engine.ts").read_text() == "// written by the projection\n"
    assert out["changed"] == ["src/lib/engine.ts"], "the kept file is not reported as moved"

    # A second import with nothing new brings nothing.
    r = await auth_client.post(f"{shop.base}/pull")
    assert r.json()["result"]["came"] == [] and r.json()["result"]["commits"] == []


async def test_a_file_both_sides_changed_is_reported_not_overwritten(auth_client, shop, github, tmp_path):
    await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    await auth_client.post(f"{shop.base}/push")
    _hand_edit(github, tmp_path, "acme/corner-shop", {"app/src/lib/engine.ts": "export const engine = 'hand';\n",
                                                      "app/src/app/about.tsx": "export default () => <p>About</p>;\n"},
               "Hand changes")
    ours = "export const engine = 'smith';\n"
    await _commit(shop.folder, {"app/src/lib/engine.ts": ours}, "smith: change the engine")

    r = await auth_client.post(f"{shop.base}/pull")
    result = r.json()["result"]
    assert [c["path"] for c in result["conflicts"]] == ["app/src/lib/engine.ts"]
    assert result["conflicts"][0]["author"] == "Pat Person"
    assert [(c["path"], c["action"]) for c in result["came"]] == [("app/src/app/about.tsx", "added")]
    assert (shop.folder / "app/src/lib/engine.ts").read_text() == ours, "Forge's version stays until someone chooses"
    assert r.json()["link"]["conflicts"][0]["path"] == "app/src/lib/engine.ts"

    r = await auth_client.post(f"{shop.base}/pull", json={"takeTheirs": ["app/src/lib/engine.ts"]})
    assert r.json()["result"]["conflicts"] == [] and r.json()["link"]["conflicts"] == []
    assert (shop.folder / "app/src/lib/engine.ts").read_text() == "export const engine = 'hand';\n"
    assert "app/src/lib/engine.ts" in r.json()["keptByHand"]


async def test_a_github_outage_is_recorded_and_shown_never_raised(auth_client, shop, github):
    await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    github.down = True
    r = await auth_client.post(f"{shop.base}/push")
    assert r.status_code == 200 and r.json()["ok"] is False
    assert r.json()["link"]["lastError"].startswith("Push: git ls-remote failed")
    status = (await auth_client.get(f"{shop.base}/link")).json()
    assert status["link"]["lastError"].startswith("Push:") and status["link"]["lastErrorAt"]
    github.down = False
    assert (await auth_client.post(f"{shop.base}/push")).json()["link"]["lastError"] is None


async def test_a_commit_asks_for_a_push_only_when_the_app_is_linked(tmp_path, monkeypatch):
    from services.git_service import git_commit, git_init
    asked: list = []
    monkeypatch.setattr(background._POOL, "submit", lambda fn, key: asked.append(key))
    folder = tmp_path / "plain"
    folder.mkdir()
    await git_init(str(folder))
    (folder / "a.txt").write_text("a")
    assert await git_commit(str(folder), "one", actor="smith", paths=["a.txt"])
    assert asked == [], "no link: nothing scheduled"
    assert await background.push_folder_now(str(folder)) is None, "and a push of it does nothing"
    (folder / ".git" / "forge-git-link.json").write_text(json.dumps({"project_id": str(uuid.uuid4()), "repo": "a/b"}))
    (folder / "a.txt").write_text("b")
    assert await git_commit(str(folder), "two", actor="smith", paths=["a.txt"])
    assert asked == [str(folder.resolve())]
    background._STATE.clear()


async def test_publish_from_a_commit_ships_exactly_its_tree(auth_client, shop, monkeypatch):
    first = sh(shop.folder, "rev-parse", "HEAD")
    await _commit(shop.folder, {"app/src/app/page.tsx": "export default () => <h1>Version two</h1>;\n"}, "smith: v2")
    (shop.folder / "app/src/app/page.tsx").write_text("work in progress\n")   # not committed
    (shop.folder / "app/.env.local").write_text("NEXTAUTH_SECRET=kept-between-publishes\n")
    head = sh(shop.folder, "rev-parse", "HEAD")

    async def no_gate(*a, **k):
        return None
    monkeypatch.setattr("services.features.require_enabled", no_gate)
    seen: dict = {}

    class Provider:
        def __init__(self, db, **_):
            pass

        async def publish(self, snapshot):
            from services.deploy.provider import DeployEvent
            root = Path(snapshot.output_dir)
            seen.update(root=root, sha=snapshot.source_commit, subject=snapshot.source_subject,
                        page=(root / "src/app/page.tsx").read_text(), env=(root / ".env.local").read_text(),
                        files=sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()))
            yield DeployEvent("done", "Published")
    monkeypatch.setattr("routers.deployments.VercelDeployProvider", Provider)

    r = await auth_client.post(f"/api/projects/{shop.id}/publish", json={"environment": "test", "commit": first[:10]})
    assert r.status_code == 200, r.text
    assert '"done"' in r.text
    assert seen["sha"] == first and seen["subject"] == "build: Corner Shop"
    assert seen["page"] == "export default function Home() { return <h1>Corner Shop</h1>; }\n"
    assert seen["files"] == [".env.local", "package.json", "src/app/page.tsx", "src/lib/engine.ts"]
    assert seen["env"].startswith("NEXTAUTH_SECRET="), "the app's own keys go with it"
    assert not seen["root"].exists(), "the checkout is removed when the publish ends"
    assert (shop.folder / "app/src/app/page.tsx").read_text() == "work in progress\n", "the folder is untouched"
    assert sh(shop.folder, "rev-parse", "HEAD") == head

    r = await auth_client.post(f"/api/projects/{shop.id}/publish", json={"commit": "0" * 40})
    assert r.status_code == 400 and "no commit" in r.json()["detail"]

    r = await auth_client.get(f"{shop.base}/commits")
    assert [c["subject"] for c in r.json()["commits"]][:2] == ["smith: v2", "build: Corner Shop"]


async def test_only_an_admin_of_the_apps_organisation(shop):
    stranger = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await stranger.post("/api/auth/signup", json={"email": "git-x@example.com", "name": "x", "password": "Testpass123"})
    stranger.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    try:
        assert (await stranger.get(f"{shop.base}/link")).status_code in (403, 404)
        assert (await stranger.post(f"{shop.base}/link", json={"repo": "acme/x"})).status_code in (403, 404)
        assert (await stranger.get(f"/api/orgs/{shop.org}/git/github")).status_code in (403, 404)
        assert (await stranger.put(f"/api/orgs/{shop.org}/git/github", json={"token": TOKEN})).status_code in (403, 404)
    finally:
        await stranger.aclose()


async def test_the_github_app_signs_its_own_token_and_mints_installation_tokens(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jose import jwt

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    public = key.public_key().public_bytes(serialization.Encoding.PEM,
                                           serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY", pem.replace("\n", "\\n"))
    monkeypatch.setenv("GITHUB_APP_SLUG", "acme-forge")
    signed = gh.app_jwt(now=1_800_000_000)
    claims = jwt.decode(signed, public, algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims == {"iat": 1_800_000_000 - 60, "exp": 1_800_000_000 + 540, "iss": "12345"}
    assert gh.app_configured() and "acme-forge/installations/new?state=" in gh.install_url("s")

    minted: list[str] = []

    class AppSide:
        token = ""

        def installation_token(self, installation_id, *, jwt_token):
            minted.append(installation_id)
            assert jwt.get_unverified_claims(jwt_token)["iss"] == "12345"
            return f"ghs_installation_{installation_id}"
    monkeypatch.setattr(connections, "make_client", lambda token: AppSide())
    connections._TOKENS.clear()
    conn = SimpleNamespace(kind="app", installation_id="777", org_id=uuid.uuid4())
    assert connections.token_for(conn) == "ghs_installation_777"
    assert connections.token_for(conn) == "ghs_installation_777"
    assert minted == ["777"], "an installation token is reused until it is nearly spent"
    connections._TOKENS.clear()


async def test_the_github_client_speaks_githubs_api(monkeypatch):
    import httpx
    calls: list[tuple[str, str, dict]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        calls.append((request.method, request.url.path, body))
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if request.url.path == "/orgs/acme/repos":
            return httpx.Response(201, json={"full_name": "acme/corner-shop", "default_branch": "main",
                                             "html_url": "https://github.com/acme/corner-shop", "size": 0})
        if request.url.path == "/repos/acme/corner-shop/pulls" and request.method == "GET":
            assert request.url.params["head"] == "acme:forge"
            return httpx.Response(200, json=[])
        if request.url.path == "/repos/acme/corner-shop/pulls":
            return httpx.Response(201, json={"number": 3, "html_url": "https://github.com/acme/corner-shop/pull/3"})
        if request.url.path == "/repos/acme/missing":
            return httpx.Response(404, json={"message": f"Not Found {TOKEN}"})
        return httpx.Response(200, json={})

    client = gh.GitHubClient(TOKEN, transport=httpx.MockTransport(answer))
    repo = client.create_repo("acme", "corner-shop")
    assert repo.full_name == "acme/corner-shop" and repo.empty
    assert calls[0][2]["private"] is True and calls[0][2]["auto_init"] is False
    assert client.list_pulls("acme/corner-shop", head="forge", base="main") == []
    assert client.open_pull("acme/corner-shop", head="forge", base="main", title="t", body="b")["number"] == 3
    with pytest.raises(gh.GitHubError) as caught:
        client.get_repo("acme/missing")
    assert caught.value.status == 404 and TOKEN not in str(caught.value)


async def test_the_background_push_runs_once_per_burst_and_again_for_a_commit_made_meanwhile(tmp_path, monkeypatch):
    import threading
    import time as _time
    folder = tmp_path / "linked"
    (folder / ".git").mkdir(parents=True)
    (folder / ".git" / "forge-git-link.json").write_text(json.dumps({"project_id": str(uuid.uuid4()), "repo": "a/b"}))
    monkeypatch.setenv("FORGE_GIT_PUSH_DELAY_S", "0.2")
    started, release = threading.Event(), threading.Event()
    runs: list[str] = []

    async def push_once(key):
        runs.append(key)
        started.set()
        release.wait(5)
    monkeypatch.setattr(background, "push_folder_now", push_once)
    assert background.schedule(folder) and background.schedule(folder), "a burst of commits"
    assert started.wait(5) and background.busy(folder)
    assert background.schedule(folder), "a commit made while the push runs"
    release.set()
    for _ in range(100):
        if not background.busy(folder):
            break
        _time.sleep(0.05)
    assert len(runs) == 2, "one push for the burst, one more for the commit made meanwhile"
    assert not background.busy(folder)


async def test_a_forge_change_merged_on_github_is_not_kept_by_hand(auth_client, shop, github, tmp_path):
    """Forge's own pull request, squashed on GitHub under a new message, reads as a person's commit: its files hold
    what the app already has, so nothing comes in and nothing is frozen."""
    await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    await auth_client.post(f"{shop.base}/push")
    same = "export const engine = 3;\n"
    await _commit(shop.folder, {"app/src/lib/engine.ts": same}, "smith: engine three")
    await auth_client.post(f"{shop.base}/push")
    _hand_edit(github, tmp_path, "acme/corner-shop", {"app/src/lib/engine.ts": same}, "Ship it (#1)")
    r = await auth_client.post(f"{shop.base}/pull")
    assert r.json()["result"]["came"] == [] and r.json()["result"]["conflicts"] == []
    assert r.json()["keptByHand"] == []


async def test_once_the_pull_request_is_merged_none_is_shown_and_nothing_comes_back(auth_client, shop, github):
    await auth_client.post(f"{shop.base}/link", json={"create": {"name": "corner-shop"}})
    await auth_client.post(f"{shop.base}/push")
    await _commit(shop.folder, {"app/src/lib/engine.ts": "export const engine = 4;\n"}, "smith: engine four")
    assert (await auth_client.post(f"{shop.base}/push")).json()["link"]["prUrl"]
    bare = Path(github.clone_url("acme/corner-shop"))
    sh(bare, "update-ref", "refs/heads/main", "refs/heads/forge")   # merged on GitHub
    github.pulls["acme/corner-shop"][0]["state"] = "closed"
    r = await auth_client.post(f"{shop.base}/push")
    assert r.json()["ok"] and r.json()["link"]["prUrl"] is None and r.json()["link"]["prNumber"] is None
    r = await auth_client.post(f"{shop.base}/pull")
    assert r.json()["result"]["came"] == [] and r.json()["result"]["commits"] == [], "Forge's own commits stay Forge's"

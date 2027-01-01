"""A small GitHub client: the calls Forge makes for an app's repository, and the tokens it makes them with.

Two ways in, one client:

- **The platform's GitHub App**, installed on the organisation's account. Its id and private key are the platform's
  settings (`GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` or `GITHUB_APP_PRIVATE_KEY_PATH`); an installation token
  (an hour long, only the repositories the organisation granted) is minted from a JWT the key signs, when a call
  needs one. Nothing long-lived of the organisation's is kept.
- **A fine-grained personal access token**, pasted by an admin when there is no App: simpler, and it works the same.

The token goes in the `Authorization` header of the API calls, and to `git` through the environment
(`services.git_repos.remote`), never in a URL or a file. Errors are said in words with the token taken out.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

API = "https://api.github.com"
WEB = "https://github.com"
_UA = "tentoro-forge"


class GitHubError(RuntimeError):
    """A GitHub call that did not work, in words a person can act on. `status` is GitHub's HTTP status (0: not
    reached)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- #
# The platform's GitHub App
# --------------------------------------------------------------------------- #

def app_settings() -> dict[str, str]:
    """The platform's GitHub App, from its environment: id, private key (PEM), the slug its install page is under,
    and the OAuth client that proves who installed it. Missing values are ""."""
    key = (os.environ.get("GITHUB_APP_PRIVATE_KEY") or "").replace("\\n", "\n").strip()
    path = (os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH") or "").strip()
    if not key and path:
        try:
            with open(path, encoding="utf-8") as fh:
                key = fh.read().strip()
        except OSError:
            logger.warning("[github] the App's private key file could not be read")
    return {
        "app_id": (os.environ.get("GITHUB_APP_ID") or "").strip(),
        "private_key": key,
        "slug": (os.environ.get("GITHUB_APP_SLUG") or "").strip(),
        "client_id": (os.environ.get("GITHUB_APP_CLIENT_ID") or "").strip(),
        "client_secret": (os.environ.get("GITHUB_APP_CLIENT_SECRET") or "").strip(),
    }


def app_configured() -> bool:
    s = app_settings()
    return bool(s["app_id"] and s["private_key"] and s["slug"])


def app_jwt(app_id: str | None = None, private_key: str | None = None, *, now: int | None = None) -> str:
    """The App's own token: a JWT signed with its private key, nine minutes long (GitHub allows ten), issued a
    minute early so a clock a little ahead of GitHub's is not refused."""
    from jose import jwt

    s = app_settings()
    app_id = app_id or s["app_id"]
    private_key = private_key or s["private_key"]
    if not (app_id and private_key):
        raise GitHubError("The platform's GitHub App is not set up (GITHUB_APP_ID and its private key).")
    t = int(now if now is not None else time.time())
    return jwt.encode({"iat": t - 60, "exp": t + 540, "iss": str(app_id)}, private_key, algorithm="RS256")


def install_url(state: str) -> str:
    slug = app_settings()["slug"]
    if not slug:
        raise GitHubError("The platform's GitHub App is not set up (GITHUB_APP_SLUG).")
    return f"{WEB}/apps/{quote(slug, safe='')}/installations/new?state={quote(state, safe='')}"


# --------------------------------------------------------------------------- #
# The client
# --------------------------------------------------------------------------- #

@dataclass
class Repo:
    full_name: str
    default_branch: str
    html_url: str
    clone_url: str
    private: bool = True
    empty: bool = False

    @classmethod
    def from_api(cls, body: dict[str, Any]) -> "Repo":
        return cls(full_name=str(body.get("full_name") or ""), default_branch=str(body.get("default_branch") or "main"),
                   html_url=str(body.get("html_url") or ""), clone_url=str(body.get("clone_url") or ""),
                   private=bool(body.get("private", True)), empty=int(body.get("size") or 0) == 0)


def _scrub(text: str, *secrets: str) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


class GitHubClient:
    """GitHub's REST API with one token. `transport` lets the tests answer for GitHub."""

    def __init__(self, token: str, *, api_base: str = API, transport: httpx.BaseTransport | None = None):
        self.token = token
        self.api_base = api_base.rstrip("/")
        self._transport = transport

    # -- plumbing --------------------------------------------------------- #

    def _headers(self, bearer: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {bearer or self.token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28", "User-Agent": _UA}

    def _call(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
              bearer: str | None = None, ok: tuple[int, ...] = (200, 201)) -> Any:
        url = path if path.startswith("http") else f"{self.api_base}{path}"
        try:
            with httpx.Client(transport=self._transport, timeout=30.0) as http:
                r = http.request(method, url, json=json, params=params, headers=self._headers(bearer))
        except httpx.HTTPError as exc:
            raise GitHubError(f"GitHub could not be reached ({type(exc).__name__}).") from exc
        if r.status_code not in ok:
            raise GitHubError(self._why(r, bearer), r.status_code)
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def _why(self, r: httpx.Response, bearer: str | None) -> str:
        try:
            body = r.json() or {}
        except ValueError:
            body = {}
        said = str(body.get("message") or "").strip()
        details = "; ".join(str(e.get("message") or e.get("code") or "") for e in body.get("errors") or []
                            if isinstance(e, dict))
        words = {401: "GitHub refused the token (it is wrong, expired or revoked)",
                 403: "GitHub refused: the token or the App is not allowed to do this",
                 404: "GitHub does not show this repository to the token (it does not exist, or access was not granted)",
                 422: "GitHub could not do it"}.get(r.status_code, f"GitHub answered {r.status_code}")
        text = words + (f": {said}" if said else "") + (f" ({details})" if details else "")
        return _scrub(text, self.token, bearer or "")[:400]

    # -- who and where ---------------------------------------------------- #

    def me(self) -> dict[str, Any]:
        """The account a personal access token belongs to."""
        return self._call("GET", "/user") or {}

    def get_repo(self, full_name: str) -> Repo:
        return Repo.from_api(self._call("GET", f"/repos/{full_name}") or {})

    def create_repo(self, owner: str, name: str, *, owner_type: str = "Organization", private: bool = True,
                    description: str = "", personal: bool = False) -> Repo:
        """A new, empty repository: under the organisation `owner`, or under the token's own account when
        `personal` (GitHub makes a person's repository through /user/repos only)."""
        body = {"name": name, "private": private, "description": description[:350], "auto_init": False,
                "has_wiki": False}
        if personal or owner_type == "User":
            return Repo.from_api(self._call("POST", "/user/repos", json=body) or {})
        return Repo.from_api(self._call("POST", f"/orgs/{quote(owner, safe='')}/repos", json=body) or {})

    def clone_url(self, full_name: str) -> str:
        return f"{WEB}/{full_name}.git"

    # -- branches, pull requests, commits --------------------------------- #

    def get_branch_sha(self, full_name: str, branch: str) -> str | None:
        try:
            body = self._call("GET", f"/repos/{full_name}/git/ref/heads/{quote(branch, safe='/')}")
        except GitHubError as exc:
            if exc.status in (404, 409):  # 409: the repository is empty
                return None
            raise
        return str(((body or {}).get("object") or {}).get("sha") or "") or None

    def create_branch(self, full_name: str, branch: str, sha: str) -> None:
        self._call("POST", f"/repos/{full_name}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": sha})

    def list_pulls(self, full_name: str, *, head: str, base: str, state: str = "open") -> list[dict[str, Any]]:
        """Pull requests from `head` (a branch of this repository) into `base`."""
        owner = full_name.split("/", 1)[0]
        return self._call("GET", f"/repos/{full_name}/pulls",
                          params={"state": state, "head": f"{owner}:{head}", "base": base}) or []

    def open_pull(self, full_name: str, *, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        return self._call("POST", f"/repos/{full_name}/pulls",
                          json={"head": head, "base": base, "title": title, "body": body}) or {}

    def update_pull(self, full_name: str, number: int, *, title: str | None = None,
                    body: str | None = None) -> dict[str, Any]:
        change = {k: v for k, v in (("title", title), ("body", body)) if v is not None}
        return self._call("PATCH", f"/repos/{full_name}/pulls/{int(number)}", json=change) or {}

    def get_commit(self, full_name: str, sha: str) -> dict[str, Any]:
        return self._call("GET", f"/repos/{full_name}/commits/{quote(sha, safe='')}") or {}

    def compare(self, full_name: str, base: str, head: str) -> dict[str, Any]:
        return self._call("GET", f"/repos/{full_name}/compare/{quote(base, safe='')}...{quote(head, safe='')}") or {}

    # -- the App's own calls ---------------------------------------------- #

    def installation(self, installation_id: str, *, jwt_token: str) -> dict[str, Any]:
        return self._call("GET", f"/app/installations/{quote(str(installation_id), safe='')}", bearer=jwt_token) or {}

    def installation_token(self, installation_id: str, *, jwt_token: str) -> str:
        body = self._call("POST", f"/app/installations/{quote(str(installation_id), safe='')}/access_tokens",
                          bearer=jwt_token) or {}
        token = str(body.get("token") or "")
        if not token:
            raise GitHubError("GitHub gave no installation token for the App.")
        return token

    def user_installations(self) -> list[dict[str, Any]]:
        """The App's installations the signed-in person (this client's user token) can reach."""
        return list((self._call("GET", "/user/installations") or {}).get("installations") or [])


def exchange_code(code: str, *, transport: httpx.BaseTransport | None = None) -> str:
    """The code GitHub hands the setup page, for the installing person's user token: only used to ask GitHub
    whether that person may reach the installation they came back with."""
    s = app_settings()
    if not (s["client_id"] and s["client_secret"]):
        raise GitHubError("The platform's GitHub App has no OAuth client (GITHUB_APP_CLIENT_ID and _SECRET).")
    try:
        with httpx.Client(transport=transport, timeout=30.0) as http:
            r = http.post(f"{WEB}/login/oauth/access_token", headers={"Accept": "application/json", "User-Agent": _UA},
                          data={"client_id": s["client_id"], "client_secret": s["client_secret"], "code": code})
    except httpx.HTTPError as exc:
        raise GitHubError(f"GitHub could not be reached ({type(exc).__name__}).") from exc
    try:
        body = r.json() or {}
    except ValueError:
        body = {}
    token = str(body.get("access_token") or "")
    if r.status_code != 200 or not token:
        raise GitHubError("GitHub did not confirm who installed the App"
                          + (f": {body.get('error_description') or body.get('error')}" if body.get("error") else "."))
    return token


__all__ = ["API", "GitHubClient", "GitHubError", "Repo", "app_configured", "app_jwt", "app_settings",
           "exchange_code", "install_url"]

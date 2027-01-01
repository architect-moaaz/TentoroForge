"""Code & Git: each app's code in its organisation's own GitHub repository.

- `github`       — the GitHub client (repositories, branches, pull requests, commits) and the platform's GitHub App
                   (`GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY`/`_PATH`, `GITHUB_APP_SLUG`, and `GITHUB_APP_CLIENT_ID`/
                   `_SECRET` to prove who installed it).
- `connections`  — how an organisation is connected (App installation or a sealed personal access token).
- `remote`       — `git` with the token in the environment only, never a URL, a config file or a message.
- `service`      — link an app, push it (and keep its pull request), bring a person's changes back in.
- `background`   — the push after every Forge commit, off the build's path.
- `commit_tree`  — a chosen commit checked out apart from the app's folder, for a publish.

Routes: `routers.git_repos`; publish from a commit: `POST /api/projects/{id}/publish` with `commit`.
"""

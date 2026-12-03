# Skills

Written guidance (a `SKILL.md`, as in Claude's skills) that Smith and the build agents follow when they make or change an app.

## Where skills come from
- **Platform library** — `backend/skills/library/<slug>/` (SKILL.md, LICENSE, skill.json, references/). Vendored from public GitHub repos under permissive licences (MIT, Apache-2.0, …), each pinned to a commit. `THIRD-PARTY-NOTICES.md` and `manifest.json` list sources and exclusions. Refresh/verify with `backend/.venv/bin/python backend/scripts/skills/import_library.py [--check]`.
- **Organisation skills** — an admin pastes a public GitHub address in Settings → Skills (`POST /api/orgs/{id}/skills/import`). Fetched from github.com only, no redirects, pinned to the commit, scanned for prompt-injection phrases, max 50 per org.

## Who uses them
- **Settings → Skills** (right after MCP Servers): browse, search, read the full SKILL.md with source/licence/commit; an admin switches a skill on for **every app** (max 12).
- **Workspace → Skills** (header): per-app on/off, "apply with Smith".
- **Smith**: always sees what is in use plus a names index (`services/skills.smith_section`) and has `find_skills`, `read_skill`, `use_skill` (`services/smith/skill_tools.py`). `use_skill` is refused in unattended runs.
- **Build agents**: `services/skills.block_for(agent)` adds the app's skills to the prompt of agents whose category matches (`READS`). No skills → prompts unchanged.

## State
- Org choices: DB (`org_skills`, `skill_uses`) → copied each turn to `<app>/.forge/skills-org.json` (`adopt`).
- App choices: `<app>/.forge/skills.json` (`uses`, `off`), edited by the API and by Smith under a file lock.
- Effective = app uses first, then org uses minus the app's `off`. Org-wide skills are only turned off *for the app*.

## Safety
Skills are framed as craft advice that never outranks the owner, platform rules or secrets. Size and per-agent budgets bound prompt growth. Feature flag: `skills` (`services/features.py`).

Rollback: `alembic downgrade az1202_azure_hosting`, remove the router/tab.

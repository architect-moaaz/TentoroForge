# Skills

Written guidance (a `SKILL.md`, as in Claude's skills) that Smith and the build agents follow when they make or change an app.

## Where skills come from
- **Platform library** — `backend/skills/library/<slug>/` (SKILL.md, LICENSE, skill.json, references/). Vendored from public GitHub repos under permissive licences (MIT, Apache-2.0, …), each pinned to a commit. `THIRD-PARTY-NOTICES.md` and `manifest.json` list sources and exclusions. The library holds **199 skills from 21 repos** (original 70 via `import_library.py`, 129 more via `import_more.py` + `more_picks.py`). Both importers are re-runnable, pin commits, check licence, size and `scan(vetted=True)`, cache GitHub responses under `~/.cache/forge-skills`, and take `--check` to verify the library against `manifest.json`. Run with `backend/.venv/bin/python backend/scripts/skills/<script>.py [--check]`. GitHub allows 5000 API calls/hour per account, so big imports can pause until the hourly reset.
- **Organisation skills** — an admin pastes a public GitHub address in Settings → Skills (`POST /api/orgs/{id}/skills/import`). Fetched from github.com only, no redirects, pinned to the commit, scanned for prompt-injection phrases, max 50 per org.

## Platform craft (always on, not chosen)
Separate from the skills above: `backend/skills/<name>/SKILL.md` files that the design agents always read, set in `services/blueprint/skills.FOR_AGENT` — `interface-polish`, `worst-case-data`, `visual-direction` and `no-slop` (what makes a screen look machine-made; adapted from heydamir/unslop, CC BY 4.0, and pbakaus/impeccable, Apache-2.0, originals under `skills/vendor/`). `no-slop` is read by the director, the design-system author, the kit and UI engineers, and Smith (on its page every turn; its page rewrites also go through the UI engineer's prompt). A file named there that is missing is an error, not an agent without its craft.

## Who uses them
- **Settings → Skills** (right after MCP Servers): browse, search, read the full SKILL.md with source/licence/commit; an admin switches a skill on for **every app** (max 12).
- **Workspace → Skills** (header): per-app on/off, "apply with Smith".
- **Smith**: always sees what is in use plus a names index (`services/skills.smith_section`) and has `find_skills`, `read_skill`, `use_skill` (`services/smith/skill_tools.py`). `use_skill` is refused in unattended runs.
- **Build agents**: `services/skills.block_for(agent)` adds the app's skills to the prompt of the agents each skill is routed to (`Skill.agents`, decided per skill by `services/skill_router.py`). No skills → prompts unchanged.

## Choosing skills for apps (Settings → Skills → a skill → "Use in apps…")
- Pick some apps, or all; **Ask me in each app first** (default) or **Switch on now**.
- "Ask" writes an *offer* (`.forge/skills-offers.json`). When the owner opens the app, a card asks "You picked X for this app — use it?" with **Yes, use it / Use it and review my app / Not now**. The review option puts a request in Smith's composer to check what is built against the skill. Smith also sees the pending offer, so a yes typed in chat accepts it.
- API: `GET/POST /api/orgs/{id}/skills/{source}/{slug}/apps|apply`, `POST /api/projects/{id}/skills/{source}/{slug}/answer`.

## Smith confirms first
`use_skill` never switches a skill on in the same turn it is first named: the first call records a proposal (`.forge/skills-pending.json`) and returns the skill's summary; Smith must `ask_user` (Yes/No chips). A call on a *later* turn (per-turn id `ctx.skill_turn`) switches it on. Proposals expire after 6 h. An offer the owner picked in Settings counts as already put to them. Unattended turns can neither propose nor apply. Removing needs no confirmation.

## Is a skill really used? (proof, not hope)
- **Who reads a skill is decided per skill, not per category** (`services/skill_router.py`, 2026-12-08). Order: (1) `agents` written on the skill (`skill.json`, or the org row) — validated against `AGENTS`; (2) a specific rule on its slug/name/tags (native mobile → `native_engineer` only; a stack Forge does not build → nobody on the build; motion, payments, SEO markup, ...); (3) its category's default (narrow); (4) nothing fits → Smith alone. Smith reads every skill in use. The prose of a skill is never used to widen routing.
- `AGENTS` is the list of agents that can read a skill. Agents that run no model (`api`, `backend`, `frontend`, `page_template`, `GENERATORS`) can never be targets: a skill sent to one would be read by nobody. Tests keep `AGENTS` in step with `orchestrator.DAG`, so a new model agent cannot be forgotten.
- `tests/fixtures/skill_routing.json` is the reviewed routing of every library skill; a change in who reads a skill shows up as a diff of it (regenerate it, review it). `tests/services/test_skills_reach_the_real_prompts.py` builds the real prompts and checks the text lands exactly where it is routed.
- **Skills added later**: a library skill gets the router's answer, or `agents` in its `skill.json` (checked on load). An organisation's imported skill: the admin's category + the router, or, with no category chosen, `services/skill_classify.py` asks a model to propose category + agents (every answer validated against the registry; no model or a bad answer → the router's rules; a skill nobody can place is Smith's alone). `org_skills.agents` (migration `sa1208`) holds the chosen agents.
- The API/UI show who reads a skill (`agents`, `applies_to`; "Used by" in the skill sheet), and Smith's `find_skills` / `read_skill` / `use_skill` say it before asking the person to confirm.
- The text of each skill that is on goes into the prompt of the agents it is routed to, and into **Smith's page** (up to `SMITH_CHARS`, "MUST follow"; a skill left out for length is read with `read_skill`).
- Each time a block is handed to an agent it is recorded in `<app>/.forge/skills-used.json` (`agents → {skills, left_out, at}`). Look there to see exactly which skills reached which agent.
- A record is removed when the agent is handed nothing (skill turned off).
- Fixed 2026-12-08: skills were routed by category only (Expo skills reached web UI agents, ads skills reached UI agents) and four listed agents (`backend`, `frontend`, `api`, `page_template`) run no model, so their skills were read by nobody. Fixed 2026-12-04: the workflow-steps author asked for skills under a name `READS` didn't know (got none); Smith only saw skill summaries, not their text.

## Custom skills (written by the organisation) — 2026-12-08
Settings → Skills has two tabs: **Built-in** (the platform library) and **Custom** (the organisation's own; `?tab=custom` deep-links).
- **Any member** can create one (Custom tab → "Create skill"): name, "When should it be used?", "What should be followed?" (a template is offered), a category (suggested from the text by `skill_router.suggest_category`), and a live "Who will follow it" preview (`POST /skills/preview`). Manual stage choice is optional (`GET /skills/stages`).
- **Visibility**: stored in `org_skills` (ref `org:<slug>`), so every member of that organisation sees and can use it; no other organisation can read, list, edit or delete it (403/404 on every door, tested with a second org and a non-member, and live on Postgres).
- **Who can change it**: its writer or an org admin edit/remove it (`PUT`/`DELETE /skills/org/{slug}`); only admins use a skill in *all* apps or import from GitHub. A skill imported from GitHub cannot be overwritten by hand (409) and a written one cannot be overwritten by an import.
- **Rules**: names unique per org and not equal to a built-in; name 3–80, description 10–500, body 80–40,000 chars; max 50 per org; invisible characters and pasted front matter are cleaned; injection phrases are rejected; concurrent creates retry on address collision (live check: 10 parallel same-name creates → 1 created, 9 × 409).
- Editing/removing propagates to the per-app snapshot and prompts; removal cascades to apps' choices (`gone`).
- Tests: `tests/routers/test_custom_skills.py`, `frontend/.../settings/skills/__tests__/page.test.tsx`.

## Overlapping skills (never both) — 2026-12-08
Two skills on one subject can disagree, so an app never follows both. `services/skill_overlap.py` decides, with no model: each skill's distinctive words (name x3, tags x2, summary/description x1, library-wide common words dropped, rare words weighted) are compared by cosine; two overlap at >= 0.5 sharing >= 2 distinctive words, or when their names are the same. About 28 library pairs overlap; the reviewed list is `tests/fixtures/skill_overlaps.json` (a change shows as a diff).
- **Adding** (app panel, Smith, answering an offer, bulk "switch on now") a skill that overlaps one in use is refused in words (`SkillClash`, 409) naming them. The person chooses to remove them and use the new one (`replace` refs; every overlapping skill must be named; swapped in one locked step), or keeps what they have. The app panel marks such skills "Overlaps X" with a **Replace…** button and a confirmation dialog.
- **For every app** (admin switch) the same check runs against what is already on for every app (409 unless `replace`; serialised per organisation with a Postgres advisory lock, so two overlapping switches at once leave exactly one). The catalogue marks each skill's `clashes`.
- **A clash that arrives afterwards** (the organisation later switches on, for every app, a skill that overlaps one this app chose): the app's own choice has priority, the other is **held back** — never reaches an agent or Smith's page — and the app panel lists it ("Not followed: it overlaps …") with "Remove X" / "Use X instead".
- **Writing a skill**: the editor warns when the draft covers the same ground as an existing skill (`similar` in the preview); it can still be saved.
- Smith: `use_skill` tells the person which skills overlap and asks; it replaces only after a yes (`replace`).
- Tests: `tests/services/test_skill_overlap.py`, `test_skill_collisions.py`, `tests/routers/test_skill_collisions_api.py`; live-checked on Postgres (10 rounds of 3 overlapping skills switched on concurrently: exactly one on each time).

## One open question at a time
Smith keeps a single pending proposal per app (`propose()` overwrites). A "yes" can therefore switch on only the skill most recently put to the person, never an older one.

## Stars ("top rated")
`skill.json` holds `stars` (GitHub stars of the source repo when imported) and `stars_checked`. There is no live lookup and no per-request cost: the number is a snapshot, refreshed only when the library importers are re-run. It orders search ties and the default "Top rated" sort.

## State
- Org choices: DB (`org_skills`, `skill_uses`) → copied each turn to `<app>/.forge/skills-org.json` (`adopt`).
- App choices: `<app>/.forge/skills.json` (`uses`, `off`), edited by the API and by Smith under a file lock.
- Effective = app uses first, then org uses minus the app's `off`. Org-wide skills are only turned off *for the app*.

## Safety
Skills are framed as craft advice that never outranks the owner, platform rules or secrets. Size and per-agent budgets bound prompt growth. Feature flag: `skills` (`services/features.py`).

Rollback: `alembic downgrade az1202_azure_hosting`, remove the router/tab.

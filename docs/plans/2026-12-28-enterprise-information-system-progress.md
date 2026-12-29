# Enterprise Information System: progress

Plan: `docs/plans/2026-12-28-enterprise-information-system.md`.
Branch: `claude/enterprise-information-system`, from origin/smithv5 647308e2. Nothing has been committed; commit only when the owner asks.

Requested 28 Dec: "start implementing phase 0 and complete all the 5 phases one by one".

## Phase 0: baseline (DONE)
- [x] `services/learning/{__init__,iteration_kinds,measures,baseline_sources}.py`
- [x] `backend/scripts/learning_baseline.py` (`--days`, `--out`, `--json`)
- [x] tests: `backend/tests/learning/` (3 files, 14 tests)
- [x] local baseline: `docs/plans/2026-12-28-learning-baseline.md`. The real baseline on forge-v3 waits for the owner's ask and the coordinator's GO (a host action).

## Phase 1: stream, provenance, overview (DONE)
- [x] Tables `learning_events` (partitioned by month on Postgres), `learning_event_counts`, `learning_releases` with release 1. Migration `le1228_learning_stream`. They use a `learning_` prefix, not a schema, so the in-memory test database holds them.
- [x] `events.py`: scrub at source, a spool file per process, a flush every minute that fills in project, organisation and the contribute choice. Evidence goes to a folder, or to S3 when `FORGE_LEARNING_EVIDENCE_BUCKET` is set. 90-day roll-up, 13-month evidence, erasure for an organisation that leaves.
- [x] Adapters wired at the source: the run ledger (steps, repairs, findings, page looks, failures, run end), `runtime_exceptions` (new and repeat), slow incidents, self-heal outcomes, Smith chat turns, model calls (the usage ledger), Blueprint commits.
- [x] `provenance.py`: at each run's end, the files changed are matched to the node running when each changed (`.forge/provenance.json`). A runtime error then carries the node and release that wrote its file. There is no marker comment in files; with no single file writer, the mtime match covers every writer.
- [x] Release pinning: each build's `run:start` pins the current release in `.forge/knowledge/release.json`, and every event carries it.
- [x] Organisation setting: `GET`/`PUT /api/orgs/{id}/learning`, on unless turned off; a "Help Forge learn" card in organisation Settings.
- [x] `/api/admin/learning/overview` and `/events` (super admin only); `/admin/learning` page; Learning in the admin menu.
- [x] Tests: `tests/learning/` . Related suite: 279 files, 3,948 passed. The 16 failures also fail on the clean base (Data Studio, office desks, Smith internals).
- Open: the exit check on a live local build needs the worktree's backend running with the migration applied. The local database is shared with the main checkout, so it is not migrated from here.

## Phase 2: patterns and sorting (DONE)
- [x] `signatures.py`: generalised words (names, people, sample values, client capitals blanked), the app's own stack frames, repair briefs split into findings with a check and a shape.
- [x] `patterns.py` + table `learning_patterns` (migration `lp1228_learning_patterns`): hourly recount in the stream's watch loop; apps, orgs, contributing orgs, trend, candidate at 3 apps (1 for a runtime error with a stack); statuses set by hand are kept; upstream causes from provenance.
- [x] `iterations.py`: rules, then a small model in the background, then the person once a day with one tap ("It was a fix" / "It's a new idea"), caught at the start of the next chat turn.
- [x] Patterns screen (`/admin/learning/patterns`) with component, status and sort filters, a pattern's events, and "Not a fault". The overview gained patterns, upstream causes and how changes sort. Learning tabs.
- [x] `scripts/learning_backfill.py`: replays local ledgers into an in-memory database. Top 20: `docs/plans/2026-12-29-learning-top-patterns.md`.
- [x] Sorter vs hand labels: 19 of 20 (95%).
- Open for the owner: judge the top 20. The same check on forge-v3 data is a host action.
## Phase 3: lessons, reviewer, screens (DONE)
- [x] Tables (migration `ll1229_learning_lessons`): `learning_lessons`, `learning_lesson_versions` (never changed once written), `learning_reviews`, `learning_reviewer_criteria`, `learning_overlays`. Events gained `person_id`, an id only, so taste can follow a person.
- [x] `causes.py`: walks upstream (requirements → data model → business rules → workflows → pages → design). Rules answer first, from the finding's shape, the runtime message and the step that wrote the failing file. The proposer model (`FORGE_LEARNING_PROPOSER_MODEL`) answers only when the rules are unsure.
- [x] `placement.py`: a fault a machine can see becomes a **check**; a fault of judgement becomes a **skill** for the agents that author that part; a platform fault becomes **platform code** (a PR). A business rule is only ever a check or a gate question. Scope is everyone only with 3 contributing organisations behind it; otherwise it stays with the organisation it came from.
- [x] `hard_rules.py`: passes its own cases; no regressions (once Phase 4's library exists); business rules asked or checked; generalised (no names, quoted values, `table.column` or capitals the platform knows as names); 3 organisations above one; no personal data, and an organisation lesson names its owner; never overrides the person.
- [x] `reviewer.py`: hard rules first, in code. Then the model (`FORGE_LEARNING_REVIEWER_MODEL`, a different model from the proposer's), shown the evidence and proof but never the proposer's cause. Its decisions: accept, narrower, a rung lower (reviewed again), reject, or to the owner (low confidence, conflicting evidence, or a PR touching one of the five areas). The bar is versioned: stricter goes in alone, looser waits for the owner. Overrules count against its record. Calibration is kept by confidence band.
- [x] `pipeline.py`: a daily pass in the stream's watch loop (5 patterns a day). Platform-code lessons are drafted as PRs in `data/learning/prs/`, refused if they name an organisation or app; the owner merges.
- [x] `releases.py`: each release is written to `data/learning/releases/<id>.json`. A build reads the release it pinned; Smith reads the current one. Roll back = builds that start now pin an earlier release.
- [x] `knowledge.py`: lessons reach agents through `skills.block_for` (every skill-reading agent), Smith through its page (`smith4/context._with_skills`), and the observer as extra checks (`observer.critic_prompt`). Choice is in code: carrier reaches the agent or step; scope holds; most specific first, then most apps; 12 at most. Each app's `.forge/knowledge/used.json` records what was handed (the lessons-used panel's source).
- [x] `overlays.py`: taste from done "taste" changes, per person, with organisation names taken out; house rules = the organisation's own (Settings → Help Forge learn → House rules) plus taste 2+ of its people asked for alike. Order in the prompt: the person's words > house rules > the person's taste > the more specific lesson > the general one.
- [x] Screens: Lessons (detail: cause walked, proof, PR text, the reviewer's calls, versions, pause / resume / retire, "Run today's pass now"); Reviewer (record, its bar, what waits for you, every call with what it checked and the hard rules, overrule); Smith; Requirements; Changelog (recent changes, releases, make current). The overview gained lessons in force and calls waiting.
- [x] Tests: 63 learning tests pass. Related suite (every test touching skills, observer, Smith's context or the chat route): 2,024 passed; the 5 failures also fail on the clean base.
- Not run: the proposer and reviewer models on real data. That costs money, so it waits for the owner's yes. Every test runs with `use_model=False` (rules only).
## Phase 4: proof and runtime errors end to end (DONE)
- [x] Tables (migration `lw1229_learning_watch_and_replay`): `learning_watches` (a live fix and its watch), `learning_replay_cases`.
- [x] Expected-behaviour statements rebuilt as `statements.py`: derived from the Blueprint at proof time (each page opens, each person-started process runs, each list reads), kept in `.forge/expects.json` with their last results. A statement that passed and now fails is news; one that keeps failing is not. No build node: they are refreshed from the Blueprint whenever a proof or the nightly pass needs them.
- [x] `proof.py`: the copy is the app at its last commit (`data/learning/copies/`), run on a DB copy through `smith.trials.Bench`. A fix must make the failing action fail first, then apply, compile (tsc errors in the patched files only), stop the failure, and break no statement that held. A fix touching the data model resets the copy's database first. Preventive mode (a fix from other apps, no error here): applies cleanly, compiles, breaks nothing.
- [x] Self-healing (`self_healing._heal_batch` + `learning/heal.py`): the heal holds the app's lock (`applock`, shared with builds and Smith turns: `prepare_project_tree` waits up to 5 minutes, then says the app is busy; `work_in_flight` reports the lock). A fix proven in another app for the same error is tried first, and Smith is not asked when it passes. Smith's edits come off the live app as a patch as soon as its turn ends; proven, the patch goes back on, is committed (only its files) and watched; not proven, nothing stays live, the errors stay open and the card says why. A question from Smith leaves nothing live either.
- [x] Watch (`watch.py`): 24 hours or 200 sessions, whichever is later (sessions are counted once apps send `app.session`; until then the 24 hours alone). The same error again, or a new error in a file the fix changed, reverts the commit on its own, reopens the errors and tells the owner. Checked every 5 minutes in the stream's loop.
- [x] One-click undo: `POST /api/projects/{id}/self-heal/{commit}/undo` (any member of the app), and an Undo button on the heal card, which now also says what the copy showed and that the fix is watched.
- [x] `fixes.py`: each proven fix is kept as a patch in its app (`.forge/learning/fixes/`). `similar()` serves the same organisation any fix, and another organisation only fixes to files every app has the same, from organisations that contribute. `draft_heals()`: a fix kept in two or more apps that changes only those files becomes a learned heal (`data/learning/heals/`); each recent app gets it nightly on a copy first, once, and its owner gets a card with Undo.
- [x] `replay.py`: cases from review findings (the step's own, plus up to 5 clean steps of the same kind elsewhere that a new check must leave alone) and runtime incidents. Run for each new lesson before the reviewer decides, and weekly for each lesson in force. Review cases are judged by the observer told the lesson (a model call); with no model the static proof stands and the result says how many cases did not run. The hard rules now read the replay: all own cases must pass, no clean case flagged.
- [x] `silent.py`: nightly, up to 10 recent apps: statements on a copy (`runtime.silent` for one that broke), dead buttons and accessibility issues as events, read without writing the app.
- [x] Screen: Learning → Replay (lessons in force with their replay, fixes being watched, watches that ended, learned heals, cases by source, "Run every lesson now").
- [x] Tests: 78 learning tests pass, covering every exit criterion (a seeded error reproduced, fixed on a copy, applied and watched; a bad fix undone on its own; the same error in a second app fixed without Smith; a lesson in force carries a replay result; a clean case flagged is refused; a third app gets a learned heal before it fails). Related suite: 2,542 passed; the same 5 failures as on the clean base. Frontend: tsc clean; the heal card's tests pass (8).
- Not run: the copy proof against a real generated app (the tests copy a real git tree but stand in for running it), and the replay judge model on real data (it costs money).
## Phase 5: scoped learning and evolution (DONE)
- [x] Tables (migration `lx1229_learning_scopes`): `learning_app_profiles`, `learning_taxonomy`, `learning_reference_patterns`, `learning_experiments`.
- [x] `profiles.py`: each app's type, domain, users, traits and region are read from its Blueprint, using a seeded vocabulary that grows. A term Forge does not know is proposed to the super admin, never one that names anyone. The person can correct the reading (`POST /api/projects/{id}/profile`), and their words beat every later reading. Over 112 local apps, 34 were low confidence.
- [x] `scopes.py`: a lesson holds where the apps it came from had something in common: type × domain, then domain, then type, then everyone. It needs 3 or more contributing organisations; with fewer it stays with one organisation. Weekly, a lesson that recurs, or whose evidence drops below 3 organisations, is narrowed to where it held. An organisation that leaves takes out its events, overlay and profiles.
- [x] Low confidence: an app whose kind Forge is unsure of, and that the person has not confirmed, gets only the lessons for every app, its organisation and itself.
- [x] `needs.py`: a need asked for after the build ("can we export this") becomes a question for the review before the next build of that kind. Once people take it nearly every time, it climbs to a default; the reviewer decides that. A need the requirements already say is shown as settled and is not asked.
- [x] The review before a build (`GET /gates` → `learning`; `GateLearning.tsx`) shows what Forge took the app to be (with Correct), the learned questions and defaults (with "Add this", sent to Smith as the person's ask), and the needs already settled. It also notes "built without learned guidance" or low confidence. The count of lessons used is shown to the super admin only.
- [x] `reference.py`: records, processes (by trigger and what they write) and screens that 3 or more organisations built for the same kind of app become reference patterns. Each shows how often it was kept as first built. Names are refused.
- [x] `rollout.py`: a release with new lessons goes to the canary first: the orgs in `FORGE_LEARNING_CANARY_ORGS` plus about 5% of new builds. Then it goes to 10% of organisations, then to all; every other app keeps the stable release. What is only taken out or narrowed goes to everyone at once. Every hour, builds on the staged release are compared with builds on the stable one. A clear regression rolls the release back on its own and pauses its new lessons. Otherwise, after 48 hours and 20 builds, the reviewer calls the stage.
- [x] `code_merge.py`: only `learning/…` PRs are considered, daily. Anything in the five owner areas (by path or by added lines) goes to the owner. Otherwise the merge needs all of: full CI, the replay library, a second review, the public-repository name scan and a staged deploy (`FORGE_LEARNING_DEPLOY_CMD` / `FORGE_LEARNING_HEALTH_CMD`). Without the deploy commands every PR goes to the owner. After the merge: canary, then all; an unhealthy stage reverts the merge and deploys again.
- [x] `retire.py`, weekly:
  - lessons handed to nobody for 90 days are retired;
  - a lesson superseded by a lower rung is retired;
  - gate questions that prevented nothing in 10 apps are retired; ones taken in 80% of 5 or more apps climb.
  - When the build agents' model changes, every skill and prompt lesson is replayed, and one that fails is paused.
- [x] Reviewer drift check, weekly: a fresh blind review of 5 of last week's accepted calls. A disagreement goes to the owner and changes nothing on its own.
- [x] `experiments.py`: one setting (`node:<step>.model|effort`, `agent:<agent>.model|effort`) is tried on a share of builds. A build's arm is fixed by its run id, through `ModelRouter.for_task`. An arm clearly better than today's (by 10% or more) is kept; an experiment stops at its budget. Cost per arm is taken from the app's model calls during that build.
- [x] Smith: its page carries "Learned since this app was built": improvements newer than the app's release, offered and never applied without a yes.
- [x] `forge_dev.py`: daily, Forge's own git history yields merged PRs (`forge.pr`) and fixes on the same files within 14 days (`forge.post_merge_bug`), grouped by part of Forge.
- [x] Schedule (`events.watch_forever`): each step is committed on its own, so one failure skips nothing else.
  - hourly: counts, then rollout;
  - daily: Forge history and code merges, added to Phase 4's steps;
  - weekly: scopes, reference patterns, retire, drift, experiments.
- [x] Screens:
  - Knowledge map: type × domain grid; a cell's lessons by scope, questions, users, reference patterns, apps and learning curve; proposed terms to keep or refuse.
  - Rollout: the staged release, stage calls, the reviewer's code merges; stop and roll back.
  - Experiments: start, stop, arms with their builds.
  - One app's lessons used: profile, count by scope, references, questions and settled needs, a filterable list with "Turn off for this app".
- [x] Tests: 98 learning tests pass, covering every exit criterion:
  - a new app of a known kind shows its profile and lessons at the gate;
  - the learning curve is drawn for a cell;
  - a canary regression stops on its own;
  - a low-risk PR is merged, deployed and rolled back on a regression;
  - a PR in an owner area is never merged;
  - a model change re-proves skill lessons.
- [x] Related suite: 2,562 passed; the same 5 failures as on the clean base. Frontend: tsc clean; 16 tests pass across the gate, the two reviews and the heal card.
- Changed for earlier phases: a new lesson now reaches the canary first, not every build at once. The Phase 2 test now says so.
- Not run: the drift check, second code review and replay judge with a model on real data (they cost money); a real deploy (no deploy command is set).

## Notes
- The usage ledger `ts` is an epoch float. Its `kind` is blueprint/build/generation (building) or smith.
- On the Blueprint chat path, replies keep only options, diffSummary, status, intent, secret and paymentChoice in their metadata. Smith's turn outcome is `status`: resolved, asked, needs_user, failed, progress.
- Blueprint `changeHistory[].userRequest` holds node tasks (`x:TASK-…`) and Smith's briefs, not the person's words. The person's words are in `conversations`.

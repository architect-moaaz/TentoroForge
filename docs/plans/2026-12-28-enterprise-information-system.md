# Tentoro Enterprise Information System — implementation plan

**Date:** 28 Dec 2026. **Status:** plan only, nothing built. **Base:** smithv5 at 647308e2.

## Contents

- [0. What this is](#0-what-this-is)
- [1. Decisions already made](#1-decisions-already-made)
- [2. Principles that hold in every phase](#2-principles-that-hold-in-every-phase)
- [3. What exists today, and what each phase builds on](#3-what-exists-today-and-what-each-phase-builds-on)
- [4. Architecture](#4-architecture)
- [5. Storage — the `learning` schema](#5-storage--the-learning-schema)
- [6. The knowledge service — API](#6-the-knowledge-service--api)
- [7. How Forge uses it during a build](#7-how-forge-uses-it-during-a-build)
- [8. How Smith uses it](#8-how-smith-uses-it)
- [9. The pipeline](#9-the-pipeline--from-event-to-lesson-to-release)
- [9A. The learning reviewer](#9a-the-learning-reviewer)
- [10. Runtime errors end to end](#10-runtime-errors-end-to-end-the-first-slice)
- [11. Requirements and iterations](#11-requirements-and-iterations)
- [12. Scoped learning](#12-scoped-learning-type-domain-users-traits)
- [13. Learning from AI use, successes, and Forge's own development](#13-learning-from-ai-use-successes-and-forges-own-development)
- [14. Admin screens](#14-admin-screens-admin--learning)
- [15. Privacy, tenancy, safety](#15-privacy-tenancy-safety)
- [16. Phases, tasks and exit criteria](#16-phases-tasks-and-exit-criteria)
- [17. Testing strategy](#17-testing-strategy)
- [18. Cost, budgets and performance](#18-cost-budgets-and-performance)
- [19. Risks and how each is handled](#19-risks-and-how-each-is-handled)
- [20. Open decisions for the owner](#20-open-decisions-for-the-owner)
- [21. Coverage checklist](#21-coverage-checklist-everything-raised-in-the-ideation)

## 0. What this is

Forge and Smith learn from everything that happens:

- every prompt and requirement;
- every app built, and every iteration a person asks for;
- every build failure, repair and review finding;
- every runtime error in a running app;
- every correction a person gives Smith;
- every model call: what it cost, what it produced, what happened next.

Each signal becomes evidence. Evidence is grouped into **patterns**. A pattern becomes a **lesson**. A lesson is:

- placed at the lowest layer that can hold it;
- scoped to where it applies;
- proven against past builds;
- rolled out in stages;
- watched, and retired when no longer needed.

Lessons are versioned as **knowledge releases**. Each build pins a release. The next similar app then starts from everything learned so far, general and specialised.

The success measure is **iterations to yes**: how many changes a person asks for before accepting an app, counting only misreads and missed expectations. Two more measures sit beside it: **Smith's fix rate**, and **runtime errors per 1,000 sessions**.

## 1. Decisions already made

| Decision | Source |
|---|---|
| A runtime fix in a live app is applied straight away, after proof on a copy. No wait for the owner's yes. Automatic rollback if the error or new errors appear. | owner, 28 Dec |
| Learning is kept by app type, domain, users, requirement traits, organisation and app. A similar build draws on its general and specialised learning. | owner, 28 Dec |
| The super admin sees how Forge and Smith learn, in the `/admin` cockpit. | owner, 28 Dec |
| Learning covers every component the build produces: design, data model, business rules, workflows, pages, integrations, words and languages, emails, analytics, sign-in. | owner, 28 Dec |
| **The learning view is for the super admin only.** No organisation sees its own learning screens. People building apps still see their gate questions and can correct the app's profile, because those are part of the build. They see no lesson lists. | owner, 28 Dec |
| **Lessons take effect without the owner's approval.** An independent **learning reviewer** agent makes the call instead (section 9A), over the proof and the staged rollout. | owner, 28 Dec |
| **The reviewer also merges low-risk Forge code** (checks, tests, template and projection fixes, building blocks), after full CI, the full replay library, a second independent review, and a staged deploy with rollback. **Five areas still come to the owner:** sign-in and permissions, tenancy, payments, Forge's own database migrations, and secrets. | owner, 28 Dec |
| **Any change that relaxes the reviewer's own bar comes to the owner.** Tightening can happen on its own. | owner, 28 Dec |
| **The runtime watch window is 24 hours or 200 sessions**, whichever comes later. | owner, 28 Dec |
| **The reviewer's work is shown to the super admin in full:** every decision as it happens, with its reasons, evidence, checks and confidence (section 14, Reviewer). | owner, 28 Dec |
| **Taste lessons follow both the person and the organisation:** an organisation overlay and a person overlay. | owner, 28 Dec |
| **Organisations contribute to platform learning by default.** An organisation's admins can turn this off in Settings. | owner, 28 Dec |
| **Event detail is kept as in section 5.1:** 90 days hot, 13 months for evidence, counts for as long as a lesson needs them. | owner, 28 Dec (left to the plan) |

## 2. Principles that hold in every phase

1. **Push each lesson as low as it will hold.** In order of preference: platform code, then projection rule, then check, then building block, then skill, then prompt text. A lesson that sits at the prompt rung is a gap that still needs closing.
2. **Prompts stay neutral.** Base prompts carry no domain or app examples. Domain knowledge reaches an agent only as lessons matched to this app.
3. **Nothing changes behaviour without proof.** Proof means a replay, or a trial on a copy. An agent saying "fixed" is not proof.
4. **Lessons take effect on proof and an independent review, not on the owner's approval.** The proposer never judges its own lesson. Facts come from code (the prover), and the call comes from the learning reviewer. Hard rules that no agent can override are written in code. The owner keeps three things: the five sensitive code areas, any relaxing of the reviewer's bar, and the cases the reviewer sends up.
5. **The person's own words always win** over any lesson.
6. **Business rules are never assumed silently.** A rule lesson becomes a gate question or a check, never a default.
7. **Every change can be undone.** Each lesson has an off switch, each release can be rolled back, and each build records what it used.
8. **Each phase is useful on its own** and ships behind nothing. There are no feature flags: each phase's output is the real thing at that phase's scope.
9. **The repo is public.** Client names, organisation slugs and client data never appear in code, commits, PRs or lesson text at platform scope.

## 3. What exists today, and what each phase builds on

| Need | Already on smithv5 | Gap |
|---|---|---|
| Build signals | `services/blueprint/run_ledger.py` (`.forge/runs`), `services/blueprint/observer.py`, `page_review.py`, `tsc_gate.py`, `data_gate.py` | Not collected centrally; nothing groups them across apps |
| Runtime signals | `models/runtime_exception.py`, `services/incident_ledger.py` (`.forge/incidents.jsonl`), `services/self_healing.py` | The fix is proven only by the next live run, not on a copy; no rollback; nothing reaches other apps |
| Trials on a copy | `services/smith/trials.py`, `blueprint/process_trials.py`, `rule_trials.py`, `tenancy_trials.py` | Not used by self-healing |
| Expected-behaviour statements | Built on 8 Oct 2026 (`services/expects/`), but **not on smithv5**; only in a stale worktree | Bring it in or rebuild it (Phase 4 depends on it) |
| Fixing existing apps | `services/platform_heals.py`, `services/smith/file_edit.py` patches | Each heal is written by hand |
| Guidance routed to agents | `services/skill_library.py`, `services/skill_router.py`, `services/skills.py` (`block_for`, `bound`, `.forge/skills-org.json`) | Fed only by people; no evidence and no proof behind a skill |
| Conversation memory | `services/smith_memory.py`, `services/smith_recall_enrich.py`, `conversations` | Corrections aren't extracted or labelled |
| Page design memory | `services/page_design_memory.py` | Per app only |
| Cost | `services/build_usage.py`, `agent_spend.py`, `spending.py` | Not joined to outcomes |
| Events and audit | `services/project_event_bus.py` (in process), `audit_service.py` | No durable cross-app stream |
| Components | `services/catalog/workflow_nodes.py` (one node catalogue), the build DAG in `blueprint/orchestrator.py` | No component tag on signals |
| Admin | `frontend/src/app/admin/*` (activity, agents, apps, credits, features, live, orgs, people, status, usage), `routers/admin*.py` | No Learning section |
| Schema migrations | Alembic (`backend/alembic/versions`) | — |

## 4. Architecture

```
   signals                       pipeline                         use
┌────────────┐   ┌─────────────────────────────────────┐   ┌───────────────────┐
│ build      │   │ 1 record   → learning.events        │   │ knowledge service │
│ runtime    │──►│ 2 group    → learning.patterns      │   │  profile          │
│ iterations │   │ 3 sort     (iteration kinds)        │   │  resolve → pack   │
│ Smith      │   │ 4 cause    (cause-finder agent)     │──►│  slice per agent  │
│ model use  │   │ 5 place    rung × scope             │   │  search           │
│ Forge dev  │   │ 6 prove    learning.replay_cases    │   │  record           │
└────────────┘   │ 7 release  learning.knowledge_      │   └────────┬──────────┘
      ▲          │            releases                 │            │
      │          │ 8 watch / retire                    │     build agents, gate,
      │          └─────────────────────────────────────┘     Smith, admin UI
      └──────────────── outcomes flow back ───────────────────────┘
```

New backend package: `backend/services/learning/`

| Module | Job |
|---|---|
| `events.py` | Record format, `record()`, scrubbing, batching to the DB |
| `adapters/` | One adapter per existing source: run ledger, incidents, runtime exceptions, observer and review findings, trials, conversations, spend, Blueprint versions, git and PRs |
| `provenance.py` | Writes and reads `.forge/provenance.json`; the stamp marker in each file |
| `signatures.py` | Normalises an error or finding into a stable signature |
| `patterns.py` | Groups events into patterns; counts apps and organisations |
| `iterations.py` | Sorts each iteration into misread, unsaid, taste or changed mind |
| `causes.py` | The cause-finder agent; traces a pattern upstream along the component chain |
| `placement.py` | Chooses a rung and a scope; generalises the text and removes organisation details |
| `lessons.py` | The lesson record and versions; status changes; carriers |
| `replay.py` | The replay library; runs candidates against it (the **prover**) |
| `reviewer.py` | The **learning reviewer**: decides accept, narrow, push down, reject; go on, hold, roll back; retire or rework. Writes its reasons. |
| `hard_rules.py` | The rules no agent can override, checked in code before and after the reviewer |
| `code_merge.py` | Reviewer-merged Forge PRs: the risk classifier for the five sensitive areas, the second review, the staged deploy and rollback |
| `releases.py` | Builds and pins knowledge releases; staged rollout; automatic stop |
| `profiles.py` | App profile: facets, confidence, embedding; similarity search |
| `knowledge.py` | **The knowledge service** that Forge and Smith call (section 6) |
| `experiments.py` | Experiments on build settings |
| `retire.py` | Retirement; decay; re-proof after a model change |
| `jobs.py` | Scheduled jobs: hourly grouping, daily drafting, weekly digest |

New routers: `routers/admin_learning.py` (super admin) and `routers/learning.py` (only what a build needs at the gate: the profile and the questions; no lesson lists).

New UI: `frontend/src/app/admin/learning/*`, plus the lessons-used panel in the build gate.

## 5. Storage — the `learning` schema

All tables live in Forge's own Postgres, in schema `learning`, created by Alembic. Large evidence goes to object storage (S3 bucket `forge-learning-evidence`, keys by event id). pgvector is used for embeddings; it's already used for image search.

### 5.1 `learning.events` (partitioned by month)

| Column | Type | Notes |
|---|---|---|
| id | uuid | |
| at | timestamptz | |
| kind | text | `build.node`, `build.repair`, `review.finding`, `runtime.error`, `runtime.silent`, `iteration`, `smith.turn`, `smith.correction`, `model.call`, `gate.answer`, `forge.pr`, `forge.post_merge_bug` |
| org_id, project_id | uuid null | Null for Forge-development events |
| component | text | From the node catalogue: `design`, `data_model`, `business_rules`, `workflows`, `pages`, `integrations`, `words`, `languages`, `emails`, `analytics`, `sign_in` |
| node | text | The build node or agent that produced the thing involved |
| release_id | int | The knowledge release in force |
| model | text | |
| outcome | text | `ok`, `accepted`, `corrected`, `repaired`, `failed`, `rolled_back` |
| cost_usd, tokens_in, tokens_out, ms | numeric/int | |
| signature | text null | Filled by `signatures.py` |
| payload | jsonb | Small; already scrubbed |
| evidence_key | text null | Object-storage key for large evidence |
| contributes | bool | Copied from the organisation's choice when the row is written |

**Retention:**

| What | Kept | Why |
|---|---|---|
| Event rows with `payload`, in Postgres | 90 days, then reduced to monthly counts per signature, component, scope and outcome | Grouping and cause-finding need recent detail. After 90 days the counts are enough for trends. |
| Evidence in object storage (stack traces, diffs, transcripts, screenshots) | 13 months, then deleted | A full year covers seasonal apps and at least one model change, so old lessons can be re-proven against real evidence. |
| Evidence linked to a replay case of a lesson in force | As long as the lesson is in force, plus 90 days after it retires | A lesson must stay provable. |
| Patterns, lessons, lesson versions, releases | Kept permanently, with counts and hashes only | This is Forge's history, and it holds no personal data. |
| An organisation that is deleted, or asks for erasure | Its events and evidence are deleted at once, whatever the table above says | Section 12. |

Personal data never reaches any of these, because it is scrubbed at source (section 15).

### 5.2 `learning.patterns`

id, signature, kind, component, title (generalised), first_seen, last_seen, apps, orgs, events, trend, status (`no_lesson`, `candidate`, `in_force`, `recurring_despite_lesson`, `not_a_fault`), lesson_id, scope_hint (jsonb).

### 5.3 `learning.lessons` and `learning.lesson_versions`

- `lessons` holds one row per lesson: id (`L-0001`…), current_version, status (`candidate`, `proving`, `approved`, `in_force`, `paused`, `retired`), created_at.
- `lesson_versions` is immutable. Its fields:
  - lesson_id, version;
  - `statement` and `cause` (text people read);
  - `components` (text[]);
  - `rung`: `platform_code`, `projection_rule`, `check`, `building_block`, `skill`, `prompt`; or for requirement lessons, `platform_default`, `type_default`, `org_default`, `gate_question`, `agent_note`;
  - `ladder` (`build` or `requirement`);
  - `scope` (jsonb: level, type, domain, users[], traits[], org_id, project_id);
  - `applies_when` (a matchable condition);
  - `carrier` (jsonb: kind and reference: a skill id, check id, block id, commit or PR, or a Blueprint fragment);
  - `evidence` (jsonb: pattern ids, app and organisation counts);
  - `proof` (jsonb: replay result, trial ids);
  - `replaces`, `approved_by`, `approved_at`;
  - `embedding` (vector).

### 5.4 `learning.knowledge_releases`

id (v1, v2…), created_at, forge_commit, entries (jsonb list of lesson id and version), rollout (`canary`, `orgs:[…]`, `all`), measures_at_release (jsonb), stopped_reason. House rules and taste live in two **overlays**:
- `learning.org_overlays`: one version per organisation;
- `learning.person_overlays`: one version per person. It holds only taste (look, layout, wording preferences), never an organisation's content, names or data, so it can follow the person into any organisation.

### 5.5 `learning.app_profiles`

project_id, type, domain, users[], traits[], region, each with a confidence; confirmed_by_person (bool); requirements_embedding (vector); created_at.

### 5.6 `learning.taxonomy`

A controlled vocabulary for types, domains, user groups and traits, with synonyms. It grows: new values are proposed by `profiles.py` and approved in the admin.

### 5.7 `learning.reference_patterns`

type, domain, component, fragment (jsonb: anonymised Blueprint part), orgs (count, at least 3), apps, uses, accepted_rate.

### 5.8 `learning.replay_cases`

id, source (`incident`, `iteration`, `statement`, `review`), scope, inputs_key (object storage: requirements, Blueprint snapshot, failing action), expected (jsonb), last_run, pass.

### 5.9 `learning.experiments`

id, setting (for example `node:page_writer.model`), arms (jsonb), share, measure, started, status, result.

### 5.10 Inside each app (not in the database)

- `.forge/provenance.json`: maps each generated file (and line ranges where useful) to its node or agent, the lessons applied and the release. The file itself carries only a short marker comment.
- `.forge/knowledge/pack.json`: the resolved pack the build used (section 7).
- The run ledger gains a `lessons_used` record.
- `.forge/cache` is already left out of the self-hosting export; `.forge/knowledge` is exported, because it explains the app.

## 6. The knowledge service — API

`services/learning/knowledge.py`. Forge and Smith call only this; nothing else reads the tables.

| Call | Returns |
|---|---|
| `profile(requirements, blueprint=None)` | An `AppProfile`: facets with confidence, plus an embedding |
| `resolve(profile, org_id, release=None)` | A `KnowledgePack`: lessons matched, ranked and with conflicts settled, plus reference patterns and gate questions, pinned to the release and overlay |
| `slice(pack, node)` | The lessons for one agent, within its budget, grouped by carrier |
| `search(question, profile, k)` | Reference patterns and lessons by similarity (for the long tail) |
| `similar_fixes(signature, profile)` | Proven fixes for that signature, platform first |
| `why(project_id, path_or_decision)` | Provenance, then lesson, then evidence (generalised outside the organisation) |
| `new_since(project_id)` | Lessons in force that apply to the app but are newer than its pinned release |
| `record(event)` | Writes to the stream |

**How conflicts are settled, in order:**
1. the person's words (requirements and conversation);
2. the organisation overlay (its house rules govern its own apps);
3. the person overlay (their taste, where the organisation sets nothing);
4. the most specific proven lesson;
5. the more general lesson.

Ties go to the lesson with more evidence, then the newer one.

**Fallback:** if the service is unavailable, the build carries on with what's built into the code (code-rung lessons are always present) and records `pack: unavailable`. The gate shows "built without learned guidance". It never fails silently.

## 7. How Forge uses it during a build

1. **Profile.** After the requirements are read (`requirements documents are read` at upload), `profile()` runs. The approval gate shows the profile, and the person can correct it. A correction is recorded as an event.
2. **Pin.** The orchestrator pins `release_id` and the organisation overlay version into the run ledger.
3. **Resolve once.** `resolve()` writes `.forge/knowledge/pack.json`, in the same pattern as `.forge/skills-org.json`. Agents on fan-out threads read the file.
4. **Gate.** Learned gate questions join the approval gate, and requirement defaults are shown as proposed decisions ("from lesson L-0xxx").
5. **Composition pass.** Requirement-ladder defaults merge into the Blueprint draft, marked with the lesson id.
6. **Per node.** `slice(pack, node)` uses the node catalogue to match components.
   - Skill and prompt carriers are rendered next to `skills.block_for(agent)`, in a fixed "lessons for this app" section placed early in the input so it caches.
   - Building blocks appear in the agent's SDK guide.
   - Check carriers register with the observer as extra checks, so a failed check means a repair.
7. **Search on demand.** Agents get a `search_knowledge` tool for patterns from similar apps.
8. **Provenance.** Each writer of generated files updates `.forge/provenance.json`.
9. **Record.** `lessons_used`, outcomes, repairs and costs go to the stream.
10. **Rebuild of an old app.** It uses the pinned release, unless the owner accepts the upgrade. Smith shows what would change.

## 8. How Smith uses it

- **On each turn,** Smith loads the app's pinned pack, the organisation overlay, and `new_since()`. New lessons appear as offers ("3 improvements apply to your app").
- **Tools:** `why`, `similar_fixes`, `search_knowledge`, `lessons_for(component)`.
- **Runtime error:** `similar_fixes()` is tried first. A proven platform fix is applied through the copy-proof path (section 10). If none exists, Smith reasons as today.
- **Write-back:** every turn records its outcome (fixed, not fixed with a reason, question asked). Corrections are extracted by `iterations.py` with their kind.
- **Recall:** `smith_recall_enrich` adds the app's top lessons, so Smith follows the same rules as the build.

## 9. The pipeline — from event to lesson to release

| Step | When | What |
|---|---|---|
| Record | as it happens | Adapters write events; scrubbing at source |
| Group | hourly job | `signatures.py` + `patterns.py`; counts by app and organisation; trends |
| Sort | on each iteration | `iterations.py` labels the kind; uncertain cases ask the person once ("was this a fix or a new idea?") |
| Find the cause | daily, per new pattern above its threshold | Agent reads evidence and provenance and walks upstream: requirements → data model → business rules → workflows → pages → design. Output: the cause and the earliest component |
| Place | with the cause | Rung on the right ladder plus scope; generalised text; carrier drafted (skill text, check, block, PR, Blueprint fragment) |
| Prove | on each candidate | Replay the cases it came from (they must now pass) and the scoped library (no regressions); trials on copies for runtime fixes |
| Review | on each proven candidate | The learning reviewer decides (section 9A). Code-rung lessons become PRs; the reviewer merges low-risk ones, and the five sensitive areas go to the owner. The super admin sees every decision in "Recent changes" and can undo it. |
| Release | once accepted (or merged and deployed) | New release; staged: canary apps (a test organisation plus a small share of new builds), then 10% of organisations, then all; at least 48 hours and 20 builds per stage. At each stage the reviewer decides go on, hold or roll back. A clear regression rolls back automatically, without waiting for the reviewer. |
| Watch | continuous | Recurrence counter; `recurring_despite_lesson` flagged at once |
| Retire | weekly job | Lessons unused for 90 days, superseded by a lower rung, or whose evidence was from an old model and fails re-proof |

**Thresholds (first values, tuned later):**
- a pattern needs 3 apps to draft a lesson (1 app for runtime errors with a stack trace);
- a lesson needs 3 organisations to reach type, domain or platform scope;
- flip-flop guard: undoing a lesson younger than 30 days needs twice its evidence.

**Hard rules** (`hard_rules.py`, checked in code before the reviewer sees a lesson and again before release). A lesson that breaks one is refused, whatever the reviewer says:
- it passes every replay case it came from;
- its whole scoped library passes with no regressions;
- a business-rule lesson is a gate question or a check only, never a default;
- above organisation scope, the generalisation check finds no names, data or wording;
- tenancy and personal-data rules hold;
- it never overrides the person's own words.

**Lesson budget:** each agent gets at most 12 skill and prompt lessons per build, ranked. A new one has to outrank an old one.

## 9A. The learning reviewer

Takes the call the owner would otherwise take. Built in `services/learning/reviewer.py`.

### Four roles, kept separate

| Role | Who | Does |
|---|---|---|
| Proposer | `causes.py`, `placement.py` (agents) | Finds the cause, drafts the lesson, picks the rung and scope |
| Prover | `replay.py`, trials, `tsc_gate`, statements (code) | Produces facts: pass and fail, measures |
| Reviewer | `reviewer.py`: its own instructions, a different model from the proposer where one is available | Reads the evidence and the proof, **not the proposer's argument**, and decides |
| Watcher | `releases.py` (code), plus the reviewer at each stage | Tracks measures during rollout; automatic rollback on a clear regression |

### Decisions

| When | Choices |
|---|---|
| Before rollout | accept · accept at a narrower scope · send back to a lower rung · reject · send to the owner |
| At each rollout stage | go on · hold (more builds needed) · roll back |
| After rollout | keep · retire · rework (when the pattern recurs despite the lesson, or the lesson goes unused) |

Each decision is stored as `learning.reviews`, with these fields:
- id, lesson_id, version, stage;
- decision, confidence;
- `relied_on` (the evidence and proof ids it read);
- `checked` (the list of what it checked);
- `reasons` (plain text, written as a person would);
- model, at.

### Sent to the owner ("Needs a look") instead of being decided

- the reviewer's confidence is below 0.7;
- the evidence conflicts (the same signature is fixed by two lessons that disagree);
- it's the first lesson for a new domain or type × domain;
- it's a code PR that touches one of the five sensitive areas.

### Forge code PRs

`code_merge.py` classifies each drafted PR by the paths and symbols it touches. It sends to the owner anything touching:
- sign-in and permissions (`auth`, `get_current_user`, `org_access`, role and grant code);
- tenancy (ownership scope, tenant checks);
- payments (gateways, `payments/`);
- Forge's own Alembic migrations;
- secrets (key handling, `.env` readers, encryption at rest).

Every other PR is merged by the reviewer only when all of these hold:
1. the full CI suite passes;
2. the full replay library passes;
3. a second, independent code review finds nothing, using the same kind of review run on PRs today;
4. the public-repo scan finds no client names or organisation slugs;
5. the deploy is staged (canary, then all) with automatic rollback on a measure regression or new errors.

A merged PR's lesson enters the release after its deploy.

### Who reviews the reviewer

- **Accuracy is measured.** It counts how many accepted lessons were rolled back or reworked later, and how many rejected patterns kept costing iterations. The result is shown on the Learning overview and the Reviewer screen.
- **Its bar can't relax itself.** The reviewer's criteria (thresholds, scopes, checks) are versioned like lessons. A change that tightens them can happen on its own. A change that relaxes them is always sent to the owner.
- **Drift check.** Each week a sample of its accepted decisions is re-reviewed blind by a fresh reviewer run. Disagreements are shown to the owner.

## 10. Runtime errors end to end (the first slice)

1. **Capture.** `runtime_exceptions` and the incident ledger, plus silent failures (section 10.2) and complaints in chat ("it's slow", "the total is wrong").
2. **Signature.** The normalised stack plus the generated file, from provenance: node, lessons, release.
3. **Fix this app.** Smith (`self_healing`) produces the fix. `similar_fixes()` first.
4. **Copy proof** (new, in `self_healing`):
   1. make a throwaway copy of the app and its data (the `smith/trials` machinery);
   2. **reproduce first**: the failing action must fail before the fix. If it can't be reproduced, the fix isn't applied, the error stays open, and the owner is told;
   3. apply the fix on the copy, then run the failing action, `tsc_gate`, and the app's expected-behaviour statements. If the fix includes a migration, it runs on the copied data.
5. **Apply live** at once. Record the commit and the release.
6. **Watch window** (24 hours or 200 sessions, whichever comes later; decided by the owner): the same signature, or new errors in the files touched, mean an automatic revert to the previous commit and a note to the owner.
7. **Tell the owner** in Smith's chat: what broke, what changed, the proof, and a one-click undo.
8. **Learn.** A proven fix is a strong event, grouped across apps. If the author was a platform node or lesson, a platform lesson is drafted. Existing apps get a generated heal in `platform_heals` style when the fix doesn't change meaning. Meaning-changing fixes in other apps are offered through Smith's `new_since()`.

### 10.1 Locks

Self-healing and builds use one lock per app (the existing `_wait_until_idle` becomes a real lock), so two writers never touch one app at the same time.

### 10.2 Silent failures

- The app's expected-behaviour statements run as scheduled live checks on a copy (nightly, plus after each deploy). A statement that passed at build time and now fails is a `runtime.silent` event.
- `button_audit` and `accessibility_audit` results feed in the same way.

## 11. Requirements and iterations

- **What counts as an iteration:** any Smith turn or editor change after the first accepted build that changes the Blueprint. It's recorded with the person's words, the Blueprint diff (from Blueprint versions) and the requirements at build time.
- **Sorting** (`iterations.py`, model plus rules):
  - **misread:** asked for, built differently;
  - **unsaid:** expected, never asked;
  - **taste:** look or wording. It goes to both the person overlay and the organisation overlay. If two or more people in the organisation show the same taste, it becomes an organisation house rule; until then it is the person's;
  - **changed mind:** new scope, excluded from learning.

  Below a confidence threshold, the person is asked once.
- **Where each kind goes:**
  - misread → the build ladder;
  - unsaid → requirement-ladder defaults for that type or domain;
  - taste → person overlay and organisation overlay, never the platform;
  - changed mind → nothing.
- **Learned gate questions** track how many later iterations they prevented; a question that prevents none is retired.
- **Traceability:** each requirement links to its decision, the pages and processes built from it, its statements and its iterations. This is stored in the Blueprint (requirement ids already flow through the composition pass) plus `learning.events`.
- **Measure:** iterations to yes, for each app and for each type × domain (the learning curve).

## 12. Scoped learning (type, domain, users, traits)

- **Scope levels:** platform, type, domain, type × domain, users, traits, organisation, app.
- **Profile** (`profiles.py`): facets from the requirements and Blueprint, with confidence, plus an embedding. The person confirms them at the gate.
- **Climbing** happens on repetition, subject to the 3-organisation threshold. A lesson that fails in another domain narrows back.
- **Reference patterns:** anonymised Blueprint fragments, only where at least 3 organisations stand behind them. Offered through `resolve()` and `search()`.
- **Cold start:** a new type × domain falls back to the type and the platform; the build is marked low confidence, and the gate asks more.
- **Erasure:** if an organisation is deleted, its evidence goes. Counts are recomputed, and a lesson that drops below its threshold moves back down a scope.

## 13. Learning from AI use, successes, and Forge's own development

- **AI use:** each `model.call` event carries the node, model, tokens, cost, latency and outcome. `experiments.py` tests one setting at a time on a small share of builds (model per node, thinking level, retries, batch sizes), within a learning budget in `spending`, and keeps the winner. A new model version triggers a full replay and re-proof of skill and prompt lessons.
- **Successes:** a Blueprint decision accepted without change in N similar apps strengthens its reference pattern. A Smith fix the person accepted raises that fix's weight in `similar_fixes`.
- **Forge's own development:** adapters read git and GitHub for PRs, review comments, post-merge bug fixes and deploy failures. These produce `forge.*` events and the same patterns. Lessons here usually become checks or tests in Forge's own CI, drafted as PRs.
- **Forge changelog:** every lesson put in force writes one line, in plain words: what changed, why, and the evidence counts.

## 14. Admin screens (`/admin` → Learning)

| Screen | Contents | Phase |
|---|---|---|
| Overview | The 4 headline measures with trends; lessons by rung; **by component** (lessons, recurring patterns, share of iterations, trend, built-in vs guidance, upstream causes); this week | 1 (numbers), 2 (patterns), 3 (lessons) |
| Patterns | Grouped signatures, component filter, status, apps and organisations, trend | 2 |
| Lessons | List and filters (ladder, rung, scope, component, status); lesson page: what happens, why, evidence, proof, history, actions (approve, reject, push down a rung, pause, retire, roll back) | 3 |
| Recent changes | Every reviewer decision with its reasons, evidence and proof, plus a one-click undo; code PRs it merged; "Needs a look" for the cases it sent up, sensitive-area PRs and any relaxing of its bar | 3 |
| Reviewer | The reviewer's work, shown in full (section 14A) | 3 |
| Smith | Fix rate trend; fix rate by kind of ask; why turns ended unfixed; corrections and what each became; per-organisation knowledge; "ask Smith" | 3 |
| Requirements | Iterations by kind for each type; learned defaults; gate questions and the iterations each prevented | 3 |
| Knowledge map | Type × domain grid: apps, organisations, lessons, confidence, held cells; a cell's learning curve, scopes, questions, users, building blocks | 5 |
| Experiments | Settings being tried, the winners, what they cost | 5 |
| Replay library | Size, coverage, pass rate | 4 |
| Releases | Each release: what entered and left, measures, rollout stage, stop or rollback | 5 |
| Changelog | Plain timeline of how Forge changed | 3 |

### 14A. The Reviewer screen

Everything the learning reviewer does is shown to the super admin. Nothing it decides is hidden or summarised away.

- **Live feed:** every decision as it happens, at every stage (before rollout, each rollout stage, after rollout, code merges). Each shows: the lesson or PR, the decision, its confidence, and its reasons in plain words.
- **One decision, opened:**
  - the evidence it read, linked;
  - the proof results it relied on;
  - each item on its checklist, passed or failed;
  - the hard-rule results;
  - for a code PR: the CI run, the replay run, the second review, the risk classification and the deploy stages;
  - what happened afterwards: kept, rolled back or reworked.
- **Sent to you:** the cases it sent up, each with why (low confidence, conflicting evidence, a new domain, a sensitive area, a relaxed bar), plus the choices to accept, reject or narrow.
- **Rollout calls:** each release's stages, the measures the reviewer saw, and its go on, hold or roll back.
- **Its record:**
  - accuracy over time: accepted lessons later rolled back or reworked, and rejected patterns that kept costing iterations;
  - decisions by kind and by component;
  - its confidence against its outcomes;
  - the weekly blind drift-check disagreements.
- **Its criteria:** every version, what tightened on its own, and what relaxing waits for you.
- **Overrule:** on any decision the super admin can undo it, reverse it, or narrow it. That override is itself recorded, and counts toward the reviewer's accuracy.
- **Notices:** an immediate notice for a rollback, for anything sent up, and for a code merge; everything else goes in the weekly digest.

**Lessons used panel (super admin only):** for any build, opened from Apps or Lessons. It shows the profile, the count by scope, reference apps, added questions, what was settled in favour of the person's words, low-confidence areas, a filterable list, "turn a lesson off for this build", and the release number. Phase 5.

**What the person building sees:** no learning screens. At the gate they confirm or correct the app's profile ("a booking app for a clinic") and answer the questions, including those added from learning. Requirement defaults appear as ordinary proposed decisions they can change.

There is no organisation view of learning; the learning view is for the super admin only.

Every admin action is audited under the real actor, as impersonation is today.

## 15. Privacy, tenancy, safety

- **Scrubbing at source.** Personal data is scrubbed in `events.py` before a row is written: emails, phones, names from the app's people tables, record values, secrets by pattern. Signatures and code locations stay. Tests prove a seeded email never reaches `learning.events`.
- **Tenancy.** Organisation-scope and app-scope rows carry `org_id`. Organisation reads go through `require_org_member`. The super admin reads across organisations through `/api/admin/learning/*` only.
- **Contribution, on by default.** Every organisation contributes to platform and domain learning unless its admins turn it off in Settings. When it's off, events are written with `contributes=false` and count only toward that organisation's own lessons. Every organisation still receives platform lessons. The setting says plainly what is shared (generalised patterns and counts, never names, data or wording).
- **Person overlays** hold taste only, and follow the person across organisations. Deleting a person's account deletes their overlay.
- **Learning screens are reachable by the super admin only** (`/api/admin/learning/*`, behind the super admin role). `routers/learning.py` serves only what a build needs: the gate's profile and questions.
- **Generalisation step.** Before a lesson climbs above organisation scope, its text and carrier are rewritten without names, data or wording, and checked by a deny-list plus a model pass. The super admin sees the result in the queue.
- **Public repo.** Drafted PRs pass the same generalisation, plus a scan for organisation slugs and client names, before they're opened.
- **Erasure.** Section 12. Also: the evidence in object storage is deleted with the organisation.
- **Never:** a lesson silently changes who can see what, or the shape of data, in a live app. Those reach existing apps only through Smith's offer, proven on a copy and accepted by the owner. The one exception is the runtime-error fix the owner decided on, which is proven on a copy and rolled back automatically.
- **Resisting bad input:** one person's corrections shape only their app; organisation scope needs repeated evidence; platform scope needs several organisations.

## 16. Phases, tasks and exit criteria

Rough sizes assume one engineer with Claude Code. Each phase merges on its own.

### Phase 0 — baseline (about 1 week)

- [ ] Define the measures exactly: iterations to yes (with a first, rule-based sorting), Smith fix rate, runtime errors per 1,000 sessions, repairs per build, cost per app.
- [ ] A one-off script computes them for the last 90 days from conversations, Blueprint versions, run ledgers, `runtime_exceptions` and spend rows.
- [ ] Save the baseline to `docs/plans/` as a dated table. No client names.
- **Exit:** baseline numbers agreed with the owner.

### Phase 1 — the stream, provenance and the overview (about 3 weeks)

- [ ] Alembic: `learning` schema; `events` (partitioned); `knowledge_releases` with a v1 "empty" release.
- [ ] `events.py`: record format, scrubbing, batching; tests for scrubbing.
- [ ] Adapters:
  - run ledger and repairs;
  - observer and page-review findings;
  - `runtime_exceptions` and the incident ledger;
  - self-healing outcomes;
  - Smith turns (outcome, kind of ask);
  - spend and usage (`model.call`);
  - Blueprint version diffs (`iteration`, not yet sorted).
- [ ] `provenance.py`: every writer of generated files records node, lessons (empty for now) and release; marker comment; tests that each projection and page writer stamps.
- [ ] Release pinning in the orchestrator and run ledger (pins v1).
- [ ] The organisation contribution setting (stored, honoured by `events.py`).
- [ ] `routers/admin_learning.py` overview endpoint; `frontend/src/app/admin/learning/page.tsx` overview with real measures and the by-component counts.
- **Exit:** every build, Smith turn and runtime error in the local stack produces events; every generated file can be traced to its author; the overview shows real numbers that match the baseline method.

### Phase 2 — patterns and sorting (about 3 weeks)

- [ ] `signatures.py` (stack normalisation, finding normalisation, component plus node) with fixtures from real errors.
- [ ] `patterns.py` plus the hourly job; app and organisation counts; trend.
- [ ] `iterations.py`: model plus rules; the one-tap "fix or new idea?" question in Smith's chat; labelled events.
- [ ] Patterns screen with the component filter; the by-component section with recurring counts and upstream causes (from provenance only, for now).
- **Exit:** the top 20 patterns on the local and UAT data are recognisable to the owner as real, repeated problems; sorting agrees with a hand-labelled sample at 85% or better.

### Phase 3 — lessons, the queue, Smith screen, changelog (about 4 weeks)

- [ ] Alembic: `patterns`, `lessons`, `lesson_versions` (pgvector).
- [ ] `causes.py` (cause-finder agent, upstream walk), `placement.py` (rung, scope, generalisation, carrier draft), `lessons.py` (statuses, versions).
- [ ] Carriers:
  - skill → created in `skill_library` and routed by `skill_router` (no new delivery path);
  - check → drafted as a PR adding an observer check;
  - building block / code / projection → drafted PR;
  - requirement defaults and gate questions → stored as Blueprint fragments and gate entries.
- [ ] PR drafting with the generalisation step and the public-repo scan; PRs are opened automatically. In this phase every PR is merged by the owner; the reviewer merges from Phase 5.
- [ ] `hard_rules.py`; `reviewer.py`, with decisions before rollout and `learning.reviews` (Alembic); "Needs a look".
- [ ] The reviewer's criteria, versioned; tightening is automatic, relaxing goes to the owner.
- [ ] Release builder: an accepted lesson produces a new release on its own (no staging yet: canary = the super admin's own test organisation, until Phase 5).
- [ ] Person and organisation overlays (Alembic: `org_overlays`, `person_overlays`); taste routed to both.
- [ ] The contribution setting in organisation Settings, on by default.
- [ ] Screens: Lessons list and page with actions; Recent changes; Reviewer; Smith; Requirements; Changelog.
- [ ] Reviewer screen in full (section 14A): live feed, decision pages, sent-up cases, record, criteria, overrule; immediate notices for rollbacks, sent-up cases and code merges.
- [ ] Lesson budget per agent in `slice()`.
- [ ] `knowledge.py` first version: `resolve` and `slice` over platform and organisation scope only; `pack.json`; delivery next to `skills.block_for`.
- **Exit:**
  - at least 5 real lessons have gone from pattern to in force on the reviewer's call, including one skill and one check, plus one code PR merged by the owner;
  - their patterns show "no repeat since";
  - a seeded bad lesson is refused by the hard rules even when the reviewer is told to accept it;
  - an undo from Recent changes restores the earlier release.

### Phase 4 — proof and runtime errors end to end (about 4 weeks)

- [ ] Bring the expected-behaviour statements (`services/expects/`) onto smithv5, or rebuild them: the contract field, the build node, the runner on a reset DB copy.
- [ ] Alembic: `replay_cases`. `replay.py`: cases from incidents, iterations, statements and review findings; scoped runs; results on the lesson.
- [ ] Self-healing copy proof: reproduce first, fix on the copy, failing action plus `tsc_gate` plus statements, migration on the copied data; then apply live.
- [ ] Watch window and automatic revert; owner note with a one-click undo.
- [ ] The per-app lock shared by self-healing and builds.
- [ ] `similar_fixes()` and Smith using it first.
- [ ] Generated heals: a proven, meaning-preserving platform fix becomes a `platform_heals`-style heal for existing apps.
- [ ] Silent failures: scheduled statement runs, plus button and accessibility audits as events.
- [ ] Replay library screen.
- **Exit:**
  - a seeded runtime error in a test app is reproduced, fixed on a copy, applied, and watched;
  - a seeded bad fix is reverted on its own;
  - the same error seeded in a second app is fixed from `similar_fixes()` without new reasoning;
  - every lesson in force carries a replay result.

### Phase 5 — scoped learning and evolution (about 5 weeks)

- [ ] Alembic: `app_profiles`, `taxonomy`, `reference_patterns`, `experiments`, `org_overlays`.
- [ ] `profiles.py`: profile at the gate, the person's correction, similarity.
- [ ] `resolve()` across every scope; settling conflicts; reference patterns; `search_knowledge` tool for agents; learned gate questions and requirement defaults at the composition pass.
- [ ] Climbing and narrowing between scopes, with the 3-organisation rule; erasure recomputation.
- [ ] Staged rollout: canary, then organisations, then all; reviewer decisions at each stage; automatic rollback on a clear regression; release screen.
- [ ] `code_merge.py`: risk classifier for the five areas; second independent review; reviewer merge; staged deploy of Forge with automatic rollback.
- [ ] The reviewer's weekly blind drift check.
- [ ] `retire.py`: decay, supersession, model-change re-proof.
- [ ] `experiments.py` within a learning budget in `spending`.
- [ ] Smith: `new_since()` offers; `why()`.
- [ ] Screens: Knowledge map, Experiments, Releases; the **lessons used** panel at the build gate.
- [ ] The Forge-development adapter (git and GitHub) and its patterns.
- **Exit:**
  - a new app of a known type × domain shows its profile and lessons used at the gate;
  - the learning curve is drawn for at least one cell;
  - a release whose measure got worse in canary stops on its own;
  - a low-risk code PR is merged and deployed by the reviewer and rolled back on a seeded regression;
  - a PR touching a sensitive area is never merged by the reviewer;
  - a model change re-proves the skill lessons.

### Phase 6 — ongoing

- Tune the thresholds and budgets from data.
- Move the event stream to a dedicated store if its volume demands it (only `patterns.py` reads it directly).

## 17. Testing strategy

- **Unit tests** per module, written the house way: one behaviour per file, named as the behaviour. For example:
  - `test_a_scrubbed_event_keeps_no_email.py`
  - `test_a_lesson_needs_three_orgs_to_reach_a_domain.py`
  - `test_the_persons_words_win_over_a_lesson.py`
  - `test_a_fix_that_cannot_be_reproduced_is_not_applied.py`
  - `test_a_fix_whose_error_returns_is_reverted.py`
  - `test_a_build_records_the_release_it_used.py`
  - `test_a_generated_file_names_its_author.py`
  - `test_changed_mind_teaches_nothing.py`
  - `test_a_held_lesson_stays_with_its_org.py`
  - `test_the_reviewer_cannot_accept_a_lesson_that_fails_its_replay.py`
  - `test_the_reviewer_never_reads_the_proposers_argument.py`
  - `test_a_pr_touching_payments_goes_to_the_owner.py`
  - `test_relaxing_the_reviewers_bar_goes_to_the_owner.py`
  - `test_a_low_confidence_call_is_sent_up.py`
- **Each new test fails on the old code and passes with the change,** as in recent rounds.
- **End-to-end on the local stack:** seed three apps of one type in two organisations with the same fault, and watch it go from pattern to lesson to release to a fourth app that doesn't repeat it.
- **Privacy tests:**
  - seeded personal data never appears in `learning.*`;
  - an organisation's reads never return another organisation's rows;
  - a drafted PR containing a seeded client name is refused.
- **Regression:** the full backend and frontend suites before each merge. Known failures that already exist are listed, not hidden.
- **The replay library is itself a test suite.** Once it exists, every Forge PR runs its scoped subset in CI.

## 18. Cost, budgets and performance

- **A learning budget** in `spending`, separate from build spend. It covers the cause-finder, sorting, generalisation, replays and experiments, with a monthly cap. When the cap is reached, drafting pauses but recording continues.
- **Replays run only the scoped subset** of the library, plus a nightly full run.
- **`resolve()` runs once per build** and is cached in `pack.json`; agents never query the DB in the hot loop.
- **The lessons section sits early and stays stable** in agent inputs, for prompt caching.
- **Event writes are batched and async.** A failed write never fails a build; it's logged, retried, and counted.

## 19. Risks and how each is handled

| Risk | Handling |
|---|---|
| Wrong sorting (a change of mind labelled as a misread) | One-tap question below the confidence threshold; hand-labelled checks in Phase 2 |
| Lessons that make things worse (higher risk now that no person approves them) | Hard rules and the learning reviewer; proof before release; staged rollout with minimum time and builds per stage; automatic stop and rollback; "recurring despite lesson" flag; Recent changes with one-click undo |
| The reviewer makes wrong calls, or drifts | Hard rules in code it can't override; accuracy measured and shown; weekly blind drift check; low-confidence cases sent up; its bar can't relax without the owner |
| The reviewer and proposer agree for the wrong reason | Separate instructions, a different model where available, and the reviewer sees evidence and proof only, never the proposer's argument |
| A reviewer-merged code change breaks the platform | Five sensitive areas excluded; full CI, full replay and a second review; staged deploy with automatic rollback |
| A person's taste overriding an organisation's brand | The organisation overlay wins over the person overlay in that organisation's apps |
| The knowledge base piles up | Per-agent budget; retirement; push-down; supersession |
| Leaks between organisations | Tenancy on rows; 3-organisation rule; generalisation step; privacy tests; contribution choice |
| Client names in the public repo | Scan before opening a PR; generalised text only |
| Two writers on one app | One per-app lock for self-healing and builds |
| Model drift | Re-proof on a model change; lessons record the model they were proven on |
| Learning cost runs away | A learning budget with a cap |
| Statements missing on smithv5 | Phase 4 starts by bringing them in |
| Bad input from one person | Scope rules; repeated evidence across organisations |
| The service is unavailable during a build | Fallback to built-in code; recorded and shown at the gate |

## 20. Open decisions for the owner

Decided on 28 Dec (section 1): the view is for the super admin only; lessons take effect without approval; taste follows the person and the organisation; organisations contribute by default; retention as in 5.1.

Also decided: the learning reviewer takes the call, merging low-risk Forge code itself, with the five sensitive areas and any relaxing of its bar going to the owner (section 9A).

Also decided: the runtime watch window is 24 hours or 200 sessions, and the reviewer's work is shown to the super admin in full (section 14A).

Nothing is still open.

## 21. Coverage checklist (everything raised in the ideation)

- [x] Loop: observe, group, cause, place, prove, promote, watch and retire — sections 4, 9
- [x] Build ladder and requirement ladder, pushing lessons down — sections 2, 5.3, 9
- [x] Requirements lane; iterations sorted by kind; changed mind excluded — section 11
- [x] Every component (design, ERD, business rules, workflows, pages, integrations, words, languages, emails, analytics, sign-in); upstream cause — sections 5.1, 9, 14
- [x] Business rules never silent defaults — sections 2, 15
- [x] New apps vs existing apps — sections 7, 8, 10, 15
- [x] Runtime errors, author stamps, silent failures, data-caused errors — section 10
- [x] Runtime fix applied straight away, after proof on a copy, with automatic rollback — sections 1, 10
- [x] Learning from successes, from AI use and model changes, and from Forge's own development — section 13
- [x] Scoped learning by type, domain, users, traits; similar apps; cold start; 3-organisation rule — section 12
- [x] Storage — section 5; access by Forge and Smith — sections 6–8
- [x] Knowledge releases, pinning, reproducibility, rollback — sections 5.4, 7, 9
- [x] Super admin screens: overview with components, patterns, lessons, queue, Smith, requirements, knowledge map, experiments, replay, releases, changelog; lessons-used panel — section 14
- [x] Learning reviewer: separate roles, decisions, hard rules, reviewer-merged code outside the five sensitive areas, accuracy and drift check, bar that can't relax itself — sections 1, 9, 9A, 14
- [x] Privacy, tenancy, erasure, contribution choice, public repo — section 15
- [x] Phases with exit criteria; testing; cost; risks; open decisions — sections 16–20

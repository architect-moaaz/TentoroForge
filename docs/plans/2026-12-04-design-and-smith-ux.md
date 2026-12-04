# Design, UI and UX — the apps Forge builds, and working with Smith (2026-12-04)

The question: how do we make what Forge generates look and feel better, and make
working with Smith feel better? This plan says where we stand, what to change, in
what order, which files each step touches, and how we will know it worked.

## Where we stand

What already exists on smithv5 (3e330674):

- Every page is drawn as a picture first (`page_picture.draw`), written to it,
  rendered at desktop and phone width in a real browser, judged out of ten, and
  revised while the score climbs (`page_look`, `LOOKS = 5`, `PICTURE_PATIENCE = 2`).
- Measured faults outrank the score: contrast, oversized headlines, motion
  (`page_look._MEASURE_JS`, `_MOTION_JS`), and crowded / empty data shots.
- The design agents read their craft (`backend/skills/visual-direction`,
  `design_references`), and the kit has type, depth and label ramps.

What we know is still wrong:

1. **We cannot tell whether a change helped.** The 2026-12-03 Claimsdesk A/B
   built the baseline (~60 min) but the new build ran out of API credit. The
   last finished measurements are from November (Claimsdesk 5.0 → 7.0, Stay
   6.5 → 8.0 median) and were run by hand from the session scratchpad.
2. **Pages still ship below the bar.** In the baseline build the queue page
   shipped at 5/10 after five looks: figures drawn as a tile grid the direction
   reserved for the dashboard, one count drawn twice, the accent on every row.
3. **Sample data is two guessers that disagree.** The look renders rows from
   `static/jit-samples.mjs` `sampleRow`; the app's database is seeded from
   `projection._seed_value`. Both guess from field names, so the page is judged
   on data the person never sees, and both fall back to "Claim 3" and
   "Sample notes for claim 3 — placeholder". November's finding was that the
   gap left is data (dates, states, currencies, counts), not layout.
4. **The kit is written fresh by a model on every build.** That is where faults
   hide that no page can undo (guessed field values that crash, `max-w-sm` on a
   brand surface, a part dropped for not compiling).
5. **One look for every audience.** Looks per audience (6f356751, 2026-10-08)
   never reached smithv5. An admin, a customer and the public site share one look.
6. **Pages are judged one at a time.** Nothing compares the pages with each
   other, so headers, tables and spacing drift from page to page.
7. **Some pages are never looked at.** A page whose code imports server-only
   modules cannot be bundled for its look (DITANS: `node:crypto` via
   `src/lib/sensitive-crypto.ts`), and nothing counts it.
8. **Smith is slow and hard to aim.** Measured 2026-10-17 on forge-v3: median
   turn 90 s, 43 of 163 turns over 10 min, `open_page` 190–260 s each. Of 74 real
   asks, the top gaps were status-truth (18), wrong-scope (12) and no-proof (6).
   The Editor and Phone tabs' "Ask Smith" only switches to the chat tab — what
   the person was looking at is not passed on.
9. **The look is first seen after the whole build.** The approval gate
   (`GateReview.tsx`) shows requirements and the model, no picture.

## Rules this plan keeps

- Agents decide, prompts stay neutral: no category → design table in code, no
  one-app examples in prompts.
- No gates or flags: fix the shape of the thing, not a validator with exceptions.
- New visual checks go into `page_look.render`/`judge` or the reviewer, not into a
  new pass beside them.
- Every rule or fix names the case it came from.

## Phase 0 — a design benchmark (first, because it decides the rest)

Turn the scratch A/B into a repo tool that anyone can run on a release.

- `backend/scripts/design_bench/briefs.json` — three fixed briefs: Claimsdesk
  (back office, three roles), Stay (guest-facing + staff), one consumer app.
- `backend/scripts/design_bench/build.py` — builds one brief in-process via
  `routers.blueprint_generate._run_dag` (from the main checkout, one at a time),
  logs stages, records spend from the usage log.
- `backend/scripts/design_bench/judge.py` — re-renders and re-judges every page
  of one or more builds with the same critic in one sitting (today's
  `judge_all.py`): score, verdict, measured faults, shots, kit parts.
- `backend/scripts/design_bench/compare.py` — side-by-side table and a contact
  sheet per brief (base vs new), written as one HTML file.

Done when: a base run on smithv5 is on record for all three briefs. Needs API
credit — about three builds per side; the first run measures the cost.

## Phase 1 — the apps Forge builds

**1a. One sample-data source, written by the data agent.** The look and the
seed read the same rows. The data agent writes domain-true `examples` (and
ranges, date spreads, a realistic mix of states) per field; one generator turns
the Blueprint into rows for both. Delete one of the two guessers rather than
adding name rules to both.
Files: `services/blueprint/projection.py` (`_seed_value`, `project_seed`),
`static/jit-samples.mjs` (`sampleRow`, `sampleServer`),
`services/react_editor/jit.py`, `services/smith/sample_data.py`, the data
agent's prompt and field contract (zod first, then regenerate).
Measured by: Phase 0 scores, and no "placeholder" / "Sample" text in any shot
(a `_PAGE_FACTS` check alongside undefined/NaN).

**1b. The platform owns the primitives; the model owns the look and the
composition.** Table, status badge, money, date, empty state, page header,
card and form field become fixed, tested parts in `templates/app-foundation`,
themed only by the design tokens. The kit model composes from them and adds
app-specific parts, and can no longer guess an enum or make a layout decision a
page cannot undo.
Files: `services/blueprint/component_kit.py` (`kit_prompts`, `findings`),
`templates/app-foundation/src/components/`, the ui_engineer tech rules.
Measured by: kit parts dropped (0), crashes on render (0), Phase 0 scores.

**1c. Looks per audience, back on smithv5.** Port 6f356751 (`composition.looks`,
`check_looks`, `derive_shell`/`derive_rhythm`, design-dna `looks` by role) onto
the merged design line. Expect conflicts in the director's prompt and the
layout.
Measured by: Stay's staff and guest pages judged against their own looks.

**1d. The pages judged together.** After the pages are written, one look at a
contact sheet of every desktop shot names drift between pages (headers,
tables, spacing, accent use); each named page goes back to the page writer as
an edit. Built inside `page_look` (a `sheet` render and its judge) and run by
the existing page repair step, not a new node.
Measured by: drift findings per build falling to 0–1.

**1e. No page skips its look.** The look bundle stands in for server-only
modules (`node:*`, `server-only`, the app's own `*-crypto` libs) the way the
sample server stands in for the database, and a page that still cannot be
looked at is counted in the hand-over.
Files: `services/react_editor/jit.py`, `services/blueprint/page_look.py`.
Measured by: DITANS pages bundle; looked-at = written on every Phase 0 build.

## Phase 2 — working with Smith

**2a. A fast path for small changes.** For a change to how something looks or
reads: edit, reload the preview, reply with what changed, and run the checks
afterwards in the background (the build's hand-over already works this way).
Make `open_page` cheap for a look-only change (one shot, no pressing every
control).
Files: `services/smith4/turn.py`, `services/smith/loop.py` (done rules),
`services/smith/trials.py`, `scripts/page_shots.mjs`,
`frontend/src/components/smith/SmithPanel.tsx`.
Measured by: a fixed set of 10 small asks (colour, wording, spacing, move a
column) on a copy of a real app — median turn time from ~90 s to under 30 s.

**2b. Point and say.** In Preview, Phone and Editor, the person clicks a thing
and asks; Smith's ask carries the page, the part and the source location. The
selection machinery exists in the legacy visual editor
(`stores/visual-editor`, `AIEditInput`'s context element) but goes nowhere near
Smith; `onAskSmith` today only switches tabs.
Files: `components/preview/PreviewFrame.tsx`, `components/phone/PhonePreview.tsx`,
the Editor surfaces, `SmithPanel.tsx`, `services/smith4/context.py` (the
opening reads the pointed-at part first).
Measured by: wrong-scope cases in the next transcript study.

**2c. Proof in every reply.** A change Smith says it made comes with a before
and after picture of what the person asked about; a change it could not see
says so.
Files: `services/smith/narrate.py`, `SmithPanel.tsx`.

**2d. Choose the look before the build.** At the approval gate, the director
offers two or three directions, each drawn once as the app's landing page; the
person picks one (or says what to change) before an hour of pages are built.
Pages then appear in Preview as each one finishes.
Files: `components/smith/GateReview.tsx`, the ui_director node,
`page_picture.draw`, the run stream.
Cost: three pictures per build (~minutes, a few cents).

**2e. Undo from the chat.** Each change message gets an Undo that restores the
version before it (`services/smith/revert.restore_to`, already behind
`POST /api/projects/{id}/blueprint/restore`).

## Order

1. Phase 0 benchmark, base on record.
2. 1a sample data and 2a fast path — the most visible gains for the person.
3. 1e no page unlooked (small), 2e undo (small), 2c proof.
4. 1b primitives, 1c looks per audience, 1d pages together.
5. 2b point and say, 2d look at the gate.

Each step is measured against the Phase 0 base before the next one starts, and
lands on smithv5 only after the full suite shows no new failures.

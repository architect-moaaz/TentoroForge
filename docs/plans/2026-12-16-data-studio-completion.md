# Data Studio — picking it up from where it was left (2026-12-16)

The spec is `2026-12-09-data-studio.md`. It was built in one day (2026-12-09, phases 1–5, 12 commits, ~11k lines)
and ends with two honest lists of "Not yet". This plan finishes those lists, proves the rest under real conditions,
and leaves nothing else in Forge changed.

## 1. Where it stood (verified, not assumed)

| | State on smithv5 (891bfbe7) |
|---|---|
| Backend | 4 routers, 27 services, 9 `studio_*` tables (`ds1209_data_studio`), 62 tests |
| Frontend | 11 pages + public link page `/s/[token]`, 12 components |
| Tests at pickup | **3 of 62 failed** — see §2 A |
| Never done (the spec says so itself) | a real model run, a real sign-in through an app's door |

### The spec's own "Not yet" lists
Phase 1: cross-app links · Terms · compare-with.
Phases 2–5: a real dry run on a copy of the app · feeds triggered by app events · drivers for the warehouse kinds ·
a published app gets the door only after republish · DuckDB extensions download on first use.

### Gaps I found by reading spec against code (not on the lead's list)
Donut / map charts (§3.4) · Ask for access (§4.1) · the organisation's audit log (§4.4: Studio keeps its own
`studio_events`, the org log gets nothing) · "feed owner leaves → pause and tell the owner" (§9.2).

## 2. Workstreams, in order

**A. Make what exists true (first, because everything else stands on it).**
1. Pickup regression: `requirements.txt` said `duckdb>=1.0.0`; a fresh install gets DuckDB 2.0.1, which removed
   `.arrow()`. Every feed step failed. Fixed with one helper that works on 1.x and 2.x, and the pin `<3`.
2. Run the whole thing for real: two seeded apps with their own Postgres databases and Blueprints, an org, five
   kinds of people, real copy → Explore → Ask → report → board → share → link → export → feed → undo, in a browser.
3. Run one real generated app so a person really signs in through `/api/forge/studio` (row slices, cell edits,
   feed writes, Undo) — the thing nobody has ever tried.
4. A security pass over the new surface: the public link route, link password/code, SQL built from user input,
   the formula engine, file upload paths, outside-source connections (what stops a source from pointing the server
   at its own internal network), sealed secrets, who may call what.

**B. Finish the lists (each ships with tests; none changes what exists unless said).**
1. **Terms, made real.** A term is today prose the model may or may not follow. Make it code: a condition or measure
   may name a term; the engine replaces it with the term's stored definition, checks it against the record, and "How I
   got this" says it. A Terms page; "keep as a Term" after a clarifying question.
2. **Compare-with.** `compare: previous_period | last_year | {target}` on the report object; extra columns in words;
   a delta on a number, a dashed previous line on a line chart.
3. **Cross-app links.** The AI proposes "Customer in Shop and Guest in Stay look like the same person — matched on
   email for 92% of rows"; a person says Yes / No / Not sure; a confirmed link is stored and a report may group by
   the other record's label through it. Never a free-form join (spec §6).
4. **Feeds on app changes.** "Whenever a claim is approved" as: after each copy of the app, run the feed if rows are
   new or changed since its last run. Plus the owner-leaves pause.
5. **Door after republish; extensions baked.** Check the sync path actually delivers the door; install DuckDB's
   `httpfs`, `postgres`, `mysql` extensions in the image so a server without internet works.
6. **Smaller spec gaps:** donut (when the parts are shares), Ask for access, Studio actions into the org audit log.

**C. Decided not to build now (and why — to be said plainly in the PR).**
- *Warehouse drivers* (Snowflake, BigQuery, Databricks, SQL Server, Oracle): each is a new heavy dependency in the
  production image and needs a real account to test. Shipping untested drivers would be worse than the clear
  "needs a driver" message the product gives today.
- *A true dry run on a copy of a running app*: needs a throwaway app process per run. "Test first" + the plan +
  Undo already make a write reversible; revisit with the Smith trial machinery.
- *Map charts*: no geographic field kind exists in the catalogue.

## 3. How it is tested (what "brutal" means here)
1. Unit: every new function, plus the edges (empty data, one row, a million-row table, unicode, nulls, a name that
   looks like SQL, a date at a year end or a leap day).
2. API: each route as each kind of person — owner, admin, member, a viewer, an editor, a stranger, a person with no
   account in the app, an outsider with a link — including every refusal.
3. Real run: the seeded organisation in a browser, doing what a person does, with screenshots.
4. Hostile: wrong tokens, expired and revoked links, a tampered cut, SQL in every text box, a 10 MB upload,
   a path in a filename, two people editing one report, two refreshes at once.
5. Real model: Ask, board draft, formula from words and step from words against Kimi **once its balance is topped
   up** (the account is suspended — see the report). Until then they run against a stand-in model and are marked so.
6. Blast radius: the full backend test suite before and after, the frontend type-check and build, and a diff review
   showing that no file outside Data Studio changed except where listed below.

## 4. Where this touches the rest of Forge (kept as small as it can be)
`requirements.txt` (the pin), the Docker image (extensions), `models/` + one new migration only if Ask-for-access
needs a table, the org audit log (one call). Nothing in the build path, Smith, the Blueprint or any generated app
changes — except that the door file already carried by every app is verified, not edited, unless §A3 proves it wrong.

## Results and decisions (end of the 2026-12-16 session)

**Built and verified:** DuckDB 2.x fix; real preview door + `Prepare this app`; Terms (backend, Ask prompt, screen); compare-with
(previous period, last year, target) and donut in the engine, the builder, charts and every export; exports for both;
org audit trail mirror (`studio.*`); scheduled exports stop when their creator leaves; added Explore rows show at once;
calm 503 when the AI provider fails; DuckDB extensions baked into the image.

**Found by attacking it, and fixed (each has tests that fail without the fix):**
- Outside sources could be aimed at the cloud metadata service, localhost and private networks (SSRF); a database name
  could inject connection settings (turning off read-only); web answers of any size were read into memory.
- Public links had no limit on password/code guessing; the slow password hash ran on the event loop; `/code` was an
  unlimited email sender with an unescaped name; malformed filters on an editable link threw a 500.
- Damaged uploads were a 500; repeated column names silently dropped a column; Excel (Windows-1252) text became `�`;
  zip/parquet bombs were opened.
- Two terms could share a name; answering connections could read server files if SQL were ever mis-built (now locked).
- Provider errors (with account and key identifiers) were shown to users.
- Scheduled exports kept sending after their creator left.

**Not built (next PR, on purpose):** cross-app links with match proposals (needs the engine to group/filter by fields of a
linked record first), "keep as a Term" after a clarifying question (needs a real model to verify), feeds that run when an
app changes, Ask for access (needs a table + migration), warehouse drivers, a true dry run on an app copy, map charts.

**Known limits:** link attempt counters live in each worker's memory (the image runs 2 workers); the address guard checks
DNS at connect time (a rebinding window remains); real-model checks wait for the Moonshot balance.

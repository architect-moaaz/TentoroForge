# Data Studio runs the organisation's BI (2026-12-22)

The owner's ask: *upgrade the Data Studio to manage the BI* — all four of:

1. **The apps' own charts** are listed, changed and placed from Data Studio, and a Studio report can go onto an app page.
2. **A governed metrics layer**: Terms become the one agreed definition of each number, used everywhere.
3. **Outside BI tools** (Power BI, Tableau, Looker, Metabase) are fed and managed from Data Studio.
4. **Alerts and monitoring**: a number is watched and people are told when it moves.

Status: plan only; nothing built. It builds on `2026-12-09-data-studio.md` (the spec) and
`2026-12-16-data-studio-completion.md` (what was finished), and keeps their words on screen: Report, Board, Term,
Feed, Source. New words on screen: **App chart**, **Alert**, **Health**, **Outside tool**.

---

## 1. Where it stands today (read from smithv5 66ded2ef, not assumed)

| | Today |
|---|---|
| Studio engine | One report object (`data_studio/query.py`): ≤6 measures incl. median/distinct/share, ≤2 groupings, 11 condition kinds, 13 periods, compare-with, ≤12 formula calcs, list mode. Runs on DuckDB over Parquet copies of each app; "How I got this" is written by code. |
| Terms | Real in the numbers: `{term}` in a condition or measure is replaced by the stored definition at run time (`query.py:175-255`), so editing a term changes every report. Admin-only writes; no review; **an empty term is accepted and filters nothing** (`query.py:293`). The AI is told to use terms but nothing makes it. |
| Trusted | A flag any org admin sets on any item; dropped when the body changes, **kept on rename**; Home doesn't list trusted boards. |
| Schedules | Export by email (pdf/png/xlsx/csv/pptx) or run a feed; hourly→monthly; one leader clock (`clock.watch_forever`). No conditions; after 3 failures it turns itself off **without telling anyone**; no edit/re-enable route; `refresh_minutes` is wiped by any settings save. |
| App charts | Blueprint `widgets` (`blueprint.ts:1944`) with a `QuerySource` (`:1879`): count/count_distinct/sum/avg/min/max, ≤2 groupings, **equality-only filter**, 6 windows, no fixed range. Written by the `analytics` agent, Smith (`compose.add_widgets`, `edit_definition`) and the React editor (`routers/react_editor.py:212-231` — create/update/remove one widget, already validated by `_query_findings`). Run inside the app by `resolveQuery` under the app's own access rules. |
| Studio ↔ app charts | **No link at all.** Studio never reads, writes or runs an app's charts; its catalogue ignores them. |
| Outside tools | **Nothing a BI tool can pull from**: no feed URL, OData, ODBC or API key. CSV export is the summarised answer only. The org store can sit in the org's own bucket as Parquet. Feeds only bring data *in*. |
| Building blocks to reuse | In-app notifications (`notification_service.py`), email with files (`email_service.send_with_files`), Connections (PR #75: per-org records with Test and Live keys, built-in and custom connectors), the app data-API keys pattern (`deploy/app_keys.py`), the leader clock, the org audit mirror. |

---

## 2. The shape (one idea per part)

**A Term is the definition; everything else points at it.** Reports, boards, app charts, alerts and outside-tool feeds
all name Terms rather than copying conditions, so a number means the same thing wherever it is shown, and Studio can
say what changes when a Term changes.

```
                 Terms (agreed, owned, reviewed)
                   │ used by
   ┌───────────┬───┴────────┬──────────────┬───────────────┐
 Reports    Boards      App charts      Alerts      Outside-tool feeds
 (Studio)   (Studio)    (inside apps)   (watch)     (Power BI, Tableau…)
```

---

## 3. Part 1 — Terms become the metrics layer (built 2026-12-22, branch `claude/data-studio-bi`)

### 3.1 What a Term can be
| Kind | Example | Stored as |
|---|---|---|
| **Which records** | "Open claim" | record + conditions |
| **A number** | "Paid out" | record + aggregation + field, **and its own conditions** — compiled as `agg(...) FILTER (WHERE …)`, so they apply to that number only and the report's own conditions still apply to every row |
| **A rate** | "Settlement rate" = Settled claims ÷ Claims | `rate: {top, bottom}` naming two agreed number Terms on the same record; `round(100·top / NULLIF(bottom,0), 1)`, shown as a percent |
| **Words only** | "Churn" (no rule yet) | a definition only — a glossary entry for people and for Ask |

- A Term with neither words nor a rule is refused. A Term is never built from another Term, except a rate from two numbers.
- Used the wrong way, a Term is refused in words, never quietly applied: a number or a rate used to pick records ("is a
  number, not a way to pick records"), a records Term used as a number, and a words-only Term used as either ("words for
  people and the AI; it has no rule a report can apply"). Before this, a number Term used in `where` added no conditions
  while "How I got this" still said it was applied.

### 3.2 Proposed and agreed
- `body.status` is `proposed` or `agreed` (a Term written before this has none and is agreed). Only agreed Terms reach
  `Catalogue.terms` (`terms.for_catalogue`) and Ask's prompt, so a proposal changes no number anywhere — not even in its
  author's reports. Review state is the routes' to set; a body that carries `status` or `agreed_by` is ignored.
- **Who proposes:** anyone allowed to create in Studio (`settings.creators`). **Who agrees:** the **data owners** —
  owners and admins always, plus `settings.studio.data_owners` (people, roles or teams; "every member" is refused).
- A data owner's new Term is agreed at once (nothing uses it yet). Anyone else's new Term is proposed.
- A change to an agreed Term — the owner's too — waits beside it as `body.proposal {body, name, by, at, note}` and is
  not a new version until accepted. A proposed Term is edited in place by its proposer or a data owner.
  Restoring an old version of a Term proposes it again.
- `POST /terms/{id}/accept` (data owners): re-checks the change against the apps as they are now, applies it as a new
  version, and carries a rename into every report, board tile, rate and source row rule that names the Term (their
  Trusted mark is kept: same meaning, new name). `POST /terms/{id}/turn-down` (data owner or proposer): clears the
  change; a proposed Term turned down is removed.
- `GET /terms/{id}/impact`: each report and tile that uses the Term (directly, through a rate, or through a board's
  report), run before and after on the current copy — **on the rows the person reviewing may see**, like every other
  number in Studio (`own_rows` says so). At most 20 runs; row rules that use the Term are listed, since they change who
  sees which rows. Items the person can't open are counted, never named.
- Data owners get an in-app notification (`studio_term`) for each proposal, linking to `/data-studio/terms?term=<id>`.
- Audited: `term_proposed`, `term_agreed`, `term_turned_down`, `untrusted`, and `link_opened` (was logged but not mirrored).
- Every member can read Terms (they are the organisation's definitions, not data); deleting one is for data owners.

### 3.3 Trusted
- Data owners mark **reports, boards and sources** Trusted; a Term is agreed instead (422).
- Trusted drops on rename and on folder move as well as on a body change. Item lists already put Trusted first.

### 3.4 Used, not just suggested
- After Ask (and in drafted boards), `terms.follow_terms` puts back any agreed Term whose conditions the answer copied
  out (larger Terms first), and names a measure that is exactly an agreed number with no conditions of its own. The
  answer is the same today and follows the Term tomorrow.
- Still to do: "Keep as a Term" after a clarifying answer.

### 3.5 Lineage and use
- `GET /items/{id}/lineage`: the Terms an item uses (a board: its reports and their Terms too) and, for a Term, what uses it.
- `GET /items/{id}/usage`: opens (in Studio and through links) in 30 and 90 days, distinct people, last opened.
- Report and board pages show "Uses …" and "Opened N times by M people in 30 days"; the Terms page shows "Used by …".
- Still to do: the Data page sorting by use; telling an owner a report has gone unopened for 90 days.

### 3.6 Found on the way
- `PUT /settings` kept only four keys, so saving any setting wiped `refresh_minutes`. Settings now keep every known
  key and accept `data_owners` and `refresh_minutes` (15–1440).
- Local test runs need `duckdb>=2.0.1` (requirements.txt); the machine's 1.0.0 makes 48 Studio tests fail with
  "has not been copied yet".

## 4. Part 2 — The apps' own charts, run from Data Studio

### 4.1 See them
A new **App charts** page lists every live widget across the organisation's apps (`react_editor.widgets.refs` over each
app's Blueprint — the loop `org.catalogue_for` already runs), grouped by app and page, with:
the chart drawn from the Studio copy (labelled "from the copy, updated 12 min ago"), the record and Terms it uses, who
may see it (its page's audience, `read_access`), and **where it is live**: Preview now / Test since vN / Production
since vN / "changed, not yet published".

### 4.2 Change them — the same builder, held to what the app can run
- **Open in builder** converts the widget's `QuerySource` to a Studio report object and opens the existing report
  builder. Saving converts back and writes through the React editor's widget service (`react_editor/widgets.update`),
  so `_query_findings`, key stability and `project_app_sdk` behave exactly as they do for the editor.
- Anything the app can't run is shown as not available *for an app chart* with the reason (e.g. "a chart inside the
  app can't use another app's records — make a Board and put it on the page instead", §4.4).
- **Close the cheap gaps in the app engine** so most Studio reports convert unchanged:
  `QuerySource.where` with the Studio condition kinds (is_not, gt/gte/lt/lte, between, contains, empty), the Studio
  periods, a fixed range, and median (`percentile_cont`). Touches `blueprint.ts` (QuerySource), `data-engine.ts`
  (`resolveQuery`), `app_sdk.widget_query`, `_query_findings` and `_from_spec`, contract-first per
  [declare contract fields first]. The legacy equality `filter` keeps working.
- **Terms in app charts**: the app runs without the Studio, so an Agreed Term is written into the widget as its
  conditions, with `uses: [term id + version]` kept beside it. When the Term changes, the chart shows "uses an older
  'Revenue'" and **Update** rewrites it — never silently, because it changes what an app's users see.

### 4.3 Put a report on an app page
**Put on an app page** (on any report that converts): pick app → page → place. It creates the widget
(`react_editor/widgets.create`) and adds it to the page's code with the editor's own `widgetOps`
(`react-editor/lib/templates.ts:221`) — or, on a layout-rendered page, the pattern's widget slot. The page's audience
decides who sees it, and the app's rules decide which rows each person sees, exactly as for any app chart.

### 4.4 A board on an app page (cross-app, outside data)
For what an app can't compute (several apps, outside sources, calcs), **Embed this board** puts a Studio board in an
app page as a signed frame. Rows follow the person signed in to the app ("own" mode through the app's door, as links
and boards do today) or the board's "same numbers" choice. Needs a small embed route and the app to pass who is
signed in; reuses links' cut machinery. Built last in Part 2.

### 4.5 Getting a change live
- Preview: at once (the editor path already hot-reloads).
- Test and Production: Studio does **not** publish apps. It shows "changed, not yet published" with a link to the
  app's Publish, because publishing a client's app (e.g. DITANS) is a separate, held decision. A Test publish already
  regenerates `widgets.ts` (`vercel_provider._refresh_platform_files`); page-code placements ship as written.
- Every change is recorded on the Blueprint as agent `studio` (decision + who), so Smith and the build see it, and
  in the org audit mirror.

### 4.6 Who may
Changing or placing an app chart needs **both** Studio Editor and edit rights on that app's project. Anyone who can
see the app's Blueprint in Studio may view its charts.

---

## 5. Part 3 — Alerts and monitoring

### 5.1 Alerts
**Alert me** on any number (a report, a board tile, a Term): a new `studio_schedules.what = "alert"` with a body:

| Field | Choices |
|---|---|
| When | goes above / below a value · changes by more than N% against the previous period · has no new data for N hours |
| Check | after each copy of the app (default) · hourly · daily at a time |
| Tell | people, roles, teams (resolved at send, as exports are) |
| How | in-app notification (always) · email · Teams or Slack once connected in Connections |
| Repeat | once until it recovers (default) · every check while true |

- State per alert: OK → Firing → OK, kept with each check in a history (`studio_runs`), shown on the alert.
- The message is written by code: "Open claims went above 50 (now 63, was 41 yesterday)", with the board link and the
  "How I got this" sentence.
- Snooze for a day or a week; the owner leaving pauses it and tells the org admins (as exports already stop).
- Teams/Slack: two new built-in Connections ("Teams channel", "Slack channel", incoming webhook URL, sealed).

### 5.2 Health
A **Health** page for data owners: each app's copy (last copied, rows, failures), each source and feed (last run,
rows set aside), every schedule and alert (next run, last result, turned off and why), Ask spend this month, and the
most and least used boards. Fixes on the way:
- a schedule that turns itself off **tells its owner** (in-app + email);
- schedules and alerts can be **edited, paused and turned back on** (new PATCH route);
- `refresh_minutes` becomes a real setting and survives a settings save.

---

## 6. Part 4 — Outside BI tools

Two directions. The first is what makes Studio useful to any tool; the second is per tool.

### 6.1 Studio data out to any tool (no per-tool code)
- **Studio keys**: an org-level, read-only key per tool, limited to chosen reports, boards and datasets, with expiry,
  revoke, last used and audit (the app data-API keys pattern). Rows are "same numbers" or "as this person".
- **Feed URLs** per item, authenticated by a Studio key:
  - CSV and JSON — the answer, or (new) the underlying records for datasets;
  - **OData v4** — Power BI, Excel and Tableau all connect to OData natively, with refresh.
- **Feeds out**: a feed's destination may be an outside database or bucket (Postgres, MySQL, Redshift, S3/GCS Parquet).
  Looker, Metabase, Superset and anything else that reads a database then see Studio's agreed numbers. Reuses the
  sources' connection guard (no internal addresses).

### 6.2 Managing the tools themselves
Each tool is a built-in Connection (Test and Live keys, as PR #75): **Power BI** (service principal), **Tableau**
(personal access token), **Looker** (API3 client), **Metabase** (API key). For a connected tool, Studio:
- lists its dashboards/workbooks with owner and last refresh;
- refreshes its data after each Studio copy (Power BI dataset refresh, Tableau extract refresh, Looker/Metabase cache);
- shows its dashboard as a Board tile (each tool's embed: Power BI embed token, Tableau connected app, Looker signed
  embed, Metabase static embed);
- tells the owner when its refresh fails (Health).

Each tool needs a real account to build against; untested adapters are not shipped (the rule the completion plan used
for warehouse drivers). §6.1 works for every tool without that.

---

## 7. Build order

| # | Phase | Done when |
|---|---|---|
| 1 | **Terms as the metrics layer** — kinds incl. rate, owner + Draft/Agreed, data owners, proposed changes with impact, empty refused, Trusted rules, Ask rewrite to Terms, Used by / Uses, usage, views in the audit mirror | Changing an Agreed Term shows its impact and changes nothing until accepted; an Ask answer that copied a Term's conditions is stored as `{term}` |
| 2 | **App charts in Studio** — list, draw, where live; open in builder and save back through the editor's widget service; engine gaps closed (conditions, periods, range, median); Terms written into charts with "older Term" + Update; Put on an app page | A report built in Studio is on an app page in Preview, runs under the app's rules for two different users, and survives a Test publish |
| 3 | **Alerts and Health** — alert schedules, states, in-app + email, Teams/Slack Connections, snooze; Health page; schedule edit/re-enable; failure notices; `refresh_minutes` | An alert fires once on a crossing and once on recovery, in-app and by email, from the leader clock |
| 4 | **Data out to any tool** — Studio keys, CSV/JSON/OData feed URLs, feeds to an outside database or bucket | Power BI Desktop and Excel load an OData feed with a key and refresh it; a revoked key stops at once |
| 5 | **Board on an app page** (embed) | A cross-app board inside an app page shows each signed-in person their own rows |
| 6 | **Tool adapters**, one at a time, each against a real account | Listed, refreshed after a copy, shown as a tile, failure reported |

Phases 1–4 need nothing from outside. Phase 6 needs a test account per tool.

## 8. How it is tested
As the completion plan (§3 there): unit edges; every route as owner, admin, data owner, editor, viewer, a person with no
app account, a stranger, a key holder, a revoked key; hostile inputs (SQL in every box, a tampered key, an OData query
asking for a field the key doesn't cover); a real run in a browser with two seeded apps and screenshots; the full
backend suite before and after, the frontend type-check and build. Part 2 additionally: the converter both ways on
every widget of every Blueprint on the forge-v3 host (read-only), and the app engine changes against the generated-app
test suite, since they reach every app on its next publish.

## 9. Where it touches the rest of Forge
- **Part 2 is the only part that changes generated apps**: the `QuerySource` contract, `resolveQuery`, `app_sdk`,
  verification, the React editor's widget service. Each change is additive (old widgets keep working), and an app gets
  it only on its next publish or sync.
- New tables/columns (one migration per phase): term status/owner/proposal, alert body on schedules, Studio keys, chart
  usage. New Connections built-ins: Teams channel, Slack channel, Power BI, Tableau, Looker, Metabase.
- Nothing publishes an app or touches a client's live data from Studio without the person doing it on the app's own
  page.

## 10. Decisions (owner, 2026-12-22)
1. **First outside tool: Power BI** (phase 6; needs a Microsoft Entra service principal in a test workspace).
2. **Who may change an app's charts from Studio:** Studio Editor *and* edit rights on that app's project.
   Publishing stays on the app's own page.
3. **Data owners:** default org owners and admins, changeable to a role or named people (proposed; not yet asked).
4. **Alert channels for phase 3:** in-app and email built in; Teams and Slack through Connections (proposed).
5. **Order:** phase 1 (Terms as the metrics layer) first, on its own branch, tested locally, nothing deployed.
6. **All six phases** on `claude/data-studio-bi` (owner, 2026-12-22: "start phase 2 and finish through all 6 phases"),
   one commit each, nothing deployed.

---

## 11. What was built (2026-12-22, branch `claude/data-studio-bi`)

| # | Commit | Built | Tests |
|---|---|---|---|
| 1 | 2099363a | Terms as the metrics layer (§3) | `test_data_studio_terms*` |
| 2 | 19efc6a4 | App charts in Studio (§4.1–4.3, 4.5–4.6); app engine gains `where`, the new windows and median | `test_data_studio_runs_the_apps_charts.py` (8), runtime `studio-conditions-in-the-app` |
| 3 | 058d8bf8 | Alerts and Health (§5); Teams and Slack channel Connections | `test_data_studio_alerts_and_health.py` (8) |
| 4 | 75518df4 | Studio keys; CSV / JSON / OData v4 feeds; feeds out to Postgres, Redshift, S3 and GCS (§6.1) | `test_data_studio_keys_and_data_out.py` (7) |
| 5 | 252aef7d | A board on an app page (§4.4) | `test_data_studio_board_on_an_app_page.py` (5) |
| 6 | 2b7ab210 | Power BI managed from Studio (§6.2) | `test_data_studio_power_bi.py` (4), **stand-ins only** |

Choices made while building:
- **OData** answers `$top`, `$skip` and `$select`, and pages a dataset's records with `@odata.nextLink`. `$filter`,
  `$orderby` and the rest get 501 with a sentence, never silent ignoring: a tool must not think rows were filtered when
  they were not. One entity set per report, per board tile and per dataset table. An answer's key is a synthetic `Row`.
- **A key reads as one person** (the maker by default), so a tool sees that person's rows, like a link with an owner.
  Basic sign-in takes the key as either the user name or the password, which is what Power BI's and Excel's OData
  dialogs ask for.
- **Feeds out** replace only a table or file Studio made itself (a Postgres table comment, S3 object metadata). One it
  did not make is refused, never overwritten. Data owners only.
- **Board on an app page**: the app signs `<embed>|<email>|<expiry>` with its existing `FORGE_STUDIO_KEY`, and Studio
  then gives the frame an 8-hour grant of its own. Rows come from each app's door, as that person. The app's
  signature **never gives anyone every row**, an organisation owner included, because an app's code must not be able
  to see above its own rules. The frame's files are platform files (`sync_app.MCP_FILES`). `/api/studio-embeds/` may be
  framed by any origin, because it answers only a redirect or words.
- **Power BI tiles use Power BI's secure embed** (the viewer signs in to Power BI in the tile). "App owns data" embed
  tokens need Microsoft's `powerbi-client` script in the platform frontend. That is not added: no npm install was
  allowed here, and it should be tried against a real tenant first.

Not yet tried, and what would try it:
- **Power BI against a real workspace** (an Entra app, the tenant setting for service principals, the app as a Member
  of a test workspace). Then press Test in Connections, open Tools, tick a model, make a copy, and watch Health.
- **Power BI Desktop / Excel loading the OData feed** with a key. The documents and the CSDL follow OData v4; neither
  client has opened them yet.
- **A board inside a published app**: the frame route ships with the app's next publish (Preview gets it at once
  when placed). Whether the platform's host lets `/e/<id>` be framed depends on its proxy's headers, which the repo
  does not hold.
- A browser pass over the new pages (Keys, Tools, App charts, the board dialog, `/e/<id>`). Ports 6500/6501 serve the
  main checkout, so these were checked by the type-check only.

---

## 12. Owner's correction (2026-12-22, after #83 merged)
"I didn't want to use Power BI. I wanted to build the Data Studio to have its own features and beat Power BI in ease
and features." **Data Studio is the BI tool; it does not manage someone else's.** Phase 6 (Power BI, 2b7ab210) is
taken out again: the connection, Tools page, Power BI tile, refresh-after-copy clock step and its tests. Phase 4's keys
and CSV / JSON / OData feeds stay: they let Excel, Google Sheets or a script read Studio's numbers, and nothing in
them is about any one tool. What follows is docs/plans/2026-12-22-data-studio-beyond.md.

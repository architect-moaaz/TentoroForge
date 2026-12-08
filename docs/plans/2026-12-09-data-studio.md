# Data Studio — specification (2026-12-09)

A new **Data Studio** tab in the organisation workspace. Anyone the organisation
lets in can see what data its Forge apps and outside sources hold, ask questions
of it in words, build reports and boards by dragging, share them, export them,
and move data between apps and outside sources with feeds — including writing
into Forge apps.

Status: decided with the owner on 2026-12-09; nothing built. The clickable
mockup is the Design artifact "Forge Data Studio".

---

## 1. Who it is for, and the bar

- **Users:** organisation owners, managers, and anyone given access — by
  invite, by role, by team, or by link.
- **The bar:** a person who has never heard the words schema, join, ETL,
  dimension or SQL gets a correct chart for their question in under a minute,
  and can share it safely without help.
- **AI first, drag to adjust.** Every screen starts with a sentence box. What the
  AI makes is shown in a form the person can change by dragging or picking. The
  AI and the visual builder edit the **same object** (§6), so the person always
  sees what was done and can undo it.

### Words the person sees (and never anything else)

| On screen | What it is | Never say |
|---|---|---|
| Your data | Every record type in the organisation's apps and sources | tables, schema, entities |
| Ask | A question in words, answered as a table or chart | query, SQL |
| Report | A saved answer | widget, visualisation |
| Board | A page of reports with one filter bar | dashboard (allowed as a synonym in search) |
| Feed | Data moving from a source, through clean-up steps, to a destination | ETL, pipeline, job |
| Source | A connection to something outside: a database, lake, folder, file, app | connector, DSN |
| Term | A named definition the organisation agreed ("Active customer") | metric, semantic layer |

---

## 2. Decisions (2026-12-09)

| Area | Decision |
|---|---|
| Place | A new **Data Studio** tab beside Projects in the organisation workspace |
| Users | Organisation owners, managers, anyone given access |
| Access to items | Owner / Editor / Viewer per item; invite people, roles, teams; link sharing allowed |
| Rows a viewer sees | The viewer's own app access by default; the owner may choose "same numbers for everyone"; a link always shows a cut chosen when it is made |
| Sources | Files, SFTP, databases, warehouses, data lakes, apps and APIs; read live or bring in a copy |
| Forge apps | Read and write — always through the app's own rules |
| Storage | Forge's cloud by default, or the organisation's own bucket |
| Exports | PDF, Excel, CSV, PNG, PowerPoint; scheduled delivery |

---

## 3. The tab

```
Data Studio
 ├─ Home      "What do you want to know?" · recent · shared with me · trusted boards
 ├─ Data      the map: apps, sources, datasets · trusted badges · freshness
 ├─ Reports   by folder
 ├─ Boards    by folder · schedules
 ├─ Feeds     feeds · runs · "needs a look" piles
 └─ Sources   connections (only for people allowed to connect)
```

Every item has **Share** in its top corner and a **How I got this** panel at its
side. Every number shows its freshness ("updated 12 min ago").

### 3.1 Home
- One box: *What do you want to know?* with three suggestions drawn from the
  person's own data and role ("Open claims by age", "Payouts this month").
- Below: recently opened, shared with me, boards marked **Trusted**.

### 3.2 Ask (an answer)
- The question as asked, the answer (number, table or chart, picked for the
  data), and **How I got this** in plain words: *"I added up the payout of
  approved claims, by carrier, for November 2026."*
- Follow-ups as chips ("by month", "only ocean carriers", "compare with last
  year"); typing a follow-up rewrites the report object in view.
- Actions: **Save as report**, **Add to board**, **Share**, **Export**.
- When the question is ambiguous, ONE question back, with the choices: *"By
  revenue do you mean paid invoices or all orders?"* The answer is offered to be
  kept as a Term.

### 3.3 Data (the map)
- One group per app and per source; one card per record type: its meaning in a
  line, row count, freshness, three sample rows on hover.
- Lines join cards that refer to each other — inside an app (from the
  Blueprint) and across apps (proposed by the AI, confirmed by a person).
- **Match proposals:** *"Customer in Shop and Guest in Stay look like the same
  person — matched on email for 92% of rows. Same thing?"* **Yes / No / Not
  sure.** Yes creates a cross-app link every report can use.
- Sensitive fields show as •••• with "Sensitive in Claimsdesk — only Adjusters
  see it".
- Clicking a card opens **Explore**: a friendly spreadsheet, filters as chips,
  sort by a header, AI-proposed cuts ("Claims over 30 days old are up 40% this
  month — see why?"). For people allowed to write, cells of a Forge app's
  records are editable (§9.1).

### 3.4 Reports — the sentence builder
A report is a sentence with blanks:

> Show **[total payout ▾]** by **[carrier ▾]** for **[last month ▾]** where **[status is Approved ▾]**

- Each blank is a picker in the app's own words; fields can also be dragged
  from the side list onto a blank.
- Blanks: *what* (measures: count, total, average, smallest, largest, distinct),
  *by* (up to two groupings; dates group by day/week/month/quarter/year),
  *for* (a period), *where* (any number of conditions), *compared with*
  (previous period, same period last year, a target).
- The chart is chosen for the shape (one number → number; time → line; few
  categories → bar; parts of a whole ≤6 → donut; places → map; otherwise table)
  and can be changed with one tap.
- Typing "make it weekly and only ocean carriers" changes the blanks in view.

### 3.5 Boards
- Drag reports onto a grid that snaps; tiles resize in grid steps; the phone
  layout reflows by itself (one column, in reading order).
- One filter bar for the whole board (period, and any field the tiles share).
- **Draft a board:** *"Make a board for the claims manager"* → the AI picks
  6–9 reports for that role from the data and Terms, laid out, for the person to
  keep, remove or rearrange.
- Text tiles (a heading, a note) and a "last updated" line.
- **Schedules:** "Every Monday 09:00, PDF to the Claims Managers"; to email, or
  to a folder on the organisation's SFTP or bucket.

### 3.6 Feeds
A feed is a row of cards: **Source → Clean-up steps → Destination**.

- **Source:** any Source table/file/folder, a Forge app's record type, or a
  dataset.
- **Clean-up steps** as plain cards, each with sample rows before and after:
  keep only rows where…, rename, split, join two fields, change type, convert
  currency, look up from another dataset, remove duplicates by…, fill empty
  with…, add a calculated field (in words, turned into an expression the card
  shows). The steps are nodes in Forge's one node catalogue (see
  the workflow node catalogue) so the same step means the same thing in
  a workflow and a feed.
- **Field matching:** the AI lines the source's fields up with the
  destination's — *"11 match, 2 need you"* — and the person drags the two.
- **Destination:** a dataset in the organisation store, or a Forge app (§9.2).
- **When it runs:** once, on a schedule ("every night at 2"), when a file lands,
  or when something happens in an app ("whenever a claim is approved").
- **Runs, in words:** *"Last night: 1,204 rows in, 3 set aside (missing email) —
  see them."* Set-aside rows go to a **Needs a look** pile the person can fix
  and re-send.

### 3.7 Sources
See §8.

---

## 4. Access

### 4.1 Items and levels

Items: board, report, dataset, feed, source, term, folder. Each has one
**owner** and a share list.

| Level | Can |
|---|---|
| Owner | Everything, including delete and transfer ownership |
| Editor | Change it; share it at their own level or below |
| Viewer | Open it, filter it, export it if allowed |

- Share with: a person (in the organisation), an organisation role (covers
  people who join the role later), a team from the org chart, or a link (§4.3).
- Folders pass their sharing to what is in them, unless an item says otherwise.
- **Who may create:** the organisation owner sets who may create in Studio at
  all, who may connect Sources, and who may write into Forge apps (§9). Default:
  owners and admins.
- **Ask for access:** opening something you cannot see offers *Ask for access*;
  the owner gets a one-tap Approve.
- **Trusted:** the organisation's data owners (a role) can mark a dataset,
  report or board **Trusted**; search and Home rank them first. Changing a
  Trusted item drops the mark until re-approved.

### 4.2 Which rows a viewer sees

Being able to open a board does not decide which rows it shows. Per board or
report, the owner chooses:

- **Each person sees their own slice** (default). Every read runs with the
  viewer's own access in each app: their role, member/tenant scope, and field
  masking (`accessConditions` in the app runtime, the same rule the app's own
  pages obey). One board serves a whole organisation without leaking.
- **Everyone sees the same numbers.** Reads run with the owner's access. Choosing
  it shows: *"People you share this with will see totals from data they cannot
  open themselves."* Every view is logged.

Rows from outside Sources have no app roles: their access is the item's own
sharing, plus optional **row rules** on a dataset ("people in the Riyadh team
see Region = Riyadh").

Sensitive fields (sealed in the app) are masked
everywhere unless the viewer's own role in that app may see them. "Same numbers"
never unmasks a sensitive field.

### 4.3 Links

- **"Anyone with the link"** is allowed for **boards and reports only** — never
  Sources, datasets or feeds. The organisation owner has one switch for whether
  links are allowed at all.
- A link has no app role, so it always shows a **cut chosen when it is made**:
  "all of it" or a filter ("Hotel A only", "this client's claims"). One board
  can carry many links, each with its own cut.
- A link is **view** by default; an **edit** link lets the holder change the
  board's layout and filters, never the data underneath (changing data needs a
  signed-in person with write access, §9).
- Options per link: expiry (default 30 days), password, "only people with an
  @domain email" (one-time code), allow or block export.
- Sensitive fields are always masked on a link.
- Revoke is instant. Every open and export through a link is logged (time,
  place, what was seen), and the owner sees "opened 14 times this week".

### 4.4 Audit
Views, exports, shares, link opens, writes into apps, source connections and
feed runs are written to the organisation's audit log (the same log the apps'
audit uses; reads batched).

---

## 5. Meaning: what makes the AI right

Forge designed the organisation's apps, so the meaning of the data is already
written down. Studio's catalogue is built from:

1. **Each app's Blueprint:** record types with descriptions, fields with
   examples, allowed values, ranges, money/date/status kinds, sensitivity, who
   may see what, and the app's existing analytics definitions.
2. **Sources:** described by the AI from their table and column names and a
   sample, then confirmed or corrected by a person ("Looks like customer orders
   since 2019 — about 2.1 million rows").
3. **Cross-app links** confirmed on the map (§3.3).
4. **Terms:** named definitions the organisation keeps ("Active customer = a
   customer with an order in the last 90 days"). Written once by anyone with
   create access, reviewed by a data owner, reused by every report and by the AI.

The catalogue is what the AI reads before answering; nothing else is guessed.

---

## 6. The report object — one object, two editors

Every answer, report and board tile is one small object. The AI writes it; the
sentence builder shows and edits it; code turns it into SQL. The AI never writes
SQL that runs.

It extends the query every Forge app's charts already use (`QuerySource` in
`backend/templates/runtime/data-engine.ts`: measures × up to two dimensions,
filter, timeField/window/range, sort, limit):

```ts
type StudioQuery = {
  from: { dataset: string } | { app: string; record: string };   // where the rows come from
  joins?: { link: string }[];             // a confirmed link on the map, never a free-form join
  measures: { key: string; aggregation: "count"|"sum"|"avg"|"min"|"max"|"distinct";
              field?: string; term?: string }[];
  dimensions?: { field: string; bucket?: "day"|"week"|"month"|"quarter"|"year" }[];  // ≤ 2
  where?: Condition[];                    // field, op, value — or a term
  period?: { field: string; window?: string; range?: { from?: string; to?: string } };
  compare?: "previous_period" | "last_year" | { target: number };
  sort?: { by: string; order?: "asc"|"desc" }; limit?: number;
  show?: "number"|"line"|"bar"|"donut"|"table"|"map"|"auto";
};
```

- **Explaining:** "How I got this" is generated from this object by code, not by
  the model, so it is always true to what ran.
- **Checking:** an object naming a field, link or term that does not exist is
  refused with the nearest real ones offered ("There is no 'revenue' — did you
  mean Total paid?").
- **Safety:** access rules (§4.2) are applied by the engine to every object,
  whatever wrote it.

---

## 7. Where the data sits

### 7.1 The organisation store
- One store per organisation, chosen on first open:
  - **Forge's cloud** (default): nothing to set up; the organisation picks a
    region from the publishing regions.
  - **Your own bucket:** AWS S3, Azure Data Lake Storage or Google Cloud Storage.
    Guided: Studio gives a ready-made permission policy to hand to IT, the
    person pastes back what IT returns, Studio tests write/read/delete of a
    probe file. Forge acts under a role the organisation can revoke; data and
    copies live only there; optional customer-managed encryption key.
  - Moving from Forge's cloud to their own bucket later is one guided copy.
- **Format:** open tables — Parquet files, Iceberg for tables that are updated in
  place — so the organisation can also read its store with its own tools.
- **Engine:** DuckDB answers every question. It reads the store, and also reads
  data lakes (Parquet/Iceberg/Delta on S3/ADLS/GCS), Postgres, MySQL, Excel and
  CSV in place, so one engine serves "copy" and "read live" alike. Query workers
  are per organisation; no organisation's data is ever in another's worker.

### 7.2 Forge apps flow in continuously
- Each app's Production records are copied into the store and kept fresh from
  the record events apps already send when data changes
  (`backend/templates/runtime/events/bus.ts`),
  with a nightly full check that repairs anything missed.
- Questions never touch an app's own database, so Studio cannot slow an app.
- The copy keeps the columns that carry access (owner, member, tenant), so §4.2
  can be enforced in the store exactly as the app would.
- Test data is not copied (it is demo data); a feed writing to an app may target
  Test first (§9.2).

### 7.3 Freshness
Every dataset shows when it was last updated. App data is normally under a
minute behind; scheduled sources show their schedule; "read live" sources are
always current.

---

## 8. Sources

### 8.1 What can be connected

| Kind | Examples |
|---|---|
| Files | CSV, Excel, JSON, Parquet upload; a folder in Google Drive, OneDrive, Dropbox |
| SFTP / FTP | A watched folder; each new file matching a pattern ("sales_*.csv") is a run |
| Databases | Postgres, MySQL, SQL Server, Oracle, MongoDB |
| Warehouses and lakes | Snowflake, BigQuery, Databricks, Redshift; S3, ADLS, GCS (Parquet, Delta, Iceberg) |
| Apps and APIs | Forge apps (built in), Stripe, Google Sheets, HubSpot, any web API (with its docs), any MCP server |

### 8.2 Connecting (for someone with no technical background)
1. **Pick the kind** — logos, not protocols.
2. **Paste what IT gave you** — a connection string, an email, a screenshot of
   settings. The AI fills the form's fields from it and asks only for what is
   missing. Passwords and keys are sealed on save and never shown again (the
   same sealing Forge uses for integration keys).
3. **Test** — a failure is explained in words with the fix: *"Your database does
   not accept connections from Forge. Ask IT to allow these addresses: …"*
   (copy button).
4. **Look around** — the AI lists what it found, in words, with sizes; the
   person ticks what the organisation may use.
5. **Private networks** — IP allowlist and SSH tunnel first; later a small
   **Forge connector** IT runs inside the company network, for sources never
   exposed to the internet.

### 8.3 Read live or bring in a copy
Per ticked table/file the AI proposes, and the person can change:
- **Read live** — nothing copied; each question reads the source. For large lakes
  and warehouses.
- **Bring in a copy** — refreshed on a schedule or when a file lands. For files,
  SFTP, slow databases, and anything joined with app data.

### 8.4 Files that arrive with problems
- Bad rows are set aside in **Needs a look**, never failing the whole run.
- A file whose shape changed is explained: *"This week's file has a new column
  'Region' — add it?"*
- A file is processed once even if uploaded twice (content fingerprint).

---

## 9. Writing into Forge apps

**Studio writes through the app, never around it.** A row written from Studio is
handled exactly as if a person entered it in the app: the app's validation and
rules run, its workflows fire, the writer's role must allow it, it is audited, it
emits the app's record events. Writing straight into an app's database would
skip all of that and is not offered.

Only people the organisation owner allows to write (§4.1), and only where their
own role in that app allows the change.

### 9.1 Edit in place
In Explore, a Forge app's records are editable like a spreadsheet: change a cell,
paste rows, add a row. A refusal shows on the cell in the app's words (*"Payout
over 5,000 needs a manager"*).

### 9.2 Feeds into an app
Before anything is written:
- **What will happen:** *"1,204 new claims, 37 changed, 0 removed — 3 refused:
  missing consignment number."*
- **Matching:** the person picks what a row is matched on (the AI suggests a
  unique field: "the same consignment number").
- **Removing:** never by default. Removing rows the source no longer has is a
  separate, clearly worded choice confirmed by typing the record type's name.
- **Dry run on a copy:** the feed runs once against a copy of the app's data and
  shows the result and which workflows fired (the same copy-and-try machinery
  Smith's trials use).
- **Test first:** a new feed writes to the app's Test side; the person promotes
  it to Production when it looks right.

Every run is a **batch** with **Undo**, which puts back what that batch changed
(within 30 days, and only while the rows were not changed since by someone
else; otherwise Undo names the rows it cannot restore).

A scheduled feed runs as its owner, with the owner's rights. If the owner leaves
or loses the right, the feed pauses and the organisation owner is told.

Writes are marked with the feed's id, so the app's record events never trigger
the same feed again (the event bus loop guard).

---

## 10. Exports

| Format | From | Contents |
|---|---|---|
| PDF | Board, report | Cover (title, filters applied, "data as of", exported by); a section per tile; page breaks never cut a chart |
| PNG | Tile or whole board | Sharp image at 2× |
| Excel | Board, report | One sheet per tile with the data and a native Excel chart; a "How these were made" sheet in words |
| CSV | Report | The rows behind it, in the app's column names |
| PowerPoint | Board | One slide per tile; charts that stay editable in PowerPoint; title and a one-line takeaway written by the AI |

- Exports follow the same slice, masking and permissions as the screen; a link
  can block export.
- Every export carries a footer: who, when, data freshness.
- Rendering uses the headless browser Forge already runs for page looks;
  Excel and PowerPoint are written natively (not as pictures).
- **Scheduled exports** (§3.5) to email, SFTP folder or the organisation's
  bucket; a failed delivery is retried and then reported to the owner.

---

## 11. The AI's behaviour

- **Proposes, never acts on data.** It never writes, links, deletes or shares
  on its own; every change it suggests is a card with Yes / No.
- **One question when unsure,** with choices, never a guess; the answer can
  become a Term.
- **Says what it did** — "How I got this" from the report object (§6).
- **Refuses cleanly** when the person may not see something: *"That needs access
  to Payroll, which you don't have — ask Maya (owner)."*
- **Reads only the catalogue** (§5) and samples it is allowed to see; a question
  never sends rows the asker may not see to the model.
- **Costs are visible.** Asking is cheap (a small model turns the sentence into
  the report object; answers are cached per object and data version). AI use
  counts against the organisation's credit and limits (the existing spend gate);
  a board's AI takeaways are written once per refresh, not per view.

---

## 12. What Studio keeps (its own records)

In the platform database, per organisation:

| Record | Holds |
|---|---|
| `studio_items` | id, kind (board, report, dataset, feed, source, term, folder), name, folder, owner, trusted, body (JSON: the report object, board layout, feed steps…), version |
| `studio_shares` | item, who (person / role / team), level |
| `studio_links` | item, token hash, cut (filter), mode (view/edit), expiry, password hash, email domain, export allowed, revoked |
| `studio_sources` | kind, sealed connection, network mode, last test, chosen tables and copy/live per table |
| `studio_runs` | feed or refresh, started/ended, rows in/out/set aside, batch id, error in words |
| `studio_batches` | the before-image of rows a feed changed in an app (for Undo) |
| `studio_needs_a_look` | set-aside rows with their reason |
| `studio_schedules` | item, when, format, recipients/destination |
| `studio_store` | where the store lives (Forge region or own bucket, role, key) |

Item bodies are versioned; any item can be put back to an earlier version.

---

## 13. Build order

Each phase ships on its own and is measured with real people before the next.

| Phase | Ships | Done when |
|---|---|---|
| 1. Foundation | Store (Forge cloud), app data flowing in, data map, Explore (read-only), Ask | An owner of a 3-app organisation gets a correct answer to 9 of 10 plain questions; numbers match the apps' own pages |
| 2. Reports and boards | Sentence builder, boards, sharing to people/roles/teams, row modes, PDF/PNG/Excel/CSV | A manager builds and shares a 6-tile board in under 10 minutes unaided |
| 3. Links and delivery | Link sharing with cuts, PowerPoint, scheduled exports, Terms, Trusted | A link shows only its cut; revoke is instant; a schedule delivers on time a week running |
| 4. Outside sources | Files, SFTP, Postgres/MySQL/SQL Server, S3/ADLS/GCS lakes, Snowflake/BigQuery; own-bucket store | A non-technical person connects a database from IT's email without help |
| 5. Writing into apps | Edit in place, feeds into apps with preview, dry run, Test first, Undo | 10 feeds a day for a week with no app rule bypassed and every batch undoable |

---

### Phase 1 as built (2026-12-09)

- **Where:** `backend/services/data_studio/` (catalogue, store, sync, query,
  explore, ask, org), `backend/routers/data_studio.py` under
  `/api/orgs/{org_id}/studio`, pages under `frontend/src/app/org/[orgId]/data-studio/`.
- **Switch:** feature `data_studio`, off until the super admin opens it for an
  organisation.
- **Who:** organisation owners and admins only. Per-person rows (§4.2) need a
  person's Forge login tied to their account in each app — that tie arrives
  with sharing in phase 2, and Studio opens to everyone then.
- **Sensitive fields are never copied** (not just masked): with no per-viewer
  access yet, a sensitive value has nowhere it may be shown. Explore shows the
  column, locked, with the reason.
- **The copy:** whole tables on "Refresh data", from a published app's
  Production database (its Neon project), else from the database the app runs
  on here, labelled **Preview** everywhere it shows. Keeping it fresh from the
  apps' record events (§7.2) replaces this loop in a later phase.
- **The store** is the platform's own disk (`FORGE_STUDIO_DIR`, default
  `backend/data/studio/<org>/`), Parquet per table, read by DuckDB.
- **Not yet:** cross-app links (the map shows links inside each app), Terms,
  compare-with, saving reports, boards, sharing, exports, sources, feeds.
- **Found while building:** Blueprints write the same relationship both ways
  round, so a link is read from whichever side holds `id`.

### Phases 2–5 as built (2026-12-09)

- **Where:** new services `access`, `items`, `boards`, `export`, `links`,
  `schedules`, `runner`, `clock`, `door`, `slices`, `sealed`, `sources`,
  `datasets`, `feeds` in `backend/services/data_studio/`; routers
  `data_studio.py`, `data_studio_sources.py`, `data_studio_feeds.py` and the
  public `data_studio_links.py` (`/api/studio-links/{token}`); migration
  `ds1209_data_studio` (nine `studio_*` tables). Pages: Reports, Boards, Feeds,
  Sources (with their editors), the public link page `/s/[token]`.
- **Who:** anyone in the organisation sees what is shared with them. Settings
  (`organizations.settings.studio`) say who may create (`creators`), connect
  sources (`connectors`) and write into apps (`writers`) — "admins" (default)
  or "everyone" — and whether links are allowed. Items are Owner/Editor/Viewer
  per person, member role, app role or team; folders pass sharing down.
- **Rows per person (§4.2):** each app gets a door, `/api/forge/studio`, keyed
  by `FORGE_STUDIO_KEY` (sealed in `.forge/app-settings.json`, handed to
  preview, Test and Production). Studio asks it which ids the person may read,
  signed in as that person by email; owners and admins see every row. The same
  door carries every write, so an app's own rules run on Studio's changes.
- **Report object:** saved reports keep the `QuerySource` shape the AI writes;
  versions on every save; the sentence builder takes dragged fields.
- **Links:** token kept as sha256; optional password (scrypt) and one-time email
  code; a chosen cut of rows; expiry; revoke is immediate.
- **Exports:** PDF and PNG through Playwright; Excel and PowerPoint with native
  charts (openpyxl, python-pptx); PowerPoint takeaways by the AI with a
  rule-based fallback; CSV. Schedules email them; the leader's clock
  (`clock.watch_forever`, every 60 s) sends them, runs scheduled feeds and
  refreshes copies older than 60 minutes.
- **Sources:** Upload, SFTP, Postgres, Redshift, MySQL, Mongo, S3, GCS, Google
  Sheets, Web API. Snowflake, BigQuery, Databricks, SQL Server, Oracle and
  Azure are listed and say they need a driver on the server. IT's email pasted
  in fills the form. Databases may be read live (DuckDB ATTACH) or copied.
  The store can move to the organisation's own bucket.
- **Feeds:** ten clean-up steps (keep where, rename, split, join, change type,
  convert currency, look up, remove duplicates, fill empty, calculate — a
  calculation may use only columns, arithmetic and a short list of functions),
  each one also writable in words; field matching (rules first, then the AI),
  a plan of new / changed / removed / refused with warnings, "Try" (writes
  nothing), Test before Production, refused rows set aside, Undo that never
  overwrites a row changed since (`feed_partly_undone` when it skipped any).
- **Edit in place:** a cell or a new row in Explore goes through the app's door
  as the person editing; sensitive fields are never sent.
- **Not yet:** a real dry run on a copy of the app (Try is a plan); feeds
  triggered by app events; drivers for the warehouse kinds above; a published
  app gets the door only after it is republished or synced; DuckDB's
  httpfs/postgres/mysql extensions download on first use, so a server without
  internet needs them baked into its image. Built and checked with a stand-in
  model and a stand-in sign-in; no real model run, no real sign-in tried.

## 14. Open questions

1. **Pricing:** is Studio part of every plan, or a paid add-on (store size, AI
   questions, connectors)?
2. **People outside the organisation** other than by link (a named client or
   auditor with a login of their own)?
3. **Retention:** how long are copies of outside sources and feed batches kept?
4. **Read-live sources and row rules:** when a lake is read live, row rules are
   applied by Studio — acceptable, or must they come from the source's own
   permissions?
5. **Mobile:** viewing boards on a phone is in; is building on a phone needed?

## 15. Risks

- **Wrong numbers lose trust for good.** Every answer must match the app's own
  pages for the same question — tested on the benchmark apps before each release.
- **Links leak.** Cuts, masking, expiry and the owner's switch are the defence;
  links never reach Sources, datasets or feeds.
- **Writes into apps.** Only through the app's rules, Test first, dry run, Undo,
  and a named owner per feed.
- **Cost of AI questions at scale.** Small model for the sentence step, caching by
  object and data version, takeaways per refresh.
- **Private databases.** Some customers will need the in-network connector before
  they can use outside sources at all.

---

Related memory: analytics are queries on ECharts; process writes on the event
bus; encryption at rest; member scope tenancy; spend accounting and gate; test
and production publishing; workflow nodes are the components; batched read
audit; API docs reach the calls; apps are MCP servers.

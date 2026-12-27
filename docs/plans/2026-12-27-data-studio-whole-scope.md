# Data Studio: the whole scope (2026-12-27)

The owner's words: Data Studio is "the one stop show for managing the data across the apps in the organisation,
reports, visualisation boards, charts, insights, predictions based on the data. Anything which can be done with data
in the most simplest and user friendly way."

Measured against that (not only against Power BI), seven parts were missing. The owner asked for the chart kinds
first, then the other six.

| # | Part | What it adds | Status |
|---|------|--------------|--------|
| 7 | Missing chart kinds | gauge, progress ring, bullet, number cards, histogram, box plot, sankey, sunburst, tree, breakdown (decomposition) tree, network, calendar, timeline (Gantt), filled map, word cloud | done |
| 1 | Data quality | checks on the apps' data: empty fields, duplicates, values outside their allowed set, stale records; fixes through the app's rules | done |
| 2 | Bulk changes | select many records in Explore and change them at once, with a preview and Undo | done |
| 3 | History | dated snapshots of the copy, so "as at" a past day can be asked and compared | done |
| 4 | Predictions | per-record predictions (will this customer leave, will this invoice be late) with reasons; seasonal forecasts | done |
| 6 | Drivers | what drives a number ("what makes customers leave"), segments that stand out | done |
| 5 | Insights | a "this week in your data" page: what changed, what is unusual, what drives it | done |

## Part 7 — what was built

- `query.SHOWS` has the 15 new kinds; `query.fits` offers each only where the answer's shape fits it:
  - one number: dial (always), progress ring (with a target or a percent), bullet (with a target);
    several numbers: cards;
  - a value worked out from a number field, with no comparison: histogram (no grouping) and box plot (up to one
    grouping, at most 30 groups);
  - one or more groupings and one value: tree and breakdown; two or three: flows (sankey) and sunburst; two that are
    not over time: network;
  - by day: calendar; a place grouping: filled map; a text or choice grouping with 5 or more values: word cloud;
  - two date values (min/max by a grouping) or two date columns in a list: timeline. Bars with a line and dots are no
    longer offered for two date values.
- Sankey, sunburst, tree and breakdown take up to three groupings, as a matrix does.
- Histogram and box plot are answered by their own SQL (`query._spread_sql`) over every record the person may see,
  through the report's conditions, period and row rules. A histogram's bands are a round width (1, 2 or 5 of a power
  of ten), about log2(n)+1 of them (5 to 30), empty bands kept; a box plot gives each group its smallest, quarters,
  middle, largest and count. Either answer also lists every way the same report fits when it adds the value up, so a
  person can switch back.
- Still exports draw each new kind the nearest way (`export.STILL`) and say so; an app chart refuses a histogram, a
  box plot or three groupings in words, and draws the others its nearest way (`app_charts.SHOW_TO_MARK`).
- Ask knows each kind and what it needs.
- Screens: `frontend/src/components/data-studio/charts-more.tsx`, plain SVG like the other charts. The filled map
  reads `frontend/public/studio-assets/world-regions.json` (175 shapes, 63 KB), made by
  `scripts/studio_world_regions.py` from Natural Earth Admin 0 – Countries 1:110m (public domain).
- Tests: `backend/tests/test_data_studio_draws_every_kind.py`; three exact-list tests in
  `test_data_studio_draws_more_ways.py` updated for the new kinds. All 571 Studio tests pass.
- Looked at in a browser: a standalone page rendering every new kind full size and as a board tile (not the live
  Studio pages, which are served from the main checkout).

## Parts 1 and 2 — what was built

- `quality.check_record` checks one kind of record over the copy, only the rows the person may read, by code (never
  a model). Faults name their records (up to 2,000; the count is always the whole count):
  - a field the app needs, empty; a choice that is not one of its choices (case, spaces and dashes aside, as filters
    match them), with the values found;
  - a link to a record that is not there (skipped when the other record has no copy);
  - the same name (the app's label field) or email, phone, reference or code twice, case and spaces aside — the
    repeats are named, the first of each left out, so removing them keeps one;
  - an email, phone number or web address that cannot be one (by the field's name or label);
  - a date before 1900 or more than two years ahead; a number more than 8 robust deviations from the median (at
    least 20 values).
  A field the app does not need that is empty on half or more of 10+ records is a note, said and not counted.
  Sensitive fields are never checked. The score is the share of records with no fault; `check_org` scores every
  app and kind of record, worst first, and says (rather than fails on) a copy that cannot be read.
- `bulk.plan` works out a change to many records — picked ids, the Explore filters, or every record — over only the
  person's rows: each record from what to what, the ones that already say it left out, at most 5,000. A value is
  read in the field's own kind (a choice as the app spells it, yes/no, a number, a date, a link by the other
  record's name — asked when two share it) or refused in words; a field the app needs cannot be emptied; sensitive
  fields cannot be set.
- `bulk.apply` writes each record through the app's door as the person (`feeds.write`), keeping each before-value in
  a `bulk` run, so `POST /bulk/{run}/undo` puts the whole change back (`feeds.undo`) — never over a record changed
  since. A refusal is the app's own words. The copy shows the change, and the undo, at once.
- Routes: `GET /quality`, `GET /quality/records/{key}`, `POST /bulk/plan`, `POST /bulk/apply` (with `expect`: a
  change whose records changed since the person looked is refused, to look again), `GET /bulk/recent`,
  `POST /bulk/{run}/undo` (whoever made it, or an admin, within 30 days). Changing needs the organisation's
  "writers" permission, as editing a cell does. `POST /explore` takes `ids`.
- Screens: a Quality tab (score per app and kind of record; each problem with "Show and fix", which opens its
  records in Explore already picked, the change dialog starting on the problem's field; recent changes with Undo).
  Explore (now `components/data-studio/Explore.tsx`) has a tick box per record, "select all that match", Change and
  Remove: the dialog shows the plan before anything is written, then the result with Undo.

## Part 3 — what was built

- Every "Refresh data" keeps that day's copy of each table (`store.keep_history`, called from `sync.copy_app`; a
  failure never fails the copy). A day when the table is the same as the last kept file keeps no new file: it points
  at the earlier one (by the table's digest). `history.json` beside the manifest holds only dates. Every day is kept
  for 90 days, then the first kept day of each month for 24 months, then nothing; a file no day reads is deleted.
  Moving the store to the organisation's bucket moves the kept days too. Nothing is kept for a source read live.
- A report takes `as_at` (a past day): each kind of record it reads is read as the copy held it at the end of that day
  (the last kept day on or before it), and "this month" and the like count from that day. A linked record kept only
  since later gives its names as they are now; the record read itself must have the day, or it says the first day
  kept. "How I got this" says the day. Today or later is now.
- `compare: {"as_at": day}` sets a report beside how the same report answered at the end of that day (the same
  dates for its period, not moved), with any grouping. A drill keeps the day. "Why it changed" counts from it. An app
  chart refuses a past day in words. Ask knows both, and is told today's date.
- `history.changes`: between the end of one day and another (or now), how many records were added, removed and
  changed, how many changed in each field, and the first 50 of each, field by field, links by name.
  `history.story`: one record across every kept day — as first kept, each day something changed and what, added,
  removed. Both read only the person's rows and never a sensitive field.
- Routes: `GET /history/records/{key}`, `POST /history/changes`, `POST /history/record`; `POST /explore` takes `as_at`.
- Screens: the report builder has "As at" (now or a past day) and "Compare with how it was on a day". Explore has a
  history bar (kept since, "Show it as at" a day — read-only, said — and "What changed since…", with counts, the
  fields that changed and before → after) and a history button on each row for its story.

## Parts 4 and 6 — what was built

- A new **Predict** tab ("Understand and predict"). A person picks a kind of record and an outcome on it: a choice
  being one value ("Status is Cancelled"), a yes/no, or a number. For a choice they tick the values that mean "not
  decided yet" (a value like Open is ticked for them); those records are predicted for, never learned from.
- **What goes with it** (`predict.drivers`, `POST /understand`): for each field, the values (or, for numbers and
  dates, the quarter bands) where the outcome is far more or less common than usual — only when the difference is
  more than chance (|z| ≥ 2), at most three per field. Then up to three groups where it is most common, from a decision
  tree three deep, each said as its conditions with each field once ("Channel is Phone and Amount is 604 to 737").
  Every row and group names its records and opens them in Explore.
- **Which are likely to end that way** (`predict.predict`, `POST /predict`): gradient boosting learned from the
  decided records. A quarter is held back first, and the result is said in plain numbers ("of the fifth it called
  most likely, 70% had status Cancelled, against 25%"), graded good / fair / weak. Only the fields that help on the
  held-back records are kept (permutation importance), so a field that tells nothing is not used and not named. Each
  undecided record gets a likelihood (or an expected number) and the two or three fields that raise it most.
- **A field that gives the answer away** — one that on its own tells the outcome almost exactly on held-back records,
  such as a date filled in only once an order is cancelled — is left out of both, and said.
- Only the person's rows are read (their row rules), a sensitive field is never used, a linked field is read by its
  name, and too few records (under 30, or under 8 on either side) are said in words.
- **Seasonal forecasts**: with two whole seasons (two years by month, eight quarters, two weeks by day), Holt-Winters
  (level, trend and the season's pattern) is tried beside Holt's trend and used when its one-step error is at least a
  tenth smaller; the answer then says it follows the pattern of each year (or week).
- Nothing is written to the apps; numpy and scikit-learn were already dependencies.

## Part 5 — what was built

- A new **This week** tab (after Ask): what moved in the 7 days ending today across every app, the most surprising
  first (`insights.week`, `GET /insights`), over only the person's rows.
- For each kind of record with a date that says when it happened (placed, created, filed… else its first date):
  - how many came in, against the 7 days before and the eight weeks before that, said only when it is far from the
    usual (robust z ≥ 2) or the most or fewest in nine weeks, never on fewer than 5 a week. "Why it changed" is
    added when one grouping made most of it;
  - each money amount added up the same way, left out when it only moved with the count;
  - a choice or yes/no whose share moved (z ≥ 2.5 and at least 5 points), the value that rose said first;
  - where the copy from a week ago was kept (part 3), how many records were removed and changed since. Only new ones
    are left to the count.
- Each card shows the nine weeks as small bars and opens as a report giving the same number (the last 7 days set
  beside the 7 before). Steady kinds of record are listed as steady, and a quiet week is said as one.


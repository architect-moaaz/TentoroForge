# Data Studio: the whole scope (2026-12-27)

The owner's words: Data Studio is "the one stop show for managing the data across the apps in the organisation,
reports, visualisation boards, charts, insights, predictions based on the data. Anything which can be done with data
in the most simplest and user friendly way."

Measured against that (not only against Power BI), seven parts were missing. The owner asked for the chart kinds
first, then the other six.

| # | Part | What it adds |
|---|------|--------------|
| 7 | Missing chart kinds | gauge, progress ring, bullet, number cards, histogram, box plot, sankey, sunburst, tree, breakdown (decomposition) tree, network, calendar, timeline (Gantt), filled map, word cloud |
| 1 | Data quality | checks on the apps' data: empty fields, duplicates, values outside their allowed set, stale records; fixes through the app's rules |
| 2 | Bulk changes | select many records in Explore and change them at once, with a preview and Undo |
| 3 | History | dated snapshots of the copy, so "as at" a past day can be asked and compared |
| 4 | Predictions | per-record predictions (will this customer leave, will this invoice be late) with reasons; seasonal forecasts |
| 6 | Drivers | what drives a number ("what makes customers leave"), segments that stand out |
| 5 | Insights | a "this week in your data" page: what changed, what is unusual, what drives it |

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

# Data Studio beyond Power BI (2026-12-22)

The owner (2026-12-22): "I wanted to build the data studio to have its own feature and beat the Power BI in ease and
features." Then: "remove Power BI and build all of these". Power BI was removed in 1afb9cd7. This plan closes the five
gaps measured against Power BI. Each part stays as easy as the rest of Studio: nothing to configure before it helps,
choices offered only where they fit the answer, and the words written by code.

Branch `claude/data-studio-beyond`, from smithv5 0f3b6300; one commit per part, tests per part, nothing deployed.

## Where Studio stood (from the code)
- Five ways to draw an answer (`query.SHOWS`): number, bar, line, donut, table (+ a pivot for two groupings).
- No click-to-filter between tiles, no drill.
- A board's filter bar: choice fields by label, and a period word.
- No forecast, trend, anomalies or "why".
- Boards: one page, four columns in reading order, three heights; one look.

## Part A: more ways to draw, offered only when they fit
- New `show` kinds: **stacked** bars and **heatmap** (two groupings), **area**, **combo** (bars and a line, two values),
  **scatter** (two values), **kpi** (a number against a target, with how far along), **funnel**, **treemap**,
  **waterfall**, **map** (points from latitude and longitude, on OpenStreetMap tiles).
- `query.fits(...)` names the kinds that suit an answer's shape. The report page offers only those ("Show as"), so a
  person can't pick a chart that says nothing.
- **Targets**: a report may carry `target` (a figure) for KPI and bars. **Colour rules** on a value (`rules`: above
  or below a figure → good / warn / bad) colour table cells, bars and the KPI.
- Exports draw each new kind as its nearest still kind (bars, line or table) and say so in the tile's line.
- Still drawn by hand in SVG, as now: the same picture on a board, a link, an app page and a PDF.

## Part B: click to filter, drill down, drill through
- **Click to filter**: on a board, clicking a bar, slice, cell or row filters every tile with a field of that name.
  Clicking again clears it, and the filter bar shows it like any other filter.
- **Drill down**: a date grouping goes year → quarter → month → week → day, and the period follows the clicked one.
  A two-level report drills from the first grouping into the second.
- **Drill through**: "See these records" lists the records behind any bar, cell or number, with the report's
  conditions plus the clicked value.
- One engine function, `query.drill(q, at, to)`, returns the new report object, so the AI, links and boards all drill
  the same way. Rows still follow the person.

## Part C: filters that match the data
- The filter bar offers what the tiles' fields are: choices (as now), **number ranges** (between), **date ranges**
  (from–to, beside the period words), **text search** (contains), and **yes/no**.
- `boards.filter_options` returns each with its kind (and, for numbers, the smallest and largest in the copy).
- `with_filters` takes `op` (`is`, `in`, `between`, `contains`) and applies each filter by field label, as now.

## Part D: analysis
- **Trend line** and **forecast** on any answer over time: least-squares trend, and a Holt (level + trend) forecast of
  the next periods, with a band from the fit's error. Marked as forecast, never as data.
- **Unusual points**: a point far from its neighbours (robust z-score over a rolling median) is marked and said
  ("March was unusually high: 63 against a usual 40").
- **Why did it change?** For a number against the previous period (or last year), Studio breaks the change down by
  each grouping the record has, then says which few groups made most of it ("Most of the rise, +12 of +15, came from
  Maersk"). Rows follow the person. This is one call: `POST /explain`.

## Part E: layout and looks
- **Pages**: a board may have several pages, each with its own tiles, under one filter bar.
- **Free layout**: tiles placed on a 12-column grid by position and size, dragged and resized in edit mode. The
  four-column flow stays the default and reads as it did.
- **Themes**: a board picks one of a few looks (palette and density). Every chart draws with the board's palette.
- **Phone**: tiles stack in reading order (left to right, top to bottom, by position), and a tile can be hidden on
  phones.
- **Saved views**: a board keeps named filter-and-page states ("Riyadh this quarter"), one click to go back to.

## Tests
- Engine (Python): `fits`, the new kinds' checks, targets and rules, `drill` (down and through, for dates and
  groupings), filter ops, forecast, trend, unusual points, explain, and pages, positions and themes in a board's body.
- Routes: as owner, member and link (a link's cut still holds through drill and filters).
- Frontend: `tsc`.
- A browser pass is not possible here, because 6500/6501 serve the main checkout. That is said in the PR.

## What was built (2026-12-22, branch claude/data-studio-beyond)
| Part | Commit | Tests |
|---|---|---|
| Power BI taken out | 1afb9cd7 | — |
| A: more ways to draw | 4fbe762d | `test_data_studio_draws_more_ways.py` |
| B+C: click, drill, filters | ca60eee2 | `test_data_studio_drills_and_filters.py`, `routers/test_data_studio_drill_routes.py` |
| D: trend, forecast, unusual, why | 3bab862f | `test_data_studio_says_what_the_numbers_do.py` |
| E: pages, free layout, looks, phones, views | 1baa56a0 | `test_data_studio_board_layouts.py` |

Where the build differs from the plan, or did not get to:
- A board answers only the page on screen; an export, a link and an app page take every page, each under its name.
- Your own saved views are kept in the browser. Views for everyone are kept in the board and set by its editors.
- A shared link and an app-page frame are now sent the board's layout without its tiles' report definitions.
  Before this, each tile's raw query (conditions included) reached anonymous link viewers.
- The link page (`/s/[token]`): a link that may be changed has the filter bar, and its tiles can be clicked to filter or
  drill down, with the link's cut holding throughout and no records behind a number. Its downloads take the filters on
  screen. A fixed-view link stays as it was made. A link's or app frame's open is counted once: filtering or drilling
  it afterwards is not another open (branch claude/data-studio-link-drill).
- "No steady rise or fall" is said only when someone asked for the trend.
- No browser pass yet (see Tests).

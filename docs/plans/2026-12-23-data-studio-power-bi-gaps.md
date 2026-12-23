# Data Studio: closing the Power BI gaps (2026-12-23)

The ask: close every Big and Medium gap against Power BI, and let one report draw on several sources from
different apps. Built on `claude/data-studio-power-bi-gaps` = smithv5 (acb270d7) + PR #82 merged.

## Already there (checked in code before building)

| Power BI | Data Studio, before this plan |
|---|---|
| Analyze in Excel / refreshable feed | Studio keys: CSV, JSON and an OData v4 feed per report, tile and dataset |
| Power Query | Feeds: steps (keep where, rename, split, join, change type, currency, look up, dedupe, fill empty, calc) into a dataset or an app |
| Version history | Every save kept; any version put back (`Versions`) |
| DirectQuery | A source table can be read in place (`RecordType.live`) |
| Alerts to Teams | Alerts post to chosen Teams or Slack channels |
| Cross-app link | PR #82 matches: a confirmed link between two apps on a value both keep |

## Parts

| Part | Gap | What is built |
|---|---|---|
| A | Data modelling (Big), several apps in one report | **Fields through links**: `carrierId.region`, `match_x.country`, up to two hops, within an app, across confirmed links between apps and sources; row rules hold at every hop; sensitive fields refused. **Combined records**: one record type made of several from different apps or sources (all customers from Shop and Stay), each row saying where it came from, each part read with its own row rules. |
| B | Matrix (Big) | `show: "matrix"`: up to three row groupings and one across, several values, subtotals and a grand total (DuckDB `GROUPING SETS`). |
| C | DAX time intelligence and table calculations (Big) | Periods year/quarter/month to date and last 12 months, compared with the same stretch a year before. Values shown as running total, moving average, rank, change and % change from the previous row. |
| D | Power Query (Big, partly there) | New feed steps: replace values, unpivot, group and add up, append rows from another dataset, fill down, sort. |
| E | Excel / Microsoft 365 (Big, partly there) | OData `$filter` (eq, ne, gt, ge, lt, le, and, contains) and `$orderby` answered instead of refused, so Excel and Power Query can fold their filters. |
| F | What-if and field parameters (Medium) | Board parameters: a number a viewer slides, used in formulas as `[Parameter name]`; a switch that changes which field or value the board's tiles use. |
| G | Paginated reports (Medium) | A printable report of every row (to 20,000): page header and footer, header row repeated, page numbers, totals at the end. |
| H | Deployment pipelines (Medium) | Board stages: edits go to a draft; viewers see the published version until it is published; publish and roll back are audited. |
| I | Custom visuals (Medium) | A custom chart: an ECharts option written as JSON, bound to the answer's columns, no code runs. |

## Status (2026-12-23, branch `claude/data-studio-power-bi-gaps`, local, not pushed)

All nine parts are built and tested: 540 Data Studio backend tests and the frontend Studio tests pass, and the
frontend type-checks clean. Nothing has been tried in a browser yet (the local servers serve the main checkout).

| Part | Commit | Tests |
|---|---|---|
| A | 40d6b8ad | test_data_studio_reports_reach_through_links_and_combine_apps.py |
| B, C | 423a7b82 | test_data_studio_matrix_and_time_intelligence.py |
| D | a0bfc1ac | test_data_studio_feed_steps_reshape_rows.py |
| E | fdc8c685 | test_data_studio_odata_filters_are_answered.py |
| F | c5f48863 | test_data_studio_matrix_and_time_intelligence.py (what-if, switches) |
| G | 3202cfa2 | test_data_studio_paged_report.py (prints a real PDF through Chromium) |
| H | 1085e1c1 | routers/test_data_studio_board_stages.py |
| I | (this commit) | test_data_studio_custom_visuals.py |

Found on the way, not changed here: a feed's preview and its lookup/append steps read a record's whole copy
without the reader's row rules (only Studio access is checked).

## Not closed by code

- **Ecosystem** (community, training, consultants): not a code problem.
- **Warehouse connectors on real accounts**: PR #82's SQL Server, Oracle, Snowflake, BigQuery and Databricks
  adapters are built and unit tested, never run against a real account.
- **Native phone app**: boards have a phone layout and Forge apps install as PWAs; no store app.
- **Teams store app**: needs a Microsoft app registration; boards open in a Teams website tab through an embed.
- **Scale past one machine**: app copies stay at 2 million rows a table on DuckDB; big tables are read in place.

# Data Studio — what was left after PR #57 (2026-12-22)

Picked up from `smithv5` @ 66ded2ef (PR #57 and its review fixes are already in). Everything here is the "Not built
(next PR, on purpose)" list from `2026-12-16-data-studio-completion.md`, plus its two "known limits".
Real-model testing stays out (Moonshot balance is empty); every AI step is tested with a stub model.

## Order (each item ships with tests; commit per item)

1. **Known limits** (small, security first)
   - Link-guess counters live in each worker's memory (2 workers → double the tries). Keep them in Redis when it is
     there, memory otherwise.
   - DNS rebinding on outside sources: resolve the name once, check that address, and connect to that address.
2. **Ask for access** (spec §4.1). Opening something you cannot see offers "Ask for access"; the owner gets Approve /
   Decline. New table `studio_access_requests` + migration. Approve = add a share at the level asked.
3. **Feeds on app changes** (spec §9.2). A feed may run "when the app's data changes": after each copy of an app,
   run the feed if rows are new or changed since its last run. Writes are marked with the feed's id so a feed never
   triggers itself.
4. **"Keep as a Term"** (spec §5). After the AI asks a clarifying question and the person answers, offer to keep
   the meaning as a Term. Tested with a stub model.
5. **Cross-app links** (spec §3.3, §6). The AI proposes "Customer in Shop and Guest in Stay look like the same
   person — matched on email for 92% of rows"; Yes / No / Not sure. A confirmed link is stored and a report may
   group or filter by the other record's fields through it. Never a free-form join.
6. **Map charts** (spec §3.4). A place kind (country / region / city, latitude+longitude) in the catalogue, and
   `show: "map"` drawn without a map service (no key, no internet).
7. **Warehouse drivers** (Snowflake, BigQuery, Databricks, SQL Server, Oracle). Each is an optional, lazily imported
   adapter: not installed → the same clear "needs a driver" message as today. Tested against fakes only, and
   marked in the PR as **not verified against a real account**.
8. **A true dry run for feeds** (spec §9.2). Run the feed against a scratch copy of the destination table, show
   what changed and which workflows would fire, then throw the copy away.

## Rules kept
Branch `areebforge`; no Co-Authored-By; nothing in `output/`, `.env`, `apps.json`; AI never writes SQL; every new
read goes through `query.check` then `compile_sql`.

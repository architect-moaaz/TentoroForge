# Learning: the top 20 patterns on local data, 29 Dec 2026

Made by `backend/scripts/learning_backfill.py --output-root <output> --top 20`. It replays every local app folder's run ledgers and incident ledger through the same adapters a live build uses, into an in-memory database, and writes nothing into any app. Titles are generalised: app names, people, sample values and client words become `<name>`, `<value>` or `<values>`.

**This is the Phase 2 check: are these real, repeated problems?** It covers the local stack only. The same run on forge-v3's output is a host action, so it waits for the owner's ask and the coordinator's GO.

Replayed 71 apps: 69932 ledger lines, 3761 incidents; 16846 events; 392 patterns, 222 candidates.

| # | Pattern | Kind | Component | Apps | Events | Status |
|---|---|---|---|---|---|---|
| 1 | the platform restarted while it ran | build.run |  | 18 | 81 | candidate |
| 2 | entity_fields: Data↔Database: sample data does not fit | build.repair | data_model | 13 | 726 | candidate |
| 3 | page_details: Observer↔Requirement: has no place to do it | build.repair | pages | 12 | 17 | candidate |
| 4 | entity_fields: Observer↔Requirement: leaves out what was asked | build.repair | data_model | 11 | 96 | candidate |
| 5 | workflow_steps: Observer↔Requirement: is never set or shown | build.repair | workflows | 10 | 240 | candidate |
| 6 | entity_fields: Observer↔Requirement: contradicts another part | build.unrepaired | data_model | 10 | 37 | candidate |
| 7 | entity_fields: Observer↔Requirement: sample data does not fit | build.unrepaired | data_model | 9 | 31 | candidate |
| 8 | workflow_steps: Observer↔Requirement: has no place to do it | build.unrepaired | workflows | 9 | 18 | candidate |
| 9 | page_contracts: Navigation↔Page: is not reachable | build.repair | pages | 8 | 384 | candidate |
| 10 | entity_fields: Observer↔Requirement: has no place to do it | build.unrepaired | data_model | 8 | 22 | candidate |
| 11 | workflow_steps: Observer↔Requirement: leaves out what was asked | build.unrepaired | workflows | 8 | 8 | candidate |
| 12 | column <value> does not exist | runtime.error | pages | 7 | 3668 | candidate |
| 13 | page_contracts: Observer↔Requirement: leaves out what was asked | build.repair | pages | 7 | 182 | candidate |
| 14 | workflow_steps: Observer↔Requirement: names something not defined | build.repair | workflows | 7 | 175 | candidate |
| 15 | page_contracts: Observer↔Requirement: has no place to do it | build.repair | pages | 7 | 98 | candidate |
| 16 | invalid input syntax for type uuid: <value> | runtime.error | pages | 7 | 42 | candidate |
| 17 | relation <value> does not exist | runtime.error | pages | 7 | 42 | candidate |
| 18 | app_flows: Navigation↔Page: is not reachable | build.repair | platform | 7 | 28 | candidate |
| 19 | page_contracts: Purpose only mentions showing the plan, how to join, and the panel, but does not state that the hiring team member can join directly or repo | build.repair | pages | 7 | 21 | candidate |
| 20 | workflow_steps: The requirement specifies the agency can choose to show or hide the client's name when listing the job order on <name> jobs, but the workflo | build.repair | workflows | 7 | 21 | candidate |

## Reading it

- **"Apps" counts app folders.** Seven of the local apps are copies of one app, so a pattern that shows exactly 7 apps is often one app seen seven times. Lessons above organisation scope need 3 organisations, so copies cannot climb on their own.
- **Repair findings** are split one event per finding. Each groups by the step that wrote it (`entity_fields`), the check that found it (`Observer↔Requirement`) and its shape (`leaves out what was asked`). A finding with no known shape groups by its generalised words; those are the long rows.
- **Runtime errors** group by kind, generalised message and the kind of file the app's top frame is in. The 3,668 `column <value> does not exist` events are a page reading a column its database does not have.
- **The sorter** agrees with a hand-labelled sample at 19 of 20 (95%; the bar is 85%), in `tests/learning/test_changes_after_the_build_are_sorted_and_the_person_asked_once.py`.

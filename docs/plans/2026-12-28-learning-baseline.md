# Learning baseline, 28 Dec 2026

Taken by `backend/scripts/learning_baseline.py --days 90` on the **local** stack (the main checkout's database, app folders and usage ledger). It holds counts only.

**This is a local baseline.** The local stack holds 86 messages from people in the window, so treat these numbers as a check that the method works, not as Forge's real performance. The real baseline is the same script run against forge-v3's database and output. That is a host action, so it waits for the owner's ask and the coordinator's GO.

Window: 2026-09-29 to 2026-12-28

| Measure | Value | Based on |
|---|---|---|
| Iterations to yes (misread + unsaid, per app built) | 0.38 | 16 apps built; all kinds: misread 6, taste 2, unsorted 5 |
| Smith fix rate | 96.3% | 27 turns that asked for a change |
| Runtime errors per app-week | 0.529 | 558 occurrences |
| Repairs per build | 7.28 | 98 build runs |
| Cost per app | $97.97 | build $95.57, Smith $2.4; 8 apps |

- Runtime errors are per app-week: running apps do not report sessions yet.

## How each measure is counted

- **Iterations to yes.** For each app whose first build finished in the window, count the messages its people wrote after that build that either changed the app or say the build is wrong or lacking. Leave out build commands ("Approve requirements", "Build app"). Sort each one into misread, unsaid, taste or changed mind using rules over the person's words (`services/learning/iteration_kinds.py`). The value is the mean of misread + unsaid per app. Messages that match no rule are reported as unsorted. The model-based sorter replaces the rules in Phase 2.
- **Smith fix rate.** Of the turns after a build where a person asked for a change, count those where the app changed (a Blueprint commit, edited files, or Smith's own status `resolved`) and the person's next message did not complain. Turns that end with Smith asking a question, or still working, are decided by the turn that follows, so they are left out.
- **Runtime errors per app-week.** Occurrences in `runtime_exceptions` last seen in the window, divided by apps with a finished build and by weeks. Running apps don't report sessions yet, so "per 1,000 sessions" starts with the Phase 1 stream.
- **Repairs per build.** `observer:repair` events in each build run ledger (Smith and job ledgers left out), the mean.
- **Cost per app.** `est_cost_usd` from the usage ledger by app, split into Smith (`kind == "smith"`) and building (every other kind), the mean over apps with spend.

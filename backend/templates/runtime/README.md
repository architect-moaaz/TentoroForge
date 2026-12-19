# Tentoro Forge Runtime

This directory contains the **embedded runtime** that gets copied into every generated Next.js app. It provides:

- **Workflow execution** — runs the workflow definitions designed in the workflow editor
- **Rule evaluation** — validates form inputs, checks access policies, computes derived fields
- **FEEL-lite expressions** — the same expression language used in the visual editors

## Files

```
runtime/
├── feel-lite/              # FEEL-lite expression engine
│   ├── tokenizer.ts        # Lexer
│   ├── parser.ts           # AST parser
│   ├── ast.ts              # AST node types
│   ├── evaluator.ts        # AST evaluator
│   ├── validator.ts        # Expression validator
│   └── index.ts            # Public API
├── workflows/              # Workflow execution engine
│   ├── types.ts            # WorkflowDefinition, Node, Edge types
│   ├── engine.ts           # Node walker / executor
│   └── index.ts            # Public API (triggerWorkflow, etc.)
├── rules/                  # Rule evaluation engine
│   ├── types.ts            # ProjectRule types
│   ├── engine.ts           # Validation, access, computed, state machine
│   └── index.ts            # Public API (validateField, canAccessField, etc.)
├── runtime-loader.ts       # initializeRuntime() — call once at boot
└── README.md
```

## How It's Used in Generated Apps

These files are copied to `src/lib/` in every generated Next.js app:

```
output/myapp/
├── src/
│   ├── lib/
│   │   ├── feel-lite/
│   │   ├── workflows/
│   │   ├── rules/
│   │   └── runtime-loader.ts
│   ├── app/
│   │   └── api/
│   │       ├── workflows/[id]/execute/route.ts  # Generated
│   │       └── surveys/route.ts                  # Generated, calls runtime
│   └── components/
│       └── WorkflowTriggerButton.tsx             # Generated
├── workflows/
│   └── *.json                                     # Workflow definitions
└── rules/
    └── *.json                                     # Rule definitions
```

## Event Layer (events/)

Durable eventing so generated apps support "when X happens, do Y" and
schedules (R1/R2/R3):

- `events/bus.ts` — Postgres event bus over the `forge_events` table.
  `emitEvent(type, {entity, entityId, payload})` inserts a row;
  `processPendingEvents(limit)` claims rows (`FOR UPDATE SKIP LOCKED`) and
  (a) starts workflows whose top-level `trigger: {kind:"event", event}`
  matches, (b) resumes runs paused on a `wait_for_event` node. Processing
  runs inline after emit (fire-and-forget) and from `/api/cron/tick` as a
  sweeper. Emission is strictly non-fatal.
- `events/cron.ts` — self-written 5-field cron matcher (numbers, `*`,
  steps, commas, ranges; UTC) + `isDue` fire-once-per-window logic.
- `events/scheduler.ts` — `runDueSchedules(now)` fires workflows with
  `trigger: {kind:"schedule", cron}` against `forge_schedules` last-run state.
- `events/triggers.ts` — pure trigger-contract helpers
  (`getTriggerContract`, `findWorkflowsForEvent`, `buildResumeInput`).
- `events/emit-node.ts` — `emit_event` workflow-node handler factory.

The data engine emits `"<entitySlug>.created|updated|deleted"` after every
successful insert/update/delete. Workflow nodes: `emit_event` publishes a
custom event; `wait_for_event` pauses through the SAME persistence as
human tasks (`workflow_tasks`, task_type `wait_for_event`).

Tests: `__tests__/run-event-tests.sh` (cron matcher + trigger matching +
emit/wait nodes through the real engine).

## Row-level Scoping (data-engine.ts + ownership-rules.ts)

Authentication answers *who is calling*; `src/lib/ownership-rules.ts` answers
what the engine does with a column that names the acting user. It is projected
from the Blueprint's `security.ownershipRules`, where an object rule names an
entity, a column, whether the column holds the actor's user id or their
workspace id, and its **kind**. Prose entries in the same list document policy
and enforce nothing.

Both kinds are filled from the session in `create()`, so a request body never
decides who a row is attributed to. They differ in one thing:

| kind | filled on create | filters reads and writes |
| --- | --- | --- |
| `scope` (default) | yes | **yes** — `ownerId`, `workspaceId` |
| `attribution` | yes | no — `createdByUserId`, `changedByUserId` |

That distinction is load-bearing. An ATS fills `createdByUserId` on every
candidate and still means every recruiter to see every row; scoping on it would
narrow an application designed to be shared, silently, across every list, detail
route, KPI tile and chart at once. The Blueprint says which is which — nothing
here infers it from the column name.

`scopeConditions()` turns a `scope` rule into a WHERE predicate, and every path
that touches rows applies it: `query`, `findById`, `stats`, `resolveAggregate`,
`resolveSeries`, `resolveSearch`, `update` and `remove`. It lives in the engine
rather than in the API route because the server render calls these functions
directly, without passing through the route.

An entity with no rule is **not** scoped — correct for an app authorised by role
rather than by record. A rule that cannot be applied (no actor, or a column the
table does not carry) matches nothing and logs why: drift fails closed.

Tests: `__tests__/run-ownership-tests.sh` (renders the manifest with the real
projection, then runs the shipped `data-engine.ts` against it with `drizzle-orm`
and `@/db` stubbed — no bundler, no `node_modules`).

`__tests__/run-email-tests.sh` runs the shipped `workflows/index.ts`
`send_email` handler. An application knows which service it is meant to send
through: `src/lib/integrations/connected.ts` is projected from the Blueprint's
`integrations` (its owner chose the service in conversation) and names the
provider plus the NAME of the variable carrying its credential — never a
value, which arrives in the app's environment from the platform's credential
store. A step that cannot send says which of the four things happened (no
service connected, the credential unset here, nobody to send to, the provider
refused) and returns `sent: false`; the engine collects those notices onto the
run and the dispatch shows them instead of a success toast. There are three
ways to send: SMTP (nodemailer), Microsoft 365 through Microsoft Graph
(`workflows/msgraph-mail.ts`, for a mailbox that refuses SMTP sign-in), and
Resend. A declared provider is the only one tried; undeclared, SMTP comes
first, then Graph, then Resend.

Microsoft Graph sends in one of two ways, from an Entra application's
`MSGRAPH_TENANT_ID`, `MSGRAPH_CLIENT_ID` and `MSGRAPH_CLIENT_SECRET`:

- **As the application** (no `MSGRAPH_REFRESH_TOKEN`): the application
  permission Mail.Send, consented to by a Global Administrator; it sends as the
  mailbox `FORGE_EMAIL_FROM` names (`/users/{mailbox}/sendMail`).
- **As one signed-in mailbox** (`MSGRAPH_REFRESH_TOKEN` set): the delegated
  permission Mail.Send, which the mailbox's owner consents to. For a Microsoft
  365 bought through GoDaddy or another reseller, whose Global Administrator
  role belongs to the reseller, so admin consent is refused. Someone presses
  "Sign in with Microsoft" on Forge's Microsoft 365 (Outlook API) card; Forge
  keeps the refresh token, with `MSGRAPH_REFRESH_TOKEN_ISSUED_AT`, and the app
  receives both when it is published. It sends as `/me`; `FORGE_EMAIL_FROM`
  gives only the name shown, and an address there that is not the signed-in
  mailbox is refused before Microsoft refuses it (ErrorSendAsDenied).
  Microsoft gives a new refresh token at every use (each good for about ninety
  days): `workflows/msgraph-token-store.ts` keeps the newest in the app's own
  database (`forge_mail_tokens`, sealed with `SENSITIVE_ENCRYPTION_KEY`), and
  the newest of that and the published one is used, so a new sign-in on Forge
  wins over an older kept token. A password change or a revoked session ends
  the sign-in (`invalid_grant`): each message then says the sign-in for that
  mailbox expired or was revoked and that someone must sign in again on Forge
  and publish again.

Either way, files of 3 MB or more and pictures shown in the message (`cid:`)
go through a draft and upload sessions instead of one `sendMail` call.
`__tests__/run-email-tests.sh` runs both ways against a stand-in Microsoft.

`__tests__/run-insert-tests.sh` runs the shipped `workflows/index.ts`
`_finalizeInsert` the same way: a value is shaped by drizzle's own `dataType`
(a Date for `timestamp()`, text for a string-mode `date()`), because
postgres.js has no serializer for a Date on a text-bound parameter and throws
from `Buffer.byteLength` — the Create Case insert failed on its due date.

## API Route Example

```ts
// src/app/api/surveys/route.ts
import { db } from "@/db";
import { surveys } from "@/db/schema";
import { initializeRuntime } from "@/lib/runtime-loader";
import { validateEntity } from "@/lib/rules";
import { triggerWorkflowEvent } from "@/lib/workflows";

await initializeRuntime();

export async function POST(req: Request) {
  const body = await req.json();

  // 1. Validate against rules
  const validation = await validateEntity("Survey", body);
  if (!validation.valid) {
    return Response.json({ errors: validation.errors }, { status: 400 });
  }

  // 2. Insert
  const [created] = await db.insert(surveys).values(body).returning();

  // 3. Trigger workflows listening for this event
  await triggerWorkflowEvent("survey_created", { surveyId: created.id });

  return Response.json(created);
}
```

## Form Component Example

```tsx
// src/components/SurveyForm.tsx
"use client";
import { validateField } from "@/lib/rules";

export function SurveyForm() {
  const [title, setTitle] = useState("");
  const [errors, setErrors] = useState<string[]>([]);

  const handleTitleChange = async (value: string) => {
    setTitle(value);
    const result = await validateField("Survey", "title", value);
    setErrors(result.errors);
  };

  // ...
}
```

## Telling Forge When It Breaks

`error_reporter.ts` is how a generated app reports its own failures, so that
an owner typing "it crashed" or "it's really slow" into Smith gets an answer
made of what happened rather than a paraphrase of the complaint.

- **Crashes** POST to `/api/projects/<id>/runtime-exceptions`. Identical
  crashes inside a short window coalesce — a loop is one thing to fix.
- **Slow responses** POST to `/api/projects/<id>/incidents`. These never
  coalesce: for slowness the repeats *are* the measurement.
- Both land in the project's own `.forge/incidents.jsonl`, beside its run
  ledger, readable with `cat` on a host with no database.

Configured by `FORGE_URL`, `FORGE_PROJECT_ID` and `FORGE_SLOW_MS` (default
2000). With the first two missing the reporter no-ops, so a dev machine with
no Forge running still boots.

### What is sent, and what must not be

A crash payload can carry a customer's data, and that data belongs to the
owner of the application, not to the platform that generated it. Two rules
hold, and both are structural — properties of what the reporter can reach,
not filters that inspect content and decide:

1. **Values never leave.** A report carries the *names* of what was involved:
   the route pattern, the control's label, the workflow, the step, and the
   **keys** of the payload a control sent. `payload_keys` comes from
   `Object.keys` at the call site; the object itself never enters this module.
2. **The route is a pattern, not a URL.** `routePattern` matches the browser's
   path against the routes this app declares (`incident-map.ts`, written by
   the projection from the same dispatch contract the build-time dry run
   reads) and sends `/cases/[id]`, never `/cases/8f2a…`. A path matching
   nothing declared is not sent. The query string is never read.

The exception message is the one thing that cannot be made structural — a
database driver writes the offending value into its own text. It is sent,
because a crash without it is unactionable, and that is why the report lands
in the owner's own project directory and nowhere else.

**If you add a catch site, pass locators, never content.** There is no
`request_body` and no `user_context`; the ingest endpoint rejects any field it
does not declare.

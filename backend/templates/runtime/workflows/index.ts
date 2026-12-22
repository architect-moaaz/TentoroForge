/**
 * Workflow runtime — public API for generated apps.
 *
 * Usage in a Next.js API route:
 * ```ts
 * import { triggerWorkflow, registerDefaultActions } from "@/lib/workflows";
 *
 * registerDefaultActions(); // run once at boot
 *
 * export async function POST(req: Request) {
 *   const body = await req.json();
 *   const result = await triggerWorkflow("SurveyCreated", { surveyId: body.id });
 *   return Response.json(result);
 * }
 * ```
 */

import { promises as fs } from "fs";
import { missingRequiredInputs } from "./required-inputs";
import { fillSelfInputs, hydrateRecordInputs } from "./record-inputs";
import { queryResult } from "./query-result";
import crypto from "node:crypto";
import path from "path";
// The app's data layer — used by the default db_* action handlers so workflows
// actually read/write the database. Every generated app emits these.
import { db } from "@/db";
import * as schema from "@/db/schema";
import { getTableName, is, Table, eq, ne, gt, gte, lt, lte, inArray, notInArray, and, sql } from "drizzle-orm";
// Self-heal integration — every catch site below reports the failure to
// Forge so Smith can pick it up and edit the offending file directly.
// Fire-and-forget: a report failure never crashes the caller.
import { reportFromError } from "@/lib/error_reporter";
// FK-role authority — auto-fill an ACTOR FK from the acting user, never a `domain`
// FK (target != users). Absent-table (registry-less app) → legacy name fallback.
import { FK_ROLES, fkRole, isDomainFk } from "../fk-roles";
import {
  executeWorkflow,
  registerActionHandler,
  getActionHandler,
} from "./engine";
import { registerAIActions } from "./ai";
import { registerOcrActions } from "./ocr";
// A workflow write fills embedding columns exactly as a form write does.
import { embedWrittenRow } from "../embeddings";
// emit_event node factory — pure module; the durable bus (events/bus.ts)
// is injected lazily below so loading the workflow runtime never drags in
// the event tables on apps that predate them.
import { makeEmitEventHandler } from "../events/emit-node";
import { EVENT_CHAIN_VAR, eventChainAfter, recordEventSlug, recordEventType } from "../events/triggers";
import { evaluateExpression } from "../feel-lite";
// The application's say over the messages its processes send (`src/lib/app-hooks/messages.ts`).
import { askTuneMessage, messageStepOf, TURNED_OFF_NOTICE, wordsOf } from "./message-tuning";
// The application's say over how its email looks (`src/lib/app-hooks/email.ts`).
import { askLayoutEmail, designFor, layoutDesigned, plainHtml, type EmailKind } from "./email-layout";
import { sendThroughGraph } from "./msgraph-mail";
import { runConnectorAction, type ConnectorSpec } from "./connector-action";
import type {
  WorkflowDefinition,
  WorkflowExecutionResult,
  WorkflowExecutionContext,
  ActionHandler,
  NodeConfig,
} from "./types";

export {
  executeWorkflow,
  registerActionHandler,
  getActionHandler,
} from "./engine";

export type {
  WorkflowDefinition,
  WorkflowNode,
  WorkflowEdge,
  WorkflowExecutionContext,
  WorkflowExecutionResult,
  ExecutionLogEntry,
  NodeConfig,
  ActionHandler,
  TriggerType,
  ActionType,
  NodeType,
} from "./types";

/**
 * Workflow definition cache — loads JSONs from /workflows/ directory once.
 */
const workflowCache: Map<string, WorkflowDefinition> = new Map();
let workflowsLoaded = false;

/**
 * Load all workflow definitions from the project's /workflows/ directory.
 * Caches in memory after first load.
 */
export async function loadWorkflows(
  workflowsDir?: string,
): Promise<Map<string, WorkflowDefinition>> {
  if (workflowsLoaded) return workflowCache;

  // WHERE THE PROJECTION ACTUALLY WRITES. This read `<cwd>/workflows`, which
  // nothing creates: `project_workflow_definitions` writes
  // `src/lib/workflows/definitions/*.json`. So `readdir` threw, the catch
  // below marked loading complete, and the cache stayed empty — every
  // `triggerWorkflow` answered "Workflow not found" for every workflow, by
  // every key. A generated app could not run a single workflow, and the only
  // symptom was a form that did nothing.
  const dir =
    workflowsDir || path.join(process.cwd(), "src/lib/workflows/definitions");

  let files: string[] = [];
  try {
    files = await fs.readdir(dir);
  } catch {
    // No workflows directory — that's fine, no workflows defined.
    workflowsLoaded = true;
    return workflowCache;
  }
  // Per-file try/catch: a single malformed workflow JSON used to throw
  // out of the readdir loop and mark loading complete — so every later
  // triggerWorkflow lookup returned "Workflow not found" for perfectly
  // valid siblings. Isolate each file. See workflow-audit gap #9.
  for (const file of files) {
    if (!file.endsWith(".json")) continue;
    try {
      const content = await fs.readFile(path.join(dir, file), "utf-8");
      const definition = JSON.parse(content) as WorkflowDefinition;
      // Three keys, because three things legitimately name this workflow and
      // each is what some caller already has:
      //
      //   definition.id     the slug this file is named after
      //   definition.name   the human name
      //   blueprintId       FLOW-001 — what the Blueprint calls it, and what a
      //                     composed page binds into Button.workflow
      //
      // The last one was written into every definition and indexed by none, so
      // a page bound to FLOW-001 answered "Workflow not found: FLOW-001" and a
      // form that looked entirely correct did nothing when submitted.
      //
      // The Blueprint id is the identity worth binding: the slug is derived
      // from the name, so a rename silently rewrites it and every stored
      // binding that used it. FLOW-001 does not move.
      workflowCache.set(definition.id, definition);
      workflowCache.set(definition.name, definition);
      if (definition.blueprintId) {
        workflowCache.set(definition.blueprintId, definition);
      }
    } catch (err) {
      console.warn(`[workflow] failed to load ${file}:`, err);
    }
  }
  workflowsLoaded = true;

  return workflowCache;
}

/** Whether a table is the account entity's — the table each login's own row
 * lives in. Loaded when first needed: an app with no account entity has a
 * `null` there and no record input is ever the signed-in person. */
async function accountTableMatcher(): Promise<(table: string) => boolean> {
  let accountTable: unknown = null;
  try {
    accountTable = (await import("@/lib/account-table")).accountTable;
  } catch {
    accountTable = null;
  }
  return (table: string) => !!accountTable && _resolveTable(table) === accountTable;
}

/**
 * Trigger a workflow by ID or name.
 *
 * @param workflowIdOrName Workflow ID (e.g., "3a5997fb") or name (e.g., "SurveyCreated")
 * @param input Trigger payload (passed as ctx.input and ctx.variables)
 * @param user Optional user context for permission-aware actions
 */
export async function triggerWorkflow(
  workflowIdOrName: string,
  input: Record<string, unknown> = {},
  user?: WorkflowExecutionContext["user"],
): Promise<WorkflowExecutionResult> {
  await loadWorkflows();

  const workflow = workflowCache.get(workflowIdOrName);
  if (!workflow) {
    return {
      workflowId: workflowIdOrName,
      workflowName: workflowIdOrName,
      startedAt: new Date().toISOString(),
      completedAt: new Date().toISOString(),
      status: "failed",
      log: [],
      output: {},
      error: `Workflow not found: ${workflowIdOrName}`,
    };
  }

  // NOTHING RUNS WITHOUT WHAT IT NEEDS. A required input that arrives empty
  // used to flow into the first `db_update` as `null` and overwrite the
  // column it was meant to fill — the run said "completed" and the person
  // was told their document was submitted (0l133sp2). Refused here, the
  // caller gets 422 and the form says which box is empty.
  input = fillSelfInputs(workflow, input as Record<string, unknown>, user as any,
                         await accountTableMatcher());
  const missing = missingRequiredInputs(workflow, input as Record<string, unknown>);
  if (missing.length) {
    const now = new Date().toISOString();
    return {
      workflowId: workflow.id,
      workflowName: workflow.name,
      startedAt: now,
      completedAt: now,
      status: "failed",
      refused: true,
      log: [],
      output: {},
      // In words the person reads in a toast: "Fill in what changed, reason first"
      // — it read "Draft Legal Text Version needs whatChanged" (DITANS r21).
      error: `Fill in ${missing.map((m) => m.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[_-]+/g, " ").toLowerCase()).join(", ")} first — nothing was changed.`,
    };
  }

  // THE RECORD BEHIND THE ID. A control sends `{ member: "<uuid>" }`; the
  // steps read `member.kycStatus`. Loaded here, once, before anything runs.
  const hydrated = await hydrateRecordInputs(workflow, input as Record<string, unknown>, loadRecordRow);

  const result = await executeWorkflow(workflow, hydrated, user);
  await persistPendingTask(result, workflowIdOrName, input, user);
  return result;
}

/**
 * Persist a task row when a workflow pauses at an approval/user_task node.
 *
 * Any entry point that starts a workflow (the /execute route, an event-registry
 * data event, a manual trigger) funnels through here so a pending task always
 * exists for the assignee to resolve — previously only the /execute route
 * persisted, so event-started workflows paused with no task to act on.
 * Best-effort: the workflow_tasks table may not exist yet — never throw.
 */
// Dynamic assignment. Menu of strategies (Slice E T3):
//  • static             → task.assignee wins
//  • role               → any user with that role (runtime falls back to role)
//  • round_robin        → rotate by count of prior tasks in the pool
//  • load_balanced      → pool member with fewest open (pending) tasks
//  • creator            → the user who kicked off the workflow
//  • entity_field       → a FK column on the entity row (e.g. Candidate.assignedRecruiterId)
//  • reporting_manager  → one level up the org chart (users.manager_id)
//  • department_head    → the user with role=X in the same department as the entity
//  • group              → members of a named group (user_groups.group_name → round-robin)
// The Python side (services.task_assignment_strategies) mirrors this
// menu exactly — the planner, guards, and this runtime must all
// recognize the same strategy names.
async function _resolveAssignee(
  task: any,
  input: Record<string, unknown> = {},
  user?: { id?: string; role?: string; email?: string } | undefined,
): Promise<{ assignee: any; role: any }> {
  const strategy = task.assignmentStrategy;
  const role = task.assigneeRole || null;
  const fallback = { assignee: task.assignee || role || "admin", role };
  if (!strategy) return fallback;

  const entity = (input.entity as Record<string, unknown> | undefined) ?? {};
  const anchorUserId =
    (input.startedBy as string | undefined) ??
    user?.id ??
    (task.startedBy as string | undefined);

  // ─── creator ────────────────────────────────────────────────────────
  if (strategy === "creator") {
    return anchorUserId
      ? { assignee: String(anchorUserId), role }
      : fallback;
  }

  // ─── entity_field ───────────────────────────────────────────────────
  if (strategy === "entity_field") {
    const field = task.assignmentField as string | undefined;
    if (field) {
      const raw =
        (entity as any)[field] ??
        (input as any)[field] ??
        (input as any)[`${field}Id`];
      if (raw !== undefined && raw !== null && String(raw) !== "") {
        return { assignee: String(raw), role };
      }
    }
    return fallback;
  }

  // ─── reporting_manager ─────────────────────────────────────────────
  if (strategy === "reporting_manager") {
    if (!anchorUserId) return fallback;
    try {
      const res: any = await db.execute(sql`
        SELECT manager_id AS id FROM users WHERE id = ${String(anchorUserId)}
      `);
      const managerId = ((res?.rows ?? res) as any[])?.[0]?.id;
      if (managerId) return { assignee: String(managerId), role };
    } catch { /* users.manager_id may not exist — fall through */ }
    return fallback;
  }

  // ─── department_head ───────────────────────────────────────────────
  if (strategy === "department_head") {
    const dept = (entity as any).departmentId ?? (input as any).departmentId;
    if (!role || !dept) return fallback;
    try {
      const res: any = await db.execute(sql`
        SELECT id FROM users WHERE role = ${String(role)}
          AND department_id = ${String(dept)} LIMIT 1
      `);
      const uid = ((res?.rows ?? res) as any[])?.[0]?.id;
      if (uid) return { assignee: String(uid), role };
    } catch { /* users.department_id may not exist */ }
    return fallback;
  }

  // ─── group (round-robin across group members) ──────────────────────
  if (strategy === "group") {
    const groupName = task.assigneeGroup as string | undefined;
    if (!groupName) return fallback;
    try {
      const res: any = await db.execute(sql`
        SELECT user_id AS id FROM user_groups WHERE group_name = ${groupName}
      `);
      const members = ((res?.rows ?? res) as any[]).map((r) => String(r.id));
      if (members.length) {
        // Rotate by prior task count so no one member is drained first.
        const counts: any = await db.execute(sql`
          SELECT COUNT(*)::int AS c FROM workflow_tasks
          WHERE assignee_id = ANY(${members})
        `);
        const total = Number(((counts?.rows ?? counts) as any[])?.[0]?.c ?? 0);
        return { assignee: members[total % members.length], role };
      }
    } catch { /* user_groups table may not exist */ }
    return fallback;
  }

  // ─── round_robin / load_balanced (pool-based) ──────────────────────
  if (strategy !== "round_robin" && strategy !== "load_balanced") return fallback;

  let candidates: string[] = Array.isArray(task.assigneePool) ? task.assigneePool.map(String) : [];
  try {
    if (!candidates.length && role) {
      const res: any = await db.execute(sql`SELECT id FROM users WHERE role = ${role}`);
      candidates = ((res?.rows ?? res) as any[]).map((r) => String(r.id));
    }
  } catch { /* users table may not have a role column — fall through */ }
  if (!candidates.length) return fallback;

  try {
    if (strategy === "load_balanced") {
      const res: any = await db.execute(sql`
        SELECT assignee_id, COUNT(*)::int AS c FROM workflow_tasks
        WHERE status = 'pending' AND assignee_id = ANY(${candidates}) GROUP BY assignee_id`);
      const counts = new Map<string, number>(candidates.map((c) => [c, 0]));
      for (const r of (res?.rows ?? res) as any[]) counts.set(String(r.assignee_id), Number(r.c));
      let best = candidates[0], min = Infinity;
      for (const c of candidates) { const n = counts.get(c) ?? 0; if (n < min) { min = n; best = c; } }
      return { assignee: best, role };
    }
    const res: any = await db.execute(sql`
      SELECT COUNT(*)::int AS c FROM workflow_tasks WHERE assignee_id = ANY(${candidates})`);
    const total = Number(((res?.rows ?? res) as any[])?.[0]?.c ?? 0);
    return { assignee: candidates[total % candidates.length], role };
  } catch {
    return { assignee: candidates[0], role };
  }
}

export async function persistPendingTask(
  result: WorkflowExecutionResult,
  workflowId: string,
  input: Record<string, unknown> = {},
  user?: WorkflowExecutionContext["user"],
): Promise<void> {
  if (result.status !== "paused" || !(result as any).pendingTask) return;
  const task = (result as any).pendingTask;
  const { assignee: _assignee, role: _role } = await _resolveAssignee(task, input, user);
  // THE RUN KEEPS ITS ACTOR ACROSS THE PAUSE. A resumed run used to start
  // with nobody acting — `$user.id` empty, owner columns unfilled, scoped
  // reads returning nothing — because the pause stored the variables and
  // not who was running. `__user` rides in the process variables and the
  // bus hands it back to `triggerWorkflow` on resume.
  const entityId =
    (input.entityId as string) ??
    ((input.entity as any)?.id as string) ??
    (input.id as string) ??
    "";
  const entityType = (input.entityType as string) ?? "";

  // Escalation policy: prefer the pendingTask's carry-through, fall
  // back to the same key on the raw output. Empty policy means no
  // escalation node fired upstream — leave escalate_to null and let
  // due_at come from `task.dueIn` (SLA minutes on the task node
  // itself).
  const escalation =
    (task.escalationPolicy as { slaHours?: number; escalateTo?: string } | undefined) ??
    (result.output as any)?.__escalationPolicy;
  const slaHours = escalation?.slaHours;
  const escalateTo = escalation?.escalateTo || null;
  // Compute due_at: escalation SLA (hours) wins; else the task's own
  // dueIn (minutes) — matches the pre-existing behavior.
  const dueAt =
    slaHours && slaHours > 0
      ? new Date(Date.now() + slaHours * 3600_000).toISOString()
      : task.dueIn
        ? new Date(Date.now() + task.dueIn * 60_000).toISOString()
        : null;

  try {
    await db.execute(sql`
      INSERT INTO workflow_tasks (
        id, workflow_id, workflow_instance_id, node_id, node_label,
        task_type, status, assignee_id, assignee_role, assignee_group_id,
        entity_type, entity_id, form_data, form_binding, process_variables,
        due_at, escalate_to, created_at
      ) VALUES (
        gen_random_uuid(),
        ${workflowId},
        gen_random_uuid(),
        ${task.nodeId || ""},
        ${task.nodeLabel || ""},
        ${task.taskType || "user_task"},
        'pending',
        ${_assignee || null},
        ${_role || null},
        ${null},
        ${entityType},
        ${entityId},
        ${JSON.stringify(result.output || {})},
        ${JSON.stringify(task.formBinding || {})},
        ${JSON.stringify({ ...(result.output || {}), ...(user ? { __user: user } : {}) })},
        ${dueAt},
        ${escalateTo},
        NOW()
      )
    `);
  } catch (err) {
    console.warn("[workflow] Could not persist task:", err);
  }
}

/**
 * Trigger workflows by event name (api_event triggers).
 * Looks up all workflows whose trigger.event matches and runs them.
 */
export async function triggerWorkflowEvent(
  eventName: string,
  input: Record<string, unknown> = {},
  user?: WorkflowExecutionContext["user"],
): Promise<WorkflowExecutionResult[]> {
  await loadWorkflows();

  const matching: WorkflowDefinition[] = [];
  const seen = new Set<string>();

  for (const workflow of workflowCache.values()) {
    if (seen.has(workflow.id)) continue;
    seen.add(workflow.id);

    const trigger = workflow.definition.trigger;
    if (
      trigger.type === "api_event" &&
      (trigger.event === eventName || workflow.name === eventName)
    ) {
      matching.push(workflow);
    }
  }

  return Promise.all(
    matching.map(async (w) => {
      const result = await executeWorkflow(w, input, user);
      await persistPendingTask(result, w.id, input, user);
      return result;
    }),
  );
}

/**
 * List all loaded workflow definitions (for debugging / UI).
 */
export async function listWorkflows(): Promise<WorkflowDefinition[]> {
  await loadWorkflows();
  // Dedupe by ID since we cache by both ID and name
  const seen = new Set<string>();
  const unique: WorkflowDefinition[] = [];
  for (const w of workflowCache.values()) {
    if (!seen.has(w.id)) {
      seen.add(w.id);
      unique.push(w);
    }
  }
  return unique;
}

// ---------------------------------------------------------------------------
// Default action handlers — generated apps can override these
// ---------------------------------------------------------------------------

/**
 * Register default no-op handlers so workflows don't crash if no handlers
 * are registered. Generated apps should call registerDefaultActions() then
 * override with real implementations (db_query → drizzle, send_email → SMTP, etc.)
 */
// --- db action helpers -----------------------------------------------------
// Resolve a Drizzle table object by its SQL table name (config.table), since
// the schema export name (camelCase) may differ from the table name (snake).
// Canonicalise a table name so snake_case, camelCase and kebab-case variants of
// the same name all match: "knowledge_articles" == "knowledgeArticles" ==
// "knowledge-articles". Generators don't all agree on casing (the schema uses a
// camelCase pgTable name, the workflow generator emits snake_case), and
// single-word tables ("tickets") hid the split — multi-word entities expose it.
function _canonTable(s: string): string {
  return s.toLowerCase().replace(/[_-]/g, "");
}

/** One row of `table` by id, for `hydrateRecordInputs`. */
export async function loadRecordRow(table: string, id: string): Promise<Record<string, unknown> | null> {
  const resolved = _resolveTable(table);
  if (!resolved) return null;
  const idColumn = (resolved as any).id;
  if (!idColumn) return null;
  const rows = await (db as any).select().from(resolved).where(eq(idColumn, id)).limit(1);
  const row = (rows?.[0] as Record<string, unknown>) ?? null;
  return row ? await openSealed(row) : null;
}

/**
 * A PROCESS READS WHAT WAS SEALED. A sensitive field is kept as ciphertext
 * (`<field>_encrypted`) with its plain column empty, so a process reading the
 * row saw nothing there: "the signatory's name is set" was false for every
 * organisation that had named one, and no DITANS employer could ever submit
 * for verification (QA DIT-004, 2026-11-05). The process runs on the server,
 * as the application; it reads the value, as it must to check it or to write
 * to the person. A screen still reads masks through the data engine.
 */
export async function openSealed<T extends Record<string, unknown>>(row: T): Promise<T> {
  const out: Record<string, unknown> = { ...row };
  for (const [key, blob] of Object.entries(row)) {
    if (!key.endsWith("_encrypted") || typeof blob !== "string" || !blob) continue;
    const plain = key.slice(0, -"_encrypted".length);
    if (out[plain] !== null && out[plain] !== undefined && out[plain] !== "") continue;
    try {
      const { decryptSensitive } = await import("../sensitive-crypto");
      out[plain] = await decryptSensitive(blob);
    } catch {
      // A value that cannot be opened (key rotated) reads as present but unknown.
      out[plain] = (row as Record<string, unknown>)[`${plain}_mask`] ?? "••••";
    }
  }
  return out as T;
}


export function _resolveTable(name?: unknown): any {
  if (typeof name !== "string") return undefined;
  const tables = Object.values(schema as Record<string, unknown>).filter(
    (v) => is(v as any, Table),
  );
  // Exact match first (fast path, and unambiguous).
  for (const v of tables) {
    if (getTableName(v as any) === name) return v;
  }
  // Tolerant match: ignore case + separators so snake/camel/kebab variants of
  // the same table resolve instead of throwing "unknown table".
  const target = _canonTable(name);
  for (const v of tables) {
    if (_canonTable(getTableName(v as any)) === target) return v;
  }
  return undefined;
}

// Walk a dotted + bracket-indexed path against a root object. Handles:
//   "a.b"         → root.a.b
//   "a.b[0].c"    → root.a.b[0].c
//   "arr[2]"      → root.arr[2]
//   "arr[0][1]"   → root.arr[0][1]
// Returns undefined on any missing / null segment (never throws). Whitespace
// inside indices is not permitted (a real binding never has it) so we don't
// tolerate it — the regex catches malformed refs by falling out.
/**
 * A workflow declares a RECORD input — `record` — and reads `{{record.id}}`;
 * the controls that run it hand over the record AS ITS ID. A Table row action
 * dispatches `{ id }` (the row's id under `id`), and a Button's `args` pass
 * `{ record: "<uuid>" }` (the id under the input's own name). Neither is an
 * object with an `.id`, so the walk found nothing, the WHERE was empty, and
 * every Delete/Update refused with "trigger form is missing an input" — on a
 * workflow that was bound correctly. `<name>.id` therefore resolves to the
 * bare id supplied under `<name>`, else to the `id` the row dispatch sends.
 * Only `.id`: a record's other fields were never supplied and stay unresolved.
 */
function _recordIdFallback(path: string, vars: Record<string, unknown>): unknown {
  const m = path.match(/^([A-Za-z_]\w*)\.id$/);
  if (!m) return undefined;
  const own = vars[m[1]];
  if (typeof own === "string" || typeof own === "number") return own;
  if (own == null && (typeof vars.id === "string" || typeof vars.id === "number")) return vars.id;
  return undefined;
}

// `{{find_tool.ownerId}}` over a lookup step: a db_query's output is
// `{rows, count}`, so the field is on its first row. Step authors write the
// short form (Tool Share: `{{fetch_tool_owner.ownerId}}`) and it resolved to
// nothing, so the notification went to nobody.
function _firstRowFallback(path: string, vars: Record<string, unknown>): unknown {
  const m = path.match(/^([A-Za-z_]\w*)\.(.+)$/);
  if (!m) return undefined;
  const base = vars[m[1]] as { rows?: unknown } | undefined;
  if (!base || !Array.isArray(base.rows) || base.rows.length === 0) return undefined;
  return _walkPath(base.rows[0], m[2]);
}

/** `a ?? "b" ?? c` whose every side is a name or a literal — what
 *  `_firstPresent` reads side by side. Anything else around a `??` is a
 *  formula: `{{(find_msg.version ?? 1) + 1}}` was split into the "sides"
 *  `(find_msg.version ` and ` 1) + 1`, neither of which names anything, so a
 *  version counter was written as NULL (DITANS FLOW-652, r25, 2026-12-10). */
export function _isFallbackChain(inner: string): boolean {
  return inner.split("??").every((raw) => {
    const part = raw.trim();
    return /^"[^"]*"$|^'[^']*'$/.test(part) || /^-?\d+(\.\d+)?$/.test(part) || /^[\w$.[\]-]+$/.test(part);
  });
}

/** The first side of `a ?? "b" ?? c` that holds something — a path walked in
 *  the workflow's variables, or a literal ("text", 'text', a number, true,
 *  false). Empty text and null count as nothing, as a missing value does. */
export function _firstPresent(inner: string, ctx: WorkflowExecutionContext): unknown {
  // NOTHING HELD, BUT SOMETHING WAS EMPTY TEXT: the answer is that empty text,
  // and the column decides what it becomes (_coerceValue: null where null may
  // go, "" in a required text column). Null here refused DITANS's second
  // "Save draft" — `{{description ?? job.description}}` over a job saved with
  // an empty description (QA DIT-007, 2026-11-06).
  let emptyText = false;
  for (const raw of inner.split("??")) {
    const part = raw.trim();
    let v: unknown;
    const quoted = part.match(/^"(.*)"$|^'(.*)'$/s);
    // A WRITTEN FALLBACK IS THE VALUE, EVEN EMPTY: `{{description ?? ""}}`
    // gave null, and a required text column refused DITANS's "Save Job Draft"
    // for every draft saved without a description (2026-10-31; 84 such
    // fallbacks in that app).
    if (quoted) return quoted[1] ?? quoted[2] ?? "";
    else if (/^-?\d+(\.\d+)?$/.test(part)) v = Number(part);
    else if (part === "true" || part === "false") v = part === "true";
    else if (/^[\w.[\]]+$/.test(part)) {
      v = ctx.variables[part];
      if (v === undefined && (part.includes(".") || part.includes("["))) {
        v = _walkPath(ctx.variables, part);
        if (v === undefined) v = _firstRowFallback(part, ctx.variables) ?? _recordIdFallback(part, ctx.variables);
      }
    }
    if (v === "") emptyText = true;
    else if (v !== undefined && v !== null) return v;
  }
  return emptyText ? "" : null;
}

function _walkPath(root: unknown, path: string): unknown {
  if (root == null) return undefined;
  // Split "a.b[0].c" into ["a", "b", 0, "c"]. `\d+` inside `[]` becomes a
  // numeric index; anything else terminates the walk (defensive against
  // pathological input that slipped past the regex above).
  const parts: (string | number)[] = [];
  const re = /([A-Za-z_][\w]*)|\[(\d+)\]/g;
  let m: RegExpExecArray | null;
  let consumed = 0;
  while ((m = re.exec(path)) !== null) {
    // Ensure the regex matched contiguously — the input between tokens can
    // only be a single "." separator. Anything else (like whitespace, a
    // stray character) means the path is malformed.
    if (m.index !== consumed && !(m.index === consumed + 1 && path[consumed] === ".")) {
      return undefined;
    }
    if (m[1] !== undefined) parts.push(m[1]);
    else if (m[2] !== undefined) parts.push(Number(m[2]));
    consumed = m.index + m[0].length;
  }
  if (consumed !== path.length) return undefined;
  let cur: any = root;
  for (const seg of parts) {
    if (cur == null) return undefined;
    // AN ID IS ITS OWN ID. A form's foreign-key field carries the related
    // row's id as a string (`property: "7d85…"`), and the Blueprint reads it
    // as the row (`{{property.id}}`). Walking `.id` into a string gave
    // undefined, and the case's property_id was inserted as null.
    if (seg === "id" && (typeof cur === "string" || typeof cur === "number")) return cur;
    cur = cur[seg as any];
  }
  return cur;
}

/** The visitor's guest token for this run, when they are signed out. */
export function guestOf(ctx: WorkflowExecutionContext): string | null {
  const g = (ctx as any)?.guest ?? ctx.variables?.__guest;
  return typeof g === "string" && g ? g : null;
}

/** A guest's row carries their token, as the data engine stamps it on its own
 *  creates: a workflow's insert writes directly, so it is stamped here. Only
 *  for a table whose ownership rule names a `guestColumn`, only when nobody is
 *  signed in. */
async function stampGuest(tableName: string, values: Record<string, unknown>,
                          ctx: WorkflowExecutionContext): Promise<void> {
  const guest = guestOf(ctx);
  if (!guest || (ctx as any)?.user?.id) return;
  let rulesFor: ((e: string) => Array<{ guestColumn?: string }>) | undefined;
  try {
    rulesFor = (await import("../ownership-rules")).ownershipRulesFor;
  } catch {
    return;
  }
  for (const rule of rulesFor?.(tableName) ?? []) {
    if (rule.guestColumn) values[rule.guestColumn] = guest;
  }
}

// A config value is either a process-variable name, a special token, or a
// literal. `{{var}}` templates interpolate from the workflow variables.
/** Where a notification is emailed: the person's own login, or every active
 *  login in the role. The role is the login's (`role` or `accountType`). */
async function notificationAddresses(userId: string | null, role: string | null): Promise<string[]> {
  const users = (schema as any).users;
  if (!users || (!userId && !role)) return [];
  try {
    const roleColumn = "role" in users ? users.role : "accountType" in users ? users.accountType : null;
    const where = userId ? eq(users.id, userId) : roleColumn ? eq(roleColumn, role) : null;
    if (!where) return [];
    const rows: any[] = await (db as any).select().from(users).where(where).limit(50);
    return Array.from(new Set(rows.filter((u) => u?.email && u.isActive !== false).map((u) => String(u.email).trim().toLowerCase())));
  } catch {
    return [];
  }
}

export function _resolveRef(ref: unknown, ctx: WorkflowExecutionContext): unknown {
  if (typeof ref !== "string") return ref;
  // Canonical runtime sentinels — kept in sync with services/proof_auto_heal.py.
  // `$now` and `$today` are the forward names planner + auto-heal both use.
  // CURRENT_TIMESTAMP / NOW() are retained as backwards-compat aliases.
  if (ref === "$now" || ref === "CURRENT_TIMESTAMP" || ref === "NOW()") return new Date();
  // A fresh identifier for a required column nothing supplies — a case's
  // reference number before its row exists. The engine has no sequences.
  if (ref === "$uuid") return crypto.randomUUID();
  // TODAY IS A CALENDAR DATE, `YYYY-MM-DD` on the server's own calendar. It
  // was a Date at midnight, which a `date` column (Drizzle's string mode)
  // refuses outright — every process that filtered on today failed, e.g.
  // AquaTrack's "Find Today's Summary" (m1dck85j, 2026-10-12) — and which
  // reads as "Mon Oct 12 2026 00:00:00 GMT…" in any message it lands in. A
  // timestamp column still gets a Date from it (`_coerceValue`).
  if (ref === "$today") return _calendarDate(new Date());
  // THE PERSON IS THE RUN'S (`ctx.user`), or the one a paused run stored
  // (`__user`, written by the platform). Never `variables.user`: that is input
  // a caller sent, a form field named "user" among it (r19 review).
  if (ref === "$user.id") return (ctx as any)?.user?.id ?? ctx.variables?.__user?.id ?? null;
  // THE SIGNED-IN PERSON'S EMAIL: how a staff member's own membership row is
  // found. A login is not a membership; matched by id, DITANS's 66 staff
  // workflows found no member and refused every run (2026-10-30).
  if (ref === "$user.email") return (ctx as any)?.user?.email ?? ctx.variables?.__user?.email ?? null;
  // A signed-out visitor's guest token (the `forge-guest` cookie the execute
  // route hands over): what finds the cart a guest already started.
  if (ref === "$guest") return guestOf(ctx);
  if (ref === "true") return true;
  if (ref === "false") return false;
  // A DATE COUNTED FROM NOW: `$now + duration("P30D")`. Written as a value —
  // how a step says "thirty days from now" — it was stored as that text, and a
  // timestamp column refused it (`value.toISOString is not a function`; DITANS
  // "Build CV", 2026-10-31). An expression on `$now` / `$today` is evaluated.
  if (/^\s*\$(now|today)\s*[-+]/.test(ref)) {
    try {
      const v = evaluateExpression(ref, (ctx.variables ?? {}) as Record<string, unknown>);
      if (v !== null && v !== undefined) return v;
    } catch { /* left as written */ }
  }
  // A FRESH IDENTIFIER INSIDE A VALUE: `/cvs/$uuid.pdf` was stored with the
  // word `$uuid` in it. Each one is a new identifier.
  if (ref.includes("$uuid")) ref = ref.replace(/\$uuid\b/g, () => crypto.randomUUID());
  if (ref.includes("{{")) {
    // SOLE-TEMPLATE SHORT-CIRCUIT: when the string is a single `{{path}}`
    // with nothing else around it, return the RAW resolved value (object,
    // number, array, boolean) — not a stringified form. Critical for jsonb
    // column writes: without this, `values.extractedFields = "{{ai.data}}"`
    // becomes the string `"[object Object]"` and the DB gets garbage. The
    // interpolated branch below still runs when the template is embedded
    // in surrounding text ("Hello {{name}}") — that must coerce to string.
    const soleMatch = ref.match(/^\s*\{\{\s*([\w.[\]]+)\s*\}\}\s*$/);
    if (soleMatch) {
      const key = soleMatch[1];
      const v: unknown = ctx.variables[key];
      if (v !== undefined) return v;
      if (!key.includes(".") && !key.includes("[")) return "";
      const walked = _walkPath(ctx.variables, key);
      return walked !== undefined ? walked
        : _firstRowFallback(key, ctx.variables) ?? _recordIdFallback(key, ctx.variables);
    }
    // A VALUE, OR ELSE ANOTHER: `{{analyze_image.brand ?? "Unbranded"}}`.
    // A photo with no visible brand gave SnapIT's product a null brand and the
    // required column refused the row (2026-09-29). Each side is a path or a
    // literal ("text", a number, true/false); the first that is not empty wins.
    const soleOr = ref.match(/^\s*\{\{([^{}]*\?\?[^{}]*)\}\}\s*$/);
    if (soleOr) {
      // A `??` INSIDE A FORMULA is worked out as one: `{{(x ?? 1) + 1}}`.
      // One that does not parse is read side by side, as before.
      if (!_isFallbackChain(soleOr[1])) {
        try {
          const v = evaluateExpression(soleOr[1], (ctx.variables ?? {}) as Record<string, unknown>);
          return v === undefined ? null : v;
        } catch { /* read side by side */ }
      }
      return _firstPresent(soleOr[1], ctx);
    }
    // A FORMULA AS A VALUE: `{{severity = "Severe" or escalated}}`,
    // `{{if tier = "A" then "GM" else "Ops"}}`, `{{totalCents / 100}}`. Only a
    // path or `??` was worked out; any other template was kept as its own
    // text, and a db_insert/db_update then wrote that text or dropped it —
    // CARES (kkb5mzo3, 2026-11-10) moved every such value into a set_variable
    // step to get it evaluated. A sole template is a formula over the
    // variables; one that does not parse (`{{x|date:en}}`) is left as before,
    // and so is anything shaped like a name (`{{node-3.id}}`), never subtraction.
    const soleExpr = ref.match(/^\s*\{\{([^{}]*)\}\}\s*$/);
    if (soleExpr && !/^\s*[\w$.[\]-]+\s*$/.test(soleExpr[1])) {
      try {
        return evaluateExpression(soleExpr[1], (ctx.variables ?? {}) as Record<string, unknown>);
      } catch { /* not a formula: left as written */ }
    }
    // Accept dotted paths PLUS bracket-index segments: `search.result.data.web[0].url`.
    // Feel-lite (used elsewhere for expressions) refuses `[` in identifier
    // paths — but a workflow binding is a walk, not an expression, so route
    // it through the walker directly. Mirrors packages/renderer/src/runtime
    // BIND-FIX #211 which fixed the same class of failure in the UI layer.
    ref = ref.replace(/\{\{([^{}]*\?\?[^{}]*)\}\}/g, (_m, inner) => {
      if (!_isFallbackChain(inner as string)) {
        try {
          const f = evaluateExpression(inner as string, (ctx.variables ?? {}) as Record<string, unknown>);
          return f == null ? "" : String(f);
        } catch { /* read side by side */ }
      }
      const v = _firstPresent(inner as string, ctx);
      return v == null ? "" : String(v);
    });
    // A FORMULA INSIDE TEXT: `INC-{{string(count(found.rows) + 1)}}`, `sent to
    // {{count(rows.output)}} people`. Only a path was filled in, so the formula
    // stayed as its own text and the record or message carried it — DITANS's
    // incident code read "INC-{{string(year(now()))}}-…" (r21, 2026-12-09). Each
    // one is worked out as a sole template is; one that does not parse stays as
    // written, and a name (`{{node-3.id}}`) is read as a path below.
    ref = ref.replace(/\{\{([^{}]*)\}\}/g, (m, inner) => {
      if (/^\s*[\w$.[\]-]+\s*$/.test(inner as string)) return m;
      try {
        const v = evaluateExpression(inner as string, (ctx.variables ?? {}) as Record<string, unknown>);
        return v == null ? "" : String(v);
      } catch { return m; }
    });
    return ref.replace(/\{\{\s*([\w.[\]]+)\s*\}\}/g, (_m, k) => {
      const key = k as string;
      // Fast path: flat lookup, then bracket-free dot-walk (legacy behaviour
      // for producers already writing dotted keys as-is).
      let v: unknown = ctx.variables[key];
      if (v !== undefined) return v == null ? "" : String(v);
      if (!key.includes(".") && !key.includes("[")) return "";
      let walked = _walkPath(ctx.variables, key);
      if (walked === undefined) walked = _firstRowFallback(key, ctx.variables) ?? _recordIdFallback(key, ctx.variables);
      return walked == null ? "" : String(walked);
    });
  }
  if (Object.prototype.hasOwnProperty.call(ctx.variables, ref)) return ctx.variables[ref];
  return ref; // literal
}

/**
 * A numeric (money) column read by a step as a NUMBER. node-postgres returns numeric as text
 * ("100.00"), so a step that added a fee to a total joined them — `469 + "100.00"` read
 * "469100" and an order cost crores (Zomato, 2026-11-13). The column knows it is a number.
 */
function numericColumnsAsNumbers<T extends Record<string, unknown>>(table: unknown, row: T): T {
  const out: Record<string, unknown> = { ...row };
  for (const [key, value] of Object.entries(row)) {
    if (typeof value !== "string") continue;
    const col = (table as Record<string, unknown> | null)?.[key];
    const kind = col && typeof col === "object" ? String((col as { columnType?: unknown }).columnType ?? "") : "";
    if (!/PgNumeric|PgDecimal|PgMoney/.test(kind)) continue;
    const n = Number(value);
    if (Number.isFinite(n)) out[key] = n;
  }
  return out as T;
}

// Drizzle timestamp columns expect a Date, not a string. Coerce ISO
// date/datetime strings so db_insert/db_update don't blow up on
// `value.toISOString is not a function`.
const _ISO_DATE = /^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$/;
// Plausible epoch range: 2001-01-01 to 2100-01-01 in millis. Rules out small
// integers that happen to appear in user data (age, count, order-id) — those
// stay as-is so numeric columns still get numbers.
const _EPOCH_MIN_MS = 978307200000;
const _EPOCH_MAX_MS = 4102444800000;

/**
 * Does this Drizzle column actually hold a date/time?
 *
 * Reads `dataType` ("date") or `columnType` ("PgTimestamp", "PgDate", …).
 * Returns `undefined` when the column carries no type information at all,
 * which the caller treats as "unknown" rather than "not a date".
 */
function _isDateColumn(col: unknown): boolean | undefined {
  if (!col || typeof col !== "object") return undefined;
  const c = col as { dataType?: unknown; columnType?: unknown };
  if (typeof c.dataType === "string") return c.dataType === "date";
  if (typeof c.columnType === "string") return /date|timestamp/i.test(c.columnType);
  return undefined;
}

/** A column Drizzle keeps as TEXT in JS although Postgres holds a date or a
 *  timestamp (`date()`'s default string mode, `timestamp({ mode: "string" })`):
 *  the driver takes a string for it and refuses a Date. */
function _stringDateColumn(col: unknown): "date" | "timestamp" | null {
  if (!col || typeof col !== "object") return null;
  const c = col as { dataType?: unknown; columnType?: unknown };
  if (c.dataType !== "string" || typeof c.columnType !== "string") return null;
  if (/^PgDateString$/i.test(c.columnType)) return "date";
  if (/^PgTimestampString$/i.test(c.columnType)) return "timestamp";
  return null;
}

/** `YYYY-MM-DD` on the server's calendar. */
export function _calendarDate(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function _isIntColumn(col: unknown): boolean {
  if (!col || typeof col !== "object") return false;
  const c = col as { dataType?: unknown; columnType?: unknown };
  if (typeof c.columnType === "string") return /^Pg(Integer|BigInt|Small|Serial|BigSerial)/i.test(c.columnType);
  if (typeof c.dataType === "string") return c.dataType === "number";
  return false;
}

function _coerceValue(v: unknown, col?: unknown): unknown {
  // An empty form field arrives as "" — Postgres rejects that for non-text
  // columns ("invalid input syntax for type integer/uuid: \"\""). Treat a blank
  // optional field as NULL.
  // …EXCEPT WHERE NULL CANNOT GO: a required text column takes the empty text
  // it was given (`{{description ?? ""}}` on a draft job, DITANS 2026-10-31);
  // null there was a certain failure.
  if (v === "") {
    const c = col as { notNull?: unknown; columnType?: unknown } | undefined;
    return c?.notNull && /^Pg(Text|Varchar|Char)$/.test(String(c?.columnType ?? "")) ? "" : null;
  }
  // Float → int coercion for integer columns. Firecrawl / AI extractors
  // routinely return prices as `479.99` even when the column is INTEGER
  // (whole-dollars convention on retail apps). Postgres rejects with
  // `invalid input syntax for type integer: "479.99"` and takes down the
  // whole workflow. Rounding is safe here because the column author
  // chose INT and wanted the fractional part discarded. Never coerce when
  // the column type is unknown — a text column that happens to hold "1.5"
  // stays "1.5", not "2".
  if (typeof v === "number" && !Number.isInteger(v) && _isIntColumn(col)) {
    return Math.round(v);
  }
  // Same coercion for numeric strings ("479.99") heading into int columns.
  if (typeof v === "string" && /^-?\d+\.\d+$/.test(v) && _isIntColumn(col)) {
    const n = Number(v);
    if (!isNaN(n)) return Math.round(n);
  }
  // A DATE HEADING FOR A COLUMN KEPT AS TEXT is written as text: the driver
  // refuses a Date there ("The \"string\" argument must be of type string").
  const asText = _stringDateColumn(col);
  if (asText) {
    const d = v instanceof Date ? v
      : typeof v === "number" && v >= _EPOCH_MIN_MS && v <= _EPOCH_MAX_MS ? new Date(v) : null;
    if (d && !isNaN(d.getTime())) return asText === "date" ? _calendarDate(d) : d.toISOString();
    if (typeof v === "string" && asText === "date" && /^\d{4}-\d{2}-\d{2}T/.test(v)) return v.slice(0, 10);
    return v;
  }
  // Already a Date — pass through.
  if (v instanceof Date) return v;
  // ISO date string → Date (existing DL-1 behaviour).
  if (typeof v === "string" && _ISO_DATE.test(v)) {
    // Only coerce when the column actually holds a date.
    //
    // This used to convert ANY ISO-shaped string wherever it was going.
    // Real text values collide with that shape constantly — invoice
    // numbers, SKUs, contract references, version tags, and any field a
    // user happens to fill with "2026-01-01". Sent to a text column the
    // Date is stringified by the driver in the server's locale/timezone,
    // so "2026-01-01" lands as "Thu Jan 01 2026 00:00:00 GMT+0530", or
    // shifts to the previous day in UTC. The write SUCCEEDS, so nothing
    // ever reported it.
    //
    // `undefined` means the column carries no type metadata (an older
    // generated app, or a value not bound to a column at all). Coerce in
    // that case, preserving the original behaviour — the reason this
    // function exists is that a Drizzle timestamp column rejects a
    // string outright, and that hard failure is worse than the silent
    // rewrite we are fixing.
    if (_isDateColumn(col) !== false) {
      const d = new Date(v);
      if (!isNaN(d.getTime())) return d;
    }
  }
  // Epoch-millis number in plausible range → Date. Guards against drizzle
  // calling `.toISOString()` on a numeric timestamp (which crashes the whole
  // insert). Small integers (age, count) stay as numbers.
  if (typeof v === "number" && v >= _EPOCH_MIN_MS && v <= _EPOCH_MAX_MS) {
    const d = new Date(v);
    if (!isNaN(d.getTime())) return d;
  }
  return v;
}

function _resolveMap(map: unknown, ctx: WorkflowExecutionContext): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (map && typeof map === "object") {
    for (const [field, ref] of Object.entries(map as Record<string, unknown>)) {
      out[field] = _coerceValue(_resolveRef(ref, ctx));
    }
  }
  return out;
}

// Like _resolveMap but for INSERT/UPDATE values: a `field -> processVar` mapping
// whose var the form didn't supply must be OMITTED, not inserted as the literal
// var-name string (which crashes typed columns, e.g. "landlordId" into a uuid).
const _BARE_IDENT = /^[A-Za-z_]\w*$/;

/**
 * A WORD THAT NAMES A RECORD IS STILL THE WORD — UNLESS THE COLUMN HOLDS AN ID.
 * A bare value is looked up as a variable (`{landlordId: "landlordId"}`), so a
 * where-value that happened to be the name of a record input became that
 * record: DITANS "Record Interview Outcome" has an input `interview`, and
 * `{kind: "interview"}` on its interview processes compared `kind` with the
 * interview row and found nothing (2026-12-09). A record can only stand for
 * its id, so it stands for the id in an id column and for nothing anywhere
 * else: there, the author wrote the word.
 */
export function _wordOrRecord(ref: unknown, value: unknown, col?: unknown, field?: string): unknown {
  if (typeof ref !== "string" || !_BARE_IDENT.test(ref)) return value;
  if (!value || typeof value !== "object" || value instanceof Date || Array.isArray(value)) return value;
  const type = String((col as { columnType?: unknown } | undefined)?.columnType ?? "");
  if (/PgUUID/i.test(type) || /(^id|Id|_id)$/.test(field ?? "")) return (value as { id?: unknown }).id ?? value;
  return ref;
}
const _VALUE_TOKENS = ["CURRENT_TIMESTAMP", "NOW()", "true", "false"];

/**
 * Is this bare identifier an UNRESOLVED VARIABLE REFERENCE, or a LITERAL?
 *
 * The untyped `values` map conflates the two — `{status: "Rejected"}` and
 * `{landlordId: "landlordId"}` are both bare identifiers absent from
 * ctx.variables. This used to be decided by the string's SHAPE: anything
 * matching /^\w+$/ was dropped. The cost was that a genuine one-word
 * literal — which is what almost every status write is — was silently
 * deleted from the INSERT while the run reported success, and the
 * behaviour was whitespace-dependent ("Not Started" wrote, "Rejected"
 * vanished), which made it near-impossible to diagnose from outside.
 *
 * The workflow's own `processVariables` declaration is the only real
 * authority for which names are variables, so consult that first. Real
 * generated workflows always declare them (the CRUD generator and the
 * step translator both emit the list).
 *
 * When a workflow declares nothing we genuinely cannot tell, so keep the
 * conservative behaviour: omit. Dropping a value is recoverable and
 * visible in the log; writing a variable NAME into a uuid/int column is
 * a hard Postgres error on every row.
 */
function _isUnresolvedRef(ref: string, ctx: WorkflowExecutionContext): boolean {
  if (!_BARE_IDENT.test(ref)) return false;
  if (Object.prototype.hasOwnProperty.call(ctx.variables, ref)) return false;
  if (_VALUE_TOKENS.includes(ref)) return false;

  const declared: Set<string> | undefined = (ctx as any).__declaredVars;
  if (declared && declared.size > 0) {
    // We have a declaration: it is a reference only if it names a
    // declared process variable. Anything else is a literal.
    return declared.has(ref);
  }
  // No declaration — treat as LITERAL. Real refs always use `{{name}}`
  // (which never reaches this function because _resolveRef handles them).
  // The prior "conservative" default of `true` silently DROPPED every
  // one-word literal — `{status: "processing"}` vanished from every INSERT
  // and downstream nodes saw NULL for the column. Preferring literal means
  // a mis-typed identifier writes a bad value that Postgres rejects loudly,
  // which is diagnosable — the silent NULL wasn't.
  return false;
}

/**
 * A JSON VALUE IS RESOLVED ALL THE WAY DOWN. A db_insert/db_update value that
 * is an object or a list went to the column as written: DITANS's photo step
 * (FLOW-144, 2026-12-01) stored `photoChecks: {faces: "{{check_photo.faceCount}}",
 * checkedAt: "$now"}` with the braces and the word `$now` in it, while the same
 * shape in an http_call body was filled in. Inside a JSON value a string that
 * holds a template or a `$` token is worked out; any other string is the
 * author's own text and stays as written (a nested "status": "draft" is not a
 * lookup of a variable named draft). A date becomes ISO text, as JSON keeps it.
 */
export function _resolveJson(v: unknown, ctx: WorkflowExecutionContext): unknown {
  if (typeof v === "string") {
    if (!v.includes("{{") && !v.includes("$")) return v;
    const r = _resolveRef(v, ctx);
    return r instanceof Date ? r.toISOString() : r;
  }
  if (Array.isArray(v)) return v.map((x) => _resolveJson(x, ctx));
  if (v && typeof v === "object" && !(v instanceof Date)) {
    const out: Record<string, unknown> = {};
    for (const [k, x] of Object.entries(v as Record<string, unknown>)) out[k] = _resolveJson(x, ctx);
    return out;
  }
  return v;
}

export function _resolveValueMap(
  map: unknown,
  ctx: WorkflowExecutionContext,
  table?: any,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (map && typeof map === "object") {
    for (const [field, ref] of Object.entries(map as Record<string, unknown>)) {
      if (typeof ref === "string" && _isUnresolvedRef(ref, ctx)) {
        // Omitting used to be completely silent, so a write that lost half
        // its columns looked identical to one that succeeded. Say so.
        console.warn(
          `[workflow] value for column "${field}" omitted — process variable ` +
          `"${ref}" was declared but never supplied by the trigger input. ` +
          `The row will be written WITHOUT this column.`,
        );
        continue;
      }
      const value = ref && typeof ref === "object" && !(ref instanceof Date)
        ? _resolveJson(ref, ctx) : _wordOrRecord(ref, _resolveRef(ref, ctx), table?.[field], field);
      out[field] = _coerceValue(value, table?.[field]);
    }
  }
  return out;
}

// Legacy name-based owner/actor FK heuristics — used ONLY as a fallback when the
// insert target is absent from the FK-role authority (registry-less app). The
// authoritative path below reads the column's ROLE instead, so a domain FK
// (e.g. pets.ownerId → owners) is never mistaken for a user-ownership marker.
const _LEGACY_OWNER_FKS = ["landlordId", "ownerId", "userId", "createdById", "authorId"];
const _LEGACY_OWNER_FK_RE =
  /^(recruiter|owner|user|author|creator|assignee|assigned_?to|reviewer|approver|actor|(created|updated|submitted|requested|uploaded|reported|posted)_?by)_?id$/i;

// Drop keys the table doesn't have or that are empty "" / undefined (so they don't
// clobber DB defaults or crash type coercion, e.g. "" into a timestamp), and default
// an ACTOR FK to the acting user when missing.
/** The number written in `text`: "₹12,995" → 12995, "20%" → 20,
 *  "$1,299.00" → 1299, "1.299,50 €" → 1299.5; null when there is none. */
export function _numberIn(text: string): number | null {
  const m = String(text).match(/-?\d[\d.,\s]*/);
  if (!m) return null;
  let s = m[0].replace(/\s/g, "").replace(/[.,]$/, "");
  const lastDot = s.lastIndexOf("."), lastComma = s.lastIndexOf(",");
  if (lastComma > lastDot) {
    // "1.299,50" or "12,995": a comma followed by exactly three digits is a
    // thousands separator; otherwise it is the decimal mark.
    s = /,\d{3}$/.test(s) && lastDot === -1 ? s.replace(/,/g, "") : s.replace(/\./g, "").replace(",", ".");
  } else {
    s = s.replace(/,/g, "");
  }
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

/** SENSITIVE VALUES ARE SEALED BEFORE A STEP WRITES THEM, as the data engine
 *  seals its own writes: a process's insert stored a citizen's name, ID and
 *  phone in plain text beside the encrypted columns made for them (60v142ju,
 *  2026-10-12). Returns the plain values taken out, so the row handed to the
 *  next step can carry them in memory — never to the table or the trail. */
async function _seal(table: any, values: Record<string, any>): Promise<Record<string, unknown>> {
  try {
    const { sealSensitive } = await import("../data-engine");
    return await sealSensitive(getTableName(table), values);
  } catch (e) {
    // No key, or no engine: refuse rather than write a sensitive value in the clear.
    const { sensitiveColumnsFor } = await import("../sensitive-columns");
    if (Object.keys(sensitiveColumnsFor(getTableName(table))).some((c) => c in values)) throw e;
    return {};
  }
}

/**
 * A RECORD A PROCESS WRITES IS A CHANGE LIKE ANY OTHER. Only the data engine
 * announced its writes on the event bus; a db_insert / db_update / db_delete
 * wrote straight to the table and said nothing, so in an app whose records
 * mostly change through processes no record-change process ever ran — DITANS
 * (wzml1sa6, 2026-11-18): forge_events empty, "Record Placement And Fee",
 * "Apply Credential Hold", "Record Application Stage Event" and "Ask Stage
 * Survey" never once started. The same event now, named the same way
 * (events/triggers.ts recordEventType), with the record as the database holds
 * it, the record before, and who acted — plus the chain of processes that led
 * here, so a process is never started again by its own changes.
 *
 * Never fails the step: a bus that is down loses the event, not the write.
 */
async function _announce(
  ctx: WorkflowExecutionContext,
  table: any,
  op: "created" | "updated" | "deleted",
  row: unknown,
  previous?: unknown,
): Promise<void> {
  try {
    if (!row || typeof row !== "object") return;
    const name = getTableName(table);
    const workflowId = (ctx as any).workflowId || (ctx as any).workflow?.id || null;
    const payload: Record<string, unknown> = {
      entity: row,
      ...(previous && typeof previous === "object" ? { previousEntity: previous } : {}),
      user: (ctx as any).user ?? null,
      // The actor, under the bus's own key: the run's person, never a variable.
      __actor: (ctx as any).user ?? null,
      [EVENT_CHAIN_VAR]: eventChainAfter(ctx.variables as Record<string, unknown>, workflowId),
      // A run nobody signed in started stays that, in the processes its changes start.
      ...(!(ctx as any).user?.id && (ctx.variables as any)?.__anonymousCaller ? { __anonymousCaller: true } : {}),
    };
    const id = (row as Record<string, unknown>).id;
    const { emitEventAndProcess } = await import("../events/bus");
    await emitEventAndProcess(recordEventType(name, op), {
      entity: recordEventSlug(name),
      entityId: id != null ? String(id) : null,
      payload,
    });
  } catch (e) {
    console.warn(`[workflow] could not announce a ${op} record (non-fatal):`, e);
  }
}

export function _finalizeInsert(
  table: any, values: Record<string, unknown>, ctx: WorkflowExecutionContext,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(values)) {
    if (!(k in table) || v === undefined) continue;
    // AN EMPTY FIELD IS LEFT OUT — except where null cannot go: a required text
    // column keeps the empty text it was given. Dropped, DITANS's "Save draft"
    // inserted a job with no description and Postgres refused every new job
    // (QA DIT-007, 2026-11-05).
    if (v === "") {
      const c = (table as any)[k] as { notNull?: unknown; columnType?: unknown } | undefined;
      if (c?.notNull && /^Pg(Text|Varchar|Char)$/.test(String(c?.columnType ?? ""))) out[k] = "";
      continue;
    }
    // Drizzle timestamp columns crash with "value.toISOString is not a
    // function" when they receive anything that isn't a Date (or null).
    // Detect the column type via drizzle's internal `columnType` /
    // `dataType` (both are set on all pg column builders) and coerce
    // best-effort. If we can't coerce, DROP the field so the column
    // default fires — much better than crashing the whole insert.
    const col = (table as any)[k];
    // WHAT THE DRIVER WILL BIND, by drizzle's own `dataType`, not by the
    // column type's name. `timestamp()` is dataType "date" and its driver
    // mapping takes a Date; `date()` in string mode is dataType "string"
    // and passes its value straight to postgres.js, which has no serializer
    // for a Date and throws from Buffer.byteLength. Matching /date/ on
    // "PgDateString" turned a form's valid "2026-09-12" into a Date and the
    // Create Case insert failed on its due date.
    const dataType = col && col.dataType;
    const isDateName = typeof (col && col.columnType) === "string" &&
      /timestamp|date|time/i.test(col.columnType);
    if (dataType === "date" && !(v instanceof Date) && v !== null) {
      const coerced = _coerceValue(v);
      if (coerced instanceof Date) {
        out[k] = coerced;
      } else {
        // Uncoercible into Date — drop rather than crash. Log so the
        // author sees the field name and can fix the workflow config.
        console.warn(
          `[workflow] db_insert: dropping ${k} — not Date-coercible (type=${typeof v}, value=${JSON.stringify(v)?.slice(0,80)}). Column default will fire.`,
        );
      }
      continue;
    }
    if (dataType === "string" && v instanceof Date) {
      // postgres-js CANNOT serialize a Date for ANY string-typed column — it
      // throws `The "string" argument must be of type string ... Received an
      // instance of Date` and fails the whole INSERT. The workflow then returns
      // {status:"failed"} but the HTTP is 200, so the UI reported false success
      // and the record was silently lost (DEFECT-DEPLOY-CREATE). A Date reaches
      // a string column two ways: a `date()`/`timestamp()` column in string
      // mode (its `$now`/coerced value), OR a text/varchar column that received
      // an input value `_resolveMap` coerced from an ISO-date string. BOTH must
      // be stringified here — the earlier fix only caught the date/time-named
      // columns and left text/varchar to crash. A date/time-named column takes
      // the calendar date or the ISO datetime; any other string column takes
      // the full ISO string (what the driver silently stored before).
      out[k] = isDateName
        ? (/time/i.test(col.columnType) ? v.toISOString() : v.toISOString().slice(0, 10))
        : v.toISOString();
      continue;
    }
    // A NUMBER COLUMN TAKES THE NUMBER IN THE TEXT. A price read off a page
    // arrives as "₹12,995", a discount as "20%"; postgres refused them and
    // four of SnapIT's thirteen listings were lost (2026-09-29). The number
    // is taken out of the text; text with none is dropped (the column's
    // default fires) rather than failing the whole row.
    const isNumberCol = typeof (col && col.columnType) === "string" &&
      /numeric|decimal|integer|int\b|smallint|bigint|real|double|serial/i.test(col.columnType);
    if (isNumberCol && typeof v === "string" && !/^\s*-?\d+(\.\d+)?\s*$/.test(v)) {
      const n = _numberIn(v);
      if (n === null) {
        console.warn(`[workflow] db_insert: dropping ${k} — no number in ${JSON.stringify(v).slice(0, 60)}.`);
        continue;
      }
      out[k] = dataType === "string" ? String(n) : n;
      continue;
    }
    out[k] = v;
  }
  const uid = (ctx as { user?: { id?: unknown } }).user?.id;
  if (uid) {
    const tableName = getTableName(table);
    if (tableName in FK_ROLES) {
      // Role authority present — fill ONLY actor columns, never a domain FK.
      for (const col of Object.keys(table)) {
        if (out[col] != null) continue;
        if (isDomainFk(tableName, col)) continue;
        if (fkRole(tableName, col) === "actor") out[col] = uid;
      }
    } else {
      // No authority for this table (registry-less app) — legacy name-based fill.
      for (const fk of _LEGACY_OWNER_FKS) {
        if (fk in table && out[fk] == null) out[fk] = uid;
      }
      for (const col of Object.keys(table)) {
        if (out[col] == null && _LEGACY_OWNER_FK_RE.test(col)) out[col] = uid;
      }
    }
  }
  return out;
}

/** A lookup whose key is missing: it matches no row (see `_buildWhere`). */
/**
 * A step's WHERE, kept to what the acting person may reach. The ownership
 * rules the data API applies are read the same way here (`scopeForTable`),
 * so a process started by a vendor reads and changes the vendor's rows, as
 * their pages do. A run with no acting person is the application's own.
 */
export async function _scoped(table: any, where: any, ctx: WorkflowExecutionContext, op: "read" | "write"): Promise<any> {
  const user = (ctx as any)?.user;
  if (!user?.id) return where;
  // an event's run is the application's own (`__byEvent`, set by the bus): it sees what the application sees, whoever caused it
  if ((ctx as any)?.variables?.__byEvent) return where;
  const { scopeForTable } = await import("../data-engine");
  const scope = await scopeForTable(table, user, op, "workflow");
  if (!scope) return where;
  return where ? and(where, scope) : scope;
}

/**
 * A process's own write, on the trail: `via workflow:<id>`, as whoever was
 * running it — a schedule or an event with nobody acting is the
 * application's own (`workflow`). Recorded after the step's write, never
 * failing it: a trail that cannot be written is said in the log.
 */
async function _trail(ctx: WorkflowExecutionContext, action: "create" | "update" | "delete", table: any,
                      before: any, after: any): Promise<void> {
  try {
    const { auditOn, recordAudit, actorOf } = await import("../audit");
    if (!auditOn()) return;
    const user = (ctx as any)?.user;
    const actor = user?.id ? actorOf(user) : { kind: "workflow" as const };
    const wid = String((ctx as any)?.workflowId ?? "");
    // THE TRAIL KEEPS MASKS, as it does for a change made on a screen: a
    // process handed it the sealed row, ciphertext and all (60v142ju).
    const name = getTableName(table);
    let snap = (row: any) => row ?? null;
    try {
      const { _snapshotForAudit } = await import("../data-engine");
      snap = (row: any) => _snapshotForAudit(name, row);
    } catch { /* no engine: the row as it is */ }
    await recordAudit(db, { action, entity: name, entityId: (after ?? before)?.id != null ? String((after ?? before).id) : null,
      before: snap(before), after: snap(after), actor, via: wid ? `workflow:${wid}` : "workflow",
      runId: (ctx as any)?.runId ? String((ctx as any).runId) : null });
  } catch (err) {
    console.warn("[workflow] the trail could not be written:", err);
  }
}

export const MATCHES_NOTHING = Symbol("matches-nothing");

/** The comparisons an object `where` value may name, and their spellings. */
const _OPS: Record<string, "ne" | "gt" | "gte" | "lt" | "lte" | "in" | "notIn"> = {
  ne: "ne", neq: "ne", not: "ne", "!=": "ne", gt: "gt", ">": "gt", gte: "gte", ">=": "gte",
  lt: "lt", "<": "lt", lte: "lte", "<=": "lte", in: "in", notIn: "notIn", nin: "notIn",
};

/** `{ ne: v }` → `{ name: "ne", value: v }`; anything else is not a comparison. */
export function _comparison(ref: unknown): { name: string; value: any } | null {
  if (!ref || typeof ref !== "object" || Array.isArray(ref)) return null;
  const keys = Object.keys(ref as object);
  if (keys.length !== 1 || !(keys[0] in _OPS)) return null;
  return { name: _OPS[keys[0]], value: (ref as any)[keys[0]] };
}

/** Every comparison on one field, ANDed: `{ gte: from, lte: to }` is a range.
 *  One comparison per field could not say "between", so an export by date
 *  applied its start and dropped its end (60v142ju, 2026-10-12). */
export function _comparisons(ref: unknown): { name: string; value: any }[] | null {
  if (!ref || typeof ref !== "object" || Array.isArray(ref)) return null;
  const keys = Object.keys(ref as object);
  if (!keys.length || !keys.every((k) => k in _OPS)) return null;
  return keys.map((k) => ({ name: _OPS[k], value: (ref as any)[k] }));
}

export function _buildWhere(
  table: any, where: unknown, ctx: WorkflowExecutionContext,
  opts: { strict?: boolean } = { strict: true },
): any {
  if (!where || typeof where !== "object") return undefined;
  const entries = Object.entries(where as Record<string, unknown>);
  // Track which fields drifted from the schema so the error surfaces the
  // exact name(s) — snake_case↔camelCase drift and renamed columns are
  // the two failure modes we're catching here.
  const dropped: string[] = [];
  const emptyRefs: string[] = [];
  const conds = entries
    .map(([field, ref]) => {
      if (!table[field]) { dropped.push(field); return undefined; }
      // A COMPARISON OTHER THAN "EQUALS": `{ id: { ne: "{{customer.id}}" } }`.
      // Only equality existed, so the object itself reached Postgres —
      // ToroCommerce's "email not already used by another customer" check
      // sent "[object Object]" as a uuid and Edit Profile failed for everyone
      // (forge-v3, 2026-10-07).
      const ops = _comparisons(ref);
      if (ops) {
        const one = (op: { name: string; value: any }): any => {
          const raw = _wordOrRecord(op.value, _resolveRef(op.value, ctx), table[field], field);
          const list = Array.isArray(op.value)
            ? op.value.map((x: unknown) => _wordOrRecord(x, _resolveRef(x, ctx), table[field], field)) : raw;
          if (op.name === "in" || op.name === "notIn") {
            // ONE OF THESE RECORDS: `positionId in {{find_positions.output}}`
            // handed the rows themselves, and Postgres got "[object Object]"
            // for a uuid (DITANS "Apply Hiring Freeze", 2026-10-31). A record
            // in the list stands for its id.
            const vals = (Array.isArray(list) ? list : [list])
              .map((x) => (x && typeof x === "object" && !(x instanceof Date) && "id" in (x as any) ? (x as any).id : x))
              .filter((x) => x !== "" && x != null)
              .map((x) => _coerceValue(x, table[field]));
            if (!vals.length) return op.name === "in" ? sql`false` : undefined;
            return op.name === "in" ? inArray(table[field], vals as any[]) : notInArray(table[field], vals as any[]);
          }
          if (raw === "" || raw == null) {
            // "Not equal to nothing" holds for every row. An open end of a
            // range — "from" given, "to" left blank — is no bound, not a fault.
            if (op.name === "ne" || ops.length > 1) return undefined;
            emptyRefs.push(field);
            return undefined;
          }
          const val = _coerceValue(raw, table[field]);
          const fn = { ne, gt, gte, lt, lte }[op.name as "ne" | "gt" | "gte" | "lt" | "lte"];
          return fn(table[field], val as any);
        };
        const parts = ops.map(one).filter((c) => c !== undefined);
        if (!parts.length) return undefined;
        return parts.length === 1 ? parts[0] : and(...parts);
      }
      // An unresolved variable reference must never become a literal in a
      // WHERE. `_resolveRef` returns the ref STRING when it names nothing,
      // so `where: {id: "applicationId"}` with no applicationId supplied
      // built `WHERE id = 'applicationId'` and RAN it — matching zero rows
      // on a text column (a silent no-op update reported as success) or
      // erroring deep in the driver on a typed one. Unlike a value, a
      // WHERE cannot be omitted: dropping it widens the statement to the
      // whole table. Refuse.
      if (typeof ref === "string" && _isUnresolvedRef(ref, ctx)) {
        throw new Error(
          `WHERE ${field} references process variable "${ref}", which was ` +
          `declared but never supplied — refusing to run with the variable ` +
          `name as a literal value`,
        );
      }
      const v = _wordOrRecord(ref, _resolveRef(ref, ctx), table[field], field);
      // An empty-string / null / undefined WHERE ref means the caller (a
      // trigger form or upstream node) didn't supply the id/lookup value.
      // Never let it reach Postgres — a typed column crashes with
      // "22P02 invalid input syntax for type uuid: ''", and an untyped
      // column would match every row.
      if (v === "" || v == null) {
        if (opts.strict) {
          throw new Error(
            `WHERE ${field} is empty — trigger form is missing an input for this workflow node`,
          );
        }
        emptyRefs.push(field);
        return undefined;
      }
      return eq(table[field], _coerceValue(v, table[field]));
    })
    .filter(Boolean) as any[];
  // A LOOKUP WITH A MISSING KEY FINDS NOTHING. Dropping the empty condition
  // widened the SELECT to the whole table: SnapIT looked up the product of a
  // barcode it did not know (`id = {{lookup_identifier.productId}}`, empty)
  // and got every product back — with one product in the table, an unknown
  // barcode would have been "found" as it (2026-09-29). `where: {}` written
  // on purpose still reads every row; a key that resolved to nothing does not.
  if (!opts.strict && emptyRefs.length) {
    console.warn(`[workflow] db_query: ${emptyRefs.join(", ")} resolved to nothing — no row matches`);
    return MATCHES_NOTHING;
  }
  if (conds.length === 0) {
    // Config was provided but every entry filtered out (or {} was passed).
    // For destructive ops (db_update/db_delete) THIS IS DANGEROUS —
    // silently returning undefined would run UNFILTERED and wipe the whole
    // table. Fail loudly. For db_query (SELECT), an empty WHERE just means
    // "fetch all rows" — return undefined so the SELECT proceeds.
    if (opts.strict) {
      throw new Error(
        `WHERE resolved to zero conditions — ${entries.length === 0 ? "empty {} config" : `no config field matched the table (dropped: ${dropped.join(", ")}${emptyRefs.length ? `; empty-ref: ${emptyRefs.join(", ")}` : ""})`}`,
      );
    }
    if (dropped.length || emptyRefs.length) {
      console.warn(
        `[workflow] db_query: WHERE reduced to unfiltered SELECT — dropped=[${dropped.join(", ")}] emptyRefs=[${emptyRefs.join(", ")}]`,
      );
    }
    return undefined;
  }
  return conds.length === 1 ? conds[0] : and(...conds);
}

// Data-mutating handlers must never run unfiltered. Called by db_update /
// db_delete after _buildWhere: if no WHERE config was set at all, _buildWhere
// returns undefined by design (it's a pure resolver, not a policy layer) —
// this is where we refuse.
function _requireWhereOrThrow(action: "db_update" | "db_delete", config: any, where: any): void {
  if (where !== undefined) return;
  const hadConfig = config && typeof config.where === "object" && config.where !== null;
  throw new Error(
    hadConfig
      ? `[${action}] WHERE is empty — see _buildWhere error above`
      : `[${action}] refuses to run without a WHERE clause — set config.where on this node`,
  );
}

/**
 * A rules-engine FAILURE must never look like a rules engine that is absent.
 *
 * Both used to land in the same bare `catch`, so a bad regex or a malformed
 * rules/index.json silently disabled every validation and condition_action
 * rule for that write while the workflow reported success. Mirrors
 * `rethrowIfRulesEngineFailed` in data-engine.ts — the SAME defect existed on
 * three write paths (data-engine create, data-engine update, and here).
 */
function _rethrowIfRulesFailed(e: any, table: unknown, op: string): void {
  const missing =
    e?.code === "MODULE_NOT_FOUND" ||
    e?.code === "ERR_MODULE_NOT_FOUND" ||
    /Cannot find module|Failed to resolve/i.test(String(e?.message ?? ""));
  if (missing) return;
  console.error(
    `[workflow] rules engine FAILED for ${String(table)} ${op} — refusing to ` +
    `write without validation.`,
    e,
  );
  throw e;
}

export function registerDefaultActions(): void {
  // Register the execution-log writer once. Every node execution inside
  // engine.ts fires a row into `workflow_execution_log` for the panel's
  // History tab. Failures are swallowed at the source — never blocks the run.
  try {
    const { registerExecutionLogger } = require("./node-io");
    const wel: any = (schema as any).forgeWorkflowExecutionLog;
    if (wel && typeof registerExecutionLogger === "function") {
      registerExecutionLogger(async (row: any) => {
        await (db as any).insert(wel).values({
          runId: row.runId || "",
          workflowId: row.workflowId || "",
          nodeId: row.nodeId || "",
          nodeLabel: row.nodeLabel || "",
          actionType: row.actionType || "",
          stepIndex: row.stepIndex ?? 0,
          inputs: row.inputs ?? {},
          outputs: row.outputs ?? null,
          status: row.status || "completed",
          error: row.error ?? null,
          durationMs: row.durationMs ?? null,
        });
      });
    }
  } catch {
    // Schema not present (older generated app) — logging silently disabled.
  }

  // Real DB handlers — workflows actually read/write the database. `config`
  // carries { table, values: field→var, where: field→var } from the node.
  registerActionHandler("db_insert", async (config, ctx) => {
    const table = _resolveTable((config as any).table);
    if (!table) { console.warn("[workflow] db_insert: unknown table", (config as any).table); return { error: "unknown table" }; }
    try {
      const raw = _resolveValueMap((config as any).values, ctx, table);
      await stampGuest(getTableName(table), raw, ctx);
      // Array-fanout: if ANY value resolved to an array of objects, treat that
      // as "insert one row per element" and merge the other (static) values
      // into each row. This is what LLM-authored workflows write when they
      // want to persist a list output from an earlier step — e.g. a Firecrawl
      // scrape returning [{price,currency,url}, …] against a rows table.
      // Without this each such node inserted ONE row with the array shoved
      // into a nonexistent `results` column, so every real column landed NULL.
      // Look for a value that IS an array, OR an envelope object whose
      // `.result` / `.data` / `.items` is an array. Firecrawl/other MCP
      // tools return {result:[...], raw:...} — the persist step points at
      // the whole envelope and we need to reach in one level to find rows.
      const findRowArray = (v: unknown): Array<Record<string, unknown>> | null => {
        if (Array.isArray(v) && v.length > 0 && typeof v[0] === "object" && v[0] !== null) {
          return v as Array<Record<string, unknown>>;
        }
        if (v && typeof v === "object") {
          for (const nk of ["result", "data", "items", "rows"]) {
            const inner = (v as Record<string, unknown>)[nk];
            if (Array.isArray(inner) && inner.length > 0 && typeof inner[0] === "object" && inner[0] !== null) {
              return inner as Array<Record<string, unknown>>;
            }
          }
        }
        return null;
      };
      // A list bound to a JSON column IS that column's value (a job's description sections, its requirement rows,
      // its questions) — never rows to fan out. Fanning it out wrote one junk `jobs` row per section and no job.
      const jsonColumn = (k: string) => {
        const c = (table as any)[k] as { dataType?: unknown; columnType?: unknown } | undefined;
        return !!c && (c.dataType === "json" || /^Pg(Json|Jsonb)$/.test(String(c.columnType ?? "")));
      };
      let arrayEntry: [string, Array<Record<string, unknown>>] | null = null;
      for (const [k, v] of Object.entries(raw)) {
        if (jsonColumn(k)) continue;
        const arr = findRowArray(v);
        if (arr) { arrayEntry = [k, arr]; break; }
      }
      if (arrayEntry) {
        const [arrKey, arr] = arrayEntry;
        const staticFields: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(raw)) {
          if (k !== arrKey) staticFields[k] = v;
        }
        // EVERY ROW ANSWERS TO THE RULES, and none is written until all do —
        // the row-at-a-time insert below skipped the rules entirely, so a
        // bulk add was a way around every business rule of the record.
        const rowsIn: Record<string, unknown>[] = arr.map(
          (item) => ({ ...staticFields, ...(item as Record<string, unknown>) }));
        try {
          const { evaluateRuleSetForTable } = await import("@/lib/rules");
          const refused: string[] = [];
          for (let r = 0; r < rowsIn.length; r++) {
            const rs = await evaluateRuleSetForTable(
              (config as any).table, "create", rowsIn[r], (ctx as any).user,
            );
            if (rs.errors.length) refused.push(`row ${r + 1}: ${rs.errors.join("; ")}`);
            else Object.assign(rowsIn[r], rs.patches);
          }
          if (refused.length) return { error: refused.join(" | "), refusedByRule: true };
        } catch (e: any) { _rethrowIfRulesFailed(e, (config as any).table, "write"); }
        const inserted: unknown[] = [];
        for (const merged of rowsIn) {
          const values = _finalizeInsert(table, merged, ctx);
          try {
            const plain = await _seal(table, values);
            const rows = await (db as any).insert(table).values(values).returning();
            const row = Array.isArray(rows) ? rows[0] : rows;
            await _trail(ctx, "create", table, null, row);
            await _announce(ctx, table, "created", row);
            if (row) inserted.push({ ...(await embedWrittenRow(table, row)), ...plain });
          } catch (err) {
            console.warn(`[workflow] db_insert (row-fanout): row failed —`, err);
          }
        }
        const nid = (config as any).__nodeId;
        if (nid) ctx.variables[nid] = { rows: inserted, count: inserted.length };
        return { inserted: inserted.length };
      }
      // Business rules (condition→action): patch fields + reject. No-op unless a
      // rule targets this table. A show_error becomes { error } → the engine
      // fails the workflow → the form surfaces it. Rules-engine-absent is silent.
      try {
        const { evaluateRuleSetForTable } = await import("@/lib/rules");
        const rs = await evaluateRuleSetForTable(
          (config as any).table, "create", raw, (ctx as any).user,
        );
        if (rs.errors.length) return { error: rs.errors.join("; "), refusedByRule: true };
        Object.assign(raw, rs.patches);
        if (rs.sideEffects?.length) (ctx as any).__ruleEffects = rs.sideEffects;
      } catch (e: any) { _rethrowIfRulesFailed(e, (config as any).table, "write"); }
      // FIND, OR CREATE. `findBy` names the columns that identify the record
      // (a merchant by its domain); a row that already has those values is
      // the step's output and nothing is inserted — so the same merchant met
      // on two listings is one merchant, not a unique-key failure.
      const findBy = Array.isArray((config as any).findBy) ? ((config as any).findBy as string[]) : [];
      if (findBy.length && findBy.every((k) => raw[k] !== undefined && raw[k] !== null && raw[k] !== "")
          && findBy.every((k) => (table as any)[k] !== undefined)) {
        const cond = and(...findBy.map((k) => eq((table as any)[k], raw[k] as any)));
        let [existing] = await (db as any).select().from(table).where(cond).limit(1);
        if (existing) {
          // …AND WHAT IT LACKED IS FILLED IN. SnapIT's Air Jordan was first
          // saved with no picture; every later search found that row and the
          // results page showed an empty frame (2026-09-29). A column the
          // found row leaves empty takes this step's value; a filled one is
          // never overwritten, and only the author's own values count.
          const given = _finalizeInsert(table, raw, ctx);
          const fill: Record<string, unknown> = {};
          for (const [k, v] of Object.entries(given)) {
            if (!(k in raw) || findBy.includes(k) || v == null) continue;
            const had = (existing as Record<string, unknown>)[k];
            if (had == null || had === "") fill[k] = v;
          }
          if (Object.keys(fill).length) {
            await _seal(table, fill);
            const [updated] = await (db as any).update(table).set(fill).where(cond).returning();
            if (updated) {
              await _announce(ctx, table, "updated", updated, existing);
              existing = updated;
            }
          }
          const nid = (config as any).__nodeId;
          if (nid) ctx.variables[nid] = existing;
          return { ...(existing as Record<string, unknown>), inserted: existing, found: true };
        }
      }
      const values = _finalizeInsert(table, raw, ctx);
      const plain = await _seal(table, values);
      const rows = await (db as any).insert(table).values(values).returning();
      const sealedRow = Array.isArray(rows) ? rows[0] : rows;
      await _trail(ctx, "create", table, null, sealedRow);
      await _announce(ctx, table, "created", sealedRow);
      const row = sealedRow && typeof sealedRow === "object" ? { ...sealedRow, ...plain } : sealedRow;
      if (row && typeof row === "object") await embedWrittenRow(table, row);
      if (row && typeof row === "object") {
        // Legacy flat aliases (`scan_sessions_id`) — kept for
        // backward-compat with older plans.
        for (const [k, v] of Object.entries(row)) ctx.variables[`${(config as any).table}_${k}`] = v as unknown;
        // Node-scoped output — refs like `{{insert_scan_session.id}}`
        // dot-walk into this object via _resolveRef.
        const nid = (config as any).__nodeId;
        if (nid) ctx.variables[nid] = row;
      }
      // THE STEP'S OUTPUT IS THE ROW. The engine stores what a handler returns
      // under the node id, so `{{insert_case.id}}` — the vocabulary the author
      // is given — walks into this object; `inserted` stays for the older
      // `{{insert_case.inserted.id}}`. Returning only `{ inserted: row }` left
      // the case number's audit entry with a null case id.
      await _flushRuleEffects(ctx, row, (config as any).table);
      if (row && typeof row === "object") return { ...(row as Record<string, unknown>), inserted: row };
      return { inserted: row ?? true };
    } catch (err) {
      console.error("[workflow] db_insert failed:", err);
      reportFromError(err, {
        kind: "workflow",
        source_file: "src/lib/workflows/index.ts",
        workflow_id: (config as any)?.__workflowId || (ctx as any)?.workflow?.id,
        node_id: (config as any)?.__nodeId,
      });
      return { error: String(err) };
    }
  });

  // FOR EACH ITEM, THESE STEPS. The engine had no way to do something once
  // per record: SnapIT's listings each need a merchant, a merchant product
  // pointing at it, and a search result pointing at both, and a list insert
  // writes one table without carrying each new id to the next (2026-09-29).
  // Config: `items` (a list, or a step output holding one), `as` (the name
  // each item goes by, default `item`), `steps` (actions run in order per
  // item; each output is `{{<step key>.<field>}}` for the steps after it).
  // An item whose step fails stops there and is reported; the rest go on.
  registerActionHandler("for_each", async (config, ctx) => {
    const cfg = config as any;
    let list: unknown = typeof cfg.items === "string" ? _resolveRef(cfg.items, ctx) : cfg.items;
    if (list && !Array.isArray(list) && typeof list === "object") {
      for (const k of ["items", "rows", "data", "output", "result", "results"]) {
        const inner = (list as Record<string, unknown>)[k];
        if (Array.isArray(inner)) { list = inner; break; }
      }
    }
    const items = Array.isArray(list) ? list : [];
    const as = String(cfg.as || "item");
    const steps = (Array.isArray(cfg.steps) ? cfg.steps : []).filter((s: any) => s && typeof s === "object");
    const limit = Math.max(0, Math.min(Number(cfg.maxItems ?? 200) || 200, 500));
    const names = [as, `${as}Index`, ...steps.map((s: any) => String(s.key || ""))].filter(Boolean);
    const before: Record<string, unknown> = {};
    for (const n of names) if (n in ctx.variables) before[n] = ctx.variables[n];
    const results: Record<string, unknown>[] = [];
    const errors: { index: number; step: string; error: string }[] = [];
    // `where`: a FEEL condition over the item — the items it rejects are
    // skipped, not failed (a search result with no price is not a product
    // offered for sale, and saving it would only fail on the price).
    const where = typeof cfg.where === "string" && cfg.where.trim() ? cfg.where : "";
    let skipped = 0;
    for (const [index, item] of items.slice(0, limit).entries()) {
      ctx.variables[as] = item;
      ctx.variables[`${as}Index`] = index;
      if (where) {
        let keep = false;
        try { keep = !!evaluateExpression(where, ctx.variables as Record<string, unknown>); } catch { keep = false; }
        if (!keep) { skipped++; continue; }
      }
      const outputs: Record<string, unknown> = { index };
      for (const step of steps) {
        const key = String(step.key || "");
        // The inner step's own key, and the loop it runs in: the application's
        // message hook (`message-tuning.ts`) is asked about THIS step.
        const stepCfg = { ...(step.config || {}), __nodeId: key,
          __workflowId: (config as any).__workflowId, __loopNodeId: (config as any).__nodeId };
        // A VARIABLE SET INSIDE THE LOOP. `set_variable` is not a registered
        // handler — the engine evaluates it inline for a top-level step — so
        // inside a loop it failed "no action set_variable" and every later
        // step read the old value: DITANS's stage builder never shifted the
        // stages after an inserted one, and its nationalisation report
        // computed nothing per legal entity (2026-11-12). Same reading as
        // the engine: a precomputed value, else the expression.
        if (String(stepCfg.actionType || "") === "set_variable") {
          const name = String((stepCfg as any).variableName || key);
          let value: unknown = null;
          try {
            if ("variableValue" in stepCfg) value = _resolveRef((stepCfg as any).variableValue, ctx);
            else if ("value" in stepCfg) value = _resolveRef((stepCfg as any).value, ctx);
            else if (typeof (stepCfg as any).expression === "string" && (stepCfg as any).expression.trim())
              value = evaluateExpression(String((stepCfg as any).expression), ctx.variables as Record<string, unknown>);
          } catch {
            value = null;
          }
          if (name) ctx.variables[name] = value;
          if (key) ctx.variables[key] = value;
          outputs[key] = value;
          continue;
        }
        const handler = getActionHandler(String(stepCfg.actionType || ""));
        if (!handler) {
          errors.push({ index, step: key, error: `no action ${stepCfg.actionType}` });
          break;
        }
        const out = await handler(stepCfg as any, ctx);
        if (key) ctx.variables[key] = out;
        outputs[key] = out;
        // A REFUSED ACCESS CHANGE STOPS THE LOOP AND THE RUN (r19, DITANS
        // FLOW-648 reported "completed" half-applied): the items after it are
        // not run, and the loop answers the refusal for the engine to fail on.
        if (out && typeof out === "object" && (out as any).refusedAccess === true) {
          for (const n of names) {
            if (n in before) ctx.variables[n] = before[n];
            else delete ctx.variables[n];
          }
          return { error: `item ${index + 1}, ${key}: ${String((out as any).error)}`, refusedAccess: true,
                   count: results.length, done: results.length - errors.length, failed: errors.length + 1, errors, results };
        }
        const err = out && typeof out === "object" ? (out as any).error : undefined;
        if (err) { errors.push({ index, step: key, error: String(err) }); break; }
      }
      results.push(outputs);
    }
    // The loop's names are its own; what the workflow held before comes back.
    for (const n of names) {
      if (n in before) ctx.variables[n] = before[n];
      else delete ctx.variables[n];
    }
    return { count: results.length, done: results.length - errors.length, failed: errors.length, skipped,
             errors, results, output: results,
             ...(items.length > limit ? { notice: `Only the first ${limit} of ${items.length} were processed.` } : {}) };
  });

  registerActionHandler("db_update", async (config, ctx) => {
    const table = _resolveTable((config as any).table);
    if (!table) { console.warn("[workflow] db_update: unknown table", (config as any).table); return { error: "unknown table" }; }
    try {
      const raw = _resolveValueMap((config as any).values, ctx, table);
      // Same driver-safety as db_insert (_finalizeInsert): postgres-js cannot
      // serialize a Date for ANY string-typed column and throws, failing the
      // whole update. db_update goes straight to .set() without _finalizeInsert,
      // so stringify any Date here too (DEFECT-DEPLOY-CREATE reaches updates).
      for (const [uk, uv] of Object.entries(raw)) {
        const ucol = (table as any)[uk];
        if (ucol && ucol.dataType === "string" && uv instanceof Date) {
          const uct = String(ucol.columnType || "");
          raw[uk] = /timestamp|date|time/i.test(uct)
            ? (/time/i.test(uct) ? uv.toISOString() : uv.toISOString().slice(0, 10))
            : uv.toISOString();
        }
      }
      const where = _buildWhere(table, (config as any).where, ctx);
      _requireWhereOrThrow("db_update", config, where);
      const kept = await _scoped(table, where, ctx, "write");
      try {
        const { evaluateRuleSetForTable } = await import("@/lib/rules");
        // THE RULES READ THE RECORD, NOT THE PAYLOAD. A rule over a field this
        // step does not send ("approved needs an approver") saw null, and a
        // rule about a change ("done cannot go back to todo") never saw what
        // the record was. One record being updated: its row is read and the
        // rules run over row + change, with the row as `previous`.
        let subject: Record<string, unknown> = raw;
        let previous: Record<string, unknown> | null = null;
        try {
          const found: any[] = await (db as any).select().from(table).where(kept).limit(2);
          if (found.length === 1) {
            previous = found[0];
            subject = { ...found[0], ...raw };
          }
        } catch { /* the rules still run over the change itself */ }
        const rs = await evaluateRuleSetForTable(
          (config as any).table, "update", subject, (ctx as any).user, previous,
        );
        if (rs.errors.length) return { error: rs.errors.join("; "), refusedByRule: true };
        Object.assign(raw, rs.patches);
        if (rs.sideEffects?.length) (ctx as any).__ruleEffects = rs.sideEffects;
      } catch (e: any) { _rethrowIfRulesFailed(e, (config as any).table, "write"); }
      await _seal(table, raw);
      const q = (db as any).update(table).set(raw);
      // What each record was: the trail keeps it, and the change announced
      // carries it as `previousEntity`, as the data engine's does.
      const before: any[] = await (db as any).select().from(table).where(kept);
      const rows = await q.where(kept).returning();
      if (Array.isArray(rows)) {
        const was = new Map((Array.isArray(before) ? before : []).map((b: any) => [String(b?.id), b]));
        for (const r of rows) {
          await embedWrittenRow(table, r, null, Object.keys(raw));
          await _trail(ctx, "update", table, was.get(String(r?.id)) ?? null, r);
          await _announce(ctx, table, "updated", r, was.get(String(r?.id)) ?? null);
        }
      }
      const count = Array.isArray(rows) ? rows.length : 1;
      // `updated` (the legacy scalar) + contract-declared `updated: {count, rows}`.
      // Split naming — top-level `updated` used to be a plain number, so
      // {{node.output.updated.count}} bound to undefined. Return the shape
      // both existing and contract-authored mappings expect.
      // A0-1: the editor's contract (actionContracts.ts) advertises
      // `updated.count` and `updated.rows` as promotable outputs, but `updated`
      // was a NUMBER — so binding either one silently set no variable.
      // `updated` is now the object the contract describes; the flat aliases
      // stay so existing workflows that read {{n.output.count}} keep working.
      await _flushRuleEffects(ctx, Array.isArray(rows) ? rows[0] : rows, (config as any).table);
      return {
        updated: { count, rows },
        updatedRows: rows,
        count,
        rows,
      };
    } catch (err) {
      console.error("[workflow] db_update failed:", err);
      reportFromError(err, {
        kind: "workflow",
        source_file: "src/lib/workflows/index.ts",
        workflow_id: (config as any)?.__workflowId || (ctx as any)?.workflow?.id,
        node_id: (config as any)?.__nodeId,
      });
      return { error: String(err) };
    }
  });

  registerActionHandler("db_delete", async (config, ctx) => {
    const table = _resolveTable((config as any).table);
    if (!table) return { error: "unknown table" };
    try {
      const q = (db as any).delete(table);
      const where = _buildWhere(table, (config as any).where, ctx);
      _requireWhereOrThrow("db_delete", config, where);
      const kept = await _scoped(table, where, ctx, "write");
      // Drizzle-orm's DELETE ... RETURNING lets us honor the contract-
      // declared `deleted.count` output. Fall back to the boolean if the
      // driver doesn't support returning().
      let count = 0;
      try {
        const rows: any = await (q.where(kept) as any).returning();
        count = Array.isArray(rows) ? rows.length : 0;
        for (const r of Array.isArray(rows) ? rows : []) {
          await _trail(ctx, "delete", table, r, null);
          await _announce(ctx, table, "deleted", r);
        }
      } catch {
        await q.where(kept);
      }
      // A0-2: the contract advertises `deleted.count`, but `deleted` was a
      // BOOLEAN. The count was already computed — it just was not reachable
      // where the editor said it would be.
      return { deleted: { count }, count };
    } catch (err) {
      console.error("[workflow] db_delete failed:", err);
      reportFromError(err, {
        kind: "workflow",
        source_file: "src/lib/workflows/index.ts",
        workflow_id: (config as any)?.__workflowId || (ctx as any)?.workflow?.id,
        node_id: (config as any)?.__nodeId,
      });
      return { error: String(err) };
    }
  });

  // A LOOKUP THAT MEANS ONE ROW SAYS WHICH. Rows came back in whatever order
  // Postgres kept them, and a step read the first: DITANS's "latest credit
  // balance" read a September ledger row on every run, so every invitation
  // and contact request wrote the same balance (2026-11-19). Writers already
  // put `orderBy` ("createdAt", "score desc", "position asc") and `limit` on
  // their lookups, and the engine dropped both. `orderBy` reads as SQL does:
  // a field, ascending unless it says desc.
  const _sorted = (table: any, q: any, config: any) => {
    const spec = typeof config?.orderBy === "string" ? config.orderBy.trim() : "";
    if (spec) {
      const m = /^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(asc|desc))?$/i.exec(spec);
      const col = m ? table[m[1]] : undefined;
      if (!col) throw new Error(`orderBy "${spec}" is not a column of ${getTableName(table)}, optionally followed by asc or desc`);
      // drizzle's own desc(col) is this; a bare column sorts ascending.
      q = q.orderBy(m![2]?.toLowerCase() === "desc" ? sql`${col} desc` : col);
    }
    const limit = Number(config?.limit);
    if (config?.limit != null && config.limit !== "") {
      if (!Number.isInteger(limit) || limit < 1) throw new Error(`limit ${JSON.stringify(config.limit)} is not a whole number of rows`);
      q = q.limit(limit);
    }
    return q;
  };

  registerActionHandler("db_query", async (config, ctx) => {
    const table = _resolveTable((config as any).table);
    if (!table) return { rows: [] };
    try {
      const q = (db as any).select().from(table);
      // db_query is a SELECT — empty WHERE is a legitimate "fetch all
      // rows" pattern, not a config error. Pass strict:false so
      // _buildWhere degrades gracefully instead of throwing. Destructive
      // ops (db_update/db_delete) below still use strict:true, gated by
      // _requireWhereOrThrow, so unfiltered writes remain impossible.
      const where = _buildWhere(table, (config as any).where, ctx, { strict: false });
      if (where === MATCHES_NOTHING) return queryResult([]);
      const kept = await _scoped(table, where, ctx, "read");
      const rows = await _sorted(table, kept ? q.where(kept) : q, config);
      // THE ONE ROW A LOOKUP LOOKED UP, READABLE AS ITSELF. A step written to
      // fetch one record is read as that record — `check_member_verified.
      // kycStatus`, `fetch_tool_owner.ownerId`. Templates had a fallback for
      // it; a CONDITION did not, so "list a tool" asked whether the member
      // was verified, read `undefined` off `{rows, count}`, and answered "you
      // must complete identity verification" to a verified member — every
      // member, every time (0l133sp2). The first row's fields ride alongside
      // `rows`, which keep their own names when a column shares one — the
      // first row whenever there is one, the row a template reads too
      // (`_firstRowFallback`; AquaTrack's three active goals, m1dck85j).
      return queryResult(await Promise.all((rows ?? []).map(async (r: Record<string, unknown>) => numericColumnsAsNumbers(table, await openSealed(r)))));
    } catch (err) { console.error("[workflow] db_query failed:", err); return { error: String(err), rows: [], count: 0 }; }
  });

  // Call an MCP server tool (Firecrawl, Bright Data, Apify, custom …).
  // Config carries:
  //   mcp_server_id:   the hex12 slug env_writer wrote (MCP_SERVER_<slug>_URL)
  //     — OR —
  //   mcp_server_name: human name; runtime resolves to slug via MCP_SERVER_<slug>_NAME
  //   mcp_tool_name:   the tool advertised by the server (firecrawl_search, etc.)
  //   args:            record of args to forward to the tool. Values may be
  //                    {{node.field}} refs which _resolveValueMap expands.
  registerActionHandler("mcp_tool_call", async (config, ctx) => {
    const cfg = config as any;
    let serverId: string | undefined = cfg.mcp_server_id;
    // The servers this app was given: MCP_SERVER_<slug>_URL, with _NAME.
    const servers = Object.keys(process.env)
      .filter((k) => k.startsWith("MCP_SERVER_") && k.endsWith("_URL"))
      .map((k) => {
        const slug = k.slice("MCP_SERVER_".length, -"_URL".length);
        return { slug, name: String(process.env[`MCP_SERVER_${slug}_NAME`] ?? "") };
      });
    const flat = (s: unknown) => String(s ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
    if (!serverId && cfg.mcp_server_name) {
      // By name — exactly, then loosely: a step written against the
      // integration ("FireCrawl MCP") finds the server ("Firecrawl").
      const target = flat(cfg.mcp_server_name);
      const hit = servers.find((s) => flat(s.name) === target)
        ?? servers.find((s) => flat(s.name) && (target.includes(flat(s.name)) || flat(s.name).includes(target)));
      serverId = hit?.slug;
    }
    if (!serverId && !cfg.mcp_server_name) {
      // NO SERVER NAMED: the app's only one, or the one the tool is named
      // for (`firecrawl_search` → Firecrawl). SnapIT's steps named none and
      // failed "no server matched" with Firecrawl configured (2026-09-28).
      const prefix = flat(String(cfg.mcp_tool_name ?? "").split("_")[0]);
      serverId = servers.length === 1 ? servers[0].slug
        : servers.find((s) => prefix && flat(s.name).startsWith(prefix))?.slug;
    }
    if (!serverId) {
      const msg = `mcp_tool_call: no server matched (id=${cfg.mcp_server_id ?? ""} name=${cfg.mcp_server_name ?? ""})`;
      console.warn(`[workflow] ${msg}`);
      return { error: msg, result: null };
    }
    const toolName = String(cfg.mcp_tool_name || "").trim();
    if (!toolName) {
      return { error: "mcp_tool_call: mcp_tool_name is required", result: null };
    }
    const args = cfg.args && typeof cfg.args === "object"
      ? _resolveValueMap(cfg.args, ctx) : {};
    try {
      const { callMcpTool } = await import("@/lib/integrations/mcpClientPool");
      const result = await callMcpTool(serverId, toolName, args);
      // Unwrap text blocks so downstream nodes see a plain string/object.
      // Keep raw envelope on `.raw` for advanced binding.
      const textBlocks = Array.isArray(result?.content)
        ? result.content.filter((b: any) => b?.type === "text")
                        .map((b: any) => b.text)
                        .join("\n") : "";
      let parsed: unknown = null;
      if (textBlocks) {
        try { parsed = JSON.parse(textBlocks); } catch { parsed = textBlocks; }
      }
      // `output` and `data` beside `result`: a step reads the one before it as
      // `{{search.output}}`, as it does every other step's, and SnapIT's
      // listing extraction read nothing from a Firecrawl search that had
      // answered (2026-09-29).
      return {
        result: parsed,
        output: parsed,
        data: parsed,
        text: textBlocks,
        isError: !!result?.isError,
        raw: result,
      };
    } catch (err) {
      console.error("[workflow] mcp_tool_call failed:", err);
      return { error: String(err), result: null };
    }
  });

  // A CONNECTED SYSTEM DOES SOMETHING. The step names the connector and the
  // action (`connector`, `action`); what to send, how to sign it, what the
  // answer gives later steps and what its errors mean were written into the
  // step by the projection (`connectorSpec`), and the keys are this side's own
  // `CONN_<CONNECTOR>_<FIELD>` variables (src/lib/workflows/connector-action).
  // Each input is a value or a reference to the run's data, resolved here.
  registerActionHandler("connector_action", async (config, ctx) => {
    const spec = (config as any).connectorSpec as ConnectorSpec | undefined;
    const declared = (config as any).inputs && typeof (config as any).inputs === "object" ? (config as any).inputs : {};
    const inputs: Record<string, unknown> = {};
    for (const [name, ref] of Object.entries(declared as Record<string, unknown>)) {
      const v = _resolveRef(ref, ctx);
      inputs[name] = v instanceof Date ? v.toISOString() : v;
    }
    const result: any = await runConnectorAction(spec, String((config as any).action || ""), inputs,
      { timeoutMs: Number((config as any).timeoutMs ?? 30_000) || 30_000 });
    if (result.skipped) return result;
    if (!result.ok) return { error: result.error, status: result.status, ok: false, said: result.said, fix: result.fix };
    return result;
  });

  registerActionHandler("http_call", async (config, ctx) => {
    if (!config.url) return null;
    try {
      // Resolve template refs inside url/body/headers. Without this a workflow
      // author writing `body: {file_url: "{{fileUrl}}"}` shipped the literal
      // moustache string to the endpoint (the sidecar 500'd on a non-URL).
      // One-level deep walk: strings go through _resolveRef, objects/arrays
      // recurse.
      const resolveDeep = (v: unknown): unknown => {
        if (typeof v === "string") return _resolveRef(v, ctx);
        if (Array.isArray(v)) return v.map(resolveDeep);
        if (v && typeof v === "object") {
          const out: Record<string, unknown> = {};
          for (const [k, vv] of Object.entries(v as Record<string, unknown>)) out[k] = resolveDeep(vv);
          return out;
        }
        return v;
      };
      const resolvedUrl = resolveDeep(config.url) as string;
      const resolvedBody = config.body ? resolveDeep(config.body) : undefined;
      // Merge author-supplied headers with the JSON default so the
      // `headers` config surface stops being a placebo field
      // (workflow-audit contract-alignment #9).
      const authorHeaders =
        (config as any).headers && typeof (config as any).headers === "object"
          ? (resolveDeep((config as any).headers) as Record<string, string>)
          : {};
      // FORM FIELDS WHEN THE SERVICE TAKES THEM. Stripe and many older APIs
      // read `application/x-www-form-urlencoded`, not JSON; the step says so
      // with `encoding: "form"` (its documentation said so first).
      const asForm = String((config as any).encoding || "json") === "form";
      const headers: Record<string, string> = {
        "Content-Type": asForm ? "application/x-www-form-urlencoded" : "application/json",
        ...authorHeaders,
      };
      let url = String(resolvedUrl);
      // THE CALL IS SIGNED WITH A SECRET NAMED, NEVER WRITTEN. `auth.secretRef`
      // is the NAME of a variable the environment holds (declared on an
      // integration's `secretRefs`); the value goes into the request and
      // nowhere else — not a variable, not the log. Templates cannot reach
      // the environment, so this is the only way a key enters a call.
      const auth = (config as any).auth;
      let sentBody = resolvedBody;
      let method = String(config.method || "GET");
      // MEWS SIGNS IN THE BODY. Its Connector API takes no header: every call
      // is a POST whose JSON carries `ClientToken`, `AccessToken` and `Client`,
      // to a host that differs between the demo and live environments. The
      // step names the provider and the path — and, when the application
      // serves several hotels, the property (`auth.property`, a template to
      // its id, enterprise id or name). The runtime adds the rest: the
      // organisation's client token, and the property's own access token,
      // opened here from `forge_mews_properties` and nowhere else (src/lib/mews).
      // A step that calls a Mews host directly is signed the same way, on the
      // property's host: Mews reads no header, so its old `secretRef` bearer
      // could never have been accepted (forge-v3's Case Management apps,
      // 2026-11-03), and a token belongs to one environment.
      const MEWS_HOST = /^https:\/\/api\.mews(-demo)?\.com(?=\/|$)/;
      if ((auth && typeof auth === "object" && String(auth.provider || "") === "mews") || MEWS_HOST.test(url)) {
        const mews: any = await import("../mews");
        const ref = auth && typeof auth === "object" && auth.property ? _resolveRef(String(auth.property), ctx) : undefined;
        let creds: any;
        try {
          creds = await mews.credentialsFor(ref);
        } catch (err) {
          return { error: String((err as Error)?.message || err), status: 0, ok: false };
        }
        url = url.startsWith("/") ? creds.host + url : url.replace(MEWS_HOST, creds.host);
        sentBody = mews.signedBody(sentBody, creds);
        method = "POST";
      } else if (auth && typeof auth === "object" && auth.secretRef) {
        const name = String(auth.secretRef);
        const value = process.env[name];
        if (!value) {
          // NOT CONNECTED IS NOT ALWAYS A FAILURE. A step the process can do
          // without (DITANS's e-signature request, 2026-11-19: "DOCUSIGN_API_KEY
          // is not set" stopped every offer on Test) says what the person is
          // told instead: the call is skipped, the run goes on, and the
          // sentence comes back as the run's notice (engine.ts noticesOf).
          const instead = (config as any).ifNotConnected;
          if (typeof instead === "string" && instead.trim()) {
            return { skipped: true, connected: false, ok: false, status: 0, notice: String(resolveDeep(instead)) };
          }
          return { error: `${name} is not set in this environment`, status: 0, ok: false };
        }
        const where = String(auth.in || "bearer");
        if (where === "header") headers[String(auth.name || "X-API-Key")] = value;
        else if (where === "basic") headers["Authorization"] = `Basic ${Buffer.from(value).toString("base64")}`;
        else if (where === "query") url += `${url.includes("?") ? "&" : "?"}${encodeURIComponent(String(auth.name || "key"))}=${encodeURIComponent(value)}`;
        else headers["Authorization"] = `Bearer ${value}`;
      }
      // 30 s ceiling — a hung endpoint used to hang the whole workflow run
      // indefinitely. AbortSignal.timeout is a Node 18+/browser built-in.
      const controller = new AbortController();
      const timeoutMs = Number((config as any).timeoutMs ?? 30_000) || 30_000;
      const timeout = setTimeout(() => controller.abort(), timeoutMs);
      const res = await fetch(url, {
        method,
        headers,
        body: sentBody === undefined ? undefined
          : asForm && sentBody && typeof sentBody === "object"
            ? new URLSearchParams(Object.entries(sentBody as Record<string, unknown>)
                .map(([k, v]) => [k, typeof v === "string" ? v : JSON.stringify(v)])).toString()
            : JSON.stringify(sentBody),
        signal: controller.signal,
      });
      clearTimeout(timeout);
      // Response headers as a plain object so the contract-declared
      // `headers` output can be promoted. Body is best-effort JSON; falls
      // back to text so a non-JSON response doesn't crash the node.
      const respHeaders: Record<string, string> = {};
      res.headers.forEach((v, k) => { respHeaders[k] = v; });
      let body: unknown;
      const contentType = res.headers.get("content-type") || "";
      body = contentType.includes("application/json")
        ? await res.json().catch(() => null)
        : await res.text().catch(() => null);
      return {
        status: res.status,
        ok: res.ok,
        body,
        headers: respHeaders,
        // Legacy top-level echo of the JSON body so pre-fix workflows that
        // bound {{node.output.someField}} still resolve.
        ...(body && typeof body === "object" && !Array.isArray(body) ? body : {}),
      };
    } catch (err) { console.warn("[workflow] http_call failed:", err); return { error: String(err) }; }
  });

  // Real notification — persists an in-app notification row (queryable via
  // /api/notifications, displayable with ActivityFeed/Banner/List). Config keys
  // (all support {{var}} refs): title|subject, message|body, to|userId, toRole|
  // assigneeRole, type, entityId.
  // ─── Payments ────────────────────────────────────────────────────────
  // The run never holds a card: `create_checkout` opens a hosted page and
  // the run's end sends the person there (`config.redirect: "{{checkout.url}}"`);
  // the provider's signed event — or the stand-in's page — settles it.
  registerActionHandler("create_checkout", async (config, ctx) => {
    try {
      const pay = await import("../payments");
      const cfg = config as any;
      const currency = String(_resolveRef(cfg.currency, ctx) ?? "").toUpperCase() || (await pay.currencyOf());
      const items = Array.isArray(cfg.lineItems) ? (_resolveValueMap({ x: cfg.lineItems }, ctx) as any).x : null;
      const lines = Array.isArray(items) ? items.map((li: any) => ({ name: String(li?.name ?? "Item"),
        amountMinor: pay.toMinor(Number(li?.amount ?? 0), currency), quantity: Math.max(1, Number(li?.quantity ?? 1)) })) : [];
      const amountMajor = lines.length ? lines.reduce((s: number, li: any) => s + (li.amountMinor * li.quantity), 0) / (pay.toMinor(1, currency) || 1)
        : Number(_resolveRef(cfg.amount, ctx) ?? 0);
      const amountMinor = lines.length ? lines.reduce((s: number, li: any) => s + li.amountMinor * li.quantity, 0) : pay.toMinor(amountMajor, currency);
      if (!(amountMinor > 0)) return { error: "create_checkout: the amount is not above zero" };
      const ref = cfg.reference && typeof cfg.reference === "object" ? _resolveValueMap(cfg.reference, ctx) as any : {};
      const origin = String((ctx.variables as any).__origin ?? process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/$/, "");
      const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
      // A PAGE OF THIS APP, never an address: "/x" is appended to the app's own origin.
      const inApp = (p: unknown, fallback: string) => { const v = String(p ?? ""); return v.startsWith("/") && !v.startsWith("//") ? v : fallback; };
      const successPath = inApp(_resolveRef(cfg.successPage, ctx), "/");
      const cancelPath = inApp(_resolveRef(cfg.cancelPage, ctx), successPath);
      // THE PAYER'S GATEWAY: by the currency they pay in and, when the request
      // said, where they are (`payments/routing.ts`).
      const country = (ctx.variables as any).__country ? String((ctx.variables as any).__country) : null;
      // A GATEWAY THE PAYER CHOSE ("Pay later with Tamara"): the step names it.
      const named = cfg.provider ? String(_resolveRef(cfg.provider, ctx) ?? "").trim().toLowerCase() : "";
      const { adapter, secrets, live, notice } = await pay.gatewayFor({ currency, country, ...(named ? { provider: named } : {}) });
      const user = (ctx as any)?.user;
      const paymentId = await pay.ledgerInsert({ provider: adapter.provider, provider_ref: null, amount_minor: amountMinor, currency,
        entity: ref?.entity ? String(ref.entity) : null, entity_id: ref?.id != null ? String(ref.id) : null,
        actor_id: user?.id ? String(user.id) : null, description: cfg.description ? String(_resolveRef(cfg.description, ctx) ?? "") : null,
        success_url: `${origin}${base}${successPath}`, cancel_url: `${origin}${base}${cancelPath}`,
        metadata: { workflow: String((ctx as any)?.workflowId ?? ""), ...(ref?.entity ? { entity: String(ref.entity) } : {}), ...(ref?.id != null ? { entityId: String(ref.id) } : {}) } });
      const out = await adapter.createCheckout({ paymentId, amountMinor, currency, description: cfg.description ? String(_resolveRef(cfg.description, ctx) ?? "") : undefined,
        lineItems: lines.length ? lines : undefined, customerEmail: cfg.customerEmail ? String(_resolveRef(cfg.customerEmail, ctx) ?? "") : (user?.email ? String(user.email) : undefined),
        customerName: cfg.customerName ? String(_resolveRef(cfg.customerName, ctx) ?? "") : (user?.name ? String(user.name) : undefined),
        customerPhone: cfg.customerPhone ? String(_resolveRef(cfg.customerPhone, ctx) ?? "") : (user?.phone ? String(user.phone) : undefined),
        locale: cfg.locale ? String(_resolveRef(cfg.locale, ctx) ?? "") : undefined,
        // BACK THROUGH THE APP, WHICH ASKS THE GATEWAY: the return confirms the
        // payment (and captures PayPal's) before the person reaches the page.
        successUrl: `${origin}${base}/api/pay/return?payment=${paymentId}`, cancelUrl: `${origin}${base}/api/pay/return?payment=${paymentId}&cancelled=1`,
        metadata: { paymentId, ...(ref?.entity ? { entity: String(ref.entity) } : {}), ...(ref?.id != null ? { entityId: String(ref.id) } : {}) },
        transfer: cfg.transfer && typeof cfg.transfer === "object" ? _resolveValueMap(cfg.transfer, ctx) as any : undefined }, secrets, origin);
      await pay.ledgerSet(paymentId, { provider_ref: out.providerRef });
      return { url: out.url, sessionId: out.sessionId, paymentId, provider: adapter.provider, amount: amountMajor, currency, live,
        ...(notice ? { notice, standIn: true } : {}) };
    } catch (err) {
      // The live app without its gateway's keys says so in the payer's words.
      if ((err as Error)?.name === "PaymentsNotReady") return { error: (err as Error).message };
      console.error("[workflow] create_checkout failed:", err);
      return { error: String(err) };
    }
  });

  registerActionHandler("refund_payment", async (config, ctx) => {
    try {
      const pay = await import("../payments");
      const id = String(_resolveRef((config as any).paymentId, ctx) ?? "");
      const row = id ? await pay.ledgerGet(id) : null;
      if (!row) return { error: `refund_payment: no payment '${id}' on the ledger` };
      if (row.status !== "succeeded" && row.status !== "partially_refunded") return { error: `refund_payment: the payment is ${row.status}, not paid` };
      // A PART THAT CANNOT BE READ IS NOT THE WHOLE. A step that names an
      // amount and resolved none (a missing field, 0, text) refused nothing
      // before: no amount sent is every gateway's "refund it all".
      const named = (config as any).amount != null && String((config as any).amount).trim() !== "";
      let partMinor: number | undefined;
      if (named) {
        const amount = Number(_resolveRef((config as any).amount, ctx));
        if (!Number.isFinite(amount) || amount <= 0) return { error: `refund_payment: the amount to refund is not a number above zero (${String((config as any).amount)})` };
        partMinor = pay.toMinor(amount, row.currency);
      }
      const already = Number((row.metadata as any)?.refundedMinor ?? 0);
      const left = Number(row.amount_minor) - already;
      if (!(left > 0)) return { error: "refund_payment: the payment is refunded in full already" };
      if (partMinor != null && partMinor > left) return { error: `refund_payment: only ${pay.toMajor(left, row.currency)} ${row.currency} of the payment is left to refund` };
      // REFUNDED WHERE IT WAS PAID: the gateway that took it, with its own keys.
      const adapter = pay.ADAPTERS[row.provider] ?? pay.ADAPTERS.stand_in;
      const secrets = row.provider === "stand_in" ? { secret: "" } : await pay.secretsFor(row.provider);
      if (!secrets) return { error: `refund_payment: ${row.provider}'s keys are not set here` };
      const out = await adapter.refund({ providerRef: String(row.provider_ref), amountMinor: partMinor,
        currency: row.currency, metadata: row.metadata ?? {}, idempotencyKey: `refund-${row.id}-${already}-${partMinor ?? "all"}` }, secrets);
      if (row.provider === "stand_in" || out.status === "succeeded" || out.status === "pending") {
        await pay.ledgerSet(row.id, { metadata: { refundedMinor: already + (partMinor ?? left) } });
      }
      if (row.provider === "stand_in" || out.status === "succeeded") {
        const slug = pay.gateways().find((g: any) => g.provider === row.provider)?.integration ?? String(row.metadata?.integration ?? row.provider);
        // This refund, by the gateway's id: the ledger adds the refunds up.
        await pay.settle(slug, { type: "refund.succeeded", providerRef: String(row.provider_ref),
          paymentId: row.id, amountMinor: partMinor ?? left, currency: row.currency, metadata: { refundId: String(out.refundId) } });
      }
      return { refundId: out.refundId, status: out.status, paymentId: row.id };
    } catch (err) {
      console.error("[workflow] refund_payment failed:", err);
      return { error: String(err) };
    }
  });

  registerActionHandler("payment_status", async (config, ctx) => {
    try {
      const pay = await import("../payments");
      const id = String(_resolveRef((config as any).paymentId, ctx) ?? "");
      const row = id ? await pay.ledgerGet(id) : null;
      if (!row) return { error: `payment_status: no payment '${id}' on the ledger`, status: "unknown" };
      return { status: row.status, amount: pay.toMajor(Number(row.amount_minor), row.currency), currency: row.currency,
        providerRef: row.provider_ref, provider: row.provider, entity: row.entity, entityId: row.entity_id };
    } catch (err) {
      return { error: String(err), status: "unknown" };
    }
  });

  registerActionHandler("connect_account", async (config, ctx) => {
    try {
      const pay = await import("../payments");
      const { adapter, secrets, live, notice } = await pay.adapterFor();
      const ref = (config as any).reference && typeof (config as any).reference === "object" ? _resolveValueMap((config as any).reference, ctx) as any : {};
      const origin = String((ctx.variables as any).__origin ?? process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/$/, "");
      const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
      const returnPath = String(_resolveRef((config as any).returnPage, ctx) ?? "/");
      if (!live || !adapter.connect) {
        return { accountRef: `standin_acct_${String(ref?.id ?? "payee")}`, onboardingUrl: `${origin}${base}${returnPath}?onboarded=standin`,
          standIn: true, notice: notice ?? `${adapter.provider} cannot onboard payees; a stand-in account was recorded.` };
      }
      const account = await adapter.connect.createAccount({ reference: `${ref?.entity ?? ""}:${ref?.id ?? ""}` }, secrets);
      const link = await adapter.connect.onboardingLink({ accountRef: account.accountRef, returnUrl: `${origin}${base}${returnPath}?onboarded=1`,
        refreshUrl: `${origin}${base}${returnPath}?onboarding=again` }, secrets);
      return { accountRef: account.accountRef, onboardingUrl: link.url, provider: adapter.provider };
    } catch (err) {
      console.error("[workflow] connect_account failed:", err);
      return { error: String(err) };
    }
  });

  // ─── A card kept to charge later ──────────────────────────────────────
  // `save_payment_method` opens the gateway's page where the payer types the
  // card (the run's end redirects to `{{<step>.url}}`); the return — or the
  // gateway's event — keeps it as the record's card on file and tells the
  // application `<integration>.payment_method.saved`. `charge_payment_method`
  // charges it with the payer away; its outcome is also told as a checkout's
  // (`payment.succeeded` / `payment.failed`). The run never sees the card.
  const _cardRecord = (cfg: any, ctx: any) => {
    const ref = cfg.reference && typeof cfg.reference === "object" ? _resolveValueMap(cfg.reference, ctx) as any : {};
    return { entity: ref?.entity ? String(ref.entity) : null, entityId: ref?.id != null && String(ref.id) !== "" ? String(ref.id) : null };
  };
  registerActionHandler("save_payment_method", async (config, ctx) => {
    try {
      const methods = await import("../payments/methods");
      const cfg = config as any;
      const { entity, entityId } = _cardRecord(cfg, ctx);
      if (!entity || !entityId) return { error: "save_payment_method: name the record the card is for (reference: {entity, id})" };
      const origin = String((ctx.variables as any).__origin ?? process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/$/, "");
      const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
      const inApp = (p: unknown, fallback: string) => { const v = String(p ?? ""); return v.startsWith("/") && !v.startsWith("//") ? v : fallback; };
      const successPath = inApp(_resolveRef(cfg.successPage, ctx), "/");
      const cancelPath = inApp(_resolveRef(cfg.cancelPage, ctx), successPath);
      const user = (ctx as any)?.user;
      const named = cfg.provider ? String(_resolveRef(cfg.provider, ctx) ?? "").trim().toLowerCase() : "";
      const out = await methods.startSave({ entity, entityId, actorId: user?.id ? String(user.id) : null,
        customerEmail: cfg.customerEmail ? String(_resolveRef(cfg.customerEmail, ctx) ?? "") : (user?.email ? String(user.email) : undefined),
        customerName: cfg.customerName ? String(_resolveRef(cfg.customerName, ctx) ?? "") : (user?.name ? String(user.name) : undefined),
        currency: cfg.currency ? String(_resolveRef(cfg.currency, ctx) ?? "").toUpperCase() || undefined : undefined,
        country: (ctx.variables as any).__country ? String((ctx.variables as any).__country) : null,
        ...(named ? { provider: named } : {}),
        origin, successUrl: `${origin}${base}${successPath}`, cancelUrl: `${origin}${base}${cancelPath}` });
      return { url: out.url, methodId: out.methodId, provider: out.provider, live: out.live,
        ...(out.notice ? { notice: out.notice, standIn: true } : {}) };
    } catch (err) {
      if ((err as Error)?.name === "PaymentsNotReady") return { error: (err as Error).message };
      console.error("[workflow] save_payment_method failed:", err);
      return { error: String((err as Error)?.message ?? err) };
    }
  });

  registerActionHandler("charge_payment_method", async (config, ctx) => {
    try {
      const pay = await import("../payments");
      const methods = await import("../payments/methods");
      const cfg = config as any;
      const methodId = cfg.methodId != null ? String(_resolveRef(cfg.methodId, ctx) ?? "").trim() : "";
      const { entity, entityId } = _cardRecord(cfg, ctx);
      if (!methodId && (!entity || !entityId)) return { error: "charge_payment_method: name the card (methodId) or the record whose card it is (reference: {entity, id})" };
      const currency = String(_resolveRef(cfg.currency, ctx) ?? "").toUpperCase() || (await pay.currencyOf());
      // AN AMOUNT THAT CANNOT BE READ IS NOT CHARGED: no "whole" to fall back to.
      const amount = Number(_resolveRef(cfg.amount, ctx));
      if (!Number.isFinite(amount) || amount <= 0) return { error: `charge_payment_method: the amount is not a number above zero (${String(cfg.amount)})` };
      const amountMinor = pay.toMinor(amount, currency);
      const forRef = cfg.for && typeof cfg.for === "object" ? _resolveValueMap(cfg.for, ctx) as any : {};
      const user = (ctx as any)?.user;
      const key = cfg.idempotencyKey != null ? String(_resolveRef(cfg.idempotencyKey, ctx) ?? "").trim() : "";
      const out = await methods.chargeMethod({ methodId: methodId || undefined, entity, entityId, amountMinor, currency,
        description: cfg.description ? String(_resolveRef(cfg.description, ctx) ?? "") : null,
        forEntity: forRef?.entity ? String(forRef.entity) : null, forId: forRef?.id != null ? String(forRef.id) : null,
        actorId: user?.id ? String(user.id) : null, workflowId: String((ctx as any)?.workflowId ?? ""), ...(key ? { key } : {}) });
      return { ...out };
    } catch (err) {
      if ((err as Error)?.name === "PaymentsNotReady") return { error: (err as Error).message };
      console.error("[workflow] charge_payment_method failed:", err);
      return { error: String((err as Error)?.message ?? err) };
    }
  });

  registerActionHandler("remove_payment_method", async (config, ctx) => {
    try {
      const methods = await import("../payments/methods");
      const cfg = config as any;
      const methodId = cfg.methodId != null ? String(_resolveRef(cfg.methodId, ctx) ?? "").trim() : "";
      const { entity, entityId } = _cardRecord(cfg, ctx);
      if (!methodId && (!entity || !entityId)) return { error: "remove_payment_method: name the card (methodId) or the record whose card it is (reference: {entity, id})" };
      return await methods.removeMethod({ methodId: methodId || undefined, entity, entityId });
    } catch (err) {
      console.error("[workflow] remove_payment_method failed:", err);
      return { error: String((err as Error)?.message ?? err) };
    }
  });

  registerActionHandler("send_notification", async (config, ctx) => {
    let title = String(_resolveRef((config as any).title ?? (config as any).subject ?? "Notification", ctx) ?? "Notification");
    let message = String(_resolveRef((config as any).message ?? (config as any).body ?? "", ctx) ?? "");
    // `recipient` is what the step author writes ("{{tool.ownerId}}"); it was
    // not read, so every such notification was stored for nobody.
    const who = (config as any).to ?? (config as any).userId ?? (config as any).recipient
      ?? (config as any).recipientId ?? (config as any).recipientUserId ?? null;
    const userId = _resolveRef(who, ctx);
    // THE ROLE MAY BE WORKED OUT (CARES, 2026-11-24): the stage a case enters
    // names whose decision it waits for — `{{if stage = "gm_decision" then
    // "GeneralManager" else …}}` — and was stored as that text, for nobody.
    const roleRaw = (config as any).toRole ?? (config as any).assigneeRole ?? (config as any).recipientRole ?? null;
    const roleOut = roleRaw == null ? null : _resolveRef(roleRaw, ctx);
    const role = roleOut == null || String(roleOut).trim() === "" ? null : String(roleOut).trim();
    // THE APPLICATION'S SAY (`src/lib/app-hooks/messages.ts`): a message its
    // staff switched off is not sent — not to the bell, not by email — and the
    // process goes on; one they reworded goes out in the new words, read
    // against this step's values like the definition's own.
    const step = messageStepOf(config, ctx);
    if (step) {
      const tuned = await askTuneMessage({ ...step, channel: "notification",
        recipientUserId: userId != null && String(userId).trim() !== "" && !Array.isArray(userId) ? String(userId) : null,
        recipientEmail: null });
      if (tuned?.off) return { sent: false, skipped: true, channel: "", notificationId: null, notice: TURNED_OFF_NOTICE };
      const newTitle = wordsOf(tuned?.title) ?? wordsOf(tuned?.subject);
      if (newTitle) title = String(_resolveRef(newTitle, ctx) ?? title);
      const newBody = wordsOf(tuned?.body);
      if (newBody) message = String(_resolveRef(newBody, ctx) ?? message);
    }
    // THE NEAREST PEOPLE: `nearest: { entity: "Driver", from: "{{ride.pickupLocation}}", limit: 5, maxKm: 15 }` alerts the
    // on-duty people of that kind closest to a place, from the live fleet (the phones that are sharing a position right now).
    // Whoever has gone quiet for `maxAgeSeconds` (two minutes by default) is not near, whatever their last position was.
    const near = (config as any).nearest;
    let nearIds: string[] | null = null;
    let nearNotice: string | undefined;
    if (near && typeof near === "object") {
      try {
        const { fleetOnDuty } = await import("@/lib/tracking/hub");
        const { fleetKey } = await import("@/lib/tracking/rules");
        const { whoIsNear } = await import("@/lib/tracking/nearest");
        const kind = String(near.entity ?? "").trim();
        const duty = kind ? fleetOnDuty(fleetKey(kind)).map((m) => ({ id: m.id, who: m.who, lat: m.lat, lng: m.lng, at: m.heardAt })) : [];
        const out = whoIsNear(near, _resolveRef(near.from, ctx), duty);
        nearIds = out.userIds;
        nearNotice = out.notice;
      } catch (e) { nearNotice = `could not look for who is near: ${e instanceof Error ? e.message : String(e)}`; }
    }
    const type = String((config as any).notificationType ?? (config as any).type ?? "info");
    const entityId = _resolveRef((config as any).entityId ?? null, ctx);
    // WHERE IT OPENS: the address of the record it is about, filled when the
    // definition was written (`record_links.notification_link`). Stored only
    // where the table has the column — an app not yet brought up to date
    // keeps its notifications rather than failing the insert.
    const linkRaw = (config as any).link ? _resolveRef((config as any).link, ctx) : null;
    const link = typeof linkRaw === "string" && linkRaw.startsWith("/") && !linkRaw.includes("{{") ? linkRaw : null;
    const table = (schema as any).forgeNotifications;
    let notificationId: string | null = null;
    // one in-app notification for each person it goes to (the bell shows it), or one for the role / nobody in particular
    const people: Array<string | null> = nearIds ? nearIds : [userId ? String(userId) : null];
    if (table) {
      for (const person of people) {
        try {
          const inserted: any = await (db as any).insert(table).values({
            title, message, userId: person,
            role: nearIds ? null : (role ? String(role) : null), type, entityId: entityId ? String(entityId) : null, read: false,
            ...(link && "link" in table ? { link } : {}),
          }).returning();
          const row = Array.isArray(inserted) ? inserted[0] : inserted;
          notificationId = notificationId ?? row?.id ?? null;
        } catch (e) { console.warn("[workflow] send_notification persist failed:", e); }
      }
    }
    // TO THE PERSON'S DEVICES TOO, when the step says `push` and the
    // application sends it: signed with its own keys, reaching every device
    // they subscribed. Said when it could not (no device, no keys).
    const channels = Array.isArray((config as any).channels) ? (config as any).channels.map(String) : ["in_app"];
    let pushed: { sent: number; pruned: number; notice?: string } | null = null;
    if (channels.includes("push") && !(nearIds && nearIds.length === 0)) {
      try {
        const { sendPush } = await import("@/lib/push");
        const ttl = Number((config as any).ttlSeconds);
        pushed = await sendPush(nearIds ? { userIds: nearIds } : { userIds: userId ? [String(userId)] : [], role: role ? String(role) : undefined },
                                { title, body: message, link, ...(ttl > 0 ? { ttl } : {}) });
      } catch (e) { pushed = { sent: 0, pruned: 0, notice: `push failed: ${e instanceof Error ? e.message : String(e)}` }; }
    }
    // BY EMAIL TOO, when the step says `email` (CARES, 2026-11-24: approvers and
    // requesters heard of a case only from the bell, and testers read that as
    // "email is not implemented"). The person's own address, or the address of
    // every login in the role, through the application's declared mail service
    // and under the test version's rules — `send_email` decides both. The bell
    // already holds the notification, so the message is not kept a second time.
    let emailed: { sent: number; held: number; notice?: string } | null = null;
    if (channels.includes("email") && !(nearIds && nearIds.length === 0)) {
      emailed = { sent: 0, held: 0 };
      // the nearest people when the step looked for them, else the person or the role
      const addresses = nearIds
        ? [...new Set((await Promise.all(nearIds.map((id) => notificationAddresses(id, null)))).flat())]
        : await notificationAddresses(userId ? String(userId) : null, role ? String(role) : null);
      const originRaw = (ctx.variables as any).__origin ?? process.env.NEXT_PUBLIC_APP_URL ?? process.env.NEXTAUTH_URL ?? "";
      const origin = String(originRaw).replace(/\/$/, "");
      const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
      const href = link && origin ? `${origin}${base}${link}` : "";
      const mail = getActionHandler("send_email");
      if (!addresses.length) emailed.notice = "nobody to email: no login with an address for this notification";
      for (const to of addresses) {
        const out: any = mail ? await mail({ actionType: "send_email", to, subject: title,
          body: `${message}${href ? `</p><p><a href="${href}">Open it</a>` : ""}`, __private: true, __notification: true,
          __mailType: "notification", __mailVars: { content: String(message ?? ""), ...(href ? { link: String(href) } : {}) }, __notificationStep: step, __recipientUserId: nearIds ? null : userId ?? null } as any, ctx).catch((e: unknown) => ({ sent: false, notice: String(e) })) : { sent: false };
        if (out?.sent) emailed.sent += 1;
        else { emailed.held += 1; emailed.notice = out?.notice ?? emailed.notice; }
      }
    }
    // Contract-declared `notificationId` — was always null before.
    const by = ["in_app", ...(pushed && pushed.sent > 0 ? ["push"] : []), ...(emailed && emailed.sent > 0 ? ["email"] : [])];
    return { sent: nearIds ? nearIds.length > 0 : true, channel: by.join("+"), notificationId,
             ...(pushed ? { pushed: pushed.sent, pushNotice: pushed.notice } : {}),
             ...(emailed ? { emailed: emailed.sent, ...(emailed.notice ? { emailNotice: emailed.notice } : {}) } : {}),
             ...(nearIds ? { nearby: nearIds.length } : {}), ...(nearNotice ? { notice: nearNotice } : {}) };
  });

  // Real email. THE APPLICATION KNOWS WHICH SERVICE IT IS MEANT TO SEND
  // THROUGH: `src/lib/integrations/connected.ts` is projected from the
  // Blueprint's `integrations` (the owner chose it in conversation) and names
  // the provider plus the NAME of the variable that carries its credential.
  //
  //   1. The declared service, when one is declared — SMTP via nodemailer,
  //      Microsoft 365 through Microsoft Graph, or Resend over HTTP.
  //   2. No declaration: whichever credential the environment happens to hold
  //      (SMTP first, then Microsoft Graph, then Resend), which is how every
  //      app built before the declaration existed keeps working.
  //   3. NOTHING CONNECTED, OR THE SEND FAILED: the message is persisted as an
  //      in-app notification so it is not lost, and the step returns
  //      `sent: false` with a `notice` saying so in words an owner can act on.
  //      It used to return `{sent: true, channel: "in_app"}` here, so a
  //      workflow that never emailed anybody reported a completed run — the
  //      "the confirmation email never came" that no screen explained.
  // Credentials resolved via getSecret() so admins can override env from the
  // /settings/integrations UI without restarting the app.
  registerActionHandler("send_email", async (config, ctx) => {
    let to = String(_resolveRef((config as any).to ?? (config as any).email ?? "", ctx) ?? "");
    let subject = String(_resolveRef((config as any).subject ?? (config as any).title ?? "", ctx) ?? "");
    let body = String(_resolveRef((config as any).body ?? (config as any).message ?? (config as any).html ?? "", ctx) ?? "");
    // THE FILES A MESSAGE CARRIES (CARES, 18 Nov 2026): an invoice or a receipt kept on a record goes with the
    // e-mail itself, because a link to the app's files asks the reader to sign in, which a guest cannot do.
    // `attachments` names stored files by id (a list, or ids separated by commas); a file that cannot be read
    // is left off, and the step's notice says so.
    // A file named as `{ fileId, cid }` is a picture the body shows in place
    // (`<img src="cid:logo">`): the cid travels with it to the provider.
    const attachIds: { id: string; cid?: string }[] = (() => {
      const raw = _resolveRef((config as any).attachments ?? "", ctx);
      const list: unknown[] = Array.isArray(raw) ? raw : String(raw ?? "").split(",");
      const seen = new Map<string, { id: string; cid?: string }>();
      for (const x of list as any[]) {
        const id = String((x && typeof x === "object" ? (x.fileId ?? x.id) : x) ?? "").trim();
        const cid = x && typeof x === "object" && x.cid ? String(x.cid).trim() : "";
        if (id && !seen.has(id)) seen.set(id, cid ? { id, cid } : { id });
      }
      return Array.from(seen.values()).slice(0, 10);
    })();
    const attached: { filename: string; content: Buffer; contentType: string; cid?: string }[] = [];
    const unreadable: string[] = [];
    if (attachIds.length) {
      const { loadFile } = await import("@/lib/storage");
      for (const { id, cid } of attachIds) {
        const f = await loadFile(id).catch(() => null);
        if (f) attached.push({ filename: f.filename, content: f.buffer, contentType: f.contentType, ...(cid ? { cid } : {}) });
        else unreadable.push(id);
      }
    }
    const attachNotice = unreadable.length
      ? `${unreadable.length} attachment${unreadable.length === 1 ? "" : "s"} could not be read and ${unreadable.length === 1 ? "was" : "were"} left off`
      : undefined;
    // When the generator only supplied `recipientRole` (the common case for
    // planner-emitted "email the admin when X" workflows), the config carries
    // no `to` and every provider path used to fall through to the in-app
    // notification while still returning `{sent:true, channel:"email"}` — a
    // silent lie. Resolve role → user.email once here (same pattern as
    // _resolveAssignee) so genuine email sends work; still fall through to
    // the in-app persist if no matching user exists, but surface it in the
    // return value so downstream nodes/audits can see nothing was actually
    // emailed.
    if (!to) {
      const roleRef = (config as any).recipientRole ?? (config as any).toRole ?? (config as any).assigneeRole;
      const role = roleRef ? String(_resolveRef(roleRef, ctx) ?? "") : "";
      // EVERY ACTIVE LOGIN IN THE ROLE, whichever column holds it: the SQL here
      // read `users.role` only, so an application whose logins keep the role in
      // `account_type` found nobody — CARES's exception mail to the CFO said
      // "no email address could be worked out" (2026-11-24).
      if (role) to = (await notificationAddresses(null, role)).join(",");
    }
    // THE APPLICATION'S SAY (`src/lib/app-hooks/messages.ts`), asked only for
    // a process's own step: off is not sent and the process goes on; new
    // words are read against this step's values. The email a notification
    // carries was asked about as that notification, and is not asked again.
    const step = messageStepOf(config, ctx);
    if (step) {
      const addresses = to.split(",").map((s) => s.trim()).filter(Boolean);
      const whoRef = (config as any).userId ?? (config as any).recipientId ?? (config as any).recipientUserId ?? null;
      const who = whoRef == null ? null : _resolveRef(whoRef, ctx);
      const tuned = await askTuneMessage({ ...step, channel: "email",
        recipientUserId: who != null && String(who).trim() !== "" && !Array.isArray(who) ? String(who) : null,
        recipientEmail: addresses.length === 1 ? addresses[0] : null });
      if (tuned?.off) return { sent: false, skipped: true, channel: "", notice: TURNED_OFF_NOTICE };
      const newSubject = wordsOf(tuned?.subject) ?? wordsOf(tuned?.title);
      if (newSubject) subject = String(_resolveRef(newSubject, ctx) ?? subject);
      const newBody = wordsOf(tuned?.body);
      if (newBody) body = String(_resolveRef(newBody, ctx) ?? body);
    }
    // THE TEST VERSION EMAILS ONLY THE ORGANISATION'S OWN PEOPLE. Published
    // to Test, the app carries FORGE_ENVIRONMENT=test and the members'
    // addresses; a message to anybody else is held back and saved as a
    // notification, so a tester never emails a real customer.
    let heldForTest = "";
    let testDropped = "";
    // A CODE TO THE PERSON'S OWN ADDRESS goes out on the test version too: it
    // is the tester's own sign-up, and held back no tester could ever verify
    // (DITANS QA DIT-005, 2026-11-05). Only the platform's sign-in routes set it.
    // AN INVITATION goes out on the test version too (invite_account): the
    // account was made for that address, and held back the person could never
    // set a password — testers could not add a member of staff (DITANS,
    // 2026-11-22; the owner chose to let invitations through).
    if (to && process.env.FORGE_ENVIRONMENT === "test" && !(config as any).toTheirOwnAddress && !(config as any).__invitation) {
      const allowed = String(process.env.FORGE_TEST_RECIPIENTS ?? "").toLowerCase().split(",")
        .map((s) => s.trim()).filter(Boolean);
      const recipients = to.toLowerCase().split(",").map((s) => s.trim()).filter(Boolean);
      // AND THE PEOPLE THIS APPLICATION INVITED (CARES, 2026-11-24): a tester the
      // administrator brought in got the invitation and then nothing else — every
      // approval, every decision held back. An address with an invitation on
      // record was given to the application by its own administrator.
      const rest = recipients.filter((r) => !allowed.includes(r));
      let invited = new Set<string>();
      if (rest.length) {
        try {
          const inv = (schema as any).forgeInvites;
          if (inv) {
            const rows: any[] = await (db as any).select().from(inv).where(inArray(inv.email, rest));
            invited = new Set(rows.map((r) => String(r.email ?? "").toLowerCase()));
          }
        } catch { invited = new Set(); }
      }
      const out = rest.filter((r) => !invited.has(r));
      const kept = recipients.filter((r) => !out.includes(r));
      if (out.length && !kept.length) {
        heldForTest = `This is the test version, which emails only your organisation's members and the people this application invited — the message to ${to} was not sent, and was saved as a notification instead.`;
      } else if (out.length) {
        // SOME OF A ROLE'S PEOPLE MAY BE EMAILED: the message goes to them, and the
        // others (demo or outside addresses) are left off rather than the whole message held.
        to = kept.join(",");
        testDropped = `The test version left ${out.join(", ")} off this email: it emails only your organisation's members and the people this application invited.`;
      }
    }
    const sendTo = heldForTest ? "" : to;
    const { getSecret } = await import("@/lib/integrations/resolver");
    const { connectedService } = await import("@/lib/integrations/connected");
    // THE CONNECTION CHOSEN FOR THE APP'S EMAIL (Settings → Connections) says which sender it is
    // (FORGE_EMAIL_PROVIDER), over what the Blueprint declared: an app that said Resend, whose organisation
    // connected its own mail server, sends through the mail server it was pointed at.
    const declaredMail = connectedService("send_email");
    const chosenMail = String(process.env.FORGE_EMAIL_PROVIDER ?? "").trim();
    const service = ["smtp", "msgraph", "resend"].includes(chosenMail) && declaredMail?.provider !== chosenMail
      ? { ...(declaredMail ?? { keys: [], liveKey: "", fromKey: "FORGE_EMAIL_FROM" }),
          provider: chosenMail, name: String(process.env.FORGE_EMAIL_PROVIDER_NAME ?? "") || chosenMail } as any
      : declaredMail;
    const ownFrom = await getSecret("resend", "FORGE_EMAIL_FROM");
    // NO ADDRESS SET, A MAILBOX SIGNED IN: a mail server sends as the account
    // it signed in, and refuses or rewrites any other sender — the stand-in
    // below never reached anyone through SMTP (DITANS's verification codes,
    // 2026-11-06). An SMTP user that is an address is the sender.
    const smtpUser = ownFrom ? "" : String((await getSecret("smtp", "SMTP_USER")) ?? "");
    const from = ownFrom || (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(smtpUser) ? smtpUser : "notifications@example.com");
    // The from-address an owner never set: the mail goes out from a stand-in,
    // which is the "it's sending from a weird address" complaint. Said once,
    // on a send that actually happened, rather than guessed at afterwards.
    const fromNotice = ownFrom || from === smtpUser
      ? undefined
      : `sent from ${from} — set FORGE_EMAIL_FROM to the address you want people to see`;
    const sentNotice = [fromNotice, attachNotice, testDropped].filter(Boolean).join("; ") || undefined;
    // THE APPLICATION'S LAYOUT (`src/lib/app-hooks/email.ts`): its name,
    // colours and footer around the words, asked once the words and the
    // recipients are settled. Nothing is laid out for a message held back.
    let html = plainHtml(body);
    let text: string | undefined;
    if (sendTo) {
      const kind: EmailKind = step ? "step" : (config as any).__notification ? "notification" : "platform";
      // the email a notification carries is laid out as that notification's step
      const fromStep = step ?? ((config as any).__notification ? (config as any).__notificationStep ?? null : null);
      const whoRef = (config as any).userId ?? (config as any).recipientId ?? (config as any).recipientUserId ?? (config as any).__recipientUserId ?? null;
      const who = whoRef == null ? null : _resolveRef(whoRef, ctx);
      // WHICH KIND OF EMAIL THIS IS, for the owner's design: the template a
      // step chose, the kind the platform said it was sending, or the kind of
      // sender. A kind the owner designed is laid out in that design even
      // where the application has its own layout; otherwise the application's
      // own layout is asked, and the design is the fallback.
      const chosen = String((config as any).template ?? "").trim();
      const mailKey = /^custom_[a-z0-9_]{1,40}$/.test(chosen) ? chosen
        : String((config as any).__mailType ?? "").trim() || (kind === "step" ? "workflow" : kind === "notification" ? "notification" : "platform");
      const designed = await designFor(mailKey);
      const mailVars = ((config as any).__mailVars && typeof (config as any).__mailVars === "object") ? (config as any).__mailVars : {};
      const appInfo = designed?.app ?? {};
      const byDesign = () => designed ? layoutDesigned(designed.design, mailKey, { to: sendTo, subject, body },
        { code: mailVars.code ? String(mailVars.code) : undefined, link: mailVars.link ? String(mailVars.link) : undefined,
          content: typeof mailVars.content === "string" ? mailVars.content : undefined }, appInfo) : null;
      const laid = (designed?.own ? byDesign() : null)
        ?? await askLayoutEmail({ to: sendTo, subject, body, kind, step: fromStep,
          recipientUserId: who != null && String(who).trim() !== "" && !Array.isArray(who) ? String(who) : null })
        ?? (designed && !designed.own ? byDesign() : null);
      if (laid) {
        if (wordsOf(laid.html)) html = String(laid.html);
        if (wordsOf(laid.text)) text = String(laid.text);
        if (wordsOf(laid.subject)) subject = String(laid.subject);
      }
    }

    // 1. SMTP: the declared provider, or an SMTP_HOST in the environment when
    //    nothing is declared. A DECLARED provider is never overridden by the
    //    other one's stray credential — the owner said which service sends.
    const smtpDeclared = service ? service.provider === "smtp" : true;
    const smtpHost = smtpDeclared ? await getSecret("smtp", "SMTP_HOST") : undefined;
    // A PROVIDER THAT WAS TRIED AND REFUSED is not a provider that was never
    // configured, and the notice must not say it was: an owner who has set
    // the credential would go looking for a setting that is already there.
    let refused = "";
    // 2. MICROSOFT 365 THROUGH MICROSOFT GRAPH: the declared provider, or all
    //    three of its keys in the environment when nothing is declared and no
    //    SMTP host is set. A Microsoft 365 mailbox can refuse SMTP sign-in
    //    outright (federated sign-in with an emailed code: `535 5.7.139`);
    //    Graph's application permission sends as the mailbox without signing
    //    in to it. It needs all three: a tenant and a client with no secret
    //    is a registration half made, and is said by name below.
    const graphDeclared = service ? service.provider === "msgraph" : !smtpHost;
    const graphKeys = ["MSGRAPH_TENANT_ID", "MSGRAPH_CLIENT_ID", "MSGRAPH_CLIENT_SECRET"] as const;
    const graphValues = graphDeclared
      ? await Promise.all(graphKeys.map(async (k) => String((await getSecret("msgraph", k)) ?? "").trim()))
      : [];
    const graphMissing = graphDeclared ? graphKeys.filter((_, i) => !graphValues[i]) : [];
    const graphReady = graphDeclared && graphMissing.length === 0;
    if (smtpHost && sendTo) {
      const port = Number((await getSecret("smtp", "SMTP_PORT")) || "587");
      const user = await getSecret("smtp", "SMTP_USER");
      const pass = await getSecret("smtp", "SMTP_PASSWORD");
      try {
        // Lazy import so a missing nodemailer install falls through to Resend
        // rather than breaking the build.
        const nm: any = await import(/* webpackIgnore: true */ "nodemailer");
        const transporter = nm.createTransport({
          host: smtpHost,
          port,
          secure: port === 465, // 465 = SSL, 587/25 = STARTTLS (nodemailer negotiates)
          auth: user && pass ? { user, pass } : undefined,
        });
        const info: any = await transporter.sendMail({ from, to: sendTo, subject, html, ...(text ? { text } : {}),
                                                       ...(attached.length ? { attachments: attached } : {}) });
        // Contract-declared `messageId`. nodemailer surfaces it as info.messageId.
        return { sent: true, channel: "smtp", messageId: info?.messageId ?? null, attached: attached.length, notice: sentNotice };
      } catch (e) {
        console.warn("[workflow] send_email: smtp failed:", e);
        refused = `${service?.name ?? "the mail server"} refused the message (${e instanceof Error ? e.message : String(e)})`;
        // Fall through to the fallback — do NOT try Resend after SMTP was
        // configured; the two are mutually exclusive.
      }
    } else if (graphReady && sendTo) {
      // THE SENDER IS A MAILBOX. Graph sends as `/users/{address}` (or, signed
      // in, as `/me`), so the address is read without Resend's sandbox default:
      // a message "from" onboarding@resend.dev would be refused by Microsoft as
      // a user that does not exist, and the owner told something less useful.
      const sender = String((await getSecret("msgraph", "FORGE_EMAIL_FROM")) ?? "").trim();
      // A REFRESH TOKEN MEANS ONE SIGNED-IN MAILBOX (delegated Mail.Send), for a
      // tenant whose administrator cannot consent to an application permission
      // (Microsoft 365 resold by GoDaddy); without one, the application's own
      // sign-in, unchanged. The issue time says which of it and the app's kept
      // copy is newer.
      const refreshToken = String((await getSecret("msgraph", "MSGRAPH_REFRESH_TOKEN")) ?? "").trim();
      const issuedRaw = String((await getSecret("msgraph", "MSGRAPH_REFRESH_TOKEN_ISSUED_AT")) ?? "").trim();
      const issued = /^\d+$/.test(issuedRaw) ? Number(issuedRaw) : Date.parse(issuedRaw);
      const out = await sendThroughGraph(
        { tenant: graphValues[0], clientId: graphValues[1], clientSecret: graphValues[2],
          ...(refreshToken ? { refreshToken, refreshIssuedAt: Number.isFinite(issued) ? issued : 0 } : {}) },
        { from: sender, to: sendTo, subject, html, files: attached, ...(service?.name ? { name: service.name } : {}) },
      );
      if (out.sent) {
        const notice = [attachNotice, testDropped].filter(Boolean).join("; ") || undefined;
        return { sent: true, channel: "msgraph", messageId: out.messageId, attached: attached.length, notice };
      }
      console.warn("[workflow] send_email: microsoft graph refused:", out.refused);
      refused = out.refused;
      // Falls through to the fallback — never on to Resend: the owner's
      // Microsoft 365 is the service that sends, or nothing does.
    } else {
      // 3. Resend — the declared provider, or the key the environment holds
      //    when nothing is declared and neither SMTP nor Graph is configured.
      const key = (!service || service.provider === "resend")
        ? await getSecret("resend", "RESEND_API_KEY")
        : undefined;
      if (key && sendTo) {
        try {
          const res = await fetch("https://api.resend.com/emails", {
            method: "POST",
            headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
            body: JSON.stringify({ from, to: sendTo, subject, html, ...(text ? { text } : {}),
                                   ...(attached.length ? { attachments: attached.map((f) => ({ filename: f.filename, content: f.content.toString("base64") })) } : {}) }),
          });
          if (res.ok) {
            const j: any = await res.json().catch(() => null);
            return { sent: true, channel: "email", messageId: j?.id ?? null, attached: attached.length, notice: sentNotice };
          }
          console.warn("[workflow] send_email: resend error", res.status);
          refused = `${service?.name ?? "Resend"} rejected the message (HTTP ${res.status})`;
        } catch (e) {
          console.warn("[workflow] send_email failed:", e);
          refused = `${service?.name ?? "Resend"} could not be reached (${e instanceof Error ? e.message : String(e)})`;
        }
      }
    }

    // 4. NOT SENT. The message is persisted so it is not lost, and the step
    // says which of the four reasons it was: no service is connected, the
    // connected service's credential is not set here, there was nobody to
    // send to, or the provider itself refused. `sent` is false for all four
    // — it used to be true, with `channel: "in_app"`, which is why an owner
    // could watch a workflow report success while no email existed.
    // A PRIVATE MESSAGE IS NEVER KEPT. A one-time set-up link (invite_account)
    // saved as a notification would sit in the database in plain text for
    // whoever reads notifications; unsent, it is simply not sent.
    const isPrivate = Boolean((config as any).__private);
    const table = (schema as any).forgeNotifications;
    if (table && !isPrivate) {
      try {
        await (db as any).insert(table).values({ title: subject || "Email", message: body, userId: null, role: null, type: "email", entityId: null, read: false });
      } catch { /* ignore */ }
    }
    // `notice` is what the owner reads. The engine collects every step's
    // notice onto the run, the dispatch shows them on the toast the person
    // who pressed the button is already looking at, and the wording says
    // what to do rather than naming an internal state.
    const notice = heldForTest
      ? heldForTest
      : refused
      ? `${refused} — nothing was sent, and the message was saved as a notification instead.`
      : !to
      ? "No email address could be worked out for this step, so nothing was sent — it was saved as a notification instead."
      : service
        ? `Email is set up to go through ${service.name}, but its credential (${service.provider === "msgraph" && graphMissing.length ? graphMissing.join(", ") : service.liveKey}) is not set in this environment — nothing was sent, and the message was saved as a notification instead.`
        : "No email service is connected to this application, so the email was not sent — it was saved as a notification instead. Ask Forge to connect one.";
    const said = isPrivate
      ? notice.replace(/,? and (?:the message )?was saved as a notification instead/, "").replace(/ — it was saved as a notification instead/, "")
      : notice;
    return {
      sent: false,
      channel: "in_app",
      // A0-7: `messageId` is contract-declared, so the path stays resolvable
      // on this branch too; null says no provider issued one.
      messageId: null,
      notice: said,
      warning: said,
    };
  });

  // invite_account — A LOGIN FOR SOMEONE ELSE. A process that brings a person
  // into the application in a role (DITANS operations inviting a member of
  // staff) used to stop at a record and an email saying "sign in with this
  // work email": there was no account to sign in to, and nothing a workflow
  // may write could make one, because a password is never a workflow's to
  // hold. Now the step makes the account itself, inactive, with a password
  // nobody knows, and emails a one-time link to the set-password page — the
  // one place an account gets a password besides sign-up. Only the link's
  // digest is kept (`forge_invites`), exactly as an organisation's member
  // invites and the owner's roster do.
  //
  //   config: { email, name?, role, subject?, body?, orgId?, orgRole? }
  //   output: { invited: true, userId, email } — or, for an address that
  //           already has a login, { invited: false, existing: true, userId }
  //           and nothing about that account changes.
  //
  // THE ROLE IS ONE THE APPLICATION DECLARES (`ROLES`, projected from the
  // Blueprint's roles); anything else is refused, never stored.
  registerActionHandler("invite_account", async (config, ctx) => {
    const cfg = config as Record<string, unknown>;
    const email = String(_resolveRef(cfg.email ?? cfg.to ?? "", ctx) ?? "").trim().toLowerCase();
    const name = String(_resolveRef(cfg.name ?? "", ctx) ?? "").trim() || email;
    const role = String(_resolveRef(cfg.role ?? "", ctx) ?? "").trim();
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return { error: `invite_account: ${email || "no email"} is not an email address`, invited: false };
    let roles: string[] = [];
    try { roles = ((await import("@/lib/account")) as any).ROLES ?? []; } catch { roles = []; }
    if (!role || !roles.includes(role)) {
      return { error: `invite_account: "${role}" is not one of this application's roles (${roles.join(", ") || "none declared"})`, invited: false };
    }
    const users = (schema as any).users;
    const invites = (schema as any).forgeInvites;
    if (!users || !invites) return { error: "invite_account: this application has no accounts table", invited: false };
    const roleColumn = "role" in users ? "role" : "accountType" in users ? "accountType" : null;
    if (!roleColumn) return { error: "invite_account: the accounts table carries no role", invited: false };

    const [existing] = await db.select().from(users).where(sql`lower(${users.email}) = ${email}`).limit(1);
    if (existing) return { invited: false, existing: true, userId: String((existing as any).id), email };

    const unusable = await (await import("bcryptjs")).default.hash(crypto.randomUUID(), 12);
    const row: Record<string, unknown> = { email, password: unusable, [roleColumn]: role };
    if ("name" in users) row.name = name;
    if ("isActive" in users) row.isActive = false;
    const orgId = String(_resolveRef(cfg.orgId ?? "", ctx) ?? "").trim();
    if (orgId && "activeOrgId" in users) row.activeOrgId = orgId;
    const [made] = await db.insert(users).values(row as any).onConflictDoNothing().returning();
    if (!made) return { error: "invite_account: the account could not be made", invited: false };

    const token = crypto.randomBytes(24).toString("base64url");
    const tokenHash = crypto.createHash("sha256").update(token, "utf8").digest("hex");
    const expiresAt = new Date(Date.now() + 7 * 86_400_000);
    const invite: Record<string, unknown> = { email, tokenHash, issue: crypto.randomUUID(), purpose: "invite", expiresAt, usedAt: null };
    if (orgId && "orgId" in invites) { invite.orgId = orgId; invite.role = String(_resolveRef(cfg.orgRole ?? role, ctx) ?? role); }
    await db.insert(invites).values(invite as any).onConflictDoUpdate({
      target: invites.email,
      set: { tokenHash, issue: invite.issue, expiresAt, usedAt: null, ...(invite.orgId ? { orgId: invite.orgId, role: invite.role } : {}) } as any,
    });

    const origin = String((ctx.variables as any).__origin ?? process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/$/, "");
    const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
    const link = `${origin}${base}/set-password?token=${token}`;
    const subject = String(_resolveRef(cfg.subject ?? "", ctx) ?? "").trim() || "Set up your account";
    const said = String(_resolveRef(cfg.body ?? cfg.message ?? "", ctx) ?? "").trim();
    // send_email puts the body inside one <p>: the link is its own paragraph.
    const body = `${said ? `${said}</p><p>` : ""}Choose your password here — the link works once, for 7 days:<br><a href="${link}">${link}</a>`;
    const mail = getActionHandler("send_email");
    const sent: any = mail ? await mail({ actionType: "send_email", to: email, subject, body, __private: true, __invitation: true,
      __mailType: "invite", __mailVars: { link, content: said || "You have been invited. Choose your password to set up your account — the link works once, for 7 days." } } as any, ctx).catch((e: unknown) => ({ sent: false, notice: String(e) })) : { sent: false };
    // NOT SENT IS SAID, never hidden: without a mail service the person has no
    // way in until the link reaches them, so the run's notices carry it.
    const notice = sent?.sent ? undefined
      : `${email} has an account now, but the email with their set-up link was not sent${sent?.notice ? `: ${String(sent.notice).replace(/\.$/, "")}` : ""}. The link was not kept anywhere.`;
    return { invited: true, userId: String((made as any).id), email, emailed: Boolean(sent?.sent), ...(notice ? { notice } : {}) };
  });

  // set_account_role — A PERSON'S ROLE, CHANGED BY THE PROCESS. The role a
  // login holds is the platform's (`users`), which no workflow may write, so
  // an administrator could invite someone in a role and never move them to
  // another (CARES Users & Roles, 2026-11-24). The step changes it to a role
  // the application declares and ends the person's open sessions, so the new
  // role — more access or less — holds from their next sign-in, never a
  // session later. Nobody changes their own role: the last administrator
  // could otherwise take themselves out.
  //
  //   config: { userId | email, role }
  //   output: { changed, userId, role, previous } — `changed: false` when the
  //           login already holds that role, and then nothing is touched.
  registerActionHandler("set_account_role", async (config, ctx) => {
    const cfg = config as Record<string, unknown>;
    const userId = String(_resolveRef(cfg.userId ?? cfg.user ?? "", ctx) ?? "").trim();
    const email = String(_resolveRef(cfg.email ?? "", ctx) ?? "").trim().toLowerCase();
    const role = String(_resolveRef(cfg.role ?? "", ctx) ?? "").trim();
    let roles: string[] = [];
    try { roles = ((await import("@/lib/account")) as any).ROLES ?? []; } catch { roles = []; }
    if (!role || !roles.includes(role)) {
      return { error: `set_account_role: "${role}" is not one of this application's roles (${roles.join(", ") || "none declared"})`, changed: false };
    }
    const users = (schema as any).users;
    if (!users) return { error: "set_account_role: this application has no accounts table", changed: false };
    const roleColumn = "role" in users ? "role" : "accountType" in users ? "accountType" : null;
    if (!roleColumn) return { error: "set_account_role: the accounts table carries no role", changed: false };
    if (!userId && !email) return { error: "set_account_role: name the person's `userId` or `email`", changed: false };
    const [row] = await db.select().from(users)
      .where(userId ? eq(users.id, userId) : sql`lower(${users.email}) = ${email}`).limit(1);
    if (!row) return { error: `set_account_role: there is no login for ${userId || email}`, changed: false };
    const id = String((row as any).id);
    const me = String(_resolveRef("$user.id", ctx) ?? "");
    if (me && me === id) return { error: "set_account_role: a person cannot change their own role", changed: false };
    const previous = String((row as any)[roleColumn] ?? "");
    if (previous === role) return { changed: false, userId: id, role, previous };
    const set: Record<string, unknown> = { [roleColumn]: role };
    if (roleColumn === "role" && "accountType" in users) set.accountType = role;
    if ("sessionVersion" in users) set.sessionVersion = sql`coalesce(${users.sessionVersion}, 0) + 1`;
    await db.update(users).set(set as any).where(eq(users.id, id));
    return { changed: true, userId: id, role, previous };
  });

  /** Whether this run's workflow is launched only by named roles: its launch
   *  roles (`launch-roles.ts`, projected from the pages it launches from) are a
   *  list naming at least one role and neither "*" (anyone) nor "@signed-in". */
  async function _launchRoles(ctx: WorkflowExecutionContext): Promise<string[] | null> {
    let launch: Record<string, string[] | null> = {};
    try { launch = ((await import("./launch-roles")) as any).LAUNCH_ROLES ?? {}; } catch { return null; }
    for (const key of [(ctx as any).workflowId, (ctx as any).workflowFlowId]) {
      const roles = key ? launch[String(key)] : undefined;
      if (Array.isArray(roles) && roles.length && !roles.includes("*") && !roles.includes("@signed-in")) return roles.map(String);
    }
    return null;
  }

  type _Principal = { id: string; role: string | null; email: string | null; activeOrgId: string | null; as: string };
  /** EVERY PERSON WHO PUSHED THIS RUN: who it runs as (`ctx.user`), who started
   *  a run that paused (`__user`, stored by the platform) and who sent the event
   *  that resumed it (`__resumedBy`, set by the bus). A step that changes access
   *  holds each of them to its rules (r19 review). Only platform keys are read. */
  function _principalsOf(ctx: WorkflowExecutionContext): _Principal[] {
    const out: _Principal[] = [];
    const add = (u: any, as: string) => {
      if (!u || typeof u !== "object" || u.id == null || String(u.id).trim() === "") return;
      const id = String(u.id).trim();
      if (out.some((p) => p.id === id)) return;
      out.push({ id, role: u.role == null ? null : String(u.role).trim(), email: u.email == null ? null : String(u.email),
                 activeOrgId: u.activeOrgId == null ? null : String(u.activeOrgId), as });
    };
    add((ctx as any).user, "the person running it");
    add((ctx.variables as any)?.__user, "the person who started it");
    add((ctx.variables as any)?.__resumedBy, "the person whose event resumed it");
    return out;
  }

  // set_account_access — A PERSON'S WAY IN, TURNED OFF OR ON BY THE PROCESS.
  // An administrator who deactivated a member of staff changed a record the
  // application keeps; the login — the platform's `users` row, which no
  // workflow may write — still signed in. The step switches the login itself
  // off (`isActive`) and ends its open sessions (`sessionVersion`), so the
  // person is out now and cannot sign in again; on again lets them back in.
  // `resetAuthenticator` clears the authenticator a person enrolled, so they
  // enrol again at their next sign-in (a lost phone, reset by someone else);
  // `endSessions` signs them out everywhere and changes nothing else. Nobody
  // does any of it to themselves.
  //
  // WHO MAY RUN IT. A workflow with no launch roles admits anybody signed in,
  // and with someone's password an authenticator reset is the whole way in
  // (r19 review). So the step holds its own line: a signed-in person only
  // where the workflow is launched from role-restricted pages (its launch
  // roles name roles — not "*" nor "@signed-in") or the step names
  // `allowedRoles` (and then their role must be in it); the application
  // itself — a scheduled run, a signed delivery — has no person and may. A run
  // a signed-out caller set going (`__anonymousCaller`: set only by the HTTP
  // routes, carried into what its changes start and into a run a signed-out
  // event resumes) is refused, whoever it continues as. Every person who pushed
  // the run — who it runs as, who started it, whose event resumed it — is held
  // to these rules, not only the first.
  //
  // WHOM IT MAY CHANGE (r19 review). Nobody changes themselves; with
  // `targetRoles` (or else `allowedRoles`) named, only a person holding one of
  // those roles; where the application serves organisations, a person who is
  // not on the platform changes only an active member of the organisation they
  // act in, and never someone holding a platform role. A scheduled run and a
  // signed delivery have no person and are held to none of this.
  //
  //   config: { userId | email, active?: boolean | template, resetAuthenticator?, endSessions?,
  //             allowedRoles?: string[], targetRoles?: string[] }
  //   output: { changed, userId, active, reset } — `changed: false` when the
  //           login already was what the step asks, and then nothing is touched.
  registerActionHandler("set_account_access", async (config, ctx) => {
    const cfg = config as Record<string, unknown>;
    const fail = (error: string) => ({ error: `set_account_access: ${error}`, changed: false });
    // WHO MAY NOT, OR WHOM NOT: a refusal, which fails the run (engine.ts) —
    // never a step the run goes on past. What the step was given wrong (no such
    // login, a value that is not true/false) stays an ordinary step error.
    const refuse = (error: string) => ({ error: `set_account_access: ${error}`, changed: false, refusedAccess: true });
    // true / false, written or worked out; undefined when the step leaves it alone
    const flag = (name: string): boolean | undefined | "bad" => {
      const raw = cfg[name];
      if (raw === undefined || raw === null || raw === "") return undefined;
      const v = typeof raw === "string" ? _resolveRef(raw, ctx) : raw;
      if (typeof v === "boolean") return v;
      const s = String(v ?? "").trim().toLowerCase();
      if (["true", "yes", "1", "on"].includes(s)) return true;
      if (["false", "no", "0", "off"].includes(s)) return false;
      return "bad";
    };
    const active = flag("active");
    const resetAsked = flag("resetAuthenticator");
    const endAsked = flag("endSessions");
    for (const [name, v] of [["active", active], ["resetAuthenticator", resetAsked], ["endSessions", endAsked]] as const) {
      if (v === "bad") return fail(`\`${name}\` is true or false; got ${JSON.stringify(cfg[name])}`);
    }
    if (active === undefined && resetAsked !== true && endAsked !== true) {
      return fail("say what changes — `active`, `resetAuthenticator` or `endSessions`");
    }
    // WHO PUSHED THE RUN: the platform's own keys only (`ctx.user`, `__user`,
    // `__resumedBy`) — never a variable a caller could set.
    if ((ctx.variables as any)?.__anonymousCaller) {
      return refuse("someone who is not signed in set this run going, and only a signed-in person or the application itself may change access");
    }
    const principals = _principalsOf(ctx);
    const listOf = (v: unknown) => Array.isArray(v) ? (v as unknown[]).map((r) => String(r).trim()).filter(Boolean) : [];
    const allowedRoles = listOf(cfg.allowedRoles);
    const targetRoles = listOf(cfg.targetRoles);
    const launch = principals.length && !allowedRoles.length ? await _launchRoles(ctx) : null;
    // ORGANISATIONS: each person is what they are IN THE ORGANISATION THEY ACT
    // IN — their role there, not the session's from another (r19 review).
    let tenancy: any = null;
    try { tenancy = await import("@/lib/tenancy"); await tenancy.policy(); } catch { tenancy = null; }
    const orgs = Boolean(tenancy?.tenancyOn?.());
    const onPlatform = new Map<string, boolean>();
    const orgOf = new Map<string, string | null>();
    if (orgs) {
      for (const p of principals) {
        const platform = Boolean(tenancy.isPlatformRole(p.role));
        onPlatform.set(p.id, platform);
        if (platform) continue;
        const r = await tenancy.resolve({ id: p.id, role: p.role, activeOrgId: p.activeOrgId });
        orgOf.set(p.id, r?.activeOrgId ? String(r.activeOrgId) : null);
        p.role = r?.role != null ? String(r.role) : null;
      }
    }
    for (const p of principals) {
      if (allowedRoles.length) {
        if (!allowedRoles.includes(p.role ?? "")) return refuse(`only ${allowedRoles.join(", ")} may change a person's access (${p.as} is ${p.role ?? "no role"})`);
      } else if (!launch) {
        return refuse("a person's access is changed only by a workflow launched from role-restricted pages, or a step that names `allowedRoles`");
      } else if (!launch.includes(p.role ?? "")) {
        return refuse(`only ${launch.join(", ")} may change a person's access (${p.as} is ${p.role ?? "no role"})`);
      }
    }
    const userId = String(_resolveRef(cfg.userId ?? cfg.user ?? "", ctx) ?? "").trim();
    const email = String(_resolveRef(cfg.email ?? "", ctx) ?? "").trim().toLowerCase();
    const users = (schema as any).users;
    if (!users) return fail("this application has no accounts table");
    if (!userId && !email) return fail("name the person's `userId` or `email`");
    if (active !== undefined && !("isActive" in users)) return fail("the accounts table carries no `isActive`");
    const [row] = await db.select().from(users)
      .where(userId ? eq(users.id, userId) : sql`lower(${users.email}) = ${email}`).limit(1);
    if (!row) return fail(`there is no login for ${userId || email}`);
    const id = String((row as any).id);
    if (principals.some((p) => p.id === id)) return refuse("a person cannot change their own access");
    // WHOM: a role the step names — `targetRoles`, else `allowedRoles`, else
    // the workflow's own launch roles — held by the person IN THE ORGANISATION
    // the actor acts in (their membership's role there), and only a member of
    // it; someone on the platform is changed only by someone on the platform.
    if (principals.length) {
      const baseRole = String((row as any).role ?? (row as any).accountType ?? "").trim() || null;
      const covers = targetRoles.length ? targetRoles : allowedRoles.length ? allowedRoles : (launch ?? []);
      const who = userId || email;
      let theirs: Array<{ orgId: string; role: string }> | null = null;
      for (const p of principals) {
        let targetRole = baseRole;
        if (orgs && !onPlatform.get(p.id)) {
          if (tenancy.isPlatformRole(baseRole)) return refuse(`${who} holds a platform role, which only a platform role may change`);
          const org = orgOf.get(p.id) ?? null;
          if (!org) return refuse(`${p.as} acts in no organisation`);
          // Read once, typed as never null: a target with no membership is an
          // empty list, so `member` is undefined and the step refuses below.
          const memberships: Array<{ orgId: string; role: string }> = theirs
            ?? (((await tenancy.membershipsOf(id)) ?? []) as Array<{ orgId: unknown; role: unknown }>)
              .map((m) => ({ orgId: String(m.orgId), role: String(m.role ?? "") }));
          theirs = memberships;
          const member = memberships.find((m) => m.orgId === org);
          if (!member) return refuse(`${who} is not a member of the organisation ${p.as} acts in`);
          targetRole = member.role || null;
        }
        if (covers.length && !covers.includes(targetRole ?? "")) {
          return refuse(`this step changes only ${covers.join(", ")}; ${who} is ${targetRole ?? "no role"}`);
        }
      }
    }
    const wasActive = "isActive" in users ? (row as any).isActive !== false : null;
    const set: Record<string, unknown> = {};
    let endSessions = endAsked === true;
    if (active === false && wasActive !== false) { set.isActive = false; endSessions = true; }
    if (active === true && wasActive === false) set.isActive = true;
    // The authenticator's columns, where the application keeps them.
    let reset = false;
    let notice: string | undefined;
    if (resetAsked === true) {
      if ("authenticatorSecret" in users) set.authenticatorSecret = null;
      if ("authenticatorOn" in users) set.authenticatorOn = false;
      if ("authenticatorBackupCodes" in users) set.authenticatorBackupCodes = [];
      if ("authenticatorLastStep" in users) set.authenticatorLastStep = null;
      reset = "authenticatorSecret" in users || "authenticatorOn" in users || "authenticatorBackupCodes" in users;
      if (reset) endSessions = true;
      else notice = "this application keeps no authenticator, so there was none to reset";
    }
    if (endSessions && "sessionVersion" in users) set.sessionVersion = sql`coalesce(${users.sessionVersion}, 0) + 1`;
    // A SESSION WITH A DEVICE ID IS ANSWERED BY THE DEVICE LIST, NOT THE VERSION
    // (`stillSignedIn` in sign-in-guard): a session minted since devices were
    // kept carries a `sid` and stays signed in while its id is listed. Bumping
    // the version alone left every such session open after "end sessions" and
    // after an authenticator reset (DITANS r19). The list is emptied too.
    if (endSessions && "signedInDevices" in users) set.signedInDevices = [];
    const nowActive = "isActive" in set ? Boolean(set.isActive) : wasActive;
    if (!Object.keys(set).length) {
      return { changed: false, userId: id, active: nowActive, reset: false, ...(notice ? { notice } : {}) };
    }
    await db.update(users).set(set as any).where(eq(users.id, id));
    return { changed: true, userId: id, active: nowActive, reset, ...(notice ? { notice } : {}) };
  });

  // custom — a design-time compute step. Evaluates config.expression (or code)
  // through the sandboxed FEEL-lite engine (safe: expressions only, no host
  // access) against the process variables, and stores the result in config.assignTo
  // when given. Empty / comment-only code returns { ran: false } but never crashes.
  registerActionHandler("custom", async (config, ctx) => {
    const c = config as Record<string, unknown>;
    const expr = (c.expression ?? c.code ?? c.script) as string | undefined;
    if (typeof expr !== "string" || !expr.trim() || expr.trim().startsWith("//")) {
      return { ran: false };
    }
    try {
      const result = evaluateExpression(expr, (ctx.variables ?? {}) as Record<string, unknown>);
      const target = (c.assignTo ?? c.outputVar) as string | undefined;
      if (target) ctx.variables[target] = result;
      // A0-3: the contract advertises an output named `value`; this returned
      // only `{ran, result}`. Both names are returned so neither the contract
      // nor any existing {{n.output.result}} reference breaks.
      // …AND `output`, the name every other step answers to. Med Tracker's
      // "Save Medicine" wrote `timeOfDay: {{compute_time_of_day.output}}`; the
      // formula was right, the name was not there, and the required column
      // got null (2026-09-29).
      return { ran: true, result, value: result, output: result };
    } catch (err) {
      console.warn("[workflow] custom expression failed:", err);
      return { ran: false, error: String(err) };
    }
  });

  // Generate a PDF (invoice / certificate / report) and store it. Config:
  // title, subtitle?, footer?, fields?: [{label, value(ref)}] OR record (a var
  // resolving to an object → its entries become fields), table?: {columns, rows}.
  // Returns { url, fileId } so a downstream step can save it or notify.
  registerActionHandler("generate_document", async (config, ctx) => {
    try {
      const c = config as Record<string, any>;
      const spec: any = {
        title: String(_resolveRef(c.title ?? "Document", ctx) ?? "Document"),
        subtitle: c.subtitle ? String(_resolveRef(c.subtitle, ctx)) : undefined,
        footer: c.footer ? String(_resolveRef(c.footer, ctx)) : undefined,
      };
      if (Array.isArray(c.fields)) {
        spec.fields = c.fields.map((f: any) => ({ label: f.label, value: _resolveRef(f.value, ctx) }));
      } else {
        const rec = _resolveRef(c.record ?? "{{input}}", ctx);
        if (rec && typeof rec === "object" && !Array.isArray(rec)) {
          spec.fields = Object.entries(rec as Record<string, unknown>).map(([k, v]) => ({ label: k, value: v }));
        }
      }
      if (c.table && Array.isArray(c.table.columns)) spec.table = c.table;

      const { buildPdf } = await import("@/lib/pdf");
      const bytes = await buildPdf(spec);
      const { saveFile } = await import("@/lib/storage");
      const saved = await saveFile({
        buffer: Buffer.from(bytes),
        filename: `${spec.title}.pdf`,
        contentType: "application/pdf",
        uploadedById: null,
        // The record's entity it is for, when the step says (`entity` or
        // `reference.entity`): a download is asked about that entity.
        entity: (() => {
          const e = _resolveRef(c.entity ?? c.reference?.entity ?? null, ctx);
          return e == null || String(e).trim() === "" || String(e).includes("{{") ? null : String(e).trim();
        })(),
      });
      return { generated: true, url: saved.url, fileId: saved.id };
    } catch (err) {
      console.warn("[workflow] generate_document failed:", err);
      return { generated: false, error: String(err) };
    }
  });

  // R3: emit_event — writes a durable forge_events row and kicks inline
  // processing (which starts event-triggered workflows + resumes
  // wait_for_event pauses). Payload values support {{refs}} exactly like
  // db_insert values. Non-fatal: a bus failure returns a warning, never
  // an {error} the engine would escalate.
  // NOTE: the string literal stays adjacent to registerActionHandler( —
  // services/workflow_node_contracts.py parses registrations with a regex.
  // The event carries the chain of processes behind it, as a record change
  // does (_announce): a process emitting what it listens for stops there.
  registerActionHandler("emit_event", (config, ctx) => makeEmitEventHandler({
    emit: async (type, opts) => {
      const { emitEventAndProcess } = await import("../events/bus");
      const workflowId = (ctx as any).workflowId || (ctx as any).workflow?.id || null;
      return emitEventAndProcess(type, { ...opts, payload: {
        ...(opts.payload ?? {}),
        // The run's own person goes on as the actor of what this event starts —
        // a process that emits is not a way to shed who was acting (r19 review).
        __actor: (ctx as any).user ?? null,
        [EVENT_CHAIN_VAR]: eventChainAfter(ctx.variables as Record<string, unknown>, workflowId),
        ...(!(ctx as any).user?.id && (ctx.variables as any)?.__anonymousCaller ? { __anonymousCaller: true } : {}),
      } });
    },
    resolveRef: (ref, c) => _resolveRef(ref, c as WorkflowExecutionContext),
    resolveMap: (map, c) => _resolveMap(map, c as WorkflowExecutionContext),
  })(config, ctx));

  // R3: wait_for_event is intercepted by engine.ts BEFORE handler
  // dispatch (it pauses the run through the human-task mechanism). This
  // registration exists only so the strict unknown-actionType guard never
  // fires if a custom caller dispatches the config directly.
  registerActionHandler("wait_for_event", async (config) => ({
    waiting: true,
    event: (config as { event?: unknown }).event ?? null,
  }));

  // Real AI handlers (Claude-backed, mock fallback when no ANTHROPIC_API_KEY).
  // ai_generate / ai_classify / ai_extract / ai_decide — see ./ai.ts.
  registerAIActions();

  // PaddleOCR sidecar handler — ocr_document. First-class OCR primitive for
  // banking / healthcare / doc-intelligence apps. See ./ocr.ts.
  registerOcrActions();
}

// ---------------------------------------------------------------------------
// What a business rule sets in motion
// ---------------------------------------------------------------------------

/**
 * A rule's `trigger_workflow` and `send_notification` used to be announced as
 * events nothing listened to, so "orders over 50,000 go to approval" saved the
 * order and started nothing. They run here, after the write they belong to:
 * the workflow starts with the record as its input, the notification is
 * stored for the app's notification bell.
 *
 * A workflow already started by a rule is not started again from inside its
 * own run — a rule whose workflow writes the same record would otherwise
 * start it forever.
 *
 * THE RECORD IS THE INPUT IT IS FOR. Its fields were spread into the input,
 * but a workflow reads its record by the name it declares — `consent`, `job`
 * — so DITANS's "consent withdrawn → delete-your-copies tasks" started its
 * workflow, which answered "needs consent", every time (wzml1sa6,
 * 2026-10-31). Given the record's table, the declared record input of that
 * table gets the record's id.
 */
const _startedByRule = new Set<string>();

async function _ruleRecordInputs(
  key: string, table: string | undefined, id: unknown,
): Promise<Record<string, unknown>> {
  if (!table || id === undefined || id === null || id === "") return {};
  await loadWorkflows();
  const out: Record<string, unknown> = {};
  for (const ri of workflowCache.get(key)?.recordInputs ?? []) {
    if (ri?.table === table) out[ri.name] = id;
  }
  return out;
}

export async function runRuleEffects(
  effects: Array<{ type: string; workflow?: string; message?: string }> | undefined,
  record: Record<string, unknown> | null | undefined,
  user?: WorkflowExecutionContext["user"],
  table?: string,
): Promise<void> {
  const rec: Record<string, unknown> = record && typeof record === "object" ? record : {};
  for (const eff of effects ?? []) {
    try {
      if (eff.type === "trigger_workflow" && eff.workflow) {
        const key = String(eff.workflow);
        if (_startedByRule.has(key)) {
          console.warn(`[rules] ${key} is already running from a rule — not started again`);
          continue;
        }
        _startedByRule.add(key);
        try {
          const run = await triggerWorkflow(
            key, { ...rec, record: rec, recordId: rec.id, ...(await _ruleRecordInputs(key, table, rec.id)) }, user);
          if (run.status === "failed") console.warn(`[rules] workflow ${key} started by a rule failed: ${run.error ?? ""}`);
        } finally {
          _startedByRule.delete(key);
        }
      } else if (eff.type === "send_notification" && eff.message) {
        if (!getActionHandler("send_notification")) registerDefaultActions();
        const handler = getActionHandler("send_notification");
        if (!handler) continue;
        const ctx = { input: rec, variables: { ...rec, ...(user ? { user } : {}) }, log: [], user } as any;
        await handler({ title: "Notification", message: eff.message, entityId: rec.id ?? null } as any, ctx);
      }
    } catch (e) {
      console.error(`[rules] rule side effect (${eff.type}) failed:`, e);
    }
  }
}

/** The effects the rules of a write asked for, run once the write has landed. */
async function _flushRuleEffects(ctx: any, row: unknown, table?: string): Promise<void> {
  const effects = ctx?.__ruleEffects;
  if (!effects || !effects.length) return;
  delete ctx.__ruleEffects;
  await runRuleEffects(effects, (row && typeof row === "object" ? row : {}) as Record<string, unknown>, ctx?.user,
                       table);
}

/**
 * Postgres-backed event bus — durable "when X happens, do Y".
 *
 * emitEvent(type, {entity, entityId, payload}) inserts a forge_events row.
 * processPendingEvents(limit) claims unprocessed rows (UPDATE … FOR UPDATE
 * SKIP LOCKED, oldest first — safe under concurrent serverless
 * invocations) and, per event:
 *
 *   1. dispatches every workflow whose `trigger: {kind:"event", event}`
 *      matches (findWorkflowsForEvent), and
 *   2. resumes any execution paused on a wait_for_event node awaiting
 *      that event (workflow_tasks rows with task_type='wait_for_event').
 *
 * Serverless-first: NO long-lived LISTEN/NOTIFY daemon. Processing runs
 * inline after each emit (not awaited by the writer, but held open on a host
 * that freezes after the reply — events/keep-alive.ts) and from the
 * /api/cron/tick sweeper, which retries anything the inline pass missed
 * (cold start crash, timeout).
 *
 * Every failure here is non-fatal — a bus outage must never fail the
 * write or workflow that emitted the event.
 */

import { db } from "@/db";
import { sql } from "drizzle-orm";
import {

  findWorkflowsForEvent,
  buildResumeInput,
  buildTimeoutResumeInput,
  WAITING_EVENT_VAR,
} from "./triggers";
import { buildTimerResumeInput, eventRunInput, eventChainRefusal, EVENT_CHAIN_VAR } from "./triggers";
import { keepRunning } from "./keep-alive";

/** The person a paused run was acting as, as the pause stored them. */
function _actorOf(pv: Record<string, unknown> | undefined): { id: string; role?: string; email?: string } | undefined {
  const u = pv?.__user;
  if (!u || typeof u !== "object") return undefined;
  const o = u as Record<string, unknown>;
  return o.id ? { ...o, id: String(o.id), role: o.role as string | undefined, email: o.email as string | undefined } : undefined;
}

export interface EmitOpts {
  entity?: string | null;
  entityId?: string | null;
  payload?: Record<string, unknown>;
  /** A key for one delivery of this event; a second emit with the same
   *  key is a duplicate and inserts nothing. */
  dedupeKey?: string;
}

export interface ForgeEventRow {
  id: string;
  type: string;
  entity: string | null;
  entity_id: string | null;
  payload: Record<string, unknown>;
}

function _rows(res: unknown): any[] {
  return Array.isArray(res) ? res : ((res as { rows?: any[] })?.rows ?? []);
}

/**
 * Insert one event row. Returns {id} or null when the table is missing
 * (older generated app) / the insert fails — never throws.
 */
export async function emitEvent(
  type: string,
  opts: EmitOpts = {},
): Promise<{ id: string } | { duplicate: true } | null> {
  const t = String(type ?? "").trim();
  if (!t) return null;
  try {
    const key = typeof opts.dedupeKey === "string" && opts.dedupeKey.trim() ? opts.dedupeKey.trim() : null;
    const res: any = await db.execute(sql`
      INSERT INTO forge_events (id, type, entity, entity_id, payload, created_at, dedupe_key)
      VALUES (
        gen_random_uuid(),
        ${t},
        ${opts.entity ?? null},
        ${opts.entityId ?? null},
        ${JSON.stringify(opts.payload ?? {})}::jsonb,
        NOW(),
        ${key}
      )
      ON CONFLICT (dedupe_key) DO NOTHING
      RETURNING id
    `);
    const row = _rows(res)[0];
    if (row?.id) return { id: String(row.id) };
    // A key the table has seen: the same delivery again, not a failure.
    return key ? { duplicate: true } : null;
  } catch (err) {
    // A TABLE FROM BEFORE `dedupe_key` (an app built earlier, its engine
    // brought current since): the column is added once and the event written,
    // not lost — a payment's outcome rides on this.
    const code = String((err as any)?.code ?? "");
    if ((code === "42703" || code === "42P10") && !_dedupeAdded) {
      _dedupeAdded = true;
      try {
        await db.execute(sql`ALTER TABLE forge_events ADD COLUMN IF NOT EXISTS dedupe_key text`);
        // As drizzle declares `.unique()`, by its name, so a later push finds it there.
        await db.execute(sql`DO $$ BEGIN
          ALTER TABLE forge_events ADD CONSTRAINT forge_events_dedupe_key_unique UNIQUE (dedupe_key);
        EXCEPTION WHEN duplicate_object OR duplicate_table THEN NULL; END $$`);
        return await emitEvent(type, opts);
      } catch (again) {
        console.warn(`[events] forge_events could not be given dedupe_key (non-fatal):`, again);
      }
    }
    console.warn(`[events] emitEvent(${t}) failed (non-fatal):`, err);
    return null;
  }
}

/** Added once per process at most; a second failure is reported, not retried. */
let _dedupeAdded = false;

/**
 * Emit + kick inline processing (fire-and-forget). The kick is
 * re-entrancy-guarded so an event emitted DURING processing (e.g. by an
 * emit_event node) schedules one more pass instead of stacking
 * concurrent loops; anything still missed is swept by /api/cron/tick.
 */
export async function emitEventAndProcess(
  type: string,
  opts: EmitOpts = {},
): Promise<{ id: string } | { duplicate: true } | null> {
  const row = await emitEvent(type, opts);
  if (row && "duplicate" in row) return row;
  if (row) {
    const work = _kickProcessing().catch((err) =>
      console.warn("[events] inline processing failed (cron will sweep):", err),
    );
    // A host that freezes the process after the reply (Vercel) is asked to
    // keep it running until this is done (events/keep-alive.ts).
    await keepRunning(work);
  }
  return row;
}

let _processing = false;
let _rerun = false;

async function _kickProcessing(): Promise<void> {
  if (_processing) {
    _rerun = true;
    return;
  }
  _processing = true;
  try {
    do {
      _rerun = false;
      await processPendingEvents();
    } while (_rerun);
  } finally {
    _processing = false;
  }
}

/**
 * Claim up to `limit` unprocessed events and dispatch them. Returns
 * {claimed, dispatched, resumed, errors}. Safe to call from anywhere —
 * the claim is atomic, so concurrent invocations split the backlog
 * instead of double-dispatching it.
 */
export async function processPendingEvents(limit = 50): Promise<{
  claimed: number;
  dispatched: number;
  resumed: number;
  errors: number;
}> {
  const out = { claimed: 0, dispatched: 0, resumed: 0, errors: 0 };

  let claimed: ForgeEventRow[] = [];
  try {
    const res: any = await db.execute(sql`
      UPDATE forge_events SET processed_at = NOW()
      WHERE id IN (
        SELECT id FROM forge_events
        WHERE processed_at IS NULL
        ORDER BY created_at
        LIMIT ${limit}
        FOR UPDATE SKIP LOCKED
      )
      RETURNING id, type, entity, entity_id, payload
    `);
    claimed = _rows(res) as ForgeEventRow[];
  } catch (err) {
    // Table missing (older app) or DB unavailable — non-fatal.
    console.warn("[events] processPendingEvents claim failed (non-fatal):", err);
    return out;
  }
  out.claimed = claimed.length;
  if (!claimed.length) return out;

  // Dynamic import mirrors event-registry.ts — avoids a static cycle
  // (workflows/index.ts registers the emit_event node, which imports us).
  let wfmod: typeof import("@/lib/workflows") | null = null;
  try {
    wfmod = await import("@/lib/workflows");
  } catch {
    console.warn("[events] workflow runtime unavailable — events claimed but not dispatched");
  }

  for (const evt of claimed) {
    try {
      if (wfmod) {
        out.dispatched += await _dispatchEvent(wfmod, evt);
        out.resumed += await _resumeWaiters(wfmod, evt);
      }
      // A held geofence action may have been waiting for exactly this event (a code verified, a manager's tap).
      if (!evt.type.startsWith("geofence.")) {
        try { await (await import("@/lib/geofence")).confirmationArrived(evt); }
        catch (err) { console.warn("[events] geofence release failed (non-fatal):", err); }
      }
    } catch (err) {
      out.errors += 1;
      const msg = err instanceof Error ? err.message : String(err);
      console.warn(`[events] dispatch failed for ${evt.type} (${evt.id}):`, err);
      try {
        await db.execute(sql`
          UPDATE forge_events SET error = ${msg.slice(0, 2000)} WHERE id = ${evt.id}::uuid
        `);
      } catch {
        /* observability write only — never escalate */
      }
    }
  }
  return out;
}

/** Start every workflow whose event trigger matches. Returns count started. */
async function _dispatchEvent(
  wfmod: typeof import("@/lib/workflows"),
  evt: ForgeEventRow,
): Promise<number> {
  const all = await wfmod.listWorkflows();
  const matching = findWorkflowsForEvent(all, evt.type);
  let started = 0;
  const stopped: string[] = [];
  for (const wf of matching) {
    const payload =
      evt.payload && typeof evt.payload === "object" ? evt.payload : {};
    // A process does not start from its own changes (events/triggers.ts).
    const refusal = eventChainRefusal((payload as Record<string, unknown>)[EVENT_CHAIN_VAR], String(wf.id));
    if (refusal) {
      console.warn(`[events] ${evt.type}: ${refusal}`);
      stopped.push(refusal);
      continue;
    }
    // THE APPLICATION REFUSED THIS ONE to the person who sent the event (the
    // event route asked `mayUse`, src/lib/app-hooks/access.ts): not started.
    const appRefused = (payload as Record<string, unknown>).__appRefused;
    if (Array.isArray(appRefused) && appRefused.map(String).includes(String(wf.id))) {
      stopped.push(`${wf.id} is not available to the person who sent ${evt.type}`);
      continue;
    }
    // A RUN AN EVENT STARTS IS THE APPLICATION REACTING, not the person who caused the event acting: it is marked, and its
    // steps read and write as the application. Scoped to the restaurant manager who pressed "ready", the dispatch step found no
    // drivers (a manager reaches none) and no driver was ever offered the order (Zomato, 2026-11-16).
    const input = { ...eventRunInput(evt), __byEvent: evt.type };
    // THE ACTOR IS THE BUS'S OWN KEY (`__actor`), set by the platform where the
    // event is put — the data engine, a run's record change or emit_event, the
    // event route from the session. `user` in a payload is data (r19 review).
    const actorRaw = (payload as { __actor?: { id?: unknown; role?: string; email?: string } | null }).__actor;
    const user = actorRaw && actorRaw.id != null ? { ...actorRaw, id: String(actorRaw.id) } as { id: string; role?: string; email?: string } : undefined;
    // triggerWorkflow persists a pending task itself if the run pauses.
    const result = await wfmod.triggerWorkflow(wf.id, input, user);
    started += 1;
    // A refused run is the rules saying no to this event — retrying it
    // asks the same question again. Only a run that broke is retried.
    if (result?.status === "failed" && !result.refused) {
      throw new Error(`workflow ${wf.id} failed: ${result.error ?? "unknown"}`);
    }
  }
  // Said on the event's own row, where someone asking "why did it not run"
  // looks; a dispatch failure (thrown above) writes the same column instead.
  if (stopped.length) {
    try {
      await db.execute(sql`
        UPDATE forge_events SET error = ${stopped.join("; ").slice(0, 2000)} WHERE id = ${evt.id}::uuid
      `);
    } catch {
      /* observability write only — never escalate */
    }
  }
  return started;
}

/**
 * Resume executions paused on a wait_for_event node awaiting this event.
 *
 * The pause was persisted through the SAME mechanism as human tasks
 * (persistPendingTask → workflow_tasks, task_type='wait_for_event',
 * process_variables carrying __waiting_event). Resume mirrors the
 * /api/workflows/[id]/execute resume path: stored process_variables +
 * completion markers → triggerWorkflow re-walks the graph, the T5
 * short-circuit replays completed nodes, and the walk continues past the
 * wait node with the event payload as its output.
 */
async function _resumeWaiters(
  wfmod: typeof import("@/lib/workflows"),
  evt: ForgeEventRow,
): Promise<number> {
  let waiters: Array<{
    id: string;
    workflow_id: string;
    node_id: string;
    process_variables: unknown;
  }> = [];
  try {
    const res: any = await db.execute(sql`
      SELECT id, workflow_id, node_id, process_variables
      FROM workflow_tasks
      WHERE status = 'pending'
        AND task_type = 'wait_for_event'
        AND process_variables->>${WAITING_EVENT_VAR} = ${evt.type}
      ORDER BY created_at
    `);
    waiters = _rows(res);
  } catch (err) {
    console.warn("[events] wait_for_event lookup failed (non-fatal):", err);
    return 0;
  }

  // THE APPLICATION REFUSED THESE to the person who sent the event (the event
  // route asked `mayUse` for every workflow the event starts or resumes,
  // src/lib/app-hooks/access.ts): their waiting runs stay waiting, for an
  // event someone else may send. A task names its workflow as it was started
  // (slug, name or FLOW id), so it is read back to the definition's slug.
  const payload0 = evt.payload && typeof evt.payload === "object" ? (evt.payload as Record<string, unknown>) : {};
  const refusedIds = Array.isArray(payload0.__appRefused) ? payload0.__appRefused.map(String) : [];
  let defs: Map<string, { id: string }> | null = null;
  if (refusedIds.length) {
    try { defs = (await wfmod.loadWorkflows()) as unknown as Map<string, { id: string }>; } catch { defs = null; }
  }

  let resumed = 0;
  for (const task of waiters) {
    if (refusedIds.length) {
      const slug = String(defs?.get(String(task.workflow_id))?.id ?? task.workflow_id);
      if (refusedIds.includes(slug) || refusedIds.includes(String(task.workflow_id))) {
        console.warn(`[events] ${evt.type}: ${slug} is not available to the person who sent it — its waiting run stays waiting`);
        continue;
      }
    }
    const pv =
      typeof task.process_variables === "string"
        ? JSON.parse(task.process_variables || "{}")
        : ((task.process_variables as Record<string, unknown>) ?? {});
    const payload =
      evt.payload && typeof evt.payload === "object" ? evt.payload : {};
    const input = buildResumeInput(pv, task.node_id, evt.type, payload);
    // A SIGNED-OUT SENDER PUSHES THE RUN ON AS NOBODY. The run continues as
    // its stored person (`__user`), but what it does next was set off by a
    // caller nobody signed in for: marked, so a step that changes who may
    // sign in (`set_account_access`) refuses it. A signed-in sender's event
    // clears a mark the pause carried only when the run has a person of its own.
    const anonymous = Boolean((payload as Record<string, unknown>).__anonymousCaller)
      || Boolean((pv as Record<string, unknown>).__anonymousCaller && !_actorOf(pv));
    if (anonymous) input.__anonymousCaller = true;
    else delete input.__anonymousCaller;
    // WHO PUSHED IT ON is recorded beside who it continues as: the run goes on
    // as its stored person, but with what the sender chose, so a step that
    // changes access checks the sender's role too (`__resumedBy`, the bus's own
    // key; r19 review). A sweep with no sender records nobody.
    const sender = (payload as { __actor?: { id?: unknown; role?: unknown; email?: unknown; activeOrgId?: unknown } | null }).__actor;
    input.__resumedBy = sender && sender.id != null
      ? { id: String(sender.id), role: sender.role == null ? null : String(sender.role), email: sender.email == null ? null : String(sender.email),
          activeOrgId: sender.activeOrgId == null ? null : String(sender.activeOrgId) }
      : null;

    // As whoever was running it when it paused (`__user`, stored at the pause).
    const result = await wfmod.triggerWorkflow(task.workflow_id, input, _actorOf(pv));
    // Mark the wait row completed regardless of downstream outcome —
    // matches the /execute route, which completes the task row after the
    // resume dispatch. A failed downstream run is the run's own failure.
    try {
      await db.execute(sql`
        UPDATE workflow_tasks
        SET status = 'completed',
            completed_at = NOW(),
            decision = ${"event:" + evt.type},
            response_data = ${JSON.stringify({ event: evt.type, eventId: evt.id })}
        WHERE id = ${task.id}::uuid
      `);
    } catch {
      // response_data column may not exist on older apps — retry minimal.
      try {
        await db.execute(sql`
          UPDATE workflow_tasks SET status = 'completed', completed_at = NOW()
          WHERE id = ${task.id}::uuid
        `);
      } catch (err2) {
        console.warn("[events] could not complete wait task:", err2);
      }
    }
    resumed += 1;
    if (result?.status === "failed" && !result.refused) {
      throw new Error(
        `resume of ${task.workflow_id} (task ${task.id}) failed: ${result.error ?? "unknown"}`,
      );
    }
  }
  return resumed;
}

/**
 * Resume executions whose wait_for_event timeout elapsed (task row still
 * pending, due_at in the past — due_at was set from the node's timeoutMs
 * at pause time). The wait node's cached output carries `timedOut: true`
 * and no event payload, so downstream Conditionals can branch onto the
 * escalation path. Called from the /api/cron/tick sweep; never throws.
 */
export async function resumeExpiredWaits(now: Date = new Date()): Promise<number> {
  let expired: Array<{
    id: string;
    workflow_id: string;
    node_id: string;
    process_variables: unknown;
  }> = [];
  try {
    const res: any = await db.execute(sql`
      SELECT id, workflow_id, node_id, task_type, process_variables
      FROM workflow_tasks
      WHERE status = 'pending'
        AND task_type IN ('wait_for_event', 'wait_timer')
        AND due_at IS NOT NULL
        AND due_at <= ${now.toISOString()}::timestamptz
      ORDER BY due_at
    `);
    expired = _rows(res);
  } catch (err) {
    console.warn("[events] expired-wait lookup failed (non-fatal):", err);
    return 0;
  }
  if (!expired.length) return 0;

  let wfmod: typeof import("@/lib/workflows") | null = null;
  try {
    wfmod = await import("@/lib/workflows");
  } catch {
    console.warn("[events] workflow runtime unavailable — expired waits left pending");
    return 0;
  }

  let resumed = 0;
  for (const task of expired) {
    try {
      const pv =
        typeof task.process_variables === "string"
          ? JSON.parse(task.process_variables || "{}")
          : ((task.process_variables as Record<string, unknown>) ?? {});
      const awaited = String(pv?.[WAITING_EVENT_VAR] ?? "");
      // A TIMER'S TIME CAME; AN EVENT'S WAIT RAN OUT. The first continues
      // as planned (`waited: true`), the second on its escalation branch
      // (`timedOut: true`).
      const timer = String((task as any).task_type ?? "") === "wait_timer";
      const input = timer
        ? buildTimerResumeInput(pv, task.node_id, now.toISOString())
        : buildTimeoutResumeInput(pv, task.node_id, awaited);

      // Complete the task row FIRST so a slow/failed resume can never
      // double-fire on the next sweep (mirrors the scheduler's
      // record-before-dispatch rule).
      try {
        await db.execute(sql`
          UPDATE workflow_tasks
          SET status = 'completed', completed_at = NOW(), decision = ${timer ? "elapsed" : "timeout"}
          WHERE id = ${task.id}::uuid AND status = 'pending'
        `);
      } catch (err) {
        console.warn("[events] could not complete expired wait task:", err);
        continue;
      }

      await wfmod.triggerWorkflow(task.workflow_id, input, _actorOf(pv));
      resumed += 1;
    } catch (err) {
      console.warn(`[events] timeout resume failed for task ${task.id}:`, err);
    }
  }
  return resumed;
}

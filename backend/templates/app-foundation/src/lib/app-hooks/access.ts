/**
 * THE APPLICATION'S OWN SAY OVER WHO MAY USE WHAT.
 *
 * Asked at the application's HTTP doors, for a signed-in person only, after
 * the platform's own checks (the roles a page declares, record ownership) have
 * let the request through:
 *
 *   /api/data/...                  every method — `{ kind: "entity", entity, table, op }`;
 *                                  `entity` is the name in the address, `table` its SQL table
 *   /api/workflows/[id]/execute    a run or a task completed — `{ kind: "workflow", workflowId, flowId }`;
 *                                  `workflowId` is the definition's slug, `flowId` its Blueprint id (`FLOW-012`) or null
 *
 *   /api/export/[entity], /api/read/[op], /api/events/stream (each event's entity),
 *   /api/files/... and /api/documents/pdf — `{ kind: "entity", …, op: "read" }` (an upload: "create")
 *
 * Two names are not entities of the application, for what belongs to none:
 *   entity "files"      (table "forge_files") — a stored file nobody linked to a record's entity
 *                       (a file uploaded with `entity`, or a generated document naming its record,
 *                       is asked about as THAT entity)
 *   entity "documents"  (table "documents")   — a PDF drawn from what the caller sends
 *
 * Not asked for a process's own steps, nor for the reads a page makes on the
 * server. Answer `true` to let it through, or `{ refused: "why" }` — the
 * caller gets 403 `{ error: why, code: "APP_REFUSED" }`. A hook that throws is
 * treated as `true`.
 *
 * This file is the APPLICATION'S, not the platform's: the platform writes this
 * default only where the application has none, and never replaces it.
 */
export type Actor = { id: string; email: string | null; role: string | null };

export type AccessAsk =
  | { kind: "entity"; entity: string; table: string; op: "read" | "create" | "update" | "delete" }
  | { kind: "workflow"; workflowId: string; flowId?: string | null };

export async function mayUse(actor: Actor, ask: AccessAsk): Promise<true | { refused: string }> {
  void actor;
  void ask;
  return true;
}

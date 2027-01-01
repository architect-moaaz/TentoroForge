/**
 * A STEP THAT NAMES AN ACTION IS ASKED BEFORE IT RUNS.
 *
 * The Blueprint lets a workflow step say which action of the permission
 * matrix it performs (`steps[].action`: approve, publish, assign); the
 * projection carries it on the node as `config.guard = { action, subject }`,
 * the subject being the key `src/lib/permissions.ts` files the record kind
 * (or the process) under. The person a step runs for is the one who started
 * the process, or — after it waited for someone — the one who completed that
 * task; a process's own run with nobody behind it (a schedule, an event) is
 * not a person's action and is never asked.
 *
 * Asked twice, for one reason: a refusal half-way through a run leaves the
 * steps before it done. The execute route asks for every guarded step a
 * person is about to perform BEFORE anything runs (`refusalAhead`); the
 * engine asks again at each step (`guardRefusal`), the floor for runs that
 * reach it some other way.
 *
 * Forge runtime — do not remove.
 */
import type { WorkflowDefinition, WorkflowNode } from "./types";

export type StepGuard = { action: string; subject: string };
/** Who a step runs for: a signed-in person's role, a signed-out visitor, or nobody. */
export type StepActor = { role: string | null | undefined; signedIn: boolean } | null;

const WAITS = new Set(["user_task", "approval", "assignment", "task_pool"]);

export function guardOf(node: WorkflowNode | undefined): StepGuard | null {
  const g = (node?.data?.config as { guard?: Partial<StepGuard> } | undefined)?.guard;
  return g && typeof g.action === "string" && g.action && typeof g.subject === "string" && g.subject
    ? { action: g.action, subject: g.subject } : null;
}

export function waitsForSomeone(node: WorkflowNode | undefined): boolean {
  return !!node && WAITS.has(String(node.type));
}

/** The refusal, in words, or null when the actor may do the step's action. */
export async function guardRefusal(guard: StepGuard | null, actor: StepActor, label = ""): Promise<string | null> {
  if (!guard || !actor) return null;
  let may = true;
  try {
    const perms: any = await import("../permissions");
    if (typeof perms?.can === "function") may = perms.can(actor.role, guard.action, guard.subject, { signedIn: actor.signedIn });
  } catch {
    // No matrix in this app (an older build): nothing was decided, so nothing is refused.
    return null;
  }
  if (may) return null;
  const what = label ? `${label}: ` : "";
  return `${what}your role may not ${guard.action.replace(/_/g, " ")} here.`;
}

/**
 * The guarded steps a person is about to perform: from `from` (the start, or
 * the task they are completing) along every path until a step that waits for
 * someone else. The step at `from` itself is included — it is the task.
 */
export function guardsAhead(workflow: WorkflowDefinition, from?: string | null): Array<{ node: WorkflowNode; guard: StepGuard }> {
  const nodes = workflow?.definition?.nodes ?? [];
  const edges = workflow?.definition?.edges ?? [];
  const start = from
    ? nodes.find((n) => n.id === from)
    : nodes.find((n) => n.type === "trigger" || n.data?.nodeType === "trigger");
  if (!start) return [];
  const out: Array<{ node: WorkflowNode; guard: StepGuard }> = [];
  const seen = new Set<string>();
  const queue: Array<{ node: WorkflowNode; first: boolean }> = [{ node: start, first: true }];
  while (queue.length) {
    const { node, first } = queue.shift()!;
    if (seen.has(node.id)) continue;
    seen.add(node.id);
    // The task being completed is this person's; a later wait is someone else's.
    if (!first && waitsForSomeone(node)) continue;
    const guard = guardOf(node);
    if (guard) out.push({ node, guard });
    for (const e of edges) {
      if (e.source !== node.id) continue;
      const next = nodes.find((n) => n.id === e.target);
      if (next) queue.push({ node: next, first: false });
    }
  }
  return out;
}

/** The first refusal among the steps ahead, or null when the actor may do them all. */
export async function refusalAhead(workflow: WorkflowDefinition, from: string | null | undefined, actor: StepActor): Promise<string | null> {
  for (const { node, guard } of guardsAhead(workflow, from)) {
    const why = await guardRefusal(guard, actor, String(node.data?.label ?? ""));
    if (why) return why;
  }
  return null;
}

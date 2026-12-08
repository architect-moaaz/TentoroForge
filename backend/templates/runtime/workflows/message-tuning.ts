/**
 * THE APPLICATION TUNES ITS AUTOMATED MESSAGES (`src/lib/app-hooks/messages.ts`).
 *
 * A message a process sends is the application's as much as the definition's:
 * its staff may switch one off or reword it, and that decision is the
 * application's own code, not the platform's. Before a `send_notification` or
 * `send_email` STEP sends, the engine asks the application's `tuneMessage`
 * which step this is — the workflow's id as the engine runs it (the
 * definition's slug, `ctx.workflowId`), the Blueprint's id for it (`FLOW-…`)
 * and the step's key (inside a `for_each`, the inner step's key) — and who it
 * goes to. What the platform sends on its own (a sign-in code, an invitation,
 * the email a notification carries) is never a step and is never asked.
 *
 * A hook that throws, or an application without one, sends the message as
 * written: the platform's default is "as the definition says".
 */
export type MessageChannel = "notification" | "email";

export type MessageStep = {
  workflowId: string;
  flowId: string | null;
  stepKey: string;
  loopStepKey: string | null;
};

export type MessageAsk = MessageStep & {
  channel: MessageChannel;
  recipientUserId: string | null;
  recipientEmail: string | null;
};

export type MessageTuning = { off?: boolean; title?: string; body?: string; subject?: string } | null;

/** What the step answers when the application switched its message off. */
export const TURNED_OFF_NOTICE = "turned off by the application";

/** The step a message is, or null for one the platform sends itself. */
export function messageStepOf(config: unknown, ctx: unknown): MessageStep | null {
  const c = (config ?? {}) as Record<string, unknown>;
  if (c.__private || c.__invitation) return null;
  const x = (ctx ?? {}) as { workflowId?: unknown; workflowFlowId?: unknown; workflow?: { id?: unknown } };
  const stepKey = String(c.__nodeId ?? "").trim();
  const workflowId = String(c.__workflowId ?? x.workflowId ?? x.workflow?.id ?? "").trim();
  if (!stepKey || !workflowId) return null;
  const flow = x.workflowFlowId == null ? "" : String(x.workflowFlowId).trim();
  const loop = c.__loopNodeId == null ? "" : String(c.__loopNodeId).trim();
  return { workflowId, flowId: flow || null, stepKey, loopStepKey: loop || null };
}

let _unreachable = false;

/** The application's answer, or null (send as written). Never throws. */
export async function askTuneMessage(ask: MessageAsk): Promise<MessageTuning> {
  let hooks: any;
  try {
    hooks = await import("@/lib/app-hooks/messages");
  } catch (err) {
    if (!_unreachable) {
      _unreachable = true;
      console.warn("[app-hooks] src/lib/app-hooks/messages.ts could not be loaded; messages go out as written:", err);
    }
    return null;
  }
  const tune = hooks?.tuneMessage;
  if (typeof tune !== "function") return null;
  try {
    const out = await tune(ask);
    return out && typeof out === "object" ? (out as MessageTuning) : null;
  } catch (err) {
    console.warn(`[app-hooks] tuneMessage threw for ${ask.workflowId}:${ask.stepKey}; the message goes out as written:`, err);
    return null;
  }
}

/** A replacement's text, or null when the application gave none. */
export function wordsOf(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value : null;
}

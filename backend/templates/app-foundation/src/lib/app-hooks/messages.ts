/**
 * THE APPLICATION'S SAY OVER ITS AUTOMATED MESSAGES.
 *
 * Every `send_notification` and `send_email` step a process runs asks here
 * before it sends. This file is the APPLICATION'S, not the platform's: the
 * platform writes this default only where the application has none, and never
 * replaces it — a refresh, a rebuild and a publish all leave it as it is.
 *
 *   ask.workflowId       the definition's `id` as the engine runs it — the slug
 *                        its file is named after (`approve-offer`), never the name
 *   ask.flowId           the Blueprint's id for the same workflow (`FLOW-012`), or null
 *   ask.stepKey          the step's key in that definition; inside a `for_each`,
 *                        the inner step's own key
 *   ask.loopStepKey      the `for_each` step it runs inside, or null
 *   ask.channel          "notification" (the bell, and its email when the step says so) or "email"
 *   ask.recipientUserId  the login it goes to, when the step names one
 *   ask.recipientEmail   the one address an email goes to (null for several, or a role)
 *
 * Answer null to send it as the definition says. `{ off: true }` skips it (the
 * step says so and the process goes on); `title`, `subject` and `body` replace
 * its words and are templates (`{{…}}`) read against the step's own values.
 * A hook that throws is treated as null.
 */
export type MessageAsk = {
  workflowId: string;
  stepKey: string;
  channel: "notification" | "email";
  recipientUserId: string | null;
  recipientEmail: string | null;
  flowId?: string | null;
  loopStepKey?: string | null;
};

export type MessageTuning = { off?: boolean; title?: string; body?: string; subject?: string } | null;

export async function tuneMessage(ask: MessageAsk): Promise<MessageTuning> {
  void ask;
  return null;
}

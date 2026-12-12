/**
 * THE APPLICATION'S SAY OVER HOW ITS EMAIL LOOKS.
 *
 * Every email the application sends passes here just before it goes: a
 * process's `send_email` step, the email a notification carries, and what the
 * platform sends on its own (a sign-in code, an invitation). This file is the
 * APPLICATION'S, not the platform's: the platform writes this default only
 * where the application has none, and never replaces it.
 *
 *   ask.to               the address(es) it goes to, separated by commas
 *   ask.subject          the subject as it will be sent
 *   ask.body             the message as written: text, or the simple HTML the
 *                        step or the platform wrote (paragraphs and links)
 *   ask.kind             "step"         — a process's own send_email step
 *                        "notification" — the email a notification carries
 *                        "platform"     — one the platform sends itself (a code, an invitation)
 *   ask.step             which workflow and step (as `tuneMessage` is told): the step itself, or
 *                        the notification step an email was carried by; null for the platform's own
 *   ask.recipientUserId  the login it goes to, when that is known
 *
 * Answer null to send it as written (the body inside one paragraph). `html`
 * replaces the whole message (put the body in it — a sign-in code lives
 * there); `text` is the plain-text version mail apps show when they do not
 * draw HTML; `subject` replaces the subject. A hook that throws is treated as
 * null.
 */
export type EmailAsk = {
  to: string;
  subject: string;
  body: string;
  kind: "step" | "notification" | "platform";
  step: { workflowId: string; flowId: string | null; stepKey: string; loopStepKey: string | null } | null;
  recipientUserId: string | null;
};

export type EmailLayout = { subject?: string; html?: string; text?: string } | null;

export async function layoutEmail(ask: EmailAsk): Promise<EmailLayout> {
  void ask;
  return null;
}

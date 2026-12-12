/**
 * THE APPLICATION LAYS OUT ITS EMAIL (`src/lib/app-hooks/email.ts`).
 *
 * The platform sent every message as `<p>${body}</p>`: a business's emails
 * carried none of its name, colours or footer, and the templates its staff
 * wrote for them were kept and never used (DITANS, 2026-12-12). How an email
 * looks is the application's, not the platform's, so `send_email` asks the
 * application's `layoutEmail` just before it sends — for a process's step,
 * for the email a notification carries, and for what the platform sends on
 * its own. A hook that throws, or an application without one, sends the
 * message as before.
 */
export type EmailKind = "step" | "notification" | "platform";

export type EmailAsk = {
  to: string;
  subject: string;
  body: string;
  kind: EmailKind;
  step: { workflowId: string; flowId: string | null; stepKey: string; loopStepKey: string | null } | null;
  recipientUserId: string | null;
};

export type EmailLayout = { subject?: string; html?: string; text?: string } | null;

let _unreachable = false;

/** The application's layout, or null (send as written). Never throws. */
export async function askLayoutEmail(ask: EmailAsk): Promise<EmailLayout> {
  let hooks: any;
  try {
    hooks = await import("@/lib/app-hooks/email");
  } catch (err) {
    if (!_unreachable) {
      _unreachable = true;
      console.warn("[app-hooks] src/lib/app-hooks/email.ts could not be loaded; email goes out as written:", err);
    }
    return null;
  }
  const lay = hooks?.layoutEmail;
  if (typeof lay !== "function") return null;
  try {
    const out = await lay(ask);
    return out && typeof out === "object" ? (out as EmailLayout) : null;
  } catch (err) {
    console.warn(`[app-hooks] layoutEmail threw (${ask.kind}); the email goes out as written:`, err);
    return null;
  }
}

/** The message as the platform has always sent it: the body in one paragraph. */
export function plainHtml(body: string): string {
  return `<p>${body}</p>`;
}

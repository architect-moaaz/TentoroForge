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
import { renderEmail, templateFor, type EmailDesign, type RenderedEmail } from "./email-design";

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

/**
 * THE OWNER'S DESIGN (Forge's email designer, Blueprint `emails`, projected
 * to `src/contracts/email-design.ts`). `key` is the kind of email: the
 * platform's own (`sign_in_code`, `invite`, …), `notification`, `workflow`,
 * or the `custom_…` template a step chose. `own`: the owner designed this
 * kind (it is laid out even where the application has its own `layoutEmail`);
 * otherwise the design is only the fallback for every kind.
 */
export async function designFor(key: string): Promise<{ design: EmailDesign; own: boolean; app: { name?: string; logo?: string } } | null> {
  let mod: any;
  try {
    mod = await import("@/contracts/email-design");
  } catch {
    return null;
  }
  const design: EmailDesign | null = mod?.EMAIL_DESIGN ?? null;
  if (!design) return null;
  const own = (design.templates || []).some((t) => t && t.key === key && t.on !== false);
  if (!own && !templateFor(design, key)) return null;
  // The application's name and logo, as the projection wrote them; a logo the
  // application serves itself is made a full address, since an email is read
  // far from the application.
  const app = (mod?.EMAIL_APP ?? {}) as { name?: string; logo?: string };
  const base = String(process.env.NEXTAUTH_URL || process.env.NEXT_PUBLIC_APP_URL || "").replace(/\/+$/, "");
  const logo = app.logo && app.logo.startsWith("/") ? (base ? base + app.logo : "") : (app.logo || "");
  return { design, own, app: { name: app.name || "", logo } };
}

/** `content`: the words for the designed layout when they differ from the
 *  plain message (the plain one spells out the link or the code the design
 *  draws as a button or a box). */
export type DesignVars = { code?: string; link?: string; content?: string; recipientName?: string; extra?: Record<string, string> };

/** Lay out one email in the owner's design. Never throws: null sends it as before. */
export function layoutDesigned(design: EmailDesign, key: string, ask: { to: string; subject: string; body: string },
                               vars: DesignVars, app: { name?: string; logo?: string }): RenderedEmail | null {
  try {
    const tpl = templateFor(design, key);
    if (!tpl) return null;
    const one = ask.to.split(",").map((s) => s.trim()).filter(Boolean);
    return renderEmail(design, tpl, {
      subject: ask.subject, content: vars.content ?? ask.body, code: vars.code, link: vars.link,
      appName: app.name, appLogo: app.logo,
      recipientEmail: one.length === 1 ? one[0] : "", recipientName: vars.recipientName, extra: vars.extra,
    });
  } catch (err) {
    console.warn(`[email-design] ${key} could not be laid out; it goes out as written:`, err);
    return null;
  }
}

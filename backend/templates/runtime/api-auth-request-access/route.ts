/**
 * Asking to be let in to this app — where somebody who signed in rightly, but
 * whom the app is not for, is sent (`lib/forge-door.ts`).
 *
 * GET  /api/auth/request-access?t=<ticket>
 * POST /api/auth/request-access?t=<ticket>   do=send | confirm (code) | ask (note)
 *
 * A PAGE OF ITS OWN, under /api/auth: every app leaves that open to somebody
 * signed out, so the page is there in every app, whatever its own pages and
 * middleware are. Plain HTML forms, no script. The ticket names the person who
 * just gave the right password or came from their provider; it lasts ten
 * minutes, and opens this page only.
 *
 * Forge runtime — do not remove.
 */
import { eq } from "drizzle-orm";
import { db } from "@/db";
import { users } from "@/db/schema/user";
import * as guard from "@/lib/sign-in-guard";
import { askToBeLetIn, door, type DoorState } from "@/lib/forge-door";
import { appName } from "@/lib/sign-in-rules";
import { apiPath } from "@/lib/api-path";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function page(title: string, body: string, status = 200): Response {
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>${esc(title)}</title><style>
:root{color-scheme:light dark;--bg:#f6f7f9;--card:#fff;--line:#d9dde3;--text:#15181d;--soft:#5b6470;--act:#15181d;--on:#fff;--bad:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#0f1114;--card:#181b20;--line:#2e333b;--text:#eef0f3;--soft:#a0a8b4;--act:#eef0f3;--on:#15181d;--bad:#ffb4ab}}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif}
main{width:100%;max-width:420px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:32px}
h1{font-size:22px;line-height:1.3;margin:0 0 8px}p{margin:0 0 16px;color:var(--soft)}b{color:var(--text);overflow-wrap:anywhere}
label{display:block;font-size:14px;font-weight:600;margin:0 0 6px}input,textarea{width:100%;padding:10px 12px;font:inherit;color:inherit;background:transparent;border:1px solid var(--line);border-radius:8px;margin:0 0 16px}
button{width:100%;padding:11px;font:inherit;font-weight:600;border:0;border-radius:8px;background:var(--act);color:var(--on);cursor:pointer}
button.quiet{background:none;color:var(--soft);font-weight:500;margin-top:8px}a{color:inherit}.bad{color:var(--bad)}form+form{margin-top:0}
:focus-visible{outline:2px solid var(--act);outline-offset:2px}</style></head><body><main>${body}</main></body></html>`, {
    status,
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'" },
  });
}

const app = () => appName() || "this app";
/** The same, where a sentence starts. */
const App = () => appName() || "This app";
const signInLink = (words: string) => `<p style="margin:16px 0 0"><a href="${esc(apiPath("/login"))}">${esc(words)}</a></p>`;
const problem = (words?: string) => (words ? `<p class="bad" role="alert">${esc(words)}</p>` : "");

function expired(): Response {
  return page("Sign in again", `<h1>Sign in again</h1><p>This page is only good for ten minutes after you sign in.</p>${signInLink("Go to sign in")}`, 410);
}

const askForm = (words: string) => `<form method="post"><input type="hidden" name="do" value="ask">
<label for="note">Why you need it (optional)</label><textarea id="note" name="note" rows="3" maxlength="500"></textarea><button>${esc(words)}</button></form>`;

const codeForm = (error?: string) => `${problem(error)}<form method="post"><input type="hidden" name="do" value="confirm">
<label for="code">6-digit code</label><input id="code" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="10" required autofocus>
<button>Confirm</button></form><form method="post"><input type="hidden" name="do" value="send"><button class="quiet">Send a new code</button></form>`;

function show(person: guard.Person, state: DoorState, more: { error?: string } = {}): Response {
  const email = `<b>${esc(person.email)}</b>`;
  const proved = guard.addressProved(person);
  switch (state) {
    case "ok":
      return page("You can sign in", `<h1>You can open ${esc(app())}</h1><p>Sign in once more to go in.</p>${signInLink("Sign in")}`);
    case "pending":
      return page("Request sent", `<h1>Your request was sent</h1><p>An admin will decide whether ${email} can open ${esc(app())}. Sign in again once they have.</p>${signInLink("Back to sign in")}`);
    case "inactive":
      return page("Not available", `<h1>${esc(App())} is not available to you</h1><p>${email} is marked inactive in your organisation. Ask your admin.</p>${signInLink("Back to sign in")}`, 403);
    case "unavailable":
      return page("Try again", `<h1>Try again in a moment</h1><p>Who may open ${esc(app())} could not be checked just now.</p>${signInLink("Back to sign in")}`, 503);
    case "prove_email":
      return page("Confirm your email", `<h1>Confirm your email</h1>${problem(more.error)}<p>${esc(App())} is only for some people in your organisation. Confirm that ${email} is yours to go in.</p>
<form method="post"><input type="hidden" name="do" value="send"><button>Email me a code</button></form>`);
    default: {
      const turnedDown = state === "rejected";
      return page("Request access", `<h1>${turnedDown ? "Your request was not approved" : `Ask to open ${esc(app())}`}</h1>${problem(more.error)}
<p>${turnedDown ? `An admin turned down ${email} for ${esc(app())}. If something has changed, you can ask again.` : `${esc(App())} is for another department. An admin can let ${email} in.`}</p>
${askForm(turnedDown ? "Ask again" : "Request access")}
${proved ? "" : `<form method="post"><input type="hidden" name="do" value="send"><button class="quiet">Confirm my email first</button></form>`}${signInLink("Back to sign in")}`);
    }
  }
}

const ticketOf = (request: Request) => new URL(request.url).searchParams.get("t") ?? "";
const doorOf = async (p: guard.Person) => (await door(p.email, guard.addressProved(p))).state;

export async function GET(request: Request): Promise<Response> {
  const person = await guard.pendingPerson(ticketOf(request), Date.now(), "access");
  return person ? show(person, await doorOf(person)) : expired();
}

export async function POST(request: Request): Promise<Response> {
  const person = await guard.pendingPerson(ticketOf(request), Date.now(), "access");
  if (!person) return expired();
  let form: FormData;
  try { form = await request.formData(); } catch { return show(person, await doorOf(person)); }
  const what = String(form.get("do") ?? "");

  if (what === "send") {
    const sent = await guard.sendCode(person, "access");
    if (sent.notice) {
      console.warn(`[access] a code was not emailed: ${sent.notice}`);
      // NO WAY TO PROVE THE ADDRESS HERE: an admin decides, told it was not confirmed.
      return page("Request access", `<h1>Ask an admin instead</h1><p>${esc(App())} cannot send email, so <b>${esc(person.email)}</b> could not be confirmed. An admin can let you in.</p>${askForm("Request access")}`);
    }
    return page("Enter the code", `<h1>Enter the code</h1><p>${sent.wait ? "A code was just sent" : "We sent a code"} to <b>${esc(person.email)}</b>. It is good for ten minutes.</p>${codeForm()}`);
  }
  if (what === "confirm") {
    const check = await guard.checkCode(person, "access", form.get("code"));
    if (!check.ok) return page("Enter the code", `<h1>Enter the code</h1><p>It was sent to <b>${esc(person.email)}</b>.</p>${codeForm(guard.codeProblem(check))}`, 400);
    const mark = guard.provedMark(person.email);
    await db.update(users).set({ emailVerification: mark } as any).where(eq(users.id, person.id));
    const now = { ...person, emailVerification: mark } as guard.Person;
    return show(now, await doorOf(now));
  }
  if (what === "ask") {
    const state = await askToBeLetIn({ email: person.email, name: String(person.name ?? "") || null, proved: guard.addressProved(person), note: String(form.get("note") ?? "") });
    return show(person, state, state === "rejected" ? { error: "An admin turned this down within the last hour. Try again later." } : {});
  }
  return show(person, await doorOf(person));
}

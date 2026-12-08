/**
 * The signed-in person's authenticator app (`signIn.roleRules[].authenticator`).
 *
 * GET    /api/auth/authenticator              — { rule, on, settingUp, backupCodesLeft }
 * POST   /api/auth/authenticator              — begin setting it up: { secret, uri, backupCodes }
 *                                               (the backup codes are shown this once)
 * POST   /api/auth/authenticator { setup }    — the same AT SIGN-IN, before any session: `setup` is the
 *                                               ticket the AUTHENTICATOR_ENROL refusal carried (a right
 *                                               password or link, ten minutes). The secret and codes
 *                                               travel in this body, never in next-auth's error address.
 * PUT    /api/auth/authenticator { code }     — the first code from the app turns it on
 * POST   /api/auth/authenticator { code, backupCodes: true }
 *                                             — a fresh list of backup codes; the old ones stop working
 * DELETE /api/auth/authenticator { code }     — turn it off, where the rule leaves it optional
 *
 * `rule` is the person's: "off" (no rule offers it), "optional" (theirs to turn
 * on or off) or "required" (set up at sign-in; not turned off here — a second
 * person resets it when a phone is lost). Turning it off or renewing codes
 * takes a current code (or a backup code): a borrowed session does not do it
 * quietly. A wrong code counts as a wrong password does.
 *
 * Forge runtime — do not remove.
 */
import { auth } from "@/auth";
import * as guard from "@/lib/sign-in-guard";
import { authenticatorFor } from "@/lib/sign-in-rules";
import { backupCodesLeft } from "@/lib/authenticator";

export const runtime = "nodejs";

const said = (status: number, code: string, message: string) => Response.json({ error: { code, message } }, { status });
const UNREADABLE = "Your authenticator app cannot be checked here any more. Ask an administrator to reset it, then set it up again.";

/** The signed-in person's row, with the role their session carries beside it
 *  (an organisation's role counts for the rules as the row's does). */
async function me(): Promise<guard.Person | null> {
  const user = (await auth())?.user as { id?: string; role?: string } | undefined;
  const person = user?.id ? await guard.readPerson(String(user.id)) : null;
  return person ? { ...person, sessionRole: user?.role ?? null } : null;
}

async function bodyOf(request: Request): Promise<Record<string, unknown>> {
  try { return ((await request.json()) ?? {}) as Record<string, unknown>; } catch { return {}; }
}

/** A check that failed, as the answer to give (the guard counted it). */
function refused(check: Exclude<Awaited<ReturnType<typeof guard.checkAuthenticator>>, { ok: true }>, setup = false): Response {
  if (check.code === "MALFORMED") return said(400, "VALIDATION_ERROR", "Enter the 6-digit code from your authenticator app, or a backup code.");
  if (check.code === "NOT_SET_UP") return said(409, "NOT_SET_UP", "Your authenticator app is not set up.");
  if (check.code === "UNREADABLE") return said(409, "UNREADABLE", setup ? "Start setting up your authenticator app again." : UNREADABLE);
  // A set-up started again elsewhere (or a reset): this code is for an older secret.
  if (check.code === "STALE") return said(409, "STALE", "Your set-up was started again. Scan the newest code and try again.");
  if (check.code === "PAUSED" || (check.code === "WRONG_CODE" && check.pausedUntil)) return said(429, "SIGN_IN_PAUSED", "Too many wrong codes. Sign-in is paused for 15 minutes.");
  return said(400, "WRONG_CODE", "That code is not right.");
}

/** A current code (or a backup code), or the answer to give. */
async function proven(person: guard.Person, code: unknown): Promise<Response | null> {
  const check = await guard.checkAuthenticator(person, code);
  return check.ok ? null : refused(check);
}

export async function GET(): Promise<Response> {
  const person = await me();
  if (!person) return said(401, "UNAUTHORIZED", "Sign in to see this.");
  const on = person.authenticatorOn === true && !!person.authenticatorSecret;
  return Response.json({
    rule: authenticatorFor(person), on, settingUp: !on && !!person.authenticatorSecret,
    backupCodesLeft: on ? backupCodesLeft(person.authenticatorBackupCodes) : 0,
  });
}

export async function POST(request: Request): Promise<Response> {
  const body = await bodyOf(request);
  if (typeof body.setup === "string" && body.setup) {
    const who = await guard.pendingPerson(body.setup, Date.now(), "setup");
    if (!who || ("isActive" in who && who.isActive === false)) return said(401, "EXPIRED", "Sign in again to set up your authenticator app.");
    if (who.authenticatorOn === true) return said(409, "ALREADY_ON", "Your authenticator app is already set up. Sign in with its code.");
    if (guard.pausedUntil(who)) return said(429, "SIGN_IN_PAUSED", "Sign-in is paused for now. Try again later.");
    // The rule judged on every organisation's role, as the sign-in was.
    let judged: guard.Person = who;
    try { judged = await guard.withAllRoles(who); } catch { return said(503, "SIGN_IN_UNAVAILABLE", "Signing in could not be checked just now. Try again in a moment."); }
    return Response.json({ ok: true, ...(await guard.beginEnrolment(judged)) }, { headers: { "Cache-Control": "no-store" } });
  }
  const person = await me();
  if (!person) return said(401, "UNAUTHORIZED", "Sign in to do this.");
  const on = person.authenticatorOn === true && !!person.authenticatorSecret;
  if (body.backupCodes === true) {
    if (!on) return said(409, "NOT_SET_UP", "Set up your authenticator app first.");
    const refused = await proven(person, body.code);
    if (refused) return refused;
    return Response.json({ ok: true, backupCodes: await guard.renewBackupCodes(await guard.readPerson(person.id) ?? person) });
  }
  if (authenticatorFor(person) === "off") return said(403, "NOT_OFFERED", "An authenticator app is not offered for your account.");
  if (on) return said(409, "ALREADY_ON", "Your authenticator app is already set up.");
  const e = await guard.beginEnrolment(person);
  return Response.json({ ok: true, ...e }, { headers: { "Cache-Control": "no-store" } });
}

export async function PUT(request: Request): Promise<Response> {
  const person = await me();
  if (!person) return said(401, "UNAUTHORIZED", "Sign in to do this.");
  if (person.authenticatorOn === true) return said(409, "ALREADY_ON", "Your authenticator app is already set up.");
  if (!person.authenticatorSecret) return said(409, "NOT_STARTED", "Start setting up your authenticator app first.");
  // Checked against the secret THIS request read, inside the guard's locked
  // change: a set-up begun again in between is STALE, not confirmed.
  const check = await guard.checkAuthenticator(person, (await bodyOf(request)).code, Date.now(), true);
  if (!check.ok) return refused(check, true);
  return Response.json({ ok: true, on: true });
}

export async function DELETE(request: Request): Promise<Response> {
  const person = await me();
  if (!person) return said(401, "UNAUTHORIZED", "Sign in to do this.");
  if (authenticatorFor(person) === "required") {
    return said(403, "REQUIRED", "Your account must use an authenticator app. If you lost it, ask an administrator to reset it.");
  }
  if (person.authenticatorOn === true) {
    const refused = await proven(person, (await bodyOf(request)).code);
    if (refused) return refused;
  }
  await guard.clearAuthenticator(person);
  return Response.json({ ok: true, on: false });
}

"use client";
// The app SDK — signing in and creating an account. How an `auth` page's
// `view.tsx` signs a person in or creates their account: the logic is fixed
// here (NextAuth credentials, the signup route, the account's own fields from
// `@/lib/account`); the page around it is the UI engineer's to design.

import { apiPath } from "@/lib/api-path";
import * as React from "react";
import { getSession, signIn, signOut, useSession } from "next-auth/react";
import { useRouter, useSearchParams } from "next/navigation";
import { ACCOUNT, AFTER_SIGNUP, type AccountField } from "@/lib/account";
// Where a signed-in person lands: one rule for every sign-in form.
import { afterSignIn, roleAfterSignIn } from "@/lib/landing";
import { passwordHint, passwordRules } from "@/lib/password-rules";
// The authenticator's QR code is drawn here, in the browser: no service sees the secret.
import { qrPath } from "@/lib/qr";
import { DrawnWords } from "./i18n";

export type { AccountField };

/** The account entity's fields signup asks for — the ones a person types (an
 *  email field is filled from the login's email). Empty when the application
 *  has no account entity. */
export const signupFields: readonly AccountField[] = (ACCOUNT?.fields ?? []).filter((f) => f.kind !== "email");

function messageOf(body: unknown, fallback: string): string {
  const e = (body as { error?: unknown } | null)?.error;
  if (typeof e === "string" && e) return e;
  if (e && typeof e === "object" && typeof (e as { message?: unknown }).message === "string") return (e as { message: string }).message;
  return fallback;
}

/** Why a sign-in stopped short of a session (`lib/sign-in-guard.ts`): the
 *  address is paused, or a two-step code is wanted (or was wrong). */
export interface SignInStop {
  code: "SIGN_IN_PAUSED" | "TWO_STEP_REQUIRED" | "TWO_STEP_WRONG" | "TWO_STEP_EXPIRED" | "TWO_STEP_TOO_MANY" | "AUTHENTICATOR_ENROL"
    | "AUTHENTICATOR_UNREADABLE" | "SIGN_IN_UNAVAILABLE" | "APP_ACCESS";
  /** APP_ACCESS: the app is for other people in the organisation; the page
   *  where this one asks to be let in (the hooks go there themselves). */
  at?: string; message?: string;
  until?: number; sentTo?: string; wait?: number; notice?: string; left?: number;
  /** "authenticator": the code is the one the person's authenticator app shows
   *  (a backup code is taken too); absent, it was emailed to `sentTo`. */
  method?: "authenticator";
  /** AUTHENTICATOR_ENROL: the ticket the set-up is fetched with
   *  (`fetchEnrolment`) — the secret and backup codes come in that answer's
   *  body, never in next-auth's error address. */
  setup?: string;
  /** TWO_STEP_WRONG while setting the app up: the form stays on the set-up. */
  enrolling?: boolean;
  /** After a sign-in link: what the next try carries in place of the link. */
  pending?: string;
}
/** What setting up an authenticator app shows: the QR address, the secret, the backup codes. */
export interface AuthenticatorEnrolment { secret: string; uri: string; backupCodes: string[] }

/** The set-up an AUTHENTICATOR_ENROL stop points to, fetched with its ticket:
 *  a new secret and backup codes, in the answer's body. Null when the ticket
 *  is no good any more (the form starts again). */
export async function fetchEnrolment(setup: string | undefined): Promise<AuthenticatorEnrolment | null> {
  if (!setup) return null;
  try {
    const res = await fetch(apiPath("/api/auth/authenticator"), { method: "POST", headers: { "Content-Type": "application/json" },
                                                                 body: JSON.stringify({ setup }), cache: "no-store" });
    const b = await res.json().catch(() => null) as Record<string, unknown> | null;
    if (!res.ok || !b) return null;
    return { secret: String(b.secret ?? ""), uri: String(b.uri ?? ""), backupCodes: Array.isArray(b.backupCodes) ? b.backupCodes.map(String) : [] };
  } catch {
    return null;
  }
}
function stopOf(error: unknown): SignInStop | null {
  if (typeof error !== "string" || !error.startsWith("{")) return null;
  try { const r = JSON.parse(error); return r && typeof r.code === "string" ? r as SignInStop : null; } catch { return null; }
}
/** THE APP IS FOR SOMEBODY ELSE: to the page where the person asks to be let
 *  in. True when that is where they are going. */
export function toRequestAccess(stop: { code: string; at?: string } | null): boolean {
  if (stop?.code !== "APP_ACCESS" || !stop.at?.startsWith("/api/auth/request-access?")) return false;
  window.location.assign(apiPath(stop.at));
  return true;
}
/** A stop in words. */
export function stopMessage(stop: SignInStop | null): string | null {
  if (!stop) return null;
  switch (stop.code) {
    case "SIGN_IN_PAUSED": return `Sign-in is paused after 5 failed attempts. Try again after ${new Date(stop.until ?? Date.now()).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}, or reset your password.`;
    case "TWO_STEP_REQUIRED": return null;
    case "AUTHENTICATOR_ENROL": return null;
    case "APP_ACCESS": return stop.message ?? "This app is only for some people in your organisation.";
    case "SIGN_IN_UNAVAILABLE": return "Signing in could not be checked just now. Try again in a moment.";
    case "AUTHENTICATOR_UNREADABLE": return "Your authenticator app cannot be checked any more. Ask an administrator to reset it; you will set it up again at your next sign-in.";
    case "TWO_STEP_WRONG":
      if (stop.method === "authenticator") {
        return stop.left == null ? "Enter the 6-digit code from your authenticator app, or a backup code."
          : `That code is not right. ${stop.left} ${stop.left === 1 ? "try" : "tries"} left before sign-in pauses.`;
      }
      return `That code is not right. ${stop.left ?? 0} ${stop.left === 1 ? "try" : "tries"} left.`;
    case "TWO_STEP_EXPIRED": return "That code has expired. Send a new one.";
    case "TWO_STEP_TOO_MANY": return "Too many wrong codes. Send a new one.";
  }
}

/** Sign in with email and password; lands on `?callbackUrl=`, else the
 *  signed-in role's own page, else the app's home. Everyone used to go home —
 *  F&B's administrator landed on the customers' menu, outside the frame with
 *  the notification bell (2026-10-01).
 *
 *  TWO STEPS when the person turned two-step on: the first call stops with
 *  `step === "code"` (a code went to `stop.sentTo`); call again with the same
 *  email and password plus `{ code, remember }`. `resend()` asks for a new
 *  code. `pausedUntil` is set while sign-in for the address is paused.
 *
 *  AN AUTHENTICATOR APP when the person's role asks for one
 *  (`signIn.roleRules`): `step === "code"` with `stop.method ===
 *  "authenticator"` asks for the app's code (or a backup code); `step ===
 *  "enrol"` sets one up first — `enrolment` holds the QR address, the secret
 *  and the backup codes; `submitCode(code)` confirms it and signs in. Then
 *  `step === "backupCodes"` shows the codes once; `finish()` goes on. After a
 *  sign-in link, `magic(token)` signs in and the same steps follow. */
export function useSignIn() {
  const router = useRouter();
  const search = useSearchParams();
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [stop, setStop] = React.useState<SignInStop | null>(null);
  const [step, setStep] = React.useState<"password" | "code" | "enrol" | "backupCodes">("password");
  const [enrolment, setEnrolment] = React.useState<AuthenticatorEnrolment | null>(null);
  const last = React.useRef<{ email: string; password: string } | { pending: string } | null>(null);
  const go = React.useCallback(async () => {
    // The page they were sent away from, else their role's own page
    // (`lib/landing.ts`): "/" in the address is not a destination.
    router.push(afterSignIn(search?.get("callbackUrl"), await roleAfterSignIn(getSession)));
    router.refresh();
  }, [router, search]);
  /** One try: by password, or by what stands in for a spent sign-in link. */
  const attempt = React.useCallback(async (by: { email: string; password: string } | { pending: string } | { token: string },
                                           more?: { code?: string; remember?: boolean }) => {
    setPending(true);
    setError(null);
    const enrolling = step === "enrol" && !!enrolment;
    try {
      if (!("token" in by)) last.current = by;
      const r = "email" in by
        ? await signIn("credentials", { email: by.email, password: by.password, redirect: false,
            ...(more?.code ? { code: more.code, remember: more.remember ? "true" : "false" } : {}) })
        : await signIn("magic", { ...by, redirect: false, ...(more?.code ? { code: more.code } : {}) });
      if (!r || r.error) {
        const s = stopOf(r?.error);
        if (s) {
          if (toRequestAccess(s)) return false;
          if (s.pending) last.current = { pending: s.pending };
          setStop(s);
          if (s.code === "SIGN_IN_PAUSED" || s.code === "AUTHENTICATOR_UNREADABLE" || s.code === "SIGN_IN_UNAVAILABLE") setStep("password");
          else if (s.code === "AUTHENTICATOR_ENROL") {
            const e = await fetchEnrolment(s.setup);
            if (e) { setEnrolment(e); setStep("enrol"); }
            else { setStep("password"); setError("Setting up your authenticator app could not start. Sign in again."); return false; }
          } else if (s.enrolling) setStep("enrol");
          else setStep("code");
          setError(stopMessage(s));
        } else {
          setStop(null);
          setError("token" in by || "pending" in by ? "That sign-in link has expired or has already been used."
            : "That email and password do not match an account.");
        }
        return false;
      }
      setStop(null);
      // JUST SET UP: the backup codes, once, before going on.
      if (enrolling && (enrolment?.backupCodes.length ?? 0) > 0) { setStep("backupCodes"); return true; }
      setEnrolment(null);
      await go();
      return true;
    } catch {
      setError("Signing in failed — check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, [go, step, enrolment]);
  const signInWith = React.useCallback((email: string, password: string, more?: { code?: string; remember?: boolean }) =>
    attempt({ email, password }, more), [attempt]);
  /** The code asked for (emailed, from the app, a backup code, or the first one confirming a new app). */
  const submitCode = React.useCallback(async (code: string, remember = false) => {
    if (!last.current) return false;
    return attempt(last.current, { code, remember });
  }, [attempt]);
  /** A sign-in link's token, from the address the email opened. */
  const magic = React.useCallback((token: string) => attempt({ token }), [attempt]);
  /** A new two-step code: the password again, no code. */
  const resend = React.useCallback(async () => {
    if (last.current) await attempt(last.current);
  }, [attempt]);
  /** Past the backup codes: where the person goes. */
  const finish = React.useCallback(async () => { setEnrolment(null); await go(); }, [go]);
  /** Back to the email and password. */
  const restart = React.useCallback(() => { setStep("password"); setStop(null); setError(null); setEnrolment(null); }, []);
  const pausedUntil = stop?.code === "SIGN_IN_PAUSED" ? stop.until ?? null : null;
  return { signIn: signInWith, pending, error, step, stop, pausedUntil, resend, restart, submitCode, magic, enrolment, finish };
}

/** Forgot password: `request(email)` mails a six-digit code (the answer is
 *  the same whether or not the address has an account); `reset(email, code,
 *  password)` sets the new password, which signs the account out everywhere. */
export function usePasswordReset() {
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [sentTo, setSentTo] = React.useState<string | null>(null);
  const [sentAt, setSentAt] = React.useState<number | null>(null);
  const [done, setDone] = React.useState(false);
  const call = React.useCallback(async (method: "POST" | "PUT", body: Record<string, unknown>) => {
    setPending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/password-reset"), { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const out = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(out, "That did not work. Try again.")); return null; }
      return out as Record<string, unknown>;
    } catch {
      setError("Check your connection and try again.");
      return null;
    } finally {
      setPending(false);
    }
  }, []);
  const request = React.useCallback(async (email: string) => {
    const out = await call("POST", { email });
    if (out) { setSentTo(String(out.sentTo ?? email)); setSentAt(Date.now()); }
    return !!out;
  }, [call]);
  const reset = React.useCallback(async (email: string, code: string, password: string) => {
    const out = await call("PUT", { email, code, password });
    if (out) setDone(true);
    return !!out;
  }, [call]);
  return { request, reset, pending, error, sentTo, sentAt, done };
}

/** Two-step sign-in for the signed-in person: `on` as it stands, `send()` a
 *  code to their own address, `confirm(code, on)` turns it on or off. */
export function useTwoStep() {
  const { update } = useSession();
  const [on, setOn] = React.useState<boolean | null>(null);
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [sentTo, setSentTo] = React.useState<string | null>(null);
  React.useEffect(() => {
    let live = true;
    fetch(apiPath("/api/auth/two-step")).then((r) => (r.ok ? r.json() : null)).then((b) => {
      if (live && b && typeof b.on === "boolean") setOn(b.on);
    }).catch(() => undefined);
    return () => { live = false; };
  }, []);
  const send = React.useCallback(async () => {
    setPending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/two-step"), { method: "POST" });
      const body = await res.json().catch(() => null) as { sentTo?: string; notice?: string } | null;
      if (!res.ok) { setError(messageOf(body, "The code could not be sent.")); return false; }
      setSentTo(body?.sentTo ?? null);
      setNotice(body?.notice ? `The code could not be emailed: ${body.notice}` : null);
      return true;
    } catch {
      setError("The code could not be sent — check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, []);
  const confirm = React.useCallback(async (code: string, turnOn: boolean, remember = false) => {
    setPending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/two-step"), { method: "PUT", headers: { "Content-Type": "application/json" },
                                                              body: JSON.stringify({ code, on: turnOn, remember }) });
      const body = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(body, "That code could not be checked.")); return false; }
      setOn(turnOn);
      await update();
      return true;
    } catch {
      setError("The code could not be checked — check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, [update]);
  return { on, send, confirm, pending, error, notice, sentTo };
}

export interface SignedInDevice { id: string; agent: string; at: string; via: string; current: boolean }

/** Where the signed-in person is signed in; `signOutOthers()` ends every
 *  other session (within thirty seconds), `signOut(id)` one of them. */
export function useSignedInDevices() {
  const [devices, setDevices] = React.useState<SignedInDevice[] | null>(null);
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const load = React.useCallback(async () => {
    try {
      const res = await fetch(apiPath("/api/auth/devices"));
      const body = await res.json().catch(() => null) as { devices?: SignedInDevice[] } | null;
      if (res.ok) setDevices(body?.devices ?? []);
    } catch { /* stays as it was */ }
  }, []);
  React.useEffect(() => { void load(); }, [load]);
  const end = React.useCallback(async (id?: string) => {
    setPending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/devices" + (id ? `?id=${encodeURIComponent(id)}` : "")), { method: "DELETE" });
      const body = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(body, "The other devices could not be signed out.")); return false; }
      await load();
      return true;
    } catch {
      setError("Check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, [load]);
  return { devices, signOutOthers: () => end(), signOut: (id: string) => end(id), pending, error, reload: load };
}

/** Create the account — and, when the application has one, the person's own
 *  record with it — then sign in and go where a new account goes first. */
export function useSignUp() {
  const router = useRouter();
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const signUp = React.useCallback(async (input: { email: string; password: string; name?: string; account?: Record<string, unknown>;
                                                  accountType?: string; then?: string }) => {
    setPending(true);
    setError(null);
    try {
      const account = input.account ?? {};
      const label = ACCOUNT?.labelField ? account[ACCOUNT.labelField] : undefined;
      const res = await fetch(apiPath("/api/auth/signup"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: input.email, password: input.password,
                               name: input.name || (typeof label === "string" ? label : "") || input.email.split("@")[0],
                               account, ...(input.accountType ? { accountType: input.accountType } : {}) }),
      });
      if (!res.ok) {
        setError(messageOf(await res.json().catch(() => null), "Creating the account failed."));
        return false;
      }
      const entered = await signIn("credentials", { email: input.email, password: input.password, redirect: false });
      // The account is made; the app may still be for other people.
      if (toRequestAccess(stopOf(entered?.error))) return true;
      // Where this way in goes next (an employer's onboarding), else where a new account goes.
      router.push(input.then || AFTER_SIGNUP);
      router.refresh();
      return true;
    } catch {
      setError("Creating the account failed — check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, [router]);
  return { signUp, pending, error };
}

const inputClass =
  "flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background " +
  "placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring " +
  "focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50";
const labelClass = "text-sm font-medium leading-none";
const buttonClass =
  "inline-flex h-10 w-full items-center justify-center gap-2 rounded-md bg-primary px-5 text-sm font-medium " +
  "text-primary-foreground shadow-sm transition hover:bg-primary/90 disabled:opacity-60";

/** HOW THE FORM LOOKS IS THE APPLICATION'S; WHAT IT DOES IS THE PLATFORM'S.
 *  Every Forge sign-in was the same 40px inputs and flat button, because the
 *  classes were fixed here and a page may not hand-roll the form (a hand-rolled
 *  one once sent every role to two fixed addresses). A page passes its own kit's
 *  classes as `look`; each one given REPLACES the default for that part. The
 *  behaviour — the session, where each role lands, every way in — is untouched. */
export interface AuthLook {
  /** the wrapper of a label, its control and its help */
  field?: string;
  label?: string;
  input?: string;
  /** the one action: sign in, create the account, or the only way in */
  button?: string;
  /** another way in, beside the main one */
  secondary?: string;
  /** helper and "or" lines */
  note?: string;
}

const LookContext = React.createContext<AuthLook>({});

/** WHAT A BUTTON IS, WHICHEVER LOOK IT WEARS. `look.button` replaces the
 *  style whole, and the first kit to use it left out `inline-flex items-center`
 *  as if it were styling, so the action's arrow fell below its words (Stay,
 *  2026-11-06). The layout is the platform's; the look is everything else. */
const BUTTON_BONES = "inline-flex w-full items-center justify-center gap-2 ";
const useLook = () => React.useContext(LookContext);

function Spinner() {
  return <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" />;
}

function Field({ id, label, required, children, help }: { id: string; label: string; required?: boolean; children: React.ReactNode; help?: string }) {
  const look = useLook();
  return (
    <div className={look.field ?? "grid gap-2"}>
      <label htmlFor={id} className={look.label ?? labelClass}>
        {label}{required && <span aria-hidden="true" className="ml-0.5 text-destructive">*</span>}
      </label>
      {children}
      {help && <p className={look.note ?? "text-xs text-muted-foreground"}>{help}</p>}
    </div>
  );
}

/** How this application signs people in, as `/api/auth/methods` answers it:
 *  password, a magic link, and each identity provider with whether it is
 *  connected here. Until it answers, the password form (every app has had one). */
export interface SignInMethods {
  password: boolean;
  magicLink: boolean;
  /** `brand`: whose mark the button carries (google, microsoft, linkedin, okta, saml, oidc). */
  sso: { id: string; name: string; kind: "oidc" | "saml"; brand?: string; connected: boolean; signUp?: boolean }[];
}
const DEFAULT_METHODS: SignInMethods = { password: true, magicLink: false, sso: [] };

export function useSignInMethods(): SignInMethods {
  const [methods, setMethods] = React.useState<SignInMethods>(DEFAULT_METHODS);
  React.useEffect(() => {
    let live = true;
    fetch(apiPath("/api/auth/methods")).then((r) => (r.ok ? r.json() : null)).then((m) => {
      if (live && m && typeof m === "object") setMethods({ ...DEFAULT_METHODS, ...(m as SignInMethods) });
    }).catch(() => undefined);
    return () => { live = false; };
  }, []);
  return methods;
}

/** Continue with an identity provider the application declared (`signIn.sso`,
 *  offered only when `useSignInMethods()` says it is connected); the person
 *  comes back to `callbackUrl`, else the app's root, which sends them on to
 *  their role's own page. */
export function continueWith(providerId: string, callbackUrl?: string): void {
  void signIn(providerId, { callbackUrl: callbackUrl || apiPath("/") });
}

/** SIGN UP through an identity provider: the kind of account the person chose
 *  (`as`, one of the roles signup offers) and the account fields the form
 *  starts them with travel with them, so the provider's return makes the
 *  account the password form would have made, then lands on `callbackUrl`.
 *  Resolves with a message when the choice was refused; otherwise the page
 *  leaves for the provider. A person who already has an account is simply
 *  signed in. */
export async function signUpWith(
  providerId: string,
  opts: { as?: string | null; account?: Record<string, unknown>; callbackUrl?: string } = {},
): Promise<string | null> {
  try {
    const res = await fetch(apiPath("/api/auth/methods"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ as: opts.as ?? null, account: opts.account ?? {} }),
    });
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { error?: { message?: string } } | null;
      return body?.error?.message ?? "Signing up through the provider could not be started.";
    }
  } catch {
    return "Signing up through the provider could not be started.";
  }
  continueWith(providerId, opts.callbackUrl);
  return null;
}

/** What a provider's refusal means, in words (`/login?error=…`). */
const SIGN_IN_ERRORS: Record<string, string> = {
  DomainNotAllowed: "That account's organisation is not one this application admits.",
  NotInvited: "That account has not been invited to this application yet.",
  AccountIncomplete: "That sign-in alone could not make your account. Create it with the sign-up form — you can still continue with the same provider there.",
  NoEmail: "The identity provider did not say which email address you are.",
  AccessDenied: "You could not be signed in with that account.",
  OAuthSignin: "Signing in through the provider could not be started.",
  OAuthCallback: "Signing in through the provider did not complete.",
  Callback: "Signing in through the provider did not complete.",
  CredentialsSignin: "That sign-in link has expired or has already been used.",
  UseAuthenticator: "Your account signs in with its password and authenticator app, not through this provider. "
    + "No password yet? Use “Forgot password?” with this email address, or ask an administrator to send you an invitation.",
  SignInUnavailable: "Signing in could not be checked just now. Try again in a moment.",
};

/** A finished sign-in through a provider, or a magic link opened from an
 *  email: the person arrives at `/login` with a session (or `?magic=`), and
 *  goes where the signed-in role goes. */
function useArrival(setError: (s: string | null) => void, magic?: (token: string) => Promise<boolean>) {
  const router = useRouter();
  const search = useSearchParams();
  const [finishing, setFinishing] = React.useState(false);
  React.useEffect(() => {
    const code = search?.get("error");
    if (code) setError(SIGN_IN_ERRORS[code] ?? "You could not be signed in.");
    const token = search?.get("magic");
    let live = true;
    (async () => {
      if (token && magic) {
        // Through the sign-in hook, so an authenticator asked for after the
        // link is asked on the same form.
        setFinishing(true);
        await magic(token);
        if (live) setFinishing(false);
        return;
      }
      if (token) {
        setFinishing(true);
        const r = await signIn("magic", { token, redirect: false });
        if (!live) return;
        if (toRequestAccess(stopOf(r?.error))) return;
        if (!r || r.error) { setError(SIGN_IN_ERRORS.CredentialsSignin); setFinishing(false); return; }
      } else if (code) {
        return;
      }
      const session = await getSession();
      if (!live || !session?.user) { setFinishing(false); return; }
      const role = String((session.user as { role?: unknown }).role ?? "");
      router.push(afterSignIn(search?.get("callbackUrl"), role || (await roleAfterSignIn(getSession))));
      router.refresh();
    })();
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return finishing;
}

/** "Email me a link": asks the app for a one-time sign-in link. */
export function useMagicLink() {
  const [pending, setPending] = React.useState(false);
  const [sent, setSent] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const request = React.useCallback(async (email: string) => {
    setPending(true); setError(null); setSent(null);
    try {
      const res = await fetch(apiPath("/api/auth/magic"), { method: "POST", headers: { "Content-Type": "application/json" },
                                                           body: JSON.stringify({ email }) });
      const body = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(body, "The link could not be sent.")); return false; }
      setSent(String((body as { message?: string })?.message ?? "Check your email for a sign-in link.")
              + ((body as { notice?: string })?.notice ? ` (${(body as { notice: string }).notice})` : ""));
      return true;
    } catch {
      setError("The link could not be sent — check your connection and try again.");
      return false;
    } finally {
      setPending(false);
    }
  }, []);
  return { request, pending, sent, error };
}

/** The code a new account proves its address with (`signIn.verifyEmail`):
 *  `send()` mails a fresh one to the signed-in person, `verify(code)` checks
 *  it and refreshes the session so the application opens to them. */
export function useEmailCode() {
  const { update } = useSession();
  const [sending, setSending] = React.useState(false);
  const [checking, setChecking] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [sentTo, setSentTo] = React.useState<string | null>(null);
  const send = React.useCallback(async () => {
    setSending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/email-code"), { method: "POST" });
      const body = await res.json().catch(() => null) as { sentTo?: string; notice?: string; verified?: boolean } | null;
      if (!res.ok) { setError(messageOf(body, "The code could not be sent.")); return false; }
      setSentTo(body?.sentTo ?? null);
      setNotice(body?.notice ? `The code could not be emailed: ${body.notice}` : null);
      return true;
    } catch {
      setError("The code could not be sent — check your connection and try again.");
      return false;
    } finally {
      setSending(false);
    }
  }, []);
  const verify = React.useCallback(async (code: string) => {
    setChecking(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/email-code"), { method: "PUT", headers: { "Content-Type": "application/json" },
                                                                body: JSON.stringify({ code }) });
      const body = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(body, "That code could not be checked.")); return false; }
      await update();
      return true;
    } catch {
      setError("The code could not be checked — check your connection and try again.");
      return false;
    } finally {
      setChecking(false);
    }
  }, [update]);
  return { send, verify, sending, checking, error, notice, sentTo };
}

const secondaryButtonClass =
  "inline-flex h-10 w-full items-center justify-center gap-2 rounded-md border border-input bg-background px-5 text-sm " +
  "font-medium shadow-sm transition hover:bg-accent disabled:opacity-60";

/** A provider's own mark, drawn inline (no image to fetch, nothing to host):
 *  Google's G, Microsoft's four squares, LinkedIn's "in", Okta's ring, and a
 *  key for any other OpenID Connect or SAML provider. */
export function ProviderLogo({ brand, className }: { brand?: string; className?: string }) {
  const c = className ?? "h-4 w-4 shrink-0";
  switch (brand) {
    case "google":
      return (
        <svg viewBox="0 0 48 48" className={c} aria-hidden="true">
          <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
          <path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
          <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
          <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
        </svg>
      );
    case "microsoft":
      return (
        <svg viewBox="0 0 21 21" className={c} aria-hidden="true">
          <rect x="1" y="1" width="9" height="9" fill="#F25022" />
          <rect x="11" y="1" width="9" height="9" fill="#7FBA00" />
          <rect x="1" y="11" width="9" height="9" fill="#00A4EF" />
          <rect x="11" y="11" width="9" height="9" fill="#FFB900" />
        </svg>
      );
    case "linkedin":
      return (
        <svg viewBox="0 0 24 24" className={c} aria-hidden="true">
          <rect width="24" height="24" rx="4" fill="#0A66C2" />
          <path fill="#fff" d="M7.1 9.5h2.6V18H7.1zM8.4 5.3a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3zM11.3 9.5h2.5v1.2c.4-.7 1.2-1.4 2.6-1.4 2.7 0 3.2 1.8 3.2 4.1V18H17v-4c0-1 0-2.2-1.3-2.2s-1.6 1-1.6 2.1V18h-2.6z" />
        </svg>
      );
    case "okta":
      return (
        <svg viewBox="0 0 24 24" className={c} aria-hidden="true">
          <circle cx="12" cy="12" r="8" fill="none" stroke="#007DC1" strokeWidth="4" />
        </svg>
      );
    default:
      return (
        <svg viewBox="0 0 24 24" className={c} aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="7.5" cy="15.5" r="4.5" />
          <path d="M10.7 12.3 20 3M16 7l3 3M14 9l2 2" />
        </svg>
      );
  }
}

/** The identity providers and the magic link, as buttons. Rendered inside
 *  `SignInForm`; place it alone on a page whose only way in is a provider. */
export function SignInMethods({ methods, email, className }: { methods?: SignInMethods; email?: string; className?: string }) {
  const fetched = useSignInMethods();
  const m = methods ?? fetched;
  const search = useSearchParams();
  const magic = useMagicLink();
  const [address, setAddress] = React.useState("");
  const callbackUrl = search?.get("callbackUrl") || "";
  const back = "/login" + (callbackUrl ? `?callbackUrl=${encodeURIComponent(callbackUrl)}` : "");
  const look = useLook();
  // WHEN THERE IS NO PASSWORD, THE PROVIDER IS THE WAY IN, and it is drawn as the one action.
  const way = BUTTON_BONES + (m.password ? (look.secondary ?? secondaryButtonClass) : (look.button ?? buttonClass));
  if (!m.magicLink && m.sso.length === 0) return null;
  // TWO TO FOUR PROVIDERS SIT IN ONE ROW of equal buttons, each its mark and
  // its name; one alone, or five and more, is a full-width "Continue with".
  const live = m.sso.filter((p) => p.connected);
  const row = live.length >= 2 && live.length <= 4;
  return (
    <div className={"grid gap-3 " + (className ?? "")}>
      {live.length > 0 && (
        <div className={row ? "grid gap-2" : "grid gap-3"} data-sign-in-providers=""
          style={row ? { gridTemplateColumns: `repeat(${live.length}, minmax(0, 1fr))` } : undefined}>
          {live.map((p) => (
            <button key={p.id} type="button" className={way} title={`Continue with ${p.name}`} aria-label={`Continue with ${p.name}`}
              onClick={() => void signIn(p.id, { callbackUrl: apiPath(back) })}>
              <ProviderLogo brand={p.brand ?? (p.kind === "saml" ? "saml" : "oidc")} />
              <span className="truncate">{row ? p.name : `Continue with ${p.name}`}</span>
            </button>
          ))}
        </div>
      )}
      {m.sso.filter((p) => !p.connected).map((p) => (
        <p key={p.id} className={look.note ?? "text-xs text-muted-foreground"}>Sign-in through {p.name} is not connected here yet.</p>
      ))}
      {m.magicLink && (
        <div className="grid gap-2">
          {!m.password && (
            <Field id="auth-magic-email" label="Email" required>
              <input id="auth-magic-email" type="email" autoComplete="email" className={look.input ?? inputClass}
                value={address} onChange={(e) => setAddress(e.target.value)} />
            </Field>
          )}
          <button type="button" disabled={magic.pending} className={BUTTON_BONES + (m.password ? (look.secondary ?? secondaryButtonClass) : (look.button ?? buttonClass))}
            onClick={() => void magic.request(email || address)}>
            {magic.pending && <Spinner />}Email me a sign-in link
          </button>
          {magic.sent && <p className="text-sm text-muted-foreground">{magic.sent}</p>}
          {magic.error && <p role="alert" className="text-sm text-destructive">{magic.error}</p>}
        </div>
      )}
    </div>
  );
}

/** The sign-in form: every way in this application offers — email and
 *  password, a link by email, the organisation's identity provider. Place
 *  it; style the page around it. */
export interface AuthWords {
  email?: string;
  password?: string;
  emailPlaceholder?: string;
  passwordPlaceholder?: string;
}

export interface AuthFormProps {
  submitLabel?: string;
  className?: string;
  /** this application's classes for the form's parts (`AuthLook`) */
  look?: AuthLook;
  /** an icon after the action's words — an arrow, a lock */
  submitIcon?: React.ReactNode;
  /** labels and placeholders in the product's own words ("Work email") */
  words?: AuthWords;
  /** something real placed just above the action — a line on who may sign in. Never a
   *  control the platform does not run (the form already offers the reset and two-step it has). */
  beforeSubmit?: React.ReactNode;
}

// THE SIGN-IN SCREEN IN THE PERSON'S LANGUAGE (2026-12-28). Its words — the
// labels, the buttons, what it says when a code is sent — are in the app's word
// table like every other (App settings → Languages); a sign-in page has no
// frame to show them, so the form does.
export function SignInForm(props: AuthFormProps) {
  return (
    <>
      <DrawnWords />
      <SignInFormBody {...props} />
    </>
  );
}

function SignInFormBody({ submitLabel = "Sign in", className, look = {}, submitIcon, words = {},
                             beforeSubmit }: AuthFormProps) {
  const { signIn: go, pending, error, step, stop, resend, restart, submitCode, magic, enrolment, finish } = useSignIn();
  const methods = useSignInMethods();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [code, setCode] = React.useState("");
  const [remember, setRemember] = React.useState(true);
  const [arrivalError, setArrivalError] = React.useState<string | null>(null);
  const finishing = useArrival(setArrivalError, magic);
  const shown = error ?? arrivalError;
  if (finishing) return <p className={"text-sm text-muted-foreground " + (className ?? "")}>Signing you in…</p>;
  if (step === "enrol" && enrolment) {
    return (
      <AuthenticatorEnrol className={className} look={look} enrolment={enrolment} pending={pending} error={shown}
        submitLabel={submitLabel} onSubmit={(c) => void submitCode(c)} onBack={() => { setCode(""); restart(); }} />
    );
  }
  if (step === "backupCodes" && enrolment) {
    return <BackupCodes className={className} look={look} codes={enrolment.backupCodes} onDone={() => void finish()} />;
  }
  if (step === "code" && stop?.method === "authenticator") {
    return (
      <form className={"grid gap-5 " + (className ?? "")}
        onSubmit={(e) => { e.preventDefault(); void submitCode(code); }}>
        <p className="text-sm text-muted-foreground">Enter the 6-digit code your authenticator app shows for this account, or one of your backup codes.</p>
        <Field id="auth-code" label="Code" required>
          <input id="auth-code" autoComplete="one-time-code" maxLength={12} required className={look.input ?? inputClass}
            value={code} onChange={(e) => setCode(e.target.value.trim())} />
        </Field>
        {shown && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{shown}</p>}
        <button type="submit" disabled={pending || code.length < 6} className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}</button>
        <button type="button" className="text-sm text-muted-foreground underline" onClick={() => { setCode(""); restart(); }}>Back</button>
      </form>
    );
  }
  if (step === "code") {
    return (
      <form className={"grid gap-5 " + (className ?? "")}
        onSubmit={(e) => { e.preventDefault(); void go(email, password, { code, remember }); }}>
        <p className="text-sm text-muted-foreground">We sent a 6-digit code to {stop?.sentTo ?? email}. It works for 10 minutes.</p>
        {stop?.notice && <p className="text-sm text-muted-foreground">The code could not be emailed: {stop.notice}</p>}
        <Field id="auth-code" label="Code" required>
          <input id="auth-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} required className={look.input ?? inputClass}
            value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        </Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Trust this browser for 30 days
        </label>
        {shown && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{shown}</p>}
        <button type="submit" disabled={pending || code.length !== 6} className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}</button>
        <div className="flex justify-between text-sm">
          <button type="button" className="text-muted-foreground underline" onClick={() => { setCode(""); restart(); }}>Back</button>
          <button type="button" className="text-primary underline" disabled={pending} onClick={() => { setCode(""); void resend(); }}>Send a new code</button>
        </div>
      </form>
    );
  }
  const others = methods.magicLink || methods.sso.length > 0;
  return (
    <LookContext.Provider value={look}>
    <form className={"grid gap-5 " + (className ?? "")}
      onSubmit={(e) => { e.preventDefault(); if (methods.password) void go(email, password); }}>
      {methods.password && (
        <>
          <Field id="auth-email" label={words.email ?? "Email"} required>
            <input id="auth-email" type="email" autoComplete="email" required className={look.input ?? inputClass}
              placeholder={words.emailPlaceholder} value={email} onChange={(e) => setEmail(e.target.value)} />
          </Field>
          <Field id="auth-password" label={words.password ?? "Password"} required>
            <input id="auth-password" type="password" autoComplete="current-password" required className={look.input ?? inputClass}
              placeholder={words.passwordPlaceholder} value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
        </>
      )}
      {shown && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{shown}</p>}
      {beforeSubmit}
      {methods.password && <button type="submit" disabled={pending} className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}{!pending && submitIcon}</button>}
      {methods.password && <a href={apiPath("/reset-password")} className="text-center text-sm text-primary hover:underline">Forgot password?</a>}
      {others && (
        <>
          {methods.password && <p className={"text-center " + (look.note ?? "text-xs text-muted-foreground")}>or</p>}
          <SignInMethods methods={methods} email={email} />
        </>
      )}
    </form>
    </LookContext.Provider>
  );
}

function AccountInput({ f, value, onChange }: { f: AccountField; value: unknown; onChange: (v: unknown) => void }) {
  const id = `auth-${f.name}`;
  const look = useLook();
  const input = look.input ?? inputClass;
  if (f.kind === "checkbox") {
    return (
      <div className="flex items-start gap-3">
        <input id={id} type="checkbox" className="mt-0.5 h-4 w-4" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
        <label htmlFor={id} className={look.label ?? labelClass}>{f.label}</label>
      </div>
    );
  }
  let control: React.ReactNode;
  if (f.kind === "textarea") {
    control = <textarea id={id} rows={3} required={f.required} className={input + " h-auto min-h-[80px]"}
      value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  } else if (f.kind === "select") {
    control = (
      <select id={id} required={f.required} className={input} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {(f.options ?? []).map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    );
  } else {
    control = <input id={id} type={f.kind} required={f.required} className={input}
      value={value === undefined || value === null ? "" : String(value)} onChange={(e) => onChange(e.target.value)} />;
  }
  return <Field id={id} label={f.label} required={f.required}>{control}</Field>;
}

/** The sign-up form: the person's own details (the account entity's fields),
 *  then email and password. Place it; style the page around it. */
// THE SIGN-IN SCREEN IN THE PERSON'S LANGUAGE (2026-12-28). Its words — the
// labels, the buttons, what it says when a code is sent — are in the app's word
// table like every other (App settings → Languages); a sign-in page has no
// frame to show them, so the form does.
export function SignUpForm(props: AuthFormProps) {
  return (
    <>
      <DrawnWords />
      <SignUpFormBody {...props} />
    </>
  );
}

function SignUpFormBody({ submitLabel = "Create account", className, columns = 1, look = {}, submitIcon, words = {},
                             beforeSubmit }: AuthFormProps & { columns?: 1 | 2 }) {
  const { signUp, pending, error } = useSignUp();
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [name, setName] = React.useState("");
  const [account, setAccount] = React.useState<Record<string, unknown>>({});
  const [providerError, setProviderError] = React.useState<string | null>(null);
  // The providers a new person can make their account through, when connected here.
  const joinable = useSignInMethods().sso.filter((p) => p.connected && p.signUp);
  const askName = !ACCOUNT;
  return (
    <LookContext.Provider value={look}>
    <form className={"grid gap-5 " + (className ?? "")}
      onSubmit={(e) => { e.preventDefault(); void signUp({ email, password, name, account }); }}>
      <div className={"grid gap-5 " + (columns === 2 ? "sm:grid-cols-2" : "")}>
        {askName && (
          <Field id="auth-name" label="Name" required>
            <input id="auth-name" autoComplete="name" required className={look.input ?? inputClass} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
        )}
        {signupFields.map((f) => (
          <AccountInput key={f.name} f={f} value={account[f.name]}
            onChange={(v) => setAccount((cur) => ({ ...cur, [f.name]: v }))} />
        ))}
        <Field id="auth-email" label={words.email ?? "Email"} required>
          <input id="auth-email" type="email" autoComplete="email" required className={look.input ?? inputClass}
            placeholder={words.emailPlaceholder} value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field id="auth-password" label={words.password ?? "Password"} required help={passwordHint()}>
          <input id="auth-password" type="password" autoComplete="new-password" required minLength={passwordRules().minLength} maxLength={passwordRules().maxLength} className={look.input ?? inputClass}
            placeholder={words.passwordPlaceholder} value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
      </div>
      {(error || providerError) && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error || providerError}</p>}
      {beforeSubmit}
      <button type="submit" disabled={pending} className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}{!pending && submitIcon}</button>
      {joinable.length > 0 && (
        <>
          <p className={"text-center " + (look.note ?? "text-xs text-muted-foreground")}>or</p>
          {joinable.map((p) => (
            <button key={p.id} type="button" className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)}
              onClick={async () => { setProviderError(await signUpWith(p.id, { account })); }}>
              Sign up with {p.name}
            </button>
          ))}
        </>
      )}
    </form>
    </LookContext.Provider>
  );
}

// ── An authenticator app (`signIn.roleRules[].authenticator`) ──────────────

/** The QR code of `text`, drawn here as an SVG: the authenticator's secret is
 *  never sent to a service to be drawn. */
export function QrCode({ text, size = 192, className, label = "QR code" }: { text: string; size?: number; className?: string; label?: string }) {
  const qr = React.useMemo(() => { try { return qrPath(text); } catch { return null; } }, [text]);
  if (!qr) return null;
  return (
    <svg role="img" aria-label={label} width={size} height={size} viewBox={`0 0 ${qr.size} ${qr.size}`} shapeRendering="crispEdges"
      className={className} style={{ background: "#fff" }}>
      <rect width={qr.size} height={qr.size} fill="#fff" />
      <path d={qr.path} fill="#000" />
    </svg>
  );
}

/** "ABCD EFGH …": a secret typed by hand, in fours. */
function grouped(secret: string): string {
  return String(secret ?? "").replace(/(.{4})/g, "$1 ").trim();
}

/** SETTING UP AN AUTHENTICATOR APP: scan the code (or type the secret), then
 *  enter the first code the app shows. Used by `SignInForm` at a first
 *  sign-in, and by `AuthenticatorSettings`; a drawn page may place it as it is. */
export function AuthenticatorEnrol({ enrolment, onSubmit, onBack, pending, error, submitLabel = "Turn on", className, look = {} }: {
  enrolment: AuthenticatorEnrolment; onSubmit: (code: string) => void; onBack?: () => void;
  pending?: boolean; error?: string | null; submitLabel?: string; className?: string; look?: AuthLook;
}) {
  const [code, setCode] = React.useState("");
  return (
    <LookContext.Provider value={look}>
      <form className={"grid gap-5 " + (className ?? "")} onSubmit={(e) => { e.preventDefault(); onSubmit(code); }}>
        <div className="grid gap-2">
          <p className="text-sm font-medium">Set up your authenticator app</p>
          <p className="text-sm text-muted-foreground">Your account signs in with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password and the like). Scan this code with it, then enter the 6-digit code it shows.</p>
        </div>
        <div className="flex justify-center"><QrCode text={enrolment.uri} label="QR code to add this account to your authenticator app" /></div>
        <p className="text-center text-xs text-muted-foreground">Cannot scan? Enter this key in the app: <code className="select-all font-mono text-foreground">{grouped(enrolment.secret)}</code></p>
        <Field id="auth-enrol-code" label="Code from the app" required>
          <input id="auth-enrol-code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} required className={look.input ?? inputClass}
            value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        </Field>
        {error && <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
        <button type="submit" disabled={pending || code.length !== 6} className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}</button>
        {onBack && <button type="button" className="text-sm text-muted-foreground underline" onClick={onBack}>Back</button>}
      </form>
    </LookContext.Provider>
  );
}

/** THE BACKUP CODES, SHOWN ONCE: each opens one sign-in when the phone is not
 *  at hand. Only their digests are kept, so they cannot be shown again. */
export function BackupCodes({ codes, onDone, doneLabel = "I have saved them", className, look = {} }: {
  codes: string[]; onDone?: () => void; doneLabel?: string; className?: string; look?: AuthLook;
}) {
  const [copied, setCopied] = React.useState(false);
  const text = codes.join("\n");
  return (
    <div className={"grid gap-4 " + (className ?? "")}>
      <div className="grid gap-2">
        <p className="text-sm font-medium">Save your backup codes</p>
        <p className="text-sm text-muted-foreground">Each code signs you in once if your phone is not at hand. Keep them somewhere safe — they are shown only now.</p>
      </div>
      <ul className="grid grid-cols-2 gap-2 rounded-md border p-3 font-mono text-sm" aria-label="Backup codes">
        {codes.map((c) => <li key={c} className="select-all">{c}</li>)}
      </ul>
      <div className="flex gap-3">
        <button type="button" className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)}
          onClick={() => { void navigator.clipboard?.writeText(text).then(() => setCopied(true), () => undefined); }}>
          {copied ? "Copied" : "Copy"}
        </button>
        <a className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)} download="backup-codes.txt"
          href={`data:text/plain;charset=utf-8,${encodeURIComponent(text + "\n")}`}>Download</a>
      </div>
      {onDone && <button type="button" className={BUTTON_BONES + (look.button ?? buttonClass)} onClick={onDone}>{doneLabel}</button>}
    </div>
  );
}

export interface AuthenticatorState {
  /** "off": not offered to this person; "optional": theirs to turn on or off; "required": set up at sign-in. */
  rule: "off" | "optional" | "required";
  on: boolean;
  settingUp: boolean;
  backupCodesLeft: number;
}

/** The signed-in person's authenticator app, for an account page: `start()`
 *  begins setting it up (`enrolment`), `confirm(code)` turns it on,
 *  `turnOff(code)` where the rule leaves it optional, `renewCodes(code)` a
 *  fresh list of backup codes (`backupCodes`, shown once). */
export function useAuthenticator() {
  const [state, setState] = React.useState<AuthenticatorState | null>(null);
  const [enrolment, setEnrolment] = React.useState<AuthenticatorEnrolment | null>(null);
  const [backupCodes, setBackupCodes] = React.useState<string[] | null>(null);
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const load = React.useCallback(async () => {
    try {
      const res = await fetch(apiPath("/api/auth/authenticator"));
      if (res.ok) setState(await res.json());
    } catch { /* stays as it was */ }
  }, []);
  React.useEffect(() => { void load(); }, [load]);
  const call = React.useCallback(async (method: "POST" | "PUT" | "DELETE", body: Record<string, unknown> = {}) => {
    setPending(true); setError(null);
    try {
      const res = await fetch(apiPath("/api/auth/authenticator"), { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const out = await res.json().catch(() => null);
      if (!res.ok) { setError(messageOf(out, "That did not work. Try again.")); return null; }
      return out as Record<string, unknown>;
    } catch {
      setError("Check your connection and try again.");
      return null;
    } finally {
      setPending(false);
    }
  }, []);
  const start = React.useCallback(async () => {
    const out = await call("POST");
    if (out) setEnrolment({ secret: String(out.secret ?? ""), uri: String(out.uri ?? ""), backupCodes: (out.backupCodes as string[]) ?? [] });
    return !!out;
  }, [call]);
  const confirm = React.useCallback(async (code: string) => {
    const out = await call("PUT", { code });
    if (out) { setBackupCodes(enrolment?.backupCodes ?? []); setEnrolment(null); await load(); }
    return !!out;
  }, [call, enrolment, load]);
  const turnOff = React.useCallback(async (code?: string) => {
    const out = await call("DELETE", { code });
    if (out) { setEnrolment(null); await load(); }
    return !!out;
  }, [call, load]);
  const renewCodes = React.useCallback(async (code: string) => {
    const out = await call("POST", { code, backupCodes: true });
    if (out) { setBackupCodes((out.backupCodes as string[]) ?? []); await load(); }
    return !!out;
  }, [call, load]);
  return { state, enrolment, backupCodes, clearBackupCodes: () => setBackupCodes(null), start, confirm, turnOff, renewCodes, pending, error, reload: load };
}

/** The account page's authenticator section, as the platform draws it: set
 *  up, turn off (where optional), new backup codes. Renders nothing for a
 *  person no rule offers it to. */
export function AuthenticatorSettings({ className, look = {} }: { className?: string; look?: AuthLook }) {
  const a = useAuthenticator();
  const [code, setCode] = React.useState("");
  const [asking, setAsking] = React.useState<"off" | "codes" | null>(null);
  if (!a.state || (a.state.rule === "off" && !a.state.on)) return null;
  if (a.backupCodes) return <BackupCodes className={className} look={look} codes={a.backupCodes} onDone={a.clearBackupCodes} doneLabel="Done" />;
  if (a.enrolment) {
    return <AuthenticatorEnrol className={className} look={look} enrolment={a.enrolment} pending={a.pending} error={a.error}
      onSubmit={(c) => void a.confirm(c)} onBack={() => void a.turnOff()} />;
  }
  const s = a.state;
  return (
    <LookContext.Provider value={look}>
      <div className={"grid gap-3 " + (className ?? "")}>
        <p className="text-sm font-medium">Authenticator app</p>
        <p className="text-sm text-muted-foreground">
          {s.on ? `On. ${s.backupCodesLeft} backup ${s.backupCodesLeft === 1 ? "code" : "codes"} left.`
            : s.rule === "required" ? "Your account must use one; you will set it up at your next sign-in."
            : "Off. Turn it on to be asked for a code from your phone after your password."}
        </p>
        {!s.on && s.rule === "optional" && (
          <button type="button" disabled={a.pending} className={BUTTON_BONES + (look.button ?? buttonClass)} onClick={() => void a.start()}>Turn on</button>
        )}
        {s.on && !asking && (
          <div className="flex gap-3">
            <button type="button" className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)} onClick={() => setAsking("codes")}>New backup codes</button>
            {s.rule !== "required" && <button type="button" className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)} onClick={() => setAsking("off")}>Turn off</button>}
          </div>
        )}
        {s.on && asking && (
          <form className="grid gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const done = asking === "off" ? await a.turnOff(code) : await a.renewCodes(code);
            if (done) { setAsking(null); setCode(""); }
          }}>
            <Field id="auth-settings-code" label="A code from your authenticator app, or a backup code" required>
              <input id="auth-settings-code" autoComplete="one-time-code" maxLength={12} required className={look.input ?? inputClass}
                value={code} onChange={(e) => setCode(e.target.value.trim())} />
            </Field>
            <div className="flex gap-3">
              <button type="submit" disabled={a.pending || code.length < 6} className={BUTTON_BONES + (look.button ?? buttonClass)}>
                {a.pending && <Spinner />}{asking === "off" ? "Turn off" : "Make new codes"}
              </button>
              <button type="button" className={BUTTON_BONES + (look.secondary ?? secondaryButtonClass)} onClick={() => { setAsking(null); setCode(""); }}>Cancel</button>
            </div>
          </form>
        )}
        {a.error && <p role="alert" className="text-sm text-destructive">{a.error}</p>}
      </div>
    </LookContext.Provider>
  );
}

// ── How long a session lasts (`sessionMaxHours`, `idleMinutes`) ───────────

/** Why the browser signed the person out, as the sign-in page is told
 *  (`/login?signedOut=idle`), in words. */
export function signedOutMessage(reason: string | null | undefined): string | null {
  if (reason === "idle") return "You were signed out after a period of inactivity. Sign in again to go on.";
  if (reason === "expired") return "Your session reached its time limit. Sign in again to go on.";
  return null;
}

const ACTIVITY = ["pointerdown", "keydown", "wheel", "touchstart", "scroll"] as const;

/**
 * THE BROWSER'S SIDE OF A SESSION'S LIMITS. Where the person's rule ends a
 * session after so long idle or so many hours (`session.limits`, from the
 * server), this watches for activity, tells the server of it at most once a
 * minute (so the server's own measure agrees), and signs the person out when
 * the time is up — to the sign-in page, which says why. The server refuses the
 * session either way; this is what makes the end visible. Renders nothing; a
 * person no rule limits is not watched.
 */
export function SessionLimits({ signInPath = "/login" }: { signInPath?: string }) {
  const { data, status } = useSession();
  const limits = (data as { limits?: { idleMinutes?: number; endsAt?: number } } | null)?.limits ?? null;
  const lastInput = React.useRef(Date.now());
  const lastPing = React.useRef(Date.now());
  const ended = React.useRef(false);
  const end = React.useCallback((reason: "idle" | "expired") => {
    if (ended.current) return;
    ended.current = true;
    void signOut({ callbackUrl: apiPath(`${signInPath}?signedOut=${reason}`) });
  }, [signInPath]);
  React.useEffect(() => {
    if (status !== "authenticated" || !limits) return;
    ended.current = false;
    lastInput.current = Date.now();
    const idleMs = limits.idleMinutes ? limits.idleMinutes * 60_000 : 0;
    const check = () => {
      const now = Date.now();
      if (limits.endsAt && now >= limits.endsAt) return end("expired");
      if (idleMs && now - lastInput.current >= idleMs) return end("idle");
    };
    const onInput = () => {
      const now = Date.now();
      if (idleMs && now - lastInput.current >= idleMs) return end("idle");
      lastInput.current = now;
      // ACTIVITY REACHES THE SERVER, which measures idleness by requests.
      if (now - lastPing.current > 60_000) { lastPing.current = now; void getSession(); }
    };
    ACTIVITY.forEach((e) => window.addEventListener(e, onInput, { passive: true }));
    document.addEventListener("visibilitychange", check);
    const timer = window.setInterval(check, 15_000);
    return () => {
      ACTIVITY.forEach((e) => window.removeEventListener(e, onInput));
      document.removeEventListener("visibilitychange", check);
      window.clearInterval(timer);
    };
  }, [status, limits?.idleMinutes, limits?.endsAt, end]); // eslint-disable-line react-hooks/exhaustive-deps
  // THE SERVER ENDED IT FIRST (a laptop that slept, a tab left in the
  // background): the session is gone while the limit had passed — say why.
  const had = React.useRef<typeof limits>(null);
  React.useEffect(() => {
    if (status === "authenticated" && limits) { had.current = limits; return; }
    const was = had.current;
    if (status !== "unauthenticated" || !was || ended.current) return;
    const now = Date.now();
    if (was.endsAt && now >= was.endsAt) end("expired");
    else if (was.idleMinutes && now - lastInput.current >= was.idleMinutes * 60_000 - 60_000) end("idle");
  }, [status, limits, end]);
  return null;
}

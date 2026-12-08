"use client";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { useLogin } from "@/hooks/useLogin";
import { BrandMark, BRAND_LOGO } from "@/components/BrandMark";
import { AuthenticatorEnrol, BackupCodes, SignInMethods, signedOutMessage } from "@/sdk/auth";
import { AUTH_IDENTITY } from "@/contracts/auth-identity";

/**
 * Auth page — COMPOSED PER APP.
 *
 * an auth placeholder is replaced at generation time with the layout chosen by
 * the project's design DNA, so no two generated apps share a sign-in screen.
 * The brand panel is painted from the app's OWN palette (CSS gradients over
 * --primary/--accent) rather than a stock photo, which is what made every
 * previous app open on the same purple image.
 *
 * Layouts: split-editorial | centered-minimal | brand-wash | side-panel |
 *          top-anchored | split-reversed
 */
const APP_NAME = "__APP_NAME__";

/**
 * THE PROJECTED MODULE FIRST, THE PLACEHOLDER SECOND, A PLAIN SENTENCE LAST.
 *
 * `AUTH_IDENTITY` is rewritten from the Blueprint on every projection, so a
 * design changed after the first build reaches this screen — which a
 * an auth placeholder placeholder could not, being replaced once and then
 * gone. The sentence beside each is what an application that states nothing
 * keeps, and it is a real sentence rather than a placeholder, so there is
 * nothing left that could ship unfilled (`assembly` refuses that, rightly).
 */
const said = (stated: string, fallback: string) => stated.trim() || fallback;

const AUTH_LAYOUT = said(AUTH_IDENTITY.layout, "split-editorial");
const HEADLINE = said(AUTH_IDENTITY.headline, `Welcome to ${APP_NAME}`);
const SUBHEAD = said(AUTH_IDENTITY.subhead, `Sign in to continue to ${APP_NAME}.`);
const FORM_TITLE = said(AUTH_IDENTITY.title, "Welcome back");
const FORM_SUB = said(AUTH_IDENTITY.sub, `Sign in to ${APP_NAME}`);

function LoginForm() {
  // Honour ?callbackUrl=… and fall back to "/" — a REAL route. (The hook's own
  // default points at a route GROUP, which has no URL, so always pass one.)
  const search = useSearchParams();
  const callbackUrl = search.get("callbackUrl") || "";
  // Signed out by the session's limits (`SessionLimits`): said, not silent.
  const signedOut = signedOutMessage(search.get("signedOut"));
  // NOTE: the hook's contract is `isLoading` / `handleSubmit` — destructuring
  // `loading` / `onSubmit` yields undefined, the form loses its handler and
  // does a NATIVE GET submit (URL becomes "/login?" and nothing happens).
  const { email, setEmail, password, setPassword, code, setCode, remember, setRemember, step, stop, enrolment, error, isLoading,
          handleSubmit, resend, back, finish, submitCode } = useLogin(callbackUrl);
  // AN AUTHENTICATOR APP TO SET UP (the role's rule requires one): no session
  // until the first code from it; then the backup codes, shown once.
  if (step === "enrol" && enrolment) {
    return (
      <div className="w-full max-w-sm">
        <AuthenticatorEnrol enrolment={enrolment} pending={isLoading} error={error || null} submitLabel="Turn on and sign in"
          onSubmit={submitCode} onBack={back} />
      </div>
    );
  }
  if (step === "backupCodes" && enrolment) {
    return <div className="w-full max-w-sm"><BackupCodes codes={enrolment.backupCodes} onDone={finish} /></div>;
  }
  // TWO-STEP: the password was right and a code was emailed (or is the
  // authenticator app's to give); no session yet.
  if (step === "code" && stop?.method === "authenticator") {
    return (
      <form onSubmit={handleSubmit} className="w-full max-w-sm space-y-5">
        <div className="space-y-1.5">
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">Enter your code</h1>
          <p className="text-sm text-muted-foreground">The 6-digit code your authenticator app shows for this account, or one of your backup codes.</p>
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <div className="space-y-1.5">
          <label htmlFor="code" className="text-sm font-medium text-foreground">Code</label>
          <input id="code" autoComplete="one-time-code" maxLength={12} required value={code}
            onChange={(e) => setCode(e.target.value.trim())}
            className="w-full rounded-[var(--radius)] border border-input bg-background px-3 py-2 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
        </div>
        <button type="submit" disabled={isLoading || code.length < 6}
          className="w-full rounded-[var(--radius)] bg-primary px-3 py-2.5 text-sm font-medium text-primary-foreground shadow-sm transition hover:opacity-90 disabled:opacity-50">
          {isLoading ? "Checking…" : "Sign in"}
        </button>
        <button type="button" onClick={back} className="text-sm text-muted-foreground hover:underline">Back</button>
      </form>
    );
  }
  if (step === "code") {
    return (
      <form onSubmit={handleSubmit} className="w-full max-w-sm space-y-5">
        <div className="space-y-1.5">
          <h1 className="text-2xl font-semibold tracking-tight text-foreground">Check your email</h1>
          <p className="text-sm text-muted-foreground">We sent a 6-digit code to {stop?.sentTo ?? email}. It works for 10 minutes.</p>
          {stop?.notice && <p className="text-xs text-muted-foreground">The code could not be emailed: {stop.notice}</p>}
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <div className="space-y-1.5">
          <label htmlFor="code" className="text-sm font-medium text-foreground">Code</label>
          <input id="code" inputMode="numeric" autoComplete="one-time-code" maxLength={6} required value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
            className="w-full rounded-[var(--radius)] border border-input bg-background px-3 py-2 text-sm tracking-[0.4em] text-foreground outline-none focus:ring-2 focus:ring-ring" />
        </div>
        <label className="flex items-center gap-2 text-sm text-foreground">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          Trust this browser for 30 days
        </label>
        <button type="submit" disabled={isLoading || code.length !== 6}
          className="w-full rounded-[var(--radius)] bg-primary px-3 py-2.5 text-sm font-medium text-primary-foreground shadow-sm transition hover:opacity-90 disabled:opacity-50">
          {isLoading ? "Checking…" : "Sign in"}
        </button>
        <div className="flex justify-between text-sm">
          <button type="button" onClick={back} className="text-muted-foreground hover:underline">Back</button>
          <button type="button" onClick={resend} disabled={isLoading} className="font-medium text-primary hover:underline">Send a new code</button>
        </div>
      </form>
    );
  }
  return (
    <form onSubmit={handleSubmit} className="w-full max-w-sm space-y-5">
      <div className="space-y-1.5">
        <h1 className="text-2xl font-semibold tracking-tight text-foreground">
          {FORM_TITLE}
        </h1>
        <p className="text-sm text-muted-foreground">
          {FORM_SUB}
        </p>
      </div>
      {signedOut && !error && <p className="text-sm text-muted-foreground">{signedOut}</p>}
      {error && <p className="text-sm text-destructive">{error}</p>}
      <div className="space-y-1.5">
        <label htmlFor="email" className="text-sm font-medium text-foreground">Email</label>
        <input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)}
          className="w-full rounded-[var(--radius)] border border-input bg-background px-3 py-2 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
      </div>
      <div className="space-y-1.5">
        <label htmlFor="password" className="text-sm font-medium text-foreground">Password</label>
        <input id="password" type="password" required value={password} onChange={(e) => setPassword(e.target.value)}
          className="w-full rounded-[var(--radius)] border border-input bg-background px-3 py-2 text-sm text-foreground outline-none focus:ring-2 focus:ring-ring" />
      </div>
      <button type="submit" disabled={isLoading}
        className="w-full rounded-[var(--radius)] bg-primary px-3 py-2.5 text-sm font-medium text-primary-foreground shadow-sm transition hover:opacity-90 disabled:opacity-50">
        {isLoading ? "Signing in…" : "Sign in"}
      </button>
      <p className="text-center text-sm">
        <a href="/reset-password" className="text-primary hover:underline">Forgot password?</a>
      </p>
      <SignInMethods email={email} />
      <p className="text-center text-sm text-muted-foreground">
        Don&apos;t have an account? <a href="/signup" className="font-medium text-primary hover:underline">Sign up</a>
      </p>
    </form>
  );
}

/**
 * How this screen says which application it is.
 *
 * Written once because the layouts below wanted it in three sizes and three
 * places, and three copies of a lockup is how two of them drift.
 *
 * THE MARK REPLACES THE WHOLE LOCKUP, not just the square. The square-plus-name
 * is what this page drew when it had no image: a decoration and, beside it, the
 * information. A logo IS how a company writes its name, so setting one next to
 * the name in text reads as a stutter — "Bright Care | Bright Care" — and it is
 * worst exactly where the mark is a wordmark, which is what most of them are.
 * Nothing is lost for an icon-only mark either: the form's own subtitle one line
 * below says "Sign in to <app>".
 *
 * (The rail in the component library keeps both, because a rail names the
 * application nowhere else and hides the text when it is collapsed anyway.)
 */
function Lockup({ size }: { size: 36 | 48 }) {
  if (BRAND_LOGO) return <BrandMark height={size} />;
  const box = size === 48 ? "h-12 w-12 text-lg" : "h-9 w-9 text-sm";
  const name = size === 48 ? "text-xl" : "text-base";
  return (
    <>
      <span
        className={`grid ${box} place-items-center rounded-[var(--radius)] font-bold text-primary-foreground`}
        style={{ background: "linear-gradient(140deg, hsl(var(--primary)), hsl(var(--accent)))" }}
      >
        {APP_NAME.slice(0, 1)}
      </span>
      <span
        className={`${name} font-semibold tracking-tight text-foreground`}
        style={{ fontFamily: "var(--font-heading)" }}
      >
        {APP_NAME}
      </span>
    </>
  );
}

/** Brand surface painted from the app's palette — never a stock image. */
function BrandPanel({ variant }: { variant: "full" | "panel" }) {
  return (
    <div
      // The design's own gradient (tokens.css `.bg-brand-gradient`), which falls
      // back to primary → accent when the design states no stops of its own.
      className="bg-brand-gradient relative flex h-full flex-col justify-between overflow-hidden p-10 lg:p-12"
    >
      {/* Depth: soft radial bloom + a fine grid — geometry, not clip-art. */}
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-[0.22]"
        style={{ background: "radial-gradient(120% 80% at 15% 10%, rgba(255,255,255,.65), transparent 60%)" }} />
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-[0.10]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(255,255,255,.6) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,.6) 1px, transparent 1px)",
          backgroundSize: "44px 44px",
        }} />
      <div className="relative z-10 text-lg font-semibold text-white">{APP_NAME}</div>
      <div className="relative z-10 space-y-3">
        <h2 className={`font-semibold leading-tight text-white ${variant === "full" ? "text-4xl lg:text-5xl" : "text-3xl"}`}
          style={{ fontFamily: "var(--font-heading)" }}>
          {HEADLINE}
        </h2>
        <p className="max-w-md text-sm leading-relaxed text-white/85">{SUBHEAD}</p>
      </div>
      <div className="relative z-10 text-xs text-white/70">© {APP_NAME}</div>
    </div>
  );
}

// The form half of every panel layout (split-editorial, split-reversed,
// side-panel). Those layouts put ALL their visual structure in the brand
// aside — which is `hidden lg:block`, so under 1024px the aside vanishes
// and the form was left floating on a flat background with no surface,
// no brand and no edges. The card is what `centered-minimal` and
// `brand-wash` already give their forms; there was no reason the panel
// layouts should be the exception, and every narrow viewport paid for it.
// The lockup is `lg:hidden` on purpose: above lg the aside carries the
// brand, below it nothing else names the app.
const FormPane = ({ className = "" }: { className?: string }) => (
  <div className={`flex flex-1 items-center justify-center bg-background p-6 ${className}`}>
    <div className="w-full max-w-md rounded-[var(--radius)] border border-border bg-card p-8 shadow-sm">
      {/* `lg:hidden` because above lg the brand aside carries the identity —
          but what it carries is the NAME, in text, over a gradient. A mark
          belongs on this card, which is `bg-card` and neutral, and not on a
          coloured wash whose contrast against someone's logo we cannot know.
          So when there IS a mark the lockup shows at every width; the three
          panel layouts (split-editorial, split-reversed, side-panel) otherwise
          showed no logo at all on a desktop, which is most of them. */}
      <div className={`mb-8 flex items-center gap-3${BRAND_LOGO ? "" : " lg:hidden"}`}>
        <Lockup size={36} />
      </div>
      <Suspense fallback={<div className="text-sm text-muted-foreground">Loading…</div>}>
        <LoginForm />
      </Suspense>
    </div>
  </div>
);

export default function LoginPage() {
  switch (AUTH_LAYOUT) {
    // Form first, brand panel on the RIGHT — mirrors the industry default.
    case "split-reversed":
      return (
        <main className="flex min-h-screen">
          <FormPane />
          <aside className="hidden w-1/2 lg:block"><BrandPanel variant="panel" /></aside>
        </main>
      );

    // Narrow brand strip, generous form area.
    case "side-panel":
      return (
        <main className="flex min-h-screen">
          <aside className="hidden w-[38%] lg:block"><BrandPanel variant="panel" /></aside>
          <FormPane />
        </main>
      );

    // Single centred card on the app's tinted canvas — quiet and premium.
    case "centered-minimal":
      return (
        <main className="flex min-h-screen items-center justify-center bg-background p-6">
          <div className="w-full max-w-md rounded-[var(--radius)] border border-border bg-card p-8 shadow-sm">
            {/* This layout is "quiet and premium" — a single card and nothing
                else — and it stays that way for an application with no mark.
                One that HAS a mark is signing its own front door, which is the
                whole point of giving us one. */}
            {BRAND_LOGO && (
              <div className="mb-8 flex items-center gap-3"><Lockup size={36} /></div>
            )}
            <Suspense fallback={<div className="text-sm text-muted-foreground">Loading…</div>}>
              <LoginForm />
            </Suspense>
          </div>
        </main>
      );

    // Full-bleed brand wash with a floating glass form card.
    case "brand-wash":
      return (
        <main className="relative min-h-screen">
          <div className="absolute inset-0"><BrandPanel variant="full" /></div>
          <div className="relative z-10 flex min-h-screen items-center justify-end p-6 lg:p-16">
            <div className="w-full max-w-md rounded-[var(--radius)] bg-card/95 p-8 shadow-2xl backdrop-blur">
              {BRAND_LOGO && (
                <div className="mb-8 flex items-center gap-3"><Lockup size={36} /></div>
              )}
              <Suspense fallback={<div className="text-sm text-muted-foreground">Loading…</div>}>
                <LoginForm />
              </Suspense>
            </div>
          </div>
        </main>
      );

    // Logo above a borderless form — maximum air, no chrome.
    case "top-anchored":
      return (
        <main className="min-h-screen bg-background">
          <div className="mx-auto flex min-h-screen max-w-md flex-col items-center justify-center px-6">
            <div className="mb-10 flex flex-col items-center gap-3">
              <Lockup size={48} />
            </div>
            <Suspense fallback={<div className="text-sm text-muted-foreground">Loading…</div>}>
              <LoginForm />
            </Suspense>
          </div>
        </main>
      );

    // split-editorial (default): 50/50 brand statement + form.
    default:
      return (
        <main className="flex min-h-screen">
          <aside className="hidden w-1/2 lg:block"><BrandPanel variant="panel" /></aside>
          <FormPane />
        </main>
      );
  }
}

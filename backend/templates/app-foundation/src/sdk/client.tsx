"use client";
// The app SDK — client half. How a page's `view.tsx` makes something happen:
// every change to data runs a workflow the Blueprint declares, and each one is
// typed by its inputs (`./workflows`, projected). A form that leaves a required
// input out, or a button that passes a field the workflow does not take, does
// not compile.

import { apiPath } from "@/lib/api-path";
import * as React from "react";
import { useRouter } from "next/navigation";
import { useSession } from "next-auth/react";
import { toast } from "sonner";
import type { Workflow } from "./workflows";
// The permission matrix, projected from the Blueprint (App settings → Permissions).
import { can as canFor, canSee as canSeeFor, mayRun as mayRunFor, type Seen } from "@/lib/permissions";
import { fileUrl } from "./files";
import { roundPoint, isPoint, type GeoPoint } from "./geo";

export { WidgetView, chartPropsFor, type WidgetViewData, type WidgetViewProps } from "./widget-view";
export { SignInForm, SignInMethods, ProviderLogo, SignUpForm, useSignIn, useSignInMethods, useMagicLink, continueWith, signUpWith, useSignUp, usePasswordReset, useTwoStep, useSignedInDevices, stopMessage, signupFields, useAuthenticator, AuthenticatorEnrol, AuthenticatorSettings, BackupCodes, QrCode, SessionLimits, signedOutMessage, fetchEnrolment, type AuthenticatorEnrolment, type AuthenticatorState, type AccountField, type SignInMethods as SignInMethodList, type SignInStop, type SignedInDevice, type AuthLook, type AuthWords, type AuthFormProps } from "./auth";
export type { ChartSelection } from "@tentoroforge/library";
export { distanceKm, formatDistance, parseNear, type GeoPoint } from "./geo";

type Json = Record<string, unknown>;

/**
 * A SCREEN THAT CHANGES WHILE SOMEONE WATCHES — an orders board, a rider's
 * live trip, live operations: the page's own `load` runs again every
 * `seconds` while the tab is visible, at once when the person comes back to
 * it, and not at all while it is hidden. What the person is typing stays: a
 * refresh re-reads the data, it does not remount the screen.
 *
 *   export default function View(props: Props) { useLive(10); … }
 */
export function useLive(seconds = 10): void {
  const router = useRouter();
  React.useEffect(() => {
    if (typeof document === "undefined") return;
    const every = Math.max(3, seconds) * 1000;
    let timer: ReturnType<typeof setInterval> | null = null;
    const tick = () => { if (document.visibilityState === "visible") router.refresh(); };
    const start = () => { if (!timer) timer = setInterval(tick, every); };
    const stop = () => { if (timer) { clearInterval(timer); timer = null; } };
    const seen = () => { if (document.visibilityState === "visible") { tick(); start(); } else stop(); };
    start();
    document.addEventListener("visibilitychange", seen);
    return () => { stop(); document.removeEventListener("visibilitychange", seen); };
  }, [router, seconds]);
}

export interface RunResult {
  ok: boolean;
  /** What the workflow returned — its receipt: status, the record it wrote if
   *  any, and `reply`, the values its end declared for this page by name. */
  result: Json;
  error: string | null;
}

/** `silent` QUIETS SUCCESS, NOT FAILURE — unless the page says the failure
 *  itself. A page that reads what the run answered (`r.ok`, `r.error`) or
 *  shows the hook's `error` says it; one that does neither ("Mark all read",
 *  a background save) gets the toast, so a tap that failed is never a dead
 *  tap (DITANS, 2026-12-21: 11 of 154 silent runs said nothing on failure).
 *  The check runs after the caller's own next step. */
export function unlessRead(outcome: RunResult, shown: () => boolean, say: () => void): RunResult {
  let read = false;
  const seen: RunResult = {
    get ok() { read = true; return outcome.ok; },
    get result() { read = true; return outcome.result; },
    get error() { read = true; return outcome.error; },
  };
  setTimeout(() => { if (!read && !shown()) say(); }, 0);
  return seen;
}

function humanError(result: Json, status: number): string {
  const e = result.error;
  if (typeof e === "string" && e) return e;
  if (e && typeof e === "object" && typeof (e as Json).message === "string") return String((e as Json).message);
  return `Something went wrong (${status}).`;
}

/**
 * WHAT THE BUSINESS RULES SAY ABOUT WHAT IS BEING TYPED — asked of the app's
 * own rules (`/api/form-rules`), never written into the page. A screen that
 * hard-coded a rule's limit kept asking by the old limit after the rule was
 * changed; a screen that asks the rules follows every change.
 *
 *   const rules = useRuleHints("<Model>", { <field>: value });           // a new record
 *   const rules = useRuleHints("<Model>", values, { id, previous });     // editing one
 *   rules.required("<field>")   // true when a rule makes it required now
 *   rules.hidden("<field>")     // true when a rule hides it now
 *   rules.message("<field>")    // the rule's own sentence, when it has one
 *   rules.errors                // what a save of these values would be stopped for
 *
 * Asked a moment after the values stop changing; until the first answer every
 * question says "no" (the save still checks every rule).
 */
export interface RuleHints {
  required: (field: string) => boolean;
  hidden: (field: string) => boolean;
  readonly: (field: string) => boolean;
  message: (field: string) => string | undefined;
  errors: string[];
  patches: Json;
  pending: boolean;
}

/** What the form is: an edit form passes the record's `id` and, best, the
 *  record as it was loaded (`previous`) — so rules about a change are asked as
 *  a change, not as a new record. A number is the old `delayMs`. */
export type RuleHintsOptions = { id?: string | number | null; previous?: Json | null; delayMs?: number };

export function useRuleHints(model: string, values: Json, options: RuleHintsOptions | number = {}): RuleHints {
  const opts: RuleHintsOptions = typeof options === "number" ? { delayMs: options } : options ?? {};
  const delayMs = opts.delayMs ?? 250;
  const id = opts.id ?? undefined;
  const prevKey = opts.previous ? JSON.stringify(opts.previous) : "";
  const [answer, setAnswer] = React.useState<{ hints: Array<Record<string, unknown>>; errors: string[]; patches: Json }>(
    { hints: [], errors: [], patches: {} });
  const [pending, setPending] = React.useState(false);
  const key = JSON.stringify(values ?? {});
  React.useEffect(() => {
    let live = true;
    setPending(true);
    const t = setTimeout(async () => {
      try {
        const res = await fetch(apiPath("/api/form-rules"), {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            model, values: JSON.parse(key),
            ...(id !== undefined && id !== null && id !== "" ? { id } : {}),
            ...(prevKey ? { previous: JSON.parse(prevKey) } : {}),
          }),
        });
        const body = (await res.json().catch(() => ({}))) as Json;
        if (live) setAnswer({
          hints: Array.isArray(body.formHints) ? (body.formHints as Array<Record<string, unknown>>) : [],
          errors: Array.isArray(body.errors) ? (body.errors as string[]) : [],
          patches: (body.patches && typeof body.patches === "object" ? body.patches : {}) as Json,
        });
      } catch { /* no answer: the form behaves as if there were no hints; the save still checks */ }
      finally { if (live) setPending(false); }
    }, delayMs);
    return () => { live = false; clearTimeout(t); };
  }, [model, key, delayMs, id, prevKey]);
  // ANY rule that requires, hides or locks a field does: a "not required" from
  // one rule's Otherwise never cancels another rule's "required" — the save
  // checks every rule, so the form must show what the save will ask for.
  const any = (field: string, test: (h: Record<string, unknown>) => boolean) =>
    answer.hints.some((h) => h.field === field && test(h));
  return {
    required: (f) => any(f, (h) => h.required === true),
    hidden: (f) => any(f, (h) => h.visible === false || h.hidden === true),
    readonly: (f) => any(f, (h) => h.readonly === true),
    message: (f) => {
      const h = answer.hints.find((x) => x.field === f && x.required === true && typeof x.message === "string" && x.message)
        ?? answer.hints.find((x) => x.field === f && typeof x.message === "string" && x.message);
      return h ? String(h.message) : undefined;
    },
    errors: answer.errors,
    patches: answer.patches,
    pending,
  };
}

/** Run a workflow from the page. The data the page shows is refreshed after
 *  it succeeds; `redirectTo` navigates instead. */
export function useWorkflow<I extends Json>(
  workflow: Workflow<I>,
  options: { successMessage?: string; redirectTo?: string; silent?: boolean } = {},
) {
  const router = useRouter();
  const [pending, setPending] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  // Whether the page shows `error` itself (it read it while drawing).
  const shown = React.useRef(false);

  const run = React.useCallback(async (input: I): Promise<RunResult> => {
    setPending(true);
    setError(null);
    try {
      const res = await fetch(apiPath(`/api/workflows/${encodeURIComponent(workflow.id)}/execute`), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input }),
      });
      const result = (await res.json().catch(() => ({}))) as Json;
      const failed = !res.ok || Boolean(result.error) || result.status === "failed";
      if (failed) {
        const message = humanError(result, res.status);
        setError(message);
        // REFUSED is the workflow's rules saying no — its end says why, in the
        // person's words, so that sentence IS the toast. Anything else broke.
        const say = () => {
          if (result.refused === true) toast.error(message);
          else toast.error(`${workflow.name} failed`, { description: message });
        };
        if (!options.silent) say();
        else return unlessRead({ ok: false, result, error: message }, () => shown.current, say);
        return { ok: false, result, error: message };
      }
      if (!options.silent) toast.success(options.successMessage ?? `${workflow.name} — done`);
      // The notification bell looks again: this run may have told someone something.
      if (typeof window !== "undefined") window.dispatchEvent(new Event("forge:workflow-done"));
      // AFTER the caller's own next step. A page that opens what the run made
      // (`router.push(href(pages.x, { id: result.id }))` right after `await run()`)
      // navigates first; a refresh queued ahead of it could leave the page where
      // it was — SnapIT stayed on "Identifying product" with its result loaded.
      // THE RUN'S OWN `redirect` WINS: its end declared where the person goes
      // next — an outside address a step produced (a hosted checkout) is
      // left to the browser, a route of this application to the router.
      const go = typeof result.redirect === "string" && result.redirect ? String(result.redirect) : options.redirectTo;
      if (go && /^https?:\/\//i.test(go)) window.location.assign(go);
      else if (go) router.push(go);
      else setTimeout(() => router.refresh(), 0);
      return { ok: true, result, error: null };
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      const say = () => toast.error(`${workflow.name} failed`, { description: message });
      if (!options.silent) say();
      else return unlessRead({ ok: false, result: {}, error: message }, () => shown.current, say);
      return { ok: false, result: {}, error: message };
    } finally {
      setPending(false);
    }
  }, [workflow.id, workflow.name, options.successMessage, options.redirectTo, options.silent, router]);

  return { run, pending, get error() { shown.current = true; return error; } };
}

// ---------------------------------------------------------------------------
// Permissions
// ---------------------------------------------------------------------------

/** What the signed-in person may do, from the permission matrix. */
export interface Permissions {
  /** The session's role; null signed out (or while the session is read). */
  role: string | null;
  /** False while the session is still being read. */
  ready: boolean;
  /** May they do `action` on `subject` — a record kind (`"Invoice"`) or a process? */
  can(action: string, subject: string): boolean;
  /** Is this module, or this section of a page (`{ page: "/support", section: "refunds" }`), theirs to see? */
  canSee(what: Seen): boolean;
  /** May they start this process — what a button that runs it asks. */
  mayRun(workflow: string | { id: string }): boolean;
}

/**
 * WHAT THIS PERSON MAY DO, ASKED WHERE THE CONTROL IS DRAWN. The server routes
 * refuse an action the role lacks; a control for it was still drawn, pressed
 * and refused. This reads the same matrix (`@/lib/permissions`) with the
 * session's role, so a control the role cannot use is not drawn at all.
 *
 * While the session is still being read, only what nothing restricts (or a
 * public page allows) is answered yes: a restricted control appears once the
 * role is known rather than flashing up for someone it is not for.
 *
 *   const { can, canSee } = useCan();
 *   {can("approve", "Invoice") && <WorkflowButton … />}
 *   {canSee({ page: "/support", section: "refunds" }) && <Refunds … />}
 */
export function useCan(): Permissions {
  const { data, status } = useSession();
  const raw = (data?.user as { role?: unknown } | undefined)?.role;
  const role = status === "authenticated" && raw != null ? String(raw) : null;
  const signedIn = status === "authenticated";
  return React.useMemo<Permissions>(() => ({
    role,
    ready: status !== "loading",
    can: (action, subject) => canFor(role, action, subject, { signedIn }),
    canSee: (what) => canSeeFor(role, what, { signedIn }),
    mayRun: (workflow) => mayRunFor(role, typeof workflow === "string" ? workflow : workflow.id, { signedIn }),
  }), [role, signedIn, status]);
}

/** Its children only for a person who may: `<Can action="export" subject="Invoice">…</Can>`,
 *  `<Can see={{ page: "/support", section: "refunds" }}>…</Can>`. */
export function Can({ action, subject, see, run, children, otherwise = null }: {
  action?: string;
  subject?: string;
  see?: Seen;
  run?: string | { id: string };
  children?: React.ReactNode;
  otherwise?: React.ReactNode;
}) {
  const p = useCan();
  const yes = (action === undefined || subject === undefined || p.can(action, subject))
    && (see === undefined || p.canSee(see))
    && (run === undefined || p.mayRun(run));
  return <>{yes ? children : otherwise}</>;
}

// ---------------------------------------------------------------------------
// Forms
// ---------------------------------------------------------------------------

export interface Option {
  label: string;
  value: string;
}

/** What a field's own control is handed when it draws itself (`render`):
 *  the form still holds the value, checks it and sends it. */
export interface FieldControl<V> {
  id: string;
  value: V | undefined;
  onChange: (value: V | undefined) => void;
  required: boolean;
}

/** How one workflow input is collected. `value` fixes it instead (the record
 *  the page is about, the decision a button stands for) and renders nothing.
 *  `span: "full"` takes the whole row of a two-column form. `render` draws
 *  the control yourself — chips, a stepper, a calendar, a map — while the
 *  form keeps the wiring. */
export type FieldSpec<V> =
  | { value: V }
  | ((V extends number
      ? { label: string; span?: "full"; kind?: "number"; placeholder?: string; help?: string; min?: number; max?: number; step?: number }
      : V extends boolean
        ? { label: string; span?: "full"; kind?: "checkbox" | "switch"; help?: string }
        : V extends string[]
          ? { label: string; span?: "full"; kind: "tags" | "multiselect"; options?: Option[]; help?: string }
          : V extends GeoPoint
            ? { label: string; span?: "full"; kind: "location"; help?: string }
          : { label: string; span?: "full";
              kind?: "text" | "textarea" | "email" | "date" | "time" | "datetime" | "select" | "password" | "url" | "tel" | "image" | "file";
              accept?: string;
              options?: Option[]; placeholder?: string; help?: string })
    & { render?: (control: FieldControl<V>) => React.ReactNode });

type RequiredKeys<T> = { [K in keyof T]-?: undefined extends T[K] ? never : K }[keyof T];
type OptionalKeys<T> = { [K in keyof T]-?: undefined extends T[K] ? K : never }[keyof T];

/** One entry per input: every required input MUST have one. */
export type FieldMap<I> =
  { [K in RequiredKeys<I>]: FieldSpec<NonNullable<I[K]>> } &
  { [K in OptionalKeys<I>]?: FieldSpec<NonNullable<I[K]>> };

const inputClass =
  "flex h-10 w-full rounded-md border border-input bg-background px-3 py-2 text-sm ring-offset-background " +
  "placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring " +
  "focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50";

function Field({ name, spec, value, required, onChange, wide = true }: {
  name: string; spec: Exclude<FieldSpec<unknown>, { value: unknown }> & Record<string, unknown>;
  value: unknown; required: boolean; onChange: (v: unknown) => void;
  /** The form has two columns, so a long field may take both. */
  wide?: boolean;
}) {
  const id = `f-${name}`;
  const kind = (spec.kind as string | undefined) ?? "text";
  const options = (spec.options as Option[] | undefined) ?? [];
  const help = spec.help ? <p className="text-xs text-muted-foreground">{String(spec.help)}</p> : null;
  // Required is the WORKFLOW's word (`workflow.required`), not the page's:
  // marked, and held by the browser before anything is sent.
  const label = (
    <label htmlFor={id} className="text-sm font-medium leading-none">
      {String(spec.label)}
      {required && <span aria-hidden="true" className="ml-0.5 text-destructive">*</span>}
    </label>
  );

  const render = spec.render as ((c: FieldControl<unknown>) => React.ReactNode) | undefined;
  if ((kind === "checkbox" || kind === "switch") && !render) {
    return (
      <div className="flex items-start gap-3 sm:col-span-2" data-forge-field={name}>
        <input id={id} type="checkbox" className="mt-0.5 h-4 w-4 rounded border-input accent-[hsl(var(--primary))]"
          checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
        <div className="grid gap-1">{label}{help}</div>
      </div>
    );
  }
  let control: React.ReactNode;
  if (render) {
    control = render({ id, value, onChange, required });
  } else if (kind === "textarea") {
    control = <textarea id={id} rows={4} required={required} className={inputClass + " h-auto min-h-[96px]"}
      placeholder={spec.placeholder as string | undefined}
      value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  } else if (kind === "select" || kind === "multiselect") {
    control = (
      <select id={id} required={required} className={inputClass} multiple={kind === "multiselect"}
        value={(value as string | string[]) ?? (kind === "multiselect" ? [] : "")}
        onChange={(e) => onChange(kind === "multiselect"
          ? Array.from(e.target.selectedOptions).map((o) => o.value) : e.target.value)}>
        {kind === "select" && <option value="">Choose…</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    );
  } else if (kind === "image") {
    control = <ImageUpload id={id} required={required} value={(value as string) ?? ""} onChange={onChange} />;
  } else if (kind === "file") {
    control = <FileUpload id={id} required={required} value={(value as string) ?? ""} onChange={onChange}
      accept={(spec as { accept?: string }).accept} />;
  } else if (kind === "location") {
    control = <LocationInput id={id} value={value} onChange={onChange} />;
  } else if (kind === "tags") {
    control = <input id={id} required={required} className={inputClass} placeholder="Comma separated"
      value={Array.isArray(value) ? (value as string[]).join(", ") : ""}
      onChange={(e) => onChange(e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} />;
  } else if (kind === "number") {
    control = <input id={id} type="number" required={required} className={inputClass}
      min={spec.min as number | undefined} max={spec.max as number | undefined} step={(spec.step as number | undefined) ?? "any"}
      placeholder={spec.placeholder as string | undefined}
      value={value === undefined || value === null ? "" : String(value)}
      onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} />;
  } else {
    // "time" is the browser's own picker; its value is always 24-hour HH:MM.
    // Med Tracker's "Preferred time" had to be a text box with a format hint
    // because this list had no time (2026-09-29).
    const type = kind === "datetime" ? "datetime-local" : kind;
    control = <input id={id} type={type} required={required} className={inputClass}
      placeholder={spec.placeholder as string | undefined}
      value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  }
  // A FULL-WIDTH FIELD SPANS TWO COLUMNS ONLY WHERE THERE ARE TWO. In a
  // one-column form the span made the grid an implicit second track and
  // pushed the other fields out of their card (kkb5mzo3's Add training,
  // 2026-11-23).
  return (
    <div className={"grid gap-2" + (wide && (kind === "textarea" || spec.span === "full") ? " sm:col-span-2" : "")} data-forge-field={name}>
      {label}{control}{help}
    </div>
  );
}

/** Store a picked image through the app's upload route; its id, or null. */
async function storeImage(file: File): Promise<string | null> {
  const body = new FormData();
  body.append("file", file);
  try {
    const res = await fetch(apiPath("/api/files/upload"), { method: "POST", body });
    const ref = res.ok ? ((await res.json()) as { id?: string }) : null;
    return ref?.id ?? null;
  } catch {
    return null;
  }
}

/** A `file` input — a document, a PDF, a spreadsheet: picked, stored at once,
 *  and the value is the stored file's id, the way an image's is. Asked to
 *  "let them attach the signed form", an app had a column for it and a text
 *  box on the form: nothing could be attached (2026-10-01). */
function FileUpload({ id, required, value, onChange, accept }: {
  id: string; required: boolean; value: string; onChange: (v: unknown) => void; accept?: string;
}) {
  const [busy, setBusy] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const [name, setName] = React.useState<string>("");
  const href = fileUrl(value);
  return (
    <div className="grid gap-1">
      {href && (
        <a href={href} target="_blank" rel="noreferrer" className="text-sm font-medium text-primary underline-offset-4 hover:underline">
          {name || "The attached file"}
        </a>
      )}
      <input id={id} type="file" accept={accept} required={required && !value} disabled={busy}
        className="text-sm file:mr-3 file:rounded-md file:border-0 file:bg-secondary file:px-3 file:py-1.5 file:text-sm file:font-medium"
        onChange={async (e) => {
          const input = e.target;
          const file = input.files?.[0];
          input.setCustomValidity("");
          if (!file) return;
          setBusy(true);
          setFailed(false);
          const stored = await storeImage(file);
          setBusy(false);
          if (stored) { setName(file.name); onChange(stored); return; }
          setFailed(true);
          input.setCustomValidity("That file could not be uploaded — pick it again, or remove it.");
          input.reportValidity();
        }} />
      {busy && <p className="text-xs text-muted-foreground">Uploading…</p>}
      {failed && <p className="text-xs text-destructive">That file could not be uploaded.</p>}
    </div>
  );
}

/** An `image` input: pick a picture, it is stored at once, and the input's
 *  value is the stored file's id — what the column holds. */
function ImageUpload({ id, required, value, onChange }: {
  id: string; required: boolean; value: string; onChange: (v: unknown) => void;
}) {
  const [busy, setBusy] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const src = fileUrl(value);
  return (
    <div className="flex items-center gap-3">
      {src && <img src={src} alt="" className="h-16 w-16 rounded-md border object-cover" />}
      <div className="grid gap-1">
        {/* The file input only picks; the value the form sends is the id. It
            holds `required` while nothing is stored, so the browser asks. */}
        <input id={id} type="file" accept="image/*" required={required && !value} disabled={busy}
          className="text-sm file:mr-3 file:rounded-md file:border-0 file:bg-secondary file:px-3 file:py-1.5 file:text-sm file:font-medium"
          onChange={async (e) => {
            const input = e.target;
            const file = input.files?.[0];
            input.setCustomValidity("");
            if (!file) return;
            setBusy(true);
            setFailed(false);
            const stored = await storeImage(file);
            setBusy(false);
            if (stored) { onChange(stored); return; }
            // A PICTURE THAT DID NOT UPLOAD STOPS THE SAVE. It used to show a
            // line under the field and save the record without it — "image is
            // attached but not showing" (F&B, 2026-10-01).
            setFailed(true);
            input.setCustomValidity("That image could not be uploaded — pick it again, or remove it.");
            input.reportValidity();
          }} />
        {busy && <p className="text-xs text-muted-foreground">Uploading…</p>}
        {failed && <p className="text-xs text-destructive">That image could not be uploaded.</p>}
      </div>
    </div>
  );
}

/** Search by picture: pick or drop an image, and the page's `?image=` becomes
 *  its stored id, so `load` can pass `ctx.searchParams.image` to `similar()`.
 *  Shows the image being searched for, and clears it. */
/** Ask the browser where the person is, once, with their permission. */
function askPosition(): Promise<GeoPoint> {
  return new Promise((resolve, reject) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      reject(new Error("This browser cannot share a location."));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => resolve(roundPoint({ lat: pos.coords.latitude, lng: pos.coords.longitude })),
      (err) => reject(new Error(err.code === err.PERMISSION_DENIED
        ? "Location permission was declined — allow it in the browser to use this."
        : "Your location could not be found — try again.")),
      { enableHighAccuracy: false, timeout: 10_000, maximumAge: 600_000 },
    );
  });
}

/** A `location` input: the person's approximate position (about 100 m),
 *  taken from the browser with their permission. Never shown as numbers. */
function LocationInput({ id, value, onChange }: { id: string; value: unknown; onChange: (v: unknown) => void }) {
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const set = isPoint(value);
  return (
    <div className="grid gap-2">
      <button id={id} type="button" disabled={busy}
        onClick={async () => {
          setBusy(true); setError(null);
          try { onChange(await askPosition()); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
          finally { setBusy(false); }
        }}
        className={"inline-flex h-10 items-center justify-center gap-2 rounded-md border px-4 text-sm font-medium transition "
          + (set ? "border-primary/40 bg-primary/5 text-primary" : "border-input bg-background hover:bg-muted")}>
        {busy ? "Finding you…" : set ? "Location set — update" : "Use my current location"}
      </button>
      <p className="text-xs text-muted-foreground">
        {set ? "Saved to about 100 m — only distances are ever shown to others." : "Only an approximate position is kept."}
      </p>
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </div>
  );
}

/** "Near me": sorts a page by distance from the reader. Writes `?near=` (about
 *  100 m) so load.ts reads it with `whereAmI(ctx)`; pressed again, clears it. */
export function NearMe({ label = "Near me", param = "near", className }: { label?: string; param?: string; className?: string }) {
  const router = useRouter();
  const [busy, setBusy] = React.useState(false);
  const [on, setOn] = React.useState(false);
  React.useEffect(() => { setOn(new URLSearchParams(window.location.search).has(param)); }, [param]);
  const go = async () => {
    const url = new URL(window.location.href);
    if (on) { url.searchParams.delete(param); router.push(url.pathname + url.search); setOn(false); return; }
    setBusy(true);
    try {
      const p = await askPosition();
      url.searchParams.set(param, `${p.lat},${p.lng}`);
      router.push(url.pathname + url.search);
      setOn(true);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  };
  return (
    <button type="button" onClick={go} disabled={busy} aria-pressed={on}
      className={"inline-flex h-9 items-center gap-2 rounded-full border px-3 text-sm font-medium transition "
        + (on ? "border-accent bg-accent-subtle text-accent-subtle-foreground" : "border-input bg-background hover:bg-muted")
        + " " + (className ?? "")}>
      <svg aria-hidden="true" viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2">
        <path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z" /><circle cx="12" cy="10" r="2.5" />
      </svg>
      {busy ? "Finding you…" : label}
    </button>
  );
}

export function ImageSearch({ label = "Search by image", param = "image", className }: {
  label?: string; param?: string; className?: string;
}) {
  const router = useRouter();
  const [current, setCurrent] = React.useState<string>("");
  const [busy, setBusy] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const [over, setOver] = React.useState(false);
  const input = React.useRef<HTMLInputElement>(null);
  React.useEffect(() => {
    setCurrent(new URLSearchParams(window.location.search).get(param) ?? "");
  }, [param]);
  const go = (next: string) => {
    const q = new URLSearchParams(window.location.search);
    if (next) q.set(param, next); else q.delete(param);
    setCurrent(next);
    router.replace(`${window.location.pathname}${q.toString() ? "?" + q.toString() : ""}`, { scroll: false });
  };
  const take = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setFailed(false);
    const stored = await storeImage(file);
    setBusy(false);
    if (stored) go(stored); else setFailed(true);
  };
  const src = fileUrl(current);
  return (
    <div className={"flex items-center gap-3 " + (className ?? "")}>
      {src && <img src={src} alt="The image being searched for" className="h-14 w-14 rounded-md border object-cover" />}
      <button type="button" onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); take(e.dataTransfer.files?.[0]); }}
        className={"flex flex-1 flex-col items-center justify-center gap-0.5 rounded-md border-2 border-dashed px-4 py-3 text-sm "
          + (over ? "border-primary bg-primary/5" : "border-input text-muted-foreground hover:bg-muted")}>
        <span>{busy ? "Uploading…" : current ? "Search with a different image" : label}</span>
        {failed && <span className="text-xs text-destructive">That image could not be uploaded.</span>}
      </button>
      <input ref={input} type="file" accept="image/*" className="hidden"
        onChange={(e) => take(e.target.files?.[0])} />
      {current && (
        <button type="button" onClick={() => go("")}
          className="text-sm text-muted-foreground underline-offset-2 hover:underline">Clear</button>
      )}
    </div>
  );
}

/** A form that runs a workflow. `fields` has one entry per workflow input,
 *  keyed by the input's name. */
/** A heading over some of a form's fields — and, with `steps`, one step. */
export interface FieldGroup<I> {
  title: string;
  description?: string;
  fields: (keyof I & string)[];
}

export function WorkflowForm<I extends Json>({
  workflow, fields, initial, submitLabel, submitVariant = "primary", cancelHref, redirectTo, successMessage, columns = 2, className, onDone,
  groups, steps = false, submitPlacement = "end",
}: {
  workflow: Workflow<I>;
  fields: FieldMap<I>;
  /** Starting values — the record being edited. */
  initial?: Partial<I>;
  submitLabel?: string;
  /** `accent` when submitting is the one thing this screen is for. */
  submitVariant?: "primary" | "accent";
  cancelHref?: string;
  redirectTo?: string;
  successMessage?: string;
  columns?: 1 | 2;
  className?: string;
  onDone?: (result: RunResult) => void;
  /** Fields under headings, in order; a field in none joins the last group. */
  groups?: FieldGroup<I>[];
  /** Show the groups one at a time, with Back and Next — a long application. */
  steps?: boolean;
  /** `full`: a full-width button (a phone's form); `sticky`: kept in view at the bottom of a long one. */
  submitPlacement?: "end" | "full" | "sticky";
}) {
  const router = useRouter();
  const specs = fields as Record<string, Record<string, unknown>>;
  const [step, setStep] = React.useState(0);
  const box = React.useRef<HTMLFormElement | null>(null);
  const required = new Set(workflow.required ?? []);
  const [values, setValues] = React.useState<Record<string, unknown>>(() => ({ ...(initial ?? {}) }));
  const { run, pending, error } = useWorkflow(workflow, { redirectTo, successMessage });
  // A form for a process this role may not start is not drawn (`useCan`).
  const offered = useCan().mayRun(workflow.id);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const input: Record<string, unknown> = {};
    for (const [name, spec] of Object.entries(specs)) {
      if (spec && "value" in spec) input[name] = spec.value;
      else if (values[name] !== undefined && values[name] !== "") input[name] = values[name];
      // A BOX NOBODY TICKED IS A NO. Left out, a required yes/no input was
      // "missing" and the whole run refused (kkb5mzo3's Create refund,
      // 2026-11-03: five unticked flags).
      else if (["checkbox", "switch"].includes(String(spec?.kind)) && !spec?.render) input[name] = false;
    }
    const out = await run(input as I);
    // A create form that stays put is ready for the next record; the values
    // just saved still sitting in it read as "not saved yet". A form editing
    // a record (`initial`) keeps what it now holds.
    if (out.ok && !redirectTo && !initial) setValues({});
    onDone?.(out);
  };

  const field = (name: string) => {
    const spec = specs[name];
    return spec && !("value" in spec) ? (
      <Field key={name} name={name} spec={spec as never} value={values[name]}
        required={required.has(name) && !["checkbox", "switch"].includes(String(spec.kind))}
        wide={columns === 2}
        onChange={(v) => setValues((cur) => ({ ...cur, [name]: v }))} />
    ) : null;
  };
  const grid = (names: string[]) => (
    <div className={"grid gap-5 " + (columns === 2 ? "sm:grid-cols-2" : "")}>{names.map(field)}</div>
  );
  // THE GROUPS, with every field somewhere: one named in none joins the last.
  const named = new Set((groups ?? []).flatMap((g) => g.fields as string[]));
  const loose = Object.keys(specs).filter((n) => !named.has(n));
  const parts = (groups ?? []).map((g, i, all) => ({
    ...g, names: [...(g.fields as string[]), ...(i === all.length - 1 ? loose : [])],
  }));
  const stepped = steps && parts.length > 1;
  const last = !stepped || step === parts.length - 1;
  // A step goes on only when what it asks is filled in — the browser's own check.
  const next = () => {
    const form = box.current;
    if (form && !form.reportValidity()) return;
    setStep((s) => Math.min(s + 1, parts.length - 1));
  };
  const section = (g: (typeof parts)[number]) => (
    <fieldset key={g.title} className="grid gap-4">
      <div className="grid gap-1">
        <legend className="text-base font-semibold">{g.title}</legend>
        {g.description && <p className="text-sm text-muted-foreground">{g.description}</p>}
      </div>
      {grid(g.names)}
    </fieldset>
  );

  if (!offered) return null;
  return (
    <form ref={box} onSubmit={last ? submit : (e) => { e.preventDefault(); next(); }}
      className={"grid gap-6 " + (className ?? "")}>
      {stepped && (
        <ol className="flex flex-wrap items-center gap-2 text-sm" aria-label="Steps">
          {parts.map((g, i) => (
            <li key={g.title} aria-current={i === step ? "step" : undefined}
              className={"flex items-center gap-2 " + (i === step ? "font-semibold text-foreground" : "text-muted-foreground")}>
              <span className={"grid h-6 w-6 place-items-center rounded-full text-xs "
                + (i <= step ? "bg-primary text-primary-foreground" : "bg-muted")}>{i + 1}</span>
              {g.title}
            </li>
          ))}
        </ol>
      )}
      {parts.length === 0 ? grid(Object.keys(specs))
        : stepped ? section(parts[step])
        : parts.map(section)}
      {error && <p className="rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
      <div className={"flex items-center gap-3 "
        + (submitPlacement === "full" ? "flex-col-reverse items-stretch" : "justify-end")
        + (submitPlacement === "sticky" ? " sticky bottom-0 -mx-1 border-t bg-background/95 px-1 py-3 backdrop-blur" : "")}>
        {cancelHref && !(stepped && step > 0) && (
          <button type="button" onClick={() => router.push(cancelHref)}
            className="inline-flex h-10 items-center justify-center rounded-md px-4 text-sm font-medium text-muted-foreground hover:bg-muted">
            Cancel
          </button>
        )}
        {stepped && step > 0 && (
          <button type="button" onClick={() => setStep((s) => Math.max(0, s - 1))}
            className="inline-flex h-10 items-center justify-center rounded-md px-4 text-sm font-medium text-muted-foreground hover:bg-muted">
            Back
          </button>
        )}
        <button type="submit" disabled={pending}
          className={"inline-flex h-10 items-center justify-center gap-2 rounded-md px-5 text-sm font-medium shadow-sm transition disabled:opacity-60 "
            + (submitVariant === "accent" ? "bg-accent text-accent-foreground hover:bg-accent/90" : "bg-primary text-primary-foreground hover:bg-primary/90")}>
          {pending && <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" />}
          {last ? (submitLabel ?? workflow.name) : "Next"}
        </button>
      </div>
    </form>
  );
}

type ButtonVariant = "primary" | "accent" | "secondary" | "outline" | "ghost" | "danger";

const buttonVariants: Record<ButtonVariant, string> = {
  primary: "bg-primary text-primary-foreground shadow-sm hover:bg-primary/90",
  accent: "bg-accent text-accent-foreground shadow-sm hover:bg-accent/90",
  secondary: "bg-secondary text-secondary-foreground hover:bg-secondary/80",
  outline: "border border-input bg-background hover:bg-muted",
  ghost: "hover:bg-muted",
  danger: "bg-destructive text-destructive-foreground shadow-sm hover:bg-destructive/90",
};

/** A button that runs a workflow with a fixed input — Approve, Close case,
 *  Delete. `confirm` asks first. */
export function WorkflowButton<I extends Json>({
  workflow, input, children, variant = "primary", size = "md", confirm, redirectTo, successMessage, className, title,
}: {
  workflow: Workflow<I>;
  input: I;
  children?: React.ReactNode;
  variant?: ButtonVariant;
  size?: "sm" | "md";
  confirm?: string;
  redirectTo?: string;
  successMessage?: string;
  className?: string;
  title?: string;
}) {
  const { run, pending } = useWorkflow(workflow, { redirectTo, successMessage });
  // ASKED INSIDE THE PAGE, NOT BY THE BROWSER. This was `window.confirm`,
  // which a browser is free to refuse: an embedded view suppresses it, and
  // Chrome stops showing it entirely once somebody ticks "prevent this page
  // from creating additional dialogs". The call then returns false and the
  // button does nothing, with nothing on screen to say why — measured on
  // 0l133sp2, where "Approve verification" looked dead. A dialog the page
  // owns always renders, and it matches the ones beside it.
  const [asking, setAsking] = React.useState(false);
  // A button for an action this role may not do is not drawn (`useCan`).
  const offered = useCan().mayRun(workflow.id);
  const label = children ?? workflow.name;
  const go = async () => { setAsking(false); await run(input); };
  if (!offered) return null;
  return (
    <>
      <button type="button" disabled={pending} title={title}
        onClick={async () => { if (confirm) { setAsking(true); return; } await run(input); }}
        className={"inline-flex items-center justify-center gap-2 rounded-md font-medium transition disabled:opacity-60 " +
          (size === "sm" ? "h-8 px-3 text-xs " : "h-10 px-4 text-sm ") + buttonVariants[variant] + " " + (className ?? "")}>
        {pending && <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent" />}
        {label}
      </button>
      {asking && confirm && (
        <ConfirmDialog message={confirm} confirmLabel={label} variant={variant}
                       onCancel={() => setAsking(false)} onConfirm={go} />
      )}
    </>
  );
}

/** The question a control asks before it acts. Escape and the backdrop
 *  cancel; the confirming button takes focus, so Return answers it. */
function ConfirmDialog({ message, confirmLabel, variant, onCancel, onConfirm }: {
  message: string;
  confirmLabel: React.ReactNode;
  variant: ButtonVariant;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const confirmRef = React.useRef<HTMLButtonElement>(null);
  React.useEffect(() => {
    confirmRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div role="dialog" aria-modal="true" aria-label={message}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onClick={(e) => { if (e.target === e.currentTarget) onCancel(); }}>
      <div className="w-full max-w-sm rounded-lg bg-background p-5 shadow-lg">
        <p className="text-sm text-foreground">{message}</p>
        <div className="mt-5 flex justify-end gap-2">
          <button type="button" onClick={onCancel}
            className="inline-flex h-9 items-center rounded-md px-3 text-sm font-medium border border-input bg-background hover:bg-muted">
            Cancel
          </button>
          <button type="button" ref={confirmRef} onClick={onConfirm}
            className={"inline-flex h-9 items-center rounded-md px-3 text-sm font-medium " + buttonVariants[variant]}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * WHO THIS APP IS FOR — asked of Forge at every sign-in.
 *
 * An HR app is for HR. The organisation's admins decide that in Forge (App
 * access), and this app asks there each time somebody signs in, so a change
 * made there holds at once. Somebody it is not for gets no session; they are
 * sent to `/api/auth/request-access`, where they ask, and an admin answers.
 *
 *   FORGE_APP_ACCESS   "restricted" or "open", set when the app is published.
 *                      Not set (a preview, an app run elsewhere): nothing here
 *                      holds anybody back.
 *   FORGE_URL, FORGE_PROJECT_ID, FORGE_REPORT_KEY   where to ask, and as whom.
 *
 * WHEN FORGE CANNOT BE REACHED: the last answer it gave for this person, for a
 * day; with none, an app that was open to all lets them in and one that was
 * not says to try again. A session already held is never ended by that.
 *
 * Forge runtime — do not remove.
 */

export type DoorState = "ok" | "prove_email" | "ask" | "pending" | "rejected" | "inactive" | "unavailable";
export interface Door { open: boolean; state: DoorState }

const OPEN: Door = { open: true, state: "ok" };
const TIMEOUT_MS = 6_000;
/** A held session is checked again this often, however many requests it makes. */
export const RECHECK_MS = 5 * 60_000;
const LAST_ANSWER_MS = 24 * 60 * 60_000;
const answers = new Map<string, { door: Door; at: number }>();
/** Tests only. */
export function __forgetDoors(): void { answers.clear(); }

const env = (k: string) => String(process.env[k] ?? "").trim();
export function accessKept(): boolean {
  return ["open", "restricted"].includes(env("FORGE_APP_ACCESS")) && !!env("FORGE_URL") && !!env("FORGE_PROJECT_ID") && !!env("FORGE_REPORT_KEY");
}

async function forge(path: string, body: Record<string, unknown>): Promise<any | null> {
  try {
    const res = await fetch(`${env("FORGE_URL").replace(/\/+$/, "")}/api/projects/${env("FORGE_PROJECT_ID")}/app-access/${path}`, {
      method: "POST", cache: "no-store", signal: AbortSignal.timeout(TIMEOUT_MS),
      headers: { "Content-Type": "application/json", "x-forge-report-key": env("FORGE_REPORT_KEY") },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      console.warn(`[access] Forge answered ${res.status} when asked who this app is for`);
      return null;
    }
    return await res.json();
  } catch (err) {
    console.warn("[access] Forge could not be asked who this app is for:", err instanceof Error ? err.message : err);
    return null;
  }
}

const STATES: DoorState[] = ["ok", "prove_email", "ask", "pending", "rejected", "inactive"];

/** Whether the app opens to this address. `proved`: the person is known to hold
 *  it. `held`: they are signed in already, and this only checks again. */
export async function door(email: string, proved: boolean, held = false, now = Date.now()): Promise<Door> {
  if (!accessKept()) return OPEN;
  const key = `${proved ? "+" : "-"}${email.trim().toLowerCase()}`;
  const last = answers.get(key);
  if (held && last && now - last.at < RECHECK_MS) return last.door;
  const said = await forge("check", { email: email.trim(), proved });
  if (said && typeof said.allowed === "boolean") {
    const got: Door = said.allowed ? OPEN : { open: false, state: STATES.includes(said.state) && said.state !== "ok" ? said.state : "ask" };
    if (answers.size > 5000) answers.clear();
    answers.set(key, { door: got, at: now });
    return got;
  }
  if (held) {
    // Not asked again on every request while Forge is away.
    answers.set(key, { door: last?.door ?? OPEN, at: now });
    return last?.door ?? OPEN;
  }
  if (last && now - last.at < LAST_ANSWER_MS) return last.door;
  return env("FORGE_APP_ACCESS") === "open" ? OPEN : { open: false, state: "unavailable" };
}

/** Ask the organisation's admins to be let in. */
export async function askToBeLetIn(who: { email: string; name?: string | null; proved: boolean; note?: string }): Promise<DoorState> {
  const said = await forge("requests", { email: who.email.trim(), name: String(who.name ?? "").slice(0, 255), proved: who.proved,
                                         note: String(who.note ?? "").slice(0, 500) });
  answers.delete(`+${who.email.trim().toLowerCase()}`);
  answers.delete(`-${who.email.trim().toLowerCase()}`);
  return said && STATES.includes(said.state) ? said.state : "unavailable";
}

/**
 * Every data API call is a signed-in person or a platform key — from the
 * SHIPPED src/lib/api-keys.ts (2026-12-16). A signed-out visitor read every
 * job on DITANS Test, drafts and confidential ones included, through
 * /api/data/jobs; now a call with neither a session nor a live key is refused.
 */
import { createHash } from "node:crypto";
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const g = globalThis as any;
g.__session = null;
g.__keys = new Map<string, { id: string; label: string; role: string; revoked: boolean }>();
installHarness({
  stubs: {
    "drizzle-orm": `export const sql = Object.assign((strings, ...values) => ({ text: strings.join("?"), values }), { raw: (s) => ({ raw: s }) });`,
    "@/db": `export const db = { execute: async (q) => {
      if (q.raw) return { rows: [] };
      if (q.text.includes("SELECT id, label, role")) {
        const row = globalThis.__keys.get(q.values[0]);
        return { rows: row && !row.revoked ? [row] : [] };
      }
      return { rows: [] };
    } };`,
    "@/auth": "export const auth = async () => globalThis.__session;",
  },
});
const keys: any = await import("../../app-foundation/src/lib/api-keys.ts");
const hash = (k: string) => createHash("sha256").update(k).digest("hex");
const req = (headers: Record<string, string> = {}) => new Request("https://app.example/api/data/jobs", { headers });

const live = "fk_live_" + "a".repeat(43), revoked = "fk_live_" + "b".repeat(43);
g.__keys.set(hash(live), { id: "11111111-1111-1111-1111-111111111111", label: "Payroll sync", role: "Recruiter", revoked: false });
g.__keys.set(hash(revoked), { id: "22222222-2222-2222-2222-222222222222", label: "Old", role: "Recruiter", revoked: true });

let c = await keys.callerOf(req());
ok(c.user === null && c.via === "none", "a call with no session and no key is nobody");
ok(keys.unauthorised(c).status === 401, "and is answered 401");

g.__session = { user: { id: "u1", role: "Candidate", email: "c@example.com" } };
c = await keys.callerOf(req());
ok(c.via === "session" && c.user.id === "u1", "a signed-in person is the session's person");

c = await keys.callerOf(req({ authorization: `Bearer ${live}` }));
ok(c.via === "key", "a live key in Authorization: Bearer is the key");
eqJson({ role: c.user.role, name: c.user.name, apiKey: c.user.apiKey }, { role: "Recruiter", name: "Payroll sync", apiKey: true },
       "acting as the role it was made for");
c = await keys.callerOf(req({ "x-forge-key": live }));
ok(c.via === "key", "and in X-Forge-Key");

c = await keys.callerOf(req({ authorization: `Bearer ${revoked}` }));
ok(c.via === "bad-key" && c.user === null, "a revoked key is refused even with a session beside it");
ok((await keys.unauthorised(c).json()).error.message.includes("revoked"), "and the answer says so");
c = await keys.callerOf(req({ "x-forge-key": "not-a-key" }));
ok(c.via === "bad-key", "a header that is not a key is refused, never taken for the session");
c = await keys.callerOf(req({ authorization: "Bearer some-session-token" }));
ok(c.via === "session", "a Bearer that is not a platform key leaves the session to decide");

g.__session = null;
const inside = await keys.asCaller({ id: "k1", role: "Recruiter" }, () => keys.actingUser());
ok(inside?.id === "k1", "inside asCaller the SDK acts as the key");
ok((await keys.actingUser()) === undefined, "outside it, as the session (none here)");
done("a call is a person or a key");

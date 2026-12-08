/**
 * An event a person sends starts — and resumes — only what the application
 * lets them use.
 *
 * The event route asks the application's `mayUse` (src/lib/app-hooks/access.ts)
 * for every workflow the event starts and every workflow with a
 * `wait_for_event` step for it, and hands the refused ones to the bus as
 * `__appRefused`. The bus starts none of those, and resumes none of their
 * waiting runs: those stay waiting, for an event someone else may send. A
 * waiting run's task names its workflow as it was started (slug, name or FLOW
 * id), so the bus reads it back to the definition's slug (r19 review).
 *
 * Runs the SHIPPED events/bus.ts and events/triggers.ts over a stub database.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const g = globalThis as any;
g.__EVENTS = [] as any[];
g.__STARTED = [] as string[];
g.__RESUMED = [] as string[];
g.__TASKS = [
  { id: "t1", workflow_id: "FLOW-010", node_id: "wait_payment", process_variables: { __waiting_event: "payment.received" } },
  { id: "t2", workflow_id: "Ship Order", node_id: "wait_payment", process_variables: { __waiting_event: "payment.received" } },
];

const WAITING = (event: string) => ({ definition: { nodes: [{ id: "wait_payment", data: { config: { actionType: "wait_for_event", event } } }] } });
const DEFS = [
  { id: "approve-refund", blueprintId: "FLOW-010", name: "Approve Refund", ...WAITING("payment.received") },
  { id: "ship-order", blueprintId: "FLOW-011", name: "Ship Order", ...WAITING("payment.received") },
  { id: "thank-payer", blueprintId: "FLOW-012", name: "Thank Payer", trigger: { kind: "event", event: "payment.received" } },
  { id: "unrelated", name: "Unrelated", ...WAITING("order.cancelled") },
];
g.__DEFS = DEFS;

installHarness({
  stubs: {
    "drizzle-orm": `export const sql = (strings, ...values) => ({ text: strings.join("?"), values });`,
    "@/db": `
      export const db = {
        async execute(q) {
          const text = q.text || "";
          if (text.includes("INSERT INTO forge_events")) {
            const [type, entity, entity_id, payload] = q.values;
            const id = "evt-" + (globalThis.__EVENTS.length + 1);
            globalThis.__EVENTS.push({ id, type, entity, entity_id, payload: JSON.parse(payload), processed: false });
            return [{ id }];
          }
          if (text.includes("UPDATE forge_events SET processed_at")) {
            const claimed = globalThis.__EVENTS.filter((e) => !e.processed).slice(0, q.values[0]);
            for (const e of claimed) e.processed = true;
            return claimed.map(({ id, type, entity, entity_id, payload }) => ({ id, type, entity, entity_id, payload }));
          }
          if (text.includes("FROM workflow_tasks") && text.includes("wait_for_event")) {
            return globalThis.__TASKS.filter((t) => !t.done && t.process_variables.__waiting_event === q.values[1]);
          }
          if (text.includes("UPDATE workflow_tasks")) {
            const t = globalThis.__TASKS.find((x) => q.values.includes(x.id));
            if (t) t.done = true;
          }
          return [];
        },
      };`,
    "@/lib/workflows": `
      export async function listWorkflows() { return globalThis.__DEFS; }
      export async function loadWorkflows() {
        const m = new Map();
        for (const d of globalThis.__DEFS) { m.set(d.id, d); m.set(d.name, d); if (d.blueprintId) m.set(d.blueprintId, d); }
        return m;
      }
      export async function triggerWorkflow(id, input, user) {
        (globalThis.__INPUTS = globalThis.__INPUTS || []).push({ id, input, user });
        (Object.keys(input).some((k) => k.startsWith("__step_")) ? globalThis.__RESUMED : globalThis.__STARTED).push(id);
        return { status: "completed" };
      }`,
    "next/server": `export const after = () => { throw new Error("no request scope"); };`,
  },
});

const triggers: any = await import("../events/triggers.ts");
const bus: any = await import("../events/bus.ts");
const warn = console.warn; console.warn = () => {};
// The bus processes inline, without holding up the write: wait for it.
const settle = () => new Promise((r) => setTimeout(r, 50));

console.log("the workflows an event may resume");
eqJson(triggers.findWorkflowsWaitingFor(DEFS, "payment.received").map((d: any) => d.id), ["approve-refund", "ship-order"],
       "are those with a wait_for_event step for it, and only those");
eqJson(triggers.findWorkflowsForEvent(DEFS, "payment.received").map((d: any) => d.id), ["thank-payer"], "beside those it starts");

console.log("a person the application refuses one waiting workflow and one started workflow");
await bus.emitEventAndProcess("payment.received", { payload: { amount: 5, user: { id: "u-1" }, __appRefused: ["approve-refund", "thank-payer"] } });
await settle();
eqJson(g.__STARTED, [], "the refused workflow is not started");
eqJson(g.__RESUMED, ["Ship Order"], "only the allowed waiting run is resumed — found by its name, read back to its slug");
ok(!g.__TASKS[0].done && g.__TASKS[1].done, "the refused run (started as FLOW-010) stays waiting");

console.log("the same event from someone allowed everything");
g.__RESUMED = []; g.__STARTED = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 5, user: { id: "u-2" } } });
await settle();
eqJson([g.__STARTED, g.__RESUMED], [["thank-payer"], ["FLOW-010"]], "starts what it starts and resumes the run still waiting");

console.log("a run a signed-out sender pushes on");
g.__TASKS.push({ id: "t3", workflow_id: "ship-order", node_id: "wait_payment",
                 process_variables: { __waiting_event: "payment.received", __user: { id: "u-admin", role: "Administrator" } } });
g.__INPUTS = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 1, __anonymousCaller: true } });
await settle();
const pushed = g.__INPUTS.find((r: any) => r.id === "ship-order");
eqJson([pushed?.user?.id, pushed?.input?.__anonymousCaller], ["u-admin", true],
       "continues as its stored person, but marked as set going by someone not signed in");

console.log("a run a signed-in sender pushes on");
g.__TASKS.push({ id: "t4", workflow_id: "ship-order", node_id: "wait_payment",
                 process_variables: { __waiting_event: "payment.received", __anonymousCaller: true, __user: { id: "u-admin" } } });
g.__INPUTS = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 1, user: { id: "u-2" } } });
await settle();
eqJson(g.__INPUTS.find((r: any) => r.id === "ship-order")?.input?.__anonymousCaller, undefined,
       "is not marked, when the run has a person of its own");

console.log("who a started run runs as");
g.__INPUTS = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 1, user: { id: "u-forged" }, __actor: { id: "u-payer", activeOrgId: "org-1" } } });
await settle();
eqJson(g.__INPUTS.find((r: any) => r.id === "thank-payer")?.user, { id: "u-payer", activeOrgId: "org-1" },
       "the event's __actor — the platform's key — is the run's person (with the organisation they act in)");
g.__INPUTS = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 1, user: { id: "u-forged" } } });
await settle();
eqJson(g.__INPUTS.find((r: any) => r.id === "thank-payer")?.user, undefined, "a `user` in the payload is data, never the person");
g.__TASKS.push({ id: "t5", workflow_id: "ship-order", node_id: "wait_payment", process_variables: { __waiting_event: "payment.received", __user: { id: "u-admin" } } });
g.__INPUTS = [];
await bus.emitEventAndProcess("payment.received", { payload: { amount: 1, __actor: { id: "u-sender", role: "Operations", activeOrgId: "org-2" } } });
await settle();
eqJson(g.__INPUTS.find((r: any) => r.id === "ship-order")?.input?.__resumedBy, { id: "u-sender", role: "Operations", email: null, activeOrgId: "org-2" },
       "a resumed run records who sent the event, and the organisation they act in");
console.warn = warn;

done("an event starts and resumes only what the application allows");

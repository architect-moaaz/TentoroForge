/**
 * An agent's sign-off rate is counted, run from the SHIPPED files in templates/runtime/agents/.
 *
 * Why (2026-11-27): an agent's change that waits for the person's Go ahead was held and released correctly (confirm.ts), but
 * nothing remembered what became of it. The Insights screen could say how often an agent answered without a person and how
 * many thumbs it got, never how often people agreed with what it wanted to change, which is the one number that says whether
 * its work can be trusted. Now each tool call to a held tool says whether the agent asked, or the person agreed, or declined;
 * the app's report and the event it sends to the platform add them up.
 *
 * What is pinned: a new question is one ask, the same question again in that turn is not a second; Go ahead is agreed (even if
 * the tool then fails), Cancel is declined; a read is never marked; the report counts the marks per agent and per tool and
 * ignores a mark it does not know; the event carries the mark and still meets the platform's contract.
 *
 * Run: __tests__/run-agent-tests.sh
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";
import { validateBatch } from "./_insights-contract.mts";

installHarness();

const { gate } = await import("../agents/confirm.ts");
const { runAgent } = await import("../agents/runtime.ts");
const { memoryStore } = await import("../agents/memory.ts");
const { buildInsights } = await import("../agents/insights.ts");
const S = await import("../agents/insights-shipper.ts");

const usage = { inputTokens: 10, outputTokens: 5 };
const user = { id: "u1", role: "Support Agent", email: "pat@example.test" };
const write = (over: Record<string, unknown> = {}): any => ({
  name: "update_ticket", description: "d", kind: "data", entity: "tickets", operation: "update", confirm: true,
  inputSchema: { type: "object", properties: { id: { type: "string" } } }, ...over,
});
const read = (): any => ({ name: "list_tickets", description: "d", kind: "data", entity: "tickets", operation: "list", inputSchema: { type: "object", properties: {} } });
const press = (holdId: string, decision: "confirm" | "cancel" = "confirm") => ({ holdId, decision });

console.log("the gate says what each call meant");
{
  const spec = write();
  const input = { id: "t1" };
  const state: any = { turn: 1, holds: [] };
  const first: any = gate(state, spec, input, { now: 1000 });
  eqJson(first.asked, true, "a new question is an ask");
  const again: any = gate(state, spec, input, { now: 1100 });
  eqJson(again.asked, false, "the same question again in the same turn is not a second ask");
  state.turn = 2;
  const yes: any = gate(state, spec, input, { now: 2000, confirm: press(first.held.holdId) });
  eqJson([yes.run, yes.agreed], [true, true], "Go ahead on it is agreed");

  const other: any = { turn: 1, holds: [] };
  const q: any = gate(other, spec, input, { now: 1000 });
  other.turn = 2;
  const no: any = gate(other, spec, input, { now: 2000, confirm: press(q.held.holdId, "cancel") });
  eqJson([no.run, no.declined], [false, true], "Cancel on it is declined");
  eqJson(gate(other, read(), {}, { now: 2000 }), { run: true }, "a read is not part of it at all");
}

/** A model that calls update_ticket once per request and then talks; `tools` keeps every turn's tool stats. */
function harness(runTool: (s: any, i: any) => Promise<unknown>) {
  const recorded: any[] = [];
  const deps: any = {
    store: memoryStore(),
    turns: { async record(t: any) { recorded.push(t); } },
    runTool,
    async callModel(req: any, onText: (c: string) => void) {
      const last = req.messages.at(-1);
      if (!(Array.isArray(last?.content) && last.content.some((b: any) => b.type === "tool_result"))) {
        return { content: [{ type: "tool_use", id: `t${recorded.length}`, name: "update_ticket", input: { id: "t1" } }], usage };
      }
      onText("ok");
      return { content: [{ type: "text", text: "ok" }], usage };
    },
  };
  const config: any = {
    id: "support", name: "Assistant", enabled: true, model: { maxTokens: 256 }, systemPrompt: "You help.", tools: [write()],
    memory: { type: "conversation", maxMessages: 12, summarizeAfter: 40 },
    guardrails: { input: { maxLength: 500, blockPatterns: [], requireAuth: true }, output: { blockPatterns: [], contentFilter: "standard" }, outputRules: [] },
    maxTurns: 4, ui: { title: "Assistant", position: "bottom-right" },
  };
  const send = async (message: string, conversationId: string | null = null, confirm: any = null) => {
    const events: any[] = [];
    await runAgent(config, { message, confirm, conversationId, user, cookie: "", origin: "" }, deps, (e: any) => events.push(e));
    await new Promise((r) => setTimeout(r, 0));
    return { events, cid: events.at(-1).conversationId, holdId: events.find((e: any) => e.result?.held)?.result.holdId };
  };
  return { send, marks: () => recorded.map((t) => t.toolStats.map((s: any) => s.signOff ?? null)) };
}

console.log("a turn records what each call meant");
{
  const h = harness(async () => ({ ok: true }));
  const a = await h.send("close t1");
  await h.send("yes", a.cid, press(a.holdId));
  eqJson(h.marks(), [["asked"], ["agreed"]], "asked on the first message, agreed on the press");

  const n = harness(async () => ({ ok: true }));
  const b = await n.send("close t1");
  await n.send("no", b.cid, press(b.holdId, "cancel"));
  eqJson(n.marks(), [["asked"], ["declined"]], "asked, then declined on Cancel");

  const f = harness(async () => { throw new Error("the database is down"); });
  const c = await f.send("close t1");
  await f.send("yes", c.cid, press(c.holdId));
  eqJson(f.marks(), [["asked"], ["agreed"]], "the person agreed even when the change then failed (that is a tool failure, not a no)");
}

console.log("the report adds it up per agent and per tool");
{
  const NOW = new Date("2026-11-27T12:00:00Z");
  let k = 0;
  const turn = (toolStats: any[], agentId = "support"): any => ({
    conversationId: `c${++k}`, agentId, userId: "u1", model: "m", inputTokens: 1, outputTokens: 1, ms: 10, status: "ok", error: null,
    toolCalls: toolStats.length, toolErrors: 0, toolStats, handedOff: false, assistantMessageId: null, rating: null, ratingNote: null,
    createdAt: new Date("2026-11-27T09:00:00Z"),
  });
  const t = (name: string, signOff?: string) => ({ name, ok: true, ms: 5, ...(signOff ? { signOff } : {}) });
  const rows = [
    turn([t("update_ticket", "asked"), t("list_tickets")]),
    turn([t("update_ticket", "agreed"), t("close_ticket", "asked")]),
    turn([t("close_ticket", "declined"), t("update_ticket", "asked")]),
    turn([t("update_ticket", "made-up")]),
    turn([t("update_ticket", "agreed")], "billing"),
  ];
  const r = buildInsights({ rows, handoffs: [], messages: [], days: 1, agentId: "support", now: NOW, firstTurnAt: null } as any);
  eqJson([r.totals.changesAsked, r.totals.changesAgreed, r.totals.changesDeclined], [3, 1, 1], "three asked, one agreed, one declined, for this agent only");
  const by = Object.fromEntries(r.tools.map((x: any) => [x.name, [x.asked, x.agreed, x.declined]]));
  eqJson(by, { update_ticket: [2, 1, 0], close_ticket: [1, 0, 1], list_tickets: [0, 0, 0] }, "and per tool; a mark it does not know counts as none");
}

console.log("the event carries it, and still meets the contract");
{
  const cfg = { salt: "contract-salt-0123456789", includeText: false, env: "development" as const };
  const row: any = {
    id: "11111111-2222-4333-8444-000000000001", conversationId: "conv-1", agentId: "support", userId: "person-1", userRole: null,
    model: "m", inputTokens: 1, outputTokens: 1, ms: 10, status: "ok", error: null, toolCalls: 3, toolErrors: 0,
    toolStats: [{ name: "update_ticket", ok: true, ms: 0, signOff: "asked" }, { name: "list_tickets", ok: true, ms: 4 }, { name: "x", ok: true, ms: 1, signOff: "maybe" }],
    handedOff: false, turnNumber: 1, rating: null, ratingNote: null, ratingAt: null, problemMessage: null, createdAt: new Date("2026-11-27T09:00:00Z"),
  };
  const item = S.itemForTurnRow(row, cfg)!;
  const tools = (item.events[0] as any).tools;
  eqJson(tools.map((x: any) => x.signOff ?? null), ["asked", null, null], "the mark goes with its call; an unknown one is left out, not sent");
  eqJson(validateBatch({ schema: 1, events: item.events }), [], "the batch meets every rule of the contract");
}

ok(true, "end");
done("an agent's sign-off is counted");

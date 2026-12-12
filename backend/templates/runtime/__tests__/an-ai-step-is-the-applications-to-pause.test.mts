/**
 * The application has its say over its AI steps: a feature its staff paused
 * does not call the model, and a new model rolled out to some of its people
 * is the one their steps use.
 *
 * DITANS's staff paused an AI feature and rolled out a model version, and
 * every step went on calling the configured model (2026-12-12). Each AI step
 * now asks the application's `tuneAi` (`src/lib/app-hooks/ai.ts`) which
 * workflow, which step, who started it and which model it would use. `{ off }`
 * fails the step in the application's words; `{ model }` runs it on that
 * model; a hook that throws, or none, runs it as configured.
 *
 * Run: __tests__/run-ai-hook-tests.sh
 */
import { aiExtract, aiGenerate, aiDecide } from "../workflows/ai.ts";

let failed = 0;
function eq(actual: unknown, expected: unknown, name: string) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  console.log(`  ${ok ? "✓" : "✗"} ${name}`);
  if (!ok) { failed++; console.log(`      expected ${JSON.stringify(expected)}\n      actual   ${JSON.stringify(actual)}`); }
}
const g = globalThis as any;
const ctx = (user?: any) => ({ workflowId: "draft-job", workflowFlowId: "FLOW-200",
  variables: { text: "a nurse in Riyadh", ...(user ? { user } : {}) }, input: {}, log: [] }) as any;
const step = { __nodeId: "draft", aiExtractFields: ["title"], aiInput: "{{text}}" } as any;
const reset = () => { g.__aiAsked = []; g.__aiTune = null; g.__forgeLastRequest = null; };

console.log("an application with nothing to say");
reset();
g.__forgeStubResponse = '{"title":"Nurse"}';
let out: any = await aiExtract(step, ctx({ id: "u-1", role: "Recruiter", email: "r@app.test" }));
eq(out.title, "Nurse", "the step runs as configured");
eq(g.__forgeLastRequest?.model, "claude-sonnet-4-6", "on the configured model");
eq(g.__aiAsked, [{ workflowId: "draft-job", flowId: "FLOW-200", stepKey: "draft", action: "ai_extract",
                   actor: { id: "u-1", role: "Recruiter" }, model: "claude-sonnet-4-6" }],
   "the application is asked which workflow and step, who started it and which model");

console.log("a paused feature");
reset();
g.__aiTune = () => ({ off: "Job drafting with AI is paused while we check it. Write the description yourself for now." });
let err = "";
try { await aiExtract(step, ctx({ id: "u-1", role: "Recruiter" })); } catch (e) { err = String((e as Error).message); }
eq(err, "Job drafting with AI is paused while we check it. Write the description yourself for now.", "the step fails in the application's words");
eq(g.__forgeLastRequest, null, "and the model is never called");
g.__aiTune = () => ({ off: true });
err = "";
try { await aiDecide({ __nodeId: "pick", aiOptions: ["yes", "no"] } as any, ctx()); } catch (e) { err = String((e as Error).message); }
eq(err, "This AI feature is switched off.", "`off: true` says the feature is off");
eq(g.__aiAsked.at(-1)?.actor, null, "a run nobody started is asked with no actor");

console.log("a model rolled out");
reset();
g.__aiTune = (a: any) => (a.actor?.id === "u-2" ? { model: "claude-opus-5-5" } : null);
g.__forgeStubResponse = '{"generated_text":"Hello"}';
await aiGenerate({ __nodeId: "write", aiPrompt: "Say hi" } as any, ctx({ id: "u-2", role: "Candidate" }));
eq(g.__forgeLastRequest?.model, "claude-opus-5-5", "a person in the rollout gets the new model");
await aiGenerate({ __nodeId: "write", aiPrompt: "Say hi" } as any, ctx({ id: "u-3", role: "Candidate" }));
eq(g.__forgeLastRequest?.model, "claude-sonnet-4-6", "everyone else keeps the configured one");

console.log("a hook that throws");
reset();
g.__aiTune = () => { throw new Error("boom"); };
g.__forgeStubResponse = '{"title":"Nurse"}';
out = await aiExtract(step, ctx());
eq([out.title, g.__forgeLastRequest?.model], ["Nurse", "claude-sonnet-4-6"], "the step runs as configured");

if (failed) { console.log(`\n${failed} failed`); process.exit(1); }
console.log("\nall passed");

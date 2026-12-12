/**
 * Test stub for `@/lib/app-hooks/ai` (an-ai-step-is-the-applications-to-pause.test.mts,
 * via esbuild --alias): records each ask and answers whatever the test put on
 * globalThis.__aiTune.
 */
export async function tuneAi(ask: any) {
  const g = globalThis as any;
  (g.__aiAsked ??= []).push(ask);
  const t = g.__aiTune;
  return typeof t === "function" ? t(ask) : null;
}

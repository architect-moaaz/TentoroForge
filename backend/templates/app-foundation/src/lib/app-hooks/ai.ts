/**
 * THE APPLICATION'S SAY OVER ITS AI STEPS.
 *
 * Every AI step a process runs (`ai_generate`, `ai_classify`, `ai_extract`,
 * `ai_decide`, `ai_identify_product`) asks here before it calls the model.
 * This file is the APPLICATION'S, not the platform's: the platform writes
 * this default only where the application has none, and never replaces it.
 *
 *   ask.workflowId  the definition's slug as the engine runs it
 *   ask.flowId      the Blueprint's id for the same workflow (`FLOW-012`), or null
 *   ask.stepKey     the step's key in that definition
 *   ask.action      which AI step it is
 *   ask.actor       who started the run ({ id, role }), or null for a schedule or an event
 *   ask.model       the model the step would use
 *
 * Answer null to run it as configured. `{ off: "why" }` stops the step — the
 * run fails with those words, which is what the person sees — and `{ model }`
 * runs it on another model. A hook that throws is treated as null.
 */
export type AiAsk = {
  workflowId: string;
  flowId: string | null;
  stepKey: string;
  action: "ai_generate" | "ai_classify" | "ai_extract" | "ai_decide" | "ai_identify_product";
  actor: { id: string; role: string | null } | null;
  model: string;
};

export type AiTuning = { off?: string; model?: string } | null;

export async function tuneAi(ask: AiAsk): Promise<AiTuning> {
  void ask;
  return null;
}

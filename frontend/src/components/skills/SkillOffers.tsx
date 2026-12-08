"use client";

/**
 * The question an app asks when it opens: skills someone picked for it in
 * Settings → Skills and nobody has answered for yet. Yes switches the skill on;
 * "Use it and review my app" also hands Smith a request to check what is built
 * against it; "Not now" drops the question. Smith is told about the same offer
 * (`skills.smith_section`), so a yes typed in chat works too.
 *
 *   GET  /api/projects/{id}/skills                          → offers[]
 *   POST /api/projects/{id}/skills/{source}/{slug}/answer   { accept }
 */
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { errorText, type ProjectSkills, type SkillOffer } from "@/lib/skills";
import { useSmithDraftStore } from "@/stores/smithDraft";
import { Button } from "@/components/ui/button";
import { ReplaceDialog } from "@/components/skills/ReplaceDialog";

export function reviewRequest(name: string): string {
  return `Check what is already built against the “${name}” skill, tell me in plain words what it would change, and fix what it says is wrong.`;
}

export function SkillOffers({ projectId, onAsk }: { projectId: string; onAsk?: () => void }) {
  const qc = useQueryClient();
  const ask = useSmithDraftStore((s) => s.ask);
  const { data } = useQuery<ProjectSkills>({
    queryKey: ["project-skills", projectId, "offers"],
    queryFn: () => api.get<ProjectSkills>(`/api/projects/${projectId}/skills`),
    enabled: !!projectId,
    staleTime: 10_000,
  });
  const offers = data?.offers ?? [];
  const [pending, setPending] = useState<{ offer: SkillOffer; review: boolean } | null>(null);
  // What the offered skill overlaps in this app: it can only come in if those go.
  const clashesOf = (o: SkillOffer) => (data?.catalogue ?? []).find((s) => s.ref === o.skill.ref)?.clashes ?? [];
  const say = (offer: SkillOffer, review: boolean) => {
    if (clashesOf(offer).length > 0) setPending({ offer, review });
    else answer.mutate({ offer, accept: true, review });
  };

  const answer = useMutation({
    mutationFn: (v: { offer: SkillOffer; accept: boolean; review?: boolean; replace?: string[] }) =>
      api.post(`/api/projects/${projectId}/skills/${v.offer.skill.source}/${v.offer.skill.slug}/answer`, { accept: v.accept, ...(v.replace?.length ? { replace: v.replace } : {}) }),
    onSuccess: (_r, v) => {
      toast.success(v.accept ? `${v.offer.skill.name} is on for this app.` : "Skipped.");
      qc.invalidateQueries({ queryKey: ["project-skills", projectId] });
      if (v.accept && v.review) { ask(reviewRequest(v.offer.skill.name)); onAsk?.(); }
    },
    onError: (err) => toast.error(errorText(err, "That did not change.")),
  });

  if (offers.length === 0) return null;
  return (
    <div className="space-y-2 border-b bg-amber-50/60 p-3 dark:bg-slate-900" data-testid="skill-offers" role="region" aria-label="Skills picked for this app">
      {offers.map((o) => (
        <div key={o.skill.ref} className="rounded-lg border bg-white p-3 shadow-sm dark:bg-slate-950" data-testid="skill-offer">
          <p className="flex items-center gap-1.5 text-sm font-medium"><Sparkles className="h-4 w-4 text-amber-600" />“{o.skill.name}” was picked for this app{o.by ? ` by ${o.by}` : ""}</p>
          <p className="mt-1 text-sm text-muted-foreground">{o.skill.summary}</p>
          {o.note && <p className="mt-1 text-xs italic text-muted-foreground">“{o.note}”</p>}
          <p className="mt-2 text-sm">Use it from now on?</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button size="sm" disabled={answer.isPending} onClick={() => say(o, false)}>Yes, use it</Button>
            <Button size="sm" variant="outline" disabled={answer.isPending} onClick={() => say(o, true)}>Use it and review my app</Button>
            <Button size="sm" variant="ghost" disabled={answer.isPending} onClick={() => answer.mutate({ offer: o, accept: false })}>Not now</Button>
          </div>
          {clashesOf(o).length > 0 && (
            <p className="mt-2 text-xs text-amber-700 dark:text-amber-300" data-testid="offer-overlap">
              Overlaps {clashesOf(o).map((c) => c.name).join(", ")}, already in use here: you would choose which to keep.
            </p>
          )}
        </div>
      ))}
      {pending && (
        <ReplaceDialog skillName={pending.offer.skill.name} clashes={clashesOf(pending.offer)} where="this app" busy={answer.isPending}
          onCancel={() => setPending(null)}
          onConfirm={() => {
            const p = pending;
            answer.mutate({ offer: p.offer, accept: true, review: p.review, replace: clashesOf(p.offer).map((c) => c.ref) },
              { onSuccess: () => setPending(null) });
          }} />
      )}
    </div>
  );
}

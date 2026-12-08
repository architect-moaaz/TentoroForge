"use client";

/**
 * Skills for ONE app, from its workspace: what is on, what could be, and a way
 * to ask Smith to use one. Smith sees the same list (the backend keeps one
 * truth), so a skill added here is known to Smith on its next turn, and one
 * Smith adds shows up here when its turn ends (`refreshKey`).
 *
 *   GET /api/projects/{id}/skills                       → ProjectSkills
 *   PUT /api/projects/{id}/skills/{source}/{slug}       { on }
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, Loader2, MessageSquare, Plus, Search, Sparkles, X } from "lucide-react";
import { api } from "@/lib/api";
import { errorText, filterSkills, sortSkills, viaLabel, type ProjectSkills, type Skill } from "@/lib/skills";
import { useSmithDraftStore } from "@/stores/smithDraft";
import { Button } from "@/components/ui/button";
import { ReplaceDialog } from "@/components/skills/ReplaceDialog";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";

export function ProjectSkillsButton({
  projectId, refreshKey = 0, variant = "text", onAsk,
}: {
  projectId: string;
  /** Bump to read the list again (a Smith turn may have changed it). */
  refreshKey?: number;
  variant?: "text" | "icon";
  /** Called after "apply with Smith" fills the composer, so the host can show the chat. */
  onAsk?: () => void;
}) {
  const qc = useQueryClient();
  const key = ["project-skills", projectId, refreshKey] as const;
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const ask = useSmithDraftStore((s) => s.ask);
  const [replacing, setReplacing] = useState<Skill | null>(null);

  const { data, isLoading, isError } = useQuery<ProjectSkills>({
    queryKey: key,
    queryFn: () => api.get<ProjectSkills>(`/api/projects/${projectId}/skills`),
    enabled: !!projectId,
    staleTime: 15_000,
  });
  const inUse = data?.in_use ?? [];
  const max = data?.max_in_use ?? 12;
  const onRefs = useMemo(() => new Set(inUse.map((a) => a.skill.ref)), [inUse]);
  const rest = useMemo(
    () => sortSkills(filterSkills((data?.catalogue ?? []).filter((s) => !onRefs.has(s.ref)), query, ""), "top"),
    [data, onRefs, query],
  );

  const change = useMutation({
    mutationFn: (v: { skill: Skill; on: boolean; replace?: string[] }) =>
      api.put(`/api/projects/${projectId}/skills/${v.skill.source}/${v.skill.slug}`, { on: v.on, ...(v.replace?.length ? { replace: v.replace } : {}) }),
    onSuccess: (_r, v) => {
      toast.success(v.on ? `${v.skill.name} is on for this app.` : `${v.skill.name} is off for this app.`);
      setReplacing(null);
      qc.invalidateQueries({ queryKey: ["project-skills", projectId] });
    },
    onError: (err) => toast.error(errorText(err, "That did not change.")),
  });

  const clear = useMutation({
    mutationFn: (ref: string) => {
      const [source, ...rest] = ref.split(":");
      return api.put(`/api/projects/${projectId}/skills/${source}/${rest.join(":")}`, { on: false });
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project-skills", projectId] }),
    onError: (err) => toast.error(errorText(err, "Could not clear it.")),
  });

  const applyWithSmith = (s: Skill) => {
    ask(`Use the “${s.name}” skill on this app: review what is built against it and fix what it says is wrong.`);
    setOpen(false);
    onAsk?.();
  };

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger asChild>
        <button type="button" data-testid="skills-button" aria-label="Skills" title="Skills"
          className={variant === "icon"
            ? "relative flex h-8 w-8 items-center justify-center rounded-md text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-white"
            : "flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"}>
          <Sparkles className={variant === "icon" ? "h-4 w-4" : "h-3.5 w-3.5"} />
          {variant === "text" && "Skills"}{inUse.length > 0 && <span className={`rounded-full bg-slate-900 px-1.5 text-[10px] text-white dark:bg-slate-100 dark:text-slate-900 ${variant === "icon" ? "absolute -right-0.5 -top-0.5" : ""}`} data-testid="skills-badge">{inUse.length}</span>}
        </button>
      </SheetTrigger>
      <SheetContent side="right" className="flex w-full flex-col gap-0 sm:max-w-md" data-testid="project-skills">
        <SheetHeader className="border-b pb-4">
          <SheetTitle>Skills for this app</SheetTitle>
          <SheetDescription>
            Guidance Smith and the builders follow here. You can also just tell Smith: “use the SEO audit skill”.
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 py-4">
          {isLoading && <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />Loading…</p>}
          {isError && <p className="text-sm text-red-600">Skills could not be loaded.</p>}
          {data && (
            <>
              <section aria-label="In use">
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">In use · {inUse.length} of {max}</h3>
                {inUse.length === 0 ? (
                  <p className="text-sm text-muted-foreground" data-testid="none-in-use">None yet. Pick one below, or ask Smith.</p>
                ) : (
                  <ul className="space-y-2">
                    {inUse.map((a) => (
                      <li key={a.skill.ref} className="flex items-start gap-2 rounded-lg border p-3" data-testid="in-use-row">
                        <Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium">{a.skill.name}</p>
                          <p className="text-xs text-muted-foreground">{viaLabel(a.via, a.skill.on_for_org)}</p>
                        </div>
                        <Button size="sm" variant="ghost" aria-label={`Apply ${a.skill.name} with Smith`} title="Ask Smith to apply it" onClick={() => applyWithSmith(a.skill)}>
                          <MessageSquare className="h-4 w-4" />
                        </Button>
                        <Button size="sm" variant="ghost" aria-label={`Turn off ${a.skill.name}`} disabled={change.isPending} onClick={() => change.mutate({ skill: a.skill, on: false })}>
                          <X className="h-4 w-4" />
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
                {(data.held ?? []).length > 0 && (
                  <div className="mt-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" data-testid="held">
                    <p className="font-medium">Not followed: it overlaps another skill</p>
                    <p className="mt-0.5">Two skills on one subject can disagree, so only one is followed. Choose which to keep.</p>
                    <ul className="mt-2 space-y-2">
                      {(data.held ?? []).map((h) => (
                        <li key={h.skill.ref} className="rounded-md border border-amber-200 bg-white/70 p-2 dark:border-amber-800 dark:bg-slate-950/50">
                          <p><b>{h.skill.name}</b> overlaps <b>{h.because.name}</b>, which is followed.</p>
                          <div className="mt-1.5 flex flex-wrap gap-2">
                            <Button size="sm" variant="outline" disabled={change.isPending} data-testid="held-keep-winner"
                              onClick={() => change.mutate({ skill: h.skill, on: false })}>Remove {h.skill.name}</Button>
                            <Button size="sm" variant="outline" disabled={change.isPending} data-testid="held-swap"
                              onClick={() => change.mutate({ skill: h.skill, on: true, replace: [h.because.ref] })}>Use {h.skill.name} instead</Button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {data.gone.length > 0 && (
                  <div className="mt-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-800 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" data-testid="gone">
                    <p>{data.gone.length} skill{data.gone.length === 1 ? "" : "s"} this app used {data.gone.length === 1 ? "is" : "are"} no longer available.</p>
                    <ul className="mt-1 space-y-1">
                      {data.gone.map((ref) => (
                        <li key={ref} className="flex items-center justify-between gap-2">
                          <span className="truncate">{ref.split(":").pop()}</span>
                          <Button size="sm" variant="ghost" aria-label={`Clear ${ref}`} disabled={clear.isPending} onClick={() => clear.mutate(ref)}>Clear</Button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>
              <section aria-label="Available">
                <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Available</h3>
                <div className="relative mb-3">
                  <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search skills" aria-label="Search skills" className="pl-9" />
                </div>
                {rest.length === 0 ? (
                  <p className="text-sm text-muted-foreground">{query ? "No skill matches that." : "Every skill is already in use."}</p>
                ) : (
                  <ul className="space-y-2">
                    {rest.map((s) => (
                      <li key={s.ref} className="flex items-start gap-2 rounded-lg border p-3" data-testid="available-row">
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium">{s.name}</p>
                          <p className="line-clamp-2 text-xs text-muted-foreground">{s.summary}</p>
                          {(s.clashes ?? []).length > 0 && (
                            <p className="mt-1 text-xs text-amber-700 dark:text-amber-300" data-testid="overlap-hint">
                              Overlaps {(s.clashes ?? []).map((c) => c.name).join(", ")}
                            </p>
                          )}
                        </div>
                        <Button size="sm" variant="outline" aria-label={`Use ${s.name}`} disabled={change.isPending || (inUse.length >= max && (s.clashes ?? []).length === 0)}
                          title={inUse.length >= max && (s.clashes ?? []).length === 0 ? `An app follows up to ${max} skills at once` : undefined}
                          onClick={() => ((s.clashes ?? []).length > 0 ? setReplacing(s) : change.mutate({ skill: s, on: true }))}>
                          <Plus className="mr-1 h-3.5 w-3.5" />{(s.clashes ?? []).length > 0 ? "Replace…" : "Use"}
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          )}
        </div>
        {replacing && (
          <ReplaceDialog skillName={replacing.name} clashes={replacing.clashes ?? []} where="this app" busy={change.isPending}
            onCancel={() => setReplacing(null)}
            onConfirm={() => change.mutate({ skill: replacing, on: true, replace: (replacing.clashes ?? []).map((c) => c.ref) })} />
        )}
      </SheetContent>
    </Sheet>
  );
}

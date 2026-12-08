"use client";

/**
 * "Use in apps…": from Settings → Skills, choose which apps follow a skill —
 * a few, or all — and how. "Ask me in each app" (the default) leaves a question
 * in every chosen app: when its owner opens it the app asks "you picked this
 * skill — use it?", Smith knows about it, and a yes switches it on. "Switch on
 * now" skips the question. Nothing already built is changed either way.
 *
 *   GET  /api/orgs/{id}/skills/{source}/{slug}/apps
 *   POST /api/orgs/{id}/skills/{source}/{slug}/apply  { project_ids | all, mode, note }
 */
import { useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, Loader2, MessageSquare, Search, Zap } from "lucide-react";
import { api } from "@/lib/api";
import { applySummary, errorText, type AppStatus, type ApplyOutcome, type Skill } from "@/lib/skills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Mode = "ask" | "now";

const STATUS_LABEL: Record<AppStatus["status"], string> = { on: "Already using it", offered: "Waiting for an answer", off: "" };

export function ApplyToApps({ orgId, skill, open, onOpenChange }: {
  orgId: string; skill: Skill; open: boolean; onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const base = `/api/orgs/${orgId}/skills/${skill.source}/${skill.slug}`;
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [mode, setMode] = useState<Mode>("ask");
  const [note, setNote] = useState("");
  const [find, setFind] = useState("");
  const [outcome, setOutcome] = useState<ApplyOutcome | null>(null);

  const { data, isLoading, isError } = useQuery<{ apps: AppStatus[]; max_in_use: number }>({
    queryKey: ["skill-apps", orgId, skill.ref],
    queryFn: () => api.get(`${base}/apps`),
    enabled: open,
    staleTime: 0,
  });
  const apps = data?.apps ?? [];
  // An app that already follows it, or already has the question waiting, has nothing to choose.
  const choosable = useMemo(() => apps.filter((a) => a.status === "off"), [apps]);
  const shown = useMemo(() => {
    const q = find.trim().toLowerCase();
    return q ? apps.filter((a) => a.name.toLowerCase().includes(q)) : apps;
  }, [apps, find]);
  const allChosen = choosable.length > 0 && choosable.every((a) => picked.has(a.id));

  const toggle = (id: string) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const apply = useMutation({
    mutationFn: () => api.post<ApplyOutcome>(`${base}/apply`, { project_ids: [...picked], mode, note: note.trim() }),
    onSuccess: (o) => {
      setOutcome(o);
      toast.success(applySummary(o, mode));
      qc.invalidateQueries({ queryKey: ["skill-apps", orgId] });
      qc.invalidateQueries({ queryKey: ["skills", orgId] });
      qc.invalidateQueries({ queryKey: ["project-skills"] });
    },
    onError: (err) => toast.error(errorText(err, "That could not be saved.")),
  });

  const close = (o: boolean) => {
    onOpenChange(o);
    if (!o) { setPicked(new Set()); setOutcome(null); setNote(""); setFind(""); setMode("ask"); }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl" data-testid="apply-dialog">
        <DialogHeader>
          <DialogTitle>Use “{skill.name}” in your apps</DialogTitle>
          <DialogDescription>{skill.summary}</DialogDescription>
        </DialogHeader>

        {outcome ? (
          <div className="space-y-3" data-testid="apply-done">
            <p className="flex items-center gap-2 text-sm font-medium"><Check className="h-4 w-4 text-emerald-600" />{applySummary(outcome, mode)}</p>
            {mode === "ask" && outcome.offered > 0 && (
              <p className="text-sm text-muted-foreground">
                Each app will ask its owner when opened: “You picked this skill — use it?”. Smith knows too, so a yes in chat works as well.
              </p>
            )}
            <ul className="divide-y rounded-lg border text-sm">
              {outcome.results.map((r) => (
                <li key={r.id} className="flex items-center justify-between gap-3 px-3 py-2">
                  <span className="truncate">{r.name}</span>
                  <span className="flex shrink-0 items-center gap-3 text-xs text-muted-foreground">
                    {r.result === "offered" ? "Will ask" : r.result === "on" ? "On" : r.result === "already" ? "Already set" : r.note || r.result}
                    <Link href={`/org/${orgId}/projects/${r.id}`} className="underline underline-offset-2">Open</Link>
                  </span>
                </li>
              ))}
            </ul>
            <DialogFooter><Button onClick={() => close(false)}>Done</Button></DialogFooter>
          </div>
        ) : (
          <div className="space-y-4">
            <fieldset className="space-y-2">
              <legend className="mb-1 text-sm font-medium">How</legend>
              <ModeOption checked={mode === "ask"} onChange={() => setMode("ask")} icon={<MessageSquare className="h-4 w-4" />}
                title="Ask me in each app first" hint="Recommended. When you open the app, Smith asks if you want it, then follows it for what you build next." />
              <ModeOption checked={mode === "now"} onChange={() => setMode("now")} icon={<Zap className="h-4 w-4" />}
                title="Switch it on now" hint="No question. The app follows it from its next change." />
            </fieldset>

            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="text-sm font-medium">Which apps{picked.size ? ` · ${picked.size} chosen` : ""}</span>
                <Button type="button" variant="ghost" size="sm" disabled={choosable.length === 0}
                  onClick={() => setPicked(allChosen ? new Set() : new Set(choosable.map((a) => a.id)))}>
                  {allChosen ? "Clear" : `All ${choosable.length} apps`}
                </Button>
              </div>
              {apps.length > 6 && (
                <div className="relative mb-2">
                  <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                  <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find an app" aria-label="Find an app" className="pl-9" />
                </div>
              )}
              {isLoading ? <p className="text-sm text-muted-foreground">Loading your apps…</p>
                : isError ? <p className="text-sm text-red-600">Your apps could not be loaded.</p>
                : apps.length === 0 ? <p className="text-sm text-muted-foreground">You have no apps yet. Create one, then come back.</p>
                : (
                  <ul className="max-h-64 divide-y overflow-y-auto rounded-lg border" data-testid="apply-apps">
                    {shown.map((a) => (
                      <li key={a.id}>
                        <label className={`flex items-center gap-3 px-3 py-2 text-sm ${a.status === "off" ? "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800" : "opacity-60"}`}>
                          <input type="checkbox" disabled={a.status !== "off"} checked={picked.has(a.id)} onChange={() => toggle(a.id)} aria-label={a.name} />
                          <span className="min-w-0 flex-1 truncate">{a.name}</span>
                          {a.status !== "off" && <span className="shrink-0 text-xs text-muted-foreground">{STATUS_LABEL[a.status]}</span>}
                        </label>
                      </li>
                    ))}
                  </ul>
                )}
            </div>

            {mode === "ask" && (
              <div>
                <label htmlFor="apply-note" className="mb-1 block text-sm font-medium">A note for the owner <span className="font-normal text-muted-foreground">(optional)</span></label>
                <Input id="apply-note" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} placeholder="e.g. for the new landing page" />
              </div>
            )}

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => close(false)}>Cancel</Button>
              <Button type="button" disabled={picked.size === 0 || apply.isPending} onClick={() => apply.mutate()} data-testid="apply-submit">
                {apply.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
                {mode === "ask" ? `Offer to ${picked.size || ""} app${picked.size === 1 ? "" : "s"}` : `Switch on in ${picked.size || ""} app${picked.size === 1 ? "" : "s"}`}
              </Button>
            </DialogFooter>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ModeOption({ checked, onChange, icon, title, hint }: {
  checked: boolean; onChange: () => void; icon: React.ReactNode; title: string; hint: string;
}) {
  return (
    <label className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${checked ? "border-slate-900 bg-slate-50 dark:border-slate-100 dark:bg-slate-800" : ""}`}>
      <input type="radio" name="apply-mode" checked={checked} onChange={onChange} className="mt-1" aria-label={title} />
      <span className="min-w-0">
        <span className="flex items-center gap-1.5 text-sm font-medium">{icon}{title}</span>
        <span className="block text-xs text-muted-foreground">{hint}</span>
      </span>
    </label>
  );
}

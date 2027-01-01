"use client";

/**
 * "Create from an app": pick one of the organisation's apps, then the entities, pages and workflows that make the
 * feature. The server draws a package draft out of them — the roles, permissions and rules that go with them, the
 * statements that cover them, and the app's own names turned into parameters — which opens in the editor to be
 * read, changed and saved. Nothing is saved until then.
 *
 *   GET  /api/orgs/{id}/projects
 *   GET  /api/projects/{id}/feature-skills          the app's parts
 *   POST /api/projects/{id}/feature-skills/extract  { entities, pages, workflows, name }
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { errorText } from "@/lib/skills";
import type { AppParts, FeatureSkillDetail, ProjectFeatureSkills } from "@/lib/featureSkills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Section = "entities" | "pages" | "workflows";

const HEADS: Record<Section, string> = { entities: "Record types", pages: "Pages", workflows: "Workflows" };

export function ExtractFeatureSkill({ orgId, open, onOpenChange, onDraft }: {
  orgId: string;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onDraft: (draft: FeatureSkillDetail) => void;
}) {
  const [projectId, setProjectId] = useState("");
  const [name, setName] = useState("");
  const [picked, setPicked] = useState<Record<Section, Set<string>>>({ entities: new Set(), pages: new Set(), workflows: new Set() });
  const [error, setError] = useState("");

  const apps = useQuery<{ id: string; name: string }[]>({
    queryKey: ["org-projects", orgId],
    queryFn: () => api.get(`/api/orgs/${orgId}/projects`),
    enabled: open,
  });
  const parts = useQuery<ProjectFeatureSkills>({
    queryKey: ["project-feature-skills", projectId],
    queryFn: () => api.get(`/api/projects/${projectId}/feature-skills`),
    enabled: open && !!projectId,
  });
  const count = picked.entities.size + picked.pages.size + picked.workflows.size;

  const extract = useMutation({
    mutationFn: () => api.post<FeatureSkillDetail>(`/api/projects/${projectId}/feature-skills/extract`, {
      entities: [...picked.entities], pages: [...picked.pages], workflows: [...picked.workflows], name: name.trim(),
    }),
    onSuccess: (d) => { onDraft(d); reset(); },
    onError: (err) => setError(errorText(err, "A draft could not be made from those parts.")),
  });

  const reset = () => {
    setProjectId(""); setName(""); setError("");
    setPicked({ entities: new Set(), pages: new Set(), workflows: new Set() });
  };
  const toggle = (s: Section, id: string) => setPicked((p) => {
    const next = new Set(p[s]);
    if (next.has(id)) next.delete(id); else next.add(id);
    return { ...p, [s]: next };
  });
  const rows = useMemo(() => {
    const p: AppParts | undefined = parts.data?.parts;
    if (!p) return null;
    return {
      entities: p.entities.map((e) => ({ id: e.id, label: e.name, hint: e.fields.slice(0, 5).join(", ") })),
      pages: p.pages.map((x) => ({ id: x.id, label: x.name, hint: x.route })),
      workflows: p.workflows.map((w) => ({ id: w.id, label: w.name, hint: "" })),
    } as Record<Section, { id: string; label: string; hint: string }[]>;
  }, [parts.data]);

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!extract.isPending) { onOpenChange(o); if (!o) reset(); } }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl" data-testid="extract-dialog">
        <DialogHeader>
          <DialogTitle>Create a feature skill from an app</DialogTitle>
          <DialogDescription>
            Choose the parts of an app that make the feature. Their roles, permissions, rules and checks come with
            them, and the app&apos;s own names become parameters another app answers with its own.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-4">
          <div className="space-y-1.5">
            <Label htmlFor="extract-app">App</Label>
            <select id="extract-app" value={projectId} onChange={(e) => { setProjectId(e.target.value); setPicked({ entities: new Set(), pages: new Set(), workflows: new Set() }); }}
              className="h-9 w-full rounded-md border bg-transparent px-2 text-sm" data-testid="extract-app">
              <option value="">Choose an app…</option>
              {(apps.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.name || "Untitled"}</option>)}
            </select>
          </div>
          {projectId && parts.isLoading && <p className="text-sm text-muted-foreground">Reading the app…</p>}
          {projectId && parts.isError && <p className="text-sm text-red-600">{errorText(parts.error, "This app could not be read.")}</p>}
          {rows && (
            <div className="grid gap-4 sm:grid-cols-3">
              {(Object.keys(HEADS) as Section[]).map((s) => (
                <fieldset key={s} className="space-y-1.5">
                  <legend className="mb-1 text-sm font-medium">{HEADS[s]}</legend>
                  {rows[s].length === 0 && <p className="text-xs text-muted-foreground">None</p>}
                  {rows[s].map((r) => (
                    <label key={r.id} className="flex items-start gap-2 text-sm">
                      <input type="checkbox" className="mt-1" checked={picked[s].has(r.id)} onChange={() => toggle(s, r.id)}
                        data-testid={`pick-${r.id}`} />
                      <span>{r.label}{r.hint && <span className="block text-xs text-muted-foreground">{r.hint}</span>}</span>
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
          )}
          {rows && (
            <div className="space-y-1.5">
              <Label htmlFor="extract-name">Name</Label>
              <Input id="extract-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Chosen from what you picked when left empty" />
            </div>
          )}
          {error && <p role="alert" className="text-sm text-red-600" data-testid="extract-error">{error}</p>}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={extract.isPending}>Cancel</Button>
          <Button disabled={!projectId || count === 0 || extract.isPending} onClick={() => { setError(""); extract.mutate(); }} data-testid="extract-submit">
            {extract.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Make the draft
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

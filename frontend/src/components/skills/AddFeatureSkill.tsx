"use client";

/**
 * "Add to an app": pick one of the organisation's apps and a version, answer the parameters (a record type or role
 * from the app's own list, or a new name), see what it would add — nothing changes for the preview — and add it.
 * Adding is one version of the app's definition: it can be undone like any other change.
 *
 *   GET  /api/orgs/{id}/feature-skills/{slug}/apps
 *   GET  /api/projects/{id}/feature-skills                     the app's parts, to answer from
 *   POST /api/projects/{id}/feature-skills/{slug}/preview      { version, params }
 *   POST /api/projects/{id}/feature-skills/{slug}/apply        { version, params }
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CheckCircle2, Eye, Loader2 } from "lucide-react";
import { api } from "@/lib/api";
import { errorText } from "@/lib/skills";
import {
  answersFor, defaultsOf, fieldChoices, groupChanges, missingParams,
  type ApplyResult, type FeatureParam, type FeatureSkill, type ParamValues, type ProjectFeatureSkills,
} from "@/lib/featureSkills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

const field = "h-9 w-full rounded-md border bg-transparent px-2 text-sm";
const NEW = "__new__";

export function AddFeatureSkill({ orgId, skill, open, onOpenChange }: {
  orgId: string; skill: FeatureSkill; open: boolean; onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const [projectId, setProjectId] = useState("");
  const [version, setVersion] = useState(skill.version);
  const [values, setValues] = useState<ParamValues>(() => defaultsOf(skill.parameters));
  const [typed, setTyped] = useState<Record<string, boolean>>({});
  const [preview, setPreview] = useState<ApplyResult | null>(null);
  const [done, setDone] = useState<ApplyResult | null>(null);
  const [error, setError] = useState("");

  const apps = useQuery<{ apps: { id: string; name: string; versions: string[] }[] }>({
    queryKey: ["feature-skill-apps", orgId, skill.slug],
    queryFn: () => api.get(`/api/orgs/${orgId}/feature-skills/${skill.slug}/apps`),
    enabled: open,
    staleTime: 0,
  });
  const detail = useQuery<{ parameters: FeatureParam[] }>({
    queryKey: ["feature-skill", orgId, skill.slug, version],
    queryFn: () => api.get(`/api/orgs/${orgId}/feature-skills/${skill.slug}?version=${encodeURIComponent(version)}`),
    enabled: open && version !== skill.version,
  });
  const params = (version === skill.version ? skill.parameters : detail.data?.parameters) ?? skill.parameters;
  const parts = useQuery<ProjectFeatureSkills>({
    queryKey: ["project-feature-skills", projectId],
    queryFn: () => api.get(`/api/projects/${projectId}/feature-skills`),
    enabled: open && !!projectId,
  });

  // Another version may ask other questions: start its answers from its own defaults once it has been read.
  useEffect(() => { setValues(defaultsOf(params)); setPreview(null); }, [version, detail.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const missing = missingParams(params, values);
  const body = () => ({ version, params: answersFor(params, values) });

  const look = useMutation({
    mutationFn: () => api.post<ApplyResult>(`/api/projects/${projectId}/feature-skills/${skill.slug}/preview`, body()),
    onSuccess: (r) => { setPreview(r); setError(""); },
    onError: (err) => { setPreview(null); setError(errorText(err, "That could not be previewed.")); },
  });
  const add = useMutation({
    mutationFn: () => api.post<ApplyResult>(`/api/projects/${projectId}/feature-skills/${skill.slug}/apply`, body()),
    onSuccess: (r) => {
      setDone(r); setError("");
      toast.success(r.summary);
      qc.invalidateQueries({ queryKey: ["feature-skills", orgId] });
      qc.invalidateQueries({ queryKey: ["feature-skill-apps", orgId] });
      qc.invalidateQueries({ queryKey: ["project-feature-skills", projectId] });
      qc.invalidateQueries({ queryKey: ["project-skills"] });
    },
    onError: (err) => setError(errorText(err, "That could not be added.")),
  });

  const set = (name: string, v: string) => { setValues((x) => ({ ...x, [name]: v })); setPreview(null); };
  const close = (o: boolean) => {
    if (look.isPending || add.isPending) return;
    onOpenChange(o);
    if (!o) { setProjectId(""); setPreview(null); setDone(null); setError(""); setValues(defaultsOf(skill.parameters)); setVersion(skill.version); }
  };
  const groups = useMemo(() => (preview ? groupChanges(preview.added) : []), [preview]);
  const app = apps.data?.apps.find((a) => a.id === projectId);
  const p = parts.data?.parts;

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl" data-testid="add-feature-dialog">
        <DialogHeader>
          <DialogTitle>Add “{skill.name}” to an app</DialogTitle>
          <DialogDescription>{skill.description}</DialogDescription>
        </DialogHeader>

        {done ? (
          <div className="space-y-3" data-testid="add-feature-done">
            <p className="flex items-start gap-2 text-sm"><CheckCircle2 className="mt-0.5 h-4 w-4 text-emerald-600" />{done.summary}</p>
            {done.proofs.length > 0 && (
              <p className="text-sm text-muted-foreground">Checked with the app&apos;s statements from now on: {done.proofs.map((x) => x.says).join("; ")}.</p>
            )}
            <DialogFooter><Button onClick={() => close(false)}>Done</Button></DialogFooter>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-[2fr_1fr]">
              <div className="space-y-1.5">
                <Label htmlFor="add-app">App</Label>
                <select id="add-app" value={projectId} onChange={(e) => { setProjectId(e.target.value); setPreview(null); setError(""); }}
                  className={field} data-testid="add-app">
                  <option value="">Choose an app…</option>
                  {(apps.data?.apps ?? []).map((a) => (
                    <option key={a.id} value={a.id}>{a.name}{a.versions.length ? ` (has ${a.versions.join(", ")})` : ""}</option>
                  ))}
                </select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="add-version">Version</Label>
                <select id="add-version" value={version} onChange={(e) => setVersion(e.target.value)} className={field}>
                  {skill.versions.map((v) => <option key={v.version} value={v.version}>{v.version}{v.version === skill.version ? " (newest)" : ""}</option>)}
                </select>
              </div>
            </div>
            {app && app.versions.length > 0 && (
              <p className="text-xs text-muted-foreground">This app already took in version {app.versions.join(", ")}. Adding it again adds a second copy with the names you give.</p>
            )}

            {projectId && params.length > 0 && (
              <fieldset className="space-y-3" data-testid="param-fields">
                <legend className="text-sm font-medium">Parameters</legend>
                {params.map((param) => {
                  const id = `param-${param.name}`;
                  const v = values[param.name] ?? "";
                  const list = param.kind === "entity" ? (p?.entities ?? []).map((e) => e.name)
                    : param.kind === "role" ? (p?.roles ?? []).map((r) => r.name)
                      : param.kind === "field" ? fieldChoices(param, values, p) : [];
                  const choosing = (param.kind === "entity" || param.kind === "role") && !typed[param.name] && (list.length === 0 || list.includes(v) || !v);
                  return (
                    <div key={param.name} className="space-y-1">
                      <Label htmlFor={id}>{param.label}{param.required !== false ? "" : " (optional)"}</Label>
                      {param.kind === "choice" ? (
                        <select id={id} value={v} onChange={(e) => set(param.name, e.target.value)} className={field}>
                          <option value="">Choose…</option>
                          {(param.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}
                        </select>
                      ) : choosing && list.length > 0 ? (
                        <select id={id} value={list.includes(v) ? v : ""} className={field}
                          onChange={(e) => { if (e.target.value === NEW) { setTyped((t) => ({ ...t, [param.name]: true })); set(param.name, ""); } else set(param.name, e.target.value); }}>
                          <option value="">Choose…</option>
                          {list.map((o) => <option key={o} value={o}>{o} (this app&apos;s)</option>)}
                          <option value={NEW}>A new one…</option>
                        </select>
                      ) : param.kind === "field" && list.length > 0 ? (
                        <select id={id} value={v} onChange={(e) => set(param.name, e.target.value)} className={field}>
                          <option value="">Choose…</option>
                          {list.map((o) => <option key={o} value={o}>{o}</option>)}
                        </select>
                      ) : (
                        <Input id={id} type={param.kind === "number" ? "number" : "text"} value={v}
                          onChange={(e) => set(param.name, e.target.value)}
                          placeholder={param.kind === "entity" ? "A new record type, e.g. Booking" : param.kind === "role" ? "A new role, e.g. Approver" : ""} />
                      )}
                      {param.help && <p className="text-xs text-muted-foreground">{param.help}</p>}
                    </div>
                  );
                })}
              </fieldset>
            )}

            {preview && (
              <div className="space-y-2 rounded-lg border bg-muted/30 p-3 text-sm" data-testid="add-preview">
                <p className="font-medium">{preview.summary}</p>
                <ul className="space-y-1">
                  {groups.map((g) => <li key={g.kind}><span className="text-muted-foreground">{g.kind}:</span> {g.names.join(", ")}</li>)}
                </ul>
                {preview.reused.filter((r) => r.kind === "entity" || r.kind === "role").length > 0 && (
                  <p><span className="text-muted-foreground">Built on:</span> {preview.reused.filter((r) => r.kind === "entity" || r.kind === "role")
                    .map((r) => r.name + (r.fields_added?.length ? ` (+ ${r.fields_added.join(", ")})` : "")).join(", ")}</p>
                )}
                {preview.proofs.length > 0 && <p><span className="text-muted-foreground">Checked afterwards:</span> {preview.proofs.map((x) => x.says).join("; ")}</p>}
                <p className="text-xs text-muted-foreground">{preview.diff.length} change{preview.diff.length === 1 ? "" : "s"} to the app&apos;s definition. Nothing has been changed yet.</p>
              </div>
            )}
            {error && <p role="alert" className="text-sm text-red-600" data-testid="add-error">{error}</p>}
            {projectId && missing.length > 0 && !error && (
              <p className="text-xs text-muted-foreground">Still to answer: {missing.join(", ")}.</p>
            )}
            <DialogFooter>
              <Button variant="outline" onClick={() => close(false)}>Cancel</Button>
              <Button variant="outline" disabled={!projectId || missing.length > 0 || look.isPending} onClick={() => look.mutate()} data-testid="add-preview-button">
                {look.isPending ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Eye className="mr-1 h-4 w-4" />}Preview
              </Button>
              <Button disabled={!preview || add.isPending} onClick={() => add.mutate()} data-testid="add-apply">
                {add.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Add to the app
              </Button>
            </DialogFooter>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

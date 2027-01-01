"use client";

/**
 * Write a feature skill, or save the next version of one. The guidance, the parameters and the proofs are edited
 * as fields; the fragment (the Blueprint parts, with placeholders) and the components are shown as JSON and can be
 * edited as JSON. A save never rewrites an existing version: it adds the next one, so an app that took in an older
 * version keeps it.
 *
 *   POST /api/orgs/{id}/feature-skills            a new skill (1.0.0)
 *   PUT  /api/orgs/{id}/feature-skills/{slug}     its next version { …, bump, notes }
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { errorText } from "@/lib/skills";
import {
  KIND_LABEL, STARTER_FRAGMENT, emptyParam, emptyProof, readJson,
  type FeatureParam, type FeatureProof, type FeatureSkillDetail, type ParamKind,
} from "@/lib/featureSkills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Bump = "minor" | "major" | "patch";

export interface FeatureEditorStart {
  /** The skill a new version is saved for; absent for a new skill. */
  slug?: string;
  /** What the form starts from: a version of the skill, or a draft made from an app. */
  draft: Partial<FeatureSkillDetail>;
}

const field = "h-9 w-full rounded-md border bg-transparent px-2 text-sm";

export function FeatureSkillEditor({ orgId, start, categories, open, onOpenChange, onSaved }: {
  orgId: string;
  start: FeatureEditorStart;
  categories: { key: string; name: string }[];
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onSaved: (s: FeatureSkillDetail, created: boolean) => void;
}) {
  const qc = useQueryClient();
  const newVersion = !!start.slug;
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("product");
  const [guidance, setGuidance] = useState("");
  const [params, setParams] = useState<FeatureParam[]>([]);
  const [proofs, setProofs] = useState<FeatureProof[]>([]);
  const [fragmentText, setFragmentText] = useState("");
  const [componentsText, setComponentsText] = useState("");
  const [notes, setNotes] = useState("");
  const [bump, setBump] = useState<Bump>("minor");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    const d = start.draft;
    setName(d.name ?? "");
    setDescription(d.description ?? "");
    setCategory(d.category || "product");
    setGuidance(d.guidance ?? "");
    setParams((d.parameters ?? []).map((p) => ({ ...p })));
    setProofs((d.proofs ?? []).map((p) => ({ ...p })));
    setFragmentText(JSON.stringify(d.fragment ?? (newVersion ? {} : STARTER_FRAGMENT), null, 2));
    setComponentsText(JSON.stringify(d.components ?? [], null, 2));
    setNotes("");
    setBump("minor");
    setError("");
  }, [open, start, newVersion]);

  const fragment = useMemo(() => readJson<Record<string, unknown>>(fragmentText, "object"), [fragmentText]);
  const components = useMemo(() => readJson<unknown[]>(componentsText, "array"), [componentsText]);

  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name, description, category, guidance, parameters: params, proofs,
        fragment: fragment.value ?? {}, components: components.value ?? [], notes,
        ...(newVersion ? { bump } : {}),
      };
      return newVersion
        ? api.put<FeatureSkillDetail>(`/api/orgs/${orgId}/feature-skills/${start.slug}`, payload)
        : api.post<FeatureSkillDetail>(`/api/orgs/${orgId}/feature-skills`, payload);
    },
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["feature-skills", orgId] });
      qc.removeQueries({ queryKey: ["feature-skill", orgId, s.slug] });
      onSaved(s, !newVersion);
    },
    onError: (err) => setError(errorText(err, "That feature skill could not be saved.")),
  });

  const setParam = (i: number, patch: Partial<FeatureParam>) => setParams((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const setProof = (i: number, patch: Partial<FeatureProof>) => setProofs((ps) => ps.map((p, j) => (j === i ? { ...p, ...patch } : p)));
  const entityParams = params.filter((p) => p.kind === "entity" && p.name);
  const jsonProblem = fragment.error || components.error;

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!save.isPending) onOpenChange(o); }}>
      <DialogContent className="max-h-[92vh] overflow-y-auto sm:max-w-3xl" data-testid="feature-editor">
        <DialogHeader>
          <DialogTitle>{newVersion ? `New version of ${start.draft.name ?? "this feature skill"}` : "New feature skill"}</DialogTitle>
          <DialogDescription>
            A feature built once that any app in your organisation can take in, with its names filled in. Write
            placeholders such as {"{{entity}}"} or {"{{approverRole}}"} wherever an app should use its own names.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); setError(""); save.mutate(); }}>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="fs-name">Name</Label>
              <Input id="fs-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Approval chain" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="fs-category">Kind of work</Label>
              <select id="fs-category" value={category} onChange={(e) => setCategory(e.target.value)} className={field}>
                {categories.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
              </select>
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fs-description">What it does</Label>
            <Input id="fs-description" value={description} onChange={(e) => setDescription(e.target.value)}
              placeholder="Records above a threshold wait for an approver before they go ahead." />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="fs-guidance">Guidance</Label>
            <Textarea id="fs-guidance" rows={6} value={guidance} onChange={(e) => setGuidance(e.target.value)}
              placeholder="What the feature is, and how it should be built and changed. The builders and Smith read this." />
          </div>

          <section aria-labelledby="fs-params-head" className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 id="fs-params-head" className="text-sm font-medium">Parameters</h3>
              <Button type="button" variant="outline" size="sm" onClick={() => setParams((ps) => [...ps, emptyParam()])} data-testid="add-param">
                <Plus className="mr-1 h-3.5 w-3.5" />Add parameter
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              What a person answers when they add it. A record type or role can be one the app already has (it is built on) or a new name (it is created).
            </p>
            {params.length === 0 && <p className="text-sm text-muted-foreground">No parameters: the feature is added as it is written.</p>}
            <ul className="space-y-2">
              {params.map((p, i) => (
                <li key={i} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[1fr_1.4fr_0.9fr_1fr_auto]" data-testid="param-row">
                  <Input aria-label="Parameter name" value={p.name} onChange={(e) => setParam(i, { name: e.target.value })} placeholder="entity" />
                  <Input aria-label="What it is called" value={p.label} onChange={(e) => setParam(i, { label: e.target.value })} placeholder="Record that needs approval" />
                  <select aria-label="Kind" value={p.kind} onChange={(e) => setParam(i, { kind: e.target.value as ParamKind })} className={field}>
                    {(Object.keys(KIND_LABEL) as ParamKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
                  </select>
                  <Input aria-label="Default" value={p.default === null || p.default === undefined ? "" : String(p.default)}
                    onChange={(e) => setParam(i, { default: e.target.value })} placeholder="Default" />
                  <div className="flex items-center gap-2">
                    <label className="flex items-center gap-1 text-xs">
                      <input type="checkbox" checked={p.required !== false} onChange={(e) => setParam(i, { required: e.target.checked })} />Required
                    </label>
                    <Button type="button" variant="ghost" size="sm" aria-label={`Remove ${p.name || "parameter"}`} onClick={() => setParams((ps) => ps.filter((_, j) => j !== i))}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                  {p.kind === "choice" && (
                    <Input className="sm:col-span-5" aria-label="Options" value={(p.options ?? []).join(", ")}
                      onChange={(e) => setParam(i, { options: e.target.value.split(",").map((o) => o.trim()).filter(Boolean) })}
                      placeholder="Options, separated by commas" />
                  )}
                  {p.kind === "field" && (
                    <select className={`${field} sm:col-span-5`} aria-label="Field of" value={p.of ?? ""} onChange={(e) => setParam(i, { of: e.target.value })}>
                      <option value="">A field of any record type</option>
                      {entityParams.map((e) => <option key={e.name} value={e.name}>A field of {e.label || e.name}</option>)}
                    </select>
                  )}
                </li>
              ))}
            </ul>
          </section>

          <section aria-labelledby="fs-proofs-head" className="space-y-2">
            <div className="flex items-center justify-between">
              <h3 id="fs-proofs-head" className="text-sm font-medium">Proofs</h3>
              <Button type="button" variant="outline" size="sm" onClick={() => setProofs((ps) => [...ps, emptyProof()])} data-testid="add-proof">
                <Plus className="mr-1 h-3.5 w-3.5" />Add proof
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">What must work once the feature is added. Each is checked with the app&apos;s own statements.</p>
            <ul className="space-y-2">
              {proofs.map((p, i) => (
                <li key={i} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-[2fr_0.9fr_1.4fr_auto]" data-testid="proof-row">
                  <Input aria-label="What must happen" value={p.says} onChange={(e) => setProof(i, { says: e.target.value })} placeholder="The approvals page opens" />
                  <select aria-label="Proof kind" value={p.kind} onChange={(e) => setProof(i, { kind: e.target.value as FeatureProof["kind"] })} className={field}>
                    <option value="page">A page opens</option>
                    <option value="workflow">A workflow runs</option>
                    <option value="request">An address answers</option>
                  </select>
                  <Input aria-label="Where" value={(p.kind === "page" ? p.route : p.kind === "workflow" ? p.workflow : p.path) ?? ""}
                    onChange={(e) => setProof(i, p.kind === "page" ? { route: e.target.value } : p.kind === "workflow" ? { workflow: e.target.value } : { path: e.target.value })}
                    placeholder={p.kind === "page" ? "/{{entity.slug}}" : p.kind === "workflow" ? "FLOW-001" : "/api/data/{{entity.table}}"} />
                  <Button type="button" variant="ghost" size="sm" aria-label="Remove proof" onClick={() => setProofs((ps) => ps.filter((_, j) => j !== i))}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </li>
              ))}
            </ul>
          </section>

          <section className="space-y-1.5">
            <Label htmlFor="fs-fragment">Fragment (JSON)</Label>
            <p className="text-xs text-muted-foreground">
              The Blueprint parts: entities, relationships, roles, permissions, pages, workflows, businessRules. Ids are the skill&apos;s own (ENTITY-001 …) and are renumbered in each app.
            </p>
            <Textarea id="fs-fragment" rows={12} spellCheck={false} value={fragmentText} onChange={(e) => setFragmentText(e.target.value)}
              className="font-mono text-xs" aria-invalid={!!fragment.error} data-testid="fragment-json" />
            {fragment.error && <p className="text-xs text-red-600" role="alert">{fragment.error}</p>}
          </section>
          <section className="space-y-1.5">
            <Label htmlFor="fs-components">Components (JSON)</Label>
            <p className="text-xs text-muted-foreground">Optional code: {"{ kind: \"page\", page, load, view }"} for a coded page, {"{ kind: \"part\", file, code }"} for a part of the app&apos;s kit.</p>
            <Textarea id="fs-components" rows={4} spellCheck={false} value={componentsText} onChange={(e) => setComponentsText(e.target.value)}
              className="font-mono text-xs" aria-invalid={!!components.error} />
            {components.error && <p className="text-xs text-red-600" role="alert">{components.error}</p>}
          </section>

          {newVersion && (
            <div className="grid gap-3 sm:grid-cols-[1fr_2fr]">
              <div className="space-y-1.5">
                <Label htmlFor="fs-bump">This version</Label>
                <select id="fs-bump" value={bump} onChange={(e) => setBump(e.target.value as Bump)} className={field}>
                  <option value="patch">A fix (1.0.x)</option>
                  <option value="minor">An addition (1.x.0)</option>
                  <option value="major">A change apps must re-check (x.0.0)</option>
                </select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="fs-notes">What changed</Label>
                <Input id="fs-notes" value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="Approvers now see the amount." />
              </div>
            </div>
          )}

          {error && <p role="alert" className="text-sm text-red-600" data-testid="feature-error">{error}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={save.isPending}>Cancel</Button>
            <Button type="submit" disabled={save.isPending || !!jsonProblem || !name.trim()} data-testid="feature-save">
              {save.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}
              {newVersion ? "Save new version" : "Save to the library"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

"use client";

/**
 * Settings → Skills → Feature skills: the organisation's library of whole features. Each one is a feature built
 * once (an approval chain, a booking calendar with slots, a paywall) that any of the organisation's apps can take
 * in, with its own names filled in, and that is checked once it is added. A skill keeps every version it was saved
 * at; an app keeps the version it took in.
 *
 *   GET    /api/orgs/{id}/feature-skills
 *   GET    /api/orgs/{id}/feature-skills/{slug}?version=
 *   DELETE /api/orgs/{id}/feature-skills/{slug}
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Blocks, Loader2, PackagePlus, Pencil, Plus, Search, Trash2, Wand2 } from "lucide-react";
import { api } from "@/lib/api";
import { errorText } from "@/lib/skills";
import { KIND_LABEL, holdsSummary, type FeatureLibrary, type FeatureSkill, type FeatureSkillDetail } from "@/lib/featureSkills";
import { FeatureSkillEditor, type FeatureEditorStart } from "@/components/skills/FeatureSkillEditor";
import { ExtractFeatureSkill } from "@/components/skills/ExtractFeatureSkill";
import { AddFeatureSkill } from "@/components/skills/AddFeatureSkill";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export function FeatureSkills({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const key = ["feature-skills", orgId] as const;
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<FeatureSkill | null>(null);
  const [version, setVersion] = useState("");
  const [editor, setEditor] = useState<FeatureEditorStart | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [adding, setAdding] = useState<FeatureSkill | null>(null);
  const [removing, setRemoving] = useState<FeatureSkill | null>(null);

  const { data, isLoading, isError } = useQuery<FeatureLibrary>({
    queryKey: key,
    queryFn: () => api.get<FeatureLibrary>(`/api/orgs/${orgId}/feature-skills`),
  });
  const skills = data?.skills ?? [];
  const categories = data?.categories ?? [];
  const shown = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return skills.filter((s) => words.every((w) => `${s.name} ${s.description} ${s.category_name}`.toLowerCase().includes(w)));
  }, [skills, query]);

  const shownVersion = version || open?.version || "";
  const detail = useQuery<FeatureSkillDetail>({
    queryKey: ["feature-skill", orgId, open?.slug, shownVersion],
    queryFn: () => api.get<FeatureSkillDetail>(`/api/orgs/${orgId}/feature-skills/${open!.slug}?version=${encodeURIComponent(shownVersion)}`),
    enabled: !!open,
  });

  const remove = useMutation({
    mutationFn: (s: FeatureSkill) => api.delete(`/api/orgs/${orgId}/feature-skills/${s.slug}`),
    onSuccess: (_r, s) => {
      toast.success(`${s.name} was removed from the library. Apps that took it in keep what they have.`);
      setRemoving(null); setOpen(null);
      qc.invalidateQueries({ queryKey: key });
    },
    onError: (err) => { toast.error(errorText(err, "Could not remove it.")); setRemoving(null); },
  });

  const saved = (s: FeatureSkillDetail, created: boolean) => {
    setEditor(null);
    toast.success(created ? `${s.name} ${s.version} is in your organisation's library.` : `${s.name} ${s.version} was saved. Apps keep the version they took in.`);
    setOpen(null); setVersion("");
  };

  const choose = (s: FeatureSkill) => { setOpen(s); setVersion(""); };

  if (isLoading) return <p className="text-muted-foreground">Loading…</p>;
  if (isError) return <p className="text-sm text-red-600">Feature skills could not be loaded. Try refreshing the page.</p>;

  const actions = (
    <span className="flex items-center gap-2">
      <Button variant="outline" onClick={() => setExtracting(true)} data-testid="create-from-app"><Wand2 className="mr-1 h-4 w-4" />Create from an app</Button>
      <Button onClick={() => setEditor({ draft: {} })} data-testid="new-feature-skill"><Plus className="mr-1 h-4 w-4" />New feature skill</Button>
    </span>
  );

  return (
    <div data-testid="feature-skills">
      <p className="mb-4 max-w-2xl text-sm text-muted-foreground">
        Whole features your team built once — their records, pages, workflows, roles and rules — that any of your apps can
        take in with its own names, and that are checked once they are added.
      </p>

      {skills.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center" data-testid="feature-empty">
          <Blocks className="mx-auto h-8 w-8 text-muted-foreground" aria-hidden />
          <h2 className="mt-3 text-lg font-medium">Build a feature once, add it anywhere</h2>
          <p className="mx-auto mt-1 max-w-lg text-sm text-muted-foreground">
            Take a feature an app already has — an approval chain, a booking calendar, a paywall — and keep it here. Another app
            adds it with its own record types and roles.
          </p>
          <div className="mt-6 flex justify-center">{actions}</div>
        </div>
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-3">
            <div className="relative w-full max-w-sm">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search feature skills" aria-label="Search feature skills" className="pl-9" />
            </div>
            <span className="text-sm text-muted-foreground" data-testid="feature-count">{shown.length} of {skills.length}</span>
            <span className="ml-auto">{actions}</span>
          </div>
          <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {shown.map((s) => (
              <li key={s.slug}>
                <button type="button" onClick={() => choose(s)} data-testid={`feature-${s.slug}`}
                  className="h-full w-full rounded-xl border p-4 text-left transition-colors hover:bg-muted/40">
                  <div className="flex items-start justify-between gap-2">
                    <span className="font-medium">{s.name}</span>
                    <span className="rounded-full border px-2 py-0.5 text-xs text-muted-foreground">{s.version}</span>
                  </div>
                  <p className="mt-1 line-clamp-2 text-sm text-muted-foreground">{s.description}</p>
                  <p className="mt-3 text-xs text-muted-foreground">{holdsSummary(s.holds)}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {s.parameters.length} parameter{s.parameters.length === 1 ? "" : "s"}
                    {s.apps_using ? ` · in ${s.apps_using} app${s.apps_using === 1 ? "" : "s"}` : ""}
                    {s.versions.length > 1 ? ` · ${s.versions.length} versions` : ""}
                  </p>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}

      <Dialog open={!!open} onOpenChange={(o) => { if (!o) { setOpen(null); setVersion(""); } }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl" data-testid="feature-sheet">
          {open && (
            <>
              <DialogHeader>
                <DialogTitle className="flex items-center gap-2">{open.name}</DialogTitle>
                <DialogDescription>{open.description}</DialogDescription>
              </DialogHeader>
              <div className="space-y-5 text-sm">
                <div className="flex flex-wrap items-center gap-3">
                  <label className="flex items-center gap-2">
                    <span className="text-muted-foreground">Version</span>
                    <select value={shownVersion} onChange={(e) => setVersion(e.target.value)} aria-label="Version"
                      className="h-8 rounded-md border bg-transparent px-2 text-sm" data-testid="feature-version">
                      {open.versions.map((v) => <option key={v.version} value={v.version}>{v.version}{v.version === open.version ? " (newest)" : ""}</option>)}
                    </select>
                  </label>
                  <span className="text-muted-foreground">by {open.author || "your team"} · {open.category_name}</span>
                  {open.applies_to.length > 0 && <span className="text-muted-foreground">· guidance read by: {open.applies_to.join("; ")}</span>}
                </div>
                {detail.isLoading && <p className="text-muted-foreground">Loading…</p>}
                {detail.data && (
                  <>
                    {detail.data.notes && <p className="rounded-md bg-muted/40 p-2"><span className="text-muted-foreground">What changed:</span> {detail.data.notes}</p>}
                    <section>
                      <h3 className="mb-2 font-medium">Parameters</h3>
                      {detail.data.parameters.length === 0 ? <p className="text-muted-foreground">None</p> : (
                        <table className="w-full text-left text-sm" data-testid="feature-params">
                          <thead className="text-xs text-muted-foreground"><tr><th className="py-1">Name</th><th>Asks for</th><th>Kind</th><th>Default</th></tr></thead>
                          <tbody>
                            {detail.data.parameters.map((p) => (
                              <tr key={p.name} className="border-t">
                                <td className="py-1.5 font-mono text-xs">{`{{${p.name}}}`}</td>
                                <td>{p.label}{p.required === false ? " (optional)" : ""}</td>
                                <td>{KIND_LABEL[p.kind] ?? p.kind}{p.kind === "choice" && p.options?.length ? `: ${p.options.join(", ")}` : ""}</td>
                                <td>{p.default === null || p.default === undefined || p.default === "" ? "—" : String(p.default)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </section>
                    <section>
                      <h3 className="mb-2 font-medium">Guidance</h3>
                      <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-md border p-3 text-xs">{detail.data.guidance || "None written."}</pre>
                    </section>
                    {detail.data.proofs.length > 0 && (
                      <section>
                        <h3 className="mb-2 font-medium">Proofs</h3>
                        <ul className="list-disc space-y-1 pl-5">{detail.data.proofs.map((p, i) => <li key={i}>{p.says}</li>)}</ul>
                      </section>
                    )}
                    <section>
                      <h3 className="mb-2 font-medium">Fragment</h3>
                      <pre className="max-h-72 overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs" data-testid="feature-fragment">
                        {JSON.stringify(detail.data.fragment, null, 2)}
                      </pre>
                    </section>
                  </>
                )}
              </div>
              <DialogFooter>
                {open.can_edit && (
                  <Button variant="outline" onClick={() => setRemoving(open)} data-testid="feature-remove"><Trash2 className="mr-1 h-4 w-4" />Remove</Button>
                )}
                {open.can_edit && detail.data && (
                  <Button variant="outline" onClick={() => { setEditor({ slug: open.slug, draft: detail.data! }); setOpen(null); }} data-testid="feature-edit">
                    <Pencil className="mr-1 h-4 w-4" />New version
                  </Button>
                )}
                <Button onClick={() => { setAdding(open); setOpen(null); }} data-testid="feature-add"><PackagePlus className="mr-1 h-4 w-4" />Add to an app</Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {editor && (
        <FeatureSkillEditor orgId={orgId} start={editor} categories={categories} open
          onOpenChange={(o) => { if (!o) setEditor(null); }} onSaved={saved} />
      )}
      <ExtractFeatureSkill orgId={orgId} open={extracting} onOpenChange={setExtracting}
        onDraft={(d) => { setExtracting(false); setEditor({ draft: d }); }} />
      {adding && <AddFeatureSkill orgId={orgId} skill={adding} open onOpenChange={(o) => { if (!o) setAdding(null); }} />}

      <Dialog open={!!removing} onOpenChange={(o) => { if (!o && !remove.isPending) setRemoving(null); }}>
        <DialogContent data-testid="feature-remove-dialog">
          <DialogHeader>
            <DialogTitle>Remove {removing?.name} from the library?</DialogTitle>
            <DialogDescription>
              Every version goes, and no app can add it again. Apps that already took it in keep what it added. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRemoving(null)} disabled={remove.isPending}>Keep it</Button>
            <Button variant="destructive" disabled={remove.isPending} onClick={() => removing && remove.mutate(removing)} data-testid="feature-remove-confirm">
              {remove.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Remove
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

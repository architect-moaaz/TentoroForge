"use client";

/**
 * Write or change a custom skill. A skill is guidance Smith and the builders follow, written by someone in
 * the organisation and visible to everyone in it (and no one else).
 *
 * The form is four questions: what is it called, when should it be used, what should be followed, and what
 * kind of work is it about. While the person writes, the page asks the server (nothing is saved) what the
 * draft would be filed under and which parts of the build would follow it, and shows that in words: so
 * nobody has to know what an "agent" is, and nobody is surprised afterwards.
 *
 *   POST /api/orgs/{id}/skills                        create
 *   PUT  /api/orgs/{id}/skills/org/{slug}             change (its address stays)
 *   POST /api/orgs/{id}/skills/preview                what the draft would be filed under
 *   GET  /api/orgs/{id}/skills/stages                 the parts of the build a skill can be pointed at
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Info, Loader2, Wand2 } from "lucide-react";
import { api } from "@/lib/api";
import {
  LIMITS, SKILL_TEMPLATE, draftProblems, emptyDraft, errorText,
  type Skill, type SkillCategory, type SkillDraft, type SkillPreview, type SkillStage,
} from "@/lib/skills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Field = "name" | "description" | "body" | "category";

export function SkillEditor({
  orgId, skill, categories, open, onOpenChange, onSaved,
}: {
  orgId: string;
  /** The skill being changed; null to write a new one. */
  skill: Skill | null;
  categories: SkillCategory[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSaved: (saved: Skill, created: boolean) => void;
}) {
  const editing = !!skill;
  const qc = useQueryClient();
  const detail = useQuery<Skill>({
    queryKey: ["skill-detail", orgId, skill?.ref],
    queryFn: () => api.get<Skill>(`/api/orgs/${orgId}/skills/${skill!.source}/${skill!.slug}`),
    enabled: open && editing,
    staleTime: 0,
  });
  const stagesQ = useQuery<SkillStage[]>({
    queryKey: ["skill-stages", orgId],
    queryFn: () => api.get<SkillStage[]>(`/api/orgs/${orgId}/skills/stages`),
    enabled: open,
    staleTime: Infinity,
  });
  // The full category list: the same thirteen for everyone, whether or not a skill uses them yet.
  const allCategories = CATEGORY_LABELS(categories);

  const [draft, setDraft] = useState<SkillDraft>(emptyDraft());
  const [initial, setInitial] = useState<SkillDraft>(emptyDraft());
  const [ready, setReady] = useState(!editing);
  const [touched, setTouched] = useState<Partial<Record<Field, boolean>>>({});
  const [categoryChosen, setCategoryChosen] = useState(false);
  const [error, setError] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const firstField = useRef<HTMLInputElement>(null);

  // Start from a clean form every time the sheet opens (new) or the skill's text arrives (change).
  useEffect(() => {
    if (!open) return;
    setError(""); setTouched({}); setConfirmDiscard(false); setPreview(null);
    if (!editing) {
      const d = emptyDraft();
      setDraft(d); setInitial(d); setReady(true); setCategoryChosen(false);
    } else {
      setReady(false);
    }
  }, [open, editing, skill?.ref]);
  useEffect(() => {
    if (!open || !editing || !detail.data || ready) return;
    const d: SkillDraft = {
      name: detail.data.name, description: detail.data.description, body: detail.data.body ?? "",
      category: detail.data.category, agents: detail.data.agents_chosen ? (detail.data.agents ?? []) : null,
    };
    setDraft(d); setInitial(d); setReady(true); setCategoryChosen(true);
  }, [open, editing, detail.data, ready]);

  const problems = draftProblems(draft);
  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(initial), [draft, initial]);
  const valid = Object.keys(problems).length === 0;
  const set = <K extends keyof SkillDraft>(k: K, v: SkillDraft[K]) => setDraft((d) => ({ ...d, [k]: v }));

  // What the draft would be filed under, asked of the server a moment after the writing pauses. A late
  // answer to an earlier draft is dropped.
  const seq = useRef(0);
  useEffect(() => {
    if (!open || !ready) return;
    const mine = ++seq.current;
    setPreviewing(true);
    const t = setTimeout(async () => {
      try {
        const body: Record<string, unknown> = { name: draft.name, description: draft.description, body: draft.body };
        if (draft.category) body.category = draft.category;
        if (draft.agents !== null) body.agents = draft.agents;
        if (skill?.source === "org") body.slug = skill.slug;   // renaming a skill never makes it its own duplicate
        const p = await api.post<SkillPreview>(`/api/orgs/${orgId}/skills/preview`, body);
        if (mine !== seq.current) return;
        setPreview(p);
        // Until the person picks a kind of work themselves, follow the suggestion.
        if (!categoryChosen && p.suggested && p.category) setDraft((d) => (d.category === p.category ? d : { ...d, category: p.category! }));
      } catch {
        if (mine === seq.current) setPreview(null);
      } finally {
        if (mine === seq.current) setPreviewing(false);
      }
    }, 350);
    return () => clearTimeout(t);
  }, [open, ready, orgId, draft.name, draft.description, draft.body, draft.category, draft.agents, categoryChosen, skill?.source, skill?.slug]);

  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: draft.name, description: draft.description, body: draft.body, category: draft.category,
        agents: draft.agents,
      };
      return editing
        ? api.put<Skill>(`/api/orgs/${orgId}/skills/org/${skill!.slug}`, body)
        : api.post<Skill>(`/api/orgs/${orgId}/skills`, body);
    },
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["skills", orgId] });
      qc.invalidateQueries({ queryKey: ["project-skills"] });
      qc.removeQueries({ queryKey: ["skill-detail", orgId] });
      onSaved(saved, !editing);
    },
    onError: (err) => setError(errorText(err, "That skill could not be saved. Try again.")),
  });

  const submit = () => {
    setError("");
    if (!valid) { setTouched({ name: true, description: true, body: true, category: true }); return; }
    if (!save.isPending) save.mutate();
  };
  const close = (next: boolean) => {
    if (next) return onOpenChange(true);
    if (dirty && !save.isPending) { setConfirmDiscard(true); return; }
    onOpenChange(false);
  };
  const show = (f: Field) => (touched[f] ? problems[f] : undefined);
  const blur = (f: Field) => () => setTouched((t) => ({ ...t, [f]: true }));
  const manual = draft.agents !== null;
  const stages = stagesQ.data ?? [];

  return (
    <>
      <Sheet open={open} onOpenChange={close}>
        <SheetContent side="right" className="flex w-full flex-col gap-0 sm:max-w-2xl" data-testid="skill-editor"
          onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); submit(); } }}
          onOpenAutoFocus={(e) => { e.preventDefault(); firstField.current?.focus(); }}>
          <SheetHeader className="border-b pb-4">
            <SheetTitle>{editing ? "Edit skill" : "Create a skill"}</SheetTitle>
            <SheetDescription>
              {editing
                ? "Apps that use this skill follow the new text the next time they are opened."
                : "Teach Smith and the builders how your team does something. Everyone in your organisation can see and use it; no one outside can."}
            </SheetDescription>
          </SheetHeader>

          {!ready ? (
            <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground" data-testid="editor-loading">
              {detail.isError
                ? <span role="alert" className="text-red-600">This skill could not be loaded. Close this and try again.</span>
                : <><Loader2 className="mr-2 h-4 w-4 animate-spin" />Loading…</>}
            </div>
          ) : (
            <form className="min-h-0 flex-1 space-y-5 overflow-y-auto px-4 py-5" onSubmit={(e) => { e.preventDefault(); submit(); }} noValidate>
              <div className="space-y-1.5">
                <Label htmlFor="skill-name">Name</Label>
                <Input id="skill-name" ref={firstField} value={draft.name} maxLength={LIMITS.name.max + 20}
                  onChange={(e) => set("name", e.target.value)} onBlur={blur("name")}
                  placeholder="e.g. Our brand voice" aria-invalid={!!show("name")} aria-describedby="skill-name-help" />
                <FieldNote id="skill-name-help" error={show("name")}>
                  A short name people will recognise. It is also how you ask Smith for it: “use the brand voice skill”.
                </FieldNote>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="skill-description">When should it be used?</Label>
                <Textarea id="skill-description" rows={2} value={draft.description}
                  onChange={(e) => set("description", e.target.value)} onBlur={blur("description")}
                  placeholder="e.g. Whenever a page, email or button needs words written for our customers."
                  aria-invalid={!!show("description")} aria-describedby="skill-description-help" />
                <FieldNote id="skill-description-help" error={show("description")}
                  count={`${draft.description.length}/${LIMITS.description.max}`}>
                  One or two sentences. Smith reads this to decide whether the skill applies.
                </FieldNote>
              </div>

                            {(preview?.similar ?? []).length > 0 && (
                <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" data-testid="similar-note">
                  This covers the same ground as {(preview?.similar ?? []).map((c) => `“${c.name}”`).join(", ")}. You can still save it, but one app
                  can follow only one of two skills like this, so you would choose between them when using it.
                </p>
              )}

              <div className="space-y-1.5">
                <div className="flex items-end justify-between gap-2">
                  <Label htmlFor="skill-body">What should be followed?</Label>
                  {!draft.body.trim() && (
                    <Button type="button" size="sm" variant="ghost" onClick={() => set("body", SKILL_TEMPLATE)} data-testid="insert-template">
                      <Wand2 className="mr-1 h-3.5 w-3.5" />Start from a template
                    </Button>
                  )}
                </div>
                <Textarea id="skill-body" rows={12} value={draft.body} className="font-mono text-[13px] leading-relaxed"
                  onChange={(e) => set("body", e.target.value)} onBlur={blur("body")}
                  placeholder={"Write the rules, steps or examples to follow.\n\n- Write headlines in sentence case\n- Never use exclamation marks"}
                  aria-invalid={!!show("body")} aria-describedby="skill-body-help" />
                <FieldNote id="skill-body-help" error={show("body")}
                  count={`${draft.body.length.toLocaleString()}/${LIMITS.body.max.toLocaleString()}`}>
                  Be specific: say what to do and what to avoid, and give an example. Markdown works.
                </FieldNote>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="skill-category">What kind of work is it about?</Label>
                <select id="skill-category" value={draft.category} data-testid="skill-category"
                  onChange={(e) => { setCategoryChosen(true); set("category", e.target.value); }} onBlur={blur("category")}
                  aria-invalid={!!show("category")} aria-describedby="skill-category-help"
                  className="h-9 w-full rounded-md border bg-transparent px-3 text-sm">
                  <option value="">Choose…</option>
                  {allCategories.map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
                </select>
                <FieldNote id="skill-category-help" error={show("category")}>
                  {!categoryChosen && preview?.suggested && preview.category
                    ? <>Suggested from what you wrote — change it if it is wrong.</>
                    : <>This decides which parts of the build follow the skill.</>}
                </FieldNote>
              </div>

              <section className="rounded-lg border bg-slate-50 p-4 dark:bg-slate-900/60" aria-label="Who follows it" data-testid="who-follows">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="flex items-center gap-1.5 text-sm font-medium">
                    <Info className="h-4 w-4 text-muted-foreground" />Who will follow it
                    {previewing && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" aria-label="Checking" />}
                  </h3>
                  <Button type="button" size="sm" variant="ghost" data-testid="toggle-manual"
                    onClick={() => set("agents", manual ? null : (preview?.agents ?? []))}>
                    {manual ? "Back to automatic" : "Choose myself"}
                  </Button>
                </div>
                {!manual ? (
                  <div className="mt-2 text-sm" data-testid="who-follows-auto">
                    {!draft.category ? (
                      <p className="text-muted-foreground">Choose what kind of work it is about to see which parts of the build will follow it.</p>
                    ) : preview && preview.agents.length > 0 ? (
                      <>
                        <p className="text-muted-foreground">These parts of the build will follow it when an app uses it:</p>
                        <ul className="mt-2 flex flex-wrap gap-2">
                          {preview.applies_to.map((a) => (
                            <li key={a} className="rounded-full border bg-white px-2.5 py-0.5 text-xs dark:bg-slate-800">{a}</li>
                          ))}
                        </ul>
                        <p className="mt-2 text-xs text-muted-foreground">Smith also follows it whenever you ask for changes in chat.</p>
                      </>
                    ) : (
                      <p className="text-muted-foreground" data-testid="smith-only">
                        Only Smith follows it: it guides the changes you ask for in chat, but is not used when an app is first built.
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="mt-2" data-testid="who-follows-manual">
                    <p className="text-sm text-muted-foreground">Tick the parts of the build that should follow it. Leave all unticked for Smith only.</p>
                    {stagesQ.isLoading ? (
                      <p className="mt-2 text-xs text-muted-foreground">Loading…</p>
                    ) : (
                      <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
                        {stages.map((s) => {
                          const on = (draft.agents ?? []).includes(s.key);
                          return (
                            <li key={s.key}>
                              <label className="flex cursor-pointer items-start gap-2 rounded-md border bg-white p-2 text-xs dark:bg-slate-800">
                                <input type="checkbox" checked={on} className="mt-0.5"
                                  onChange={() => set("agents", on ? (draft.agents ?? []).filter((k) => k !== s.key) : [...(draft.agents ?? []), s.key])} />
                                <span>{s.label}</span>
                              </label>
                            </li>
                          );
                        })}
                      </ul>
                    )}
                  </div>
                )}
              </section>

              {error && <p role="alert" className="rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-700 dark:border-red-800 dark:bg-red-950 dark:text-red-200" data-testid="editor-error">{error}</p>}
            </form>
          )}

          <SheetFooter className="flex-row items-center justify-between gap-2 border-t pt-4 sm:justify-between">
            <span className="hidden text-xs text-muted-foreground sm:inline">
              {dirty ? "Unsaved changes" : editing ? "No changes" : ""}
            </span>
            <div className="flex w-full items-center justify-end gap-2 sm:w-auto">
              <Button type="button" variant="outline" onClick={() => close(false)}>Cancel</Button>
              <Button type="button" onClick={submit} disabled={!ready || save.isPending || (editing && !dirty)} data-testid="save-skill">
                {save.isPending ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <CheckCircle2 className="mr-1 h-4 w-4" />}
                {editing ? "Save changes" : "Create skill"}
              </Button>
            </div>
          </SheetFooter>
        </SheetContent>
      </Sheet>

      <Dialog open={confirmDiscard} onOpenChange={setConfirmDiscard}>
        <DialogContent data-testid="discard-dialog">
          <DialogHeader>
            <DialogTitle>Discard your changes?</DialogTitle>
            <DialogDescription>What you have written has not been saved.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmDiscard(false)}>Keep editing</Button>
            <Button variant="destructive" data-testid="discard-confirm"
              onClick={() => { setConfirmDiscard(false); onOpenChange(false); }}>Discard</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

function FieldNote({ id, error, count, children }: { id: string; error?: string; count?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 text-xs">
      {error
        ? <p id={id} role="alert" className="text-red-600">{error}</p>
        : <p id={id} className="text-muted-foreground">{children}</p>}
      {count && <span className="shrink-0 tabular-nums text-muted-foreground">{count}</span>}
    </div>
  );
}

/** Every kind of work a skill can be filed under, in the order the catalogue shows them. */
const ALL_CATEGORIES: SkillCategory[] = [
  { key: "design", name: "Design & UI", count: 0 }, { key: "frontend", name: "Frontend", count: 0 },
  { key: "content", name: "Content & copy", count: 0 }, { key: "marketing", name: "Marketing & growth", count: 0 },
  { key: "seo", name: "SEO", count: 0 }, { key: "data", name: "Data & analytics", count: 0 },
  { key: "product", name: "Product & strategy", count: 0 }, { key: "security", name: "Security", count: 0 },
  { key: "quality", name: "Quality & testing", count: 0 }, { key: "integrations", name: "Integrations & APIs", count: 0 },
  { key: "engineering", name: "Engineering practice", count: 0 }, { key: "documents", name: "Documents & files", count: 0 },
  { key: "research", name: "Research & learning", count: 0 },
];

function CATEGORY_LABELS(fromServer: SkillCategory[]): SkillCategory[] {
  const names = new Map(fromServer.map((c) => [c.key, c.name]));
  return ALL_CATEGORIES.map((c) => ({ ...c, name: names.get(c.key) ?? c.name }));
}

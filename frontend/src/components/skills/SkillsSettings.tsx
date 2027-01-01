"use client";

/**
 * /org/[orgId]/settings/skills — written guidance (a SKILL.md) that Smith and the builders follow when they
 * make or change an app. Two kinds, one tab each:
 *
 *   Built-in   the platform's library: read any of them; an admin switches one on for every app.
 *   Custom     the organisation's own: any member writes one, everyone in the organisation sees and uses it,
 *              nobody outside does. Its writer and the admins can change or remove it. Admins can also bring
 *              one in from GitHub.
 *   Features   the organisation's library of whole features (`FeatureSkills`): built once, added to any app.
 *
 *   GET    /api/orgs/{id}/skills                       → SkillCatalogue
 *   POST   /api/orgs/{id}/skills                       { name, description, body, category, agents }
 *   PUT    /api/orgs/{id}/skills/org/{slug}            the same
 *   DELETE /api/orgs/{id}/skills/org/{slug}
 *   PUT    /api/orgs/{id}/skills/{source}/{slug}/use   { on }
 *   POST   /api/orgs/{id}/skills/import                { url }
 *
 * The tab is in the address (`?tab=custom`, `?tab=features`) so it can be linked to.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Github, Loader2, Pencil, Search, Sparkles, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import {
  errorText, filterSkills, isCustom, sortSkills, type Skill, type SkillCatalogue, type SkillSort,
} from "@/lib/skills";
import { SkillSheet } from "@/components/skills/SkillSheet";
import { ApplyToApps } from "@/components/skills/ApplyToApps";
import { SkillEditor } from "@/components/skills/SkillEditor";
import { CustomSkills } from "@/components/skills/CustomSkills";
import { Chip, SkillCard } from "@/components/skills/SkillCards";
import { ReplaceDialog } from "@/components/skills/ReplaceDialog";
import { FeatureSkills } from "@/components/skills/FeatureSkills";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

type Tab = "builtin" | "custom" | "features";
const TABS: Tab[] = ["builtin", "custom", "features"];

function tabFromAddress(): Tab {
  try {
    const t = new URLSearchParams(window.location.search).get("tab");
    return t === "custom" || t === "features" ? t : "builtin";
  } catch {
    return "builtin";
  }
}

export function SkillsSettings({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const key = ["skills", orgId] as const;
  const [tab, setTab] = useState<Tab>("builtin");
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [sort, setSort] = useState<SkillSort>("top");
  const [open, setOpen] = useState<Skill | null>(null);
  const [importing, setImporting] = useState(false);
  const [applying, setApplying] = useState<Skill | null>(null);
  const [editor, setEditor] = useState<{ skill: Skill | null } | null>(null);
  const [removing, setRemoving] = useState<Skill | null>(null);
  const [overlap, setOverlap] = useState<Skill | null>(null);
  const [freshRef, setFreshRef] = useState("");
  const [url, setUrl] = useState("");
  const [importCategory, setImportCategory] = useState("");
  const [importError, setImportError] = useState("");
  const tabs = useRef<Record<Tab, HTMLButtonElement | null>>({ builtin: null, custom: null, features: null });

  // The tab lives in the address. Read it once the page is in the browser (so server and browser agree on
  // the first render), and follow the back button.
  useEffect(() => {
    setTab(tabFromAddress());
    const onPop = () => setTab(tabFromAddress());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  const choose = (next: Tab) => {
    setTab(next);
    try {
      const u = new URL(window.location.href);
      if (next === "builtin") u.searchParams.delete("tab"); else u.searchParams.set("tab", next);
      window.history.replaceState(window.history.state, "", u.toString());
    } catch { /* an address that cannot be rewritten still leaves the tab working */ }
  };

  const { data, isLoading, isError } = useQuery<SkillCatalogue>({
    queryKey: key,
    queryFn: () => api.get<SkillCatalogue>(`/api/orgs/${orgId}/skills`),
  });
  const all = data?.skills ?? [];
  const builtIn = useMemo(() => all.filter((s) => !isCustom(s)), [all]);
  const custom = useMemo(() => all.filter(isCustom), [all]);
  const canManage = !!data?.can_manage;
  const canCreate = data?.can_create !== false;
  const max = data?.max_in_use ?? 12;
  const builtInCategories = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of builtIn) counts.set(s.category, (counts.get(s.category) ?? 0) + 1);
    return (data?.categories ?? []).filter((c) => counts.has(c.key)).map((c) => ({ ...c, count: counts.get(c.key) ?? 0 }));
  }, [data?.categories, builtIn]);
  const shown = useMemo(() => sortSkills(filterSkills(builtIn, query, category), sort), [builtIn, query, category, sort]);
  const onCount = all.filter((s) => s.on_for_org).length;

  const refresh = () => {
    qc.invalidateQueries({ queryKey: key });
    qc.invalidateQueries({ queryKey: ["project-skills"] });
    qc.removeQueries({ queryKey: ["skill-detail", orgId] });
  };

  const toggle = useMutation({
    mutationFn: (v: { skill: Skill; on: boolean; replace?: string[] }) =>
      api.put(`/api/orgs/${orgId}/skills/${v.skill.source}/${v.skill.slug}/use`, { on: v.on, ...(v.replace?.length ? { replace: v.replace } : {}) }),
    onSuccess: (_r, v) => {
      setOverlap(null);
      toast.success(v.on ? `${v.skill.name} is on for every app.` : `${v.skill.name} is off for all apps.`);
      // The open sheet follows the server, not the click.
      setOpen((o) => (o && o.ref === v.skill.ref ? { ...o, on_for_org: v.on } : o));
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["project-skills"] });
    },
    onError: (err) => toast.error(errorText(err, "That did not change.")),
  });

  const remove = useMutation({
    mutationFn: (s: Skill) => api.delete(`/api/orgs/${orgId}/skills/org/${s.slug}`),
    onSuccess: (_r, s) => { toast.success(`${s.name} was removed.`); setRemoving(null); setOpen(null); refresh(); },
    onError: (err) => { toast.error(errorText(err, "Could not remove it.")); setRemoving(null); },
  });

  const add = useMutation({
    mutationFn: (u: string) =>
      api.post<Skill>(`/api/orgs/${orgId}/skills/import`, importCategory ? { url: u, category: importCategory } : { url: u }),
    onSuccess: (s) => {
      toast.success(`${s.name} added.`);
      setImporting(false); setUrl(""); setImportCategory(""); setImportError("");
      setFreshRef(s.ref); choose("custom");
      qc.invalidateQueries({ queryKey: key });
      qc.removeQueries({ queryKey: ["skill-detail", orgId] });
    },
    onError: (err) => setImportError(errorText(err, "That skill could not be added.")),
  });

  useEffect(() => {
    if (!freshRef) return;
    const t = setTimeout(() => setFreshRef(""), 4000);
    return () => clearTimeout(t);
  }, [freshRef]);

  // Switching one on for every app: if it overlaps one already on for every app, the admin chooses first.
  const flip = (skill: Skill, on: boolean) => {
    if (on && (skill.clashes ?? []).length > 0) setOverlap(skill);
    else toggle.mutate({ skill, on });
  };

  const saved = (s: Skill, created: boolean) => {
    setEditor(null);
    setFreshRef(s.ref);
    choose("custom");
    if (created) {
      toast.success(`${s.name} is ready for everyone in your organisation.`, {
        action: { label: "Use in apps…", onClick: () => setApplying(s) },
      });
    } else {
      toast.success(`${s.name} was saved. Apps that use it follow the new text the next time they are opened.`);
    }
  };

  const onKeyTabs = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight" && e.key !== "Home" && e.key !== "End") return;
    e.preventDefault();
    const at = TABS.indexOf(tab);
    const next: Tab = e.key === "Home" ? TABS[0] : e.key === "End" ? TABS[TABS.length - 1]
      : TABS[(at + (e.key === "ArrowLeft" ? TABS.length - 1 : 1)) % TABS.length];
    choose(next);
    tabs.current[next]?.focus();
  };

  return (
    <div className="p-8">
      <div className="mb-6 max-w-2xl">
        <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight"><Sparkles className="h-6 w-6" /> Skills</h1>
        <p className="mt-2 text-[15px] leading-relaxed text-muted-foreground">
          Written guidance Smith and the builders follow when they make or change an app — design craft, copywriting, SEO,
          security, testing and more. Use the ones we built in, or write your own for how your team works.
        </p>
      </div>

      <div role="tablist" aria-label="Skill kinds" onKeyDown={onKeyTabs} className="mb-6 inline-flex rounded-lg bg-muted p-1" data-testid="skill-tabs">
        {([["builtin", "Built-in", builtIn.length], ["custom", "Custom", custom.length], ["features", "Feature skills", null]] as const).map(([id, label, n]) => (
          <button key={id} type="button" role="tab" id={`skills-tab-${id}`} aria-selected={tab === id} aria-controls={`skills-panel-${id}`}
            tabIndex={tab === id ? 0 : -1} ref={(el) => { tabs.current[id] = el; }} onClick={() => choose(id)} data-testid={`tab-${id}`}
            className={`rounded-md px-4 py-1.5 text-sm font-medium transition-colors ${tab === id ? "bg-white shadow-sm dark:bg-slate-900" : "text-muted-foreground hover:text-foreground"}`}>
            {label}{data && n !== null ? <span className="ml-1.5 text-xs opacity-60">{n}</span> : null}
          </button>
        ))}
      </div>

      {tab === "features" ? (
        <div role="tabpanel" id="skills-panel-features" aria-labelledby="skills-tab-features" data-testid="panel-features">
          <FeatureSkills orgId={orgId} />
        </div>
      ) : isLoading ? (
        <p className="text-muted-foreground">Loading…</p>
      ) : isError ? (
        <p className="text-sm text-red-600">Skills could not be loaded. Try refreshing the page.</p>
      ) : tab === "custom" ? (
        <div role="tabpanel" id="skills-panel-custom" aria-labelledby="skills-tab-custom" data-testid="panel-custom">
          <p className="mb-4 max-w-2xl text-sm text-muted-foreground">
            Skills your team wrote. Everyone in your organisation can see and use them; no one outside can.
          </p>
          <CustomSkills skills={custom} canManage={canManage} canCreate={canCreate} toggling={toggle.isPending} freshRef={freshRef}
            onOpen={setOpen} onToggle={flip} onEdit={(s) => setEditor({ skill: s })}
            onCreate={() => setEditor({ skill: null })} onImport={() => { setImportError(""); setImporting(true); }} />
        </div>
      ) : (
        <div role="tabpanel" id="skills-panel-builtin" aria-labelledby="skills-tab-builtin" data-testid="panel-builtin">
          <div className="mb-4 flex flex-wrap items-center gap-3">
            <div className="relative w-full max-w-sm">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search skills" aria-label="Search skills" className="pl-9" />
            </div>
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              Sort
              <select value={sort} onChange={(e) => setSort(e.target.value as SkillSort)} aria-label="Sort skills"
                className="h-9 rounded-md border bg-transparent px-2 text-sm text-foreground">
                <option value="top">Top rated (GitHub stars)</option>
                <option value="az">A to Z</option>
              </select>
            </label>
            {builtIn.length > 0 && (
              <span className="text-sm text-muted-foreground" data-testid="skills-count">
                {shown.length} of {builtIn.length} skills{onCount > 0 ? ` · ${onCount} on for every app (up to ${max} at once)` : ""}
              </span>
            )}
          </div>

          {builtInCategories.length > 0 && (
            <div className="mb-6 flex flex-wrap gap-2" role="group" aria-label="Categories">
              <Chip active={category === ""} onClick={() => setCategory("")}>All</Chip>
              {builtInCategories.map((c) => (
                <Chip key={c.key} active={category === c.key} onClick={() => setCategory(category === c.key ? "" : c.key)}>
                  {c.name} <span className="opacity-60">{c.count}</span>
                </Chip>
              ))}
            </div>
          )}

          {shown.length === 0 ? (
            <div className="rounded-xl border border-dashed p-10 text-center" data-testid="skills-empty">
              <p className="text-sm font-medium">{builtIn.length === 0 ? "No built-in skills" : "No skill matches that"}</p>
              <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
                {builtIn.length === 0 ? "Write your own in the Custom tab." : "Try another word, or clear the category."}
              </p>
            </div>
          ) : (
            <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {shown.map((s) => (
                <SkillCard key={s.ref} skill={s} canManage={canManage} toggling={toggle.isPending} onOpen={setOpen}
                  onToggle={flip} />
              ))}
            </ul>
          )}
        </div>
      )}

      <SkillSheet orgId={orgId} skill={open} open={!!open} onOpenChange={(o) => { if (!o) setOpen(null); }}
        actions={open ? (
          <>
            <Button variant={canManage ? "outline" : "default"} onClick={() => { setApplying(open); setOpen(null); }} data-testid="use-in-apps">
              <Sparkles className="mr-1 h-4 w-4" />Use in apps…
            </Button>
            {open.source === "org" && open.can_edit && open.origin === "created" && (
              <Button variant="outline" onClick={() => { setEditor({ skill: open }); setOpen(null); }} data-testid="edit-in-sheet">
                <Pencil className="mr-1 h-4 w-4" />Edit
              </Button>
            )}
            {open.source === "org" && open.can_edit && (
              <Button variant="outline" onClick={() => { setRemoving(open); }} disabled={remove.isPending} data-testid="remove-skill">
                <Trash2 className="mr-1 h-4 w-4" />Remove
              </Button>
            )}
            {canManage && <Button variant={open.on_for_org ? "outline" : "default"} disabled={toggle.isPending}
              onClick={() => flip(open, !open.on_for_org)}>
              {open.on_for_org ? "Turn off for all apps" : "Use in all apps"}
            </Button>}
          </>
        ) : undefined} />

      {applying && <ApplyToApps orgId={orgId} skill={applying} open onOpenChange={(o) => { if (!o) setApplying(null); }} />}

      {editor && (
        <SkillEditor orgId={orgId} skill={editor.skill} categories={data?.categories ?? []} open
          onOpenChange={(o) => { if (!o) setEditor(null); }} onSaved={saved} />
      )}

      {overlap && (
        <ReplaceDialog skillName={overlap.name} clashes={overlap.clashes ?? []} where="every app" busy={toggle.isPending}
          onCancel={() => setOverlap(null)}
          onConfirm={() => toggle.mutate({ skill: overlap, on: true, replace: (overlap.clashes ?? []).map((c) => c.ref) })} />
      )}

      <Dialog open={!!removing} onOpenChange={(o) => { if (!o && !remove.isPending) setRemoving(null); }}>
        <DialogContent data-testid="remove-dialog">
          <DialogHeader>
            <DialogTitle>Remove {removing?.name}?</DialogTitle>
            <DialogDescription>
              Apps that use it stop following it, and everyone in your organisation loses it. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setRemoving(null)} disabled={remove.isPending}>Keep it</Button>
            <Button variant="destructive" data-testid="remove-confirm" disabled={remove.isPending}
              onClick={() => removing && remove.mutate(removing)}>
              {remove.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Remove skill
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={importing} onOpenChange={setImporting}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Github className="h-5 w-5" />Add a skill from GitHub</DialogTitle>
            <DialogDescription>
              Paste the address of a skill’s folder (it holds a SKILL.md) or of a repository. Only public GitHub repositories work.
              The skill is checked and pinned to the version it has today.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={(e) => { e.preventDefault(); setImportError(""); add.mutate(url.trim()); }} className="space-y-3">
            <Label htmlFor="skill-url">GitHub address</Label>
            <Input id="skill-url" value={url} onChange={(e) => setUrl(e.target.value)} autoFocus
              placeholder="https://github.com/owner/repo/tree/main/skills/my-skill" />
            <Label htmlFor="skill-import-category">Used by</Label>
            <select id="skill-import-category" value={importCategory} onChange={(e) => setImportCategory(e.target.value)}
              className="h-9 w-full rounded-md border bg-transparent px-3 text-sm">
              <option value="">Choose automatically from what the skill says</option>
              {(data?.categories ?? []).map((c) => <option key={c.key} value={c.key}>{c.name}</option>)}
            </select>
            <p className="text-xs text-muted-foreground">The category decides which builders read the skill (design skills reach the page designers, security skills the security checks).</p>
            {importError && <p role="alert" className="text-sm text-red-600" data-testid="import-error">{importError}</p>}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setImporting(false)}>Cancel</Button>
              <Button type="submit" disabled={!url.trim() || add.isPending} data-testid="import-submit">
                {add.isPending && <Loader2 className="mr-1 h-4 w-4 animate-spin" />}Add skill
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

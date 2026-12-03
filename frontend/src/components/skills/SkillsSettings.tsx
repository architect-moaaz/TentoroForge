"use client";

/**
 * /org/[orgId]/settings/skills — the skills the platform offers: written
 * guidance (a SKILL.md) that Smith and the builders follow when they make or
 * change an app. Browse and read them here; an admin can switch one on for
 * every app, and bring more in from GitHub. In one app, a person picks them
 * from the workspace, or just tells Smith.
 *
 *   GET    /api/orgs/{id}/skills                       → SkillCatalogue
 *   PUT    /api/orgs/{id}/skills/{source}/{slug}/use   { on }
 *   POST   /api/orgs/{id}/skills/import                { url }
 *   DELETE /api/orgs/{id}/skills/org/{slug}
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Github, Loader2, Plus, Search, Sparkles, Star, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { compactStars, errorText, filterSkills, sortSkills, type Skill, type SkillCatalogue, type SkillSort } from "@/lib/skills";
import { SkillSheet } from "@/components/skills/SkillSheet";
import { ApplyToApps } from "@/components/skills/ApplyToApps";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

export function SkillsSettings({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const key = ["skills", orgId] as const;
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [sort, setSort] = useState<SkillSort>("top");
  const [open, setOpen] = useState<Skill | null>(null);
  const [importing, setImporting] = useState(false);
  const [applying, setApplying] = useState<Skill | null>(null);
  const [url, setUrl] = useState("");
  const [importCategory, setImportCategory] = useState("");
  const [importError, setImportError] = useState("");

  const { data, isLoading, isError } = useQuery<SkillCatalogue>({
    queryKey: key,
    queryFn: () => api.get<SkillCatalogue>(`/api/orgs/${orgId}/skills`),
  });
  const skills = data?.skills ?? [];
  const canManage = !!data?.can_manage;
  const max = data?.max_in_use ?? 12;
  const shown = useMemo(() => sortSkills(filterSkills(skills, query, category), sort), [skills, query, category, sort]);
  const onCount = skills.filter((s) => s.on_for_org).length;

  const toggle = useMutation({
    mutationFn: (v: { skill: Skill; on: boolean }) =>
      api.put(`/api/orgs/${orgId}/skills/${v.skill.source}/${v.skill.slug}/use`, { on: v.on }),
    onSuccess: (_r, v) => {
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
    onSuccess: () => { toast.success("Skill removed."); setOpen(null); qc.invalidateQueries({ queryKey: key }); qc.invalidateQueries({ queryKey: ["project-skills"] }); qc.removeQueries({ queryKey: ["skill-detail", orgId] }); },
    onError: (err) => toast.error(errorText(err, "Could not remove it.")),
  });

  const add = useMutation({
    mutationFn: (u: string) =>
      api.post<Skill>(`/api/orgs/${orgId}/skills/import`, importCategory ? { url: u, category: importCategory } : { url: u }),
    onSuccess: (s) => {
      toast.success(`${s.name} added.`);
      setImporting(false); setUrl(""); setImportCategory(""); setImportError("");
      qc.invalidateQueries({ queryKey: key });
      qc.removeQueries({ queryKey: ["skill-detail", orgId] });
    },
    onError: (err) => setImportError(errorText(err, "That skill could not be added.")),
  });

  return (
    <div className="p-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight"><Sparkles className="h-6 w-6" /> Skills</h1>
          <p className="mt-2 text-[15px] leading-relaxed text-muted-foreground">
            Written guidance Smith and the builders follow when they make or change an app — design craft, copywriting, SEO,
            security, testing and more. Read any of them here. Switch one on for a single app from its workspace, or just ask
            Smith: “use the SEO audit skill”.
          </p>
        </div>
        {canManage && (
          <Button onClick={() => { setImportError(""); setImporting(true); }} data-testid="add-skill-button">
            <Plus className="mr-1 h-4 w-4" />Add from GitHub
          </Button>
        )}
      </div>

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
        {skills.length > 0 && (
          <span className="text-sm text-muted-foreground" data-testid="skills-count">
            {shown.length} of {skills.length} skills{onCount > 0 ? ` · ${onCount} on for every app (up to ${max} at once)` : ""}
          </span>
        )}
      </div>

      {data && data.categories.length > 0 && (
        <div className="mb-6 flex flex-wrap gap-2" role="group" aria-label="Categories">
          <Chip active={category === ""} onClick={() => setCategory("")}>All</Chip>
          {data.categories.map((c) => (
            <Chip key={c.key} active={category === c.key} onClick={() => setCategory(category === c.key ? "" : c.key)}>
              {c.name} <span className="opacity-60">{c.count}</span>
            </Chip>
          ))}
        </div>
      )}

      {isLoading ? (
        <p className="text-muted-foreground">Loading…</p>
      ) : isError ? (
        <p className="text-sm text-red-600">Skills could not be loaded. Try refreshing the page.</p>
      ) : shown.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center" data-testid="skills-empty">
          <p className="text-sm font-medium">{skills.length === 0 ? "No skills yet" : "No skill matches that"}</p>
          <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
            {skills.length === 0 ? "Add one from GitHub to get started." : "Try another word, or clear the category."}
          </p>
        </div>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((s) => (
            <li key={s.ref} className="flex flex-col rounded-xl border bg-white p-4 dark:bg-slate-900" data-testid="skill-card">
              <button type="button" onClick={() => setOpen(s)} className="flex-1 text-left" aria-label={`Read ${s.name}`}>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="font-medium leading-tight">{s.name}</h3>
                  <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">{s.category_name}</span>
                </div>
                <p className="mt-2 line-clamp-3 text-sm text-muted-foreground">{s.summary}</p>
              </button>
              <div className="mt-4 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                <span className="flex min-w-0 items-center gap-2 truncate">
                  {(s.stars ?? 0) > 0 && (
                    <span className="inline-flex shrink-0 items-center gap-0.5 text-amber-600" title="GitHub stars of the repository this skill comes from" data-testid="stars">
                      <Star className="h-3 w-3 fill-current" />{compactStars(s.stars ?? 0)}
                    </span>
                  )}
                  <span className="truncate">{s.source === "org" ? "Added by your team" : s.author}{s.license ? ` · ${s.license}` : ""}</span>
                </span>
                {canManage ? (
                  <label className="flex shrink-0 items-center gap-2">
                    <span>All apps</span>
                    <Switch checked={s.on_for_org} disabled={toggle.isPending}
                      aria-label={`Use ${s.name} in all apps`}
                      onCheckedChange={(on) => toggle.mutate({ skill: s, on })} />
                  </label>
                ) : s.on_for_org ? <span className="shrink-0 font-medium text-emerald-600">On for all apps</span> : null}
              </div>
              {s.apps_using ? <p className="mt-1 text-xs text-muted-foreground">Used in {s.apps_using} app{s.apps_using === 1 ? "" : "s"}</p> : null}
            </li>
          ))}
        </ul>
      )}

      <SkillSheet orgId={orgId} skill={open} open={!!open} onOpenChange={(o) => { if (!o) setOpen(null); }}
        actions={open ? (
          <>
            <Button variant={canManage ? "outline" : "default"} onClick={() => { setApplying(open); setOpen(null); }} data-testid="use-in-apps">
              <Sparkles className="mr-1 h-4 w-4" />Use in apps…
            </Button>
            {canManage && open.source === "org" && (
              <Button variant="outline" onClick={() => remove.mutate(open)} disabled={remove.isPending} data-testid="remove-skill">
                <Trash2 className="mr-1 h-4 w-4" />Remove
              </Button>
            )}
            {canManage && <Button variant={open.on_for_org ? "outline" : "default"} disabled={toggle.isPending}
              onClick={() => toggle.mutate({ skill: open, on: !open.on_for_org })}>
              {open.on_for_org ? "Turn off for all apps" : "Use in all apps"}
            </Button>}
          </>
        ) : undefined} />

      {applying && <ApplyToApps orgId={orgId} skill={applying} open onOpenChange={(o) => { if (!o) setApplying(null); }} />}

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
            <Label htmlFor="skill-category">Used by</Label>
            <select id="skill-category" value={importCategory} onChange={(e) => setImportCategory(e.target.value)}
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

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active}
      className={`rounded-full border px-3 py-1 text-sm transition-colors ${active ? "border-slate-900 bg-slate-900 text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
      {children}
    </button>
  );
}

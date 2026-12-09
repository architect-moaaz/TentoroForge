"use client";

/**
 * Settings → Skills → Custom: the skills this organisation wrote (or brought in from GitHub). Anyone in the
 * organisation can write one; everyone in it can see and use it; nobody outside can. Whoever wrote one, and
 * the organisation's admins, can change or remove it.
 */
import { useMemo, useState } from "react";
import { Github, PencilLine, Plus, Search, Sparkles } from "lucide-react";
import { filterSkills, sortSkills, type Skill, type SkillCatalogue } from "@/lib/skills";
import { SkillCard } from "@/components/skills/SkillCards";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const IDEAS = ["Our brand voice and tone", "How we name and shape our API endpoints", "Our security checklist for every release", "The look of our dashboards"];

export function CustomSkills({
  skills, canManage, canCreate, toggling, freshRef, onOpen, onToggle, onEdit, onCreate, onImport,
}: {
  skills: Skill[];
  canManage: boolean;
  canCreate: boolean;
  toggling: boolean;
  freshRef: string;
  onOpen: (s: Skill) => void;
  onToggle: (s: Skill, on: boolean) => void;
  onEdit: (s: Skill) => void;
  onCreate: () => void;
  onImport: () => void;
}) {
  const [query, setQuery] = useState("");
  const shown = useMemo(() => sortSkills(filterSkills(skills, query, ""), "az"), [skills, query]);

  if (skills.length === 0) {
    return (
      <div className="rounded-xl border border-dashed p-10 text-center" data-testid="custom-empty">
        <PencilLine className="mx-auto h-8 w-8 text-muted-foreground" aria-hidden />
        <h2 className="mt-3 text-lg font-medium">Teach Forge how your team works</h2>
        <p className="mx-auto mt-1 max-w-lg text-sm text-muted-foreground">
          A custom skill is guidance you write once and every app in your organisation can follow: how you word things,
          how you design, what you check before you ship. Everyone in your organisation can see and use it; no one outside can.
        </p>
        <ul className="mx-auto mt-4 flex max-w-xl flex-wrap justify-center gap-2 text-xs text-muted-foreground" aria-label="Ideas">
          {IDEAS.map((i) => <li key={i} className="rounded-full border px-2.5 py-1">{i}</li>)}
        </ul>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
          {canCreate && <Button onClick={onCreate} data-testid="create-skill-empty"><Plus className="mr-1 h-4 w-4" />Create your first skill</Button>}
          {canManage && <Button variant="outline" onClick={onImport} data-testid="add-skill-button"><Github className="mr-1 h-4 w-4" />Add from GitHub</Button>}
        </div>
      </div>
    );
  }

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search your skills" aria-label="Search skills" className="pl-9" />
        </div>
        <span className="text-sm text-muted-foreground" data-testid="skills-count">
          {shown.length} of {skills.length} custom skill{skills.length === 1 ? "" : "s"}
        </span>
        <span className="ml-auto flex items-center gap-2">
          {canManage && <Button variant="outline" onClick={onImport} data-testid="add-skill-button"><Github className="mr-1 h-4 w-4" />Add from GitHub</Button>}
          {canCreate && <Button onClick={onCreate} data-testid="create-skill"><Plus className="mr-1 h-4 w-4" />Create skill</Button>}
        </span>
      </div>
      {shown.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center" data-testid="skills-empty">
          <p className="text-sm font-medium">No custom skill matches that</p>
          <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">Try another word.</p>
        </div>
      ) : (
        <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((s) => (
            <SkillCard key={s.ref} skill={s} canManage={canManage} toggling={toggling} onOpen={onOpen} onToggle={onToggle}
              onEdit={onEdit} fresh={s.ref === freshRef} />
          ))}
        </ul>
      )}
      <p className="mt-6 flex items-center gap-1.5 text-xs text-muted-foreground">
        <Sparkles className="h-3.5 w-3.5" />Open a skill and choose “Use in apps…” to start using it, or ask Smith: “use the brand voice skill”.
      </p>
    </>
  );
}

export type { SkillCatalogue };

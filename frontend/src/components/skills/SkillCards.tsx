"use client";

/** The cards Settings → Skills shows, for both tabs: a built-in skill, or one the organisation wrote or imported. */
import { Github, Pencil, Star, User } from "lucide-react";
import { compactStars, timeAgo, type Skill } from "@/lib/skills";
import { Switch } from "@/components/ui/switch";

export function SkillCard({
  skill: s, canManage, toggling, onOpen, onToggle, onEdit, fresh,
}: {
  skill: Skill;
  canManage: boolean;
  toggling: boolean;
  onOpen: (s: Skill) => void;
  onToggle: (s: Skill, on: boolean) => void;
  onEdit?: (s: Skill) => void;
  /** Just saved: draw the eye to it for a moment. */
  fresh?: boolean;
}) {
  const created = s.origin === "created";
  return (
    <li className={`flex flex-col rounded-xl border bg-white p-4 transition-shadow dark:bg-slate-900 ${fresh ? "ring-2 ring-emerald-500/70" : ""}`}
      data-testid="skill-card" data-origin={s.origin ?? (s.source === "org" ? "github" : "library")}>
      <button type="button" onClick={() => onOpen(s)} className="flex-1 text-left" aria-label={`Read ${s.name}`}>
        <div className="flex items-start justify-between gap-2">
          <h3 className="font-medium leading-tight">{s.name}</h3>
          <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600 dark:bg-slate-800 dark:text-slate-300">{s.category_name}</span>
        </div>
        <p className="mt-2 line-clamp-3 text-sm text-muted-foreground">{s.summary}</p>
      </button>
      <div className="mt-4 flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="flex min-w-0 items-center gap-2 truncate">
          {s.source === "library" && (s.stars ?? 0) > 0 && (
            <span className="inline-flex shrink-0 items-center gap-0.5 text-amber-600" title="GitHub stars of the repository this skill comes from" data-testid="stars">
              <Star className="h-3 w-3 fill-current" />{compactStars(s.stars ?? 0)}
            </span>
          )}
          {created ? (
            <span className="inline-flex min-w-0 items-center gap-1 truncate" data-testid="written-by">
              <User className="h-3 w-3 shrink-0" /><span className="truncate">{s.author || "Your team"}{s.updated_at ? ` · ${timeAgo(s.updated_at)}` : ""}</span>
            </span>
          ) : s.source === "org" ? (
            <span className="inline-flex min-w-0 items-center gap-1 truncate"><Github className="h-3 w-3 shrink-0" /><span className="truncate">From GitHub{s.license ? ` · ${s.license}` : ""}</span></span>
          ) : (
            <span className="truncate">{s.author}{s.license ? ` · ${s.license}` : ""}</span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-2">
          {onEdit && s.can_edit && (
            <button type="button" onClick={() => onEdit(s)} aria-label={`Edit ${s.name}`} title="Edit"
              className="rounded p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900 dark:hover:bg-slate-800 dark:hover:text-white" data-testid="edit-skill">
              <Pencil className="h-3.5 w-3.5" />
            </button>
          )}
          {canManage ? (
            <label className="flex items-center gap-2">
              <span>All apps</span>
              <Switch checked={s.on_for_org} disabled={toggling} aria-label={`Use ${s.name} in all apps`}
                onCheckedChange={(on) => onToggle(s, on)} />
            </label>
          ) : s.on_for_org ? <span className="font-medium text-emerald-600">On for all apps</span> : null}
        </span>
      </div>
      {s.apps_using ? <p className="mt-1 text-xs text-muted-foreground">Used in {s.apps_using} app{s.apps_using === 1 ? "" : "s"}</p> : null}
    </li>
  );
}

export function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active}
      className={`rounded-full border px-3 py-1 text-sm transition-colors ${active ? "border-slate-900 bg-slate-900 text-white dark:border-slate-100 dark:bg-slate-100 dark:text-slate-900" : "hover:bg-slate-100 dark:hover:bg-slate-800"}`}>
      {children}
    </button>
  );
}

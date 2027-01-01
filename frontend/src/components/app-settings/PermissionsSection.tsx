"use client";

/**
 * Permissions: which of the app's roles may do what, as a matrix.
 *
 * - Roles are the columns: added, renamed and deleted here. A renamed role
 *   keeps the people who hold it; the last administrator role and the role
 *   people sign up as cannot be deleted.
 * - Rows are what can be asked about: each record kind's read, create,
 *   update, delete and any other action a process names (approve, export…);
 *   each process's run; each module; each part of a screen.
 * - A row says where its answer comes from. "From the pages" is what the app
 *   worked out from the screens each role reaches; ticking a box makes the row
 *   a decision, and "Use the pages" hands it back.
 *
 * Every save is a version of the app's Blueprint. The preview follows at once;
 * the live app with its next publish. The app's buttons, its server and its
 * processes all read the same matrix.
 */
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, ShieldCheck, Trash2, Undo2 } from "lucide-react";

import { api } from "@/lib/api";

export type PermissionRole = { id: string; name: string; description: string; admin: boolean; signup: boolean };
export type PermissionCell = {
  action: string; allowed: string[]; open: boolean; public: boolean; decided: boolean;
};
export type PermissionSubject = {
  subject: string; id: string; kind: "entity" | "workflow" | "module" | "section"; label: string;
  actions: PermissionCell[]; page?: { id: string; route: string; name: string };
};
export type PermissionsView = {
  roles: PermissionRole[];
  records: PermissionSubject[]; processes: PermissionSubject[]; modules: PermissionSubject[]; sections: PermissionSubject[];
  limits: { roles: number; name: number };
};

export const permissionsKey = (projectId: string) => ["app-permissions", projectId];

type DraftRole = { key: string; id: string | null; name: string; admin: boolean; signup: boolean };
const cellId = (subject: string, action: string) => `${subject}\u0000${action}`;

const input = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm text-slate-900 dark:text-slate-100";
const button = "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm hover:bg-slate-50 disabled:opacity-50 dark:hover:bg-slate-800";
const primaryButton = "inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900";

/** "approve" → "Approve", "read" → "See". */
export function actionLabel(action: string, kind: PermissionSubject["kind"]): string {
  if (kind === "module" || kind === "section") return "See";
  if (kind === "workflow" && action === "execute") return "Run";
  const words: Record<string, string> = { read: "See", create: "Add", update: "Change", delete: "Delete" };
  const w = words[action] ?? action.replace(/_/g, " ");
  return w.charAt(0).toUpperCase() + w.slice(1);
}

function errorText(err: unknown): string {
  const detail = (err as { detail?: unknown; message?: unknown } | null)?.detail ?? (err as { message?: unknown } | null)?.message;
  return typeof detail === "string" && detail ? detail : "That did not work. Try again.";
}

function RolesBar({ roles, setRoles, max }: { roles: DraftRole[]; setRoles: (r: DraftRole[]) => void; max: number }) {
  const [typed, setTyped] = useState("");
  const admins = roles.filter((r) => r.admin);
  const add = () => {
    const name = typed.trim();
    if (!name || roles.some((r) => r.name.trim().toLowerCase() === name.toLowerCase())) return;
    setRoles([...roles, { key: `new:${name}:${Date.now()}`, id: null, name, admin: /\badmin/i.test(name), signup: false }]);
    setTyped("");
  };
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">Roles</h4>
      <ul className="flex flex-wrap gap-2">
        {roles.map((r) => {
          const lastAdmin = r.admin && admins.length <= 1;
          const why = r.signup ? "People sign up as this role" : lastAdmin ? "The app's last administrator role" : roles.length <= 1 ? "The app's only role" : "";
          return (
            <li key={r.key} className="flex items-center gap-1 rounded-md border px-2 py-1">
              <input aria-label={`Name of ${r.name || "new role"}`} className="w-36 bg-transparent text-sm outline-none" value={r.name}
                onChange={(e) => setRoles(roles.map((x) => (x.key === r.key ? { ...x, name: e.target.value } : x)))} />
              {r.admin && <span className="rounded bg-amber-100 px-1.5 text-[11px] text-amber-800 dark:bg-amber-950 dark:text-amber-300">admin</span>}
              {r.signup && <span className="rounded bg-sky-100 px-1.5 text-[11px] text-sky-800 dark:bg-sky-950 dark:text-sky-300">sign-up</span>}
              <button type="button" aria-label={`Delete ${r.name}`} title={why || `Delete ${r.name}`} disabled={Boolean(why)}
                className="rounded p-0.5 text-slate-500 hover:text-red-600 disabled:opacity-30"
                onClick={() => setRoles(roles.filter((x) => x.key !== r.key))}>
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </li>
          );
        })}
      </ul>
      <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <input aria-label="New role" placeholder="A new role, like Auditor" className={input + " w-56"} value={typed}
          onChange={(e) => setTyped(e.target.value)} />
        <button type="submit" className={button} disabled={!typed.trim() || roles.length >= max}><Plus className="h-4 w-4" /> Add role</button>
      </form>
    </div>
  );
}

type Rows = { group: string; subjects: PermissionSubject[] };

export function PermissionsSection({ projectId }: { projectId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: permissionsKey(projectId),
    queryFn: () => api.get<PermissionsView>(`/api/projects/${projectId}/permissions`),
  });
  if (isLoading) return <p className="text-sm text-slate-500">Reading the app&rsquo;s permissions…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">{errorText(error) || "Could not read the permissions."}</p>;
  return <Matrix projectId={projectId} view={data} onSaved={(v) => qc.setQueryData(permissionsKey(projectId), v)} />;
}

function Matrix({ projectId, view, onSaved }: { projectId: string; view: PermissionsView; onSaved: (v: PermissionsView) => void }) {
  const fresh = () => view.roles.map((r) => ({ key: r.id, id: r.id, name: r.name, admin: r.admin, signup: r.signup }));
  const [roles, setRoles] = useState<DraftRole[]>(fresh);
  const [edits, setEdits] = useState<Record<string, string[]>>({});
  const [resets, setResets] = useState<Set<string>>(new Set());
  const [added, setAdded] = useState<Record<string, string[]>>({});
  const [filter, setFilter] = useState("");
  const [said, setSaid] = useState("");
  useEffect(() => { setRoles(fresh()); setEdits({}); setResets(new Set()); setAdded({}); }, [view]); // eslint-disable-line react-hooks/exhaustive-deps

  const keyOfName = useMemo(() => new Map(view.roles.map((r) => [r.name, r.id])), [view.roles]);
  const ticked = (s: PermissionSubject, c: PermissionCell): string[] => {
    const id = cellId(s.subject, c.action);
    if (edits[id]) return edits[id];
    if (resets.has(id) || c.open) return roles.map((r) => r.key);
    return c.allowed.map((n) => keyOfName.get(n)).filter((k): k is string => Boolean(k));
  };
  const toggle = (s: PermissionSubject, c: PermissionCell, key: string) => {
    const id = cellId(s.subject, c.action);
    const now = new Set(ticked(s, c));
    if (now.has(key)) now.delete(key); else now.add(key);
    setEdits({ ...edits, [id]: roles.map((r) => r.key).filter((k) => now.has(k)) });
    if (resets.has(id)) { const next = new Set(resets); next.delete(id); setResets(next); }
  };
  const reset = (s: PermissionSubject, c: PermissionCell) => {
    const id = cellId(s.subject, c.action);
    const { [id]: _gone, ...rest } = edits;
    setEdits(rest);
    if (c.decided) setResets(new Set(resets).add(id));
  };

  const rolesChanged = roles.length !== view.roles.length
    || roles.some((r, i) => r.id !== view.roles[i]?.id || r.name.trim() !== view.roles[i]?.name);
  const dirty = rolesChanged || Object.keys(edits).length > 0 || resets.size > 0;

  const save = useMutation({
    mutationFn: () => {
      const nameOf = new Map(roles.map((r) => [r.key, r.name.trim()]));
      const cells = [
        ...Object.entries(edits).map(([id, keys]) => {
          const [subject, action] = id.split("\u0000");
          return { subject, action, roles: keys.map((k) => nameOf.get(k)).filter((n): n is string => Boolean(n)) };
        }),
        ...[...resets].map((id) => { const [subject, action] = id.split("\u0000"); return { subject, action, reset: true }; }),
      ];
      return api.put<PermissionsView & { said: string }>(`/api/projects/${projectId}/permissions`, {
        roles: rolesChanged ? roles.map((r) => ({ id: r.id, name: r.name.trim() })) : null,
        cells,
      });
    },
    onSuccess: (out) => { setSaid(out.said); onSaved(out); },
  });

  const groups: Rows[] = [
    { group: "Records", subjects: view.records },
    { group: "Processes", subjects: view.processes },
    { group: "Modules", subjects: view.modules },
    { group: "Parts of screens", subjects: view.sections },
  ];
  const q = filter.trim().toLowerCase();
  const shown = (s: PermissionSubject) => !q || s.label.toLowerCase().includes(q) || (s.page?.name ?? "").toLowerCase().includes(q);

  const withAdded = (s: PermissionSubject): PermissionCell[] => [
    ...s.actions,
    ...(added[s.subject] ?? []).filter((a) => !s.actions.some((c) => c.action === a))
      .map((a) => ({ action: a, allowed: [], open: false, public: false, decided: false })),
  ];

  return (
    <div className="space-y-5">
      <RolesBar roles={roles} setRoles={setRoles} max={view.limits.roles} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-sm">
          <Search className="h-4 w-4 text-slate-400" />
          <input aria-label="Find a record, process, module or screen" placeholder="Find…" className={input + " w-64"}
            value={filter} onChange={(e) => setFilter(e.target.value)} />
        </label>
        <div className="flex items-center gap-2">
          {dirty && (
            <button type="button" className={button} onClick={() => { setRoles(fresh()); setEdits({}); setResets(new Set()); setAdded({}); }}>
              Discard
            </button>
          )}
          <button type="button" className={primaryButton} disabled={!dirty || save.isPending} onClick={() => save.mutate()}>
            <ShieldCheck className="h-4 w-4" /> {save.isPending ? "Saving…" : "Save permissions"}
          </button>
        </div>
      </div>
      {save.error && <p role="alert" className="text-sm text-red-700 dark:text-red-300">{errorText(save.error)}</p>}
      {said && !save.error && <p className="text-sm text-emerald-700 dark:text-emerald-300">{said}</p>}
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full text-sm">
          <thead className="sticky top-0 bg-white dark:bg-slate-950">
            <tr className="border-b">
              <th className="px-3 py-2 text-left font-medium">What</th>
              {roles.map((r) => <th key={r.key} scope="col" className="px-2 py-2 text-center font-medium">{r.name || "…"}</th>)}
              <th className="px-2 py-2" />
            </tr>
          </thead>
          {groups.map(({ group, subjects }) => {
            const list = subjects.filter(shown);
            if (!list.length) return null;
            return (
              <tbody key={group}>
                <tr><th colSpan={roles.length + 2} className="bg-slate-50 px-3 py-1.5 text-left text-xs font-semibold uppercase tracking-wide text-slate-500 dark:bg-slate-900">{group}</th></tr>
                {list.map((s) => withAdded(s).map((c, i) => {
                  const id = cellId(s.subject, c.action);
                  const edited = Boolean(edits[id]);
                  const decided = (c.decided && !resets.has(id)) || edited;
                  const keys = new Set(ticked(s, c));
                  return (
                    <tr key={id} className="border-b last:border-0" data-row={id}>
                      <td className="px-3 py-1.5">
                        {i === 0 && (
                          <div className="font-medium">
                            {s.label}
                            {s.page && <span className="ml-1 text-xs font-normal text-slate-500">on {s.page.name}</span>}
                          </div>
                        )}
                        <div className="flex items-center gap-2 text-xs text-slate-500">
                          <span>{actionLabel(c.action, s.kind)}</span>
                          <span className={decided ? "text-slate-700 dark:text-slate-200" : ""}>{decided ? "· decided" : "· from the pages"}</span>
                          {c.public && <span title="A public page lets signed-out visitors do this too">· and signed-out visitors</span>}
                        </div>
                      </td>
                      {roles.map((r) => (
                        <td key={r.key} className="px-2 py-1.5 text-center">
                          <input type="checkbox" aria-label={`${r.name} may ${actionLabel(c.action, s.kind).toLowerCase()} ${s.label}`}
                            checked={keys.has(r.key)} onChange={() => toggle(s, c, r.key)} />
                        </td>
                      ))}
                      <td className="px-2 py-1.5 text-right">
                        {(s.kind === "entity" || s.kind === "workflow") && decided && (
                          <button type="button" className="inline-flex items-center gap-1 text-xs text-slate-500 hover:text-slate-900 dark:hover:text-slate-100"
                            onClick={() => reset(s, c)} title="Let the screens each role reaches decide again">
                            <Undo2 className="h-3.5 w-3.5" /> Use the pages
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                }))}
                {group === "Records" && <AddAction subjects={list} onAdd={(subject, action) => setAdded({ ...added, [subject]: [...(added[subject] ?? []), action] })} />}
              </tbody>
            );
          })}
        </table>
      </div>
    </div>
  );
}

/** A record action beyond see/add/change/delete — export, assign, publish. */
function AddAction({ subjects, onAdd }: { subjects: PermissionSubject[]; onAdd: (subject: string, action: string) => void }) {
  const [subject, setSubject] = useState(subjects[0]?.subject ?? "");
  const [action, setAction] = useState("");
  const word = action.trim().toLowerCase().replace(/[\s-]+/g, "_");
  const ok = /^[a-z][a-z0-9_]{0,39}$/.test(word);
  return (
    <tr>
      <td colSpan={99} className="px-3 py-2">
        <form className="flex flex-wrap items-center gap-2 text-xs" onSubmit={(e) => { e.preventDefault(); if (ok && subject) { onAdd(subject, word); setAction(""); } }}>
          <span className="text-slate-500">Another action on</span>
          <select aria-label="Record" className={input + " w-auto"} value={subject} onChange={(e) => setSubject(e.target.value)}>
            {subjects.map((s) => <option key={s.subject} value={s.subject}>{s.label}</option>)}
          </select>
          <input aria-label="Action" placeholder="like export or assign" className={input + " w-44"} value={action} onChange={(e) => setAction(e.target.value)} />
          <button type="submit" className={button} disabled={!ok || !subject}><Plus className="h-3.5 w-3.5" /> Add</button>
        </form>
      </td>
    </tr>
  );
}

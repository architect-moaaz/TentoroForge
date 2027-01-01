"use client";

/**
 * Settings → Roles: who in the organisation may do what to its apps.
 *
 * One grid: the platform's actions down the side, grouped as the catalogue
 * groups them, and a column per role. Owner, Admin and Member are fixed —
 * they are what every membership could always do — and shown so a custom
 * role can be read against them. A custom role's column is ticked freely,
 * may be limited to chosen apps, and is saved with one button for every
 * column changed. Nothing here decides: the platform refuses on its own, and
 * a box ticked beyond what the person saving holds is refused with a reason.
 */

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Pencil, Plus, Shield, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  platformRolesKey,
  usePlatformRoles,
  type PlatformAction,
  type PlatformRoleRow,
} from "@/lib/platform-permissions";

interface ProjectLite { id: string; name: string }
interface Draft { actions: PlatformAction[]; projects: string[] }

const same = (a: string[], b: string[]) => a.length === b.length && [...a].sort().join() === [...b].sort().join();

export function PermissionMatrix({ orgId }: { orgId: string }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = usePlatformRoles(orgId);
  const { data: projects = [] } = useQuery({
    queryKey: ["org", orgId, "projects-lite"],
    queryFn: () => api.get<ProjectLite[]>(`/api/orgs/${orgId}/projects`),
    enabled: !!orgId,
  });
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [newName, setNewName] = useState("");
  const [scoping, setScoping] = useState<string | null>(null);
  const manage = !!data?.can_manage_roles;
  const refresh = () => qc.invalidateQueries({ queryKey: platformRolesKey(orgId) });

  const draftOf = (r: PlatformRoleRow): Draft => drafts[r.id] ?? { actions: r.actions, projects: r.projects };
  const changed = useMemo(
    () => (data?.custom ?? []).filter((r) => {
      const d = drafts[r.id];
      return d && (!same(d.actions, r.actions) || !same(d.projects, r.projects));
    }),
    [data, drafts],
  );

  const toggle = (r: PlatformRoleRow, action: PlatformAction) => {
    const d = draftOf(r);
    const actions = d.actions.includes(action) ? d.actions.filter((a) => a !== action) : [...d.actions, action];
    setDrafts((all) => ({ ...all, [r.id]: { ...d, actions } }));
  };
  const toggleProject = (r: PlatformRoleRow, pid: string) => {
    const d = draftOf(r);
    const ps = d.projects.includes(pid) ? d.projects.filter((p) => p !== pid) : [...d.projects, pid];
    setDrafts((all) => ({ ...all, [r.id]: { ...d, projects: ps } }));
  };

  const create = useMutation({
    mutationFn: (name: string) =>
      api.post<PlatformRoleRow>(`/api/orgs/${orgId}/platform-roles`, { name, actions: ["app.view"], projects: [] }),
    onSuccess: (role) => { setNewName(""); toast.success(`Role \u201c${role.name}\u201d added. Tick what it may do.`); refresh(); },
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : "Could not add the role."),
  });
  const save = useMutation({
    mutationFn: async (rows: PlatformRoleRow[]) => {
      for (const r of rows) {
        const d = drafts[r.id];
        await api.put(`/api/orgs/${orgId}/platform-roles/${r.id}`, { actions: d.actions, projects: d.projects });
      }
    },
    onSuccess: () => { setDrafts({}); toast.success("Roles saved."); refresh(); },
    onError: (e: unknown) => { toast.error(e instanceof Error ? e.message : "Could not save the roles."); refresh(); },
  });
  const rename = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => api.put(`/api/orgs/${orgId}/platform-roles/${id}`, { name }),
    onSuccess: () => refresh(),
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : "Could not rename the role."),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.delete(`/api/orgs/${orgId}/platform-roles/${id}`),
    onSuccess: () => { toast.success("Role deleted. Its people are back on their built-in role."); refresh(); },
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : "Could not delete the role."),
  });

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading roles…</p>;
  if (error || !data) return <p className="text-sm text-destructive">{error instanceof Error ? error.message : "Could not load the roles."}</p>;

  const columns: PlatformRoleRow[] = [...data.builtin, ...data.custom];
  const scoped = scoping ? data.custom.find((r) => r.id === scoping) : undefined;

  return (
    <div className="space-y-4" data-permission-matrix="">
      {manage && (
        <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); if (newName.trim()) create.mutate(newName.trim()); }}>
          <Input aria-label="New role name" placeholder="New role, e.g. Builder" value={newName}
                 onChange={(e) => setNewName(e.target.value)} className="h-9 w-64" />
          <Button type="submit" size="sm" disabled={!newName.trim() || create.isPending}><Plus className="mr-1.5 h-4 w-4" />Add role</Button>
        </form>
      )}

      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 dark:bg-slate-900">
            <tr>
              <th className="px-3 py-2 text-left font-medium">Permission</th>
              {columns.map((r) => (
                <th key={r.id} className="px-3 py-2 text-center font-medium align-bottom" data-role-column={r.id}>
                  <div className="flex flex-col items-center gap-1">
                    <span className="flex items-center gap-1">{r.builtin && <Shield className="h-3.5 w-3.5 text-muted-foreground" />}{r.name}</span>
                    {!r.builtin && (
                      <span className="text-xs font-normal text-muted-foreground">
                        {r.member_count ?? 0} {r.member_count === 1 ? "person" : "people"} ·{" "}
                        {manage ? (
                          <button type="button" className="underline" onClick={() => setScoping(scoping === r.id ? null : r.id)}>
                            {draftOf(r).projects.length ? `${draftOf(r).projects.length} app${draftOf(r).projects.length === 1 ? "" : "s"}` : "all apps"}
                          </button>
                        ) : draftOf(r).projects.length ? `${draftOf(r).projects.length} apps` : "all apps"}
                      </span>
                    )}
                    {!r.builtin && manage && (
                      <span className="flex gap-1">
                        <Button type="button" variant="ghost" size="icon" className="h-6 w-6" title={`Rename ${r.name}`}
                                onClick={() => { const name = window.prompt("New name for the role", r.name); if (name && name.trim() && name.trim() !== r.name) rename.mutate({ id: r.id, name: name.trim() }); }}>
                          <Pencil className="h-3 w-3" />
                        </Button>
                        <Button type="button" variant="ghost" size="icon" className="h-6 w-6 text-destructive" title={`Delete ${r.name}`}
                                onClick={() => { if (window.confirm(`Delete the role \u201c${r.name}\u201d? Its people go back to their built-in role.`)) remove.mutate(r.id); }}>
                          <Trash2 className="h-3 w-3" />
                        </Button>
                      </span>
                    )}
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.groups.map((group) => (
              <GroupRows key={group} group={group} data={data} columns={columns} manage={manage} draftOf={draftOf} toggle={toggle} />
            ))}
          </tbody>
        </table>
      </div>

      {scoped && manage && (
        <section className="rounded-xl border border-slate-200 p-4 dark:border-slate-800" data-role-scope={scoped.id}>
          <h3 className="text-sm font-semibold">Which apps {scoped.name} holds its app permissions on</h3>
          <p className="mt-1 text-xs text-muted-foreground">None ticked is every app, including apps made later. Organisation permissions are not limited by this.</p>
          <ul className="mt-3 grid gap-1 sm:grid-cols-2">
            {projects.map((p) => (
              <li key={p.id}>
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" className="accent-primary" checked={draftOf(scoped).projects.includes(p.id)} onChange={() => toggleProject(scoped, p.id)} />
                  {p.name}
                </label>
              </li>
            ))}
            {projects.length === 0 && <li className="text-sm text-muted-foreground">No apps yet.</li>}
          </ul>
        </section>
      )}

      {changed.length > 0 && (
        <div className="flex items-center gap-3 rounded-md border border-primary/30 bg-primary/5 p-3 text-sm" data-unsaved="">
          <span className="flex-1">Unsaved changes to {changed.map((r) => r.name).join(", ")}.</span>
          <Button type="button" size="sm" onClick={() => save.mutate(changed)} disabled={save.isPending}>{save.isPending ? "Saving…" : "Save changes"}</Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setDrafts({})}>Discard</Button>
        </div>
      )}
    </div>
  );
}

function GroupRows({ group, data, columns, manage, draftOf, toggle }: {
  group: string;
  data: NonNullable<ReturnType<typeof usePlatformRoles>["data"]>;
  columns: PlatformRoleRow[];
  manage: boolean;
  draftOf: (r: PlatformRoleRow) => Draft;
  toggle: (r: PlatformRoleRow, a: PlatformAction) => void;
}) {
  const actions = data.catalogue.filter((a) => a.group === group);
  if (!actions.length) return null;
  return (
    <>
      <tr className="border-t border-slate-200 bg-slate-50/60 dark:border-slate-800 dark:bg-slate-900/40">
        <th colSpan={columns.length + 1} className="px-3 py-1.5 text-left text-xs font-semibold uppercase tracking-wide text-muted-foreground">{group}</th>
      </tr>
      {actions.map((a) => (
        <tr key={a.id} className="border-t border-slate-100 dark:border-slate-800">
          <td className="px-3 py-2" title={a.description}>
            <span className="font-medium">{a.label}</span>
            <span className="block text-xs text-muted-foreground">{a.description}</span>
          </td>
          {columns.map((r) => {
            const on = (r.builtin ? r.actions : draftOf(r).actions).includes(a.id);
            return (
              <td key={r.id} className="px-3 py-2 text-center">
                <input
                  type="checkbox"
                  className="accent-primary"
                  data-cell={`${r.id}:${a.id}`}
                  aria-label={`${r.name}: ${a.label}`}
                  checked={on}
                  disabled={r.builtin || !manage}
                  onChange={() => toggle(r, a.id)}
                />
              </td>
            );
          })}
        </tr>
      ))}
    </>
  );
}

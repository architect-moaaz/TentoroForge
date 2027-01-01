"use client";

/**
 * A member's role, in the Members list: their built-in role and, when the
 * organisation has roles of its own, the custom role that replaces it. Read
 * only for somebody without "Manage members"; the platform refuses a change
 * beyond what the person making it holds, and the toast says why.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { platformRolesKey, type PlatformRoleRow } from "@/lib/platform-permissions";

interface Props {
  orgId: string;
  memberId: string;
  role: string;
  customRoleId: string | null;
  customRoles: PlatformRoleRow[];
  canManage: boolean;
}

const BUILTIN = [
  { value: "owner", label: "Owner" },
  { value: "admin", label: "Admin" },
  { value: "member", label: "Member" },
];

export function MemberRoleSelect({ orgId, memberId, role, customRoleId, customRoles, canManage }: Props) {
  const qc = useQueryClient();
  const change = useMutation({
    mutationFn: (body: { role?: string; custom_role_id?: string | null }) =>
      api.put(`/api/orgs/${orgId}/members/${memberId}/role`, body),
    onSuccess: () => {
      toast.success("Role changed.");
      qc.invalidateQueries({ queryKey: ["org", orgId, "members"] });
      qc.invalidateQueries({ queryKey: platformRolesKey(orgId) });
      qc.invalidateQueries({ queryKey: ["org", orgId, "me-permissions"] });
    },
    onError: (e: unknown) => toast.error(e instanceof Error ? e.message : "Could not change the role."),
  });
  const custom = customRoles.find((r) => r.id === customRoleId);

  if (!canManage) {
    return custom ? (
      <span className="rounded-full border px-2.5 py-0.5 text-xs" data-custom-role={custom.id}>{custom.name}</span>
    ) : null;
  }
  const cls = "h-7 rounded-md border bg-transparent px-1.5 text-xs";
  return (
    <span className="flex items-center gap-1.5" data-member-role-select={memberId}>
      <select aria-label="Built-in role" className={cls} value={role} disabled={change.isPending}
              onChange={(e) => change.mutate(e.target.value === "owner" ? { role: e.target.value, custom_role_id: null } : { role: e.target.value })}>
        {BUILTIN.map((b) => <option key={b.value} value={b.value}>{b.label}</option>)}
      </select>
      {customRoles.length > 0 && (
        <select aria-label="Custom role" className={cls} value={customRoleId ?? ""} disabled={change.isPending || role === "owner"}
                title={role === "owner" ? "An owner always holds every permission." : "A custom role replaces the built-in one."}
                onChange={(e) => change.mutate({ custom_role_id: e.target.value || null })}>
          <option value="">No custom role</option>
          {customRoles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
      )}
    </span>
  );
}

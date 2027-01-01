/**
 * What the signed-in person may do in an organisation — about one app when a
 * project is named — read from `GET /api/orgs/{id}/me/permissions`, so a page
 * can disable or hide a control the platform would refuse.
 *
 * The routes still refuse on their own; this only spares the person the try.
 * So while the answer is not in yet (or never comes), every action reads as
 * allowed: a slow answer must not hide an owner's Publish button, and the
 * route's own 403 says what is missing if it was not.
 */
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

export type PlatformAction =
  | "app.view" | "app.create" | "app.edit" | "app.build" | "app.settings" | "app.export" | "app.delete"
  | "app.publish_test" | "app.publish_production" | "data.studio"
  | "org.members" | "org.roles" | "org.integrations" | "org.billing" | "org.skills";

export interface MyPermissions {
  org_id: string;
  project_id: string | null;
  role: "owner" | "admin" | "member";
  custom_role: { id: string; name: string } | null;
  super_admin: boolean;
  actions: PlatformAction[];
  can: Record<string, boolean>;
}

export interface CatalogueAction { id: PlatformAction; label: string; group: string; description: string }

export interface PlatformRoleRow {
  id: string;
  name: string;
  description: string | null;
  actions: PlatformAction[];
  projects: string[];
  builtin: boolean;
  member_count?: number;
}

export interface PlatformRolesListing {
  groups: string[];
  catalogue: CatalogueAction[];
  builtin: PlatformRoleRow[];
  custom: PlatformRoleRow[];
  can_manage_roles: boolean;
  can_manage_members: boolean;
}

export const myPermissionsKey = (orgId: string | undefined, projectId?: string) =>
  ["org", orgId, "me-permissions", projectId ?? null] as const;
export const platformRolesKey = (orgId: string | undefined) => ["org", orgId, "platform-roles"] as const;

/** Whether `data` allows `action`; unknown (not loaded) is allowed. */
export function allows(data: MyPermissions | undefined, action: PlatformAction): boolean {
  if (!data) return true;
  return data.actions.includes(action);
}

export function useMyPermissions(orgId: string | undefined, projectId?: string) {
  const q = useQuery({
    queryKey: myPermissionsKey(orgId, projectId),
    queryFn: () =>
      api.get<MyPermissions>(
        `/api/orgs/${orgId}/me/permissions${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`,
      ),
    enabled: !!orgId,
    staleTime: 30_000,
    retry: false,
  });
  return { ...q, can: (action: PlatformAction) => allows(q.data, action) };
}

export function usePlatformRoles(orgId: string | undefined) {
  return useQuery({
    queryKey: platformRolesKey(orgId),
    queryFn: () => api.get<PlatformRolesListing>(`/api/orgs/${orgId}/platform-roles`),
    enabled: !!orgId,
  });
}

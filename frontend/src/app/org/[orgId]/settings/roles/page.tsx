"use client";

/**
 * /org/[orgId]/settings/roles — who in the organisation may do what to its
 * apps: the fixed built-in roles, the organisation's own roles over the same
 * permissions, and the apps a role is limited to. People are given a role in
 * General → Members. (Not the sidebar's Roles: those are the roles of the
 * people who use the apps.)
 */
import { use } from "react";
import { Shield } from "lucide-react";
import { PermissionMatrix } from "@/components/platform-roles/PermissionMatrix";

export default function RolesSettingsPage({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return (
    <div className="p-8">
      <div className="mb-6">
        <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight"><Shield className="h-6 w-6" /> Roles</h1>
        <p className="mt-2 max-w-3xl text-[15px] text-muted-foreground">
          What each person in the organisation may do to its apps in Forge. Owner, Admin and Member are fixed. A role of
          your own replaces the built-in one for the people you give it to, in General → Members; owners always hold
          everything. A role can be limited to chosen apps.
        </p>
      </div>
      <PermissionMatrix orgId={orgId} />
    </div>
  );
}

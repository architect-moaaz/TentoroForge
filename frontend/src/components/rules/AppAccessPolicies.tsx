"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { api } from "@/lib/api";
import { useMyPlace } from "@/components/org/useMyPlace";
import { whoOpens, type AppRule } from "@/components/org/AppAccess";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { AppRoleMapping } from "./AppRoleMapping";

/** Who may open this app, and where an admin changes it. The rules lived here
 *  as a list anybody could edit and nothing read; App access holds them now. */
export function AppAccessPolicies({ projectId, orgId }: { projectId: string; orgId: string }) {
  const { isAdmin } = useMyPlace(orgId);
  const { data } = useQuery({
    queryKey: ["org", orgId, "app-access", "apps"],
    queryFn: () => api.get<{ apps: AppRule[] }>(`/api/orgs/${orgId}/app-access/apps`),
    enabled: isAdmin,
  });
  const rule = data?.apps.find((a) => a.project_id === projectId);

  return (
    <div className="flex-1 overflow-auto p-4 space-y-6">
      <div>
        <h3 className="text-sm font-semibold">Who can open this app</h3>
        <div className="mt-2 flex items-center justify-between gap-4 rounded-md border p-3">
          <p className="flex items-center gap-2 text-sm"><Lock className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />{rule ? whoOpens(rule) : isAdmin ? "Checking..." : "Your organisation's admins decide this"}</p>
          {isAdmin && <Button asChild size="sm" variant="outline"><Link href={`/org/${orgId}/app-access`}>Change</Link></Button>}
        </div>
      </div>

      <Separator />

      {/* Role Mapping */}
      <div>
        <h3 className="text-sm font-semibold">Role Mapping</h3>
        <p className="text-xs text-muted-foreground mb-3">
          Map org roles to app roles for the generated application.
        </p>
        <AppRoleMapping orgId={orgId} />
      </div>
    </div>
  );
}

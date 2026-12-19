"use client";

/**
 * App settings → Connections: for each thing the app connects for (its email, each way to sign in, maps, Mews),
 * which of the organisation's connections the test version uses and which the live app uses.
 *
 * A thing pointed at nothing here reads the keys saved on the organisation's Integrations page, as every app did
 * before Connections. Once pointed, it gets only its chosen connection's keys, for that side only.
 */
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Check } from "lucide-react";

import {
  SIDE_NAME, SIDES, appConnectionsKey, connectionsApi,
  type AppNeed, type Side,
} from "@/lib/connections";

const NONE = "";

function NeedRow({ projectId, need, canChange }: { projectId: string; need: AppNeed; canChange: boolean }) {
  const queryClient = useQueryClient();
  const choose = useMutation({
    mutationFn: (body: Partial<Record<Side, string | null>>) => connectionsApi.choose(projectId, need.need, body),
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: appConnectionsKey(projectId) }); toast.success(`${need.label}: saved.`); },
    onError: (err: unknown) => toast.error(`Not saved: ${err instanceof Error ? err.message : "unknown error"}`),
  });
  const pick = (side: Side, value: string) => {
    // The first choice on a side points both, when the other side has nothing yet: one connection usually serves both.
    const other: Side = side === "test" ? "live" : "test";
    const body: Partial<Record<Side, string | null>> = { [side]: value || null };
    if (!need.chosen && value) body[other] = value;
    choose.mutate(body);
  };

  return (
    <li data-need={need.need} className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="text-sm font-semibold">{need.label}</h4>
        {!need.chosen && (
          <span data-uses-integrations="" className="text-xs text-muted-foreground">Uses the keys on the Integrations page</span>
        )}
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {SIDES.map((side) => {
          const s = need.sides[side];
          const id = `${need.need}-${side}`;
          return (
            <div key={side} className="space-y-1">
              <label htmlFor={id} className="text-xs font-medium text-slate-600 dark:text-slate-300">
                {side === "test" ? "Test version and previews" : "Live app"}
              </label>
              <select id={id} data-side={side} value={s.connectionId ?? NONE} disabled={!canChange || choose.isPending}
                      onChange={(e) => pick(side, e.target.value)}
                      className="h-9 w-full rounded-md border bg-transparent px-2 text-sm text-slate-900 dark:text-slate-100">
                <option value={NONE}>{need.chosen ? `No connection: ${SIDE_NAME[side]} gets none` : "Not chosen"}</option>
                {need.options.map((o) => (
                  <option key={o.id} value={o.id}>{o.label}{o.label.includes(o.connectorName) ? "" : ` (${o.connectorName})`}</option>
                ))}
                {s.gone && s.connectionId && <option value={s.connectionId}>Removed connection</option>}
              </select>
              {s.gone ? (
                <p className="flex items-center gap-1 text-xs text-red-700 dark:text-red-300">
                  <AlertTriangle className="h-3 w-3" /> That connection was removed: choose another.
                </p>
              ) : s.connectionId ? (
                s.keysSet ? (
                  <p className="flex items-center gap-1 text-xs text-emerald-700 dark:text-emerald-300"><Check className="h-3 w-3" /> {SIDE_NAME[side]} keys set</p>
                ) : (
                  <p data-no-keys={side} className="flex items-center gap-1 text-xs text-amber-700 dark:text-amber-300">
                    <AlertTriangle className="h-3 w-3" /> It has no {SIDE_NAME[side]} keys yet.
                  </p>
                )
              ) : null}
            </div>
          );
        })}
      </div>
      {!need.options.length && (
        <p className="mt-2 text-xs text-muted-foreground">Nothing connected can serve this yet.</p>
      )}
    </li>
  );
}

export function ConnectionsSection({ projectId }: { projectId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: appConnectionsKey(projectId),
    queryFn: () => connectionsApi.forApp(projectId),
  });
  if (isLoading) return <p className="text-sm text-slate-500">Reading what the app connects to…</p>;
  if (error || !data) return <p className="text-sm text-red-700 dark:text-red-300">Could not read the app&rsquo;s connections.</p>;
  const manage = `/org/${data.orgId}/settings/connections`;
  return (
    <div className="space-y-4">
      {data.needs.length === 0 ? (
        <p data-no-needs="" className="text-sm text-slate-600 dark:text-slate-300">
          The app does not connect to anything yet: it sends no email, has no sign-in provider, no map and no outside system.
        </p>
      ) : (
        <ul className="space-y-3">
          {data.needs.map((n) => <NeedRow key={n.need} projectId={projectId} need={n} canChange={data.canChange} />)}
        </ul>
      )}
      <p className="text-sm text-slate-600 dark:text-slate-300">
        {data.canChange ? "Connections, and their keys, are made once for the whole organisation" : "Only your organisation's admins change these"}:{" "}
        <Link href={manage} className="font-medium underline">Settings → Connections</Link>.
        {" "}Payment gateways are chosen with the app&rsquo;s payments.
      </p>
    </div>
  );
}

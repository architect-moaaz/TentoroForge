"use client";
// Data Studio — Your data: every app's record types, how they connect, and
// their rows (docs/plans/2026-12-09-data-studio.md §3.3).

import { use, useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Boxes, Search } from "lucide-react";
import { ApiError } from "@/lib/api";
import { ago, studio, type StudioApp } from "@/lib/data-studio";
import { Matches } from "@/components/data-studio/Matches";
import { CombinedRecords, LinkYourself } from "@/components/data-studio/Combine";
import { useOverview } from "@/components/data-studio/StudioHeader";
import { Badge, Empty, Facts, Spinner, StudioPage } from "@/components/data-studio/kit";
import { Explore } from "@/components/data-studio/Explore";

/** Owners and admins only: an app that cannot yet act for each person says so, with the one button that fixes it. */
function PrepareApp({ orgId, app }: { orgId: string; app: StudioApp }) {
  const qc = useQueryClient();
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true); setProblem(null);
    try { await studio.prepare(orgId, app.short_id); await qc.invalidateQueries({ queryKey: ["studio", orgId] }); }
    catch (e) { setProblem(e instanceof ApiError ? e.message : "Could not prepare this app."); }
    finally { setBusy(false); }
  };
  return (
    <div className="mx-2 space-y-1.5 rounded-lg bg-ds-wash px-2.5 py-2 text-xs text-ds-ink-2" data-testid="door-not-ready">
      <p>{app.door?.say}</p>
      <button type="button" onClick={run} disabled={busy} className="font-medium text-ds-act hover:underline disabled:opacity-60">
        {busy ? "Preparing…" : "Prepare this app"}
      </button>
      {problem && <p role="alert" className="text-ds-bad">{problem}</p>}
    </div>
  );
}

function YourData({ orgId }: { orgId: string }) {
  const { data: overview, isLoading } = useOverview(orgId);
  const [picked, setPicked] = useState<string | null>(null);
  const records = useMemo(() => (overview?.apps ?? []).flatMap((a) => a.records), [overview]);
  useEffect(() => {
    if (!picked && records.length) setPicked((records.find((r) => r.rows) ?? records[0]).key);
  }, [picked, records]);
  const nameOf = (key: string) => records.find((r) => r.key === key)?.name ?? key.split(".").pop();
  const [find, setFind] = useState("");
  const current = records.find((r) => r.key === picked);
  const app = overview?.apps.find((a) => a.records.some((r) => r.key === picked));
  const pointedAtBy = useMemo(() => [...new Set((overview?.links ?? []).filter((l) => l.target === picked).map((l) => l.source))], [overview, picked]);

  return (
    <StudioPage orgId={orgId} wide>
      <div className="space-y-1">
        <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.015em] text-ds-ink">Your data</h1>
        <p className="text-[15px] text-ds-ink-2">Everything your apps keep, and how it connects. Pick a kind of record to see its rows.</p>
      </div>
      {isLoading && <Spinner />}
      {overview?.me?.is_admin && <Matches orgId={orgId} />}
      {overview?.me?.is_admin && overview.apps.length > 1 && <LinkYourself orgId={orgId} overview={overview} />}
      {overview?.me?.is_data_owner && overview.apps.length > 1 && <CombinedRecords orgId={orgId} overview={overview} />}
      {overview && !overview.apps.length && (
        <Empty icon={<Boxes className="h-5 w-5" />} title="No app has data yet" body="Build an app in Forge and use it for a while. Its records show up here, ready to ask about." />
      )}
      {!!overview?.apps.length && (
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start">
          <aside className="w-full shrink-0 lg:sticky lg:top-16 lg:w-72">
            <div className="relative mb-3">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ds-ink-3" aria-hidden="true" />
              <label htmlFor="studio-find" className="sr-only">Find a kind of record</label>
              <input id="studio-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find a kind of record"
                className="h-10 w-full rounded-[10px] border border-ds-line bg-ds-paper pl-9 pr-3 text-sm text-ds-ink placeholder:text-ds-ink-3 focus:border-ds-act focus:outline-none focus:ring-2 focus:ring-ds-act/20" />
            </div>
            <div className="space-y-5 rounded-2xl border border-ds-line bg-ds-paper p-3 lg:max-h-[calc(100vh-13rem)] lg:overflow-y-auto">
              {overview.apps.map((a) => {
                const shown = a.records.filter((r) => !find.trim() || r.name.toLowerCase().includes(find.trim().toLowerCase()));
                if (!shown.length) return null;
                return (
                  <section key={a.short_id} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 px-2 pb-1">
                      <h2 className="truncate text-[13px] font-semibold text-ds-ink">{a.name}</h2>
                      {a.kind === "source" ? <Badge>Source</Badge>
                        : a.source === "production" ? <Badge tone="good">Live</Badge>
                        : a.source === "preview" ? <Badge tone="warn" title="Not published yet, so these are its preview rows">Preview</Badge>
                        : <Badge>Not copied</Badge>}
                    </div>
                    {a.error && <p className="px-2 text-xs text-ds-warn">{a.error}</p>}
                    {a.kind !== "source" && a.door && !a.door.ready && <PrepareApp orgId={orgId} app={a} />}
                    {shown.map((r) => {
                      const on = picked === r.key;
                      return (
                        <button key={r.key} type="button" onClick={() => setPicked(r.key)} aria-current={on}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-sm transition-colors ${on ? "bg-ds-act-soft font-medium text-ds-ink" : "text-ds-ink-2 hover:bg-ds-wash hover:text-ds-ink"}`}>
                          <span className="truncate">{r.name}</span>
                          <span className={`shrink-0 text-xs tabular-nums ${on ? "text-ds-act" : "text-ds-ink-3"}`}>{r.rows === null || r.rows === undefined || r.rows < 0 ? "" : r.rows.toLocaleString()}</span>
                        </button>
                      );
                    })}
                  </section>
                );
              })}
            </div>
          </aside>
          <div className="min-w-0 flex-1 space-y-5">
            {current && (
              <section className="space-y-4">
                <div className="space-y-2">
                  <h2 className="text-2xl font-semibold tracking-[-0.01em] text-ds-ink">{current.name}</h2>
                  <Facts items={[app?.name, current.rows != null && current.rows >= 0 ? `${current.rows.toLocaleString()} rows` : null,
                    app?.synced_at ? `copied ${ago(app.synced_at)}` : null]} />
                  <p className="max-w-3xl text-[15px] leading-relaxed text-ds-ink-2">{current.description || "The app’s design doesn’t describe this kind of record."}</p>
                </div>
                {(current.links.length > 0 || pointedAtBy.length > 0) && (
                  <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                    {current.links.length > 0 && (
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-ds-ink-2">Linked to</span>
                        {current.links.map((k) => (
                          <button key={k} type="button" onClick={() => setPicked(k)}
                            className="rounded-full bg-ds-act-soft px-2.5 py-0.5 text-[13px] font-medium text-ds-act hover:underline">{nameOf(k)}</button>
                        ))}
                      </span>
                    )}
                    {pointedAtBy.length > 0 && (
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-ds-ink-2">Used in</span>
                        {pointedAtBy.map((k) => (
                          <button key={k} type="button" onClick={() => setPicked(k)}
                            className="rounded-full bg-ds-paper px-2.5 py-0.5 text-[13px] font-medium text-ds-ink ring-1 ring-ds-line hover:ring-ds-ink-3">{nameOf(k)}</button>
                        ))}
                      </span>
                    )}
                  </div>
                )}
              </section>
            )}
            {current && <Explore orgId={orgId} record={current}
              canWrite={!!overview?.me?.can_write && app?.kind !== "source"} />}
          </div>
        </div>
      )}
    </StudioPage>
  );
}

export default function DataStudioData({ params }: { params: Promise<{ orgId: string }> }) {
  const { orgId } = use(params);
  return <YourData orgId={orgId} />;
}

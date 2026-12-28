"use client";
// A Data Studio board or report opened by its link (spec §4.3) — no sign-in.
// Shows the cut it was made to show; asks for a password or an emailed code when it was made to.
// A link that may be changed ("edit") can be filtered, and its tiles clicked to filter or drill down
// (plan 2026-12-22-data-studio-beyond.md part B); its cut holds through all of it, and the records behind a number
// are never shown, because a link shares its owner's numbers. A fixed-view link stays as it was made.

import { use, useCallback, useEffect, useRef, useState } from "react";
import { Download, Loader2, LockKeyhole } from "lucide-react";
import { BoardGrid } from "@/components/data-studio/BoardGrid";
import { filterFor, FORMATS, type BoardFilter, type BoardLook, type DrillStep, type RunResult, type Tile } from "@/lib/data-studio";
import type { Picked } from "@/components/data-studio/charts";
import { atOf, DrillView, PickBar } from "@/components/data-studio/Drill";
import { FilterBar } from "@/components/data-studio/FilterBar";
import { themeStyle } from "@/components/data-studio/BoardLook";
import { Badge, btn, Busy, field, Label, Notice } from "@/components/data-studio/kit";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

type About = { name: string; kind: string; mode: string; allow_export: boolean; needs: { password: boolean; email_domain: string | null }; cut_label: string };

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API}/api/studio-links/${path}`, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) {
    let msg = "This link could not be opened.";
    try { msg = (await res.json()).detail ?? msg; } catch { /* keep the words */ }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

function Opened({ token }: { token: string }) {
  const [about, setAbout] = useState<About | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [data, setData] = useState<(RunResult & { name: string; mode?: string; layout?: BoardLook | null }) | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState<string | null>(null);
  // what a changeable link's viewer has set: null is the link as it was made
  const [filters, setFilters] = useState<BoardFilter[] | null>(null);
  const [period, setPeriod] = useState<string | null>(null);
  const [updating, setUpdating] = useState(false);
  const [picked, setPicked] = useState<{ tile: Tile; p: Picked } | null>(null);
  const [drill, setDrill] = useState<{ tile: Tile; steps: DrillStep[] } | null>(null);
  const [drilled, setDrilled] = useState<{ tile?: Tile; error?: string; loading: boolean }>({ loading: false });
  const asked = useRef(0);                      // only the latest answer is drawn when filters change quickly

  useEffect(() => { call<About>(token).then(setAbout, (e) => setError(e.message)); }, [token]);
  const who = useCallback(() => ({ password: password || null, email: email || null, code: code || null }), [password, email, code]);
  const open = useCallback(async () => {
    setBusy(true); setError(null);
    try { setData(await call(`${token}/open`, who())); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }, [token, who]);
  const changeable = data?.mode === "edit";
  // a filter or period set on a changeable link answers again under them
  useEffect(() => {
    if (!changeable || (filters === null && period === null)) return;
    const n = ++asked.current;
    setUpdating(true);
    call<typeof data>(`${token}/open`, { ...who(), filters: filters ?? undefined, period: period ?? undefined })
      .then((d) => { if (n === asked.current) { setData(d); setError(null); } })
      .catch((e: Error) => { if (n === asked.current) setError(e.message); })
      .finally(() => { if (n === asked.current) setUpdating(false); });
  }, [filters, period]);  // eslint-disable-line react-hooks/exhaustive-deps
  // a drill answers that one tile, under the same filters
  useEffect(() => {
    if (!drill) return;
    setDrilled({ loading: true });
    call<RunResult>(`${token}/open`, { ...who(), filters: filters ?? undefined, period: period ?? undefined, drill: { tile: drill.tile.id, steps: drill.steps } })
      .then((r) => setDrilled({ tile: r.tiles[0], loading: false }))
      .catch((e: Error) => setDrilled({ error: e.message, loading: false }));
  }, [drill]);  // eslint-disable-line react-hooks/exhaustive-deps
  const current = filters ?? data?.filters ?? [];
  useEffect(() => { if (about && !about.needs.password && !about.needs.email_domain) open(); }, [about]);  // eslint-disable-line react-hooks/exhaustive-deps

  const exportAs = async (format: string) => {
    setExporting(format);
    try {
      const res = await fetch(`${API}/api/studio-links/${token}/export`, { method: "POST", headers: { "Content-Type": "application/json" },
        // a changeable link's file is what is on screen: its filters and period
        body: JSON.stringify({ format, ...who(), ...(changeable ? { filters: filters ?? undefined, period: period ?? undefined } : {}) }) });
      if (!res.ok) { setError("The file could not be made. Try again in a moment."); return; }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url; a.download = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || `export.${format}`;
      a.click(); setTimeout(() => URL.revokeObjectURL(url), 2000);
    } finally { setExporting(null); }
  };

  const locked = about && !data && (about.needs.password || about.needs.email_domain);
  return (
    <main className="min-h-screen bg-ds-wash px-5 py-10 text-ds-ink lg:px-10">
      <div className="mx-auto max-w-6xl space-y-8">
        {error && !about && (
          <div className="mx-auto max-w-md space-y-2 rounded-2xl border border-ds-line bg-ds-paper p-8 text-center">
            <p className="text-lg font-semibold">This link can’t be opened</p>
            <p className="text-sm text-ds-ink-2">{error} If you need it, ask whoever sent it for a new one.</p>
          </div>
        )}
        {locked && (
          <form onSubmit={(e) => { e.preventDefault(); open(); }} className="ds-rise mx-auto max-w-sm space-y-5 rounded-2xl border border-ds-line bg-ds-paper p-7">
            <div className="space-y-2">
              <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-ds-act-soft text-ds-act"><LockKeyhole className="h-5 w-5" aria-hidden="true" /></span>
              <h1 className="text-xl font-semibold">{about!.name}</h1>
              <p className="text-sm text-ds-ink-2">Whoever shared this asked for {about!.needs.password && about!.needs.email_domain ? "a password and your work email" : about!.needs.password ? "a password" : "your work email"} first.</p>
            </div>
            {about!.needs.password && <Label text="Password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} className={field} autoComplete="current-password" /></Label>}
            {about!.needs.email_domain && (
              <div className="space-y-3">
                <Label text={`Your @${about!.needs.email_domain} address`}><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} className={field} autoComplete="email" /></Label>
                {!sent ? (
                  <button type="button" disabled={!email.includes("@")} onClick={async () => { try { await call(`${token}/code`, { email }); setSent(true); setError(null); } catch (e) { setError((e as Error).message); } }}
                    className={btn("secondary", "sm")}>Email me a code</button>
                ) : <Label text="The code we emailed you"><input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" className={field} /></Label>}
              </div>
            )}
            <button type="submit" disabled={busy} className={`${btn("primary")} w-full`}><Busy on={busy} />Open it</button>
            {error && <Notice tone="bad">{error}</Notice>}
          </form>
        )}
        {about && !data && !locked && !error && (
          <div className="flex items-center justify-center gap-2 py-20 text-sm text-ds-ink-2"><Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />Opening {about.name}…</div>
        )}
        {about && !data && !locked && error && <Notice tone="bad">{error}</Notice>}
        {data && (
          <>
            <header className="flex flex-wrap items-end justify-between gap-4">
              <div className="space-y-2">
                <p className="text-[13px] text-ds-ink-3">Shared with you from Forge Data Studio</p>
                <h1 className="text-[30px] font-semibold leading-tight tracking-[-0.02em]">{data.name}</h1>
                <div className="flex flex-wrap items-center gap-2 text-[13px] text-ds-ink-2">
                  {about?.cut_label && about.cut_label !== "All of it" && <Badge tone="info">{about.cut_label}</Badge>}
                  <span>{data.fresh}</span>
                </div>
              </div>
              {about?.allow_export && (
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-[13px] text-ds-ink-2">Download</span>
                  {FORMATS.map((f) => (
                    <button key={f.id} type="button" title={f.about} disabled={!!exporting} onClick={() => exportAs(f.id)}
                      className="inline-flex items-center gap-1.5 rounded-full border border-ds-line bg-ds-paper px-3 py-1 text-[13px] text-ds-ink hover:border-ds-act disabled:opacity-60">
                      {exporting === f.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <Download className="h-3.5 w-3.5 text-ds-ink-3" aria-hidden="true" />}{f.name}
                    </button>
                  ))}
                </div>
              )}
            </header>
            {error && <Notice tone="bad">{error}</Notice>}
            {changeable && (
              <FilterBar options={data.filter_options ?? []} filters={current} period={period ?? data.period ?? "all"} onPeriod={setPeriod}
                onFilters={setFilters} status={updating ? "Updating…" : `Click any bar or row to filter by it or drill in.${about?.cut_label && about.cut_label !== "All of it" ? ` Everything stays within ${about.cut_label}.` : ""}`} />
            )}
            {(data.notes ?? []).map((n) => <Notice key={n} tone="info">{n}</Notice>)}
            {picked && changeable && (
              <PickBar picked={picked.p} columns={picked.tile.columns ?? []} recordsOk={false} onClose={() => setPicked(null)}
                filterLabel={about?.kind === "report" ? "Keep only this" : "Filter the board by it"}
                onFilter={filterFor(picked.p.column, picked.p.value) ? () => {
                  const f = filterFor(picked.p.column, picked.p.value)!;
                  setFilters([...current.filter((x) => x.label !== f.label), f]); setPicked(null);
                } : undefined}
                choices={picked.tile.drill}
            onDrill={(to, by) => { setDrill({ tile: picked.tile, steps: [{ at: atOf(picked.p), to, ...(by ? { by } : {}) }] }); setPicked(null); }} />
            )}
            <div style={themeStyle(data.layout?.theme)}>
              <BoardGrid tiles={data.tiles} layout={data.layout?.layout} density={data.layout?.density} pages={data.layout?.pages} sections
                onPick={changeable ? (tile, p) => setPicked({ tile, p }) : undefined} />
            </div>
            {drill && (
              <DrillView title={drill.tile.title ?? "Drilled"} said={drilled.tile?.drilled} columns={drilled.tile?.columns} rows={drilled.tile?.rows}
                chart={drilled.tile?.chart} map={drilled.tile?.map} matrix={drilled.tile?.matrix} choices={drilled.tile?.drill} loading={drilled.loading} error={drilled.error ? new Error(drilled.error) : null}
                depth={drill.steps.length} recordsOk={false}
                onDrill={(at, to, by) => setDrill({ ...drill, steps: [...drill.steps, { at, to, ...(by ? { by } : {}) }] })}
                onBack={() => setDrill(drill.steps.length > 1 ? { ...drill, steps: drill.steps.slice(0, -1) } : null)}
                onClose={() => setDrill(null)} />
            )}
          </>
        )}
      </div>
    </main>
  );
}

export default function LinkPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  return <Opened token={token} />;
}

"use client";
// "Alert me": watch one number — a report's, a board tile's or a Term's — and be told when it crosses a line, moves
// against the previous period, or stops getting new data. It is worked out as you, on the rows you may see; telling
// other people needs you to be able to edit what it is on, since they read the number as you see it.

import { useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { studio2 } from "@/lib/data-studio";
import { btn, Busy, Dialog, field, Label, Notice, pick } from "@/components/data-studio/kit";

type Measure = { key: string; label?: string; aggregation?: string; field?: string | null; term?: string };
type Tile = { id: string; kind?: string; title?: string; query?: { measures?: Measure[] } };

export function AlertMe({ orgId, item, onClose }: {
  orgId: string;
  item: { id: string; kind: string; name: string; body?: any };
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const tiles: Tile[] = item.kind === "board" ? (item.body?.tiles ?? []).filter((t: Tile) => t.kind !== "text" && t.query) : [];
  const [tile, setTile] = useState<string>(tiles[0]?.id ?? "");
  const measures: Measure[] = useMemo(() => {
    if (item.kind === "board") return tiles.find((t) => t.id === tile)?.query?.measures ?? [];
    if (item.kind === "report") return item.body?.query?.measures ?? [];
    return [];
  }, [item, tile, tiles]);
  const [measure, setMeasure] = useState<string>("");
  const [kind, setKind] = useState<"above" | "below" | "change" | "stale">("above");
  const [value, setValue] = useState("");
  const [check, setCheck] = useState<"after_copy" | "hourly" | "daily">("after_copy");
  const [hour, setHour] = useState(8);
  const [repeat, setRepeat] = useState<"once" | "every">("once");
  const [email, setEmail] = useState(true);
  const [others, setOthers] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const { data: channels } = useQuery({ queryKey: ["studio-channels", orgId], queryFn: () => studio2.channels(orgId) });
  const make = useMutation({
    mutationFn: () => studio2.addAlert(orgId, item.id, {
      tile: tile || undefined, measure: (measures.length > 1 ? measure : measures[0]?.key) || undefined,
      when: kind === "change" ? { kind, percent: Number(value) } : kind === "stale" ? { kind, hours: Number(value) } : { kind, value: Number(value) },
      check, every: check === "daily" ? { hour, minute: 0, tz: Intl.DateTimeFormat().resolvedOptions().timeZone } : undefined,
      repeat, email, channels: chosen,
      recipients: others.split(/[,\s]+/).map((e) => e.trim()).filter((e) => e.includes("@")),
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["studio-alerts", orgId] }),
  });
  const unit = kind === "change" ? "%" : kind === "stale" ? "hours" : "";
  const ready = value.trim() !== "" && Number.isFinite(Number(value)) && (measures.length <= 1 || measure);
  return (
    <Dialog title="Alert me" onClose={onClose}
      footer={make.isSuccess ? (
        <>
          <Link href={`/org/${orgId}/data-studio/alerts`} className={btn("secondary")}>See alerts</Link>
          <button type="button" className={btn("primary")} onClick={onClose}>Done</button>
        </>
      ) : (
        <>
          <button type="button" className={btn("quiet")} onClick={onClose}>Cancel</button>
          <button type="button" className={btn("primary")} disabled={!ready || make.isPending} onClick={() => make.mutate()}>
            <Busy on={make.isPending}>Make the alert</Busy>
          </button>
        </>
      )}>
      {make.isSuccess ? (
        <Notice tone="good">“{make.data.name}” is watched {make.data.words}. {make.data.check}.</Notice>
      ) : (
        <>
          {tiles.length > 0 && (
            <Label text="Which tile">
              <select className={pick} value={tile} onChange={(e) => { setTile(e.target.value); setMeasure(""); }}>
                {tiles.map((t) => <option key={t.id} value={t.id}>{t.title || "Untitled tile"}</option>)}
              </select>
            </Label>
          )}
          {measures.length > 1 && (
            <Label text="Which number">
              <select className={pick} value={measure} onChange={(e) => setMeasure(e.target.value)}>
                <option value="">Pick one…</option>
                {measures.map((m) => <option key={m.key} value={m.key}>{m.label || m.term || `${m.aggregation} ${m.field ?? ""}`.trim()}</option>)}
              </select>
            </Label>
          )}
          <div className="grid grid-cols-[1fr_8rem] gap-3">
            <Label text="Tell me when it">
              <select className={pick} value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
                <option value="above">goes above</option>
                <option value="below">goes below</option>
                <option value="change">changes against the previous period by more than</option>
                <option value="stale">gets no new record for</option>
              </select>
            </Label>
            <Label text={unit ? `Value (${unit})` : "Value"}>
              <input className={field} inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} />
            </Label>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Label text="Check it">
              <select className={pick} value={check} onChange={(e) => setCheck(e.target.value as typeof check)}>
                <option value="after_copy">after each copy of the data</option>
                <option value="hourly">every hour</option>
                <option value="daily">every day</option>
              </select>
            </Label>
            {check === "daily" ? (
              <Label text="At">
                <select className={pick} value={hour} onChange={(e) => setHour(Number(e.target.value))}>
                  {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
                </select>
              </Label>
            ) : (
              <Label text="Tell">
                <select className={pick} value={repeat} onChange={(e) => setRepeat(e.target.value as typeof repeat)}>
                  <option value="once">once, until it is back to normal</option>
                  <option value="every">at every check while it is true</option>
                </select>
              </Label>
            )}
          </div>
          <Label text="Also tell" hint="Email addresses. Leave empty to tell only you. Telling others needs you to be able to edit this.">
            <input className={field} value={others} placeholder="name@company.com" onChange={(e) => setOthers(e.target.value)} />
          </Label>
          <label className="flex items-center gap-2 text-sm text-ds-ink">
            <input type="checkbox" checked={email} onChange={(e) => setEmail(e.target.checked)} />By email too (always in the app)
          </label>
          {(channels ?? []).length > 0 && (
            <fieldset className="space-y-1.5">
              <legend className="text-[13px] font-medium text-ds-ink-2">Post in a channel</legend>
              {channels!.map((c) => (
                <label key={c.id} className="flex items-center gap-2 text-sm text-ds-ink">
                  <input type="checkbox" disabled={!c.ready} checked={chosen.includes(c.id)}
                    onChange={(e) => setChosen(e.target.checked ? [...chosen, c.id] : chosen.filter((x) => x !== c.id))} />
                  {c.label} <span className="text-ds-ink-3">({c.kind === "teams_channel" ? "Teams" : "Slack"}{c.ready ? "" : ", no address yet"})</span>
                </label>
              ))}
            </fieldset>
          )}
          {make.isError && <Notice tone="bad">{(make.error as any)?.message ?? "The alert could not be made."}</Notice>}
        </>
      )}
    </Dialog>
  );
}

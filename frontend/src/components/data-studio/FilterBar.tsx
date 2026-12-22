"use client";
// A board's filter bar (plan 2026-12-22-data-studio-beyond.md part C): each field offered as the filter it takes —
// a pick from its choices, yes/no, a range of numbers or dates, a search in words. Choices and yes/no are on the bar
// at once; the rest are added from "More filters". A click on a tile adds its filter here too.

import { useEffect, useState } from "react";
import { Plus, X } from "lucide-react";
import { show, WINDOWS, type BoardFilter, type FilterOption } from "@/lib/data-studio";

export function FilterBar({ options, filters, period, onFilters, onPeriod, status }: {
  options: FilterOption[]; filters: BoardFilter[]; period: string; onFilters: (f: BoardFilter[]) => void;
  onPeriod: (p: string) => void; status: string;
}) {
  const [adding, setAdding] = useState<string[]>([]);            // fields added from "More filters", not yet set
  const byLabel = new Map(options.map((o) => [o.label, o]));
  const put = (label: string, f: BoardFilter | null) => {
    const rest = filters.filter((x) => x.label !== label);
    onFilters(f ? [...rest, f] : rest);
    if (!f) setAdding((a) => a.filter((x) => x !== label));
  };
  const picked = (label: string) => filters.find((f) => f.label === label);
  // a shown pick takes a plain value; anything else (a range, a search, a click on a field not on the bar) is a chip
  const chips = Array.from(new Set([
    ...filters.filter((f) => { const o = byLabel.get(f.label); return !o || !o.shown || (f.op && f.op !== "is"); }).map((f) => f.label),
    ...adding,
  ]));
  const more = options.filter((o) => !o.shown && !chips.includes(o.label));
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filters for every tile">
      <Pill label="Period" value={period} onChange={onPeriod} options={WINDOWS.map((w) => ({ value: w.id, label: w.label }))} />
      {options.filter((o) => o.shown).map((o) => {
        const f = picked(o.label);
        if (f && f.op && f.op !== "is") return null;
        const value = f ? String(f.value ?? "") : "";
        return o.kind === "flag" ? (
          <Pill key={o.label} label={o.label} value={value} onChange={(v) => put(o.label, v ? { label: o.label, value: v } : null)}
            options={[{ value: "", label: "All" }, { value: "yes", label: "Yes" }, { value: "no", label: "No" }]} />
        ) : (
          <Pill key={o.label} label={o.label} value={value} onChange={(v) => put(o.label, v ? { label: o.label, value: v } : null)}
            options={[{ value: "", label: "All" }, ...o.choices.map((c) => ({ value: c, label: show(c, "choice") })),
              ...(value && !o.choices.includes(value) ? [{ value, label: value }] : [])]} />
        );
      })}
      {chips.map((label) => <Chip key={label} label={label} option={byLabel.get(label)} filter={picked(label)} onChange={(f) => put(label, f)} />)}
      {more.length > 0 && (
        <label className="relative inline-flex items-center gap-1 rounded-full py-1.5 pl-3 pr-3 text-[13px] text-ds-act ring-1 ring-inset ring-ds-line hover:ring-ds-act">
          <Plus className="h-3.5 w-3.5" aria-hidden="true" /><span className="font-medium">More filters</span>
          <select aria-label="Add a filter" value="" onChange={(e) => e.target.value && setAdding((a) => [...a, e.target.value])} className="absolute inset-0 cursor-pointer opacity-0">
            <option value="">Add a filter…</option>
            {more.map((o) => <option key={o.label} value={o.label}>{o.label} ({KIND_WORDS[o.kind]})</option>)}
          </select>
        </label>
      )}
      <span className="text-[13px] text-ds-ink-3">{status}</span>
    </div>
  );
}

const KIND_WORDS: Record<FilterOption["kind"], string> = { choice: "pick", flag: "yes or no", number: "a range", date: "dates", text: "search" };

/** A filter that reads as "Status: All ▾". */
export function Pill({ label, value, options, onChange }: {
  label: string; value: string; options: { value: string; label: string }[]; onChange: (v: string) => void;
}) {
  const on = value !== "" && value !== "all";
  return (
    <label className={`relative inline-flex items-center gap-1 rounded-full py-1.5 pl-3.5 pr-3 text-[13px] ring-1 ring-inset transition-colors ${on ? "bg-ds-act-soft text-ds-ink ring-ds-act/30" : "bg-ds-paper text-ds-ink-2 ring-ds-line hover:ring-ds-ink-3"}`}>
      <span>{label}:</span>
      <span className="font-semibold text-ds-ink">{options.find((o) => o.value === value)?.label ?? "All"}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} className="absolute inset-0 cursor-pointer opacity-0">
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}

const box = "h-7 rounded-md border border-ds-line bg-ds-paper px-2 text-[13px] tabular-nums text-ds-ink focus:outline-none focus-visible:ring-2 focus-visible:ring-ds-act";

/** A range, a search, or a value a click picked: set in place, kept when the box is left or Enter is pressed. */
function Chip({ label, option, filter, onChange }: { label: string; option?: FilterOption; filter?: BoardFilter; onChange: (f: BoardFilter | null) => void }) {
  const kind = option?.kind ?? "text";
  const range = Array.isArray(filter?.value) ? (filter!.value as unknown[]) : filter?.op === "gte" ? [filter.value, null] : filter?.op === "lte" ? [null, filter.value] : [null, null];
  const [lo, setLo] = useState(String(range[0] ?? ""));
  const [hi, setHi] = useState(String(range[1] ?? ""));
  const [words, setWords] = useState(filter?.op === "contains" ? String(filter.value ?? "") : "");
  useEffect(() => { setLo(String(range[0] ?? "")); setHi(String(range[1] ?? "")); }, [JSON.stringify(filter?.value)]);  // eslint-disable-line react-hooks/exhaustive-deps
  const keep = () => {
    if (kind === "number" || kind === "date") {
      const a = lo.trim() || null, b = hi.trim() || null;
      onChange(a || b ? { label, op: "between", value: [kind === "number" && a ? Number(a) : a, kind === "number" && b ? Number(b) : b] } : null);
    } else onChange(words.trim() ? { label, op: "contains", value: words.trim() } : null);
  };
  const enter = (e: React.KeyboardEvent) => { if (e.key === "Enter") keep(); };
  const picked = filter && (!filter.op || filter.op === "is" || filter.op === "in");
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-ds-act-soft py-1 pl-3.5 pr-1.5 text-[13px] text-ds-ink ring-1 ring-inset ring-ds-act/30">
      <span>{label}</span>
      {picked ? <span className="font-semibold">is {Array.isArray(filter.value) ? (filter.value as unknown[]).map((v) => show(v, "choice")).join(", ") : show(filter.value, "choice")}</span>
        : kind === "number" || kind === "date" ? (<>
          <span className="text-ds-ink-2">from</span>
          <input aria-label={`${label} from`} type={kind === "date" ? "date" : "number"} value={lo} onChange={(e) => setLo(e.target.value)} onBlur={keep} onKeyDown={enter} className={`${box} w-32`} />
          <span className="text-ds-ink-2">to</span>
          <input aria-label={`${label} to`} type={kind === "date" ? "date" : "number"} value={hi} onChange={(e) => setHi(e.target.value)} onBlur={keep} onKeyDown={enter} className={`${box} w-32`} />
        </>) : (<>
          <span className="text-ds-ink-2">has</span>
          <input aria-label={`${label} has`} value={words} placeholder="words" onChange={(e) => setWords(e.target.value)} onBlur={keep} onKeyDown={enter} className={`${box} w-36`} />
        </>)}
      <button type="button" aria-label={`Take off the ${label} filter`} onClick={() => onChange(null)} className="rounded-full p-1 text-ds-ink-3 hover:bg-ds-paper hover:text-ds-ink">
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </span>
  );
}

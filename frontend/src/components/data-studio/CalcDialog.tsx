"use client";
// A calculation: a new column worked out from others. Typed as a formula — fields
// and functions clicked in — or described in words and written by the AI; either
// way it is checked as it is typed and tried on a few rows before it is added.

import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Sparkles } from "lucide-react";
import { ApiError } from "@/lib/api";
import { show, studio2, type FieldKind } from "@/lib/data-studio";
import { btn, Busy, Dialog, field, Label, Notice } from "@/components/data-studio/kit";

export type Calc = { key: string; label: string; expression: string; kind?: string };
type Item = { name: string; label: string; kind: string };

const KIND_WORDS: Record<string, string> = { number: "a number", text: "text", date: "a date", flag: "yes or no" };

export function CalcDialog({ orgId, record, fields, calcs, editing, keyFor, onSave, onClose }: {
  orgId: string; record: string; fields: Item[]; calcs: Calc[]; editing: Calc | null; keyFor: () => string;
  onSave: (c: Calc) => void; onClose: () => void;
}) {
  const [label, setLabel] = useState(editing?.label ?? "");
  const [expression, setExpression] = useState(editing?.expression ?? "");
  const [words, setWords] = useState("");
  const [group, setGroup] = useState("Numbers");
  const box = useRef<HTMLTextAreaElement>(null);
  const others = useMemo(() => calcs.filter((c) => c.key !== editing?.key), [calcs, editing]);
  const { data: catalogue } = useQuery({ queryKey: ["studio-functions", orgId], queryFn: () => studio2.functions(orgId), staleTime: Infinity });

  // checked as it is typed, a moment after the last key
  const [checked, setChecked] = useState<{ ok: boolean; kind?: string; sample?: unknown[]; message?: string } | null>(null);
  const check = useMutation({
    mutationFn: (expr: string) => studio2.checkFormula(orgId, { record, label, expression: expr, calcs: others }),
    onSuccess: (r) => setChecked({ ok: true, kind: r.kind, sample: r.sample }),
    onError: (e) => setChecked({ ok: false, message: e instanceof ApiError ? e.message : "That formula can’t be worked out." }),
  });
  useEffect(() => {
    if (!expression.trim()) { setChecked(null); return; }
    const t = setTimeout(() => check.mutate(expression), 450);
    return () => clearTimeout(t);
  }, [expression]);  // eslint-disable-line react-hooks/exhaustive-deps

  const fromWords = useMutation({
    mutationFn: () => studio2.formulaWords(orgId, { record, words, calcs: others }),
    onSuccess: (r) => { setExpression(r.expression); if (!label.trim()) setLabel(r.label); setChecked({ ok: true, kind: r.kind, sample: r.sample }); },
  });

  const insert = (text: string) => {
    const el = box.current;
    if (!el) { setExpression(expression + text); return; }
    const a = el.selectionStart ?? expression.length, b = el.selectionEnd ?? expression.length;
    const next = expression.slice(0, a) + text + expression.slice(b);
    setExpression(next);
    requestAnimationFrame(() => { el.focus(); const at = a + text.length - (text.endsWith("()") ? 1 : 0); el.setSelectionRange(at, at); });
  };
  const groups = Array.from(new Set((catalogue?.functions ?? []).map((f) => f.group)));
  const ready = checked?.ok && label.trim() && expression.trim() && !check.isPending;

  return (
    <Dialog title={editing ? `Change “${editing.label}”` : "A new calculation"} onClose={onClose} width="max-w-3xl"
      footer={<>
        <button type="button" onClick={onClose} className={btn("quiet")}>Cancel</button>
        <button type="button" disabled={!ready} className={btn("primary")}
          onClick={() => onSave({ key: editing?.key ?? keyFor(), label: label.trim(), expression: expression.trim(), kind: checked?.kind })}>
          {editing ? "Save the calculation" : "Add to the report"}
        </button>
      </>}>
      <form onSubmit={(e) => { e.preventDefault(); if (words.trim()) fromWords.mutate(); }}
        className="flex items-center gap-2 rounded-xl bg-ds-act-soft/60 p-1.5 pl-3 ring-1 ring-inset ring-ds-act/20">
        <Sparkles className="h-4 w-4 shrink-0 text-ds-act" aria-hidden="true" />
        <label htmlFor="calc-words" className="sr-only">Describe the calculation</label>
        <input id="calc-words" value={words} onChange={(e) => setWords(e.target.value)} autoComplete="off"
          placeholder="Say it in words: the payout with 20% tax, days from filed to paid…"
          className="h-9 min-w-0 flex-1 bg-transparent text-sm text-ds-ink outline-none placeholder:text-ds-ink-3" />
        <button type="submit" disabled={fromWords.isPending || !words.trim()} className={btn("secondary", "sm")}><Busy on={fromWords.isPending} />Write it for me</button>
      </form>
      {fromWords.isError && <Notice tone="warn">{fromWords.error instanceof ApiError ? fromWords.error.message : "That couldn’t be written as a calculation."}</Notice>}

      <div className="grid gap-5 md:grid-cols-[minmax(0,1fr)_240px]">
        <div className="space-y-4">
          <Label text="Name of the new column">
            <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={60} placeholder="Payout with tax" className={field} />
          </Label>
          <Label text="Formula" hint='Fields go in square brackets, text in double quotes: IF([Payout] > 1000, "Large", "Small")'>
            <textarea ref={box} value={expression} onChange={(e) => setExpression(e.target.value)} rows={3} spellCheck={false}
              placeholder="[Payout] * 1.2" className={`${field} font-mono text-[13px] leading-relaxed`} />
          </Label>
          <div aria-live="polite" className="min-h-[52px]">
            {check.isPending ? <p className="text-[13px] text-ds-ink-3">Checking…</p>
              : checked?.ok ? (
                <div className="space-y-1.5 rounded-xl bg-ds-good-soft p-3">
                  <p className="flex items-center gap-1.5 text-[13px] font-medium text-ds-good"><CheckCircle2 className="h-4 w-4" aria-hidden="true" />Works. Each row gets {KIND_WORDS[checked.kind ?? "text"] ?? "a value"}.</p>
                  {!!checked.sample?.length && (
                    <p className="flex flex-wrap gap-1.5 text-[13px]">
                      <span className="text-ds-ink-2">First rows:</span>
                      {checked.sample.slice(0, 6).map((v, i) => (
                        <span key={i} className="rounded-md bg-ds-paper px-1.5 py-0.5 tabular-nums text-ds-ink ring-1 ring-ds-line">
                          {show(v, (checked.kind === "flag" ? "flag" : checked.kind === "date" ? "date" : checked.kind === "number" ? "number" : "text") as FieldKind)}
                        </span>
                      ))}
                    </p>
                  )}
                </div>
              ) : checked ? <Notice tone="warn">{checked.message}</Notice> : null}
          </div>
        </div>
        <div className="space-y-4">
          <div>
            <p className="mb-1.5 text-[13px] font-medium text-ds-ink-2">Fields (click to add)</p>
            <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
              {[...fields, ...others.map((c) => ({ name: c.key, label: c.label, kind: c.kind ?? "text" }))].map((f) => (
                <button key={f.name} type="button" onClick={() => insert(`[${f.label}]`)}
                  className="rounded-md bg-ds-wash px-2 py-0.5 text-[12px] text-ds-ink ring-1 ring-inset ring-ds-line hover:ring-ds-act">{f.label}</button>
              ))}
            </div>
          </div>
          <div>
            <div role="tablist" aria-label="Functions" className="mb-1.5 flex flex-wrap gap-1">
              {groups.map((g) => (
                <button key={g} type="button" role="tab" aria-selected={group === g} onClick={() => setGroup(g)}
                  className={`rounded-md px-2 py-0.5 text-[12px] font-medium ${group === g ? "bg-ds-ink text-ds-paper" : "text-ds-ink-2 hover:text-ds-ink"}`}>{g}</button>
              ))}
            </div>
            <ul className="max-h-48 space-y-0.5 overflow-y-auto">
              {(catalogue?.functions ?? []).filter((f) => f.group === group).map((f) => (
                <li key={f.name}>
                  <button type="button" onClick={() => insert(f.name === "TODAY" ? "TODAY()" : `${f.name}(`)} title={f.example}
                    className="w-full rounded-md px-2 py-1 text-left hover:bg-ds-wash">
                    <span className="block font-mono text-[12px] font-semibold text-ds-act">{f.usage}</span>
                    <span className="block text-[12px] leading-snug text-ds-ink-2">{f.about}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </Dialog>
  );
}

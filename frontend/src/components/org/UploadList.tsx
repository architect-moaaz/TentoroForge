"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { FileUp, Loader2, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { FormError } from "./FormError";

export type ListKind = "people" | "departments" | "teams" | "roles" | "groups";

interface Problem { field: string; message: string; stops: boolean; use: string | null }
export interface ReviewRow {
  values: Record<string, string>;
  action: "add" | "change" | "same";
  changes: Record<string, string>;
  problems: Problem[];
}
interface Row extends ReviewRow { key: number; line: number; picked: boolean }
interface ReadAnswer { fields: string[]; taken: Record<string, string>; unused: string[]; rows: (ReviewRow & { line: number })[] }

const ONE: Record<ListKind, string> = { people: "person", departments: "department", teams: "team", roles: "role", groups: "group" };
const LABELS: Record<string, string> = {
  first_name: "First name", last_name: "Last name", email: "Email", employee_id: "Employee ID", title: "Title", department: "Department",
  team: "Team", manager: "Reports to", name: "Name", description: "Description", parent: "Part of", members: "Members (emails)",
};
const label = (kind: ListKind, f: string) => (f === "head" ? (kind === "teams" ? "Lead" : "Head") : LABELS[f] ?? f);
const EXAMPLES: Record<ListKind, string> = {
  people: "name, email, employee ID, title, department, team, reports to", departments: "name, description, part of, head",
  teams: "name, description, department, lead", roles: "name, description", groups: "name, description, members",
};
export const ACCEPT = ".xlsx,.xlsm,.csv,.tsv,.txt,.json";
const PER_PAGE = 50;
const count = (n: number, kind: ListKind) => `${n.toLocaleString()} ${n === 1 ? ONE[kind] : kind}`;

/**
 * A FILE BECOMES A LIST AN ADMIN APPROVES. Drop one anywhere on the page, or
 * choose it: the server reads it, and each row is shown with what saving would
 * do. Rows can be changed, left out or taken off; nothing is saved until the
 * button at the bottom is pressed, and then all the ticked rows or none.
 */
export function UploadList({ orgId, kind, big = false }: { orgId: string; kind: ListKind; big?: boolean }) {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [fileName, setFileName] = useState("");
  const [answer, setAnswer] = useState<Omit<ReadAnswer, "rows"> | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [onlyProblems, setOnlyProblems] = useState(false);
  const [page, setPage] = useState(0);
  const [saving, setSaving] = useState(false);
  const edited = useRef(false);
  const base = `/api/orgs/${orgId}/import/${kind}`;

  const readFile = useCallback(async (files: FileList | null | undefined) => {
    if (!files?.length) return;
    if (files.length > 1) { setError(new Error("Upload one file at a time.")); return; }
    setReading(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("file", files[0]);
      const got = await api.upload<ReadAnswer>(`${base}/read`, form);
      setAnswer(got);
      setFileName(files[0].name);
      setOnlyProblems(false);
      setPage(0);
      // What is there already needs nothing; the rest is ticked for the admin to look over.
      setRows(got.rows.map((r, key) => ({ ...r, key, picked: r.action !== "same" })));
    } catch (e) { setError(e); }
    finally {
      setReading(false);
      if (input.current) input.current.value = "";
    }
  }, [base]);

  // ANYWHERE ON THE PAGE is the drop zone: a file let go beside a small box was opened by the browser instead, and the page was gone.
  const busy = !!answer || reading;
  useEffect(() => {
    let depth = 0;
    const file = (e: DragEvent) => Array.from(e.dataTransfer?.types ?? []).includes("Files");
    const enter = (e: DragEvent) => { if (file(e)) { depth += 1; if (!busy) setOver(true); } };
    const leave = (e: DragEvent) => { if (file(e)) { depth = Math.max(0, depth - 1); if (!depth) setOver(false); } };
    const move = (e: DragEvent) => { if (file(e)) e.preventDefault(); };
    const drop = (e: DragEvent) => {
      if (!file(e)) return;
      e.preventDefault();
      depth = 0;
      setOver(false);
      if (!busy) void readFile(e.dataTransfer?.files);
    };
    window.addEventListener("dragenter", enter); window.addEventListener("dragleave", leave);
    window.addEventListener("dragover", move); window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter); window.removeEventListener("dragleave", leave);
      window.removeEventListener("dragover", move); window.removeEventListener("drop", drop);
    };
  }, [busy, readFile]);

  // After a change the ticked rows are looked at again together: one row's email can clash with another's.
  const asked = useRef(0);
  const recheck = useCallback(async (now: Row[]) => {
    const mine = ++asked.current;
    const sent = now.filter((r) => r.picked);
    if (!sent.length) return;
    try {
      const got = await api.post<{ rows: ReviewRow[] }>(`${base}/check`, { rows: sent.map((r) => r.values) });
      if (mine !== asked.current) return;              // a later change asked again
      const by = new Map(sent.map((r, i) => [r.key, got.rows[i]]));
      // The cells keep what was typed; only what is said of them changes.
      setRows((all) => all.map((r) => { const c = by.get(r.key); return c ? { ...r, action: c.action, changes: c.changes, problems: c.problems } : r; }));
      setError(null);
    } catch (e) { if (mine === asked.current) setError(e); }
  }, [base]);
  const put = (next: Row[], look = true) => { setRows(next); if (look) void recheck(next); };
  const edit = (key: number, field: string, value: string) => rows.map((r) => (r.key === key ? { ...r, values: { ...r.values, [field]: value }, picked: true } : r));

  const close = () => { asked.current += 1; setAnswer(null); setRows([]); setError(null); };
  const picked = rows.filter((r) => r.picked);
  const stops = (r: Row) => r.problems.some((p) => p.stops);
  const blocked = picked.filter(stops).length;
  const shown = useMemo(() => (onlyProblems ? rows.filter((r) => r.problems.length > 0) : rows), [rows, onlyProblems]);
  const pages = Math.max(1, Math.ceil(shown.length / PER_PAGE));
  const at = Math.min(page, pages - 1);
  const withProblems = rows.filter((r) => r.problems.length > 0).length;

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const made = await api.post<{ added: number; changed: number; same: number; departments: number; teams: number }>(`${base}/save`, { rows: picked.map((r) => r.values) });
      const also = [kind !== "departments" && made.departments ? count(made.departments, "departments") : "", made.teams ? count(made.teams, "teams") : ""].filter(Boolean);
      toast.success([made.added ? `${count(made.added, kind)} added` : "", made.changed ? `${made.changed} updated` : ""].filter(Boolean).join(", ") || "Everything was already there",
        also.length ? { description: `Also created ${also.join(" and ")}.` } : undefined);
      queryClient.invalidateQueries({ queryKey: ["org", orgId] });
      close();
    } catch (e) {
      const said = (e as { body?: { rows?: ReviewRow[] } }).body?.rows;
      if (said && said.length === picked.length) {
        const by = new Map(picked.map((r, i) => [r.key, said[i]]));
        setRows((all) => all.map((r) => { const c = by.get(r.key); return c ? { ...r, action: c.action, changes: c.changes, problems: c.problems } : r; }));
      }
      setError(e);
    } finally { setSaving(false); }
  };

  return (
    <>
      <input ref={input} type="file" accept={ACCEPT} className="hidden" aria-label={`Upload ${kind}`} onChange={(e) => void readFile(e.target.files)} />
      {big ? (
        <button type="button" onClick={() => input.current?.click()} disabled={reading}
          className="flex w-full flex-col items-center justify-center rounded-lg border border-dashed bg-card px-6 py-14 text-center transition-colors hover:border-primary/50 hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          {reading ? <Loader2 className="mb-3 h-8 w-8 animate-spin text-muted-foreground" /> : <FileUp className="mb-3 h-8 w-8 text-muted-foreground" />}
          <span className="text-base font-medium">{reading ? "Reading the file..." : "Drop a file here, or choose one"}</span>
          <span className="mt-1 text-sm text-muted-foreground">Excel, CSV, text or JSON with {EXAMPLES[kind]}</span>
        </button>
      ) : (
        <Button variant="outline" onClick={() => input.current?.click()} disabled={reading} title={`Excel, CSV, text or JSON with ${EXAMPLES[kind]}. You can also drop a file anywhere on this page.`}>
          {reading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <FileUp className="mr-2 h-4 w-4" />}
          {reading ? "Reading..." : "Upload file"}
        </Button>
      )}

      {over && (
        <div className="pointer-events-none fixed inset-0 z-[60] flex items-center justify-center bg-background/80 p-8 backdrop-blur-sm">
          <div className="flex flex-col items-center rounded-xl border-2 border-dashed border-primary bg-card px-12 py-10 text-center shadow-lg">
            <FileUp className="mb-3 h-8 w-8 text-primary" />
            <p className="text-base font-medium">Drop to read the {kind} in it</p>
            <p className="mt-1 text-sm text-muted-foreground">You approve the list before anything is saved</p>
          </div>
        </div>
      )}

      {/* The file could not be read */}
      <Dialog open={!answer && !!error} onOpenChange={(o) => !o && setError(null)}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>That file could not be read</DialogTitle>
            <DialogDescription>{error instanceof Error ? error.message : "Try another file."}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setError(null)}>Close</Button>
            <Button onClick={() => { setError(null); input.current?.click(); }}>Choose another file</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!answer} onOpenChange={(o) => !o && !saving && close()}>
        {/* A click outside must not throw away a list somebody has been correcting. */}
        <DialogContent onInteractOutside={(e) => e.preventDefault()} className="flex max-h-[90vh] w-[min(1200px,95vw)] max-w-none flex-col gap-4 sm:max-w-none">
          <DialogHeader>
            <DialogTitle>Check the {kind} in {fileName}</DialogTitle>
            <DialogDescription>
              {`${rows.filter((r) => r.action === "add").length} new, ${rows.filter((r) => r.action === "change").length} to update, ${rows.filter((r) => r.action === "same").length} already there.`}
              {answer && answer.unused.length > 0 && ` Not used: ${answer.unused.join(", ")}.`}
            </DialogDescription>
          </DialogHeader>
          {withProblems > 0 && (
            <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
              <input type="checkbox" className="h-4 w-4 accent-primary" checked={onlyProblems} onChange={(e) => { setOnlyProblems(e.target.checked); setPage(0); }} />
              Show only the {withProblems} to look at
            </label>
          )}
          <div className="min-h-0 flex-1 overflow-auto rounded-md border">
            <table className="w-full border-collapse text-sm">
              <thead className="sticky top-0 z-10 bg-muted text-left text-xs text-muted-foreground">
                <tr>
                  <th className="w-10 px-3 py-2">
                    <input type="checkbox" aria-label="Tick every row" className="h-4 w-4 accent-primary" checked={rows.length > 0 && picked.length === rows.length}
                      onChange={(e) => put(rows.map((r) => ({ ...r, picked: e.target.checked })))} />
                  </th>
                  <th className="px-2 py-2 font-medium">Will be</th>
                  {answer?.fields.map((f) => <th key={f} className="whitespace-nowrap px-2 py-2 font-medium">{label(kind, f)}</th>)}
                  <th className="w-10" />
                </tr>
              </thead>
              <tbody>
                {shown.slice(at * PER_PAGE, (at + 1) * PER_PAGE).map((r) => (
                  <tr key={r.key} data-row={r.line} className={`border-t align-top ${r.picked ? "" : "opacity-50"}`}>
                    <td className="px-3 py-2.5">
                      <input type="checkbox" aria-label={`Include row ${r.line}`} className="h-4 w-4 accent-primary" checked={r.picked}
                        onChange={(e) => put(rows.map((x) => (x.key === r.key ? { ...x, picked: e.target.checked } : x)))} />
                    </td>
                    <td className="px-2 py-2.5">
                      <Badge variant={r.picked && stops(r) ? "destructive" : r.action === "add" ? "default" : "secondary"} className="whitespace-nowrap">
                        {r.picked && stops(r) ? "Needs fixing" : r.action === "add" ? "Added" : r.action === "change" ? "Updated" : "Already there"}
                      </Badge>
                    </td>
                    {answer?.fields.map((f) => {
                      const said = r.problems.filter((p) => p.field === f);
                      const stop = said.some((p) => p.stops);
                      return (
                        <td key={f} className={`px-1 py-1.5 ${["email", "manager", "head", "members", "description"].includes(f) ? "min-w-[230px]" : "min-w-[140px]"}`}>
                          <input value={r.values[f] ?? ""} aria-label={`${label(kind, f)}, row ${r.line}`} aria-invalid={stop || undefined}
                            onChange={(e) => { edited.current = true; put(edit(r.key, f, e.target.value), false); }}
                            onBlur={() => { if (edited.current) { edited.current = false; void recheck(rows); } }}
                            className={`w-full rounded border bg-transparent px-2 py-1 text-sm outline-none focus:border-ring focus:ring-1 focus:ring-ring ${stop ? "border-destructive" : f in r.changes ? "border-primary/40" : "border-transparent hover:border-input"}`} />
                          {said.map((p, i) => (
                            <p key={i} className={`px-2 pt-0.5 text-xs ${p.stops ? "text-destructive" : "text-muted-foreground"}`}>
                              {p.message}{" "}
                              {p.use && (
                                <button type="button" className="font-medium text-primary underline underline-offset-2" onClick={() => put(edit(r.key, f, p.use!))}>Use {p.use}</button>
                              )}
                            </p>
                          ))}
                        </td>
                      );
                    })}
                    <td className="px-1 py-1.5">
                      <Button variant="ghost" size="icon" className="h-8 w-8 text-muted-foreground" aria-label={`Delete row ${r.line}`} onClick={() => put(rows.filter((x) => x.key !== r.key))}>
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {shown.length === 0 && <p className="p-8 text-center text-sm text-muted-foreground">No rows left</p>}
          </div>
          <FormError error={error} />
          <DialogFooter className="items-center gap-2 sm:justify-between">
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              {pages > 1 && (
                <>
                  <Button variant="outline" size="sm" disabled={at === 0} onClick={() => setPage(at - 1)}>Previous</Button>
                  <span>Page {at + 1} of {pages}</span>
                  <Button variant="outline" size="sm" disabled={at >= pages - 1} onClick={() => setPage(at + 1)}>Next</Button>
                </>
              )}
              {blocked > 0 && <span className="text-destructive">{blocked === 1 ? "1 row needs" : `${blocked} rows need`} fixing or unticking</span>}
            </div>
            <div className="flex gap-2">
              <Button variant="outline" onClick={close} disabled={saving}>Cancel</Button>
              <Button onClick={() => void save()} disabled={saving || !picked.length || blocked > 0}>
                {saving && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                {saving ? "Saving..." : `Approve ${count(picked.length, kind)}`}
              </Button>
            </div>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

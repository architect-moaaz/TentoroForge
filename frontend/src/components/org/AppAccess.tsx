"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Search, UserPlus, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { FormError } from "./FormError";
import { useMyPlace } from "./useMyPlace";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

interface Named { id: string; name: string }
type Mode = "auto" | "everyone" | "restricted";
export interface AppRule {
  project_id: string; name: string; description: string | null; status: string; mode: Mode; open_to_all: boolean; allow_outsiders: boolean;
  departments: Named[]; groups: Named[]; roles: Named[]; people: Named[];
  guess: string; because: string[]; for_public: boolean; no_match: boolean; let_in: number;
}
interface AccessRequest {
  id: string; app_name: string; project_id: string | null; email: string; name: string | null; department: string | null; title: string | null; known: boolean;
  source: "forge" | "app" | "admin"; email_proved: boolean; note: string | null; status: "pending" | "approved" | "rejected" | "revoked";
  asked_at: string; decided_at: string | null; decided_by: string | null; decision_note: string | null;
}

const STATUS: Record<AccessRequest["status"], string> = { pending: "Waiting", approved: "Approved", rejected: "Rejected", revoked: "Removed" };
const day = (iso: string) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });

/** Who opens an app, in one line. */
export function whoOpens(a: AppRule): string {
  if (a.mode === "everyone" || (a.mode === "auto" && a.open_to_all)) return "Everyone in the organisation";
  if (a.no_match) return `Admins only: it looks like ${a.guess}, and there is no such department`;
  const names = [...a.departments, ...a.groups, ...a.roles, ...a.people].map((n) => n.name);
  return names.length ? names.join(", ") : "Admins only";
}

function Choices({ title, all, chosen, onChange }: { title: string; all: Named[]; chosen: string[]; onChange: (ids: string[]) => void }) {
  if (!all.length) return null;
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">{title}</legend>
      <div className="grid max-h-40 grid-cols-2 gap-x-4 gap-y-1 overflow-y-auto rounded-md border p-3">
        {all.map((n) => (
          <label key={n.id} className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4 accent-primary" checked={chosen.includes(n.id)}
              onChange={() => onChange(chosen.includes(n.id) ? chosen.filter((x) => x !== n.id) : [...chosen, n.id])} />
            <span className="truncate">{n.name}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function RuleDialog({ orgId, rule, onClose }: { orgId: string; rule: AppRule; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<Mode>(rule.mode);
  // What decides it now is what the choice starts from.
  const [departments, setDepartments] = useState(rule.departments.map((n) => n.id));
  const [groups, setGroups] = useState(rule.groups.map((n) => n.id));
  const [roles, setRoles] = useState(rule.roles.map((n) => n.id));
  const [outsiders, setOutsiders] = useState(rule.allow_outsiders);
  const list = (what: string) => ({ queryKey: ["org", orgId, what], queryFn: () => api.get<Named[]>(`/api/orgs/${orgId}/${what}`) });
  const { data: allDepartments = [] } = useQuery(list("departments"));
  const { data: allGroups = [] } = useQuery(list("groups"));
  const { data: allRoles = [] } = useQuery(list("roles"));
  const save = useMutation({
    mutationFn: () => api.put(`/api/orgs/${orgId}/app-access/apps/${rule.project_id}`, {
      mode, allow_outsiders: mode === "restricted" && outsiders,
      department_ids: mode === "restricted" ? departments : [], group_ids: mode === "restricted" ? groups : [], role_ids: mode === "restricted" ? roles : [],
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "app-access"] });
      toast.success(`Saved who can open ${rule.name}`);
      onClose();
    },
  });
  const options: { mode: Mode; title: string; says: string }[] = [
    { mode: "auto", title: "Automatic", says: rule.guess && rule.because.length ? `Goes by the app's name and purpose. This one looks like ${rule.guess}.` : "Goes by the app's name and purpose. This one is not any department's in particular." },
    { mode: "restricted", title: "Only who I choose", says: "Pick departments, groups or roles. A department includes the ones under it." },
    { mode: "everyone", title: "Everyone", says: "Anyone in the organisation, and anyone who signs up in the published app." },
  ];
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <DialogHeader>
            <DialogTitle>Who can open {rule.name}</DialogTitle>
            <DialogDescription>Everyone else still sees the app and can ask. Admins and the app&apos;s creator can always open it.</DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div role="radiogroup" aria-label="Who can open it" className="space-y-2">
              {options.map((o) => (
                <label key={o.mode} className={`flex cursor-pointer items-start gap-3 rounded-md border p-3 ${mode === o.mode ? "border-primary bg-primary/5" : ""}`}>
                  <input type="radio" name="mode" className="mt-1 accent-primary" checked={mode === o.mode} onChange={() => setMode(o.mode)} />
                  <span>
                    <span className="block text-sm font-medium">{o.title}</span>
                    <span className="block text-sm text-muted-foreground">{o.says}</span>
                  </span>
                </label>
              ))}
            </div>
            {mode === "restricted" && (
              <>
                <Choices title="Departments" all={allDepartments} chosen={departments} onChange={setDepartments} />
                <Choices title="Groups" all={allGroups} chosen={groups} onChange={setGroups} />
                <Choices title="Roles" all={allRoles} chosen={roles} onChange={setRoles} />
                {!departments.length && !groups.length && !roles.length && <p className="text-sm text-muted-foreground">With nothing chosen, only admins and people you let in can open it.</p>}
                <label className="flex cursor-pointer items-start gap-2 text-sm">
                  <input type="checkbox" className="mt-0.5 h-4 w-4 accent-primary" checked={outsiders} onChange={(e) => setOutsiders(e.target.checked)} />
                  <span>People outside the organisation, such as customers, can sign in to the published app</span>
                </label>
              </>
            )}
            <FormError error={save.error} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>{save.isPending ? "Saving..." : "Save"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function LetInDialog({ orgId, apps, onClose }: { orgId: string; apps: AppRule[]; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [app, setApp] = useState("");
  const { data: people = [] } = useQuery({
    queryKey: ["org", orgId, "people", "", "all"],
    queryFn: () => api.get<{ id: string; first_name: string; last_name: string; email: string }[]>(`/api/orgs/${orgId}/people?limit=2000`),
  });
  const grant = useMutation({
    mutationFn: () => api.post(`/api/orgs/${orgId}/app-access/grants`, { project_id: app, email: email.trim() }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "app-access"] });
      toast.success(`${email.trim()} can open ${apps.find((a) => a.project_id === app)?.name}`);
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(e) => { e.preventDefault(); grant.mutate(); }}>
          <DialogHeader>
            <DialogTitle>Let someone in</DialogTitle>
            <DialogDescription>Give one person one app, whatever department they are in.</DialogDescription>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label htmlFor="let-in-email">Person</Label>
              <Input id="let-in-email" type="email" list="let-in-people" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com" />
              <datalist id="let-in-people">{people.map((p) => <option key={p.id} value={p.email}>{p.first_name} {p.last_name}</option>)}</datalist>
            </div>
            <div className="space-y-2">
              <Label>App</Label>
              <Select value={app} onValueChange={setApp}>
                <SelectTrigger aria-label="App"><SelectValue placeholder="Choose an app" /></SelectTrigger>
                <SelectContent>{apps.map((a) => <SelectItem key={a.project_id} value={a.project_id}>{a.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <FormError error={grant.error} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={!app || grant.isPending}>{grant.isPending ? "Saving..." : "Let in"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RequestLine({ orgId, r }: { orgId: string; r: AccessRequest }) {
  const queryClient = useQueryClient();
  const answer = useMutation({
    mutationFn: (what: "approve" | "reject" | "revoke") => api.post(`/api/orgs/${orgId}/app-access/requests/${r.id}/${what}`, {}),
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "app-access"] });
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "my-place"] });
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : "That could not be saved. Try again."),
  });
  const who = r.name || r.email;
  return (
    <li className="flex flex-wrap items-start justify-between gap-4 px-4 py-3" data-request={r.id}>
      <div className="min-w-0 flex-1">
        <p className="text-sm"><span className="font-medium">{who}</span> <span className="text-muted-foreground">for</span> <span className="font-medium">{r.app_name}</span></p>
        <p className="mt-0.5 break-words text-xs text-muted-foreground">
          {[r.name && r.email, r.department ?? (r.known ? "No department" : "Not in this organisation"), r.title, r.source === "app" ? "Asked in the app" : r.source === "admin" ? "Let in by an admin" : "", day(r.asked_at)].filter(Boolean).join(" · ")}
        </p>
        {r.note && <p className="mt-1.5 break-words text-sm">{r.note}</p>}
        {!r.email_proved && r.status === "pending" && (
          <p className="mt-1.5 text-xs font-medium text-amber-700 dark:text-amber-400">Email not confirmed. Check with {who} that this is really them before you approve.</p>
        )}
        {r.status !== "pending" && r.decided_at && <p className="mt-1 text-xs text-muted-foreground">{STATUS[r.status]}{r.decided_by ? ` by ${r.decided_by}` : ""}, {day(r.decided_at)}{r.decision_note ? `: ${r.decision_note}` : ""}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {r.status === "pending" && (
          <>
            <Button size="sm" variant="outline" disabled={answer.isPending} onClick={() => answer.mutate("reject")} aria-label={`Reject ${who} for ${r.app_name}`}><X className="mr-1.5 h-3.5 w-3.5" />Reject</Button>
            <Button size="sm" disabled={answer.isPending} onClick={() => answer.mutate("approve")} aria-label={`Approve ${who} for ${r.app_name}`}><Check className="mr-1.5 h-3.5 w-3.5" />Approve</Button>
          </>
        )}
        {r.status === "approved" && (
          <Button size="sm" variant="outline" disabled={answer.isPending} onClick={() => { if (confirm(`Take ${r.app_name} away from ${who}?`)) answer.mutate("revoke"); }}>Remove access</Button>
        )}
        {(r.status === "rejected" || r.status === "revoked") && <Button size="sm" variant="ghost" disabled={answer.isPending} onClick={() => answer.mutate("approve")}>Approve after all</Button>}
      </div>
    </li>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="rounded-md border border-dashed px-4 py-10 text-center text-sm text-muted-foreground">{children}</p>;
}
const Spinner = () => <div className="flex justify-center py-12"><Loader2 className="h-5 w-5 animate-spin text-muted-foreground" /></div>;

function AdminView({ orgId }: { orgId: string }) {
  const [tab, setTab] = useState<"requests" | "apps">("requests");
  const [status, setStatus] = useState<AccessRequest["status"]>("pending");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<AppRule | null>(null);
  const [lettingIn, setLettingIn] = useState(false);
  const requests = useQuery({
    queryKey: ["org", orgId, "app-access", "requests", status],
    queryFn: () => api.get<AccessRequest[]>(`/api/orgs/${orgId}/app-access/requests?status=${status}&limit=500`),
    refetchInterval: 30_000,
  });
  const rules = useQuery({
    queryKey: ["org", orgId, "app-access", "apps"],
    queryFn: () => api.get<{ apps: AppRule[]; live_checks: boolean }>(`/api/orgs/${orgId}/app-access/apps`),
  });
  const { waiting } = useMyPlace(orgId);
  const apps = useMemo(() => (rules.data?.apps ?? []).filter((a) => a.name.toLowerCase().includes(search.trim().toLowerCase())), [rules.data, search]);
  const tabClass = (on: boolean) => `border-b-2 px-1 pb-2.5 text-sm font-medium ${on ? "border-primary text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"}`;
  return (
    <>
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold text-foreground">App access</h1>
          <p className="mt-1 text-sm text-muted-foreground">Each app opens for its own department. Everyone else can see it and ask.</p>
        </div>
        <Button onClick={() => setLettingIn(true)} disabled={!rules.data?.apps.length}><UserPlus className="mr-2 h-4 w-4" />Let someone in</Button>
      </div>
      <div role="tablist" className="mb-5 flex gap-6 border-b">
        <button role="tab" type="button" aria-selected={tab === "requests"} onClick={() => setTab("requests")} className={tabClass(tab === "requests")}>
          Requests{waiting > 0 && <Badge className="ml-2 h-5 px-1.5 text-[11px]">{waiting}</Badge>}
        </button>
        <button role="tab" type="button" aria-selected={tab === "apps"} onClick={() => setTab("apps")} className={tabClass(tab === "apps")}>Who can open each app</button>
      </div>

      {tab === "requests" ? (
        <>
          <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Show requests that are">
            {(Object.keys(STATUS) as AccessRequest["status"][]).map((s) => (
              <Button key={s} size="sm" variant={s === status ? "secondary" : "ghost"} aria-pressed={s === status} onClick={() => setStatus(s)}>{STATUS[s]}</Button>
            ))}
          </div>
          {requests.isLoading ? <Spinner /> : requests.error ? <FormError error={requests.error} />
            : !requests.data?.length ? <Empty>{status === "pending" ? "No one is waiting for an answer" : "Nothing here yet"}</Empty>
            : <ul className="divide-y rounded-md border bg-card">{requests.data.map((r) => <RequestLine key={r.id} orgId={orgId} r={r} />)}</ul>}
        </>
      ) : (
        <>
          {rules.data && !rules.data.live_checks && (
            <p className="mb-4 rounded-md border px-4 py-3 text-sm text-muted-foreground">Published apps cannot check this yet: the platform&apos;s public address (FORGE_PUBLIC_URL) is not set.</p>
          )}
          <div className="relative mb-4 max-w-sm">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
            <Input className="pl-10" placeholder="Search apps..." aria-label="Search apps" value={search} onChange={(e) => setSearch(e.target.value)} />
          </div>
          {rules.isLoading ? <Spinner /> : rules.error ? <FormError error={rules.error} />
            : !apps.length ? <Empty>{search ? "No app has that name" : "No apps yet"}</Empty>
            : (
              <ul className="divide-y rounded-md border bg-card">
                {apps.map((a) => (
                  <li key={a.project_id} className="flex flex-wrap items-center justify-between gap-4 px-4 py-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium">{a.name}</p>
                      <p className={`mt-0.5 text-sm ${a.no_match ? "text-amber-700 dark:text-amber-400" : "text-muted-foreground"}`}>
                        {whoOpens(a)}{a.allow_outsiders && a.mode === "restricted" ? ", and people outside the organisation" : ""}{a.let_in > 0 ? ` · ${a.let_in} let in` : ""}
                      </p>
                    </div>
                    <div className="flex items-center gap-3">
                      <span className="text-xs text-muted-foreground">{a.mode === "auto" ? "Automatic" : "Set by an admin"}</span>
                      <Button size="sm" variant="outline" onClick={() => setEditing(a)} aria-label={`Change who can open ${a.name}`}>Change</Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          <p className="mt-4 text-sm text-muted-foreground">An app that is already live follows this after its next publish.</p>
        </>
      )}
      {editing && <RuleDialog orgId={orgId} rule={editing} onClose={() => setEditing(null)} />}
      {lettingIn && <LetInDialog orgId={orgId} apps={rules.data?.apps ?? []} onClose={() => setLettingIn(false)} />}
    </>
  );
}

function MemberView({ orgId }: { orgId: string }) {
  const { data = [], isLoading, error } = useQuery({
    queryKey: ["org", orgId, "app-access", "mine"],
    queryFn: () => api.get<AccessRequest[]>(`/api/orgs/${orgId}/app-access/requests/mine`),
  });
  return (
    <>
      <h1 className="text-2xl font-semibold text-foreground">App access</h1>
      <p className="mb-6 mt-1 text-sm text-muted-foreground">The apps you have asked to open. To ask for another, find it in Projects.</p>
      {isLoading ? <Spinner /> : error ? <FormError error={error} /> : !data.length ? <Empty>You have not asked for any app</Empty> : (
        <ul className="divide-y rounded-md border bg-card">
          {data.map((r) => (
            <li key={r.id} className="flex items-center justify-between gap-4 px-4 py-3">
              <div>
                <p className="text-sm font-medium">{r.app_name}</p>
                <p className="mt-0.5 text-xs text-muted-foreground">Asked {day(r.asked_at)}{r.decision_note ? ` · ${r.decision_note}` : ""}</p>
              </div>
              <Badge variant={r.status === "approved" ? "default" : "secondary"}>{STATUS[r.status]}</Badge>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

export function AppAccess({ orgId }: { orgId: string }) {
  const { isAdmin, known } = useMyPlace(orgId);
  return <div className="mx-auto max-w-5xl p-8">{!known ? <Spinner /> : isAdmin ? <AdminView orgId={orgId} /> : <MemberView orgId={orgId} />}</div>;
}

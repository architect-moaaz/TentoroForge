"use client";

import { use, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError } from "@/lib/api";
import { FormError } from "@/components/org/FormError";
import { UploadList } from "@/components/org/UploadList";
import { useMyPlace } from "@/components/org/useMyPlace";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

interface Person {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  employee_id: string | null;
  role_ids?: string[];
  title: string | null;
  department_id: string | null;
  team_id: string | null;
  /** Every team the person is in; a person may be in more than one. */
  team_ids?: string[];
  /** Who they report to: another person of the organisation. */
  manager_id: string | null;
  is_active: boolean;
  created_at: string;
}

interface Department {
  id: string;
  name: string;
}

interface Team {
  id: string;
  name: string;
  department_id: string | null;
}

interface Role {
  id: string;
  name: string;
}

function PersonForm({
  orgId,
  person,
  roles,
  departments,
  teams,
  people,
  onClose,
}: {
  orgId: string;
  person?: Person;
  roles: Role[];
  departments: Department[];
  teams: Team[];
  people: Person[];
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({
    email: person?.email || "",
    first_name: person?.first_name || "",
    last_name: person?.last_name || "",
    employee_id: person?.employee_id || "",
    role_ids: person?.role_ids ?? [],
    is_active: person?.is_active ?? true,
    title: person?.title || "",
    department_id: person?.department_id || "",
    team_ids: person?.team_ids ?? (person?.team_id ? [person.team_id] : []),
    manager_id: person?.manager_id || "",
  });
  // Being in People does not let somebody sign in to Forge; an invitation does.
  const [invite, setInvite] = useState(false);
  const toggleTeam = (id: string) =>
    setForm((f) => ({
      ...f,
      team_ids: f.team_ids.includes(id) ? f.team_ids.filter((t) => t !== id) : [...f.team_ids, id],
    }));
  // Anyone but the person themself can be the one they report to.
  const managers = people.filter((p) => p.id !== person?.id && p.is_active);

  const mutation = useMutation({
    mutationFn: (data: Record<string, unknown>) =>
      person
        ? api.put(`/api/orgs/${orgId}/people/${person.id}`, data)
        : api.post(`/api/orgs/${orgId}/people`, data),
    onSuccess: async () => {
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "people"] });
      if (invite && !person) {
        try {
          const sent = await api.post<{ joined: boolean; emailed: boolean; invite_url: string }>(`/api/orgs/${orgId}/invite`, { email: form.email, role: "member" });
          if (sent.joined) toast.success(`${form.first_name} can sign in to Forge`);
          else if (sent.emailed) toast.success(`Invitation sent to ${form.email}`);
          else toast.success("Added. The invitation could not be emailed, so pass on this link", { description: sent.invite_url, duration: 30_000 });
        } catch (e) {
          // Somebody who is a member already needs no invitation.
          if (!(e instanceof ApiError && e.status === 409)) toast.error(`${form.first_name} was added, but not invited: ${e instanceof Error ? e.message : "try again in Settings"}`);
        }
      }
      onClose();
    },
  });

  // Filter teams by selected department (if any)
  const filteredTeams = form.department_id
    ? teams.filter(
        (t) => t.department_id === form.department_id || !t.department_id,
      )
    : teams;

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        mutation.mutate({
          email: form.email,
          first_name: form.first_name,
          last_name: form.last_name,
          employee_id: form.employee_id || null,
          role_ids: form.role_ids,
          ...(person ? { is_active: form.is_active } : {}),
          title: form.title || null,
          department_id: form.department_id || null,
          team_ids: form.team_ids,
          manager_id: form.manager_id || null,
        });
      }}
    >
      <div className="space-y-4 py-4">
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label>First name</Label>
            <Input
              value={form.first_name}
              onChange={(e) =>
                setForm({ ...form, first_name: e.target.value })
              }
              required
            />
          </div>
          <div className="space-y-2">
            <Label>Last name</Label>
            <Input
              value={form.last_name}
              onChange={(e) =>
                setForm({ ...form, last_name: e.target.value })
              }
              required
            />
          </div>
        </div>
        <div className="space-y-2">
          <Label>Email</Label>
          <Input
            type="email"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
            required
          />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label htmlFor="person-employee-id">Employee ID</Label>
            <Input
              id="person-employee-id"
              value={form.employee_id}
              maxLength={64}
              onChange={(e) => setForm({ ...form, employee_id: e.target.value })}
              placeholder="e.g. EMP-1042"
            />
          </div>
          <div className="space-y-2">
            <Label>Title</Label>
            <Input
              value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })}
              placeholder="e.g. Software Engineer"
            />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-2">
            <Label>Department</Label>
            <Select
              value={form.department_id}
              onValueChange={(v) =>
                setForm({
                  ...form,
                  department_id: v === "none" ? "" : v,
                  // Teams of another department drop off when the department changes.
                  team_ids:
                    v === "none"
                      ? form.team_ids
                      : form.team_ids.filter((id) => {
                          const dept = teams.find((t) => t.id === id)?.department_id;
                          return !dept || dept === v;
                        }),
                })
              }
            >
              <SelectTrigger>
                <SelectValue placeholder="Select department" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">No department</SelectItem>
                {departments.map((d) => (
                  <SelectItem key={d.id} value={d.id}>
                    {d.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-2">
            <Label>Reports to</Label>
            <Select
              value={form.manager_id || "none"}
              onValueChange={(v) => setForm({ ...form, manager_id: v === "none" ? "" : v })}
            >
              <SelectTrigger>
                <SelectValue placeholder="Nobody" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">Nobody</SelectItem>
                {managers.map((m) => (
                  <SelectItem key={m.id} value={m.id}>
                    {m.first_name} {m.last_name}{m.title ? ` · ${m.title}` : ""}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <div className="space-y-2">
          <Label>Teams</Label>
          <p className="text-xs text-muted-foreground">A person may be in more than one team; the first one picked is their home team.</p>
          {filteredTeams.length === 0 ? (
            <p className="text-sm text-muted-foreground">No teams yet.</p>
          ) : (
            <div data-team-picker="" className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border p-3">
              {filteredTeams.map((t) => (
                <label key={t.id} className="flex cursor-pointer items-center gap-2 text-sm">
                  <input type="checkbox" className="h-4 w-4 accent-primary"
                         checked={form.team_ids.includes(t.id)} onChange={() => toggleTeam(t.id)} />
                  <span>{t.name}</span>
                  {form.team_ids[0] === t.id && <Badge variant="secondary" className="ml-auto text-[10px]">home</Badge>}
                </label>
              ))}
            </div>
          )}
        </div>
        {roles.length > 0 && (
          <div className="space-y-2">
            <Label>Roles</Label>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1 rounded-md border p-3">
              {roles.map((r) => (
                <label key={r.id} className="flex cursor-pointer items-center gap-2 text-sm">
                  <input type="checkbox" className="h-4 w-4 accent-primary" checked={form.role_ids.includes(r.id)}
                         onChange={() => setForm((f) => ({ ...f, role_ids: f.role_ids.includes(r.id) ? f.role_ids.filter((x) => x !== r.id) : [...f.role_ids, r.id] }))} />
                  <span>{r.name}</span>
                </label>
              ))}
            </div>
          </div>
        )}
        {person && (
          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4 accent-primary" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />
            <span>Active <span className="text-muted-foreground">(someone inactive cannot open any app)</span></span>
          </label>
        )}
        {!person && (
          <label className="flex cursor-pointer items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4 accent-primary" checked={invite} onChange={(e) => setInvite(e.target.checked)} />
            <span>Invite them to sign in to Forge</span>
          </label>
        )}
        <FormError error={mutation.error} />
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending
            ? "Saving..."
            : person
              ? "Update"
              : "Add Person"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function PeopleDirectory({ orgId }: { orgId: string }) {
  const queryClient = useQueryClient();
  const { isAdmin } = useMyPlace(orgId);
  const [search, setSearch] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [editPerson, setEditPerson] = useState<Person | undefined>();

  const { data: people = [] } = useQuery({
    queryKey: ["org", orgId, "people", search],
    queryFn: () => {
      const params = new URLSearchParams({ limit: "2000" });
      if (search) params.set("search", search);
      return api.get<Person[]>(
        `/api/orgs/${orgId}/people?${params.toString()}`,
      );
    },
  });

  const { data: departments = [] } = useQuery({
    queryKey: ["org", orgId, "departments"],
    queryFn: () => api.get<Department[]>(`/api/orgs/${orgId}/departments`),
  });

  const { data: teams = [] } = useQuery({
    queryKey: ["org", orgId, "teams"],
    queryFn: () => api.get<Team[]>(`/api/orgs/${orgId}/teams`),
  });

  const { data: roles = [] } = useQuery({
    queryKey: ["org", orgId, "roles"],
    queryFn: () => api.get<Role[]>(`/api/orgs/${orgId}/roles`),
  });
  const roleMap = Object.fromEntries(roles.map((r) => [r.id, r.name]));

  const deptMap = Object.fromEntries(departments.map((d) => [d.id, d.name]));
  const teamMap = Object.fromEntries(teams.map((t) => [t.id, t.name]));
  // Managers may be outside the current search: the whole directory names them.
  const { data: everyone = [] } = useQuery({
    queryKey: ["org", orgId, "people", "", "all"],
    queryFn: () => api.get<Person[]>(`/api/orgs/${orgId}/people?limit=2000`),
  });
  const personMap = Object.fromEntries(everyone.map((p) => [p.id, `${p.first_name} ${p.last_name}`]));

  const deleteMutation = useMutation({
    mutationFn: (personId: string) =>
      api.delete(`/api/orgs/${orgId}/people/${personId}`),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "people"] });
    },
  });

  return (
    <div className="p-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold text-foreground">People</h1>
        {isAdmin && (
          <div className="flex gap-2">
            <UploadList orgId={orgId} kind="people" />
            <Button
              onClick={() => {
                setEditPerson(undefined);
                setShowForm(true);
              }}
            >
              <Plus className="mr-2 h-4 w-4" />
              Add Person
            </Button>
          </div>
        )}
      </div>

      <div className="mb-4 flex items-center gap-2">
        <div className="relative flex-1 max-w-sm">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            placeholder="Search by name, email or ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-10"
          />
        </div>
      </div>

      <div className="rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>ID</TableHead>
              <TableHead>Email</TableHead>
              <TableHead>Title</TableHead>
              <TableHead>Department</TableHead>
              <TableHead>Teams</TableHead>
              <TableHead>Roles</TableHead>
              <TableHead>Reports to</TableHead>
              <TableHead>Status</TableHead>
              {isAdmin && <TableHead className="w-[100px]">Actions</TableHead>}
            </TableRow>
          </TableHeader>
          <TableBody>
            {people.length === 0 ? (
              <TableRow>
                <TableCell
                  colSpan={isAdmin ? 10 : 9}
                  className="py-8 text-center text-muted-foreground"
                >
                  No people found
                </TableCell>
              </TableRow>
            ) : (
              people.map((person) => (
                <TableRow key={person.id}>
                  <TableCell className="font-medium">
                    {person.first_name} {person.last_name}
                  </TableCell>
                  <TableCell className="text-muted-foreground">{person.employee_id || "\u2014"}</TableCell>
                  <TableCell>{person.email}</TableCell>
                  <TableCell>{person.title || "\u2014"}</TableCell>
                  <TableCell>
                    {person.department_id
                      ? deptMap[person.department_id] || "\u2014"
                      : "\u2014"}
                  </TableCell>
                  <TableCell>
                    {(person.team_ids ?? (person.team_id ? [person.team_id] : [])).map((id) => teamMap[id]).filter(Boolean).join(", ") || "\u2014"}
                  </TableCell>
                  <TableCell>
                    {(person.role_ids ?? []).map((id) => roleMap[id]).filter(Boolean).join(", ") || "\u2014"}
                  </TableCell>
                  <TableCell>
                    {person.manager_id ? personMap[person.manager_id] || "\u2014" : "\u2014"}
                  </TableCell>
                  <TableCell>
                    <Badge variant={person.is_active ? "default" : "secondary"}>
                      {person.is_active ? "Active" : "Inactive"}
                    </Badge>
                  </TableCell>
                  {isAdmin && <TableCell>
                    <div className="flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                        aria-label={`Edit ${person.first_name} ${person.last_name}`}
                        onClick={() => {
                          setEditPerson(person);
                          setShowForm(true);
                        }}
                      >
                        <Pencil className="h-4 w-4" />
                      </Button>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8 text-destructive"
                        onClick={() => {
                          if (confirm(`Delete ${person.first_name} ${person.last_name}?`)) {
                            deleteMutation.mutate(person.id);
                          }
                        }}
                      >
                        <Trash2 className="h-4 w-4" />
                      </Button>
                    </div>
                  </TableCell>}
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
      {people.length >= 2000 && <p className="mt-3 text-sm text-muted-foreground">Showing the first 2,000 people. Search to find anyone else.</p>}

      <Dialog
        open={showForm}
        onOpenChange={(open) => {
          if (!open) setShowForm(false);
        }}
      >
        <DialogContent className="max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {editPerson ? "Edit Person" : "Add Person"}
            </DialogTitle>
          </DialogHeader>
          <PersonForm
            orgId={orgId}
            person={editPerson}
            roles={roles}
            departments={departments}
            teams={teams}
            people={everyone}
            onClose={() => setShowForm(false)}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function PeoplePage({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = use(params);
  return <PeopleDirectory orgId={orgId} />;
}

"use client";

import { use, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Plus, Pencil, Trash2 } from "lucide-react";
import { api } from "@/lib/api";
import { FormError } from "@/components/org/FormError";
import { UploadList } from "@/components/org/UploadList";
import { useMyPlace } from "@/components/org/useMyPlace";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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

interface PersonName {
  id: string;
  first_name: string;
  last_name: string;
}

interface Department {
  id: string;
  name: string;
  description: string | null;
  parent_id: string | null;
  head_person_id: string | null;
  created_at: string;
}

function DepartmentForm({
  orgId,
  dept,
  departments,
  people,
  onClose,
}: {
  orgId: string;
  dept?: Department;
  departments: Department[];
  people: PersonName[];
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({
    name: dept?.name || "",
    description: dept?.description || "",
    parent_id: dept?.parent_id || "",
    head_person_id: dept?.head_person_id || "",
  });

  const mutation = useMutation({
    mutationFn: (data: Record<string, unknown>) =>
      dept
        ? api.put(`/api/orgs/${orgId}/departments/${dept.id}`, data)
        : api.post(`/api/orgs/${orgId}/departments`, data),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["org", orgId, "departments"],
      });
      onClose();
    },
  });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        mutation.mutate({ ...form, description: form.description || null, parent_id: form.parent_id || null, head_person_id: form.head_person_id || null });
      }}
    >
      <div className="space-y-4 py-4">
        <div className="space-y-2">
          <Label>Name</Label>
          <Input
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            required
          />
        </div>
        <div className="space-y-2">
          <Label>Description</Label>
          <Input
            value={form.description}
            onChange={(e) =>
              setForm({ ...form, description: e.target.value })
            }
          />
        </div>
        <div className="space-y-2">
          <Label>Part of</Label>
          <Select value={form.parent_id || "none"} onValueChange={(v) => setForm({ ...form, parent_id: v === "none" ? "" : v })}>
            <SelectTrigger aria-label="Part of"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="none">No other department</SelectItem>
              {departments.filter((d) => d.id !== dept?.id).map((d) => <SelectItem key={d.id} value={d.id}>{d.name}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-2">
          <Label>Head</Label>
          <Select value={form.head_person_id || "none"} onValueChange={(v) => setForm({ ...form, head_person_id: v === "none" ? "" : v })}>
            <SelectTrigger aria-label="Head"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="none">Nobody</SelectItem>
              {people.map((p) => <SelectItem key={p.id} value={p.id}>{p.first_name} {p.last_name}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <FormError error={mutation.error} />
      </div>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {mutation.isPending ? "Saving..." : dept ? "Update" : "Create"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function DepartmentsPage({ orgId }: { orgId: string }) {
  const queryClient = useQueryClient();
  const { isAdmin } = useMyPlace(orgId);
  const [showForm, setShowForm] = useState(false);
  const [editDept, setEditDept] = useState<Department | undefined>();

  const { data: departments = [] } = useQuery({
    queryKey: ["org", orgId, "departments"],
    queryFn: () => api.get<Department[]>(`/api/orgs/${orgId}/departments`),
  });

  const { data: people = [] } = useQuery({
    queryKey: ["org", orgId, "people", "", "all"],
    queryFn: () => api.get<PersonName[]>(`/api/orgs/${orgId}/people?limit=2000`),
  });
  const nameOf = Object.fromEntries(people.map((p) => [p.id, `${p.first_name} ${p.last_name}`]));
  const deptName = Object.fromEntries(departments.map((d) => [d.id, d.name]));

  const deleteMutation = useMutation({
    mutationFn: (deptId: string) =>
      api.delete(`/api/orgs/${orgId}/departments/${deptId}`),
    onSuccess: () => {
      queryClient.invalidateQueries({
        queryKey: ["org", orgId, "departments"],
      });
    },
  });

  return (
    <div className="p-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold text-foreground">Departments</h1>
        {isAdmin && (
          <div className="flex gap-2">
            <UploadList orgId={orgId} kind="departments" />
            <Button
              onClick={() => {
                setEditDept(undefined);
                setShowForm(true);
              }}
            >
              <Plus className="mr-2 h-4 w-4" />
              Add Department
            </Button>
          </div>
        )}
      </div>

      {departments.length === 0 ? (
        <Card className="border-dashed">
          <CardHeader className="items-center text-center">
            <CardTitle>No departments yet</CardTitle>
            <CardDescription>
              Create departments to organize your team
            </CardDescription>
          </CardHeader>
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {departments.map((dept) => (
            <Card key={dept.id}>
              <CardHeader>
                <div className="flex items-start justify-between">
                  <div>
                    <CardTitle className="text-base">{dept.name}</CardTitle>
                    {dept.description && (
                      <CardDescription>{dept.description}</CardDescription>
                    )}
                    {(dept.parent_id || dept.head_person_id) && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        {[dept.parent_id && deptName[dept.parent_id] && `Part of ${deptName[dept.parent_id]}`, dept.head_person_id && nameOf[dept.head_person_id] && `Head: ${nameOf[dept.head_person_id]}`].filter(Boolean).join(" · ")}
                      </p>
                    )}
                  </div>
                  {isAdmin && <div className="flex items-center gap-1">
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-8 w-8"
                      onClick={() => {
                        setEditDept(dept);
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
                        if (confirm(`Delete ${dept.name}? Apps that only it could open will be closed to everyone but admins.`)) {
                          deleteMutation.mutate(dept.id);
                        }
                      }}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>}
                </div>
              </CardHeader>
            </Card>
          ))}
        </div>
      )}

      <Dialog open={showForm} onOpenChange={(open) => !open && setShowForm(false)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {editDept ? "Edit Department" : "Add Department"}
            </DialogTitle>
          </DialogHeader>
          <DepartmentForm
            orgId={orgId}
            dept={editDept}
            departments={departments}
            people={people}
            onClose={() => setShowForm(false)}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function DepartmentsPageWrapper({
  params,
}: {
  params: Promise<{ orgId: string }>;
}) {
  const { orgId } = use(params);
  return <DepartmentsPage orgId={orgId} />;
}

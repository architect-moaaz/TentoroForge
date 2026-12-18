"use client";

/**
 * A Send Email step chooses the design its email is laid out in: the one every
 * workflow email shares, or a design made for chosen steps in App settings →
 * Emails. The step still writes the words; the design lays them out.
 */
import { useQuery } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { emailsKey, type EmailsView } from "@/components/app-settings/EmailsSection";
import { useAppSettingsStore } from "@/stores/appSettings";

export function EmailDesignPicker({ projectId, value, onChange }: {
  projectId: string; value: string | undefined; onChange: (template: string | undefined) => void;
}) {
  const { data } = useQuery({
    queryKey: emailsKey(projectId),
    queryFn: () => api.get<EmailsView>(`/api/projects/${projectId}/emails`),
  });
  const open = useAppSettingsStore((s) => s.open);
  const customs = (data?.design.templates ?? []).filter((t) => t.key.startsWith("custom_"));
  const chosen = value && value.startsWith("custom_") ? value : "workflow";
  return (
    <div className="space-y-1">
      <label className="block text-xs font-medium" htmlFor="wf-email-design">Email design</label>
      <select id="wf-email-design" className="mt-1 h-8 w-full rounded-md border px-2 text-xs dark:bg-slate-900" value={chosen}
        onChange={(e) => onChange(e.target.value === "workflow" ? undefined : e.target.value)}>
        <option value="workflow">Workflow emails (shared design)</option>
        {customs.map((t) => <option key={t.key} value={t.key}>{t.name || t.key}</option>)}
        {chosen !== "workflow" && !customs.some((t) => t.key === chosen) && <option value={chosen}>{chosen}</option>}
      </select>
      <button type="button" className="text-xs text-blue-700 underline dark:text-blue-300" onClick={() => open("emails")}>
        Open the email designer
      </button>
    </div>
  );
}

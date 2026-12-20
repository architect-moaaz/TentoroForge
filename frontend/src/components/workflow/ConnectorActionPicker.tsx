"use client";

/**
 * Which connected system a step acts in, and what it does there. Choosing an action matches its inputs to the run's
 * data by name (an "Email" input to `trigger.email`), which the person can then change in Inputs below.
 */
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { InputMapping } from "./actionContracts";
import { asObjectList } from "./config-guards";
import { suggestMappings, type ConnectorCard } from "./connectorActions";
import type { WorkflowVariable } from "./workflowVariables";

export function ConnectorActionPicker({
  config,
  systems,
  variables,
  orgId,
  onUpdate,
}: {
  config: Record<string, unknown>;
  systems: ConnectorCard[];
  variables: WorkflowVariable[];
  orgId?: string;
  onUpdate: (patch: Record<string, unknown>) => void;
}) {
  const connectorId = typeof config.connector === "string" ? config.connector : "";
  const actionId = typeof config.action === "string" ? config.action : "";
  const chosen = systems.find((s) => s.id === connectorId);
  const action = chosen?.actions?.find((a) => a.id === actionId);
  const mappings = asObjectList<InputMapping>(config.inputMappings);

  const pickAction = (system: ConnectorCard | undefined, id: string) => {
    const next = system?.actions?.find((a) => a.id === id);
    // A new action's inputs are not the old one's: keep only the mappings that are still its inputs.
    const kept = mappings.filter((m) => next?.inputs.some((i) => `inputs.${i.name}` === m.name));
    onUpdate({
      connector: system?.id ?? "",
      action: id,
      inputMappings: next ? suggestMappings(next, variables, kept) : kept,
    });
  };

  return (
    <div className="space-y-2" data-testid="connector-action-picker">
      <div>
        <Label className="text-xs">System</Label>
        <Select
          value={connectorId || undefined}
          onValueChange={(id) => {
            const system = systems.find((s) => s.id === id);
            pickAction(system, system?.actions?.[0]?.id ?? "");
          }}
        >
          <SelectTrigger className="mt-1 h-8 text-xs" aria-label="System">
            <SelectValue placeholder="Choose a connected system" />
          </SelectTrigger>
          <SelectContent>
            {systems.map((s) => (
              <SelectItem key={s.id} value={s.id} className="text-xs">{s.name}</SelectItem>
            ))}
          </SelectContent>
        </Select>
        {connectorId && !chosen && (
          <p className="mt-1 text-[10px] text-amber-700">
            This organisation has no connection to “{connectorId}”.{" "}
            {orgId && <Link className="underline" href={`/org/${orgId}/settings/connections`}>Connect it</Link>}
          </p>
        )}
        {systems.length === 0 && (
          <p className="mt-1 text-[10px] text-muted-foreground">
            Nothing is connected yet.{" "}
            {orgId && <Link className="underline" href={`/org/${orgId}/settings/connections`}>Settings → Connections</Link>}
          </p>
        )}
      </div>
      {chosen && (
        <div>
          <Label className="text-xs">What it does</Label>
          <Select value={actionId || undefined} onValueChange={(id) => pickAction(chosen, id)}>
            <SelectTrigger className="mt-1 h-8 text-xs" aria-label="What it does">
              <SelectValue placeholder="Choose an action" />
            </SelectTrigger>
            <SelectContent>
              {(chosen.actions ?? []).map((a) => (
                <SelectItem key={a.id} value={a.id} className="text-xs">{a.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          {action && <p className="mt-1 text-[10px] text-muted-foreground">{action.does}</p>}
        </div>
      )}
      {action && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-[10px]"
          onClick={() => onUpdate({ inputMappings: suggestMappings(action, variables, mappings) })}
        >
          Match inputs to the run's fields
        </Button>
      )}
    </div>
  );
}

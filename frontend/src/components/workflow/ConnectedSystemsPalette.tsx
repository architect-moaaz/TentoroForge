"use client";

/**
 * The palette's "Connected systems" section: each action of each system the organisation has connected, ready to
 * drag in as a step. A system not connected yet is connected under Settings → Connections; an app then chooses the
 * connection for Test and for Live under App settings → Connections.
 */
import Link from "next/link";
import { Plug } from "lucide-react";
import type { WorkflowNodeType } from "@/types/workflow";
import { CONNECTOR_ACTION, type ConnectorCard } from "./connectorActions";

export function ConnectedSystemsPalette({
  systems,
  orgId,
  loading,
  onDragStart,
}: {
  systems: ConnectorCard[];
  orgId?: string;
  loading?: boolean;
  onDragStart: (event: React.DragEvent, nodeType: WorkflowNodeType, label: string, config: Record<string, unknown>) => void;
}) {
  return (
    <div data-testid="connected-systems">
      <div className="border-b border-gray-100 px-4 py-2">
        <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
          Connected systems
        </span>
      </div>
      {loading ? (
        <p className="px-4 py-2 text-xs text-muted-foreground">Loading…</p>
      ) : systems.length === 0 ? (
        <p className="px-4 py-2 text-xs text-muted-foreground">
          No system with actions is connected yet.{" "}
          {orgId ? (
            <Link href={`/org/${orgId}/settings/connections`} className="underline">
              Connect one in Settings → Connections
            </Link>
          ) : (
            "Connect one in Settings → Connections"
          )}
          .
        </p>
      ) : (
        systems.map((system) =>
          (system.actions ?? []).map((action) => {
            const label = `${system.name}: ${action.name}`;
            return (
              <div
                key={`${system.id}:${action.id}`}
                className="flex cursor-grab items-center gap-3 px-3 py-2.5 hover:bg-muted/50 active:cursor-grabbing"
                draggable
                onDragStart={(e) =>
                  onDragStart(e, "action" as WorkflowNodeType, label,
                              { actionType: CONNECTOR_ACTION, connector: system.id, action: action.id, inputs: {} })
                }
              >
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-violet-400 to-violet-600">
                  <Plug className="h-4 w-4 text-white" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium text-slate-800">{action.name}</div>
                  <div className="truncate text-xs text-muted-foreground">{system.name} · {action.does}</div>
                </div>
              </div>
            );
          }),
        )
      )}
    </div>
  );
}

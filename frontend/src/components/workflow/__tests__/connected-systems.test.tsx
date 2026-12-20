/**
 * Connected systems in the workflow editor: the palette lists each action of each system the organisation has
 * connected, and drags it in as `{actionType: "connector_action", connector, action, inputs}`; a step's inputs and
 * outputs are the chosen action's, its inputs matched to the run's fields by name, and later steps are offered its
 * outputs.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

vi.mock("next/link", () => ({ default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> }));

import { ConnectedSystemsPalette } from "../ConnectedSystemsPalette";
import {
  connectedSystems, connectorActionContract, rememberConnectors, suggestMappings, type ConnectorCard,
} from "../connectorActions";
import { getContract } from "../actionContracts";
import { collectWorkflowVariables, type WorkflowVariable } from "../workflowVariables";

const HUBSPOT: ConnectorCard = {
  id: "hubspot", name: "HubSpot", serves: "system", does: "Adds and finds contacts and deals in HubSpot.",
  actions: [
    { id: "create_contact", name: "Add a contact", does: "Adds a contact to HubSpot.", writes: true, outputs: ["contact_id"],
      inputs: [
        { name: "email", label: "Email", type: "email", required: true, help: "", options: [] },
        { name: "first_name", label: "First name", type: "text", required: false, help: "", options: [] },
        { name: "stage", label: "Stage", type: "text", required: false, help: "", options: ["lead", "customer"] },
      ] },
  ],
};
const TWILIO: ConnectorCard = { id: "twilio", name: "Twilio", serves: "system", does: "Sends texts.", actions: [] };
const SMTP: ConnectorCard = { id: "smtp", name: "Your mail server", serves: "email", does: "Sends email." };

let root: Root;
let host: HTMLDivElement;
beforeEach(() => { host = document.createElement("div"); document.body.appendChild(host); root = createRoot(host); });
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("the palette's connected systems", () => {
  it("offers only systems the organisation connected that have actions", () => {
    const list = { connectors: [HUBSPOT, TWILIO, SMTP], connections: [{ connector: "hubspot" }, { connector: "smtp" }] };
    expect(connectedSystems(list).map((c) => c.id)).toEqual(["hubspot"]);
    expect(connectedSystems({ connectors: [HUBSPOT], connections: [] })).toEqual([]);
  });

  it("drags an action in as a connector step", async () => {
    const dragged: any[] = [];
    await act(async () => {
      root.render(<ConnectedSystemsPalette systems={[HUBSPOT]} orgId="o1"
        onDragStart={(_e, type, label, config) => dragged.push({ type, label, config })} />);
    });
    const item = [...host.querySelectorAll("[draggable]")] as HTMLElement[];
    expect(item).toHaveLength(1);
    expect(item[0].textContent).toContain("Add a contact");
    await act(async () => { item[0].dispatchEvent(new Event("dragstart", { bubbles: true })); });
    expect(dragged).toEqual([{ type: "action", label: "HubSpot: Add a contact",
      config: { actionType: "connector_action", connector: "hubspot", action: "create_contact", inputs: {} } }]);
  });

  it("says where to connect a system when none is connected", async () => {
    await act(async () => { root.render(<ConnectedSystemsPalette systems={[]} orgId="o1" onDragStart={() => {}} />); });
    const link = host.querySelector("a")!;
    expect(link.getAttribute("href")).toBe("/org/o1/settings/connections");
    expect(host.textContent).toContain("No system with actions is connected yet");
  });
});

describe("a connector step's contract", () => {
  beforeEach(() => rememberConnectors([HUBSPOT]));

  it("is the chosen action's inputs and outputs", () => {
    const contract = connectorActionContract({ connector: "hubspot", action: "create_contact" });
    expect(contract.label).toBe("HubSpot: Add a contact");
    expect(contract.inputs.map((i) => [i.name, i.type, !!i.required])).toEqual([
      ["inputs.email", "email", true], ["inputs.first_name", "string", false], ["inputs.stage", "enum", false],
    ]);
    expect(contract.inputs[2].options).toEqual(["lead", "customer"]);
    expect(contract.outputs.map((o) => o.name)).toEqual(["contact_id", "ok", "status"]);
    expect(getContract("connector_action", { connector: "hubspot", action: "create_contact" })).toEqual(contract);
    expect(connectorActionContract({}).inputs).toEqual([]);
  });

  it("matches inputs to the run's fields by name or label, keeping what is mapped", () => {
    const vars: WorkflowVariable[] = [
      { path: "trigger.email", type: "string", group: "trigger", sourceLabel: "Trigger" },
      { path: "trigger.firstName", type: "string", group: "trigger", sourceLabel: "Trigger" },
    ];
    expect(suggestMappings(HUBSPOT.actions![0], vars)).toEqual([
      { name: "inputs.email", source: "variable", value: "trigger.email" },
      { name: "inputs.first_name", source: "variable", value: "trigger.firstName" },
    ]);
    const kept = [{ name: "inputs.email", source: "literal" as const, value: "a@b.c" }];
    expect(suggestMappings(HUBSPOT.actions![0], vars, kept)[0]).toEqual(kept[0]);
  });

  it("offers its outputs to later steps", () => {
    const vars = collectWorkflowVariables({
      nodes: [
        { id: "add", type: "action", position: { x: 0, y: 0 },
          data: { label: "Add", config: { actionType: "connector_action", connector: "hubspot", action: "create_contact" } } },
        { id: "next", type: "action", position: { x: 0, y: 0 }, data: { label: "Next", config: {} } },
      ] as any,
      edges: [{ source: "add", target: "next" }],
      currentNodeId: "next",
    });
    expect(vars.map((v) => v.path)).toContain("add.output.contact_id");
  });
});

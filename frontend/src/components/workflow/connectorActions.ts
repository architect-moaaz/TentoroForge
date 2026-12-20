/**
 * Connected systems in the workflow editor: the actions a connected system offers (book a meeting, add a contact,
 * send a text) as palette items and as the step's input/output contract.
 *
 * The actions come from the organisation's connector catalogue (GET /api/orgs/{org}/connections → `connectors`,
 * each card with its `actions`), the same list Forge's step authors, the projection and the app's runtime read
 * (backend/services/connections/connectors.py). A step is `{actionType: "connector_action", connector, action,
 * inputs}`; its inputs are mapped as `inputs.<name>` so the runtime folds them into `config.inputs`.
 */
import type { ActionContract, InputMapping, ParamContract, ParamType } from "./actionContracts";
import type { WorkflowVariable } from "./workflowVariables";

export const CONNECTOR_ACTION = "connector_action";

export interface ConnectorActionInput {
  name: string;
  label: string;
  type: string;
  required: boolean;
  help: string;
  options: string[];
}

export interface ConnectorActionCard {
  id: string;
  name: string;
  does: string;
  writes: boolean;
  inputs: ConnectorActionInput[];
  outputs: string[];
}

export interface ConnectorCard {
  id: string;
  name: string;
  serves: string;
  does: string;
  actions?: ConnectorActionCard[];
}

/** The connectors this editor has heard of, so every reader of a step's contract sees the same one. */
const known = new Map<string, ConnectorCard>();

export function rememberConnectors(cards: readonly ConnectorCard[] | undefined): void {
  for (const c of cards ?? []) if (c && c.id) known.set(c.id, c);
}

export function connectorNamed(id: unknown): ConnectorCard | undefined {
  return typeof id === "string" ? known.get(id) : undefined;
}

export function actionOf(config: Record<string, unknown> | undefined): ConnectorActionCard | undefined {
  const c = connectorNamed(config?.connector);
  return c?.actions?.find((a) => a.id === config?.action);
}

const TYPE: Record<string, ParamType> = {
  text: "string", long_text: "string", phone: "string", url: "string", email: "email", number: "number",
  boolean: "boolean", date: "date", datetime: "date", list: "array",
};

function paramOf(i: ConnectorActionInput): ParamContract {
  const options = i.options?.length ? i.options : undefined;
  return {
    name: `inputs.${i.name}`,
    type: options ? "enum" : TYPE[i.type] ?? "string",
    required: i.required,
    label: i.label || i.name,
    help: i.help || undefined,
    options,
  };
}

/** The contract of one connector step: its action's inputs and outputs, or none until a system and action are chosen. */
export function connectorActionContract(config: Record<string, unknown> | undefined): ActionContract {
  const connector = connectorNamed(config?.connector);
  const action = actionOf(config);
  return {
    label: action && connector ? `${connector.name}: ${action.name}` : "Use a connected system",
    inputs: action ? action.inputs.map(paramOf) : [],
    outputs: [
      ...(action ? action.outputs.map((o) => ({ name: o, type: "string" as ParamType, label: o.replace(/_/g, " ") })) : []),
      { name: "ok", type: "boolean", label: "Done" },
      { name: "status", type: "number", label: "Answer code" },
    ],
  };
}

/** The systems an organisation has connected that offer actions, with those actions. */
export function connectedSystems(list: { connectors?: ConnectorCard[]; connections?: { connector: string }[] } | undefined): ConnectorCard[] {
  const have = new Set((list?.connections ?? []).map((c) => c.connector));
  return (list?.connectors ?? []).filter((c) => have.has(c.id) && (c.actions?.length ?? 0) > 0);
}

const words = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
const squash = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, "");

/**
 * The run's data each input most likely means: a variable whose last part is the input's name or label
 * (`trigger.email` for "email", `trigger.first_name` for "First name"). Inputs already mapped are kept.
 */
export function suggestMappings(action: ConnectorActionCard, variables: readonly WorkflowVariable[],
                                existing: readonly InputMapping[] = []): InputMapping[] {
  const out = [...existing];
  for (const input of action.inputs) {
    const name = `inputs.${input.name}`;
    if (out.some((m) => m.name === name)) continue;
    const wanted = new Set([squash(input.name), squash(input.label || ""), squash(words(input.label || ""))].filter(Boolean));
    const match = variables.find((v) => {
      const last = v.path.split(".").pop() || "";
      return wanted.has(squash(last));
    });
    if (match) out.push({ name, source: "variable", value: match.path });
  }
  return out;
}

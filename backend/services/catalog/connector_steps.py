"""What a step author is told about the connected-system step (`actionType: "connector_action"`).

The connectors and their actions come from the one connector catalogue (`services.connections.connectors`), so
the author, the editor's step picker, the projection and the app's runtime read the same list.
"""
from __future__ import annotations

from typing import Any

ACTION = "connector_action"


def _systems(org_id: Any = None) -> list[Any]:
    from services.connections import connectors as C
    pool = C.available_to(org_id) if org_id is not None else list(C.CONNECTORS.values())
    return [c for c in pool if c.serves == C.SYSTEM and c.actions]


def prompt_block(org_id: Any = None) -> str:
    """The step's shape, then each system and its actions with their inputs (required ones marked)."""
    systems = _systems(org_id)
    if not systems:
        return ""
    lines = ["", "", f"CONNECTED SYSTEMS — a step that does something in another business system is an `action` "
             f"with `config.actionType: \"{ACTION}\"`, `config.connector` (the system's id), `config.action` (one of "
             "its actions) and `config.inputs`, a map from each input's name to a value or a `{{template}}` of the "
             "run's data. A required input is always given. The step names no key and no address: the organisation "
             "connects the system once (Settings → Connections) and each app chooses that connection for Test and "
             "for Live; until it does, the step is skipped with a notice and the run goes on. Its outputs are read "
             "by later steps as `{{<step key>.<output>}}`. The systems and what each can do:"]
    for c in systems:
        lines.append(f"- {c.id} ({c.name}):")
        for a in c.actions:
            inputs = ", ".join(f"{i.name}{'*' if i.required else ''} ({i.type})" for i in a.inputs) or "none"
            outputs = ", ".join(n for n, _p in a.outputs) or "none"
            lines.append(f"    {a.id} — {a.does} Inputs: {inputs}. Outputs: {outputs}.")
    return "\n".join(lines)


def step_errors(step: dict, org_id: Any = None) -> list[str]:
    """What is wrong with one connector step, in words: an unknown system or action, a required input missing."""
    from services.connections import connectors as C
    config = step.get("config") if isinstance(step.get("config"), dict) else {}
    if config.get("actionType") != ACTION:
        return []
    connector = C.get(str(config.get("connector") or ""))
    if connector is None:
        return [f"there is no connected system {config.get('connector')!r}"]
    action = connector.action(str(config.get("action") or ""))
    if action is None:
        return [f"{connector.name} has no action {config.get('action')!r} "
                f"(it has {', '.join(a.id for a in connector.actions) or 'none'})"]
    given = config.get("inputs") if isinstance(config.get("inputs"), dict) else {}
    missing = [i.name for i in action.inputs if i.required and given.get(i.name) in (None, "")]
    unknown = sorted(set(given) - {i.name for i in action.inputs})
    out = []
    if missing:
        out.append(f"{connector.name} “{action.name}” needs {', '.join(missing)}")
    if unknown:
        out.append(f"{connector.name} “{action.name}” has no input {', '.join(unknown)}")
    return out


__all__ = ["ACTION", "prompt_block", "step_errors"]

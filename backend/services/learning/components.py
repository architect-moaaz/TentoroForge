"""Which component of the app a build node, a file or a Blueprint task belongs to.

Every lesson is tagged with the components it applies to, so only the agents that
author those components receive it. The build's nodes are named for what they
write (`data_model`, `page_code`, `workflow_steps`, …); this maps them, and the
files they leave, onto one short list.
"""
from __future__ import annotations

import re

COMPONENTS = (
    "requirements", "design", "data_model", "business_rules", "workflows", "pages",
    "integrations", "words", "languages", "emails", "analytics", "sign_in", "platform",
)

#: Ordered: the first pattern that matches a node or task name wins.
_NODE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"requirement|brief|discovery|composition|expectation|statement", re.I), "requirements"),
    (re.compile(r"language|i18n|translat|words?_read", re.I), "languages"),
    (re.compile(r"copy|wording|vocab|words\b", re.I), "words"),
    (re.compile(r"email", re.I), "emails"),
    (re.compile(r"analytic|report|dashboard|widget|chart|studio", re.I), "analytics"),
    (re.compile(r"sign.?in|auth|account|login|sso|session|password", re.I), "sign_in"),
    (re.compile(r"business_rule|rule|security|permission|access|tenan|role", re.I), "business_rules"),
    (re.compile(r"workflow|process|flow_step|automation|trigger", re.I), "workflows"),
    (re.compile(r"data_model|entity|entities|schema|field|migration|seed|erd", re.I), "data_model"),
    (re.compile(r"integration|connection|connector|api_reference|payment|webhook|mcp", re.I), "integrations"),
    (re.compile(r"design|look|theme|token|brand|ui_direct|art_direct|accessib|palette|style", re.I), "design"),
    (re.compile(r"page|screen|ui_engineer|layout|component_kit|view|route|app_flow|navigation", re.I), "pages"),
]

_FILE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"tokens\.css|globals\.css|tailwind|theme", re.I), "design"),
    (re.compile(r"(^|/)(i18n|locales?|messages)(/|\.)|sdk/i18n|sdk/words|languages", re.I), "languages"),
    (re.compile(r"(^|/)emails?/", re.I), "emails"),
    (re.compile(r"prisma|schema\.(sql|prisma)|migrations?/|seed\.", re.I), "data_model"),
    (re.compile(r"workflows?/|processes?/|engine/", re.I), "workflows"),
    (re.compile(r"rules?/|permissions?|policy|access", re.I), "business_rules"),
    (re.compile(r"(^|/)(auth|sign-?in|login|reset-password|set-password)(/|\.)", re.I), "sign_in"),
    (re.compile(r"integrations?/|connections?/|pay/|payments?/|webhooks?/", re.I), "integrations"),
    (re.compile(r"analytics|reports?/|dashboards?/", re.I), "analytics"),
    (re.compile(r"(^|/)(app|pages|components|src)/", re.I), "pages"),
]


def of_node(name: str | None) -> str | None:
    """The component a build node or Blueprint task (`ui_engineer:TASK-page_code:PAGE-1`) writes."""
    text = (name or "").strip()
    if not text:
        return None
    for pattern, component in _NODE_RULES:
        if pattern.search(text):
            return component
    return "platform"


def of_file(path: str | None) -> str | None:
    """The component a generated file belongs to, from its path."""
    text = (path or "").replace("\\", "/")
    if not text:
        return None
    for pattern, component in _FILE_RULES:
        if pattern.search(text):
            return component
    return "platform"

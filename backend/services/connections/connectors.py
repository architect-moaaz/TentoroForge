"""The systems an organisation can connect, in ONE format: built-in connectors and the ones made from a system's API
documentation (`services.connections.custom`) are the same thing, read by the Connections screens, an app's
Connections tab, the workflow step picker, the publish, the preview, the health check and the app's own runtime.

A connector says, in the words a business analyst reads:
- what it is for (`does`), and which need of an app it serves (`serves`): "email", "sign_in", "maps", "mews", or
  "system" (a business system whose actions a workflow step performs);
- the values it is signed in with (`fields`), each with a plain label and where to find it — or a provider sign-in
  (`oauth`) that fetches them;
- how a request reaches it (`base_url`, `auth`), the harmless call that tests it (`test`), the actions it offers
  (`actions`, each with plain-words inputs and outputs), what has to be set at the provider (`setup`), and what its
  errors mean (`errors`, with the fix).

How its values reach an app (`env_for`): mail, maps and Mews under the names the app's runtime already reads
(`services.node_config_specs`); sign-in under the entry's names (`SSO_<ENTRY>_CLIENT_ID`); a business system under
`CONN_<CONNECTOR>_<FIELD>`, which the runtime's connector step reads (`templates/runtime/connectors`).

Payment gateways (`models.payment_gateway`) are connections already, with Test and Live keys and their own checks
and webhooks; Connections shows them as they are.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

#: The kinds of need an application points at a connection for. A sign-in need names its entry ("sign_in:google"),
#: a business system its connector ("system:hubspot").
EMAIL, SIGN_IN, MAPS, MEWS, SYSTEM = "email", "sign_in", "maps", "mews", "system"
NEED_KINDS = (EMAIL, SIGN_IN, MAPS, MEWS, SYSTEM)
NEED_WORDS = {EMAIL: "email", SIGN_IN: "sign-in", MAPS: "maps", MEWS: "Mews bookings", SYSTEM: "business system"}
#: What an action's input may be: the step picker offers matching fields of the app for each.
INPUT_TYPES = ("text", "long_text", "email", "phone", "number", "boolean", "date", "datetime", "url", "list")


@dataclass(frozen=True)
class Field:
    #: The value's name inside the connection (also the name the application reads, for fixed-name connectors).
    name: str
    label: str
    secret: bool = False
    required: bool = False
    help: str = ""
    help_url: str | None = None
    options: tuple[str, ...] = ()
    #: Filled by the provider sign-in (`oauth`), never typed: a token, an account's address.
    obtained: bool = False
    #: Several lines (a file's contents pasted in): the screens give it a text area.
    long: bool = False


@dataclass(frozen=True)
class Auth:
    """How a request carries the keys. `kind`: bearer (field `token`), basic (`user`, `password`), header (`name`,
    field `token`), query (`name`, field `token`), oauth2 (the obtained access token as a bearer), none."""
    kind: str = "none"
    token: str = ""
    user: str = ""
    password: str = ""
    name: str = ""


@dataclass(frozen=True)
class OAuth:
    """A provider sign-in: the admin is sent to `authorize_url`, the code comes back to Forge and is exchanged at
    `token_url` for tokens kept in the connection. `keep` names token-response values kept as fields (Salesforce's
    `instance_url`); `account` is a request made with the new token whose answer fills more fields (DocuSign's
    account and its address), as {field: dotted path}."""
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...] = ()
    params: tuple[tuple[str, str], ...] = ()
    keep: tuple[str, ...] = ()
    account_url: str = ""
    account: tuple[tuple[str, str], ...] = ()
    #: Client credentials go in the token request's body (else as HTTP Basic).
    secret_in_body: bool = True
    #: The connection fields holding the client ID and secret.
    client_id_field: str = "client_id"
    client_secret_field: str = "client_secret"
    #: Where token-response values are kept, when not under their own names: (("refresh_token", "X_REFRESH"),).
    #: "issued_at" is the time the tokens came.
    store: tuple[tuple[str, str], ...] = ()

    def field_for(self, token_key: str) -> str:
        return dict(self.store).get(token_key, token_key)


@dataclass(frozen=True)
class Request:
    """One HTTP request, as a template. `{{key.x}}` is the connection's field x; `{{in.x}}` an action's input x.
    A body value that is exactly one `{{in.x}}` keeps the input's type."""
    method: str = "GET"
    path: str = ""
    query: tuple[tuple[str, str], ...] = ()
    headers: tuple[tuple[str, str], ...] = ()
    body: Any = None
    #: json | form
    body_type: str = "json"
    #: Answers that count as success, e.g. (200, 201). Empty: any 2xx.
    ok: tuple[int, ...] = ()


@dataclass(frozen=True)
class Input:
    name: str
    label: str
    type: str = "text"
    required: bool = False
    help: str = ""
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Action:
    id: str
    name: str
    does: str
    inputs: tuple[Input, ...] = ()
    request: Request = field(default_factory=Request)
    #: What the step gives later steps: {name: dotted path in the answer}.
    outputs: tuple[tuple[str, str], ...] = ()
    #: Changes something at the provider (a "try it" asks first).
    writes: bool = True


@dataclass(frozen=True)
class SetupItem:
    """Something that has to be set at the provider for the connection to work: an address it sends people or
    events back to, a DNS record, a permission. `kind`: callback | webhook | dns | permission | note."""
    id: str
    kind: str
    label: str
    how: str = ""
    help_url: str | None = None
    #: Who adds these values at the provider when Forge can (`services.connections.registrars`): "" when a person
    #: does. Only Forge's own connectors name one; a connector read from documentation never does.
    registers: str = ""


@dataclass(frozen=True)
class ErrorRule:
    """`match` (a regular expression, case ignored) against "<status> <answer>"; `said` what it means; `fix`."""
    match: str
    said: str
    fix: str = ""


@dataclass(frozen=True)
class Connector:
    id: str
    name: str
    group: str                         # Email · Sign-in · Maps · Business systems · or a group the doc reader picks
    does: str
    serves: str
    fields: tuple[Field, ...] = ()
    #: The Integrations provider whose rows held these keys before Connections (`platform_integrations.provider`).
    legacy_provider: str | None = None
    #: The Blueprint sign-in provider this connector signs people in with (sign-in connectors only).
    sign_in_provider: str | None = None
    tags: tuple[str, ...] = ()
    base_url: str = ""
    auth: Auth = field(default_factory=Auth)
    oauth: OAuth | None = None
    test: Request | None = None
    actions: tuple[Action, ...] = ()
    setup: tuple[SetupItem, ...] = ()
    errors: tuple[ErrorRule, ...] = ()
    docs_url: str | None = None
    #: built-in | custom (made from API documentation, `services.connections.custom`)
    origin: str = "built-in"

    # ----- fields ----------------------------------------------------------- #

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

    def typed_fields(self) -> tuple[Field, ...]:
        return tuple(f for f in self.fields if not f.obtained)

    def missing(self, values: dict[str, str]) -> list[str]:
        """The required typed fields not set, by label."""
        return [f.label for f in self.typed_fields() if f.required and not values.get(f.name)]

    def lead_field(self) -> str | None:
        """The field whose presence means this system is set up at all: the first required one."""
        return next((f.name for f in self.fields if f.required), None)

    def side_of(self, values: dict[str, str]) -> str | None:
        """Which side a set of keys is for, when the keys themselves say so; None when they do not."""
        if self.id == "mews":
            env = str(values.get("MEWS_ENVIRONMENT") or "demo").lower()
            return "live" if env == "production" else "test"
        if self.id == "docusign":
            base = str(values.get("base_uri") or "")
            return ("test" if "demo.docusign" in base else "live") if base else None
        for v in values.values():
            m = re.match(r"^(?:sk|pk|rk)_(test|live)_", str(v or ""))
            if m:
                return m.group(1)
        return None

    # ----- what an app is given ------------------------------------------- #

    def env_prefix(self) -> str:
        return "CONN_" + re.sub(r"[^A-Z0-9]+", "_", self.id.upper()).strip("_") + "_"

    def env_for(self, values: dict[str, str], need: str) -> dict[str, str]:
        """The names the application reads, and their values, for one need."""
        from services.node_config_specs import with_aliases
        if self.serves == SIGN_IN:
            from services.blueprint.projection import sso_secret_names
            names = sso_secret_names(need.split(":", 1)[1] if ":" in need else need)
            issuer = values.get("issuer") or self.fixed_issuer()
            out = {names["clientIdKey"]: values.get("client_id", ""), names["clientSecretKey"]: values.get("client_secret", "")}
            if issuer:
                out[names["issuerKey"]] = issuer
            return {k: v for k, v in out.items() if v}
        if self.serves == SYSTEM:
            return {self.env_prefix() + f.name.upper(): values[f.name] for f in self.fields if values.get(f.name)}
        # One stored key an app reads under several names (`KEY_ALIASES`: the map key for page, server and phone).
        out = with_aliases({f.name: values[f.name] for f in self.fields if values.get(f.name)})
        if self.serves == EMAIL and out:
            # Which sender this is, over what the Blueprint declared (`send_email` in the runtime reads it).
            out.update(FORGE_EMAIL_PROVIDER=self.id, FORGE_EMAIL_PROVIDER_NAME=self.name)
        return out

    def names_for(self, need: str) -> set[str]:
        """Every name this connector could give the application for one need (set or not)."""
        from services.node_config_specs import KEY_ALIASES
        if self.serves == SIGN_IN:
            from services.blueprint.projection import sso_secret_names
            return set(sso_secret_names(need.split(":", 1)[1] if ":" in need else need).values())
        if self.serves == SYSTEM:
            return {self.env_prefix() + f.name.upper() for f in self.fields}
        out = {f.name for f in self.fields} | {n for f in self.fields for n in KEY_ALIASES.get(f.name, ())}
        return out | ({"FORGE_EMAIL_PROVIDER", "FORGE_EMAIL_PROVIDER_NAME"} if self.serves == EMAIL else set())

    def names_given(self, fields: set[str], need: str) -> set[str]:
        """The names `env_for` gives for one need when these fields are set: names only, for presence."""
        return set(self.env_for({f: "set" for f in fields}, need))

    def fixed_issuer(self) -> str:
        """The provider's own issuer, when it has one (`services.smith.sign_in_connect`): one source for it."""
        if not self.sign_in_provider:
            return ""
        from services.smith.sign_in_connect import service_named
        svc = service_named(self.sign_in_provider)
        return (svc.fixed_issuer or "") if svc else ""

    def action(self, action_id: str) -> Action | None:
        return next((a for a in self.actions if a.id == action_id), None)

    # ----- as data ---------------------------------------------------------- #

    def to_dict(self) -> dict[str, Any]:
        return _plain(asdict(self))

    def runtime_spec(self) -> dict[str, Any]:
        """What an app's runtime needs to perform this connector's actions: no key, no screen text it does not use."""
        d = self.to_dict()
        return {"id": self.id, "name": self.name, "envPrefix": self.env_prefix(), "baseUrl": self.base_url,
                "auth": d["auth"], "oauth": ({"tokenUrl": self.oauth.token_url, "secretInBody": self.oauth.secret_in_body}
                                             if self.oauth else None),
                "fields": [f.name for f in self.fields],
                "actions": {a["id"]: {"name": a["name"], "request": a["request"], "outputs": dict(a["outputs"]),
                                      "inputs": [i["name"] for i in a["inputs"]]} for a in d["actions"]},
                "errors": d["errors"]}


def _plain(value: Any) -> Any:
    """Tuples of pairs stay lists of pairs; tuples become lists (JSON)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def from_dict(d: dict[str, Any]) -> Connector:
    """A connector from its data (a documentation-made one, as stored). Raises ValueError on a malformed one."""
    if not isinstance(d, dict):
        raise ValueError("a connector is an object")

    def pairs(v: Any) -> tuple[tuple[str, str], ...]:
        if isinstance(v, dict):
            v = list(v.items())
        return tuple((str(a), str(b)) for a, b in (v or ()))

    def req(r: Any) -> Request | None:
        if not r:
            return None
        if not isinstance(r, dict):
            raise ValueError("a request is an object")
        method = str(r.get("method") or "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError(f"method {method!r} is not one Forge sends")
        return Request(method=method, path=str(r.get("path") or ""), query=pairs(r.get("query")),
                       headers=pairs(r.get("headers")), body=r.get("body"),
                       body_type="form" if r.get("body_type") == "form" else "json",
                       ok=tuple(int(x) for x in r.get("ok") or ()))

    cid = str(d.get("id") or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_:\-]{1,63}", cid):
        raise ValueError("a connector's id is short, lower-case letters, digits, _ : -")
    fields = tuple(Field(name=_ident(f.get("name")), label=str(f.get("label") or f.get("name")),
                         secret=bool(f.get("secret")), required=bool(f.get("required")), help=str(f.get("help") or ""),
                         help_url=f.get("help_url") or None, options=tuple(str(o) for o in f.get("options") or ()),
                         obtained=bool(f.get("obtained")))
                   for f in d.get("fields") or [])
    a = d.get("auth") or {}
    auth = Auth(kind=str(a.get("kind") or "none"), token=str(a.get("token") or ""), user=str(a.get("user") or ""),
                password=str(a.get("password") or ""), name=str(a.get("name") or ""))
    if auth.kind not in ("none", "bearer", "basic", "header", "query", "oauth2"):
        raise ValueError(f"auth {auth.kind!r} is not one Forge knows")
    o = d.get("oauth")
    oauth = OAuth(authorize_url=str(o["authorize_url"]), token_url=str(o["token_url"]),
                  scopes=tuple(str(s) for s in o.get("scopes") or ()), params=pairs(o.get("params")),
                  keep=tuple(str(k) for k in o.get("keep") or ()), account_url=str(o.get("account_url") or ""),
                  account=pairs(o.get("account")), secret_in_body=bool(o.get("secret_in_body", True)),
                  client_id_field=str(o.get("client_id_field") or "client_id"),
                  client_secret_field=str(o.get("client_secret_field") or "client_secret"),
                  store=pairs(o.get("store"))) if o else None
    actions = []
    for x in d.get("actions") or []:
        inputs = tuple(Input(name=_ident(i.get("name")), label=str(i.get("label") or i.get("name")),
                             type=str(i.get("type") or "text") if str(i.get("type") or "text") in INPUT_TYPES else "text",
                             required=bool(i.get("required")), help=str(i.get("help") or ""),
                             options=tuple(str(o) for o in i.get("options") or ()))
                       for i in x.get("inputs") or [])
        actions.append(Action(id=_ident(x.get("id")), name=str(x.get("name") or x.get("id")), does=str(x.get("does") or ""),
                              inputs=inputs, request=req(x.get("request")) or Request(), outputs=pairs(x.get("outputs")),
                              writes=bool(x.get("writes", True))))
    return Connector(
        id=cid, name=str(d.get("name") or cid), group=str(d.get("group") or "Business systems"),
        does=str(d.get("does") or ""), serves=str(d.get("serves") or SYSTEM), fields=fields,
        tags=tuple(str(t) for t in d.get("tags") or ()), base_url=str(d.get("base_url") or ""), auth=auth, oauth=oauth,
        test=req(d.get("test")), actions=tuple(actions),
        setup=tuple(SetupItem(id=_ident(s.get("id")), kind=str(s.get("kind") or "note"), label=str(s.get("label") or ""),
                              how=str(s.get("how") or ""), help_url=s.get("help_url") or None) for s in d.get("setup") or []),
        errors=tuple(ErrorRule(match=str(e.get("match") or ""), said=str(e.get("said") or ""), fix=str(e.get("fix") or ""))
                     for e in d.get("errors") or [] if e.get("match")),
        docs_url=d.get("docs_url") or None, origin=str(d.get("origin") or "custom"))


def _ident(value: Any) -> str:
    out = re.sub(r"[^a-z0-9_]+", "_", str(value or "").strip().lower()).strip("_")
    if not out:
        raise ValueError("a name is needed")
    return out[:64]


# --------------------------------------------------------------------------- #
# The catalogue: built-in connectors, and the documentation-made ones loaded from the store
# --------------------------------------------------------------------------- #

def _built_in() -> dict[str, Connector]:
    from services.connections.builtin import BUILT_IN
    return {c.id: c for c in BUILT_IN}


CONNECTORS: dict[str, Connector] = _built_in()
#: Documentation-made connectors, by id, with the organisation each belongs to ("*" when shared with every one).
_CUSTOM: dict[str, tuple[str, Connector]] = {}


def set_custom(entries: Iterable[tuple[str, Connector]]) -> None:
    """Replace the documentation-made connectors known to this process (`services.connections.custom.load`)."""
    _CUSTOM.clear()
    for owner, c in entries:
        if c.id not in CONNECTORS:
            _CUSTOM[c.id] = (owner, c)


def get(connector_id: str) -> Connector | None:
    cid = str(connector_id or "")
    return CONNECTORS.get(cid) or (_CUSTOM[cid][1] if cid in _CUSTOM else None)


def available_to(org_id: Any) -> list[Connector]:
    """The connectors an organisation may connect: the built-in ones, its own, and those shared with everyone."""
    own = [c for owner, c in _CUSTOM.values() if owner in (str(org_id), "*")]
    return list(CONNECTORS.values()) + own


def serving(need_kind: str, need: str = "") -> list[Connector]:
    """The connectors that can serve one need. A business-system need is served by its own connector only."""
    if need_kind == SYSTEM:
        c = get(need.partition(":")[2])
        return [c] if c else []
    return [c for c in CONNECTORS.values() if c.serves == need_kind]


#: Blueprint sign-in providers that are another connector's under a second name.
_SIGN_IN_ALIASES = {"entra": "microsoft", "azure": "microsoft", "azuread": "microsoft"}


def for_sign_in_entry(entry: dict) -> Connector | None:
    """The connector a Blueprint sign-in entry signs in with: by its provider, then by its id (an entry called
    "linkedin" set up as a plain OpenID provider), else plain OpenID; SAML entries by the SAML connector."""
    provider = str(entry.get("provider") or "").lower()
    by = {c.sign_in_provider: c for c in CONNECTORS.values() if c.sign_in_provider}
    if provider == "saml" or str(entry.get("kind") or "") == "saml":
        return by.get("saml")
    provider = _SIGN_IN_ALIASES.get(provider, provider)
    ident = _SIGN_IN_ALIASES.get(str(entry.get("id") or "").lower(), str(entry.get("id") or "").lower())
    if provider in by and provider != "oidc":
        return by[provider]
    return by.get(ident) or by["oidc"]


def need_kind(need: str) -> str | None:
    """"sign_in:google" → "sign_in"; "system:hubspot" → "system"; "email" → "email"; anything else → None."""
    kind, _, rest = str(need or "").partition(":")
    if kind in (SIGN_IN, SYSTEM):
        return kind if rest.strip() else None
    return kind if kind in NEED_KINDS and not rest else None


def needs_of(doc: dict | None) -> list[dict[str, Any]]:
    """What an application's Blueprint says it connects for: its email, each sign-in entry, maps, Mews, and each
    business system a workflow step acts in. [{need, kind, label}]. Read from what the Blueprint declares."""
    doc = doc if isinstance(doc, dict) else {}
    out: list[dict[str, Any]] = []
    from services.smith import email_connect
    if email_connect.declared(doc) or email_connect.sending_steps(doc):
        out.append({"need": EMAIL, "kind": EMAIL, "label": "Email the app sends"})
    sec = doc.get("security") if isinstance(doc.get("security"), dict) else {}
    for entry in ((sec.get("signIn") or {}) if isinstance(sec.get("signIn"), dict) else {}).get("sso") or []:
        if isinstance(entry, dict) and entry.get("id") and for_sign_in_entry(entry) is not None:
            out.append({"need": f"{SIGN_IN}:{entry['id']}", "kind": SIGN_IN,
                        "label": f"Sign in with {entry.get('name') or entry['id']}"})
    from services.smith.maps_key import why_maps
    if why_maps(doc):
        out.append({"need": MAPS, "kind": MAPS, "label": "Maps"})
    if _uses_mews(doc):
        out.append({"need": MEWS, "kind": MEWS, "label": "Mews bookings"})
    for cid in systems_used(doc):
        c = get(cid)
        out.append({"need": f"{SYSTEM}:{cid}", "kind": SYSTEM, "label": c.name if c else cid})
    return out


#: The workflow step type that performs a connector's action (`templates/runtime/connectors`).
STEP_TYPE = "connector_action"


def systems_used(doc: dict) -> list[str]:
    """The connectors an app's workflow steps act in, in the order first used."""
    seen: list[str] = []
    for wf in doc.get("workflows") or []:
        if not isinstance(wf, dict) or wf.get("status") in ("DEPRECATED", "SUPERSEDED"):
            continue
        for step in wf.get("steps") or []:
            config = step.get("config") if isinstance(step, dict) and isinstance(step.get("config"), dict) else {}
            # An action step whose actionType is the connector step (the catalog's variant), or the bare type.
            if isinstance(step, dict) and (str(step.get("type") or "") == STEP_TYPE
                                           or (step.get("type") == "action" and config.get("actionType") == STEP_TYPE)):
                cid = str(config.get("connector") or "")
                if cid and cid not in seen:
                    seen.append(cid)
    return seen


def _uses_mews(doc: dict) -> bool:
    live = [r for r in doc.get("integrations") or [] if isinstance(r, dict)
            and r.get("status") not in ("DEPRECATED", "SUPERSEDED")]
    if any(str(r.get("provider") or "").lower() == "mews" for r in live):
        return True
    stack = [doc.get("workflows")]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            auth = node.get("auth")
            if isinstance(auth, dict) and str(auth.get("provider") or "").lower() == "mews":
                return True
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return False


def mask(value: str) -> str:
    """What a screen shows of a secret: its last four."""
    from services.payments.providers import mask as _mask
    return _mask(value)


def card(c: Connector) -> dict[str, Any]:
    """A connector as the screens show it: what it is, what it asks for, what it can do. No request templates."""
    return {"id": c.id, "name": c.name, "group": c.group, "does": c.does, "serves": c.serves, "tags": list(c.tags),
            "origin": c.origin, "docsUrl": c.docs_url, "signIn": bool(c.oauth), "testable": True,
            "fields": [{"name": f.name, "label": f.label, "secret": f.secret, "required": f.required, "help": f.help,
                        "helpUrl": f.help_url, "options": list(f.options), "long": f.long} for f in c.typed_fields()],
            "actions": [{"id": a.id, "name": a.name, "does": a.does, "writes": a.writes,
                         "inputs": [{"name": i.name, "label": i.label, "type": i.type, "required": i.required,
                                     "help": i.help, "options": list(i.options)} for i in a.inputs],
                         "outputs": [n for n, _p in a.outputs]} for a in c.actions],
            "setup": [{"id": s.id, "kind": s.kind, "label": s.label, "how": s.how, "helpUrl": s.help_url} for s in c.setup]}


def catalogue(org_id: Any = None) -> list[dict[str, Any]]:
    """The connectors as the screens show them."""
    return [card(c) for c in (available_to(org_id) if org_id is not None else CONNECTORS.values())]


__all__ = ["CONNECTORS", "EMAIL", "MAPS", "MEWS", "NEED_KINDS", "NEED_WORDS", "SIGN_IN", "STEP_TYPE", "SYSTEM", "Action",
           "Auth", "Connector", "ErrorRule", "Field", "Input", "OAuth", "Request", "SetupItem", "available_to", "card",
           "catalogue", "for_sign_in_entry", "from_dict", "get", "mask", "need_kind", "needs_of", "serving", "set_custom",
           "systems_used"]

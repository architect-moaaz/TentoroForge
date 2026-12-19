"""The systems an organisation can connect: one description each, read by the Connections screens, the
application's Connections tab, the publish and the preview.

A connector says, in the words a business analyst reads:
- what it is for (`does`) and which application needs it can serve (`serves`: "email", "sign_in", "maps", "mews");
- the values it is signed in with (`fields`), each with a plain label and where to find it;
- how those values reach an application (`env_for`): under which names, for which need.

The mail, maps and Mews connectors take their fields from the registry the Integrations page already used
(`services.node_config_specs`), so there is one list of keys, not two. Sign-in connectors name their keys after
the application's sign-in entry (`SSO_<ENTRY>_CLIENT_ID`), so one connector serves any entry.

Payments are not here: a payment gateway (`models.payment_gateway`) is already a connection with a Test and a
Live set of keys, chosen per application, and Connections shows them as they are.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: The kinds of need an application points at a connection for. A sign-in need names its entry: "sign_in:google".
EMAIL, SIGN_IN, MAPS, MEWS = "email", "sign_in", "maps", "mews"
NEED_KINDS = (EMAIL, SIGN_IN, MAPS, MEWS)
NEED_WORDS = {EMAIL: "email", SIGN_IN: "sign-in", MAPS: "maps", MEWS: "Mews bookings"}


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


@dataclass(frozen=True)
class Connector:
    id: str
    name: str
    group: str                         # Email · Sign-in · Maps · Business systems
    does: str                          # one line, in plain words
    serves: str                        # the need kind it can serve
    fields: tuple[Field, ...] = ()
    #: The Integrations provider whose rows held these keys before Connections (`platform_integrations.provider`).
    legacy_provider: str | None = None
    #: The Blueprint sign-in provider this connector signs people in with (sign-in connectors only).
    sign_in_provider: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def field(self, name: str) -> Field | None:
        return next((f for f in self.fields if f.name == name), None)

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
        # One stored key an app reads under several names (`KEY_ALIASES`: the map key for page, server and phone).
        return with_aliases({f.name: values[f.name] for f in self.fields if values.get(f.name)})

    def names_for(self, need: str) -> set[str]:
        """Every name this connector could give the application for one need (set or not)."""
        from services.node_config_specs import KEY_ALIASES
        if self.serves == SIGN_IN:
            from services.blueprint.projection import sso_secret_names
            return set(sso_secret_names(need.split(":", 1)[1] if ":" in need else need).values())
        return {f.name for f in self.fields} | {n for f in self.fields for n in KEY_ALIASES.get(f.name, ())}

    def names_given(self, fields: set[str], need: str) -> set[str]:
        """The names `env_for` gives for one need when these fields are set: names only, for presence."""
        return set(self.env_for({f: "set" for f in fields}, need))

    def lead_field(self) -> str | None:
        """The field whose presence means this system is set up at all: the first required one."""
        return next((f.name for f in self.fields if f.required), None)

    def side_of(self, values: dict[str, str]) -> str | None:
        """Which side a set of keys is for, when the keys themselves say so; None when they do not."""
        if self.id == "mews":
            env = str(values.get("MEWS_ENVIRONMENT") or "demo").lower()
            return "live" if env == "production" else "test"
        return None

    def fixed_issuer(self) -> str:
        """The provider's own issuer, when it has one (`services.smith.sign_in_connect`): one source for it."""
        if not self.sign_in_provider:
            return ""
        from services.smith.sign_in_connect import service_named
        svc = service_named(self.sign_in_provider)
        return (svc.fixed_issuer or "") if svc else ""

    def missing(self, values: dict[str, str]) -> list[str]:
        """The required fields not set, by label."""
        return [f.label for f in self.fields if f.required and not values.get(f.name)]


#: The sender's address every mail connector carries: the runtime reads one name for it whichever sends.
_FROM = Field("FORGE_EMAIL_FROM", "Send as (the address people see)", help="For example welcome@yourcompany.com.")


def _registry_fields(provider: str, *, extra: tuple[Field, ...] = (), required: tuple[str, ...] = ()) -> tuple[Field, ...]:
    from services.node_config_specs import keys_for_provider
    out = [Field(k.key, k.label, secret=k.kind == "password", required=k.required or k.key in required,
                 help_url=k.help_url, options=tuple(k.options or ())) for k in keys_for_provider(provider)
           if k.key != _FROM.name and not getattr(k, "platform_only", False)]
    names = {f.name for f in out}
    return tuple(out) + tuple(f for f in extra if f.name not in names)


def _sign_in(cid: str, name: str, provider: str, *, asks_issuer: bool = False, tenant: bool = False) -> Connector:
    fields = [Field("client_id", "Client ID", required=True, help=f"From the app you registered with {name}."),
              Field("client_secret", "Client secret", secret=True, required=True, help=f"From the same app at {name}.")]
    if tenant or asks_issuer:
        fields.insert(0, Field("issuer", "Sign-in address (issuer)", required=not tenant,
                               help="Leave empty for any Microsoft account, or your organisation's: https://login.microsoftonline.com/<tenant>/v2.0."
                               if tenant else "The provider's issuer address, e.g. https://accounts.example.com."))
    return Connector(cid, f"{name} sign-in", "Sign-in", f"Lets people sign in with their {name} account.", SIGN_IN,
                     tuple(fields), sign_in_provider=provider)


def _build() -> dict[str, Connector]:
    cs = [
        Connector("smtp", "Your mail server", "Email", "Sends the app's email through your own mail server.", EMAIL,
                  _registry_fields("smtp", extra=(_FROM,), required=("SMTP_HOST",)), legacy_provider="smtp",
                  tags=("mail", "smtp", "email")),
        Connector("msgraph", "Microsoft 365 mail", "Email", "Sends the app's email from a Microsoft 365 mailbox.", EMAIL,
                  _registry_fields("msgraph", extra=(_FROM,)), legacy_provider="msgraph",
                  tags=("outlook", "office", "exchange", "email")),
        Connector("resend", "Resend", "Email", "Sends the app's email through Resend.", EMAIL,
                  _registry_fields("resend", extra=(_FROM,), required=("RESEND_API_KEY",)), legacy_provider="resend",
                  tags=("email",)),
        _sign_in("google", "Google", "google"),
        _sign_in("microsoft", "Microsoft", "microsoft", tenant=True),
        _sign_in("linkedin", "LinkedIn", "linkedin"),
        _sign_in("oidc", "Other OpenID", "oidc", asks_issuer=True),
        Connector("google_maps", "Google Maps", "Maps", "Shows maps and finds addresses in the app.", MAPS,
                  _registry_fields("google_maps", required=("GOOGLE_MAPS_API_KEY",)), legacy_provider="google_maps",
                  tags=("map", "places", "address")),
        Connector("mews", "Mews", "Business systems", "Reads and changes hotel bookings in Mews.", MEWS,
                  _registry_fields("mews"), legacy_provider="mews", tags=("hotel", "pms", "booking")),
    ]
    return {c.id: c for c in cs}


CONNECTORS: dict[str, Connector] = _build()


def get(connector_id: str) -> Connector | None:
    return CONNECTORS.get(str(connector_id or ""))


def serving(need_kind: str) -> list[Connector]:
    """The connectors that can serve one kind of need, in the order they are offered."""
    return [c for c in CONNECTORS.values() if c.serves == need_kind]


#: Blueprint sign-in providers that are another connector's under a second name.
_SIGN_IN_ALIASES = {"entra": "microsoft", "azure": "microsoft", "azuread": "microsoft"}


def for_sign_in_entry(entry: dict) -> Connector | None:
    """The connector a Blueprint sign-in entry signs in with: by its provider, then by its id (an entry called
    "linkedin" set up as a plain OpenID provider), else plain OpenID. SAML is not a connector yet: None."""
    provider = str(entry.get("provider") or "").lower()
    if provider == "saml" or str(entry.get("kind") or "") == "saml":
        return None
    provider = _SIGN_IN_ALIASES.get(provider, provider)
    ident = _SIGN_IN_ALIASES.get(str(entry.get("id") or "").lower(), str(entry.get("id") or "").lower())
    by = {c.sign_in_provider: c for c in CONNECTORS.values() if c.sign_in_provider}
    if provider in by and provider != "oidc":
        return by[provider]
    return by.get(ident) or by["oidc"]


def need_kind(need: str) -> str | None:
    """"sign_in:google" → "sign_in"; "email" → "email"; anything else → None."""
    kind, _, rest = str(need or "").partition(":")
    if kind == SIGN_IN:
        return SIGN_IN if rest.strip() else None
    return kind if kind in NEED_KINDS and not rest else None


def needs_of(doc: dict | None) -> list[dict[str, Any]]:
    """What an application's Blueprint says it connects for: its email, each sign-in entry, maps, Mews.
    [{need, kind, label}]. Read from what the Blueprint declares, never guessed from words."""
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
    return out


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


def catalogue() -> list[dict[str, Any]]:
    """The connectors as the screens show them."""
    return [{"id": c.id, "name": c.name, "group": c.group, "does": c.does, "serves": c.serves, "tags": list(c.tags),
             "fields": [{"name": f.name, "label": f.label, "secret": f.secret, "required": f.required, "help": f.help,
                         "helpUrl": f.help_url, "options": list(f.options)} for f in c.fields]}
            for c in CONNECTORS.values()]


__all__ = ["CONNECTORS", "EMAIL", "MAPS", "MEWS", "NEED_KINDS", "NEED_WORDS", "SIGN_IN", "Connector", "Field", "catalogue",
           "for_sign_in_entry", "get", "mask", "need_kind", "needs_of", "serving"]

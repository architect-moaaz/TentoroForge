"""WHERE AN ORGANISATION'S APPS ARE HOSTED: Vercel, or the organisation's own
Azure subscription (Settings → Integrations → Microsoft Azure).

An organisation that set its Azure keys publishes there; one that set none
publishes to Vercel, as every organisation did before. One that set SOME is
refused, by name of what is missing: silently publishing to Vercel would put
an app and its data outside the tenant the organisation asked for.

An app stays where its first publish put it (`app_target`): moving a live app
between hosts moves its data, which a publish does not do. An app hosted on
Azure whose organisation later removed the keys is refused, not moved.

The keys are read from the platform store and never reach an app
(`platform_only` in `node_config_specs`)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

PROVIDER = "azure"
VERCEL = "vercel"
AZURE = "azure"

#: Without these Forge cannot reach the subscription.
REQUIRED = (
    "AZURE_TENANT_ID",
    "AZURE_CLIENT_ID",
    "AZURE_CLIENT_SECRET",
    "AZURE_SUBSCRIPTION_ID",
    "AZURE_RESOURCE_GROUP",
    "AZURE_LOCATION",
)
#: What Forge makes in the resource group when these are not given.
OPTIONAL = (
    "AZURE_POSTGRES_SERVER",
    "AZURE_POSTGRES_ADMIN_USER",
    "AZURE_POSTGRES_ADMIN_PASSWORD",
    "AZURE_POSTGRES_SKU",
    "AZURE_CONTAINER_REGISTRY",
    "AZURE_CONTAINERAPPS_ENVIRONMENT",
)
KEYS = REQUIRED + OPTIONAL

#: The labels the settings page shows, used when saying what is missing.
LABELS = {
    "AZURE_TENANT_ID": "Directory (tenant) ID",
    "AZURE_CLIENT_ID": "Application (client) ID",
    "AZURE_CLIENT_SECRET": "Client secret",
    "AZURE_SUBSCRIPTION_ID": "Subscription ID",
    "AZURE_RESOURCE_GROUP": "Resource group",
    "AZURE_LOCATION": "Region",
}


class AzureIncomplete(Exception):
    """Some Azure keys are set and some required ones are not."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        names = ", ".join(LABELS.get(k, k) for k in missing)
        super().__init__(
            f"Azure hosting is partly set up: {names} still to set in Settings → Integrations → "
            "Microsoft Azure. Nothing was published (an app goes to Azure only when every Azure "
            "setting is there, and never to Vercel instead while some are).")


@dataclass(frozen=True)
class AzureConfig:
    tenant_id: str
    client_id: str
    client_secret: str
    subscription_id: str
    resource_group: str
    location: str
    postgres_server: str = ""
    postgres_admin_user: str = ""
    postgres_admin_password: str = ""
    postgres_sku: str = ""
    registry: str = ""
    environment: str = ""


def from_values(values: dict[str, str]) -> AzureConfig | None:
    """The configuration from decrypted values; None when no Azure key is set;
    `AzureIncomplete` when some are and a required one is not."""
    got = {k: str(values.get(k) or "").strip() for k in KEYS}
    if not any(got.values()):
        return None
    missing = [k for k in REQUIRED if not got[k]]
    if missing:
        raise AzureIncomplete(missing)
    server_given = bool(got["AZURE_POSTGRES_SERVER"])
    if server_given and not (got["AZURE_POSTGRES_ADMIN_USER"] and got["AZURE_POSTGRES_ADMIN_PASSWORD"]):
        raise AzureIncomplete([k for k in ("AZURE_POSTGRES_ADMIN_USER", "AZURE_POSTGRES_ADMIN_PASSWORD")
                               if not got[k]])
    return AzureConfig(
        tenant_id=got["AZURE_TENANT_ID"], client_id=got["AZURE_CLIENT_ID"],
        client_secret=got["AZURE_CLIENT_SECRET"], subscription_id=got["AZURE_SUBSCRIPTION_ID"],
        resource_group=got["AZURE_RESOURCE_GROUP"], location=got["AZURE_LOCATION"].replace(" ", "").lower(),
        postgres_server=got["AZURE_POSTGRES_SERVER"].lower(), postgres_admin_user=got["AZURE_POSTGRES_ADMIN_USER"],
        postgres_admin_password=got["AZURE_POSTGRES_ADMIN_PASSWORD"], postgres_sku=got["AZURE_POSTGRES_SKU"],
        registry=got["AZURE_CONTAINER_REGISTRY"].lower(), environment=got["AZURE_CONTAINERAPPS_ENVIRONMENT"].lower(),
    )


async def load(org_id: Any, db: Any) -> AzureConfig | None:
    """The organisation's Azure configuration, or None when it set none."""
    if org_id is None:
        return None
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.platform_integrations_crypto import decrypt
    rows = (await db.execute(select(PlatformIntegration).where(
        PlatformIntegration.org_id == org_id, PlatformIntegration.provider == PROVIDER))).scalars().all()
    values: dict[str, str] = {}
    for row in rows:
        if not row.value_ct or not row.value_iv:
            continue
        try:
            values[row.key] = decrypt(row.provider, row.value_ct, row.value_iv)
        except Exception:  # noqa: BLE001 — an unreadable key reads as not set, and is said as missing
            logger.warning("[azure] could not decrypt %s for org %s", row.key, org_id)
    return from_values(values)


async def remember(org_id: Any, db: Any, values: dict[str, str]) -> None:
    """Keep what Forge made in the subscription (the database server it
    created and that server's administrator) in the organisation's own
    store, encrypted, so the next publish uses the same one."""
    from sqlalchemy import select

    from models.platform_integration import PlatformIntegration
    from services.platform_integrations_crypto import encrypt
    for key, value in values.items():
        ct, iv = encrypt(PROVIDER, value)
        row = (await db.execute(select(PlatformIntegration).where(
            PlatformIntegration.org_id == org_id, PlatformIntegration.provider == PROVIDER,
            PlatformIntegration.key == key))).scalars().first()
        if row is None:
            db.add(PlatformIntegration(org_id=org_id, provider=PROVIDER, key=key, value_ct=ct, value_iv=iv))
        else:
            row.value_ct, row.value_iv = ct, iv
    await db.commit()


async def app_target(project_id: Any, db: Any) -> str | None:
    """Where the app's first publish put it, or None before any publish made
    something somewhere (a row that holds a database or an app)."""
    from sqlalchemy import or_, select

    from models.deployment import Deployment
    row = (await db.execute(
        select(Deployment.target)
        .where(Deployment.project_id == project_id,
               or_(Deployment.neon_project_id.isnot(None), Deployment.vercel_project_id.isnot(None),
                   Deployment.resources.isnot(None)))
        .order_by(Deployment.created_at.asc()).limit(1))).first()
    return str(row[0]) if row else None


async def choose(project: Any, db: Any) -> tuple[str, AzureConfig | None]:
    """Where this publish goes: ("azure", config) or ("vercel", None).

    Raises `AzureIncomplete` for a partial setup, and `AzureMissing` for an
    app on Azure whose organisation has no Azure keys any more."""
    config = await load(project.org_id, db)        # AzureIncomplete propagates
    placed = await app_target(project.id, db)
    if placed == AZURE:
        if config is None:
            raise AzureMissing()
        return AZURE, config
    if placed == VERCEL:
        return VERCEL, None
    return (AZURE, config) if config is not None else (VERCEL, None)


class AzureMissing(Exception):
    def __init__(self) -> None:
        super().__init__(
            "This app is hosted in your Azure subscription, and your organisation's Azure settings "
            "are no longer there (Settings → Integrations → Microsoft Azure). Nothing was published.")


__all__ = ["AZURE", "AzureConfig", "AzureIncomplete", "AzureMissing", "KEYS", "OPTIONAL", "PROVIDER",
           "REQUIRED", "VERCEL", "app_target", "choose", "from_values", "load", "remember"]

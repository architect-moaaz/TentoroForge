"""The product-model review shows what the build will cost, and the spend gate checks the same figure."""
from __future__ import annotations

import json
import os
import time
import uuid

import pytest

from services.blueprint.service import BlueprintService

pytestmark = pytest.mark.asyncio


async def _project(org_id, owner_id, root, short, pages):
    from database import async_session
    from models.project import Project
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=short, domain="shop")
    svc.doc["pages"] = [{"id": f"PAGE-{i:03d}", "name": f"P{i}", "status": "APPROVED"} for i in range(pages)]
    svc.save()
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=short, output_dir=str(root / short)))
        await db.commit()
    return pid


async def test_the_review_says_what_the_build_will_cost(auth_client, org_id, tmp_path):
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    for i, n in enumerate((10, 20, 30)):
        await _project(org_id, me, tmp_path, f"past{i}xyz", n)
    target = await _project(org_id, me, tmp_path, "nowapp12", 25)
    now = time.time()
    with open(os.environ["FORGE_USAGE_LOG"], "a") as f:
        for i, n in enumerate((10, 20, 30)):               # $2 a screen
            for _ in range(25):
                f.write(json.dumps({"ts": now - 60, "project": f"past{i}xyz", "phase": "build", "org": org_id,
                                    "est_cost_usd": 2 * n / 25}) + "\n")
    r = await auth_client.get(f"/api/projects/{target}/build-estimate")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["basis"] == "organisation" and out["screens"] == 25 and round(out["usd"]) == 50
    assert out["enough"] is True

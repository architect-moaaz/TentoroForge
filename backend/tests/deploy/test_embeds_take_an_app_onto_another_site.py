"""APP SETTINGS → EMBEDS (2026-12-17).

DITANS asked for its open jobs on its WordPress site; a plugin was written by
hand. Now Forge makes one for any feed an app carries (`api/feeds/<name>`), for
the side chosen, and an `<iframe>` snippet for any public page. The plugin is
made without a key and holds none: the site's owner pastes the key into the
plugin's settings, and only the WordPress server sends it.
"""
from __future__ import annotations

import asyncio
import inspect
import io
import json
import re
import shutil
import subprocess
import types
import uuid
import zipfile
from pathlib import Path

import pytest

#: The DITANS jobs feed as it runs on Test (trimmed to what discovery reads).
JOBS_ROUTE = '''/**
 * The jobs feed: DITANS's open jobs for a website's job board.
 *
 *   GET /api/feeds/jobs?q=&city=&country=&employmentType=&page=1&limit=50
 *   GET /api/feeds/jobs?id=<job id>                       (one job)
 *   Authorization: Bearer <key made in Forge → App settings → API keys>
 */
import { asCaller, callerOf, unauthorised } from "@/lib/api-keys";

function face(j: AnyJob) {
  return { id: j.id, title: j.title, employer, city: j.city ?? null, description: j.description ?? null,
    url: `${origin}/jobs/${j.id}` };
}

export async function GET(request: Request) {
  const id = text(url.searchParams.get("id"), 64);
  for (const f of ["city", "country", "employmentType"] as const) {
    const v = text(url.searchParams.get(f));
  }
  const page = Math.max(Number(url.searchParams.get("page")) || 1, 1);
  const limit = Math.min(Math.max(Number(url.searchParams.get("limit")) || 50, 1), 100);
  const search = text(url.searchParams.get("q"));
}
'''

#: A key as the platform makes them: what must never be in a download.
KEY_SHAPE = re.compile(r"fk_(?:live|test)_[A-Za-z0-9_-]{16,}")


def _app(tmp_path: Path, name: str = "DITANS Health") -> types.SimpleNamespace:
    (tmp_path / ".forge/blueprint").mkdir(parents=True)
    (tmp_path / ".forge/blueprint/current.json").write_text(json.dumps({
        "designSystem": {"colors": {"primary": "#0443fa"}},
        "pages": [
            {"id": "PAGE-020", "name": "Public Job Board", "route": "/jobs", "access": "public"},
            {"id": "PAGE-021", "name": "Public Job Detail", "route": "/jobs/[id]", "access": "public"},
            {"id": "PAGE-001", "name": "Job reports", "route": "/admin/reports", "access": "role_restricted"},
            {"id": "PAGE-002", "name": "My profile", "route": "/me", "access": "authenticated"},
        ]}))
    feed = tmp_path / "app/src/app/api/feeds/jobs"
    feed.mkdir(parents=True)
    (feed / "route.ts").write_text(JOBS_ROUTE)
    return types.SimpleNamespace(id=uuid.uuid4(), output_dir=str(tmp_path), short_id="wzml1sa6", name=name,
                                 org_id=uuid.uuid4())


def _files(data: bytes) -> dict[str, str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n).decode("utf-8") for n in z.namelist()}


SIDES = {"test": {"published": True, "address": "https://wzml1sa6-test.vercel.app"},
         "production": {"published": True, "address": "https://ditans-health.apps.tentoro.ai"}}


def _plugin(app, environment: str, **kw) -> tuple[str, dict[str, str]]:
    from services.deploy import embeds
    feed = embeds.feeds(app.output_dir)[0]
    name, data = embeds.wordpress_plugin(app_name=app.name, short_id=app.short_id, feed=feed,
                                         environment=environment, site=SIDES[environment]["address"], **kw)
    return name, _files(data)


# ── what the app has ──

def test_a_feed_is_found_with_the_parameters_its_route_reads(tmp_path):
    from services.deploy import embeds
    [feed] = embeds.feeds(_app(tmp_path).output_dir)
    assert feed["name"] == "jobs" and feed["path"] == "/api/feeds/jobs"
    assert feed["params"] == ["q", "city", "country", "employmentType", "page", "limit", "id"]
    assert feed["filters"] == ["city", "country", "employmentType"] and feed["search"] and feed["paging"]
    assert feed["summary"] == "The jobs feed: DITANS's open jobs for a website's job board."
    # A card starts from the fields the route writes.
    assert feed["layout"]["title"] == "{title}" and feed["layout"]["link"] == "url"
    assert feed["layout"]["description"] == "description"


def test_an_app_without_feeds_has_none(tmp_path):
    from services.deploy import embeds
    assert embeds.feeds(str(tmp_path)) == [] and embeds.feeds(None) == []


def test_only_public_pages_are_offered_and_their_address_parts_are_named(tmp_path):
    from services.deploy import embeds
    pages = embeds.public_pages(_app(tmp_path).output_dir)
    assert [(p["route"], p["params"]) for p in pages] == [("/jobs", []), ("/jobs/[id]", ["id"])]


# ── the plugin ──

def test_the_plugin_holds_no_key_and_takes_none(tmp_path, monkeypatch):
    from services.deploy import app_keys, embeds
    params = inspect.signature(embeds.wordpress_plugin).parameters
    assert not [p for p in params if "key" in p.lower() or "secret" in p.lower() or "token" in p.lower()]
    # Even with live keys of this app about, none reaches a download.
    keys = [app_keys.mint("test"), app_keys.mint("production")]
    for side in ("test", "production"):
        _name, files = _plugin(_app(tmp_path / side), side)
        for path, text in files.items():
            assert not KEY_SHAPE.search(text), path
            assert not any(k in text for k in keys)
        php = next(t for p, t in files.items() if p.endswith(".php"))
        # The key field is a password box that never prints the saved key back.
        assert 'type="password"' in php and 'name="<?php echo esc_attr($o); ?>[api_key]" value=""' in php
        assert "'api_key' => ''" in php and "substr($s['api_key'], -4)" in php
        # It is sent from the server only, in a header.
        assert "'Authorization' => 'Bearer ' . $s['api_key']" in php and "wp_remote_get" in php
        assert "current_user_can('manage_options') ? $error->get_error_message()" in php


def test_each_side_gets_its_own_address_name_and_key_hint(tmp_path):
    app = _app(tmp_path)
    test_name, test = _plugin(app, "test")
    prod_name, prod = _plugin(app, "production")
    assert test_name == "ditans-health-jobs-test.zip" and prod_name == "ditans-health-jobs.zip"
    test_php = test["ditans-health-jobs-test/ditans-health-jobs-test.php"]
    prod_php = prod["ditans-health-jobs/ditans-health-jobs.php"]
    assert "'site' => 'https://wzml1sa6-test.vercel.app'" in test_php and "'side' => 'test'" in test_php
    assert "'site' => 'https://ditans-health.apps.tentoro.ai'" in prod_php and "'side' => 'production'" in prod_php
    assert "apps.tentoro.ai" not in test_php and "vercel.app" not in prod_php
    assert "'path' => '/api/feeds/jobs'" in test_php
    assert "Plugin Name:       DITANS Health jobs (Test)" in test_php and "Plugin Name:       DITANS Health jobs\n" in prod_php
    assert "https://wzml1sa6-test.vercel.app/api/feeds/jobs" in test["ditans-health-jobs-test/readme.txt"]
    assert set(test) == {"ditans-health-jobs-test/ditans-health-jobs-test.php", "ditans-health-jobs-test/readme.txt",
                         "ditans-health-jobs-test/assets/ditans-health-jobs-test.css"}
    # Two sides can be installed side by side: nothing PHP names is shared.
    assert "function ditans_health_jobs_test_fetch(" in test_php and "function ditans_health_jobs_fetch(" in prod_php
    assert "add_shortcode('ditans_health_jobs_test'" in test_php


def test_the_layout_and_filters_chosen_in_forge_are_the_plugins_defaults(tmp_path):
    _name, files = _plugin(_app(tmp_path), "production", menus=["city", "nope"], button="View & apply",
                           layout={"subtitle": "{employer.name}", "facts": "{city}, {country}\n{employmentType}"},
                           accent_color="#0443fa")
    php = files["ditans-health-jobs/ditans-health-jobs.php"]
    assert "'menus' => array('city')" in php and "'button' => 'View & apply'" in php
    assert "'subtitle' => '{employer.name}'" in php and "'facts' => '{city}, {country}\n{employmentType}'" in php
    assert "--ff-accent: #0443fa;" in files["ditans-health-jobs/assets/ditans-health-jobs.css"]
    # A yes/no filter is sent back as the feed writes it (PHP would send "1" and nothing).
    assert "is_bool($v) ? ($v ? 'true' : 'false') : $v" in php


def test_what_a_person_typed_cannot_break_out_of_the_plugin(tmp_path):
    app = _app(tmp_path, name="O'Brien */ <?php evil(); ?> Jobs")
    _name, files = _plugin(app, "test", layout={"title": "{title}' . evil() . '", "footer": "__FF_PREFIX__"},
                           button="x'); evil(); //")
    php = next(t for p, t in files.items() if p.endswith(".php"))
    # The name cannot close the header comment early: the plugin's code starts where the template's does.
    header, rest = php.split("*/", 1)
    assert "Plugin Name:       O'Brien * / evil(); Jobs jobs (Test)" in header and "?>" not in header
    assert rest.startswith("\n\n/*\n * Made by Forge")
    assert "'title' => '{title}\\' . evil() . \\''" in php
    assert "'footer' => '__FF_PREFIX__'" in php        # typed text is not read as a template token
    assert "'button' => 'x\\'); evil(); //'" in php


@pytest.mark.skipif(not shutil.which("php"), reason="no php on this machine")
def test_the_generated_php_parses(tmp_path):
    for side in ("test", "production"):
        _name, files = _plugin(_app(tmp_path / side, name="O'Brien */ Jobs"), side,
                               layout={"facts": "{a}\n{b}"}, button="it's")
        path = tmp_path / f"{side}.php"
        path.write_text(next(t for p, t in files.items() if p.endswith(".php")))
        out = subprocess.run(["php", "-l", str(path)], capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stdout + out.stderr


def test_a_side_without_an_address_is_refused(tmp_path):
    from services.deploy import embeds
    app = _app(tmp_path)
    with pytest.raises(embeds.EmbedRefused):
        embeds.wordpress_plugin(app_name=app.name, short_id=app.short_id, feed=embeds.feeds(app.output_dir)[0],
                                environment="test", site="")
    with pytest.raises(embeds.EmbedRefused):
        embeds.wordpress_plugin(app_name=app.name, short_id=app.short_id, feed=embeds.feeds(app.output_dir)[0],
                                environment="staging", site="https://x.test")


# ── the routes ──

def _route_env(tmp_path, monkeypatch, sides=SIDES):
    from routers import app_embeds
    app = _app(tmp_path)

    async def project(project_id, user, db):
        return app

    async def where(project_id, user, db):
        return sides

    monkeypatch.setattr(app_embeds, "get_project_with_auth", project)
    monkeypatch.setattr(app_embeds, "_sides", where)
    return app_embeds, app


def test_the_download_route_answers_a_zip_for_the_side_asked(tmp_path, monkeypatch):
    app_embeds, app = _route_env(tmp_path, monkeypatch)
    res = asyncio.run(app_embeds.wordpress_plugin(app.id, app_embeds.PluginAsk(feed="jobs", environment="production"),
                                                  object(), object()))
    assert res.media_type == "application/zip"
    assert res.headers["content-disposition"] == 'attachment; filename="ditans-health-jobs.zip"'
    assert res.headers["access-control-expose-headers"] == "Content-Disposition"
    php = _files(res.body)["ditans-health-jobs/ditans-health-jobs.php"]
    assert "'site' => 'https://ditans-health.apps.tentoro.ai'" in php and not KEY_SHAPE.search(php)
    listed = asyncio.run(app_embeds.list_embeds(app.id, object(), object()))
    assert [f["name"] for f in listed["feeds"]] == ["jobs"] and listed["sides"] == SIDES
    assert [p["route"] for p in listed["pages"]] == ["/jobs", "/jobs/[id]"]


def test_the_download_route_refuses_an_unpublished_side_and_an_unknown_feed(tmp_path, monkeypatch):
    from fastapi import HTTPException
    app_embeds, app = _route_env(tmp_path, monkeypatch, sides={
        "test": SIDES["test"], "production": {"published": False, "address": None}})
    with pytest.raises(HTTPException) as unpublished:
        asyncio.run(app_embeds.wordpress_plugin(app.id, app_embeds.PluginAsk(feed="jobs", environment="production"),
                                                object(), object()))
    assert unpublished.value.status_code == 409
    with pytest.raises(HTTPException) as unknown:
        asyncio.run(app_embeds.wordpress_plugin(app.id, app_embeds.PluginAsk(feed="nope", environment="test"),
                                                object(), object()))
    assert unknown.value.status_code == 404


def test_the_routes_are_mounted():
    import main
    paths = {getattr(r, "path", "") for r in main.app.routes}
    assert "/api/projects/{project_id}/embeds" in paths
    assert "/api/projects/{project_id}/embeds/wordpress" in paths

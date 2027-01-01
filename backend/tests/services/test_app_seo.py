"""App settings → SEO (2026-12-31): how an application appears in search and
when a link to it is shared. The owner's settings are a Blueprint version; what
the app reads is resolved from them (`src/contracts/seo.json`) — every page's
title in the app's shape, its description, and whether search may list it. A
page behind sign-in, a sign-in page and the test version are never listed;
the layout asks `lib/seo` for each page's metadata, the middleware hands it the
path, and an app's own robots or sitemap file is left as it is.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services import app_seo as S
from services.blueprint import seo
from services.blueprint.service import BlueprintService

OLD_LAYOUT = '''import type { Metadata, Viewport } from "next";
import "./globals.css";
import NavProgress from "@/components/NavProgress";

const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\\/+$/, "");

export const metadata: Metadata = {
  title: "Corner Shop",
  description: "Corner Shop — a retail application",
  manifest: `${BASE}/manifest.webmanifest`,
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body suppressHydrationWarning>
        <NavProgress />
        {children}
      </body>
    </html>
  );
}
'''


def _page(pid: str, name: str, route: str, access: str = "authenticated", pattern: str = "entity_list") -> dict:
    return {"id": pid, "name": name, "route": route, "purpose": f"{name}.", "pattern": pattern, "access": access}


@pytest.fixture
def app(tmp_path: Path) -> Path:
    svc = BlueprintService.create(output_dir=tmp_path, app_id="shop", name="Corner Shop", domain="retail")
    svc.doc["pages"] = [
        _page("PAGE-001", "Home", "/", "public", "dashboard"),
        _page("PAGE-002", "Products", "/products", "public"),
        _page("PAGE-003", "Product", "/products/[id]", "public", "record_workspace"),
        _page("PAGE-004", "Orders", "/orders"),
        _page("PAGE-005", "Sign in", "/login", "public", "auth"),
    ]
    svc.save()
    root = tmp_path / "app"
    (root / "src/app").mkdir(parents=True)
    (root / "src/app/layout.tsx").write_text(OLD_LAYOUT, "utf-8")
    return tmp_path


def _contract(out: Path) -> dict:
    return json.loads((out / "app" / seo.CONTRACT).read_text("utf-8"))


def test_every_page_is_resolved_with_defaults_and_only_public_pages_are_listed(app):
    doc = BlueprintService.load(output_dir=str(app)).doc
    got = seo.resolve(doc)
    by = {p["route"]: p for p in got["pages"]}
    assert got["name"] == "Corner Shop" and got["index"] is True
    assert by["/products"]["title"] == "Products · Corner Shop"
    # Exact routes are matched before ones with a record in them.
    routes = [p["route"] for p in got["pages"]]
    assert routes.index("/products") < routes.index("/products/[id]")
    assert by["/products"]["index"] and by["/products/[id]"]["index"] and by["/"]["index"]
    assert not by["/orders"]["index"] and not by["/orders"]["public"]
    assert not by["/login"]["index"], "a sign-in page is never listed"
    assert by["/products/[id]"]["pattern"] == "^/products/[^/]+$"


def test_a_save_is_a_version_and_reaches_the_app(app):
    out = S.save(app, {
        "titleTemplate": "%s | Corner Shop",
        "description": "Fresh food, delivered.",
        "image": "https://cdn.example.com/card.png",
        "siteUrl": "shop.example.com/",
        "verification": {"google": '<meta name="google-site-verification" content="abc123" />'},
        "headTags": [{"id": "Analytics", "kind": "script", "src": "https://stats.example.com/s.js",
                      "attrs": {"data-site": "shop"}}],
        "pages": [{"page": "PAGE-002", "title": "All products", "description": "Everything we sell.",
                   "schemaType": "CollectionPage"},
                  {"page": "PAGE-001", "index": False}],
    })
    assert out["edited_paths"], out
    doc = BlueprintService.load(output_dir=str(app)).doc
    assert doc["seo"]["siteUrl"] == "https://shop.example.com"
    assert doc["seo"]["verification"]["google"] == "abc123", "a pasted whole tag gives its content"
    assert doc["seo"]["headTags"][0]["id"] == "analytics"
    assert doc["seo"]["headTags"][0]["environments"] == ["production"]
    c = _contract(app)
    by = {p["route"]: p for p in c["pages"]}
    assert by["/products"]["title"] == "All products | Corner Shop"
    assert by["/products"]["description"] == "Everything we sell." and by["/products"]["schemaType"] == "CollectionPage"
    assert by["/"]["index"] is False
    root = app / "app"
    for rel in (seo.RUNTIME, seo.ROBOTS, seo.SITEMAP):
        assert (root / rel).is_file(), rel
    # The view says what each page shows and why it is not listed.
    rows = {p["route"]: p for p in out["pages"]}
    assert rows["/orders"]["whyNot"].startswith("Behind sign-in")
    assert rows["/"]["whyNot"] == "Turned off for this page."
    assert rows["/products"]["listed"] is True
    # Saving the same again changes nothing.
    again = S.save(app, {**doc["seo"]})
    assert again["said"] == "Nothing changed."


@pytest.mark.parametrize("ask, said", [
    ({"titleTemplate": "Corner Shop"}, "%s"),
    ({"pages": [{"page": "PAGE-999", "title": "x"}]}, "not one of this app's pages"),
    ({"headTags": [{"kind": "script"}]}, "address or its code"),
    ({"headTags": [{"kind": "script", "src": "http://stats.example.com/s.js"}]}, "https"),
    ({"headTags": [{"kind": "meta", "attrs": {"onload": "x", "name": "a"}}]}, "cannot be an attribute"),
    ({"headTags": [{"kind": "link", "attrs": {"rel": "me"}}]}, "rel and href"),
    ({"siteUrl": "https://shop.example.com/products"}, "address alone"),
    ({"image": "javascript:alert(1)"}, "https://"),
])
def test_what_cannot_be_saved_is_refused_in_the_owners_words(app, ask, said):
    with pytest.raises(S.SeoRefused) as exc:
        S.save(app, ask)
    assert said in str(exc.value)


def test_an_older_layout_is_given_per_page_metadata(app):
    root = app / "app"
    assert seo.place_in_layout(root)
    text = (root / "src/app/layout.tsx").read_text("utf-8")
    assert "export const metadata" not in text and "const BASE_METADATA: Metadata = {" in text
    assert "export async function generateMetadata(): Promise<Metadata>" in text
    assert 'import { seoMetadata, SeoTags } from "@/lib/seo";' in text
    assert text.index("<NavProgress />") < text.index("<SeoTags />")
    assert not seo.place_in_layout(root), "idempotent"


def test_a_layout_of_another_shape_is_left_alone(tmp_path):
    (tmp_path / "src/app").mkdir(parents=True)
    own = 'export async function generateMetadata() { return { title: "Mine" }; }\nexport default function L({children}) { return <html><body>{children}</body></html>; }\n'
    (tmp_path / "src/app/layout.tsx").write_text(own, "utf-8")
    assert not seo.place_in_layout(tmp_path)
    assert (tmp_path / "src/app/layout.tsx").read_text("utf-8") == own


def test_the_foundation_layout_already_reads_it():
    text = (seo._foundation() / seo.LAYOUT).read_text("utf-8")
    assert "seoMetadata(BASE_METADATA)" in text and "<SeoTags />" in text and "export const metadata" not in text
    assert json.loads((seo._foundation() / seo.CONTRACT).read_text("utf-8"))["pages"] == []


def test_the_middleware_hands_the_layout_its_path(app):
    from services.blueprint.projection import project_middleware
    doc = BlueprintService.load(output_dir=str(app)).doc
    root = app / "app"
    project_middleware(doc, root)
    mw = (root / "src/middleware.ts").read_text("utf-8")
    assert 'headers.set("x-forge-path", req.nextUrl.pathname)' in mw
    assert "if (isPublic(path)) return onward(req);" in mw
    assert mw.count("return onward(req);") == 2
    assert not seo.place_in_middleware(root), "a new middleware already passes it"
    # An older one is given it, once.
    older = (mw.replace("if (isPublic(path)) return onward(req);", "if (isPublic(path)) return NextResponse.next();")
               .replace("    return onward(req);\n  },\n", "    return NextResponse.next();\n  },\n"))
    start = older.index("// THE PAGE'S ADDRESS")
    older = older[:start] + older[older.index("export default withAuth("):]
    (root / "src/middleware.ts").write_text(older, "utf-8")
    assert seo.place_in_middleware(root)
    again = (root / "src/middleware.ts").read_text("utf-8")
    assert again.count("return onward(req);") == 2 and again.count("const onward") == 1


def test_an_apps_own_robots_and_sitemap_are_left_as_they_are(app):
    root = app / "app"
    (root / "public").mkdir()
    (root / "public/robots.txt").write_text("User-agent: *\n", "utf-8")
    (root / "src/app/sitemap.ts").write_text("export default function sitemap() { return []; }\n", "utf-8")
    doc = BlueprintService.load(output_dir=str(app)).doc
    files = seo.project_seo(doc, root)["files"]
    assert seo.ROBOTS not in files and not (root / seo.ROBOTS).exists()
    assert seo.SITEMAP not in files
    assert (root / "src/app/sitemap.ts").read_text("utf-8").startswith("export default function sitemap")


def test_an_app_kept_by_hand_is_not_written_at_publish(app):
    (app / ".forge").mkdir(exist_ok=True)
    (app / ".forge" / "kept-by-hand").write_text("hand-made", "utf-8")
    assert seo.refresh_before_publish(app / "app") == []
    assert not (app / "app" / seo.CONTRACT).exists()
    (app / ".forge" / "kept-by-hand").unlink()
    assert seo.CONTRACT in seo.refresh_before_publish(app / "app")


def test_a_public_record_page_is_titled_by_its_record(app):
    svc = BlueprintService.load(output_dir=str(app))
    svc.doc["data"] = {"entities": [{"id": "ENTITY-001", "name": "Product", "table": "products", "fields": [
        {"name": "id", "type": "uuid"}, {"name": "title", "type": "string"}, {"name": "summary", "type": "text"},
        {"name": "photoUrl", "type": "string"}, {"name": "costPrice", "type": "number", "sensitive": True}]}]}
    for p in svc.doc["pages"]:
        if p["id"] in ("PAGE-003", "PAGE-004"):
            p["data"] = {"primaryEntity": "ENTITY-001"}
    svc.save()
    got = {p["route"]: p for p in seo.resolve(svc.doc)["pages"]}
    assert got["/products/[id]"]["record"] == {"entity": "Product", "title": "title", "description": "summary",
                                              "image": "photoUrl"}
    assert "record" not in got["/orders"], "never read behind sign-in"
    view = S.view(app)
    row = next(p for p in view["pages"] if p["route"] == "/products/[id]")
    assert "costPrice" not in row["recordFields"] and "summary" in row["recordFields"]
    S.save(app, {"pages": [{"page": "PAGE-003", "recordDescription": "title"}]})
    assert {p["route"]: p for p in _contract(app)["pages"]}["/products/[id]"]["record"]["description"] == "title"
    with pytest.raises(S.SeoRefused) as exc:
        S.save(app, {"pages": [{"page": "PAGE-003", "recordTitle": "costPrice"}]})
    assert "not a field" in str(exc.value)


def test_smith_changes_it_in_words(app):
    from services.smith import seo_change
    out = seo_change.edit_seo(str(app), change="keep the app out of google")
    assert out["applied"], out
    assert BlueprintService.load(output_dir=str(app)).doc["seo"]["index"] is False
    out = seo_change.edit_seo(str(app), change="title the Products page 'All products'")
    assert out["applied"] and "All products" in out["diff_summary"]
    assert {p["route"]: p for p in _contract(app)["pages"]}["/products"]["title"] == "All products · Corner Shop"
    out = seo_change.edit_seo(str(app), change="titles should look like '%s | Corner Shop'")
    assert {p["route"]: p for p in _contract(app)["pages"]}["/products"]["title"] == "All products | Corner Shop"
    out = seo_change.edit_seo(str(app), change="add Google Analytics G-ABC1234 and the google verification code is xyz987654")
    doc = BlueprintService.load(output_dir=str(app)).doc
    assert [t["id"] for t in doc["seo"]["headTags"]] == ["google-analytics", "google-analytics-config"]
    assert doc["seo"]["verification"]["google"] == "xyz987654"
    out = seo_change.edit_seo(str(app), change="make it nicer")
    assert not out["applied"] and "App settings → SEO" in out["reason"]
    from services.smith.capabilities import GROUPS
    from services.smith.verbs import REQUIRED_BY_VERB, VERB_EXAMPLES, VERB_HELP
    from services.smith4.verbs import PERFORM
    assert "edit_seo" in REQUIRED_BY_VERB and "edit_seo" in VERB_HELP and "edit_seo" in VERB_EXAMPLES
    assert "edit_seo" in PERFORM and any("edit_seo" in g[2] for g in GROUPS)


def test_what_the_person_asked_forge_for_is_never_the_description(app):
    svc = BlueprintService.load(output_dir=str(app))
    svc.doc["application"]["description"] = "Build Corner Shop: one application from this design: https://example.com/x"
    assert seo.resolve(svc.doc)["description"] == ""
    svc.doc.setdefault("product", {})["tagline"] = "Fresh food, delivered."
    assert seo.resolve(svc.doc)["description"] == "Fresh food, delivered."

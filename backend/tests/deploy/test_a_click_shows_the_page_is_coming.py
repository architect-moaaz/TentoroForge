"""THE PAGE IS COMING. A menu click in a drawn shell showed nothing for ~1.4 s
and then the whole page at once (DITANS on Test, 2026-12-16): the shell moves
with router.push, nothing is prefetched, so the page's loading.tsx never had a
chance. Every app now carries a loading bar in its root layout that starts on
the click (a link, a shell's menu through `startNav`, a process run or a save)
and ends when the page or the answer is there. A built app gets it from the
template; an app built before gets it on its next publish."""
from pathlib import Path

from services.deploy import vercel_provider as vp

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
COMP = TEMPLATES / "app-foundation" / "src" / "components" / "NavProgress.tsx"


def test_the_bar_is_a_platform_component_with_one_bar_per_window():
    text = COMP.read_text()
    assert text.startswith('"use client";')
    assert "export function startNav(" in text and "export default function NavProgressBar(" in text
    assert "__forgeNavBar" in text, "an app's own copy and the platform's make one bar, not two"
    assert '"/api/workflows/"' in text, "a process run shows the bar too"


def test_a_new_app_has_it_in_its_root_layout():
    layout = (TEMPLATES / "app-foundation" / "src" / "app" / "layout.tsx").read_text()
    assert 'import NavProgress from "@/components/NavProgress";' in layout
    assert "<ViewerTime />\n        <NavProgress />" in layout


def test_a_publish_brings_it_to_an_app_built_before(tmp_path):
    assert "src/components/NavProgress.tsx" in vp._PLATFORM_REFRESH_FOUNDATION_FILES
    layout = tmp_path / "src" / "app" / "layout.tsx"
    layout.parent.mkdir(parents=True)
    layout.write_text('import { TestRibbon } from "@/components/TestRibbon";\nimport { ViewerTime } from "@/components/ViewerTime";\n'
                      "export default function L({ children }) {\n  return (\n    <html>\n      <body>\n        <TestRibbon />\n        <ViewerTime />\n        {children}\n      </body>\n    </html>\n  );\n}\n")
    assert vp._ensure_nav_progress(tmp_path) is True
    text = layout.read_text()
    assert 'import { ViewerTime } from "@/components/ViewerTime";\nimport NavProgress from "@/components/NavProgress";\n' in text
    assert "<ViewerTime />\n        <NavProgress />" in text
    assert vp._ensure_nav_progress(tmp_path) is False, "a second publish changes nothing"


def test_a_layout_without_the_ribbon_gets_it_after_the_real_body_tag(tmp_path):
    layout = tmp_path / "src" / "app" / "layout.tsx"
    layout.parent.mkdir(parents=True)
    layout.write_text("// sets attributes onto <html>/<body> before React hydrates\nexport default function L({ children }) {\n  return <html><body className=\"x\">{children}</body></html>;\n}\n")
    assert vp._ensure_nav_progress(tmp_path) is True
    text = layout.read_text()
    assert '<body className="x">\n        <NavProgress />' in text
    assert "<body>/<body>" not in text and "hydrates\n        <NavProgress />" not in text


def test_a_drawn_shells_menu_starts_the_bar():
    src = (Path(__file__).resolve().parents[2] / "services" / "drawn" / "project.py").read_text()
    assert "startNav(row.href); router.push(row.href);" in src
    assert 'import { startNav } from "@/components/NavProgress";' in src


def test_the_frame_carries_the_component_the_menu_imports():
    from services.smith.sync_app import FRAME_FILES
    assert "src/components/NavProgress.tsx" in FRAME_FILES

"""A phone is drawn as a phone from the first paint.

The drawn shell asked "is this a phone?" only after mounting, so a phone got
the desktop frame from the server and the bare phone page after hydration. The
swap remounted the page; a page whose load redirects then raised its redirect a
second time into a router already leaving, and Next's Router threw React #310
on every such phone load (DITANS, 2026-12-10). The layout now hands the first
answer down (the width the browser last measured, else a phone's user agent),
and useIsPhone starts from it.
"""
from pathlib import Path

FOUNDATION = Path(__file__).resolve().parents[3] / "templates" / "app-foundation" / "src"


def test_use_is_phone_starts_from_the_servers_answer_and_remembers_the_width():
    src = (FOUNDATION / "components" / "DrawnResponsive.tsx").read_text("utf-8")
    assert "export function PhoneFirst(" in src
    assert "React.useState(first)" in src, "the first drawing is the server's answer, not always desktop"
    assert "forge-phone" in src and "document.cookie" in src, "the measured width is remembered for the next page"


def test_the_layout_gives_the_drawn_shell_its_first_answer():
    layout = (FOUNDATION / "app" / "(dashboard)" / "layout.tsx").read_text("utf-8")
    assert 'import { PhoneFirst } from "@/components/DrawnResponsive";' in layout
    assert 'import { cookies, headers } from "next/headers";' in layout
    assert '(await cookies()).get("forge-phone")' in layout
    assert 'asked.get("sec-ch-ua-mobile") === "?1"' in layout
    start = layout.index("<PhoneFirst phone={phone}>")
    shell = layout.index("<DrawnShell controls={clusterFor(accountPhoto(shellData))} role={role} data={shellData}>{page}</DrawnShell>")
    end = layout.index("</PhoneFirst>")
    assert start < shell < end, "the drawn shell sits inside the first answer"

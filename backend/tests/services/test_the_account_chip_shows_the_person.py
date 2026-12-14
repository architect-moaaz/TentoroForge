"""The account chip shows the person's photo and offers to add one (2026-12-14).

DITANS QA 958B: the candidate's photo showed in the drawn sidebar, with "Add a
photo", but the account chip at the top right drew initials and nothing else, so
a spot that shows the person had no way to add their picture. A drawn shell's own
read may now say `user.photoUrl` (a stored file or URL) and `user.photoHref` (the
app's place to add or change it); the layout hands both to the chip.

Proven on DITANS Test the same day: the chip drew the photo for a candidate with
one, a "+" for one without, and its menu opened the profile's photo picker.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / "templates" / "app-foundation" / "src" / "app" / "(dashboard)"


def test_the_chip_draws_the_photo_and_its_menu_offers_the_place_to_add_it():
    menu = (DASH / "AccountMenu.tsx").read_text()
    assert "export type AccountPhoto" in menu
    assert "data-account-photo=" in menu            # the photo, over the initials
    assert "data-account-photo-add=" in menu        # a "+" where there is none yet
    assert "data-account-photo-link=" in menu       # the menu's way to the app's place
    assert '"Add a photo"' in menu and '"Change your photo"' in menu
    # under the app's own prefix, like every other link in the menu
    assert "NEXT_PUBLIC_BASE_PATH" in menu.split("data-account-photo-link=")[1][:200]


def test_the_layout_reads_the_photo_from_the_drawn_shells_own_read():
    layout = (DASH / "layout.tsx").read_text()
    assert "function accountPhoto(" in layout
    assert "photoUrl" in layout and "photoHref" in layout
    # a stored file id becomes an address the browser can load
    assert 'import { fileUrl } from "@/sdk/files"' in layout and "fileUrl(u.photoUrl)" in layout
    # only a path inside the app is followed, never an address elsewhere
    assert "/^\\/(?!\\/)/.test(u.photoHref)" in layout
    assert "controls={clusterFor(accountPhoto(shellData))}" in layout
    assert layout.count("<AccountMenu") == 1

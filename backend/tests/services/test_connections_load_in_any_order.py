"""Any module of `services.connections` can be the first one a process imports.

`connectors` reads its built-in list from `builtin`, which is written in `connectors`' terms; importing
`builtin` first used to stop on a half-loaded module (found on forge-v3 after the 2026-12-20 cutover).
Each module is imported first in its own fresh interpreter, because inside one test process the order
is whatever earlier tests left behind.
"""
from __future__ import annotations

import pkgutil
import subprocess
import sys
from pathlib import Path

import pytest

import services.connections as package

BACKEND = Path(__file__).resolve().parents[2]
MODULES = sorted(m.name for m in pkgutil.iter_modules(package.__path__))


def test_the_package_has_its_modules():
    assert {"builtin", "connectors", "registrars", "store"} <= set(MODULES)


@pytest.mark.parametrize("name", MODULES)
def test_each_module_can_be_imported_first(name):
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c",
         f"import importlib; importlib.import_module('services.connections.{name}'); "
         "from services.connections.connectors import get; assert get('saml') and get('microsoft')"],
        cwd=BACKEND, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]

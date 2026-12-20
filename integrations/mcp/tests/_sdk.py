"""Import the ``mcp`` SDK for a test module: skip locally, fail on CI, if absent.

``pytest.importorskip`` skips on CI exactly as it does on a laptop, so an
install step that stops installing the SDK would turn every test behind it
into a skip and leave the gate green having tested nothing. Off CI a missing
package is still a skip, with the install command in the reason. On CI
(``GITHUB_ACTIONS=true``) it is a collection failure.
"""

from __future__ import annotations

import importlib
import os
from types import ModuleType

import pytest

INSTALL = 'python -m pip install -e integrations/mcp   (installs "mcp>=1.10,<2")'


def on_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def require_module(name: str, *, install: str = INSTALL) -> ModuleType:
    __tracebackhide__ = True
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        reason = f"could not import {name!r} ({exc}); install it with: {install}"
        if on_ci():
            pytest.fail(
                f"{reason} -- CI installs it, so this is a broken setup, not a skip",
                pytrace=False,
            )
        pytest.skip(reason, allow_module_level=True)

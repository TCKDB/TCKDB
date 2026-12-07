"""The frontend proxy answers an over-limit body with TCKDB's coded 413, not nginx's HTML page.

``frontend/nginx.conf`` carries the JSON by hand (nginx cannot call Python), so this pins the text in the config to
``app.api.proxy_body_limit.proxy_refusal_body`` and checks the wiring: each ``/api/`` location with a
``client_max_body_size`` names an ``error_page 413`` whose named location returns that cap's body as JSON.
The live behaviour (a real nginx container answering ``application/json``) is checked by hand; this is the
static guard that keeps the config and the envelope from drifting.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.api.code_catalogue import CATALOGUE
from app.api.proxy_body_limit import (
    CODE_REQUEST_BODY_TOO_LARGE,
    DEFAULT_ROUTE_MAX_BYTES,
    UPLOAD_ROUTE_MAX_BYTES,
    proxy_refusal_body,
)
from app.services.artifact_storage import MAX_ARTIFACT_BYTES, MAX_ENCODED_ARTIFACT_LEN

NGINX_CONF = Path(__file__).resolve().parents[3] / "frontend" / "nginx.conf"

_SIZES = {"10m": DEFAULT_ROUTE_MAX_BYTES, "100m": UPLOAD_ROUTE_MAX_BYTES}


def _text() -> str:
    return NGINX_CONF.read_text()


def _locations(text: str) -> dict[str, str]:
    """``{location pattern: block body}``; a quoted string may hold braces, comments are dropped first."""
    pattern = r"^[ ]*location\s+([^{;]+?)\s*\{((?:[^}']|'[^']*')*)\}"
    text = re.sub(r"^[ ]*#.*$", "", text, flags=re.M)  # comments hold apostrophes
    return {m.group(1).strip(): m.group(2) for m in re.finditer(pattern, text, re.M)}


def _named_location_bodies(text: str) -> dict[str, str]:
    """``{@name: the single-quoted string its ``return 413`` sends}``; other directives are allowed."""
    found = {}
    for name, block in _locations(text).items():
        if name.startswith("@"):
            match = re.search(r"return 413 '([^']*)';", block)
            if match:
                found[name] = match.group(1)
    return found


def check_config(text: str) -> None:
    """Raise AssertionError unless every capped /api location answers its 413 with the pinned JSON."""
    locations = _locations(text)
    bodies = _named_location_bodies(text)
    capped = {
        name: re.search(r"client_max_body_size (\w+);", block).group(1)
        for name, block in locations.items()
        if "/api" in name and "client_max_body_size" in block
    }
    assert set(_SIZES) <= set(capped.values()), f"expected the 10m and 100m locations, got {capped}"
    for name, size in capped.items():
        match = re.search(r"error_page 413 (@\w+);", locations[name])
        assert match, f"{name} caps the body at {size} but has no `error_page 413`: a refusal would be nginx's HTML"
        target = match.group(1)
        assert target in bodies, f"error_page names {target}, which has no JSON `return 413` location"
        assert size in _SIZES, f"{name} has cap {size}, which proxy_body_limit does not know"
        body = json.loads(bodies[target])  # must parse
        assert body == json.loads(json.dumps(proxy_refusal_body(_SIZES[size]))), (
            f"{target} (cap {size}) has drifted from app.api.proxy_body_limit.proxy_refusal_body"
        )
        assert body["code"] == CODE_REQUEST_BODY_TOO_LARGE
        assert body["context"] == {"max_bytes": _SIZES[size]}
        block = locations[target]
        assert "default_type application/json;" in block
        assert "add_header X-Request-ID $request_id always;" in block


def test_every_capped_api_location_wires_a_json_413() -> None:
    check_config(_text())


_INJECTED_LOCATION = """
    location /api/v1/exports/ {
        client_max_body_size 50m;
        proxy_pass http://$tckdb_api_upstream:8010;
    }
"""


def test_the_guard_fails_on_a_capped_location_with_no_error_page() -> None:
    text = _text()
    check_config(text)  # control: the real file passes
    mutated = text.replace("    # Vite hashes assets", _INJECTED_LOCATION + "\n    # Vite hashes assets", 1)
    assert mutated != text
    with pytest.raises(AssertionError, match=r"/api/v1/exports/.*no `error_page 413`"):
        check_config(mutated)


def test_the_guard_fails_when_a_named_body_drifts_from_the_module() -> None:
    text = _text()
    drifted = text.replace('"code":"request_body_too_large"', '"code":"something_else"', 1)
    assert drifted != text
    with pytest.raises(AssertionError, match="drifted"):
        check_config(drifted)


def test_the_guard_fails_when_the_error_page_target_is_missing() -> None:
    text = _text()
    broken = text.replace("error_page 413 @request_body_too_large_100m;", "error_page 413 @nowhere;", 1)
    with pytest.raises(AssertionError, match="no JSON"):
        check_config(broken)


def test_the_caps_in_the_module_are_the_caps_in_the_config() -> None:
    text = _text()
    assert f"{DEFAULT_ROUTE_MAX_BYTES:,}" in "".join(_named_location_bodies(text).values())
    assert re.search(r"location /api/ \{[^}]*client_max_body_size 10m;", text)
    assert re.search(r"location ~ \^/api/v1/\(uploads\|jobs\)/[^{]*\{[^}]*client_max_body_size 100m;", text)


def test_the_message_is_built_from_the_code_and_the_limit_only() -> None:
    body = proxy_refusal_body(UPLOAD_ROUTE_MAX_BYTES)
    assert set(body) == {"code", "detail", "context"}
    assert isinstance(body["detail"], str)
    assert f"{UPLOAD_ROUTE_MAX_BYTES:,}" in body["detail"]


def test_the_code_is_catalogued_at_413() -> None:
    entries = [e for e in CATALOGUE if e.code == CODE_REQUEST_BODY_TOO_LARGE]
    assert [e.status for e in entries] == [413]


# JSON around one artifact (filename, kind, request fields) and the largest edge limit in front of the API (bytes).
_ENVELOPE_ALLOWANCE = 64 * 1024
_EDGE_LIMIT = 100_000_000


def test_one_cap_sized_artifact_fits_the_upload_route_body() -> None:
    encoded = ((MAX_ARTIFACT_BYTES + 2) // 3) * 4
    assert MAX_ARTIFACT_BYTES >= 56_383_482  # the largest real log deposited so far
    assert encoded <= MAX_ENCODED_ARTIFACT_LEN
    assert MAX_ENCODED_ARTIFACT_LEN + _ENVELOPE_ALLOWANCE <= UPLOAD_ROUTE_MAX_BYTES
    assert MAX_ENCODED_ARTIFACT_LEN + _ENVELOPE_ALLOWANCE <= _EDGE_LIMIT

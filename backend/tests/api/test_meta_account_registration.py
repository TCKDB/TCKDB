"""``GET /meta`` says how an account can be had on this deployment."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.config import settings


@pytest.mark.parametrize(
    "open_registration,requests_on,expected",
    [(True, True, "open"), (True, False, "open"), (False, True, "by_request"), (False, False, "closed")],
)
def test_account_registration_reflects_the_settings(monkeypatch, open_registration, requests_on, expected):
    monkeypatch.setattr(settings, "auth_allow_open_registration", open_registration)
    monkeypatch.setattr(settings, "account_requests_enabled", requests_on)
    with TestClient(create_app()) as client:
        body = client.get("/api/v1/meta").json()
    assert body["account_registration"] == expected
    assert body["server"] == "tckdb"

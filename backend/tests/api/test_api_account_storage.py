"""``GET /auth/me/storage``: the signed-in account's own artifact bytes, by session or API key."""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.app import create_app
from app.api.deps import get_db, get_write_db
from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import ArtifactKind, ArtifactStorageEncoding
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc

PASSWORD = "password-123"
URL = "/api/v1/auth/me/storage"


@pytest.fixture
def raw_client(db_session) -> TestClient:
    """TestClient without the auth override, sharing the transaction-scoped session."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as c:
        yield c


def _register(client, db_session, username: str) -> int:
    resp = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 201, resp.json()
    return db_session.scalar(select(AppUser.id).where(AppUser.username == username))


def _login(client, username: str) -> None:
    client.cookies.clear()
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.json()


def _compressed_row(db_session, user_id: int, *, name: str, raw: int, stored: int) -> None:
    _, _, calculation = _make_species_owned_calc(db_session)
    sha256 = hashlib.sha256(name.encode()).hexdigest()
    db_session.add(
        CalculationArtifact(
            calculation_id=calculation.id,
            kind=ArtifactKind.output_log,
            uri=f"s3://bucket/{sha256}",
            sha256=sha256,
            bytes=raw,
            filename=f"{name}.log",
            storage_encoding=ArtifactStorageEncoding.zstd,
            stored_bytes=stored,
            created_by=user_id,
        )
    )
    db_session.flush()


def test_a_session_and_an_api_key_give_the_same_two_numbers(raw_client, db_session) -> None:
    ada = _register(raw_client, db_session, "ada")
    _compressed_row(db_session, ada, name="ada-log", raw=5000, stored=700)
    _login(raw_client, "ada")

    by_session = raw_client.get(URL)
    assert by_session.status_code == 200, by_session.json()
    assert by_session.json() == {"raw_bytes": 5000, "stored_bytes": 700}

    key = raw_client.post("/api/v1/auth/api-keys", json={}).json()["key"]
    raw_client.cookies.clear()
    by_key = raw_client.get(URL, headers={"X-API-Key": key})
    assert by_key.status_code == 200 and by_key.json() == by_session.json()


def test_signed_out_is_refused(raw_client) -> None:
    assert raw_client.get(URL).status_code == 401


def test_an_account_never_sees_another_accounts_bytes(raw_client, db_session) -> None:
    ada = _register(raw_client, db_session, "ada")
    bob = _register(raw_client, db_session, "bob")
    _compressed_row(db_session, ada, name="ada-log", raw=5000, stored=700)
    _compressed_row(db_session, bob, name="bob-log", raw=9000, stored=1100)
    _login(raw_client, "bob")

    assert raw_client.get(URL).json() == {"raw_bytes": 9000, "stored_bytes": 1100}
    asked = raw_client.get(URL, params={"user_id": ada})
    assert asked.status_code == 422 and asked.json()["code"] == "unknown_query_parameter"

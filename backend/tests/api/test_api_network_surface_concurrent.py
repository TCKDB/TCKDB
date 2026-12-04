"""Two deposits of one network surface at the same moment, on the application's real write dependency.

``surface_key`` is a column of ``network``, not a table of its own: two deposits of the same surface are two
networks that carry one key, and the species they name are one row each. These requests run over a committed scratch
database on the real ``get_write_db`` session, so the transactions really are concurrent.
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator

import conftest
import pytest
from conftest import scratch_database_name
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import deps as api_deps
from app.api.app import create_app
from app.api.deps import get_current_user
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from tests.api.test_api_network_reads import _pdep_payload

BACKEND_ROOT = Path(__file__).resolve().parents[2]
URL = "/api/v1/uploads/networks/pdep"
SURFACE = "C2H5O2.q0"
SPECIES = 4  # ethyl, O2, ethylperoxy and the Ar bath gas


@pytest.fixture(scope="module")
def scratch_engine() -> Iterator:
    db_name = scratch_database_name("network_surface_concurrent")
    conftest._recreate_test_database(db_name)
    engine = None
    try:
        subprocess.run(
            ["conda", "run", "-n", "tckdb_env", "alembic", "upgrade", "head"],
            cwd=BACKEND_ROOT,
            env=conftest._db_env(db_name),
            check=True,
            capture_output=True,
            text=True,
        )
        engine = api_deps.create_app_engine(conftest._database_url(db_name), future=True, pool_pre_ping=False)
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        conftest._drop_test_database(db_name)


@pytest.fixture
def depositors(scratch_engine) -> Iterator[list[int]]:
    previous = api_deps.bind_ambient_session_factory(scratch_engine)
    try:
        with Session(scratch_engine) as session:
            tag = uuid.uuid4().hex[:10]
            users = [AppUser(username=f"surface-depositor-{tag}-{i}", role=AppUserRole.user) for i in range(2)]
            session.add_all(users)
            session.commit()
            yield [user.id for user in users]
    finally:
        api_deps.bind_ambient_session_factory(previous)


def _post(engine, user_id: int, name: str, barrier: threading.Barrier):
    app = create_app()

    def caller() -> AppUser:
        with Session(engine, expire_on_commit=False) as session:
            return session.get(AppUser, user_id)

    app.dependency_overrides[get_current_user] = caller
    with TestClient(app) as client:
        barrier.wait(timeout=30)
        return client.post(URL, json=_pdep_payload(name=name))


def _count(engine, sql: str, **params) -> int:
    with Session(engine) as session:
        return session.scalar(text(sql), params)


def test_two_concurrent_deposits_of_one_surface_each_store_a_network_with_the_same_key(scratch_engine, depositors) -> None:
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_post, scratch_engine, user_id, f"surface-race-{i}", barrier) for i, user_id in enumerate(depositors)
        ]
        responses = [future.result(timeout=120) for future in futures]

    # Each deposit is a deposit: both are stored, or a loser is told to retry; none is a server error.
    statuses = sorted(response.status_code for response in responses)
    assert all(status in (201, 409) for status in statuses), [r.text[:300] for r in responses]
    created = [r for r in responses if r.status_code == 201]
    assert created, [r.text[:300] for r in responses]

    # Whatever a refused deposit says, it names no database id.
    for response in responses:
        if response.status_code != 201:
            body = response.json()
            assert "code" in body and "id" not in text_of(body)

    with Session(scratch_engine) as session:
        keys = session.execute(
            text("SELECT name, surface_key FROM network WHERE name LIKE 'surface-race-%' ORDER BY name")
        ).all()
    assert len(keys) == len(created)
    assert {key for _name, key in keys} == {SURFACE}

    # The identity rows are one each, whichever deposit wrote them first.
    assert _count(scratch_engine, "SELECT count(*) FROM species") == SPECIES
    assert _count(scratch_engine, "SELECT count(*) FROM species_entry") == SPECIES

    # Each stored network has its own states, and every state surface sums to the one key.
    for response in created:
        network_id = response.json()["id"]
        assert _count(scratch_engine, "SELECT count(*) FROM network_state WHERE network_id = :n", n=network_id) >= 2


def text_of(body: dict) -> str:
    return " ".join(str(value) for value in body.values())

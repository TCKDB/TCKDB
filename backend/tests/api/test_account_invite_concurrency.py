"""Two redemptions of one token at the same moment, on the application's real write dependency."""

from __future__ import annotations

import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator

import conftest
import pytest
from conftest import scratch_database_name
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import deps as api_deps
from app.api.app import create_app
from app.db.models.account_request import AccountInvite
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from app.services.auth import issue_invite

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REDEEM = "/api/v1/auth/invites/redeem"


@pytest.fixture(scope="module")
def scratch_engine() -> Iterator:
    db_name = scratch_database_name("account_invite_concurrent")
    conftest._recreate_test_database(db_name)
    engine = None
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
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


def test_exactly_one_of_two_concurrent_redemptions_wins(scratch_engine):
    previous = api_deps.bind_ambient_session_factory(scratch_engine)
    try:
        tag = uuid.uuid4().hex[:10]
        with Session(scratch_engine) as session:
            admin = AppUser(username=f"inv-admin-{tag}", role=AppUserRole.admin)
            invitee = AppUser(username=f"invitee-{tag}", role=AppUserRole.user)
            session.add_all([admin, invitee])
            session.flush()
            _, token = issue_invite(session, invitee, actor=admin)
            session.commit()
            invitee_id = invitee.id

        barrier = threading.Barrier(2)

        def redeem(password: str):
            app = create_app()
            with TestClient(app) as client:
                barrier.wait(timeout=30)
                return client.post(REDEEM, json={"token": token, "password": password})

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(redeem, ["first-password-1", "second-password-2"]))

        statuses = sorted(r.status_code for r in results)
        assert statuses == [201, 410], [r.json() for r in results]
        assert {r.json()["code"] for r in results if r.status_code == 410} == {"invite_already_used"}
        with Session(scratch_engine) as session:
            assert session.get(AppUser, invitee_id).password_hash is not None
            assert session.scalar(select(AccountInvite)).redeemed_at is not None
    finally:
        api_deps.bind_ambient_session_factory(previous)

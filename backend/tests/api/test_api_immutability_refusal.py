"""A database immutability guard refusing a write mid-request is a coded 409, not a 503."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.api.errors import register_exception_handlers
from tests.db.test_record_deletion_guard import _kinetics


@pytest.fixture
def delete_route_client(db_session):
    app = FastAPI()
    register_exception_handlers(app)
    raised: list[BaseException] = []

    @app.delete("/kinetics/{kinetics_id}")
    def _delete(kinetics_id: int):
        try:
            with db_session.begin_nested():
                db_session.execute(text("DELETE FROM kinetics WHERE id = :id"), {"id": kinetics_id})
        except BaseException as error:
            raised.append(error)
            raise
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False), raised


def test_a_real_guard_refusal_is_a_409_with_no_sql_or_ids(db_session, delete_route_client):
    client, raised = delete_route_client
    kinetics = _kinetics(db_session)
    public_ref = kinetics.public_ref

    response = client.delete(f"/kinetics/{kinetics.id}")

    assert len(raised) == 1
    assert isinstance(raised[0], OperationalError)
    assert getattr(raised[0].orig, "sqlstate", None) == "55000"
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "record_immutable"
    assert body["context"] == {}
    shown = repr(body)
    assert "DELETE" not in shown
    assert "kinetics" not in shown
    assert str(kinetics.id) not in body["detail"]
    if public_ref:
        assert public_ref not in shown

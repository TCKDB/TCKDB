"""A release frozen under the retired manifest format 1 is refused by name on the routes that would render it.

This build has no renderer for format 1, so a route that has to re-render a manifest answers 409
``unknown_manifest_schema``. A route that only serves the stored rows (the detail, the selections, the artifact
bytes) is unaffected and keeps answering.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models.dataset_release import DatasetRelease
from tests.api.test_api_dataset_releases import RELEASE, _as_curator, _publish, corpus  # noqa: F401  (a fixture)
from tests.services.release._format_one import refreeze_as_format_one

BASE = f"/api/v1/scientific/releases/{RELEASE['tag']}"


@pytest.fixture
def format_one_release(client, login_as, _api_curator_user, corpus, db_session):  # noqa: F811
    _as_curator(client, login_as, _api_curator_user)
    _publish(client, corpus)
    refreeze_as_format_one(db_session, db_session.scalars(select(DatasetRelease)).one())
    return RELEASE["tag"]


def test_the_public_manifest_route_answers_409_unknown_manifest_schema(client, format_one_release) -> None:
    response = client.get(f"{BASE}/manifest")
    assert response.status_code == 409, response.text
    assert response.json()["detail"].startswith("unknown_manifest_schema:")


def test_the_routes_that_serve_stored_rows_still_answer(client, format_one_release) -> None:
    assert client.get(BASE).status_code == 200
    assert client.get(f"{BASE}/selections").status_code == 200
    artifact = client.get(f"{BASE}/artifacts/selected_records.ndjson")
    assert artifact.status_code == 200 and artifact.content


def test_the_admin_routes_never_answer_500_for_it(client, login_as, _api_curator_user, format_one_release) -> None:
    _as_curator(client, login_as, _api_curator_user)
    again = client.post(f"/api/v1/releases/{format_one_release}/publish")
    assert again.status_code == 409, again.text
    doi = client.post(f"/api/v1/releases/{format_one_release}/doi", json={"doi": "10.1234/tckdb.2026"})
    assert doi.status_code == 200, doi.text
    withdrawn = client.post(f"/api/v1/releases/{format_one_release}/withdraw", json={"reason": "superseded"})
    assert withdrawn.status_code == 200, withdrawn.text
    # A withdrawn release is listed and its manifest is still refused by name, not by a server error.
    assert client.get(f"{BASE}/manifest").status_code == 409

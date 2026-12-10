"""A mechanism package's manifest maps every record it holds to the licence that record is shared under."""

from __future__ import annotations

import io
import json
import zipfile
from collections import Counter

import pytest
from sqlalchemy import select

from app.db.models.kinetics import Kinetics
from app.db.models.thermo import Thermo
from app.db.models.transport import Transport
from app.services.data_license import DEFAULT_DATA_LICENSE, NC_LICENSE
from tests.services.scientific_read.test_export_license import _mechanism

EXPORT = "/api/v1/scientific/export"


def _manifest(client, db_session, login_as, curator, fmt: str, program: str):
    entry, e_a = _mechanism(db_session, program)
    login_as(curator)
    response = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [entry.public_ref]}})
    assert response.status_code == 200, response.text
    return json.loads(zipfile.ZipFile(io.BytesIO(response.content)).read("manifest.json")), e_a


def _refs(db_session) -> set[str]:
    """Every thermo, transport and kinetics ref of the world, all of which the package holds."""
    return {r for model in (Thermo, Transport, Kinetics) for r in db_session.scalars(select(model.public_ref))}


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_mechanism_manifest_maps_every_packaged_record(client, db_session, login_as, _api_curator_user, fmt):
    manifest, e_a = _manifest(client, db_session, login_as, _api_curator_user, fmt, "ORCA")
    packaged = _refs(db_session)
    assert len(packaged) == 7
    assert set(manifest["licenses"]) == packaged

    orca = {
        db_session.scalar(select(Thermo.public_ref).where(Thermo.species_entry_id == e_a.id)),
        db_session.scalar(select(Transport.public_ref).where(Transport.species_entry_id == e_a.id)),
        db_session.scalar(select(Kinetics.public_ref)),
    }
    assert {ref for ref, lic in manifest["licenses"].items() if lic == NC_LICENSE} == orca
    assert {ref for ref, lic in manifest["licenses"].items() if lic == DEFAULT_DATA_LICENSE} == packaged - orca
    assert dict(Counter(manifest["licenses"].values())) == manifest["license_counts"]


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_mechanism_manifest_without_orca_maps_every_record_to_the_default(
    client, db_session, login_as, _api_curator_user, fmt
):
    manifest, _ = _manifest(client, db_session, login_as, _api_curator_user, fmt, "Gaussian")
    assert set(manifest["licenses"].values()) == {DEFAULT_DATA_LICENSE}
    assert len(manifest["licenses"]) == 7
    assert manifest["license_notices"] == {}


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_mechanism_manifest_names_the_current_format_version(client, db_session, login_as, _api_curator_user, fmt):
    manifest, _ = _manifest(client, db_session, login_as, _api_curator_user, fmt, "ORCA")
    assert manifest["format"] == {"name": "tckdb.export", "version": 6}

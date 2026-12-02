"""An upload that still sends the removed calculation ``quality`` field is refused."""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.calculation import Calculation


def _payload(label: str, **calculation_extra) -> dict:
    return {
        "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
        "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"},
        "calculation": {
            "type": "sp",
            "software_release": {"name": "Gaussian", "version": "16"},
            "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
            **calculation_extra,
        },
        "label": label,
    }


def test_the_same_upload_without_the_field_is_accepted(client):
    resp = client.post("/api/v1/uploads/conformers", json=_payload("no-quality"))
    assert resp.status_code == 201, resp.text


def test_an_upload_that_sends_quality_is_refused_and_stores_nothing(client):
    resp = client.post("/api/v1/uploads/conformers", json=_payload("with-quality", quality="raw"))
    assert resp.status_code == 422, resp.text
    assert "quality" in resp.text
    assert client._db_session.scalars(select(Calculation.id)).all() == []

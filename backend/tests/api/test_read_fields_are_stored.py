"""A field of a read model is either filled from what the tables store or it is not declared.

``StatmechRead.freq_scale_factor`` has no column of its own: the value lives on the scale-factor row the statmech
points at. The energy-correction scheme read declared ``version`` and ``software_id``, which no column stores.
"""

from __future__ import annotations

import pytest
from sqlalchemy import inspect

from app.db.models.energy_correction import EnergyCorrectionScheme
from app.schemas.entities.energy_correction import EnergyCorrectionSchemeRead
from tests.services.scientific_read._factories import (
    make_energy_correction_scheme,
    make_frequency_scale_factor,
    make_species,
    make_software_release,
    make_species_entry,
    make_statmech,
    next_inchi_key,
)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

#: Read-only fields of the scheme read that are not columns of the scheme row.
SCHEME_DERIVED = {"atom_params", "bond_params", "component_params"}


def test_every_field_of_the_scheme_read_is_stored(db_session):
    """Kills: a read-model field no column or relationship of the scheme backs, which reads null on every record."""
    mapper = inspect(EnergyCorrectionScheme)
    stored = {*mapper.columns.keys(), *mapper.relationships.keys()}
    unstored = set(EnergyCorrectionSchemeRead.model_fields) - stored - SCHEME_DERIVED
    assert not unstored, sorted(unstored)


def test_the_scheme_columns_the_old_fields_named_do_not_exist(db_session):
    """Evidence for dropping ``version`` and ``software_id``: the table stores a release id and a data revision."""
    columns = {c.key for c in inspect(EnergyCorrectionScheme).columns}
    assert {"version", "software_id"}.isdisjoint(columns)
    assert {"software_release_id", "data_revision"} <= columns


def _statmech(db_session, *, scale: float | None):
    entry = make_species_entry(db_session, make_species(db_session, smiles="CC", inchi_key=next_inchi_key("FSR")))
    factor = make_frequency_scale_factor(db_session, value=scale) if scale is not None else None
    row = make_statmech(db_session, species_entry=entry, frequency_scale_factor_id=factor.id if factor else None)
    return entry, row, factor


def test_a_statmech_reads_its_scale_factor_value(client, db_session):
    """Kills: a ``freq_scale_factor`` that stays null while ``frequency_scale_factor_id`` names a stored value."""
    _entry, row, factor = _statmech(db_session, scale=0.9683)
    body = client.get(f"/api/v1/statmech/{row.id}").json()
    assert body["frequency_scale_factor_id"] == factor.id
    assert body["freq_scale_factor"] == pytest.approx(0.9683)


def test_a_statmech_without_a_scale_factor_reads_null(client, db_session):
    _entry, row, _factor = _statmech(db_session, scale=None)
    body = client.get(f"/api/v1/statmech/{row.id}").json()
    assert body["frequency_scale_factor_id"] is None
    assert body["freq_scale_factor"] is None


def test_the_statmech_list_and_the_entry_list_read_the_value_too(client, db_session):
    entry, row, _factor = _statmech(db_session, scale=0.9712)
    listed = client.get("/api/v1/statmech", params={"species_entry_id": entry.id}).json()["items"]
    assert [item["freq_scale_factor"] for item in listed] == [pytest.approx(0.9712)]
    nested = client.get(f"/api/v1/species-entries/{entry.id}/statmech").json()
    assert [item["freq_scale_factor"] for item in nested] == [pytest.approx(0.9712)]
    assert nested[0]["id"] == row.id


def test_a_scheme_read_carries_no_version_or_software_id(client, db_session):
    scheme = make_energy_correction_scheme(db_session)
    body = client.get(f"/api/v1/energy-correction-schemes/{scheme.id}").json()
    assert "version" not in body and "software_id" not in body


def test_a_scheme_read_carries_its_stored_software_release(client, db_session):
    """Kills: a scheme read that drops the stored ``software_release_id`` (the old ``software_id`` named no column)."""
    release = make_software_release(db_session, name="gaussian", version="16")
    scheme = make_energy_correction_scheme(db_session, software_release=release)
    body = client.get(f"/api/v1/energy-correction-schemes/{scheme.id}").json()
    assert body["software_release_id"] == release.id
    listed = client.get("/api/v1/energy-correction-schemes").json()["items"]
    assert [item["software_release_id"] for item in listed] == [release.id]

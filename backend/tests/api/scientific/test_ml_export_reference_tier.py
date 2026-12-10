"""The ML exports leave reference-tier thermo and kinetics out and count them, once each.

The species and reaction records are built by ``_export_reference_world`` (``a`` => ``b``, each species and the
reaction with one scientific and one reference-tier record) and given geometries. ``min_review_status`` is
``not_reviewed`` throughout: under the default floor a reference-tier record is never visible, so a count taken
there is 0 whether or not anything counts it.
"""

from __future__ import annotations

import json

import pytest

from app.db.models.common import CalculationGeometryRole, CalculationType, SubmissionRecordType
from app.db.models.common import RecordReviewStatus as S
from tests.api.scientific._export_reference_world import EXPORT, ExportWorld, build_world
from tests.services.scientific_read._factories import (
    attach_geometry_atoms,
    attach_opt_result,
    attach_output_geometry,
    make_calculation,
    make_geometry,
    make_lot,
    set_review,
)

LOW = {"min_review_status": "not_reviewed"}


def _geometries(session, entry, *, n: int) -> None:
    lot = make_lot(session, method="wb97xd", basis="def2tzvp")
    for i in range(n):
        geometry = make_geometry(session, natoms=3)
        attach_geometry_atoms(
            session,
            geometry=geometry,
            symbols=["O", "H", "H"],
            coords=[[0.0, 0.0, 0.0], [0.0, 0.0, 0.96 + 0.01 * i], [0.93, 0.0, -0.24]],
        )
        calc = make_calculation(session, type=CalculationType.opt, species_entry_id=entry.id, lot_id=lot.id)
        attach_output_geometry(session, calculation=calc, geometry=geometry, role=CalculationGeometryRole.final)
        attach_opt_result(session, calculation=calc, final_energy_hartree=-76.3 - i)


@pytest.fixture
def world(db_session, login_as, _api_curator_user) -> ExportWorld:
    login_as(_api_curator_user)
    built = build_world(db_session)
    for entry in (built.a, built.b):
        _geometries(db_session, entry, n=2)
        set_review(db_session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=S.approved)
    set_review(db_session, record_type=SubmissionRecordType.reaction_entry, record_id=built.r1.id, status=S.approved)
    return built


def _lines(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_ml_species_thermos_leave_reference_out_and_the_summary_counts_distinct_records(client, world):
    lines = _lines(client.get(f"{EXPORT}/ml/species.ndjson", params={"species_ref": world.a.public_ref, **LOW}))
    records = [line for line in lines if line["record_type"] == "ml_species"]

    assert len(records) == 2  # two geometries, the species thermo is copied onto each
    for record in records:
        assert [t["thermo_ref"] for t in record["thermos"]] == [world.refs["thermo_a"]]
    # One reference thermo, however many geometry rows it would have been copied onto.
    assert lines[-1]["reference_tier"] == {"not_shown": 1, "counted": "records", "include_reference": "not_applicable"}


def test_ml_species_default_floor_leaves_them_out_and_has_nothing_to_count(client, world):
    lines = _lines(client.get(f"{EXPORT}/ml/species.ndjson", params={"species_ref": world.a.public_ref}))

    records = [line for line in lines if line["record_type"] == "ml_species"]
    assert [t["thermo_ref"] for r in records for t in r["thermos"]] == [world.refs["thermo_a"]] * 2
    assert lines[-1]["reference_tier"]["not_shown"] == 0


def test_ml_species_without_a_record_does_not_count_its_reference_thermo(client, world):
    """A species the element filter leaves with no row wrote no line, so it left nothing out."""
    lines = _lines(
        client.get(
            f"{EXPORT}/ml/species.ndjson", params={"species_ref": world.a.public_ref, "element": ["C"], **LOW}
        )
    )

    assert [line for line in lines if line["record_type"] == "ml_species"] == []
    assert lines[-1]["reference_tier"]["not_shown"] == 0


def test_ml_reactions_kinetics_and_delta_h298_use_scientific_records_only(client, world):
    lines = _lines(client.get(f"{EXPORT}/ml/reactions.ndjson", params={"reaction_ref": world.r1.public_ref, **LOW}))
    (record,) = [line for line in lines if line["record_type"] == "ml_reaction"]
    summary = lines[-1]

    assert [k["kinetics_ref"] for k in record["kinetics"]] == [world.refs["kinetics"]]
    # Each participant has a scientific and a reference thermo: the sum is taken from the scientific one, not declined.
    assert record["delta_h298_kj_mol"] == 0.0
    assert summary["counts"]["delta_h298_declined_ambiguous_thermo"] == 0
    # The reference kinetics, and the reference thermo of each participant.
    assert summary["reference_tier"] == {"not_shown": 3, "counted": "records", "include_reference": "not_applicable"}
    text = json.dumps(lines)
    assert not any(ref in text for ref in world.reference)


def test_ml_reactions_default_floor_has_nothing_to_count(client, world):
    lines = _lines(client.get(f"{EXPORT}/ml/reactions.ndjson", params={"reaction_ref": world.r1.public_ref}))

    (record,) = [line for line in lines if line["record_type"] == "ml_reaction"]
    assert [k["kinetics_ref"] for k in record["kinetics"]] == [world.refs["kinetics"]]
    assert lines[-1]["reference_tier"]["not_shown"] == 0

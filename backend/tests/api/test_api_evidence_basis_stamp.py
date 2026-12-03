"""Every deposit route stores the evidence basis of the product records it creates.

Expectations are literals read off each payload: which roles it links and
which of those calculations carry an output log.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.record_review import RecordReview
from tests.api.test_api_conformer_basin_wide_warning import _payload as _conformer_payload
from tests.api.test_api_kfir_rxn import _BUNDLE as _COMPUTED_REACTION_BUNDLE
from tests.api.test_api_kinetics_declarations import _standalone as _kinetics_payload
from tests.api.test_api_statmech_upload import _freq_calc_payload, _sp_calc_payload, _statmech_payload
from tests.api.test_api_transport_upload import _transport_payload
from tests.api.test_api_upload_computed_species import (
    _calc,
    _freq_log_artifact,
    _hydrogen_bundle_payload,
    _opt_log_artifact,
    stub_store_artifact,  # noqa: F401
)
from tests.workflows.test_network_pdep_upload import _full_payload as _pdep_payload

WITH_OUTPUTS = EvidenceBasis.calculations_with_outputs
CALCULATIONS = EvidenceBasis.calculations
PARTIAL = EvidenceBasis.partial_calculations
NONE = EvidenceBasis.none

_EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "bundles"
_PRODUCT_TABLES = ("thermo", "statmech", "kinetics", "transport", "network_solve")
_CO = {"smiles": "CO", "charge": 0, "multiplicity": 1}


def _post(client, path: str, payload: dict) -> dict:
    response = client.post(path, json=payload)
    assert response.status_code in (200, 201), response.text[:1500]
    return response.json()


def _stamps(db_session, record_type: SubmissionRecordType) -> list[EvidenceBasis | None]:
    """Stored bases of every record of one type, in creation order."""
    return list(
        db_session.scalars(
            select(RecordReview.evidence_basis)
            .where(RecordReview.record_type == record_type)
            .order_by(RecordReview.record_id)
        )
    )


def _unstamped(db_session) -> dict[str, int]:
    """Product rows with no stamped review row, by table."""
    counts = {}
    for table in _PRODUCT_TABLES:
        counts[table] = db_session.execute(
            text(
                f"SELECT count(*) FROM {table} p WHERE NOT EXISTS ("
                "SELECT 1 FROM record_review r WHERE r.record_type::text = :t AND r.record_id = p.id "
                "AND r.evidence_basis IS NOT NULL AND r.basis_checked_at IS NOT NULL)"
            ),
            {"t": table},
        ).scalar_one()
    return {table: count for table, count in counts.items() if count}


def _product_rows(db_session) -> int:
    return sum(db_session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() for table in _PRODUCT_TABLES)


@pytest.fixture(autouse=True)
def _every_product_row_is_stamped(db_session):
    yield
    assert _product_rows(db_session) > 0
    assert _unstamped(db_session) == {}


def test_thermo_upload_without_calculations_is_none(client, db_session) -> None:
    _post(
        client,
        "/api/v1/uploads/thermo",
        {
            "enthalpy_reference_kind": "formation_298k",
            "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
            "scientific_origin": "computed",
            "h298_kj_mol": 217.998,
            "thermodynamic_target": {"kind": "equilibrium_ensemble"},
        },
    )
    assert _stamps(db_session, SubmissionRecordType.thermo) == [NONE]


def test_statmech_upload_with_unlogged_energy_and_freq_is_calculations(client, db_session) -> None:
    _post(
        client,
        "/api/v1/uploads/statmech",
        _statmech_payload(
            species_entry=_CO,
            calculations=[
                {"key": "freq1", "calculation": _freq_calc_payload()},
                {"key": "sp1", "calculation": _sp_calc_payload()},
            ],
            source_calculations=[
                {"calculation_key": "freq1", "role": "freq"},
                {"calculation_key": "sp1", "role": "sp"},
            ],
        ),
    )
    assert _stamps(db_session, SubmissionRecordType.statmech) == [CALCULATIONS]


def test_statmech_upload_with_a_freq_only_is_partial(client, db_session) -> None:
    _post(
        client,
        "/api/v1/uploads/statmech",
        _statmech_payload(
            species_entry=_CO,
            calculations=[{"key": "freq1", "calculation": _freq_calc_payload()}],
            source_calculations=[{"calculation_key": "freq1", "role": "freq"}],
        ),
    )
    assert _stamps(db_session, SubmissionRecordType.statmech) == [PARTIAL]


def test_transport_upload_is_stamped_from_its_full_transport_link(client, db_session) -> None:
    _post(client, "/api/v1/uploads/transport", _transport_payload())
    _post(
        client,
        "/api/v1/uploads/transport",
        _transport_payload(
            species_entry=_CO,
            calculations=[
                {
                    "key": "sp1",
                    "calculation": {
                        "type": "sp",
                        "software_release": {"name": "Gaussian", "version": "16"},
                        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
                        "sp_result": {"electronic_energy_hartree": -115.7},
                    },
                }
            ],
            source_calculations=[{"calculation_key": "sp1", "role": "full_transport"}],
        ),
    )
    assert _stamps(db_session, SubmissionRecordType.transport) == [NONE, CALCULATIONS]


def test_kinetics_upload_without_calculations_is_none(client, db_session) -> None:
    _post(client, "/api/v1/uploads/kinetics", _kinetics_payload())
    assert _stamps(db_session, SubmissionRecordType.kinetics) == [NONE]


def test_conformer_upload_stamps_its_nested_statmech_and_transport(client, db_session) -> None:
    payload = _conformer_payload(60.0)
    payload["statmech"] = {"statmech_treatment": "rrho"}
    payload["transport"] = {"sigma_angstrom": 4.7, "epsilon_over_k_k": 530.0}
    _post(client, "/api/v1/uploads/conformers", payload)
    assert _stamps(db_session, SubmissionRecordType.statmech) == [NONE]
    assert _stamps(db_session, SubmissionRecordType.transport) == [NONE]


def _hydrogen_species_bundle(*, sp_logged: bool) -> dict:
    payload = _hydrogen_bundle_payload()
    payload["conformers"][0]["primary_calculation"]["artifacts"] = [_opt_log_artifact()]
    sp_artifacts = [_opt_log_artifact()] if sp_logged else []
    payload["conformers"][0]["additional_calculations"] = [
        _calc("freq0", calc_type="freq", artifacts=[_freq_log_artifact()]),
        _calc("sp0", calc_type="sp", artifacts=sp_artifacts),
    ]
    payload["thermo"] = {
        "enthalpy_reference_kind": "formation_298k",
        "h298_kj_mol": 217.998,
        "source_calculations": [
            {"calculation_key": "sp0", "role": "sp"},
            {"calculation_key": "freq0", "role": "freq"},
            {"calculation_key": "opt0", "role": "opt"},
        ],
        "thermodynamic_target": {"kind": "single_conformer", "conformer_key": "c0"},
    }
    return payload


@pytest.mark.parametrize(
    ("sp_logged", "expected"),
    [
        pytest.param(False, CALCULATIONS, id="energy-without-log"),
        pytest.param(True, WITH_OUTPUTS, id="energy-with-log"),
    ],
)
def test_computed_species_upload_counts_the_logs_stored_in_the_same_deposit(
    client, db_session, stub_store_artifact, sp_logged, expected  # noqa: F811
) -> None:
    _post(client, "/api/v1/uploads/computed-species", _hydrogen_species_bundle(sp_logged=sp_logged))
    assert _stamps(db_session, SubmissionRecordType.thermo) == [expected]


def test_computed_reaction_upload_with_species_energies_only_is_partial(client, db_session) -> None:
    _post(client, "/api/v1/uploads/computed-reaction", _COMPUTED_REACTION_BUNDLE)
    # Reactant and product energies are linked; no transition-state energy or frequency is.
    assert _stamps(db_session, SubmissionRecordType.kinetics) == [PARTIAL, PARTIAL, PARTIAL]
    assert _stamps(db_session, SubmissionRecordType.thermo) == [NONE, NONE, NONE, NONE]


def test_network_pdep_upload_stamps_the_solve(client, db_session) -> None:
    # Every state energy and the barrier are sourced and a barrier_freq is linked; no well_freq is.
    _post(client, "/api/v1/uploads/networks/pdep", _pdep_payload())
    assert _stamps(db_session, SubmissionRecordType.network_solve) == [PARTIAL]
    # The transition-state statmech links a freq and no energy.
    assert _stamps(db_session, SubmissionRecordType.statmech) == [PARTIAL]


def test_network_pdep_upload_with_a_fragment_freq_as_well_freq_stays_partial(client, db_session) -> None:
    payload = copy.deepcopy(_pdep_payload())
    payload["solve"]["source_calculations"].append({"calculation_key": "ethyl_freq", "role": "well_freq"})
    _post(client, "/api/v1/uploads/networks/pdep", payload)
    assert _stamps(db_session, SubmissionRecordType.network_solve) == [PARTIAL]


def _pdep_payload_sourced_per_subject(*, well_freq: bool = True, pairs: bool = True) -> dict:
    """Every participant of each two-species state sourced, and the well's own frequency job linked."""
    payload = copy.deepcopy(_pdep_payload())
    species = {entry["key"]: entry for entry in payload["species"]}
    freq = copy.deepcopy(next(c for c in species["ethyl"]["calculations"] if c["key"] == "ethyl_freq"))
    freq["key"] = "etoo_freq"
    freq["geometry_key"] = species["ethylperoxy"]["conformers"][0]["geometry"]["key"]
    species["ethylperoxy"]["calculations"].append(freq)
    if pairs:
        for state_key, members in (("entrance", ("ethyl", "O2")), ("exit", ("ethene", "HO2"))):
            energy = next(e for e in payload["solve"]["state_energies"] if e["state_key"] == state_key)
            del energy["source_calculation_key"]
            energy["source_calculation_keys"] = [
                {"species_key": member, "calculation_key": f"{member}_sp"} for member in members
            ]
    if well_freq:
        payload["solve"]["source_calculations"].append({"calculation_key": "etoo_freq", "role": "well_freq"})
    return payload


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        pytest.param({}, CALCULATIONS, id="every-subject-sourced"),
        pytest.param({"well_freq": False}, PARTIAL, id="no-well-freq"),
        pytest.param({"pairs": False}, PARTIAL, id="one-fragment-of-each-pair-sourced"),
    ],
)
def test_network_pdep_upload_is_calculations_only_with_every_subject_sourced(
    client, db_session, build, expected
) -> None:
    _post(client, "/api/v1/uploads/networks/pdep", _pdep_payload_sourced_per_subject(**build))
    assert _stamps(db_session, SubmissionRecordType.network_solve) == [expected]


@pytest.mark.parametrize(
    ("filename", "record_type"),
    [
        ("thermo-bundle.json", SubmissionRecordType.thermo),
        ("kinetics-bundle.json", SubmissionRecordType.kinetics),
    ],
)
def test_contribution_bundle_submit_stamps_its_record(client, db_session, filename, record_type) -> None:
    _post(client, "/api/v1/bundles/submit", json.loads((_EXAMPLES / filename).read_text()))
    assert _stamps(db_session, record_type) == [NONE]

"""What a network solve says about its own settings: the transport records behind its Lennard-Jones parameters, the
resolution of its master equation, and the rate treatment of each channel path.

Every refusal is read from ``response.json()["code"]`` and every stored row is read back.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from tckdb_schemas.deposit_warning_messages import render_message
from tckdb_schemas.network_declarations import NetworkProtocolDeclaration

from app.api.deps import get_write_db
from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    KineticsDirection,
    PressureContext,
    RateTreatment,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.deposit_warning import DepositWarning
from app.db.models.network import Network
from app.db.models.network_pdep import (
    NetworkChannel,
    NetworkChannelMicroReaction,
    NetworkSolve,
    NetworkSolveChannelTreatment,
    NetworkSolveTransport,
)
from app.db.models.reaction import ReactionEntry
from app.db.models.species import SpeciesEntry
from app.db.models.transport import Transport
from app.services.network_solve_links import persist_solve_transport_links
from app.services.record_review import ensure_record_review, set_record_review_status
from tests.services.scientific_read._backing import approve_with_open_sources, back_before_approval, back_if_product
from tests.services.scientific_read._factories import make_kinetics
from tests.workflows.test_network_pdep_upload import _full_payload, _parallel_path_payload, _reported_payload

pytestmark = pytest.mark.usefixtures("backed_deposits")

URL = "/api/v1/uploads/networks/pdep"

GRID = "network_solve_energy_grid_not_stated"
LENNARD_JONES = "network_solve_lennard_jones_not_linked"
RESOLUTION = "network_solve_resolution_not_stated"
BARRIERLESS = "network_channel_barrierless_treatment_not_stated"
COMPLETENESS = {GRID, LENNARD_JONES, RESOLUTION, BARRIERLESS}

_LJ = {"sigma_angstrom": 3.4, "epsilon_over_k_k": 120.0}
_ASSOCIATION = {"channel_key": "association_path", "micro_reaction_key": "rxn_assoc"}
_DISSOCIATION = {"channel_key": "dissociation_path", "micro_reaction_key": "rxn_assoc"}
_ELIMINATION = {
    "channel_key": "elimination_path",
    "micro_reaction_key": "rxn_ho2_elim",
    "transition_state_key": "ts_elim",
}


@pytest.fixture(autouse=True)
def _write_dependency_rolls_back_a_refused_request(client, db_session):
    """A savepoint that rolls back on an error, as the real write dependency rolls back its transaction."""

    def write_db():
        savepoint = db_session.begin_nested()
        try:
            yield db_session
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

    client.app.dependency_overrides[get_write_db] = write_db
    yield
    client.app.dependency_overrides.pop(get_write_db, None)


def _give_transport(payload: dict, *species_keys: str, block: dict | None = None) -> dict:
    for species in payload["species"]:
        if species["key"] in species_keys:
            species["transport"] = dict(block or _LJ)
    return payload


def _complete_payload() -> dict:
    """The C2H5 + O2 network with every setting a computed solve is asked for."""
    payload = _give_transport(_full_payload(), "ethylperoxy", "Ar")
    payload["solve"].update(
        transport_sources=[{"species_key": "ethylperoxy"}, {"species_key": "Ar"}],
        protocol={"version": 1, "resolution": "energy"},
        channel_treatments=[
            {**_ASSOCIATION, "treatment": "phase_space_theory"},
            {**_DISSOCIATION, "treatment": "phase_space_theory"},
        ],
    )
    return payload


def _post(client, payload: dict) -> dict:
    response = client.post(URL, json=payload)
    assert response.status_code == 201, response.text[:1500]
    return response.json()


def _refused(client, payload: dict, status: int = 422) -> dict:
    before = client._db_session.scalar(select(func.count()).select_from(NetworkSolve))
    response = client.post(URL, json=payload)
    assert response.status_code == status, response.text[:1500]
    assert client._db_session.scalar(select(func.count()).select_from(NetworkSolve)) == before
    return response.json()


def _completeness(body: dict) -> dict[str, dict]:
    return {w["code"]: w for w in body["warnings"] if w["code"] in COMPLETENESS}


def _solve(session) -> NetworkSolve:
    return session.scalars(select(NetworkSolve).order_by(NetworkSolve.id.desc())).first()


def _reaction_entry_of(session, channel_key: str) -> ReactionEntry:
    return session.scalars(
        select(ReactionEntry)
        .join(NetworkChannelMicroReaction, NetworkChannelMicroReaction.reaction_entry_id == ReactionEntry.id)
        .join(NetworkChannel, NetworkChannel.id == NetworkChannelMicroReaction.channel_id)
        .where(NetworkChannel.channel_key == channel_key)
    ).first()


def _transport_ref_of(session, smiles_species_key: str, payload: dict) -> str:
    """The public ref of the transport record a first upload created for one species."""
    rows = session.execute(
        select(Transport.public_ref, Transport.sigma_angstrom).order_by(Transport.id)
    ).all()
    sigma = next(s["transport"]["sigma_angstrom"] for s in payload["species"] if s["key"] == smiles_species_key)
    (ref,) = [row.public_ref for row in rows if row.sigma_angstrom == sigma]
    return ref


# ---------------------------------------------------------------------------
# Lennard-Jones links
# ---------------------------------------------------------------------------


def test_a_link_by_species_key_stores_the_species_own_transport_record_and_reads_back(client, db_session) -> None:
    body = _post(client, _complete_payload())
    assert LENNARD_JONES not in _completeness(body)

    solve = _solve(db_session)
    links = db_session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all()
    assert len(links) == 2
    for link in links:
        transport = db_session.get(Transport, link.transport_id)
        assert transport.species_entry_id == link.species_entry_id
        assert (transport.sigma_angstrom, transport.epsilon_over_k_k) == (3.4, 120.0)

    read = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}?include=collision_parameters")
    assert read.status_code == 200, read.text
    record = read.json()["record"]
    assert record["available_sections"]["has_collision_parameters"] is True
    rows = record["collision_parameters"]
    assert len(rows) == 2
    entry_refs = {
        db_session.get(SpeciesEntry, link.species_entry_id).public_ref for link in links
    }
    assert {row["species_entry_ref"] for row in rows} == entry_refs
    assert {(row["sigma_angstrom"], row["epsilon_over_k_k"]) for row in rows} == {(3.4, 120.0)}
    assert all(row["transport_ref"].startswith("trp_") or row["transport_ref"] for row in rows)
    assert "transport_id" not in rows[0] and "solve_id" not in rows[0]


def test_a_link_by_transport_ref_cites_a_stored_record(client, db_session) -> None:
    first = _give_transport(_full_payload(), "ethylperoxy", block={"sigma_angstrom": 4.25, "epsilon_over_k_k": 310.0})
    _post(client, first)
    ref = _transport_ref_of(db_session, "ethylperoxy", first)

    second = _full_payload()
    second["solve"]["transport_sources"] = [{"species_key": "ethylperoxy", "transport_ref": ref}]
    body = _post(client, second)

    solve = _solve(db_session)
    (link,) = db_session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all()
    assert db_session.get(Transport, link.transport_id).public_ref == ref
    # Ar is the bath gas and still has no link.
    warning = _completeness(body)[LENNARD_JONES]
    assert warning["context"] == {"species_not_linked": 1, "depositor_supplied": {"species_keys": ["Ar"]}}


def test_a_link_to_a_species_with_no_transport_block_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}]
    body = _refused(client, payload)
    assert body["code"] == "network_solve_transport_undeclared"
    assert body["context"] == {"field": "solve.transport_sources[0]", "species_key": "ethylperoxy"}


def test_a_transport_ref_that_names_nothing_is_a_404(client) -> None:
    payload = _full_payload()
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy", "transport_ref": "trp_does_not_exist"}]
    body = _refused(client, payload, status=404)
    assert body["code"] == "unknown_transport_ref"


def test_a_transport_record_of_another_species_is_refused(client, db_session) -> None:
    first = _give_transport(_full_payload(), "O2", block={"sigma_angstrom": 3.46, "epsilon_over_k_k": 107.4})
    _post(client, first)
    ref = _transport_ref_of(db_session, "O2", first)

    second = _full_payload()
    second["solve"]["transport_sources"] = [{"species_key": "ethylperoxy", "transport_ref": ref}]
    body = _refused(client, second)
    assert body["code"] == "network_solve_transport_species_mismatch"
    assert body["context"] == {
        "field": "solve.transport_sources[0]",
        "species_key": "ethylperoxy",
        "transport_ref": ref,
    }


def test_a_transport_record_with_no_lennard_jones_pair_is_refused(client) -> None:
    payload = _give_transport(_full_payload(), "ethylperoxy", block={"dipole_debye": 2.1})
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}]
    body = _refused(client, payload)
    assert body["code"] == "network_solve_transport_no_lennard_jones"
    assert body["context"]["species_key"] == "ethylperoxy"
    assert body["context"]["field"] == "solve.transport_sources[0]"


def test_a_species_outside_the_solve_is_refused(client) -> None:
    payload = _full_payload()
    # A species of a micro reaction that is in no state of the network and is not a bath gas.
    payload["species"].append(
        {
            "key": "bystander",
            "species_entry": {"smiles": "[CH2]COO", "charge": 0, "multiplicity": 2},
            "transport": dict(_LJ),
        }
    )
    payload["micro_reactions"].append(
        {
            "key": "rxn_isom",
            "reactants": [{"species_key": "ethylperoxy"}],
            "products": [{"species_key": "bystander"}],
        }
    )
    payload["solve"]["transport_sources"] = [{"species_key": "bystander"}]
    body = _refused(client, payload)
    assert body["code"] == "network_solve_transport_species_outside_solve"
    assert body["context"] == {"field": "solve.transport_sources[0].species_key", "species_key": "bystander"}


def test_a_link_cannot_be_added_under_an_approved_solve(client, db_session) -> None:
    first = _give_transport(_full_payload(), "ethylperoxy", "Ar")
    first["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}]
    _post(client, first)
    solve = _solve(db_session)
    (link,) = db_session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all()
    argon = db_session.scalars(
        select(Transport).where(Transport.id != link.transport_id).order_by(Transport.id.desc())
    ).first()

    actor = AppUser(username="solve-links-curator", role=AppUserRole.curator)
    db_session.add(actor)
    db_session.flush()
    ensure_record_review(db_session, record_type=SubmissionRecordType.network_solve, record_id=solve.id)
    back_before_approval(db_session, SubmissionRecordType.network_solve, solve.id, RecordReviewStatus.approved)
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.network_solve,
        record_id=solve.id,
        status=RecordReviewStatus.approved,
        actor=actor,
    )

    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.add(
            NetworkSolveTransport(
                solve_id=solve.id, species_entry_id=argon.species_entry_id, transport_id=argon.id
            )
        )
        db_session.flush()
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.delete(link)
        db_session.flush()


def test_the_database_refuses_a_link_whose_transport_record_is_of_another_species(client, db_session) -> None:
    first = _give_transport(_full_payload(), "ethylperoxy", "Ar")
    _post(client, first)
    solve = _solve(db_session)
    one, other = db_session.scalars(select(Transport).order_by(Transport.id.desc()).limit(2)).all()
    assert one.species_entry_id != other.species_entry_id
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.add(
            NetworkSolveTransport(solve_id=solve.id, species_entry_id=one.species_entry_id, transport_id=other.id)
        )
        db_session.flush()


# ---------------------------------------------------------------------------
# E against E,J
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("resolution", ["energy", "energy_angular_momentum"])
def test_the_resolution_round_trips(client, db_session, resolution) -> None:
    payload = _full_payload()
    payload["solve"]["protocol"] = {"version": 1, "resolution": resolution}
    body = _post(client, payload)
    assert RESOLUTION not in _completeness(body)

    solve = _solve(db_session)
    assert solve.protocol_declaration["resolution"] == resolution
    core = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}").json()["record"]["network_solve"]
    assert core["protocol"]["resolution"] == resolution
    assert core["declarations_unreadable"] is False


def test_the_resolution_alone_is_a_protocol_statement() -> None:
    assert NetworkProtocolDeclaration(version=1, resolution="energy").resolution.value == "energy"
    with pytest.raises(ValidationError, match="at least one treatment"):
        NetworkProtocolDeclaration(version=1)


def test_a_stored_resolution_this_server_does_not_know_reads_as_unreadable(client, db_session) -> None:
    payload = _full_payload()
    payload["solve"]["protocol"] = {"version": 1, "resolution": "energy"}
    _post(client, payload)
    solve = _solve(db_session)
    solve.protocol_declaration = {"version": 1, "resolution": "two_dimensional"}
    db_session.flush()
    core = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}").json()["record"]["network_solve"]
    assert core["protocol"] is None
    assert core["declarations_unreadable"] is True


def test_an_unknown_resolution_is_refused_on_upload(client) -> None:
    payload = _full_payload()
    payload["solve"]["protocol"] = {"version": 1, "resolution": "two_dimensional"}
    response = client.post(URL, json=payload)
    assert response.status_code == 422, response.text[:800]


# ---------------------------------------------------------------------------
# Channel treatments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "treatment", ["rrkm", "variational_tst", "phase_space_theory", "vrc_tst", "variational_tst_scan", "capture"]
)
def test_each_treatment_without_a_cited_rate_round_trips(client, db_session, treatment) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": treatment},
        {**_DISSOCIATION, "treatment": treatment},
        {**_ELIMINATION, "treatment": "rrkm"},
    ]
    body = _post(client, payload)
    assert BARRIERLESS not in _completeness(body)

    solve = _solve(db_session)
    rows = db_session.scalars(
        select(NetworkSolveChannelTreatment).where(NetworkSolveChannelTreatment.solve_id == solve.id)
    ).all()
    assert sorted(row.treatment.value for row in rows) == sorted([treatment, treatment, "rrkm"])
    assert all(row.high_pressure_kinetics_id is None for row in rows)

    read = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}?include=channel_treatments")
    assert read.status_code == 200, read.text
    record = read.json()["record"]
    assert record["available_sections"]["has_channel_treatments"] is True
    served = {(row["channel_key"], row["path_kind"], row["treatment"]) for row in record["channel_treatments"]}
    assert served == {
        ("association_path", "barrierless", treatment),
        ("dissociation_path", "barrierless", treatment),
        ("elimination_path", "saddle_point", "rrkm"),
    }
    by_channel = {row["channel_key"]: row for row in record["channel_treatments"]}
    assert by_channel["association_path"]["transition_state_entry_ref"] is None
    assert by_channel["elimination_path"]["transition_state_entry_ref"]
    assert all(row["high_pressure_kinetics_ref"] is None for row in record["channel_treatments"])


def _high_pressure_rate(client, db_session, *, channel_key: str = "association_path", pressure_context=PressureContext.high_p_limit):
    """A stored rate of one path's reaction, after a first upload has made the reaction entry."""
    _post(client, _full_payload(include_solve=False))
    kinetics = make_kinetics(
        db_session, reaction_entry=_reaction_entry_of(db_session, channel_key), pressure_context=pressure_context
    )
    return kinetics


def _ilt_payload(ref: str) -> dict:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "inverse_laplace_transform", "high_pressure_kinetics_ref": ref},
        {**_DISSOCIATION, "treatment": "inverse_laplace_transform", "high_pressure_kinetics_ref": ref},
    ]
    return payload


def test_an_inverse_laplace_transform_cites_a_high_pressure_limit_rate_and_reads_back(client, db_session) -> None:
    kinetics = _high_pressure_rate(client, db_session)
    body = _post(client, _ilt_payload(kinetics.public_ref))
    assert BARRIERLESS not in _completeness(body)

    solve = _solve(db_session)
    rows = db_session.scalars(
        select(NetworkSolveChannelTreatment).where(NetworkSolveChannelTreatment.solve_id == solve.id)
    ).all()
    assert [row.treatment for row in rows] == [RateTreatment.inverse_laplace_transform] * 2
    assert {row.high_pressure_kinetics_id for row in rows} == {kinetics.id}

    read = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}?include=channel_treatments")
    served = read.json()["record"]["channel_treatments"]
    assert {row["high_pressure_kinetics_ref"] for row in served} == {kinetics.public_ref}
    assert {row["treatment"] for row in served} == {"inverse_laplace_transform"}


def test_an_inverse_laplace_transform_without_a_rate_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [{**_ASSOCIATION, "treatment": "inverse_laplace_transform"}]
    body = _refused(client, payload)
    assert body["code"] == "network_channel_ilt_kinetics_required"
    assert body["context"] == {
        "field": "high_pressure_kinetics_ref",
        "channel_key": "association_path",
        "micro_reaction_key": "rxn_assoc",
        "treatment": "inverse_laplace_transform",
    }


def test_another_treatment_that_cites_a_rate_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "phase_space_theory", "high_pressure_kinetics_ref": "kin_anything"}
    ]
    body = _refused(client, payload)
    assert body["code"] == "network_channel_high_pressure_kinetics_without_ilt"
    assert body["context"]["treatment"] == "phase_space_theory"
    assert body["context"]["channel_key"] == "association_path"


@pytest.mark.parametrize("treatment", ["vrc_tst", "variational_tst_scan", "capture"])
def test_a_treatment_with_no_saddle_point_beside_a_transition_state_is_refused(client, treatment) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [{**_ELIMINATION, "treatment": treatment}]
    body = _refused(client, payload)
    assert body["code"] == "kinetics_barrierless_with_transition_state"
    assert body["context"] == {"field": "transition_state_key", "method": treatment}


@pytest.mark.parametrize("treatment", ["rrkm", "variational_tst", "phase_space_theory"])
def test_a_treatment_that_may_have_a_saddle_point_beside_a_transition_state_is_accepted(client, treatment) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "rrkm"},
        {**_DISSOCIATION, "treatment": "rrkm"},
        {**_ELIMINATION, "treatment": treatment},
    ]
    _post(client, payload)


def test_a_cited_rate_that_names_nothing_is_a_404(client) -> None:
    body = _refused(client, _ilt_payload("kin_does_not_exist"), status=404)
    assert body["code"] == "unknown_kinetics_ref"


def test_a_rate_of_another_reaction_is_refused(client, db_session) -> None:
    kinetics = _high_pressure_rate(client, db_session, channel_key="elimination_path")
    body = _refused(client, _ilt_payload(kinetics.public_ref))
    assert body["code"] == "network_channel_ilt_kinetics_reaction_mismatch"
    assert body["context"] == {
        "field": "solve.channel_treatments[0].high_pressure_kinetics_ref",
        "kinetics_ref": kinetics.public_ref,
    }


@pytest.mark.parametrize("pressure_context", [None, PressureContext.pressure_dependent])
def test_a_rate_not_declared_the_high_pressure_limit_is_refused(client, db_session, pressure_context) -> None:
    kinetics = _high_pressure_rate(client, db_session, pressure_context=pressure_context)
    body = _refused(client, _ilt_payload(kinetics.public_ref))
    assert body["code"] == "network_channel_ilt_kinetics_not_high_pressure_limit"
    assert body["context"] == {
        "field": "solve.channel_treatments[0].high_pressure_kinetics_ref",
        "kinetics_ref": kinetics.public_ref,
        "pressure_context": None if pressure_context is None else pressure_context.value,
    }


def test_forward_and_reverse_of_one_path_cannot_state_different_treatments(client) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "phase_space_theory"},
        {**_DISSOCIATION, "treatment": "variational_tst"},
    ]
    body = _refused(client, payload)
    assert body["code"] == "network_channel_treatment_inconsistent"
    assert body["context"] == {
        "field": "solve.channel_treatments[1]",
        "other_field": "solve.channel_treatments[0]",
        "treatment": "variational_tst",
        "other_treatment": "phase_space_theory",
    }


def test_a_treatment_for_a_path_the_channel_does_not_declare_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {"channel_key": "association_path", "micro_reaction_key": "rxn_ho2_elim", "treatment": "rrkm"}
    ]
    body = _refused(client, payload)
    assert body["code"] == "network_channel_treatment_path_undeclared"
    assert body["context"] == {
        "field": "solve.channel_treatments[0]",
        "channel_key": "association_path",
        "micro_reaction_key": "rxn_ho2_elim",
        "transition_state_key": None,
    }


def test_the_database_refuses_a_transform_with_no_rate(client, db_session) -> None:
    _post(client, _full_payload())
    solve = _solve(db_session)
    path_id = db_session.scalar(
        select(NetworkChannelMicroReaction.id)
        .join(NetworkChannel, NetworkChannel.id == NetworkChannelMicroReaction.channel_id)
        .where(NetworkChannel.channel_key == "association_path", NetworkChannel.network_id == solve.network_id)
    )
    with pytest.raises(DBAPIError, match="ilt_cites_kinetics"), db_session.begin_nested():
        db_session.add(
            NetworkSolveChannelTreatment(
                solve_id=solve.id,
                channel_microreaction_id=path_id,
                treatment=RateTreatment.inverse_laplace_transform,
            )
        )
        db_session.flush()


# ---------------------------------------------------------------------------
# What a computed solve is told it left out
# ---------------------------------------------------------------------------


def test_a_solve_that_states_everything_carries_none_of_the_four(client) -> None:
    assert _completeness(_post(client, _complete_payload())) == {}


def _without_grid(payload: dict) -> dict:
    payload["solve"].pop("grain_count", None)
    payload["solve"].pop("grain_size_cm_inv", None)
    return payload


def _without_links(payload: dict) -> dict:
    payload["solve"]["transport_sources"] = []
    return payload


def _without_resolution(payload: dict) -> dict:
    payload["solve"]["protocol"] = {"version": 1, "reduction_method": "reservoir_state"}
    return payload


def _without_one_treatment(payload: dict) -> dict:
    payload["solve"]["channel_treatments"] = payload["solve"]["channel_treatments"][:1]
    return payload


@pytest.mark.parametrize(
    ("leave_out", "code", "field", "context"),
    [
        (_without_grid, GRID, "solve", {}),
        (
            _without_links,
            LENNARD_JONES,
            "solve.transport_sources",
            {"species_not_linked": 2, "depositor_supplied": {"species_keys": ["ethylperoxy", "Ar"]}},
        ),
        (_without_resolution, RESOLUTION, "solve.protocol", {}),
        (
            _without_one_treatment,
            BARRIERLESS,
            "solve.channel_treatments",
            {
                "paths_not_stated": 1,
                "depositor_supplied": {
                    "paths": [{"channel_key": "dissociation_path", "micro_reaction_key": "rxn_assoc"}]
                },
            },
        ),
    ],
)
def test_each_of_the_four_fires_alone_and_is_stored_on_the_solve(
    client, db_session, leave_out, code, field, context
) -> None:
    body = _post(client, leave_out(_complete_payload()))
    fired = _completeness(body)
    assert set(fired) == {code}
    assert fired[code]["field"] == field
    assert (fired[code].get("context") or {}) == context
    assert fired[code]["message"] == render_message(code, context or None)

    solve = _solve(db_session)
    (stored,) = db_session.scalars(select(DepositWarning).where(DepositWarning.code.in_(COMPLETENESS))).all()
    assert (stored.code, stored.record_type, stored.record_id) == (code, SubmissionRecordType.network_solve, solve.id)


def test_a_grain_size_alone_states_the_grid_and_a_missing_maximum_energy_is_not_reported(client) -> None:
    payload = _without_grid(_complete_payload())
    payload["solve"]["grain_size_cm_inv"] = 10.0
    assert "emax_kj_mol" not in payload["solve"]
    assert _completeness(_post(client, payload)) == {}


def test_a_reported_solve_is_asked_for_none_of_the_four(client) -> None:
    payload = _reported_payload()
    assert "grain_count" not in payload["solve"] and "transport_sources" not in payload["solve"]
    response = client.post(URL, json=payload)
    assert response.status_code == 201, response.text[:1500]
    assert _completeness(response.json()) == {}
    assert "reported_network_solve" in {w["code"] for w in response.json()["warnings"]}


def test_the_sentences_name_the_field_to_fill_and_count_what_is_missing() -> None:
    assert "grain_size_cm_inv or grain_count" in render_message(GRID, None)
    assert "energy_angular_momentum" in render_message(RESOLUTION, None)
    assert "2 species" in render_message(LENNARD_JONES, {"species_not_linked": 2})
    assert "one species" in render_message(LENNARD_JONES, {"species_not_linked": 1})
    assert "transport_sources" in render_message(LENNARD_JONES, None)
    assert render_message(BARRIERLESS, {"paths_not_stated": 3}).startswith("3 barrierless paths")
    assert render_message(BARRIERLESS, {"paths_not_stated": 1}).startswith("One barrierless path")
    assert "channel_treatments" in render_message(BARRIERLESS, None)


def test_no_network_is_left_by_a_refused_link(client, db_session) -> None:
    before = db_session.scalar(select(func.count()).select_from(Network))
    payload = _full_payload()
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}]
    _refused(client, payload)
    assert db_session.scalar(select(func.count()).select_from(Network)) == before


# ---------------------------------------------------------------------------
# The review status of a cited record
# ---------------------------------------------------------------------------

_REJECTED = (RecordReviewStatus.rejected,)
_DEPRECATED = (RecordReviewStatus.approved, RecordReviewStatus.deprecated)


def _actor(db_session) -> AppUser:
    actor = db_session.scalars(select(AppUser).where(AppUser.username == "solve-links-status")).first()
    if actor is None:
        actor = AppUser(username="solve-links-status", role=AppUserRole.curator)
        db_session.add(actor)
        db_session.flush()
    return actor


def _move(db_session, record_type: SubmissionRecordType, record_id: int, *statuses: RecordReviewStatus) -> None:
    actor = _actor(db_session)
    ensure_record_review(db_session, record_type=record_type, record_id=record_id)
    for status in statuses:
        back_before_approval(db_session, record_type, record_id, status)
        set_record_review_status(db_session, record_type=record_type, record_id=record_id, status=status, actor=actor)
    db_session.flush()


@pytest.mark.parametrize("statuses", [_REJECTED, _DEPRECATED], ids=["rejected", "deprecated"])
def test_a_rejected_or_deprecated_transport_record_cannot_be_cited(client, db_session, statuses) -> None:
    first = _give_transport(_full_payload(), "ethylperoxy", block={"sigma_angstrom": 4.25, "epsilon_over_k_k": 310.0})
    _post(client, first)
    ref = _transport_ref_of(db_session, "ethylperoxy", first)
    transport = db_session.scalars(select(Transport).where(Transport.public_ref == ref)).one()
    _move(db_session, SubmissionRecordType.transport, transport.id, *statuses)

    second = _full_payload()
    second["solve"]["transport_sources"] = [{"species_key": "ethylperoxy", "transport_ref": ref}]
    body = _refused(client, second)
    assert body["code"] == "network_solve_transport_not_citable"
    assert body["context"] == {
        "field": "solve.transport_sources[0].transport_ref",
        "transport_ref": ref,
        "review_status": statuses[-1].value,
    }


@pytest.mark.parametrize("statuses", [_REJECTED, _DEPRECATED], ids=["rejected", "deprecated"])
def test_a_rejected_or_deprecated_rate_cannot_be_cited(client, db_session, statuses) -> None:
    kinetics = _high_pressure_rate(client, db_session)
    _move(db_session, SubmissionRecordType.kinetics, kinetics.id, *statuses)
    body = _refused(client, _ilt_payload(kinetics.public_ref))
    assert body["code"] == "network_channel_ilt_kinetics_not_citable"
    assert body["context"] == {
        "field": "solve.channel_treatments[0].high_pressure_kinetics_ref",
        "kinetics_ref": kinetics.public_ref,
        "review_status": statuses[-1].value,
    }


def test_a_record_under_review_can_be_cited(client, db_session) -> None:
    kinetics = _high_pressure_rate(client, db_session)
    _move(db_session, SubmissionRecordType.kinetics, kinetics.id, RecordReviewStatus.under_review)
    _post(client, _ilt_payload(kinetics.public_ref))


_SECTIONS = "include=collision_parameters&include=channel_treatments"


def _solve_citing_one_link_and_one_rate(client, db_session):
    """An approved solve whose only transport link and only cited rate are then moved to ``statuses`` by the caller."""
    kinetics = _high_pressure_rate(client, db_session)
    payload = _give_transport(_ilt_payload(kinetics.public_ref), "ethylperoxy")
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}]
    _post(client, payload)
    solve = _solve(db_session)
    (link,) = db_session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all()
    # The cited rate is approved only for the solve's approval, so the caller can move it afterwards.
    back_if_product(db_session, SubmissionRecordType.network_solve, solve.id)
    approve_with_open_sources(db_session, SubmissionRecordType.network_solve, solve.id, _actor(db_session))
    return solve, db_session.get(Transport, link.transport_id), kinetics


def _served_solve(client, solve: NetworkSolve, profile: str, *, search: bool) -> tuple[dict, str]:
    base = "/api/v1/scientific/network-solves"
    if search:
        response = client.get(f"{base}/search?network_solve_ref={solve.public_ref}&{_SECTIONS}&profile={profile}")
        assert response.status_code == 200, response.text[:800]
        (record,) = response.json()["records"]
    else:
        response = client.get(f"{base}/{solve.public_ref}?{_SECTIONS}&profile={profile}")
        assert response.status_code == 200, response.text[:800]
        record = response.json()["record"]
    return record, response.text


@pytest.mark.parametrize("search", [False, True], ids=["detail", "search"])
@pytest.mark.parametrize("statuses", [_REJECTED, _DEPRECATED], ids=["rejected", "deprecated"])
def test_records_hidden_after_the_deposit_are_withheld_and_the_path_keeps_its_treatment(
    client, db_session, statuses, search
) -> None:
    solve, transport, kinetics = _solve_citing_one_link_and_one_rate(client, db_session)
    paths = {("association_path", "inverse_laplace_transform"), ("dissociation_path", "inverse_laplace_transform")}
    _move(db_session, SubmissionRecordType.transport, transport.id, *statuses)
    if search:
        # The cited rate is still approved, so the search lists the solve and withholds only the transport.
        record, text_ = _served_solve(client, solve, "curated", search=True)
        assert record["available_sections"]["has_collision_parameters"] is False
        assert record["collision_parameters"] == []
        assert [row["high_pressure_kinetics_ref"] for row in record["channel_treatments"]] == [kinetics.public_ref] * 2
        assert transport.public_ref not in text_
    _move(db_session, SubmissionRecordType.kinetics, kinetics.id, *statuses)

    record, _ = _served_solve(client, solve, "exploratory", search=search)
    assert record["available_sections"]["has_collision_parameters"] is True
    assert record["available_sections"]["has_channel_treatments"] is True
    assert [row["transport_ref"] for row in record["collision_parameters"]] == [transport.public_ref]
    assert {(row["channel_key"], row["treatment"]) for row in record["channel_treatments"]} == paths
    assert {row["high_pressure_kinetics_ref"] for row in record["channel_treatments"]} == {kinetics.public_ref}

    if search:
        # A solve resting on a rejected or deprecated rate is below the curated floor: the search leaves it out.
        response = client.get(
            f"/api/v1/scientific/network-solves/search?network_solve_ref={solve.public_ref}&{_SECTIONS}&profile=curated"
        )
        assert response.status_code == 200, response.text[:800]
        assert response.json()["records"] == []
        assert response.json()["pagination"]["total"] == 0
        assert kinetics.public_ref not in response.text and transport.public_ref not in response.text
        return
    record, text_ = _served_solve(client, solve, "curated", search=False)
    assert record["available_sections"]["has_collision_parameters"] is False
    assert record["collision_parameters"] == []
    # The path is still treated: only the pointer to the hidden rate is withheld.
    assert record["available_sections"]["has_channel_treatments"] is True
    assert {(row["channel_key"], row["treatment"]) for row in record["channel_treatments"]} == paths
    assert [row["high_pressure_kinetics_ref"] for row in record["channel_treatments"]] == [None, None]
    assert all(row["reaction_entry_ref"] and row["path_kind"] == "barrierless" for row in record["channel_treatments"])
    assert kinetics.public_ref not in text_
    assert transport.public_ref not in text_


# ---------------------------------------------------------------------------
# One path, one treatment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("direction", [KineticsDirection.forward, KineticsDirection.reverse])
def test_a_rate_of_either_direction_of_the_reaction_is_accepted(client, db_session, direction) -> None:
    _post(client, _full_payload(include_solve=False))
    kinetics = make_kinetics(
        db_session,
        reaction_entry=_reaction_entry_of(db_session, "association_path"),
        pressure_context=PressureContext.high_p_limit,
        direction=direction,
    )
    _post(client, _ilt_payload(kinetics.public_ref))
    rows = db_session.scalars(
        select(NetworkSolveChannelTreatment).where(NetworkSolveChannelTreatment.solve_id == _solve(db_session).id)
    ).all()
    assert [row.high_pressure_kinetics_id for row in rows] == [kinetics.id, kinetics.id]


def test_two_transition_states_of_one_reaction_may_state_different_treatments(client, db_session) -> None:
    payload = _parallel_path_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ELIMINATION, "treatment": "rrkm"},
        {**_ELIMINATION, "transition_state_key": "ts_elim_anti", "treatment": "variational_tst"},
    ]
    _post(client, payload)
    rows = db_session.scalars(
        select(NetworkSolveChannelTreatment).where(NetworkSolveChannelTreatment.solve_id == _solve(db_session).id)
    ).all()
    assert sorted(row.treatment.value for row in rows) == ["rrkm", "variational_tst"]


def test_forward_and_reverse_of_one_path_cannot_cite_different_rates(client, db_session) -> None:
    one = _high_pressure_rate(client, db_session)
    other = make_kinetics(
        db_session,
        reaction_entry=_reaction_entry_of(db_session, "association_path"),
        pressure_context=PressureContext.high_p_limit,
        a=3.4e-11,
    )
    assert one.public_ref != other.public_ref
    payload = _ilt_payload(one.public_ref)
    payload["solve"]["channel_treatments"][1]["high_pressure_kinetics_ref"] = other.public_ref
    body = _refused(client, payload)
    assert body["code"] == "network_channel_treatment_inconsistent"
    assert body["context"] == {
        "field": "solve.channel_treatments[1]",
        "other_field": "solve.channel_treatments[0]",
        "treatment": "inverse_laplace_transform",
        "other_treatment": "inverse_laplace_transform",
    }


def test_a_path_listed_twice_is_refused(client) -> None:
    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "phase_space_theory"},
        {**_ASSOCIATION, "treatment": "phase_space_theory"},
    ]
    response = client.post(URL, json=payload)
    assert response.status_code == 422, response.text[:800]
    assert "channel_treatments must be unique by (channel_key, micro_reaction_key, transition_state_key)" in response.text


def test_a_species_key_listed_twice_is_refused(client) -> None:
    payload = _give_transport(_full_payload(), "ethylperoxy")
    payload["solve"]["transport_sources"] = [{"species_key": "ethylperoxy"}, {"species_key": "ethylperoxy"}]
    response = client.post(URL, json=payload)
    assert response.status_code == 422, response.text[:800]
    assert "transport_sources must name each species_key at most once" in response.text


def test_two_keys_of_one_species_entry_cannot_both_be_linked(client, db_session) -> None:
    _post(client, _give_transport(_full_payload(), "ethylperoxy"))
    solve = _solve(db_session)
    transport = db_session.scalars(select(Transport).order_by(Transport.id.desc())).first()
    entry = db_session.get(SpeciesEntry, transport.species_entry_id)
    before = db_session.scalar(select(func.count()).select_from(NetworkSolveTransport))
    with pytest.raises(ValueError, match="listed more than once"), db_session.begin_nested():
        persist_solve_transport_links(
            db_session,
            solve=solve,
            sources=[
                SimpleNamespace(species_key="first_key", transport_ref=None),
                SimpleNamespace(species_key="second_key", transport_ref=None),
            ],
            species_key_to_entry={"first_key": entry, "second_key": entry},
            transport_by_species_key={"first_key": transport, "second_key": transport},
            solve_species_entry_ids={entry.id},
        )
    assert db_session.scalar(select(func.count()).select_from(NetworkSolveTransport)) == before


# ---------------------------------------------------------------------------
# A dataset release
# ---------------------------------------------------------------------------


def test_a_release_names_the_path_of_each_treatment(client, db_session) -> None:
    from app.services.release.records import serialize_records

    payload = _full_payload()
    payload["solve"]["channel_treatments"] = [
        {**_ASSOCIATION, "treatment": "phase_space_theory"},
        {**_ELIMINATION, "treatment": "rrkm"},
    ]
    _post(client, payload)
    solve = _solve(db_session)

    shipped = serialize_records(
        db_session, record_type=SubmissionRecordType.network_solve, record_ids=[solve.id]
    )[solve.id]["network_solve_channel_treatment"]

    by_channel = {row["channel_key"]: row for row in shipped}
    assert set(by_channel) == {"association_path", "elimination_path"}
    association, elimination = by_channel["association_path"], by_channel["elimination_path"]
    assert association["treatment"] == "phase_space_theory"
    assert association["reaction_entry_ref"] == _reaction_entry_of(db_session, "association_path").public_ref
    assert "transition_state_entry_ref" not in association
    assert elimination["treatment"] == "rrkm"
    assert elimination["reaction_entry_ref"] == _reaction_entry_of(db_session, "elimination_path").public_ref
    assert elimination["transition_state_entry_ref"].startswith("tse_")
    assert association["reaction_entry_ref"] != elimination["reaction_entry_ref"]
    for row in shipped:
        assert not any(key == "id" or key.endswith("_id") for key in row), row

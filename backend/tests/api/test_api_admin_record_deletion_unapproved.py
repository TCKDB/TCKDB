"""``POST /api/v1/admin/record-deletions`` removes a record that was never approved.

A never-approved record takes the same path as an approved one: the same owned rows, the same refusals, the same audit
row written first. Its audit row has no ``first_approved_at``. Records here are created through the upload routes
where a route creates the type; the others are built from the factories, which also leave no review row.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.app import create_app
from app.api.deps import get_db, get_write_db
from app.db.models.common import DatasetReleaseStatus, RecordReviewStatus
from app.db.models.record_deletion import RecordDeletion
from app.services.record_deletion import (
    HISTORY_LINKS,
    OVERLAY_ROWS,
    OWNED_ROWS,
    delete_scientific_record,
)
from app.services.record_review import ensure_record_review, set_record_review_status
from tests._approval_sample import check_required_records
from tests.api.test_api_admin_record_deletion import (
    _RT,
    _count,
    _curator,
    _delete,
    _kinetics,
    _references_left,
    _release,
    _select,
    _species_entry,
)
from tests.api.test_api_kinetics_declarations import _standalone
from tests.api.test_api_provenance_warnings import _thermo_payload
from tests.api.test_api_transport_upload import _transport_payload
from tests.services.scientific_read._backing import back_submission
from tests.services.scientific_read._factories import (
    attach_input_geometry,
    attach_sp_result,
    attach_thermo_source_calculation,
    make_calculation,
    make_conformer_group,
    make_conformer_observation,
    make_geometry,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
)
from tests.workflows.test_network_pdep_upload import _full_payload


@pytest.fixture
def anon_client(db_session: Session):
    """DB overrides but no auth override, so real authentication runs."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as c:
        yield c


_PDEP = "/api/v1/uploads/networks/pdep"
_PREFLIGHT = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "network_solve_requirements_preflight.py"


def _upload_pdep(client) -> dict:
    response = client.post(_PDEP, json=_full_payload())
    assert response.status_code == 201, response.text
    return response.json()


def _refs(session: Session, table: str) -> list[str]:
    return list(session.scalars(text(f"SELECT public_ref FROM {table} ORDER BY id")))


def _audit(session: Session, ref: str) -> RecordDeletion:
    audit = session.scalar(select(RecordDeletion).where(RecordDeletion.record_public_ref == ref))
    assert audit is not None
    return audit


def _preflight_module():
    spec = importlib.util.spec_from_file_location("network_solve_requirements_preflight", _PREFLIGHT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Unrestricted:
    """A session the preflight can run on inside the test transaction, which is already past ``SET TRANSACTION``."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> "_Unrestricted":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, statement, *args, **kwargs):
        if str(statement).startswith("SET TRANSACTION"):
            return None
        return self._session.execute(statement, *args, **kwargs)

    def rollback(self) -> None:
        return None

    def __getattr__(self, name):
        return getattr(self._session, name)


def _preflight_exit(monkeypatch, session: Session) -> int:
    import app.api.deps as deps

    monkeypatch.setattr(deps, "SessionLocal", lambda: _Unrestricted(session))
    return _preflight_module().main()


# ---------------------------------------------------------------------------
# The reported problem
# ---------------------------------------------------------------------------


def test_a_never_approved_computed_solve_from_an_upload_is_deleted_and_its_network_stays(
    client, db_session, login_as, _api_admin_user
) -> None:
    submission_id = _upload_pdep(client)["submission_id"]
    (solve_ref,) = _refs(db_session, "network_solve")
    solve_id = db_session.scalar(text("SELECT id FROM network_solve"))
    network_id = db_session.scalar(text("SELECT id FROM network"))
    states_before = _count(db_session, "SELECT count(*) FROM network_state WHERE network_id = :n", n=network_id)
    assert states_before > 0
    participants_before = _count(db_session, "SELECT count(*) FROM network_state_participant")
    assert participants_before > 0
    assert _count(db_session, "SELECT count(*) FROM record_review WHERE first_approved_at IS NOT NULL") == 0
    owned_before = {
        owned.table: _count(db_session, f"SELECT count(*) FROM {owned.table} WHERE {owned.predicate}", id=solve_id)
        for owned in OWNED_ROWS[_RT.network_solve]
    }
    assert owned_before["network_solve_bath_gas"] >= 1 and owned_before["network_solve_state_energy"] >= 1

    login_as(_api_admin_user)
    response = _delete(client, "network_solve", solve_ref)

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["record_type"] == "network_solve" and body["public_ref"] == solve_ref
    assert body["first_approved_at"] is None
    assert body["removed_rows"]["network_solve"] == 1
    assert body["removed_rows"]["record_review"] == 1
    assert body["removed_rows"]["submission_record_link"] == 1
    assert _count(db_session, "SELECT count(*) FROM network_solve WHERE id = :id", id=solve_id) == 0
    assert _references_left(db_session, _RT.network_solve, solve_id) == {}
    # The network the solve belongs to, and its states, are not the solve's to remove.
    assert _count(db_session, "SELECT count(*) FROM network WHERE id = :id", id=network_id) == 1
    assert _count(db_session, "SELECT count(*) FROM network_state WHERE network_id = :n", n=network_id) == states_before
    assert _count(db_session, "SELECT count(*) FROM network_state_participant") == participants_before

    audit = _audit(db_session, solve_ref)
    assert audit.first_approved_at is None
    assert audit.snapshot["record"]["public_ref"] == solve_ref
    for table, count in owned_before.items():
        assert len(audit.snapshot["owned"][table]) == count, table
    assert audit.snapshot["overlays"]["record_review"][0]["first_approved_at"] is None

    detail = client.get(f"/api/v1/admin/record-deletions/{solve_ref}")
    assert detail.status_code == 200 and detail.json()["first_approved_at"] is None
    listing = client.get("/api/v1/admin/record-deletions").json()
    assert [item["first_approved_at"] for item in listing["items"]] == [None]
    assert client.get(f"/api/v1/submissions/{submission_id}").status_code == 200


def test_the_solve_a_preflight_stops_on_is_removed_through_the_route_and_the_preflight_is_clean(
    client, db_session, login_as, _api_admin_user, monkeypatch
) -> None:
    from app.services.network_solve_requirements import plan_network_solve_requirements

    _upload_pdep(client)
    (solve_ref,) = _refs(db_session, "network_solve")
    # The upload route refuses a computed solve with no bath gas, so the stored state the migration stops on is made
    # by hand.
    db_session.execute(text("DELETE FROM network_solve_bath_gas"))
    plan = plan_network_solve_requirements(db_session.connection())
    assert len(plan.problems) == 1 and solve_ref in plan.problems[0]
    assert _preflight_exit(monkeypatch, db_session) == 2

    login_as(_api_admin_user)
    response = _delete(client, "network_solve", solve_ref, reason="deposited without its bath gas")

    assert response.status_code == 201, response.json()
    assert response.json()["first_approved_at"] is None
    assert plan_network_solve_requirements(db_session.connection()).problems == []
    assert _preflight_exit(monkeypatch, db_session) == 0


# ---------------------------------------------------------------------------
# One never-approved record of each type
# ---------------------------------------------------------------------------


def _thermo(client, session):
    response = client.post("/api/v1/uploads/thermo", json=_thermo_payload(h298_kj_mol=1.0))
    assert response.status_code == 201, response.text
    return _RT.thermo, _refs(session, "thermo")[0]


def _kinetics_upload(client, session):
    response = client.post("/api/v1/uploads/kinetics", json=_standalone())
    assert response.status_code == 201, response.text
    return _RT.kinetics, _refs(session, "kinetics")[0]


def _transport(client, session):
    response = client.post("/api/v1/uploads/transport", json=_transport_payload())
    assert response.status_code == 201, response.text
    return _RT.transport, _refs(session, "transport")[0]


def _statmech(client, session):
    _upload_pdep(client)
    return _RT.statmech, _refs(session, "statmech")[0]


def _calculation(client, session):
    calculation = make_calculation(session, species_entry_id=_species_entry(session).id)
    attach_sp_result(session, calculation=calculation, electronic_energy_hartree=-40.5)
    attach_input_geometry(session, calculation=calculation, geometry=make_geometry(session, natoms=1))
    return _RT.calculation, calculation.public_ref


def _conformer_observation(client, session):
    group = make_conformer_group(session, _species_entry(session))
    return _RT.conformer_observation, make_conformer_observation(session, conformer_group=group).public_ref


def _transition_state_entry(client, session):
    from tests.api.test_api_admin_record_deletion import _reaction_entry

    entry = make_transition_state_entry(
        session, transition_state=make_transition_state(session, reaction_entry=_reaction_entry(session))
    )
    return _RT.transition_state_entry, entry.public_ref


_BUILDERS = {
    "thermo": _thermo,
    "kinetics": _kinetics_upload,
    "statmech": _statmech,
    "transport": _transport,
    "calculation": _calculation,
    "conformer_observation": _conformer_observation,
    "transition_state_entry": _transition_state_entry,
}


@pytest.mark.parametrize("name", sorted(_BUILDERS))
def test_a_never_approved_record_of_each_type_is_deleted_and_nothing_references_it(
    client, db_session, login_as, _api_admin_user, name
) -> None:
    record_type, ref = _BUILDERS[name](client, db_session)
    root = record_type.value
    record_id = db_session.scalar(text(f"SELECT id FROM {root} WHERE public_ref = :r"), {"r": ref})
    assert (
        _count(
            db_session,
            "SELECT count(*) FROM record_review WHERE record_type = CAST(:t AS submission_record_type) "
            "AND record_id = :id AND first_approved_at IS NOT NULL",
            t=root,
            id=record_id,
        )
        == 0
    )

    login_as(_api_admin_user)
    response = _delete(client, root, ref)

    assert response.status_code == 201, response.json()
    assert response.json()["first_approved_at"] is None
    assert _count(db_session, f"SELECT count(*) FROM {root} WHERE id = :id", id=record_id) == 0
    assert _references_left(db_session, record_type, record_id) == {}
    assert _audit(db_session, ref).first_approved_at is None
    assert _delete(client, root, ref).status_code == 410


def test_a_never_approved_network_is_deleted_once_its_solve_is(client, db_session, login_as, _api_admin_user) -> None:
    _upload_pdep(client)
    network_ref, solve_ref = _refs(db_session, "network")[0], _refs(db_session, "network_solve")[0]
    network_id = db_session.scalar(text("SELECT id FROM network"))
    login_as(_api_admin_user)

    refused = _delete(client, "network", network_ref)
    assert refused.status_code == 409 and refused.json()["code"] == "record_deletion_cited"
    assert {"record_type": "network_solve", "public_ref": solve_ref, "via": "network_solve.network_id"} in refused.json()[
        "context"
    ]["cited_by"]
    assert _count(db_session, "SELECT count(*) FROM record_deletion") == 0

    assert _delete(client, "network_solve", solve_ref).status_code == 201
    deleted = _delete(client, "network", network_ref)
    assert deleted.status_code == 201, deleted.json()
    assert deleted.json()["removed_rows"]["network_state"] >= 1
    assert _references_left(db_session, _RT.network, network_id) == {}


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def test_a_never_approved_calculation_a_thermo_record_cites_is_refused_and_nothing_changes(
    client, db_session, login_as, _api_admin_user
) -> None:
    entry = _species_entry(db_session)
    calculation = make_calculation(db_session, species_entry_id=entry.id)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_source_calculation(db_session, thermo=thermo, calculation=calculation)
    ensure_record_review(db_session, record_type=_RT.calculation, record_id=calculation.id)
    login_as(_api_admin_user)

    response = _delete(client, "calculation", calculation.public_ref)

    assert response.status_code == 409
    assert response.json()["code"] == "record_deletion_cited"
    assert response.json()["context"]["cited_by"] == [
        {"record_type": "thermo", "public_ref": thermo.public_ref, "via": "thermo_source_calculation.calculation_id"}
    ]
    assert _count(db_session, "SELECT count(*) FROM calculation WHERE id = :id", id=calculation.id) == 1
    assert _count(db_session, "SELECT count(*) FROM record_review WHERE record_id = :id", id=calculation.id) == 1
    assert _count(db_session, "SELECT count(*) FROM record_deletion") == 0


def test_an_uploaded_conformer_observation_its_calculations_and_group_cite_is_refused(
    client, db_session, login_as, _api_admin_user
) -> None:
    _upload_pdep(client)
    observation_ref = _refs(db_session, "conformer_observation")[0]
    login_as(_api_admin_user)

    response = _delete(client, "conformer_observation", observation_ref)

    assert response.status_code == 409
    assert response.json()["code"] == "record_deletion_cited"
    assert {c["via"] for c in response.json()["context"]["cited_by"]} >= {"conformer_group.representative_observation_id"}
    assert _count(db_session, "SELECT count(*) FROM record_deletion") == 0


def test_a_never_approved_record_in_a_draft_release_selection_is_a_citation(
    client, db_session, login_as, _api_admin_user
) -> None:
    kinetics = _kinetics(db_session, approve=False)
    release = _release(db_session, status=DatasetReleaseStatus.draft, tag="rdel-unapproved-draft")
    selection = _select(db_session, release, kinetics, _api_admin_user)
    login_as(_api_admin_user)

    response = _delete(client, "kinetics", kinetics.public_ref)

    assert response.status_code == 409
    assert response.json()["code"] == "record_deletion_cited"
    assert response.json()["context"]["cited_by"] == [
        {"record_type": "release_selection", "public_ref": selection.public_ref, "via": "dataset_release rdel-unapproved-draft"}
    ]
    assert _count(db_session, "SELECT count(*) FROM kinetics WHERE id = :id", id=kinetics.id) == 1


def test_a_never_approved_record_in_a_published_release_is_refused_until_the_release_is_withdrawn(
    client, db_session, login_as, _api_admin_user
) -> None:
    kinetics = _kinetics(db_session, approve=False)
    release = _release(db_session, status=DatasetReleaseStatus.published, tag="rdel-unapproved-pub")
    _select(db_session, release, kinetics, _api_admin_user)
    login_as(_api_admin_user)

    refused = _delete(client, "kinetics", kinetics.public_ref)

    assert refused.status_code == 409
    assert refused.json()["code"] == "record_deletion_in_published_release"
    assert refused.json()["context"]["releases"] == [{"tag": "rdel-unapproved-pub", "release_ref": release.public_ref}]
    assert _count(db_session, "SELECT count(*) FROM kinetics WHERE id = :id", id=kinetics.id) == 1

    release.status = DatasetReleaseStatus.withdrawn
    release.withdrawn_at = datetime.now(timezone.utc).replace(tzinfo=None)
    release.withdrawn_reason = "superseded"
    db_session.flush()

    assert _delete(client, "kinetics", kinetics.public_ref).status_code == 201


def test_only_an_admin_deletes_a_never_approved_record(
    client, db_session, login_as, _api_curator_user, _api_other_user, anon_client
) -> None:
    kinetics = _kinetics(db_session, approve=False)
    login_as(_api_curator_user)
    assert _delete(client, "kinetics", kinetics.public_ref).status_code == 403
    login_as(_api_other_user)
    assert _delete(client, "kinetics", kinetics.public_ref).status_code == 403
    assert _delete(anon_client, "kinetics", kinetics.public_ref).status_code == 401
    assert _count(db_session, "SELECT count(*) FROM kinetics WHERE id = :id", id=kinetics.id) == 1
    assert _count(db_session, "SELECT count(*) FROM record_deletion") == 0


def test_a_blank_reason_is_refused_for_a_never_approved_record(client, db_session, login_as, _api_admin_user) -> None:
    kinetics = _kinetics(db_session, approve=False)
    login_as(_api_admin_user)
    assert _delete(client, "kinetics", kinetics.public_ref, reason="  ").status_code == 422
    assert _count(db_session, "SELECT count(*) FROM kinetics WHERE id = :id", id=kinetics.id) == 1


# ---------------------------------------------------------------------------
# The audit, the savepoint and what else is left alone
# ---------------------------------------------------------------------------


def test_the_audit_reads_a_never_approved_and_an_approved_deletion_apart(
    client, db_session, login_as, _api_admin_user
) -> None:
    approved_ref = _kinetics(db_session).public_ref
    never_ref = _kinetics(db_session, approve=False).public_ref
    login_as(_api_admin_user)
    assert _delete(client, "kinetics", approved_ref).status_code == 201
    assert _delete(client, "kinetics", never_ref).status_code == 201

    items = {item["public_ref"]: item for item in client.get("/api/v1/admin/record-deletions").json()["items"]}
    assert items[approved_ref]["first_approved_at"] is not None
    assert items[never_ref]["first_approved_at"] is None
    assert client.get(f"/api/v1/admin/record-deletions/{never_ref}").json()["first_approved_at"] is None


def test_a_failure_after_the_audit_row_rolls_the_audit_row_and_the_deletes_back(
    db_session, _api_admin_user, monkeypatch
) -> None:
    import app.services.record_deletion as service
    from app.db.models.app_user import AppUser

    kinetics = _kinetics(db_session, approve=False)
    kinetics_id, ref = kinetics.id, kinetics.public_ref

    def boom(*args, **kwargs):
        raise RuntimeError("recheck failed")

    monkeypatch.setattr(service, "recheck_records", boom)
    with pytest.raises(RuntimeError, match="recheck failed"):
        delete_scientific_record(
            db_session,
            record_type=_RT.kinetics,
            public_ref=ref,
            reason="x",
            actor=db_session.get(AppUser, _api_admin_user),
        )
    assert _count(db_session, "SELECT count(*) FROM record_deletion") == 0
    assert _count(db_session, "SELECT count(*) FROM kinetics WHERE id = :id", id=kinetics_id) == 1


def test_a_deleted_records_submission_still_reads_lists_the_rest_and_can_be_decided(
    client, db_session, login_as, _api_admin_user, _api_curator_user, _api_test_user
) -> None:
    submission_id = _upload_pdep(client)["submission_id"]
    submission_ref = db_session.scalar(text("SELECT public_ref FROM submission WHERE id = :id"), {"id": submission_id})
    login_as(_api_admin_user)
    linked_before = _count(db_session, "SELECT count(*) FROM submission_record_link WHERE submission_id = :s", s=submission_id)
    solve_ref = _refs(db_session, "network_solve")[0]
    assert _delete(client, "network_solve", solve_ref).status_code == 201

    links = client.get(f"/api/v1/submissions/{submission_id}/record-links")
    assert links.status_code == 200
    assert len(links.json()) == linked_before - 1
    assert solve_ref not in str(links.json())
    sub = client.get(f"/api/v1/submissions/{submission_id}")
    assert sub.status_code == 200 and sub.json()["status"] == "pending"
    assert client.get(f"/api/v1/submissions/{submission_id}/audit-events").status_code == 200

    # What is left can be approved: the curator approves it and every remaining link moves to approved.
    back_submission(db_session, submission_id)  # approval needs every product record backed by logged calculations
    login_as(_api_curator_user)
    check_required_records(db_session, submission_id, _api_curator_user)
    approved = client.post(f"/api/v1/submissions/{submission_id}/approve")
    assert approved.status_code == 200, approved.json()
    assert approved.json()["skipped_records"] == []
    statuses = set(db_session.scalars(text("SELECT status::text FROM record_review WHERE record_type <> 'artifact'")))
    assert statuses == {RecordReviewStatus.approved.value}
    assert submission_ref


def test_a_submission_whose_every_deletable_record_is_deleted_can_still_be_rejected(
    client, db_session, login_as, _api_admin_user, _api_curator_user
) -> None:
    submission_id = client.post("/api/v1/uploads/transport", json=_transport_payload()).json()["submission_id"]
    login_as(_api_admin_user)
    assert _delete(client, "transport", _refs(db_session, "transport")[0]).status_code == 201
    login_as(_api_curator_user)

    rejected = client.post(f"/api/v1/submissions/{submission_id}/reject", json={"reason": "bad parameters"})

    assert rejected.status_code == 200, rejected.json()
    assert rejected.json()["status"] == "rejected"


_IDENTITY_TABLES = (
    "species",
    "species_entry",
    "chem_reaction",
    "reaction_entry",
    "transition_state",
    "conformer_group",
    "geometry",
    "level_of_theory",
    "software",
    "software_release",
)


def test_no_identity_table_is_owned_and_no_identity_row_goes_with_a_deletion(
    client, db_session, login_as, _api_admin_user
) -> None:
    owned = {t.table for tables in OWNED_ROWS.values() for t in tables}
    owned |= {overlay.table for overlay in OVERLAY_ROWS} | {link.table for link in HISTORY_LINKS}
    assert owned.isdisjoint(_IDENTITY_TABLES)

    _upload_pdep(client)
    before = {t: _count(db_session, f"SELECT count(*) FROM {t}") for t in _IDENTITY_TABLES}
    assert all(before.values()), before
    login_as(_api_admin_user)
    deleted = 0
    for record_type in ("network_solve", "network", "statmech"):
        assert _delete(client, record_type, _refs(db_session, record_type)[0]).status_code == 201
        deleted += 1
    for _ in range(4):
        for ref in _refs(db_session, "calculation"):
            deleted += _delete(client, "calculation", ref).status_code == 201

    assert deleted > 10
    assert {t: _count(db_session, f"SELECT count(*) FROM {t}") for t in _IDENTITY_TABLES} == before
    # A deposit's identity rows keep their review rows: only the deleted records' were removed.
    assert _count(db_session, "SELECT count(*) FROM record_review WHERE record_type = 'species_entry'") > 0


def test_a_review_status_of_rejected_is_still_never_approved(client, db_session, login_as, _api_admin_user) -> None:
    kinetics = _kinetics(db_session, approve=False)
    ref = kinetics.public_ref
    ensure_record_review(db_session, record_type=_RT.kinetics, record_id=kinetics.id)
    set_record_review_status(
        db_session,
        record_type=_RT.kinetics,
        record_id=kinetics.id,
        status=RecordReviewStatus.rejected,
        actor=_curator(db_session),
    )
    login_as(_api_admin_user)

    response = _delete(client, "kinetics", ref)

    assert response.status_code == 201, response.json()
    assert response.json()["first_approved_at"] is None
    assert _audit(db_session, ref).snapshot["overlays"]["record_review"][0]["status"] == "rejected"

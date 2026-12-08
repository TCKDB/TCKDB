"""API coverage for curator reproducibility and supersession operations."""

from __future__ import annotations

import hashlib

from app.api.config import settings
from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import (
    AppUserRole,
    ArtifactKind,
    CalculationType,
    RecordReviewStatus,
    ReproducibilityGrade,
    SubmissionRecordType,
)
from app.db.models.network import Network
from app.db.models.reaction import ChemReaction
from app.services.record_review import ensure_record_review, set_record_review_status


def _assessment_url(record_type: str, record_handle: int | str) -> str:
    return f"/api/v1/curation/reproducibility-assessments/{record_type}/{record_handle}"


def _approved_network(db_session, *, name: str, actor: AppUser) -> Network:
    network = Network(name=name, created_by=actor.id)
    db_session.add(network)
    db_session.flush()
    ensure_record_review(
        db_session,
        record_type=SubmissionRecordType.network,
        record_id=network.id,
    )
    # Approved by someone else: ``actor`` created the network and may not approve it.
    approver = AppUser(username=f"approver_of_{name}_{network.id}", role=AppUserRole.curator)
    db_session.add(approver)
    db_session.flush()
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.network,
        record_id=network.id,
        status=RecordReviewStatus.approved,
        actor=approver,
    )
    return network


def test_evaluation_is_curator_gated_and_server_derived(
    client,
    db_session,
    login_as,
    _api_curator_user,
) -> None:
    reaction = ChemReaction()
    db_session.add(reaction)
    db_session.flush()
    url = _assessment_url("reaction", reaction.id) + "/evaluate"

    assert client.post(url).status_code == 403
    login_as(_api_curator_user)
    response = client.post(url)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["grade"] == ReproducibilityGrade.insufficient.value
    assert body["rubric_name"] == "tckdb_reproducibility"
    assert body["rubric_version"] == 1
    assert body["assessor_kind"] == "system"
    assert body["record_ref"] == reaction.public_ref


def test_latest_assessment_read_is_curator_gated(
    client,
    db_session,
    login_as,
    _api_curator_user,
) -> None:
    reaction = ChemReaction()
    db_session.add(reaction)
    db_session.flush()
    base = _assessment_url("reaction", reaction.id)
    login_as(_api_curator_user)

    assert client.get(base + "/latest").status_code == 404
    created = client.post(base + "/evaluate")
    latest = client.get(base + "/latest")

    assert created.status_code == 201
    assert latest.status_code == 200
    assert latest.json()["assessment_ref"] == created.json()["assessment_ref"]


def test_curator_can_supersede_approved_same_subject_records(
    client,
    db_session,
    login_as,
    _api_curator_user,
) -> None:
    actor = db_session.get(AppUser, _api_curator_user)
    old = _approved_network(db_session, name="same subject", actor=actor)
    new = _approved_network(db_session, name="same subject", actor=actor)
    login_as(_api_curator_user)

    response = client.post(
        "/api/v1/curation/scientific-record-supersessions",
        json={
            "record_type": "network",
            "superseded_record_id": old.id,
            "superseding_record_id": new.id,
            "reason": "corrected network evidence",
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["created_by"] == _api_curator_user
    assert response.json()["superseded_record_id"] == old.id


def _reaction(db_session) -> ChemReaction:
    reaction = ChemReaction()
    db_session.add(reaction)
    db_session.flush()
    return reaction


def test_evaluate_and_latest_by_public_ref(client, db_session, login_as, _api_curator_user) -> None:
    reaction = _reaction(db_session)
    base = _assessment_url("reaction", reaction.public_ref)
    login_as(_api_curator_user)

    created = client.post(base + "/evaluate")
    latest = client.get(base + "/latest")

    assert created.status_code == 201, created.text
    assert created.json()["record_ref"] == reaction.public_ref
    assert latest.status_code == 200, latest.text
    assert latest.json()["assessment_ref"] == created.json()["assessment_ref"]


def test_ref_form_keeps_the_role_gate(client, db_session, login_as, _api_curator_user) -> None:
    reaction = _reaction(db_session)
    base = _assessment_url("reaction", reaction.public_ref)

    assert client.post(base + "/evaluate").status_code == 403
    assert client.get(base + "/latest").status_code == 403


def test_unknown_ref_is_404_handle_not_found(client, db_session, login_as, _api_curator_user) -> None:
    base = _assessment_url("reaction", "rxn_" + "a" * 26)
    login_as(_api_curator_user)

    for response in (client.post(base + "/evaluate"), client.get(base + "/latest")):
        assert response.status_code == 404, response.text
        assert response.json()["code"] == "handle_not_found"


def test_wrong_kind_ref_is_handle_type_mismatch(client, db_session, login_as, _api_curator_user) -> None:
    base = _assessment_url("reaction", "spe_" + "a" * 26)
    login_as(_api_curator_user)

    for response in (client.post(base + "/evaluate"), client.get(base + "/latest")):
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "handle_type_mismatch"


def test_malformed_handle_is_invalid_handle(client, db_session, login_as, _api_curator_user) -> None:
    base = _assessment_url("reaction", "not-a-handle")
    login_as(_api_curator_user)

    response = client.get(base + "/latest")

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_handle"


def _id_keys(payload, path="") -> list[str]:
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if value is not None and (key in {"id", "record_id", "created_by"} or key.endswith(("_id", "_ids"))):
                found.append(f"{path}.{key}")
            found.extend(_id_keys(value, f"{path}.{key}"))
    elif isinstance(payload, list):
        for index, item in enumerate(payload):
            found.extend(_id_keys(item, f"{path}[{index}]"))
    return found


def _digit_keys(payload, path="") -> list[str]:
    found: list[str] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key.isdigit():
                found.append(f"{path}.{key}")
            found.extend(_digit_keys(value, f"{path}.{key}"))
    elif isinstance(payload, list):
        for index, item in enumerate(payload):
            found.extend(_digit_keys(item, f"{path}[{index}]"))
    return found


def test_no_integer_ids_under_hosted_public(
    client, db_session, login_as, _api_curator_user, monkeypatch
) -> None:
    from tests.services.scientific_read._factories import make_calculation, make_species, make_species_entry

    monkeypatch.setattr(settings, "deployment_mode", "hosted_public")
    monkeypatch.setattr(settings, "allow_public_internal_ids", False)
    entry = make_species_entry(db_session, make_species(db_session))
    calculation = make_calculation(db_session, type=CalculationType.opt, species_entry_id=entry.id)
    output = b"Entering Gaussian System output"
    db_session.add(
        CalculationArtifact(
            calculation_id=calculation.id,
            kind=ArtifactKind.output_log,
            uri="s3://repro/no-ids.log",
            sha256=hashlib.sha256(output).hexdigest(),
            bytes=len(output),
            filename="job.log",
        )
    )
    db_session.flush()
    base = _assessment_url("calculation", calculation.public_ref)
    login_as(_api_curator_user)

    created = client.post(base + "/evaluate")
    latest = client.get(base + "/latest")

    for response in (created, latest):
        assert response.status_code in (200, 201), response.text
        body = response.json()
        assert _id_keys(body) == []
        assert body["record_ref"] == calculation.public_ref
        assert body["assessment_ref"].startswith("rpa_")
        assert _digit_keys(body) == []
        assert list(body["context_json"]["calculation_evidence"]) == [calculation.public_ref]
    assert latest.json()["context_json"], "the evaluated context is still returned"


def test_null_id_fields_are_kept_under_hosted_public(
    client, db_session, login_as, _api_curator_user, monkeypatch
) -> None:
    from tests.services.scientific_read._factories import make_calculation, make_species, make_species_entry

    monkeypatch.setattr(settings, "deployment_mode", "hosted_public")
    monkeypatch.setattr(settings, "allow_public_internal_ids", False)
    entry = make_species_entry(db_session, make_species(db_session))
    calculation = make_calculation(db_session, type=CalculationType.opt, species_entry_id=entry.id)
    login_as(_api_curator_user)

    body = client.post(_assessment_url("calculation", calculation.public_ref) + "/evaluate").json()

    assert body["context_json"]["target"]["columns"]["lot_id"] is None
    assert body["context_json"]["target"]["columns"]["software_release_id"] is None
    assert "species_entry_id" not in body["context_json"]["target"]["columns"]
    attribution = next(c for c in body["context_json"]["checks"] if c["name"] == "source_attribution")
    assert attribution["evidence"] == {
        "literature_id": None,
        "software_release_id": None,
        "level_of_theory_id": None,
    }


def test_applied_energy_correction_takes_only_its_integer_handle(
    client, db_session, login_as, _api_curator_user
) -> None:
    from tests.services.scientific_read._factories import (
        make_applied_energy_correction,
        make_energy_correction_scheme,
        make_species,
        make_species_entry,
    )

    entry = make_species_entry(db_session, make_species(db_session))
    correction = make_applied_energy_correction(
        db_session, target_species_entry=entry, scheme=make_energy_correction_scheme(db_session)
    )
    login_as(_api_curator_user)

    created = client.post(_assessment_url("applied_energy_correction", correction.id) + "/evaluate")
    latest = client.get(_assessment_url("applied_energy_correction", correction.id) + "/latest")
    ref_shaped = client.get(_assessment_url("applied_energy_correction", "aec_" + "a" * 26) + "/latest")

    assert created.status_code == 201, created.text
    assert latest.status_code == 200, latest.text
    assert ref_shaped.status_code == 422, ref_shaped.text
    assert ref_shaped.json()["code"] == "handle_type_mismatch"

"""A calculation can state that its program wrote no output log, end to end through the upload and read APIs.

Held here, over HTTP so the code and context reach the client:

* the statement is stored as made and read back on the calculation read and the scientific calculation detail; a
  calculation that did not state it reads ``null``;
* the statement beside an ``output_log`` artifact is refused with ``calculation_output_log_contradiction``, both when
  the log is inline in a bundle and when it is attached afterwards, and a refusal writes nothing;
* the statement is provenance only: a calculation that makes it gets the same trust outcome, the same reproducibility
  grade and the same evidence basis as one that does not.
"""

from __future__ import annotations

import base64
import copy

import pytest
from sqlalchemy import func, select

from app.db.models.calculation import Calculation, CalculationArtifact
from app.db.models.common import (
    CalculationType,
    EvidenceBasis,
    OutputLogAbsence,
    StatmechCalculationRole,
    SubmissionRecordType,
)
from app.schemas.entities.calculation import CalculationRead
from app.services.evidence_basis import derive_basis
from app.services.reproducibility_rubric import evaluate_reproducibility
from tests import composite_p5_fixtures as comp
from tests.services.scientific_read._factories import (
    attach_statmech_source_calculation,
    make_calculation,
    make_lot,
    make_species,
    make_species_entry,
    make_statmech,
    next_inchi_key,
    unbacked,
)

CODE = "calculation_output_log_contradiction"
CONFORMERS = "/api/v1/uploads/conformers"
COMPUTED_SPECIES = "/api/v1/uploads/computed-species"
WATER_XYZ = "3\nwater\nO 0.000000 0.000000 0.117300\nH 0.000000 0.757200 -0.469200\nH 0.000000 -0.757200 -0.469200"
SOFTWARE = {"name": "pyscf", "version": "2.4.0"}
LEVEL = {"method": "b3lyp", "basis": "def2-svp"}
GAUSSIAN_LOG = b"Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n"

make_statmech = unbacked(make_statmech)


@pytest.fixture(autouse=True)
def stored(monkeypatch):
    """The object-store writes the stub received, so a refusal can be shown to have written nothing."""
    calls: list[str] = []

    def store(content, sha256):
        calls.append(sha256)
        return f"s3://test-bucket/{sha256[:2]}/{sha256}"

    monkeypatch.setattr("app.services.artifact_persistence.store_artifact", store)
    return calls


def _artifact(kind: str, filename: str, content: bytes = GAUSSIAN_LOG) -> dict:
    return {"kind": kind, "filename": filename, "content_base64": base64.b64encode(content).decode()}


def _opt(**extra) -> dict:
    return {
        "type": "opt",
        "software_release": dict(SOFTWARE),
        "level_of_theory": dict(LEVEL),
        "opt_result": {"converged": True, "n_steps": 5, "final_energy_hartree": -76.4},
        **extra,
    }


def _deposit(client, **extra) -> Calculation:
    response = client.post(
        CONFORMERS,
        json={
            "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": WATER_XYZ},
            "calculation": _opt(**extra),
        },
    )
    assert response.status_code == 201, response.text[:1500]
    return response.json()["primary_calculation"]["calculation_ref"]


def _row(db_session, ref: str) -> Calculation:
    return db_session.scalars(select(Calculation).where(Calculation.public_ref == ref)).one()


def _provenance(client, ref: str) -> dict:
    response = client.get(f"/api/v1/scientific/calculations/{ref}")
    assert response.status_code == 200, response.text[:800]
    return response.json()["record"]["provenance"]


def _bundle(**primary) -> dict:
    return {
        "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": WATER_XYZ},
                "primary_calculation": {"key": "primary", **_opt(), **primary},
            }
        ],
    }


def _counts(db_session) -> tuple[int, int]:
    return (
        db_session.scalar(select(func.count()).select_from(Calculation)),
        db_session.scalar(select(func.count()).select_from(CalculationArtifact)),
    )


class TestStoreAndRead:
    def test_the_statement_round_trips_upload_store_read(self, client, db_session):
        ref = _deposit(client, output_log_absence="not_produced")

        row = _row(db_session, ref)
        assert row.output_log_absence is OutputLogAbsence.not_produced
        assert _provenance(client, ref)["output_log_absence"] == "not_produced"
        assert CalculationRead.model_validate(row).output_log_absence is OutputLogAbsence.not_produced

    def test_an_omitted_statement_stays_null_everywhere(self, client, db_session):
        ref = _deposit(client)

        row = _row(db_session, ref)
        assert row.output_log_absence is None
        assert _provenance(client, ref)["output_log_absence"] is None
        assert CalculationRead.model_validate(row).output_log_absence is None

    def test_the_statement_is_accepted_on_a_computed_species_bundle(self, client, db_session):
        response = client.post(COMPUTED_SPECIES, json=_bundle(output_log_absence="not_produced"))
        assert response.status_code == 201, response.text[:1500]
        stored = db_session.scalars(select(Calculation)).all()
        assert [c.output_log_absence for c in stored] == [OutputLogAbsence.not_produced]

    def test_an_unknown_value_is_refused(self, client):
        response = client.post(
            CONFORMERS,
            json={
                "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
                "geometry": {"xyz_text": WATER_XYZ},
                "calculation": _opt(output_log_absence="withheld"),
            },
        )
        assert response.status_code == 422


class TestContradiction:
    def test_an_inline_output_log_beside_the_statement_is_refused_and_nothing_is_written(self, client, db_session, stored):
        before = _counts(db_session)
        response = client.post(
            COMPUTED_SPECIES,
            json=_bundle(output_log_absence="not_produced", artifacts=[_artifact("output_log", "job.log")]),
        )

        assert response.status_code == 422, response.text[:800]
        body = response.json()
        assert body["code"] == CODE
        assert body["context"]["artifact_index"] == 0
        assert _counts(db_session) == before
        assert stored == []

    def test_the_same_bundle_without_the_statement_is_accepted(self, client, db_session):
        # The control: only the statement differs from the refused request above.
        response = client.post(COMPUTED_SPECIES, json=_bundle(artifacts=[_artifact("output_log", "job.log")]))
        assert response.status_code == 201, response.text[:800]

    def test_an_output_log_attached_afterwards_is_refused_and_nothing_is_stored(self, client, db_session, stored):
        ref = _deposit(client, output_log_absence="not_produced")
        before = _counts(db_session)
        stored.clear()

        response = client.post(f"/api/v1/calculations/{ref}/artifacts", json={"artifacts": [_artifact("output_log", "job.log")]})

        assert response.status_code == 422, response.text[:800]
        body = response.json()
        assert body["code"] == CODE
        assert body["context"]["artifact_index"] == 0
        assert body["context"]["calculation_ref"] == ref
        assert _counts(db_session) == before
        assert stored == []

    def test_one_output_log_among_other_kinds_refuses_the_whole_batch(self, client, db_session, stored):
        ref = _deposit(client, output_log_absence="not_produced")
        before = _counts(db_session)
        stored.clear()

        response = client.post(
            f"/api/v1/calculations/{ref}/artifacts",
            json={"artifacts": [_artifact("input", "job.gjf"), _artifact("output_log", "job.log")]},
        )

        assert response.status_code == 422, response.text[:800]
        assert response.json()["context"]["artifact_index"] == 1
        assert _counts(db_session) == before
        assert stored == []

    def test_other_kinds_are_still_attached_to_a_calculation_that_states_it(self, client, db_session):
        ref = _deposit(client, output_log_absence="not_produced")

        response = client.post(f"/api/v1/calculations/{ref}/artifacts", json={"artifacts": [_artifact("input", "job.gjf")]})

        assert response.status_code == 201, response.text[:800]

    def test_an_output_log_is_still_attached_to_a_calculation_that_does_not_state_it(self, client, db_session):
        # The control for the refusal: the same request against a calculation with no statement.
        ref = _deposit(client)

        response = client.post(f"/api/v1/calculations/{ref}/artifacts", json={"artifacts": [_artifact("output_log", "job.log")]})

        assert response.status_code == 201, response.text[:800]


class TestAssembledComposite:
    """An assembled composite ran no program, so it cannot state that a program wrote no log."""

    def test_the_statement_on_an_assembled_composite_is_refused_and_writes_nothing(self, client, db_session, stored):
        before = _counts(db_session)
        stated = comp.assembled(comp.SCHEME_B, comp.INPUTS_B, comp.TOTAL_B, output_log_absence="not_produced")
        payload = comp.bundle([*comp.sps_b(), stated])

        response = client.post(COMPUTED_SPECIES, json=payload)

        assert response.status_code == 422, response.text[:800]
        body = response.json()
        assert body["code"] == CODE
        assert body["context"]["field"] == "output_log_absence"
        assert body["context"]["composite_assembly"] == "assembled"
        assert _counts(db_session) == before
        assert stored == []

    def test_the_same_assembled_composite_without_the_statement_is_accepted(self, client, db_session):
        # The control: only the statement differs from the refused request above.
        response = client.post(COMPUTED_SPECIES, json=comp.bundle_b())
        assert response.status_code == 201, response.text[:800]

    def test_the_statement_on_the_program_run_inputs_of_an_assembled_composite_is_accepted(self, client, db_session):
        payload = copy.deepcopy(comp.bundle_b())
        for conformer in payload["conformers"]:
            for calc in conformer["additional_calculations"]:
                if calc["type"] == "sp":
                    calc["output_log_absence"] = "not_produced"

        response = client.post(COMPUTED_SPECIES, json=payload)

        assert response.status_code == 201, response.text[:800]


def _trust(client, ref: str) -> dict:
    response = client.get(f"/api/v1/scientific/calculations/{ref}?include=trust")
    assert response.status_code == 200, response.text[:800]
    trust = response.json()["record"]["trust"]
    evidence = trust["evidence"]
    return {
        "review_status": trust["review_status"],
        "trust_status": trust["trust_status"],
        "label": evidence["label"],
        "rubric": evidence["rubric"],
        "rubric_version": evidence["rubric_version"],
        "checks": evidence["checks"],
        "completeness": evidence["evidence_completeness"],
    }


class TestNothingTrustRelatedMoves:
    def test_two_calculations_that_differ_only_in_the_statement_get_the_same_trust(self, client, db_session):
        stated = _deposit(client, output_log_absence="not_produced")
        silent = _deposit(client)
        assert _row(db_session, stated).id != _row(db_session, silent).id

        assert _trust(client, stated) == _trust(client, silent)

    def test_they_get_the_same_reproducibility_grade_and_checks(self, client, db_session):
        stated = _row(db_session, _deposit(client, output_log_absence="not_produced"))
        silent = _row(db_session, _deposit(client))

        def evaluate(calc: Calculation):
            result = evaluate_reproducibility(db_session, record_type="calculation", record_id=calc.id)
            # The evidence of each check names the row it read, so compare what was judged, not the rows.
            return result.grade, sorted(c["name"] for c in result.passed), sorted(c["name"] for c in result.missing)

        assert evaluate(stated) == evaluate(silent)

    def test_a_record_resting_on_a_calculation_that_states_it_keeps_its_evidence_basis(self, db_session):
        species = make_species(db_session, inchi_key=next_inchi_key("OLAB"))
        entry = make_species_entry(db_session, species)
        lot = make_lot(db_session)

        def statmech_on(absence):
            calc = make_calculation(
                db_session, type=CalculationType.opt, species_entry_id=entry.id, lot_id=lot.id, energy=True
            )
            calc.output_log_absence = absence
            db_session.flush()
            statmech = make_statmech(db_session, species_entry=entry)
            attach_statmech_source_calculation(
                db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.freq
            )
            return statmech

        stated = statmech_on(OutputLogAbsence.not_produced)
        silent = statmech_on(None)

        basis = derive_basis(db_session, SubmissionRecordType.statmech, [stated.id, silent.id])
        # No output log is on file for either, so neither reaches the approvable basis, and the statement moves nothing.
        assert basis[stated.id] is basis[silent.id]
        assert basis[stated.id] is not EvidenceBasis.calculations_with_outputs

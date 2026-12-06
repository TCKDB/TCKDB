"""Named gaps: what a record's stored columns leave unstated, derived with its evidence basis.

Every expectation is a literal. A gap is read from the record's own columns and child rows, never from a
deposit warning.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.common import (
    EnthalpyReferenceKind,
    EvidenceBasis,
    EvidenceGap,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
    ThermoTargetKind,
)
from app.db.models.thermo import Thermo
from app.schemas.reads.evidence_gaps import EVIDENCE_GAPS, evidence_gap_reads
from app.services.deposit_warnings import store_deposit_warnings
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, derive_basis, derive_evidence
from app.services.record_review import RecordRef, ensure_record_review, get_record_review
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    attach_thermo_nasa9,
    attach_thermo_points,
    attach_thermo_wilhoit,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
)

TARGET = EvidenceGap.thermo_target_not_stated
REFERENCE = EvidenceGap.thermo_enthalpy_reference_not_stated
T = SubmissionRecordType


def _entry(session):
    return make_species_entry(session, make_species(session))


def _thermo(session, *, target=ThermoTargetKind.equilibrium_ensemble, reference=None, h298=None) -> Thermo:
    """A thermo with no scalar enthalpy unless asked; ``reference`` is the declaration, ``target`` the target."""
    row = Thermo(
        species_entry_id=_entry(session).id,
        scientific_origin=ScientificOriginKind.computed,
        thermodynamic_target_kind=target,
        enthalpy_reference_kind=reference,
        h298_kj_mol=h298,
        s298_j_mol_k=250.0,
    )
    session.add(row)
    session.flush()
    return row


def _gaps(session, thermo) -> tuple[EvidenceGap, ...]:
    return derive_evidence(session, T.thermo, [thermo.id])[thermo.id].gaps


def test_thermo_without_a_target_has_the_target_gap(db_session) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session), thermodynamic_target_kind=None)
    assert _gaps(db_session, thermo) == (TARGET,)
    thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
    db_session.flush()
    assert _gaps(db_session, thermo) == ()


def test_a_stated_equilibrium_target_is_no_gap(db_session) -> None:
    assert _gaps(db_session, _thermo(db_session, target=ThermoTargetKind.equilibrium_ensemble)) == ()


def _nasa(session, thermo):
    attach_thermo_nasa(session, thermo=thermo)


def _nasa9(session, thermo):
    attach_thermo_nasa9(session, thermo=thermo)


def _wilhoit(session, thermo):
    attach_thermo_wilhoit(session, thermo=thermo)


def _point_h(session, thermo):
    attach_thermo_points(session, thermo=thermo, temperatures_k=[300.0], h_kj_mol=[-5.0])


def _point_g(session, thermo):
    attach_thermo_points(session, thermo=thermo, temperatures_k=[300.0], g_kj_mol=[-5.0])


@pytest.mark.parametrize("content", [_nasa, _nasa9, _wilhoit, _point_h, _point_g], ids=lambda f: f.__name__[1:])
def test_enthalpy_content_without_a_reference_has_the_reference_gap(db_session, content) -> None:
    thermo = _thermo(db_session)
    assert _gaps(db_session, thermo) == ()
    content(db_session, thermo)
    assert _gaps(db_session, thermo) == (REFERENCE,)
    thermo.enthalpy_reference_kind = EnthalpyReferenceKind.formation_298k
    db_session.flush()
    assert _gaps(db_session, thermo) == ()


def test_a_scalar_enthalpy_without_a_reference_has_the_reference_gap(db_session) -> None:
    # The guard trigger refuses this on a write; a row from before it can still be read.
    db_session.execute(text("ALTER TABLE thermo DISABLE TRIGGER trg_guard_thermo_enthalpy_reference"))
    thermo = _thermo(db_session, h298=-12.0)
    assert _gaps(db_session, thermo) == (REFERENCE,)


def test_both_gaps_are_named_in_the_order_of_the_enum(db_session) -> None:
    thermo = _thermo(db_session, target=None)
    _point_h(db_session, thermo)
    assert _gaps(db_session, thermo) == (TARGET, REFERENCE)
    assert list(EvidenceGap) == [TARGET, REFERENCE]


def test_an_entropy_and_heat_capacity_only_thermo_has_no_reference_gap(db_session) -> None:
    thermo = _thermo(db_session)
    attach_thermo_points(db_session, thermo=thermo, temperatures_k=[300.0], cp_j_mol_k=[30.0], s_j_mol_k=[200.0])
    assert _gaps(db_session, thermo) == ()


def test_other_product_types_have_no_gaps(db_session) -> None:
    statmech = make_statmech(db_session, species_entry=_entry(db_session))
    result = derive_evidence(db_session, T.statmech, [statmech.id])
    assert result[statmech.id].gaps == ()
    assert result[statmech.id].basis is derive_basis(db_session, T.statmech, [statmech.id])[statmech.id]


def test_derive_evidence_answers_the_ids_derive_basis_does(db_session) -> None:
    thermo = _thermo(db_session)
    assert derive_evidence(db_session, T.thermo, [thermo.id, thermo.id + 1000])[thermo.id].basis is EvidenceBasis.none
    assert set(derive_evidence(db_session, T.thermo, [thermo.id, thermo.id + 1000])) == {thermo.id}
    assert derive_evidence(db_session, T.thermo, []) == {}
    with pytest.raises(ValueError):
        derive_evidence(db_session, T.species_entry, [1])


def test_every_gap_code_has_a_registry_entry() -> None:
    assert set(EVIDENCE_GAPS) == set(EvidenceGap)
    for gap in EvidenceGap:
        spec = EVIDENCE_GAPS[gap]
        assert spec.field and spec.message and spec.message.endswith(".")
    reads = evidence_gap_reads([REFERENCE.value, TARGET.value])
    assert [(read.code, read.field) for read in reads] == [
        (REFERENCE, "enthalpy_reference_kind"),
        (TARGET, "thermodynamic_target"),
    ]


def test_gaps_are_read_from_the_record_not_from_its_warnings(db_session) -> None:
    clean = make_thermo_scalar(
        db_session, species_entry=_entry(db_session), thermodynamic_target_kind=ThermoTargetKind.equilibrium_ensemble
    )
    gapped = _thermo(db_session, target=None)
    # A warning about the very field a gap names, on the record without the gap.
    store_deposit_warnings(
        db_session,
        None,
        [UploadWarning(field="thermodynamic_target", code="thermo_target_required", message="A target is required.")],
        targets=[RecordRef(T.thermo, clean.id)],
        mark_checked=False,
    )
    assert _gaps(db_session, clean) == ()
    # The record with the gap has no warning at all.
    assert _gaps(db_session, gapped) == (TARGET,)


def test_the_stamp_writes_the_gaps_beside_the_basis(db_session) -> None:
    gapped = _thermo(db_session, target=None)
    clean = make_thermo_scalar(
        db_session, species_entry=_entry(db_session), thermodynamic_target_kind=ThermoTargetKind.equilibrium_ensemble
    )
    statmech = make_statmech(db_session, species_entry=_entry(db_session))
    for record_type, record in ((T.thermo, gapped), (T.thermo, clean), (T.statmech, statmech)):
        ensure_record_review(db_session, record_type=record_type, record_id=record.id)

    stored = {
        record.id: get_record_review(db_session, record_type=record_type, record_id=record.id).evidence_gaps
        for record_type, record in ((T.thermo, gapped), (T.thermo, clean), (T.statmech, statmech))
    }

    assert stored == {gapped.id: ["thermo_target_not_stated"], clean.id: [], statmech.id: []}


def test_a_row_of_another_record_type_carries_no_gap_list(db_session) -> None:
    entry = _entry(db_session)
    review = ensure_record_review(db_session, record_type=T.species_entry, record_id=entry.id)
    assert review.evidence_gaps is None
    assert T.species_entry not in PRODUCT_RECORD_TYPES


def test_the_database_requires_a_gap_list_on_a_product_row_and_none_on_another(db_session) -> None:
    from sqlalchemy.exc import IntegrityError

    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    review = ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    other = ensure_record_review(db_session, record_type=T.species_entry, record_id=_entry(db_session).id)
    for row_id, value in ((review.id, "NULL"), (other.id, "'{}'"), (review.id, "ARRAY['made_up']")):
        savepoint = db_session.begin_nested()
        with pytest.raises(IntegrityError):
            db_session.execute(text(f"UPDATE record_review SET evidence_gaps = {value} WHERE id = :i"), {"i": row_id})
        savepoint.rollback()
    assert review.status is RecordReviewStatus.not_reviewed

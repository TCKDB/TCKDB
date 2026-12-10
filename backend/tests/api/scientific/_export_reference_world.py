"""A mechanism whose every subject holds scientific and reference-tier records, for the export tests.

``build_world(session)`` makes two reactions:

* ``r1`` (``a`` => ``b``): each species has one scientific thermo and one reference-tier thermo (a NASA fit either
  way, so the mechanism formats could write both); both also have transport, one scientific and, on ``a``, one
  reference-tier. The reaction has one scientific and one reference-tier kinetics record, both forward.
* ``r2`` (``c`` => ``d``): reference-tier records only.

The stored basis of every record is checked before the world is returned, so a world that did not make a record the
tier it claims fails here and not as a vacuous pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select

from app.db.models.common import CalculationType, KineticsDirection, SubmissionRecordType, ThermoTargetKind
from app.db.models.common import RecordReviewStatus as S
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import SCIENTIFIC_RECORD_BASES
from tests.services._orca_world import release_of
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    attach_thermo_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_literature,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)

EXPORT = "/api/v1/scientific/export"


@dataclass
class ExportWorld:
    a: object
    b: object
    c: object
    d: object
    r1: object
    r2: object
    #: Public refs by role, e.g. ``refs["thermo_a_ref"]``.
    refs: dict[str, str] = field(default_factory=dict)
    scientific: set[str] = field(default_factory=set)
    reference: set[str] = field(default_factory=set)
    literature_ref: str = ""
    literature_doi: str = ""

    def r1_seed(self) -> dict:
        return {"reaction_refs": [self.r1.public_ref]}

    def r2_seed(self) -> dict:
        return {"reaction_refs": [self.r2.public_ref]}


def basis_of(session, record_type: SubmissionRecordType, record_id: int):
    return session.scalar(
        select(RecordReview.evidence_basis).where(
            RecordReview.record_type == record_type, RecordReview.record_id == record_id
        )
    )


def _thermo(session, entry, *, backed: bool, literature=None, orca: bool = False):
    thermo = make_thermo_scalar(session, species_entry=entry, backed=backed)
    thermo.phase = "gas"
    thermo.reference_pressure_bar = 1.01325
    thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
    if literature is not None:
        thermo.literature_id = literature.id
    attach_thermo_nasa(session, thermo=thermo)
    if orca:
        calc = make_calculation(
            session, type=CalculationType.sp, species_entry_id=entry.id, software_release_id=release_of(session, "ORCA").id
        )
        attach_thermo_source_calculation(session, thermo=thermo, calculation=calc)
    if backed:
        set_review(session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=S.approved)
    return thermo


def _transport(session, entry, *, backed: bool, literature=None):
    row = make_transport(session, species_entry=entry, backed=backed, literature_id=literature.id if literature else None)
    if backed:
        set_review(session, record_type=SubmissionRecordType.transport, record_id=row.id, status=S.approved)
    return row


def _kinetics(session, entry, *, backed: bool, literature=None):
    row = make_kinetics(session, reaction_entry=entry, backed=backed, direction=KineticsDirection.forward)
    if literature is not None:
        row.literature_id = literature.id
        session.flush()
    if backed:
        set_review(session, record_type=SubmissionRecordType.kinetics, record_id=row.id, status=S.approved)
    return row


def build_world(session, *, orca_on_reference: bool = False) -> ExportWorld:
    literature = make_literature(session)

    def species(smiles):
        sp = make_species(session, smiles=smiles, inchi_key=next_inchi_key("RT"))
        return make_species_entry(session, sp)

    a, b, c, d = species("C"), species("CO"), species("N"), species("O")
    scientific: list[tuple[SubmissionRecordType, object]] = []
    reference: list[tuple[SubmissionRecordType, object]] = []
    refs: dict[str, str] = {}

    def keep(role: str, record_type, row, *, is_reference: bool):
        (reference if is_reference else scientific).append((record_type, row))
        refs[role] = row.public_ref

    T, K, X = SubmissionRecordType.thermo, SubmissionRecordType.kinetics, SubmissionRecordType.transport
    keep("thermo_a", T, _thermo(session, a, backed=True), is_reference=False)
    keep("thermo_b", T, _thermo(session, b, backed=True), is_reference=False)
    keep("thermo_a_ref", T, _thermo(session, a, backed=False, literature=literature, orca=orca_on_reference), is_reference=True)
    keep("thermo_b_ref", T, _thermo(session, b, backed=False), is_reference=True)
    keep("transport_a", X, _transport(session, a, backed=True), is_reference=False)
    keep("transport_b", X, _transport(session, b, backed=True), is_reference=False)
    keep("transport_a_ref", X, _transport(session, a, backed=False, literature=literature), is_reference=True)
    keep("thermo_c_ref", T, _thermo(session, c, backed=False), is_reference=True)
    keep("thermo_d_ref", T, _thermo(session, d, backed=False), is_reference=True)
    keep("transport_c_ref", X, _transport(session, c, backed=False), is_reference=True)

    r1 = make_reaction_entry(
        session,
        reaction=make_chem_reaction(session, reactants=[a.species], products=[b.species]),
        reactant_entries=[a],
        product_entries=[b],
    )
    r2 = make_reaction_entry(
        session,
        reaction=make_chem_reaction(session, reactants=[c.species], products=[d.species]),
        reactant_entries=[c],
        product_entries=[d],
    )
    keep("kinetics", K, _kinetics(session, r1, backed=True), is_reference=False)
    keep("kinetics_ref", K, _kinetics(session, r1, backed=False, literature=literature), is_reference=True)
    keep("kinetics_r2_ref", K, _kinetics(session, r2, backed=False), is_reference=True)

    for record_type, row in scientific:
        assert basis_of(session, record_type, row.id) in SCIENTIFIC_RECORD_BASES, (record_type, row.public_ref)
    for record_type, row in reference:
        assert basis_of(session, record_type, row.id) not in SCIENTIFIC_RECORD_BASES, (record_type, row.public_ref)

    return ExportWorld(
        a=a, b=b, c=c, d=d, r1=r1, r2=r2, refs=refs,
        scientific={row.public_ref for _, row in scientific},
        reference={row.public_ref for _, row in reference},
        literature_ref=literature.public_ref,
        literature_doi=literature.doi,
    )

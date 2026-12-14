"""Service-layer tests for the bulk-export selection/closure core and the
CHEMKIN serializer."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.db.models.common import (
    ArrheniusAUnits,
    CalculationGeometryRole,
    CalculationType,
    KineticsDegeneracyConvention,
    KineticsDirection,
    KineticsModelKind,
    KineticsUncertaintyKind,
    PressureContext,
    ProfileRecommendation,
    ReadProfile,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoModelKind,
    TunnelingModel,
)
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import SCIENTIFIC_RECORD_BASES
from app.services.scientific_read.chemkin_serialize import (
    ChemkinOptions,
    serialize_chemkin,
)
from app.services.scientific_read.export import (
    SeedSelection,
    _transport_linearity_witness,
    build_export_record_set,
    iter_export_ndjson,
)
from app.services.scientific_read.profile import EXPLORATORY, ResolvedReadProfile
from tests.services.scientific_read._factories import (
    attach_input_geometry,
    attach_kinetics_arrhenius_entry,
    attach_kinetics_chebyshev,
    attach_kinetics_falloff,
    attach_kinetics_plog_entry,
    attach_kinetics_third_body_efficiency,
    attach_output_geometry,
    attach_statmech_source_calculation,
    attach_thermo_nasa,
    attach_thermo_nasa9,
    attach_thermo_points,
    attach_thermo_wilhoit,
    attach_transport_source_calculation,
    make_additive_component,
    make_calculation,
    make_chem_reaction,
    make_geometry,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)


def _approve(session, record_type, record_id):
    set_review(
        session,
        record_type=record_type,
        record_id=record_id,
        status=RecordReviewStatus.approved,
    )


def _species_with_nasa(session, *, smiles=None):
    sp = make_species(session, smiles=smiles, inchi_key=next_inchi_key("EX"))
    entry = make_species_entry(session, sp)
    thermo = make_thermo_scalar(session, species_entry=entry)
    thermo.phase = "gas"
    thermo.reference_pressure_bar = 1.01325
    attach_thermo_nasa(session, thermo=thermo)
    _approve(session, SubmissionRecordType.thermo, thermo.id)
    return sp, entry, thermo


def _build_one_reaction(session, *, direction=None, with_kinetics=True):
    """A + B <=> C, all species with approved NASA thermo, approved kinetics (none when ``with_kinetics`` is false)."""
    _, e_a, _ = _species_with_nasa(session, smiles="C")
    _, e_b, _ = _species_with_nasa(session, smiles="O")
    _, e_c, _ = _species_with_nasa(session, smiles="CO")
    chem = make_chem_reaction(
        session,
        reactants=[e_a.species, e_b.species],
        products=[e_c.species],
    )
    entry = make_reaction_entry(
        session,
        reaction=chem,
        reactant_entries=[e_a, e_b],
        product_entries=[e_c],
    )
    if not with_kinetics:
        return entry, (e_a, e_b, e_c), None
    kin = make_kinetics(session, reaction_entry=entry, direction=direction)
    _approve(session, SubmissionRecordType.kinetics, kin.id)
    return entry, (e_a, e_b, e_c), kin


# ---------------------------------------------------------------------------
# Closure
# ---------------------------------------------------------------------------


def test_closure_pulls_all_participant_species(db_session):
    entry, (e_a, e_b, e_c), kin = _build_one_reaction(db_session)

    rs = build_export_record_set(
        db_session,
        seed=SeedSelection(reaction_refs=[entry.public_ref]),
    )

    got = {sr.species_entry.id for sr in rs.species_records}
    assert got == {e_a.id, e_b.id, e_c.id}
    # Every closure species carries its selected thermo.
    assert all(sr.thermos for sr in rs.species_records)
    # The reaction is present with its selected kinetics and directional refs.
    assert len(rs.reaction_records) == 1
    rr = rs.reaction_records[0]
    assert rr.reactant_refs == [e_a.public_ref, e_b.public_ref]
    assert rr.product_refs == [e_c.public_ref]
    assert [k.kinetics.id for k in rr.kinetics] == [kin.id]
    assert rs.gaps == []


def test_seed_by_chem_reaction_ref_expands_to_entries(db_session):
    entry, species, _ = _build_one_reaction(db_session)
    chem_ref = entry.reaction.public_ref

    rs = build_export_record_set(
        db_session, seed=SeedSelection(reaction_refs=[chem_ref])
    )
    assert {r.reaction_entry.id for r in rs.reaction_records} == {entry.id}


def test_empty_seed_raises(db_session):
    with pytest.raises(ValueError, match="export_seed_empty"):
        build_export_record_set(db_session, seed=SeedSelection())


def test_unresolvable_ref_raises(db_session):
    with pytest.raises(ValueError, match="export_seed_unresolved"):
        build_export_record_set(
            db_session, seed=SeedSelection(reaction_refs=["nope_missing"])
        )


# ---------------------------------------------------------------------------
# Selection (policy + trust filter)
# ---------------------------------------------------------------------------


def test_selection_lists_the_approved_thermo_first(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("SE"))
    entry = make_species_entry(db_session, sp)

    approved = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_nasa(db_session, thermo=approved)
    _approve(db_session, SubmissionRecordType.thermo, approved.id)

    other = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_nasa(db_session, thermo=other)
    # `other` stays not_reviewed.

    # min_review_status=None (default posture) keeps both candidates, in display order: approved first.
    rs = build_export_record_set(
        db_session,
        seed=SeedSelection(species_refs=[entry.public_ref]),
        min_review_status=None,
    )
    (sr,) = rs.species_records
    # Nothing is picked: both records are exported, the approved one first.
    assert [t.thermo.id for t in sr.thermos] == [approved.id, other.id]
    # The order is visible in the emitted record.
    ndjson = sr.to_ndjson()
    assert ndjson["thermos"][0]["thermo_ref"] == approved.public_ref
    assert ndjson["thermos"][0]["review_status"] == "approved"


def test_trust_filter_drops_below_threshold_and_reports_gap(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("TF"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_nasa(db_session, thermo=thermo)
    # not reviewed → below default approved threshold.

    rs = build_export_record_set(
        db_session, seed=SeedSelection(species_refs=[entry.public_ref])
    )
    (sr,) = rs.species_records
    assert sr.thermos == []
    thermo_gaps = [g for g in rs.gaps if g.kind == "thermo"]
    assert len(thermo_gaps) == 1
    assert thermo_gaps[0].ref == entry.public_ref


def test_every_qualifying_record_is_exported(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("CA"))
    entry = make_species_entry(db_session, sp)
    for _ in range(2):
        t = make_thermo_scalar(db_session, species_entry=entry)
        attach_thermo_nasa(db_session, thermo=t)
        _approve(db_session, SubmissionRecordType.thermo, t.id)

    rs = build_export_record_set(
        db_session,
        seed=SeedSelection(species_refs=[entry.public_ref]),
    )
    (sr,) = rs.species_records
    assert len(sr.thermos) == 2


# ---------------------------------------------------------------------------
# NDJSON structure / streaming
# ---------------------------------------------------------------------------


def test_ndjson_stream_structure(db_session):
    entry, species, _ = _build_one_reaction(db_session)

    lines = list(
        iter_export_ndjson(
            db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])
        )
    )
    # Each yielded chunk is exactly one newline-terminated JSON object.
    parsed = [json.loads(line) for line in lines]
    assert all(line.endswith("\n") for line in lines)

    assert parsed[0]["record_type"] == "manifest"
    assert parsed[0]["format"] == {"name": "tckdb.export", "version": 6}
    assert parsed[0]["contract"]["kind"] == "selected_scientific_projection"
    assert parsed[0]["contract"]["lossless"] is False
    assert parsed[0]["contract"]["reingestible"] is False
    assert "raw_artifact_bytes" in parsed[0]["contract"]["omits"]
    assert parsed[-1]["record_type"] == "export_summary"

    kinds = [p["record_type"] for p in parsed]
    assert kinds.count("species") == 3
    assert kinds.count("reaction") == 1
    # Summary reports zero gaps for a fully-populated mechanism.
    assert parsed[-1]["counts"]["gaps"] == 0


def test_ndjson_seed_resolved_eagerly_but_records_streamed(db_session):
    # The seed is resolved eagerly (so an invalid seed 422s before the
    # stream starts), but per-record JSON is produced lazily from the
    # returned iterator — the streaming contract.
    import collections.abc

    with pytest.raises(ValueError, match="export_seed_unresolved"):
        iter_export_ndjson(
            db_session, seed=SeedSelection(species_refs=["whatever"])
        )

    entry, _species, _ = _build_one_reaction(db_session)
    it = iter_export_ndjson(
        db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])
    )
    assert isinstance(it, collections.abc.Iterator)
    first = json.loads(next(it))
    assert first["record_type"] == "manifest"


# ---------------------------------------------------------------------------
# Thermo representation kinds in the NDJSON export (regression: the loader
# must not be blind to NASA-9 / Wilhoit fits, dropping them as "scalar").
# ---------------------------------------------------------------------------


def _select_thermo(session, entry):
    rs = build_export_record_set(
        session, seed=SeedSelection(species_refs=[entry.public_ref])
    )
    (sr,) = rs.species_records
    assert len(sr.thermos) == 1
    return sr.thermos[0]


def test_nasa9_only_thermo_exports_nasa9_block_not_scalar(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("N9"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    thermo.model_kind = ThermoModelKind.nasa9
    intervals = attach_thermo_nasa9(db_session, thermo=thermo)
    db_session.flush()
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "nasa9"

    d = sel.to_dict()
    assert d["model_kind"] == "nasa9"
    # The fit is present, not dropped.
    assert d["nasa9"] is not None
    assert len(d["nasa9"]) == len(intervals) == 2
    assert [blk["interval_index"] for blk in d["nasa9"]] == [1, 2]
    first = d["nasa9"][0]
    assert first["t_min_k"] == 200.0
    assert first["t_max_k"] == 1000.0
    assert first["a1"] == 1.0 and first["a9"] == 9.0
    # Other representation blocks stay absent.
    assert d["nasa"] is None
    assert d["wilhoit"] is None
    assert d["points"] is None


def test_wilhoit_only_thermo_exports_wilhoit_block_not_scalar(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("WH"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    thermo.model_kind = ThermoModelKind.wilhoit
    attach_thermo_wilhoit(db_session, thermo=thermo)
    db_session.flush()
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "wilhoit"

    d = sel.to_dict()
    assert d["model_kind"] == "wilhoit"
    assert d["wilhoit"] is not None
    assert d["wilhoit"]["cp0_j_mol_k"] == 33.0
    assert d["wilhoit"]["cp_inf_j_mol_k"] == 120.0
    assert d["wilhoit"]["b_k"] == 500.0
    assert d["wilhoit"]["a0"] == 1.0
    assert d["wilhoit"]["a3"] == 0.125
    assert d["wilhoit"]["h0_kj_mol"] == -45.0
    assert d["wilhoit"]["s0_j_mol_k"] == 210.0
    assert d["nasa"] is None
    assert d["nasa9"] is None
    assert d["points"] is None


def test_nasa9_only_derived_when_model_kind_null(db_session):
    # Legacy row with NULL model_kind but NASA-9 children still classifies as
    # nasa9 via fit-precedence, not scalar.
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("N9L"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    assert thermo.model_kind is None
    attach_thermo_nasa9(db_session, thermo=thermo)
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "nasa9"
    assert sel.to_dict()["nasa9"] is not None


def test_nasa7_record_still_exports_nasa_block(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("N7"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_nasa(db_session, thermo=thermo)
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "nasa"
    d = sel.to_dict()
    assert d["nasa"] is not None
    assert d["nasa"]["t_low"] == 200.0
    assert d["nasa9"] is None
    assert d["wilhoit"] is None
    assert d["points"] is None


def test_points_only_record_still_exports_points_block(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("PO"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_points(db_session, thermo=thermo, temperatures_k=[300.0, 1000.0])
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "points"
    d = sel.to_dict()
    assert d["points"] is not None and len(d["points"]) == 2
    assert d["nasa"] is None
    assert d["nasa9"] is None
    assert d["wilhoit"] is None


def test_scalar_only_record_still_exports_scalar(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("SC"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    sel = _select_thermo(db_session, entry)
    assert sel.model_kind == "scalar"
    d = sel.to_dict()
    assert d["nasa"] is None
    assert d["nasa9"] is None
    assert d["wilhoit"] is None
    assert d["points"] is None


# ---------------------------------------------------------------------------
# CHEMKIN serialization + gaps
# ---------------------------------------------------------------------------


def test_chemkin_serialize_produces_files(db_session):
    entry, (e_a, e_b, e_c), kin = _build_one_reaction(db_session)
    # tran.dat is written with a line for every species.
    for species_entry in (e_a, e_b, e_c):
        tr = make_transport(db_session, species_entry=species_entry)
        _approve(db_session, SubmissionRecordType.transport, tr.id)

    rs = build_export_record_set(
        db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])
    )
    result = serialize_chemkin(rs, options=ChemkinOptions())

    assert set(result.files) == {"chem.inp", "therm.dat", "tran.dat"}
    chem = result.files["chem.inp"]
    assert "ELEMENTS" in chem and "SPECIES" in chem and "REACTIONS" in chem
    assert "CAL/MOLE MOLES" in chem
    # NASA cards: the 1/2/3/4 continuation markers in column 80.
    therm = result.files["therm.dat"]
    assert therm.rstrip().endswith("END")
    assert any(line.endswith("1") for line in therm.splitlines())
    assert any(line.endswith("4") for line in therm.splitlines())
    # Traceability comments carry SMILES + public ref.
    assert "SMILES=" in chem and "ref=" in chem
    # No NASA gaps for a fully-fitted mechanism.
    assert not [g for g in result.gaps if g.kind == "thermo_nasa"]


def test_points_only_thermo_is_a_chemkin_gap_not_a_broken_block(db_session):
    sp = make_species(db_session, smiles="C", inchi_key=next_inchi_key("PT"))
    entry = make_species_entry(db_session, sp)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    attach_thermo_points(db_session, thermo=thermo, temperatures_k=[300.0, 1000.0])
    _approve(db_session, SubmissionRecordType.thermo, thermo.id)

    rs = build_export_record_set(
        db_session, seed=SeedSelection(species_refs=[entry.public_ref])
    )
    # The record IS selected (points thermo is a qualifying value)...
    (sr,) = rs.species_records
    assert sr.thermos and sr.thermos[0].model_kind == "points"

    result = serialize_chemkin(rs, options=ChemkinOptions())
    # ...but CHEMKIN needs NASA-7, so it is reported as a gap, and no broken
    # thermo card is emitted for it.
    nasa_gaps = [g for g in result.gaps if g.kind == "thermo_nasa"]
    assert [g.ref for g in nasa_gaps] == [entry.public_ref]


def test_chemkin_falloff_emits_low_and_troe(db_session):
    from app.db.models.kinetics import KineticsFalloff

    _, e_a, _ = _species_with_nasa(db_session, smiles="C")
    _, e_c, _ = _species_with_nasa(db_session, smiles="CO")
    chem = make_chem_reaction(
        db_session, reactants=[e_a.species], products=[e_c.species]
    )
    entry = make_reaction_entry(
        db_session, reaction=chem, reactant_entries=[e_a], product_entries=[e_c]
    )
    kin = make_kinetics(
        db_session,
        reaction_entry=entry,
        model_kind=KineticsModelKind.troe,
        a=1.0e13,
        a_units=ArrheniusAUnits.cm3_mol_s,
        direction=KineticsDirection.forward,
    )
    db_session.add(
        KineticsFalloff(
            kinetics_id=kin.id,
            low_a=1.0e18,
            low_a_units=ArrheniusAUnits.cm6_mol2_s,
            low_n=-1.0,
            low_ea_kj_mol=0.0,
            troe_alpha=0.5,
            troe_t3=100.0,
            troe_t1=1000.0,
        )
    )
    db_session.flush()
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    rs = build_export_record_set(
        db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])
    )
    chem_inp = serialize_chemkin(rs).files["chem.inp"]
    assert "(+M)" in chem_inp
    assert "LOW /" in chem_inp
    assert "TROE /" in chem_inp


# ---------------------------------------------------------------------------
# NDJSON export: pressure-dependent / third-body kinetics forms.
#
# Regression: SelectedKinetics.to_dict must emit more than scalar
# modified-Arrhenius fields, silently dropping every non-Arrhenius form
# (multi_arrhenius / plog / chebyshev / falloff / third-body). These assert
# the export dict mirrors the reaction-kinetics read surface.
# ---------------------------------------------------------------------------


def _reaction_with_kinetics(session, *, approve=True, **kin_kwargs):
    """A -> C reaction with one optionally approved kinetics record."""
    sp_a = make_species(session, inchi_key=next_inchi_key("KRA"))
    e_a = make_species_entry(session, sp_a)
    sp_c = make_species(session, inchi_key=next_inchi_key("KRC"))
    e_c = make_species_entry(session, sp_c)
    chem = make_chem_reaction(session, reactants=[sp_a], products=[sp_c])
    entry = make_reaction_entry(
        session, reaction=chem, reactant_entries=[e_a], product_entries=[e_c]
    )
    kin = make_kinetics(session, reaction_entry=entry, **kin_kwargs)
    if approve:
        _approve(session, SubmissionRecordType.kinetics, kin.id)
    return entry, kin


def _export_kinetics_dict(session, entry):
    rs = build_export_record_set(
        session, seed=SeedSelection(reaction_refs=[entry.public_ref])
    )
    (rr,) = rs.reaction_records
    assert len(rr.kinetics) == 1
    return rr.kinetics[0].to_dict()


def test_scalar_arrhenius_export_keeps_legacy_keys(db_session):
    # Regression guard: a plain modified-Arrhenius record still emits the
    # original scalar keys unchanged, with the new child blocks all null.
    entry, kin = _reaction_with_kinetics(db_session)
    d = _export_kinetics_dict(db_session, entry)

    assert d["kinetics_ref"] == kin.public_ref
    assert d["model_kind"] == "modified_arrhenius"
    assert d["a"] == kin.a
    assert d["a_units"] == ArrheniusAUnits.cm3_molecule_s.value
    assert d["n"] == kin.n
    assert d["ea_kj_mol"] == kin.ea_kj_mol
    assert d["tmin_k"] == kin.tmin_k
    assert d["tmax_k"] == kin.tmax_k
    assert d["degeneracy"] == kin.degeneracy
    # New scalars default cleanly.
    assert d["direction"] is None
    assert d["is_third_body"] is False
    assert d["pressure_context"] is None
    assert d["tunneling_model"] is None
    # No child forms present.
    assert d["multi_arrhenius"] is None
    assert d["plog_entries"] is None
    assert d["chebyshev"] is None
    assert d["falloff"] is None
    assert d["third_body_efficiencies"] is None


def test_ndjson_projection_preserves_degeneracy_convention(db_session):
    entry, kinetics = _reaction_with_kinetics(
        db_session, degeneracy=2.0, approve=False
    )
    kinetics.degeneracy_convention = KineticsDegeneracyConvention.already_applied
    db_session.flush()
    _approve(db_session, SubmissionRecordType.kinetics, kinetics.id)

    payload = _export_kinetics_dict(db_session, entry)

    assert payload["degeneracy"] == 2.0
    assert payload["degeneracy_convention"] == "already_applied"


def test_multi_arrhenius_export_emits_terms_and_null_scalars(db_session):
    entry, kin = _reaction_with_kinetics(
        db_session,
        approve=False,
        model_kind=KineticsModelKind.multi_arrhenius,
        a=None,
        a_units=None,
        n=None,
        ea_kj_mol=None,
    )
    # Insert terms out of order to prove ORM entry_index ordering is honored.
    attach_kinetics_arrhenius_entry(
        db_session, kinetics=kin, entry_index=2, a=2.0e13, n=0.5, ea_kj_mol=42.0
    )
    attach_kinetics_arrhenius_entry(
        db_session, kinetics=kin, entry_index=1, a=1.0e12, n=0.0, ea_kj_mol=10.0
    )
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    d = _export_kinetics_dict(db_session, entry)
    assert d["model_kind"] == "multi_arrhenius"
    # Scalar Arrhenius columns are null for a sum-of-Arrhenius record.
    assert d["a"] is None and d["n"] is None and d["ea_kj_mol"] is None
    terms = d["multi_arrhenius"]
    assert [t["entry_index"] for t in terms] == [1, 2]
    assert terms[0]["A"] == 1.0e12
    assert terms[0]["A_units"] == ArrheniusAUnits.cm3_molecule_s.value
    assert terms[0]["Ea_kj_mol"] == 10.0
    assert terms[1]["A"] == 2.0e13
    assert terms[1]["n"] == 0.5
    # Other child forms stay absent.
    assert d["plog_entries"] is None
    assert d["chebyshev"] is None
    assert d["falloff"] is None


def test_plog_export_emits_ordered_pressure_entries(db_session):
    entry, kin = _reaction_with_kinetics(
        db_session, approve=False, model_kind=KineticsModelKind.plog
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=kin, entry_index=2, pressure_bar=10.0, a=2.0e13,
        a_units=ArrheniusAUnits.cm3_mol_s, n=0.0, ea_kj_mol=20.0,
    )
    attach_kinetics_plog_entry(
        db_session, kinetics=kin, entry_index=1, pressure_bar=1.0, a=1.0e12,
        a_units=ArrheniusAUnits.cm3_mol_s, n=0.0, ea_kj_mol=10.0,
    )
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    d = _export_kinetics_dict(db_session, entry)
    assert d["model_kind"] == "plog"
    plog = d["plog_entries"]
    assert [e["entry_index"] for e in plog] == [1, 2]
    assert [e["pressure_bar"] for e in plog] == [1.0, 10.0]
    assert plog[0]["A"] == 1.0e12
    assert plog[0]["A_units"] == ArrheniusAUnits.cm3_mol_s.value
    assert plog[1]["Ea_kj_mol"] == 20.0
    assert d["chebyshev"] is None
    assert d["falloff"] is None


def test_chebyshev_export_emits_matrix_and_domain(db_session):
    entry, kin = _reaction_with_kinetics(
        db_session,
        approve=False,
        model_kind=KineticsModelKind.chebyshev,
        a=None,
        a_units=None,
        n=None,
        ea_kj_mol=None,
    )
    matrix = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    attach_kinetics_chebyshev(
        db_session, kinetics=kin, n_temperature=2, n_pressure=3,
        coefficients=matrix, tmin_k=300.0, tmax_k=2000.0,
        pmin_bar=0.01, pmax_bar=100.0,
    )
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    d = _export_kinetics_dict(db_session, entry)
    assert d["model_kind"] == "chebyshev"
    assert d["a"] is None
    cheb = d["chebyshev"]
    assert cheb["n_temperature"] == 2
    assert cheb["n_pressure"] == 3
    assert cheb["coefficients"] == matrix
    assert cheb["tmin_k"] == 300.0 and cheb["tmax_k"] == 2000.0
    assert cheb["pmin_bar"] == 0.01 and cheb["pmax_bar"] == 100.0
    assert d["plog_entries"] is None
    assert d["falloff"] is None


def test_falloff_export_emits_block_and_sorted_third_body(db_session):
    entry, kin = _reaction_with_kinetics(
        db_session,
        approve=False,
        model_kind=KineticsModelKind.troe,
        a=1.0e13,
        a_units=ArrheniusAUnits.cm3_mol_s,
        pressure_context=PressureContext.pressure_dependent,
        tunneling_model=TunnelingModel.eckart,
        a_uncertainty=2.0,
        a_uncertainty_kind=KineticsUncertaintyKind.multiplicative,
        n_uncertainty=0.1,
        ea_uncertainty_kj_mol=1.5,
    )
    attach_kinetics_falloff(
        db_session, kinetics=kin, low_a=1.0e18,
        low_a_units=ArrheniusAUnits.cm6_mol2_s, low_n=-1.0, low_ea_kj_mol=0.0,
        troe_alpha=0.5, troe_t3=100.0, troe_t1=1000.0,
    )
    # Two distinct collider species; assert they surface as public refs,
    # sorted deterministically by collider_ref.
    col_a = make_species(db_session, smiles="O", inchi_key=next_inchi_key("COLA"))
    col_b = make_species(db_session, smiles="N#N", inchi_key=next_inchi_key("COLB"))
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=kin, collider_species=col_a, efficiency=6.0
    )
    attach_kinetics_third_body_efficiency(
        db_session, kinetics=kin, collider_species=col_b, efficiency=0.7
    )
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    d = _export_kinetics_dict(db_session, entry)
    assert d["model_kind"] == "troe"
    # Falloff block mirrors the read FalloffBlock.
    fo = d["falloff"]
    assert fo["kind"] == "troe"
    assert fo["low_A"] == 1.0e18
    assert fo["low_A_units"] == ArrheniusAUnits.cm6_mol2_s.value
    assert fo["low_n"] == -1.0
    assert fo["troe_alpha"] == 0.5
    assert fo["troe_t3"] == 100.0
    assert fo["sri_a"] is None
    # Third-body efficiencies: public refs only, deterministic sorted order.
    tbes = d["third_body_efficiencies"]
    refs = [b["collider_ref"] for b in tbes]
    assert refs == sorted(refs)
    assert set(refs) == {col_a.public_ref, col_b.public_ref}
    # Never the raw PK.
    assert col_a.id not in refs and col_b.id not in refs
    eff_by_ref = {b["collider_ref"]: b["efficiency"] for b in tbes}
    assert eff_by_ref[col_a.public_ref] == 6.0
    assert eff_by_ref[col_b.public_ref] == 0.7
    # Pressure-dependent / third-body / uncertainty scalars surface.
    assert d["is_third_body"] is False  # falloff k∞ is not a simple +M rate
    assert d["pressure_context"] == PressureContext.pressure_dependent.value
    assert d["tunneling_model"] == TunnelingModel.eckart.value
    assert d["a_uncertainty"] == 2.0
    assert d["a_uncertainty_kind"] == KineticsUncertaintyKind.multiplicative.value
    assert d["n_uncertainty"] == 0.1
    assert d["ea_uncertainty_kj_mol"] == 1.5
    # No PLOG/Chebyshev on a falloff record.
    assert d["plog_entries"] is None
    assert d["chebyshev"] is None


# ---------------------------------------------------------------------------
# Transport geometry index: linearity comes only from a witness the selected
# transport LINKS to, in this order: the geometry of a calculation it
# cites, then a linked statmech record, then the atom count where that decides.
# A sibling statmech record the transport does not link to is never read.
# ---------------------------------------------------------------------------

CO2_XYZ = "3\n\nC 0 0 0\nO 0 0 1.16\nO 0 0 -1.16"
C2H2_XYZ = "4\n\nC 0 0 0.60\nC 0 0 -0.60\nH 0 0 1.66\nH 0 0 -1.66"
BENT_H2O_XYZ = "3\n\nO 0 0 0.12\nH 0 0.76 -0.48\nH 0 -0.76 -0.48"


def _tran_dat_row(result) -> str:
    return next(ln for ln in result.files["tran.dat"].splitlines() if ln.strip() and not ln.startswith("!"))


def _tran_dat_geometry_index(result) -> int:
    return int(_tran_dat_row(result).split()[1])


def _species_with_transport(session, smiles="C", *, lj=True):
    # Default is methane (5 atoms): the atom count alone cannot decide it.
    _, entry, _ = _species_with_nasa(session, smiles=smiles)
    tr = make_transport(
        session,
        species_entry=entry,
        **({} if lj else {"sigma_angstrom": None, "epsilon_over_k_k": None}),
    )
    return entry, tr


def _cite_geometry(session, entry, tr, xyz):
    """Link the transport to a calculation whose final geometry is ``xyz``."""
    calc = make_calculation(session, species_entry_id=entry.id)
    geom = make_geometry(session, natoms=int(xyz.split("\n")[0]), xyz_text=xyz)
    attach_output_geometry(session, calculation=calc, geometry=geom)
    attach_transport_source_calculation(session, transport=tr, calculation=calc)
    return calc


def _approve_transport(session, tr):
    # Approved transport is immutable, so source calculations attach first.
    _approve(session, SubmissionRecordType.transport, tr.id)


def _export_species(session, entry, **options):
    rs = build_export_record_set(
        session, seed=SeedSelection(species_refs=[entry.public_ref])
    )
    return rs, serialize_chemkin(rs, options=ChemkinOptions(**options))


def _ndjson_species(session, entry) -> dict:
    lines = iter_export_ndjson(
        session, seed=SeedSelection(species_refs=[entry.public_ref])
    )
    rows = [json.loads(line) for line in lines]
    return next(r for r in rows if r["record_type"] == "species")


def _transport_gaps(result):
    return [g for g in result.gaps if g.kind == "transport"]


@pytest.mark.parametrize(
    ("smiles", "xyz"), [("O=C=O", CO2_XYZ), ("C#C", C2H2_XYZ)]
)
def test_linear_polyatomic_from_a_geometry_witness_is_index_1(db_session, smiles, xyz):
    entry, tr = _species_with_transport(db_session, smiles)
    calc = _cite_geometry(db_session, entry, tr, xyz)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is True
    assert _tran_dat_geometry_index(result) == 1
    assert f"linearity=calculation_geometry:{calc.public_ref}" in _tran_dat_row(result)
    assert _transport_gaps(result) == []
    assert _ndjson_species(db_session, entry)["is_linear_source"] == {
        "kind": "calculation_geometry",
        "ref": calc.public_ref,
    }


def test_geometry_witness_says_bent(db_session):
    entry, tr = _species_with_transport(db_session, "O")
    _cite_geometry(db_session, entry, tr, BENT_H2O_XYZ)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is False
    assert _tran_dat_geometry_index(result) == 2
    assert _transport_gaps(result) == []


def test_geometry_witness_outranks_a_linked_statmech(db_session):
    entry, tr = _species_with_transport(db_session, "O=C=O")
    calc = _cite_geometry(db_session, entry, tr, CO2_XYZ)
    wrong = make_statmech(db_session, species_entry=entry, is_linear=False)
    attach_statmech_source_calculation(db_session, statmech=wrong, calculation=calc)
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity.source_kind == "calculation_geometry"
    assert rs.species_records[0].is_linear is True


def test_transport_linearity_comes_from_linked_statmech_not_lowest_id(db_session):
    entry, tr = _species_with_transport(db_session)
    # Lowest-id statmech says nonlinear but is NOT linked to the transport.
    make_statmech(db_session, species_entry=entry, is_linear=False)
    # The linked statmech (higher id) says linear.
    linked = make_statmech(db_session, species_entry=entry, is_linear=True)
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_statmech_source_calculation(db_session, statmech=linked, calculation=calc)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is True
    assert rs.species_records[0].linearity.source_kind == "statmech"
    assert rs.species_records[0].linearity.source_ref == linked.public_ref
    assert _tran_dat_geometry_index(result) == 1
    assert f"linearity=statmech:{linked.public_ref}" in _tran_dat_row(result)
    assert _transport_gaps(result) == []


def test_statmech_of_another_species_sharing_the_calculation_is_not_a_witness(db_session):
    entry, tr = _species_with_transport(db_session)
    _, other_entry, _ = _species_with_nasa(db_session, smiles="N")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    stranger = make_statmech(db_session, species_entry=other_entry, is_linear=True)
    attach_statmech_source_calculation(db_session, statmech=stranger, calculation=calc)
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity is None


def test_statmech_linked_to_a_different_transport_is_not_a_witness(db_session):
    entry, selected = _species_with_transport(db_session)
    _approve_transport(db_session, selected)
    # A second, unapproved transport of the same species, linked to a statmech.
    other = make_transport(db_session, species_entry=entry)
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=other, calculation=calc)
    sm = make_statmech(db_session, species_entry=entry, is_linear=True)
    attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].transports[0].transport.id == selected.id
    assert rs.species_records[0].linearity is None


def test_statmech_citing_the_calculation_only_as_a_scan_is_not_a_witness(db_session):
    entry, tr = _species_with_transport(db_session)
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    sm = make_statmech(db_session, species_entry=entry, is_linear=True)
    attach_statmech_source_calculation(
        db_session, statmech=sm, calculation=calc, role=StatmechCalculationRole.scan
    )
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity is None


CURATED = ResolvedReadProfile(profile=ReadProfile.curated, recommendation=ProfileRecommendation.approved_floor_only)


def _link_statmech(session, entry, tr, *, is_linear, backed):
    """A statmech of ``entry`` that cites the calculation ``tr`` cites; ``backed=False`` leaves it reference tier."""
    sm = make_statmech(session, species_entry=entry, is_linear=is_linear, backed=backed)
    calc = make_calculation(session, species_entry_id=entry.id)
    attach_statmech_source_calculation(session, statmech=sm, calculation=calc)
    attach_transport_source_calculation(session, transport=tr, calculation=calc)
    basis = session.scalar(
        select(RecordReview.evidence_basis).where(
            RecordReview.record_type == SubmissionRecordType.statmech, RecordReview.record_id == sm.id
        )
    )
    assert (basis in SCIENTIFIC_RECORD_BASES) is backed
    return sm


def test_reference_tier_statmech_is_not_a_linearity_witness(db_session):
    entry, tr = _species_with_transport(db_session)
    reference = _link_statmech(db_session, entry, tr, is_linear=True, backed=False)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity is None
    assert rs.species_records[0].linearity_conflict is None
    row = _tran_dat_row(result)
    assert _tran_dat_geometry_index(result) == 2
    assert reference.public_ref not in row
    assert "assumed nonlinear from atom count" in row
    gaps = _transport_gaps(result)
    assert len(gaps) == 1 and reference.public_ref not in gaps[0].detail


def test_reference_tier_statmech_does_not_conflict_with_a_scientific_one(db_session):
    entry, tr = _species_with_transport(db_session)
    _link_statmech(db_session, entry, tr, is_linear=True, backed=False)
    scientific = _link_statmech(db_session, entry, tr, is_linear=False, backed=True)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    record = rs.species_records[0]
    assert record.linearity_conflict is None
    assert record.linearity.source_ref == scientific.public_ref
    assert record.is_linear is False
    assert _tran_dat_geometry_index(result) == 2


@pytest.mark.parametrize("profile", [EXPLORATORY, CURATED], ids=["exploratory", "curated"])
def test_reference_tier_statmech_is_never_a_witness_on_any_profile(db_session, profile):
    entry, tr = _species_with_transport(db_session)
    reference = _link_statmech(db_session, entry, tr, is_linear=True, backed=False)
    _approve_transport(db_session, tr)
    _set_statmech_review(db_session, reference, RecordReviewStatus.approved)

    assert _transport_linearity_witness(db_session, entry.id, tr.id, profile=profile) == (None, None)

    # The same setup with a scientific statmech is a witness, so the profile is not hiding it for another reason.
    entry2, tr2 = _species_with_transport(db_session)
    scientific = _link_statmech(db_session, entry2, tr2, is_linear=False, backed=True)
    _approve_transport(db_session, tr2)
    _set_statmech_review(db_session, scientific, RecordReviewStatus.approved)
    witness, conflict = _transport_linearity_witness(db_session, entry2.id, tr2.id, profile=profile)
    assert conflict is None and witness.source_ref == scientific.public_ref


def _set_statmech_review(session, sm, status):
    review = session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.statmech, RecordReview.record_id == sm.id
        )
    )
    review.review_status = status
    session.flush()


def test_polyatomic_without_a_witness_is_written_assumed_with_a_gap(db_session):
    entry, tr = _species_with_transport(db_session, "O=C=O")
    _approve_transport(db_session, tr)
    # Two statmech records, neither linked to the transport: never borrowed.
    make_statmech(db_session, species_entry=entry, is_linear=True)
    make_statmech(db_session, species_entry=entry, is_linear=False)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is None
    row = _tran_dat_row(result)
    assert _tran_dat_geometry_index(result) == 2
    assert "linearity=assumed nonlinear from atom count" in row
    gaps = _transport_gaps(result)
    assert [g.ref for g in gaps] == [entry.public_ref]
    assert "assumed nonlinear from atom count" in gaps[0].detail
    ndjson = _ndjson_species(db_session, entry)
    assert ndjson["is_linear"] is None and ndjson["is_linear_source"] is None
    assert not [g for g in rs.gaps if g.kind == "transport"]  # NDJSON side: no gap


def test_no_gap_when_transport_is_not_exported(db_session):
    entry, tr = _species_with_transport(db_session, "O=C=O")
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry, include_transport=False)

    assert "tran.dat" not in result.files
    assert _transport_gaps(result) == []


def test_no_assumed_gap_for_a_line_that_is_not_written(db_session):
    entry, tr = _species_with_transport(db_session, "O=C=O", lj=False)
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry)

    details = [g.detail for g in _transport_gaps(result)]
    assert details == ["selected transport lacks the LJ sigma/epsilon pair"]


@pytest.mark.parametrize(("smiles", "index"), [("[Ar]", 0), ("[H][H]", 1)])
def test_atom_count_decides_one_and_two_atom_species_without_a_gap(db_session, smiles, index):
    entry, tr = _species_with_transport(db_session, smiles)
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry)

    assert _tran_dat_geometry_index(result) == index
    assert "linearity=atom_count" in _tran_dat_row(result)
    assert _transport_gaps(result) == []


@pytest.mark.parametrize(
    ("smiles", "stated", "index", "gap"),
    [
        ("[Ar]", False, 0, True),
        ("[Ar]", True, 0, True),
        ("[H][H]", False, 1, True),
        ("[H][H]", True, 1, False),
    ],
)
def test_atom_count_beats_a_linked_statmech_and_a_contradiction_is_named(
    db_session, smiles, stated, index, gap
):
    entry, tr = _species_with_transport(db_session, smiles)
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    sm = make_statmech(db_session, species_entry=entry, is_linear=stated)
    attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc)
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry)

    assert _tran_dat_geometry_index(result) == index
    gaps = _transport_gaps(result)
    if gap:
        assert len(gaps) == 1
        assert sm.public_ref in gaps[0].detail and "not used" in gaps[0].detail
        assert f"contradicted by {sm.public_ref}" in _tran_dat_row(result)
    else:
        assert gaps == []


def test_atom_count_beats_a_conflict_between_linked_records_and_names_it(db_session):
    entry, tr = _species_with_transport(db_session, "[H][H]")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    for flag in (True, False):
        sm = make_statmech(db_session, species_entry=entry, is_linear=flag)
        attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc)
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry)

    assert _tran_dat_geometry_index(result) == 1
    gaps = _transport_gaps(result)
    assert len(gaps) == 1 and "disagree" in gaps[0].detail


def test_an_opt_is_judged_by_its_final_output_not_an_initial_output(db_session):
    """Depositors set the output role themselves, so only ``final`` counts."""
    entry, tr = _species_with_transport(db_session, "O")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    final = make_geometry(db_session, natoms=3, xyz_text=BENT_H2O_XYZ)
    attach_output_geometry(
        db_session, calculation=calc, geometry=final,
        role=CalculationGeometryRole.final, output_order=2,
    )
    initial = make_geometry(db_session, natoms=3, xyz_text=CO2_XYZ)
    attach_output_geometry(
        db_session, calculation=calc, geometry=initial,
        role=CalculationGeometryRole.initial, output_order=1,
    )
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity_conflict is None
    assert rs.species_records[0].is_linear is False


def test_unparseable_smiles_drops_the_line_with_a_gap(db_session):
    entry, tr = _species_with_transport(db_session, "not a smiles")
    _approve_transport(db_session, tr)

    _rs, result = _export_species(db_session, entry)

    assert "tran.dat" not in result.files  # no line could be written, so no empty file
    assert result.transport["written"] is False
    assert result.transport["reason_code"] == "no_transport_line_written"
    gaps = _transport_gaps(result)
    assert [(g.ref, g.detail) for g in gaps] == [
        (entry.public_ref, "no species entry to carry the transport record (see its composition or thermo gap)")
    ]
    assert [g.detail for g in result.gaps if g.kind == "composition"] == [
        "cannot parse SMILES for elemental composition: 'not a smiles'"
    ]


def test_transport_linearity_is_absent_when_linked_records_disagree(db_session):
    entry, tr = _species_with_transport(db_session)
    calc = make_calculation(db_session, species_entry_id=entry.id)
    attach_transport_source_calculation(db_session, transport=tr, calculation=calc)
    for flag in (True, False):
        sm = make_statmech(db_session, species_entry=entry, is_linear=flag)
        attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    record = rs.species_records[0]
    assert record.is_linear is None
    assert record.linearity_conflict.source_kind == "statmech"
    assert len(record.linearity_conflict.refs) == 2
    gaps = _transport_gaps(result)
    assert len(gaps) == 1 and "disagree" in gaps[0].detail
    assert all(ref in gaps[0].detail for ref in record.linearity_conflict.refs)
    assert "assumed nonlinear" in _tran_dat_row(result)


def _typed_calc(session, entry, tr, calc_type, xyz, *, where):
    """A calculation of ``calc_type`` the transport cites, with ``xyz`` as its ``where`` geometry."""
    calc = make_calculation(session, type=calc_type, species_entry_id=entry.id)
    geom = make_geometry(session, natoms=int(xyz.split("\n")[0]), xyz_text=xyz)
    if where == "output":
        attach_output_geometry(session, calculation=calc, geometry=geom)
    else:
        attach_input_geometry(session, calculation=calc, geometry=geom)
    attach_transport_source_calculation(session, transport=tr, calculation=calc)
    return calc


def test_an_opt_that_only_started_from_a_linear_guess_is_not_a_witness(db_session):
    entry, tr = _species_with_transport(db_session, "O")
    _typed_calc(db_session, entry, tr, CalculationType.opt, CO2_XYZ, where="input")
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity is None
    assert rs.species_records[0].linearity_conflict is None


def test_an_opt_is_judged_by_its_final_geometry_not_its_guess(db_session):
    entry, tr = _species_with_transport(db_session, "O")
    calc = _typed_calc(db_session, entry, tr, CalculationType.opt, BENT_H2O_XYZ, where="output")
    guess = make_geometry(db_session, natoms=3, xyz_text=CO2_XYZ)
    attach_input_geometry(db_session, calculation=calc, geometry=guess)
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is False


@pytest.mark.parametrize(
    "calc_type",
    [
        CalculationType.scan,
        CalculationType.irc,
        CalculationType.path_search,
        CalculationType.composite,
        CalculationType.conf,
    ],
)
def test_scan_irc_path_search_and_composite_are_not_witnesses(db_session, calc_type):
    entry, tr = _species_with_transport(db_session, "O")
    _typed_calc(db_session, entry, tr, calc_type, CO2_XYZ, where="output")
    _typed_calc(db_session, entry, tr, calc_type, CO2_XYZ, where="input")
    _approve_transport(db_session, tr)

    rs, _result = _export_species(db_session, entry)

    assert rs.species_records[0].linearity is None
    assert rs.species_records[0].linearity_conflict is None


@pytest.mark.parametrize("calc_type", [CalculationType.freq, CalculationType.sp])
def test_a_freq_or_sp_is_judged_by_its_input_geometry(db_session, calc_type):
    entry, tr = _species_with_transport(db_session, "O=C=O")
    calc = _typed_calc(db_session, entry, tr, calc_type, CO2_XYZ, where="input")
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    assert rs.species_records[0].is_linear is True
    assert rs.species_records[0].linearity.source_ref == calc.public_ref
    assert _tran_dat_geometry_index(result) == 1
    assert _transport_gaps(result) == []


def test_cited_geometries_that_disagree_are_a_named_gap_not_settled_by_a_statmech(db_session):
    entry, tr = _species_with_transport(db_session, "O")
    lin = _typed_calc(db_session, entry, tr, CalculationType.opt, CO2_XYZ, where="output")
    bent = _typed_calc(db_session, entry, tr, CalculationType.opt, BENT_H2O_XYZ, where="output")
    # A linked statmech that says linear must NOT settle the disagreement.
    sm = make_statmech(db_session, species_entry=entry, is_linear=True)
    attach_statmech_source_calculation(db_session, statmech=sm, calculation=lin)
    _approve_transport(db_session, tr)

    rs, result = _export_species(db_session, entry)

    record = rs.species_records[0]
    assert record.linearity is None
    assert record.linearity_conflict.source_kind == "calculation_geometry"
    assert record.linearity_conflict.refs == tuple(sorted([lin.public_ref, bent.public_ref]))
    assert _tran_dat_geometry_index(result) == 2
    assert "linearity=assumed nonlinear: calculation_geometry disagree" in _tran_dat_row(result)
    gaps = _transport_gaps(result)
    assert len(gaps) == 1
    assert "disagree" in gaps[0].detail
    assert lin.public_ref in gaps[0].detail and bent.public_ref in gaps[0].detail
    assert "neither" not in gaps[0].detail
    ndjson = _ndjson_species(db_session, entry)
    assert ndjson["is_linear"] is None
    assert ndjson["is_linear_conflict"] == {
        "kind": "calculation_geometry",
        "refs": list(record.linearity_conflict.refs),
    }


# ---------------------------------------------------------------------------
# Additive components are never a reaction's rate in a mechanism file.
# ---------------------------------------------------------------------------

ADDITIVE_GAP = (
    "every qualifying kinetics record is an additive component, one term of a summed rate, not the reaction's "
    "rate: none is written"
)


def _add_components(session, entry, count):
    first = make_additive_component(session, reaction_entry=entry, direction=KineticsDirection.forward, a=7.0e-13)
    components = [first]
    for _ in range(count - 1):
        components.append(
            make_additive_component(
                session,
                reaction_entry=entry,
                determination=first.determination,
                direction=KineticsDirection.forward,
                a=7.0e-13,
            )
        )
    for k in components:
        _approve(session, SubmissionRecordType.kinetics, k.id)
    return components


def test_a_complete_record_is_the_only_candidate_beside_an_additive_component(db_session):
    entry, _, kin = _build_one_reaction(db_session, direction=KineticsDirection.forward)
    _add_components(db_session, entry, 1)

    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))

    (rr,) = rs.reaction_records
    assert [k.kinetics.id for k in rr.kinetics] == [kin.id]
    assert not [g for g in rs.gaps if g.kind == "kinetics"]
    (left_out,) = [g for g in rs.gaps if g.kind == "kinetics_additive_left_out"]
    assert (left_out.ref, left_out.reason_code) == (entry.public_ref, "additive_component_not_total_rate")
    chem = serialize_chemkin(rs, options=ChemkinOptions()).files["chem.inp"]
    assert "7.22656891E+11" in chem and "4.2154" not in chem


def test_a_reaction_with_only_additive_components_is_a_gap_and_no_line(db_session):
    entry, _, _ = _build_one_reaction(db_session, with_kinetics=False)
    _add_components(db_session, entry, 2)

    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))

    (rr,) = rs.reaction_records
    assert rr.kinetics == []
    (gap,) = [g for g in rs.gaps if g.kind == "kinetics"]
    assert (gap.ref, gap.detail, gap.reason_code) == (entry.public_ref, ADDITIVE_GAP, "additive_component_not_total_rate")
    chem = serialize_chemkin(rs, options=ChemkinOptions()).files["chem.inp"]
    assert chem.split("REACTIONS", 1)[1] == " CAL/MOLE MOLES\nEND\n"


def test_the_ndjson_export_lists_a_component_with_the_complete_record(db_session):
    entry, _, kin = _build_one_reaction(db_session)
    (component,) = _add_components(db_session, entry, 1)

    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    streamed = [json.loads(line) for line in iter_export_ndjson(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))]

    assert [k.kinetics.id for k in rs.reaction_records[0].kinetics] == [kin.id]
    (reaction,) = [r for r in streamed if r["record_type"] == "reaction"]
    assert {k["kinetics_ref"] for k in reaction["kinetics"]} == {kin.public_ref, component.public_ref}


def test_multi_plog_export_emits_ordered_terms_and_no_flat_plog_table(db_session):
    """Kills: terms flattened into plog_entries, or listed out of term and entry order."""
    entry, kin = _reaction_with_kinetics(
        db_session,
        approve=False,
        model_kind=KineticsModelKind.multi_plog,
        a=None,
        a_units=None,
        n=None,
        ea_kj_mol=None,
    )
    for term, index, pressure, a in ((2, 1, 0.1, 3.0e12), (1, 2, 10.0, 2.0e13), (1, 1, 1.0, 1.0e13)):
        attach_kinetics_plog_entry(
            db_session,
            kinetics=kin,
            term_index=term,
            entry_index=index,
            pressure_bar=pressure,
            a=a,
            n=0.0,
            ea_kj_mol=5.0,
        )
    _approve(db_session, SubmissionRecordType.kinetics, kin.id)

    d = _export_kinetics_dict(db_session, entry)
    assert d["model_kind"] == "multi_plog"
    assert d["plog_entries"] is None
    assert [t["term_index"] for t in d["plog_terms"]] == [1, 2]
    assert [[e["pressure_bar"] for e in t["entries"]] for t in d["plog_terms"]] == [[1.0, 10.0], [0.1]]
    assert d["plog_terms"][0]["entries"][0] == {
        "entry_index": 1, "pressure_bar": 1.0, "A": 1.0e13, "A_units": "cm3_mol_s", "n": 0.0, "Ea_kj_mol": 5.0,
    }
    assert d["multi_arrhenius"] is None and d["chebyshev"] is None

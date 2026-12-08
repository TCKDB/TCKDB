"""Truth tables for the evidence basis of each product record type.

Every expectation is a literal; none is computed by the code under test.
A link is written as ``(role, logged)``: ``logged`` attaches an
``output_log`` artifact to that link's calculation. The calculation is owned by
the record's own entry and has the type its role is named after, unless a third
item says otherwise (``{"type": ...}``, ``{"stranger": True}``).
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text

from app.db.models.calculation import (
    CalculationCompositeInput,
    CalculationCompositeResult,
    CalculationOptResult,
    CalculationSPResult,
)
from app.db.models.common import (
    ArtifactKind,
    CalculationType,
    CompositeAssembly,
    CompositeBindingSource,
    CompositeInputSlot,
    CompositeSchemeKind,
    CompositeTermOperation,
    EnergyComponentKind,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    EvidenceBasis,
    KineticsCalculationRole,
    MoleculeKind,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkSolveKind,
    NetworkStateKind,
    ScientificOriginKind,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoCalculationRole,
    TransportCalculationRole,
)
from app.db.models.composite_scheme import (
    CompositeScheme,
    CompositeSchemeTerm,
    CompositeSchemeTermInput,
    LevelOfTheoryComposite,
)
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.network_pdep import (
    NetworkChannelMicroReaction,
    NetworkSolveChannelBarrier,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
)
from app.db.models.statmech import Statmech
from app.services.evidence_basis import derive_basis, stronger_basis
from app.services.network_energy_sources import accepted_energy_source_types
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_network_solve_source_calculation,
    attach_network_state_participant,
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_conformer_group,
    make_conformer_observation,
    make_kinetics,
    make_literature,
    make_lot,
    make_network,
    make_network_channel,
    make_network_kinetics,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    make_transport,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_kinetics = bare_factory(make_kinetics)
make_network_solve = bare_factory(make_network_solve)
make_statmech = bare_factory(make_statmech)
make_thermo_scalar = bare_factory(make_thermo_scalar)
make_transport = bare_factory(make_transport)

WITH_OUTPUTS = EvidenceBasis.calculations_with_outputs
CALCULATIONS = EvidenceBasis.calculations
PARTIAL = EvidenceBasis.partial_calculations
NONE = EvidenceBasis.none

LOG = True
NO_LOG = False

#: The calculation type a link's role is named after.
_ROLE_TYPE = {
    "sp": CalculationType.sp,
    "composite": CalculationType.composite,
    "freq": CalculationType.freq,
    "opt": CalculationType.opt,
    "scan": CalculationType.scan,
    "imported": CalculationType.sp,
    "ts_energy": CalculationType.sp,
    "reactant_energy": CalculationType.sp,
    "product_energy": CalculationType.sp,
    "irc": CalculationType.irc,
}


def _link(link):
    """``(role, logged, options)`` of a link written with or without options."""
    role, logged, *rest = link
    return role, logged, (rest[0] if rest else {})


def _entry(session, *, smiles: str | None = None, multiplicity: int = 1):
    return make_species_entry(session, make_species(session, smiles=smiles, multiplicity=multiplicity))


def _atom_entry(session):
    return _entry(session, smiles="[H]", multiplicity=2)


#: What a test's calculation states as its energy: a value, a result row with no value, or no result row.
STATED = True
NULL_ENERGY = "null"
NO_RESULT = False


def _store_energy(session, calc, energy=STATED) -> None:
    """The result row of a calculation of an energy-bearing type, with or without its energy."""
    value = -1.0 if energy is STATED else None
    if calc.type is CalculationType.sp:
        session.add(CalculationSPResult(calculation_id=calc.id, electronic_energy_hartree=value))
    elif calc.type is CalculationType.opt:
        session.add(CalculationOptResult(calculation_id=calc.id, final_energy_hartree=value, converged=True))
    elif calc.type is CalculationType.composite:
        session.add(
            CalculationCompositeResult(
                calculation_id=calc.id, assembly=CompositeAssembly.program_run, electronic_energy_hartree=value
            )
        )
    session.flush()


def _calc(
    session,
    *,
    logged: bool,
    type=CalculationType.sp,
    entry=None,
    ts_entry=None,
    energy=STATED,
    observation=None,
    lot=None,
):
    """A calculation; ``energy`` is ``STATED``, ``NULL_ENERGY`` (a result row without a value) or ``NO_RESULT``."""
    calc = make_calculation(
        session,
        type=type,
        species_entry_id=entry.id if entry is not None else None,
        transition_state_entry_id=ts_entry.id if ts_entry is not None else None,
        conformer_observation_id=observation.id if observation is not None else None,
        lot_id=lot.id if lot is not None else None,
    )
    if energy is not NO_RESULT:
        _store_energy(session, calc, energy)
    if logged:
        attach_artifact(session, calculation=calc, store_energy=False)
    return calc


def _one(session, record_type, record) -> EvidenceBasis:
    return derive_basis(session, record_type, [record.id])[record.id]


def _ts_entry(session, reaction_entry):
    return make_transition_state_entry(
        session, transition_state=make_transition_state(session, reaction_entry=reaction_entry)
    )


def _reaction_entry(session, reactants, products):
    reaction = make_chem_reaction(
        session,
        reactants=[entry.species for entry in reactants],
        products=[entry.species for entry in products],
    )
    return make_reaction_entry(session, reaction=reaction, reactant_entries=reactants, product_entries=products)


# ---------------------------------------------------------------------------
# statmech
# ---------------------------------------------------------------------------

_STATMECH_CASES = [
    pytest.param([], NONE, id="no-links"),
    pytest.param([("imported", NO_LOG)], NONE, id="imported-only"),
    pytest.param([("imported", LOG)], NONE, id="imported-only-with-log"),
    pytest.param([("opt", LOG)], PARTIAL, id="opt-only"),
    pytest.param([("scan", LOG)], PARTIAL, id="scan-only"),
    pytest.param([("sp", LOG)], PARTIAL, id="energy-without-freq"),
    pytest.param([("freq", LOG)], PARTIAL, id="freq-without-energy"),
    pytest.param([("imported", LOG), ("freq", LOG)], PARTIAL, id="imported-does-not-stand-in-for-energy"),
    pytest.param([("sp", LOG), ("imported", LOG)], PARTIAL, id="imported-does-not-stand-in-for-freq"),
    pytest.param([("sp", NO_LOG), ("freq", NO_LOG)], CALCULATIONS, id="sp-freq-no-logs"),
    pytest.param([("composite", NO_LOG), ("freq", NO_LOG)], CALCULATIONS, id="composite-freq-no-logs"),
    pytest.param([("sp", LOG), ("freq", NO_LOG)], CALCULATIONS, id="freq-without-log"),
    pytest.param([("sp", NO_LOG), ("freq", LOG)], CALCULATIONS, id="energy-without-log"),
    pytest.param([("sp", LOG), ("sp", NO_LOG), ("freq", LOG)], CALCULATIONS, id="one-of-two-energies-without-log"),
    pytest.param([("sp", LOG), ("freq", LOG)], WITH_OUTPUTS, id="sp-freq-logged"),
    pytest.param([("composite", LOG), ("freq", LOG)], WITH_OUTPUTS, id="composite-freq-logged"),
    pytest.param([("sp", LOG), ("freq", LOG), ("opt", NO_LOG)], WITH_OUTPUTS, id="opt-log-not-required"),
    pytest.param([("sp", LOG), ("freq", LOG), ("imported", NO_LOG)], WITH_OUTPUTS, id="imported-log-not-required"),
    pytest.param([("opt", LOG), ("freq", LOG)], PARTIAL, id="opt-role-is-not-an-energy"),
    pytest.param([("sp", LOG, {"type": CalculationType.opt}), ("freq", LOG)], WITH_OUTPUTS, id="opt-in-the-sp-role"),
    pytest.param(
        [("sp", LOG, {"type": CalculationType.composite}), ("freq", LOG)], WITH_OUTPUTS, id="composite-in-the-sp-role"
    ),
    pytest.param([("sp", LOG, {"type": CalculationType.freq}), ("freq", LOG)], PARTIAL, id="freq-in-the-sp-role"),
    pytest.param([("sp", LOG, {"type": CalculationType.scan}), ("freq", LOG)], PARTIAL, id="scan-in-the-sp-role"),
    pytest.param([("sp", LOG), ("freq", LOG, {"type": CalculationType.sp})], PARTIAL, id="sp-in-the-freq-role"),
    pytest.param([("sp", LOG), ("freq", LOG, {"type": CalculationType.opt})], PARTIAL, id="opt-in-the-freq-role"),
    pytest.param(
        [("sp", LOG, {"stranger": True}), ("freq", LOG, {"stranger": True})], PARTIAL, id="both-of-another-species"
    ),
    pytest.param([("sp", LOG, {"stranger": True}), ("freq", LOG)], PARTIAL, id="energy-of-another-species"),
    pytest.param([("sp", LOG), ("freq", LOG, {"stranger": True})], PARTIAL, id="freq-of-another-species"),
    pytest.param(
        [("sp", LOG), ("freq", LOG), ("sp", NO_LOG, {"stranger": True})],
        WITH_OUTPUTS,
        id="uncounted-energy-needs-no-log",
    ),
]


def _link_statmech(session, statmech, links, *, entry=None, ts_entry=None):
    for role, logged, options in map(_link, links):
        owner = {"entry": _entry(session)} if options.get("stranger") else {"entry": entry, "ts_entry": ts_entry}
        attach_statmech_source_calculation(
            session,
            statmech=statmech,
            calculation=_calc(
                session,
                logged=logged,
                type=options.get("type", _ROLE_TYPE[role]),
                energy=options.get("energy", STATED),
                **owner,
            ),
            role=StatmechCalculationRole(role),
        )


@pytest.mark.parametrize(("links", "expected"), _STATMECH_CASES)
def test_statmech_basis(db_session, links, expected) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, links, entry=entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is expected


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        pytest.param([], NONE, id="no-links"),
        pytest.param([("imported", LOG)], NONE, id="imported-only"),
        pytest.param([("freq", LOG)], PARTIAL, id="freq-without-energy"),
        pytest.param([("sp", NO_LOG)], CALCULATIONS, id="energy-no-log"),
        pytest.param([("sp", LOG)], WITH_OUTPUTS, id="energy-logged"),
        pytest.param([("sp", LOG), ("freq", NO_LOG)], WITH_OUTPUTS, id="freq-log-not-required"),
    ],
)
def test_monatomic_statmech_needs_energy_only(db_session, links, expected) -> None:
    entry = _atom_entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, links, entry=entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is expected


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        pytest.param([("sp", LOG)], PARTIAL, id="energy-without-freq"),
        pytest.param([("sp", LOG), ("freq", NO_LOG)], CALCULATIONS, id="freq-without-log"),
        pytest.param([("sp", LOG), ("freq", LOG)], WITH_OUTPUTS, id="sp-freq-logged"),
    ],
)
def test_transition_state_statmech_follows_the_species_rule(db_session, links, expected) -> None:
    ts_entry = _ts_entry(db_session, _reaction_entry(db_session, [_entry(db_session)], [_entry(db_session)]))
    statmech = Statmech(transition_state_entry_id=ts_entry.id, scientific_origin=ScientificOriginKind.computed)
    db_session.add(statmech)
    db_session.flush()
    _link_statmech(db_session, statmech, links, ts_entry=ts_entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is expected


def _ts_statmech(session, ts_entry):
    statmech = Statmech(transition_state_entry_id=ts_entry.id, scientific_origin=ScientificOriginKind.computed)
    session.add(statmech)
    session.flush()
    return statmech


def test_transition_state_statmech_does_not_count_another_transition_state(db_session) -> None:
    reaction_entry = _reaction_entry(db_session, [_entry(db_session)], [_entry(db_session)])
    statmech = _ts_statmech(db_session, _ts_entry(db_session, reaction_entry))
    _link_statmech(db_session, statmech, [("sp", LOG), ("freq", LOG)], ts_entry=_ts_entry(db_session, reaction_entry))
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is PARTIAL


def test_transition_state_statmech_does_not_count_a_species_calculation(db_session) -> None:
    reactant = _entry(db_session)
    ts_entry = _ts_entry(db_session, _reaction_entry(db_session, [reactant], [_entry(db_session)]))
    statmech = _ts_statmech(db_session, ts_entry)
    _link_statmech(db_session, statmech, [("sp", LOG), ("freq", LOG)], entry=reactant)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is PARTIAL


def test_species_statmech_does_not_count_a_transition_state_calculation(db_session) -> None:
    entry = _entry(db_session)
    ts_entry = _ts_entry(db_session, _reaction_entry(db_session, [entry], [_entry(db_session)]))
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, [("sp", LOG), ("freq", LOG)], ts_entry=ts_entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is PARTIAL


@pytest.mark.parametrize("type_", [CalculationType.sp, CalculationType.freq, CalculationType.composite])
def test_one_calculation_never_fills_both_roles(db_session, type_) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calc = _calc(db_session, logged=LOG, type=type_, entry=entry)
    for role in (StatmechCalculationRole.sp, StatmechCalculationRole.freq):
        attach_statmech_source_calculation(db_session, statmech=statmech, calculation=calc, role=role)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is PARTIAL


# ---------------------------------------------------------------------------
# composites
# ---------------------------------------------------------------------------


STRANGER_LOG = "a logged input owned by another species entry"


_SCHEME_NUMBER = iter(range(1, 10**6))


def _bind_scheme(session, composite, *, terms: int) -> None:
    """Bind the composite's level of theory to a scheme of ``terms`` terms, each with one ``value`` slot."""
    number = next(_SCHEME_NUMBER)
    lot = make_lot(session, method=f"composite-method-{number}", basis=None)
    scheme = CompositeScheme(
        kind=CompositeSchemeKind.additive, name=f"scheme {number}", definition_hash=f"{number:064x}"
    )
    session.add(scheme)
    session.flush()
    ordinary = make_lot(session)
    for position in range(terms):
        term = CompositeSchemeTerm(
            scheme_id=scheme.id,
            position=position,
            operation=CompositeTermOperation.value,
            energy_component=EnergyComponentKind.total,
        )
        session.add(term)
        session.flush()
        session.add(
            CompositeSchemeTermInput(term_id=term.id, slot=CompositeInputSlot.value, level_of_theory_id=ordinary.id)
        )
    session.add(
        LevelOfTheoryComposite(
            level_of_theory_id=lot.id, scheme_id=scheme.id, binding_source=CompositeBindingSource.declared
        )
    )
    composite.lot_id = lot.id
    session.flush()


def _composite(
    session, entry, *, assembly, logged, inputs=(), scheme_terms: int | None = None, energy=True, ts_entry=None
):
    """A composite calculation; ``inputs`` is the ``logged`` flag of each input calculation.

    An assembled composite is bound to a scheme of ``scheme_terms`` terms (one per input unless told otherwise);
    ``scheme_terms=0`` leaves it unbound.
    """
    composite = _calc(
        session, logged=logged, type=CalculationType.composite, entry=entry, ts_entry=ts_entry, energy=NO_RESULT
    )
    session.add(
        CalculationCompositeResult(
            calculation_id=composite.id, assembly=assembly, electronic_energy_hartree=-1.0 if energy else None
        )
    )
    for position, input_logged in enumerate(inputs):
        if input_logged == STRANGER_LOG:
            input_calc = _calc(session, logged=LOG, entry=_entry(session))
        else:
            input_calc = _calc(session, logged=input_logged, entry=entry, ts_entry=ts_entry)
        session.add(
            CalculationCompositeInput(
                calculation_id=composite.id,
                term_position=position,
                slot=CompositeInputSlot.value,
                input_calculation_id=input_calc.id,
            )
        )
    session.flush()
    terms = len(inputs) if scheme_terms is None else scheme_terms
    if assembly is CompositeAssembly.assembled and terms > 0:
        _bind_scheme(session, composite, terms=terms)
    return composite


@pytest.mark.parametrize(
    ("assembly", "logged", "inputs", "expected"),
    [
        pytest.param(CompositeAssembly.program_run, LOG, (), WITH_OUTPUTS, id="program-run-logged"),
        pytest.param(CompositeAssembly.program_run, NO_LOG, (), CALCULATIONS, id="program-run-no-log"),
        pytest.param(CompositeAssembly.assembled, NO_LOG, (LOG, LOG), WITH_OUTPUTS, id="assembled-inputs-logged"),
        pytest.param(CompositeAssembly.assembled, LOG, (NO_LOG, NO_LOG), CALCULATIONS, id="assembled-row-log-only"),
        pytest.param(CompositeAssembly.assembled, LOG, (LOG, NO_LOG), CALCULATIONS, id="assembled-one-input-unlogged"),
        pytest.param(CompositeAssembly.assembled, LOG, (), CALCULATIONS, id="assembled-without-inputs"),
        pytest.param(
            CompositeAssembly.assembled, LOG, (LOG, STRANGER_LOG), CALCULATIONS, id="assembled-input-of-another-entry"
        ),
        pytest.param(
            CompositeAssembly.program_run, LOG, (STRANGER_LOG,), WITH_OUTPUTS, id="program-run-inputs-are-not-read"
        ),
    ],
)
@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_assembled_composite_needs_a_log_on_every_input(
    db_session, record, assembly, logged, inputs, expected
) -> None:
    entry = _entry(db_session)
    composite = _composite(db_session, entry, assembly=assembly, logged=logged, inputs=inputs)
    freq = _calc(db_session, logged=LOG, type=CalculationType.freq, entry=entry)
    if record == "statmech":
        product = make_statmech(db_session, species_entry=entry)
        attach_statmech_source_calculation(
            db_session, statmech=product, calculation=composite, role=StatmechCalculationRole.composite
        )
        attach_statmech_source_calculation(
            db_session, statmech=product, calculation=freq, role=StatmechCalculationRole.freq
        )
        record_type = SubmissionRecordType.statmech
    else:
        product = make_thermo_scalar(db_session, species_entry=entry)
        attach_thermo_source_calculation(
            db_session, thermo=product, calculation=composite, role=ThermoCalculationRole.composite
        )
        attach_thermo_source_calculation(db_session, thermo=product, calculation=freq, role=ThermoCalculationRole.freq)
        record_type = SubmissionRecordType.thermo
    assert _one(db_session, record_type, product) is expected


@pytest.mark.parametrize(
    ("input_owner", "expected"),
    [
        pytest.param("same", WITH_OUTPUTS, id="input-of-the-same-transition-state"),
        pytest.param("other_ts", CALCULATIONS, id="input-of-another-transition-state"),
        pytest.param("species", CALCULATIONS, id="input-of-a-species"),
    ],
)
def test_an_assembled_composite_of_a_transition_state_reads_its_own_inputs_only(
    db_session, input_owner, expected
) -> None:
    reactant = _entry(db_session)
    reaction_entry = _reaction_entry(db_session, [reactant], [_entry(db_session)])
    ts_entry = _ts_entry(db_session, reaction_entry)
    owner = {
        "same": {"ts_entry": ts_entry},
        "other_ts": {"ts_entry": _ts_entry(db_session, reaction_entry)},
        "species": {"entry": reactant},
    }[input_owner]
    composite = _calc(
        db_session, logged=NO_LOG, type=CalculationType.composite, ts_entry=ts_entry, energy=NO_RESULT
    )
    db_session.add(
        CalculationCompositeResult(
            calculation_id=composite.id, assembly=CompositeAssembly.assembled, electronic_energy_hartree=-1.0
        )
    )
    db_session.add(
        CalculationCompositeInput(
            calculation_id=composite.id,
            term_position=0,
            slot=CompositeInputSlot.value,
            input_calculation_id=_calc(db_session, logged=LOG, **owner).id,
        )
    )
    _bind_scheme(db_session, composite, terms=1)
    statmech = _ts_statmech(db_session, ts_entry)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=composite, role=StatmechCalculationRole.composite
    )
    _link_statmech(db_session, statmech, [("freq", LOG)], ts_entry=ts_entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is expected


# ---------------------------------------------------------------------------
# an electron and a dummy atom
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("species", "expected"),
    [
        pytest.param({"smiles": "[*]", "multiplicity": 1}, PARTIAL, id="dummy-atom"),
        pytest.param(
            {"smiles": "[e-]", "multiplicity": 2, "charge": -1, "kind": MoleculeKind.electron},
            PARTIAL,
            id="electron",
        ),
    ],
)
def test_an_energy_alone_for_a_subject_that_is_not_an_element(db_session, species, expected) -> None:
    entry = make_species_entry(db_session, make_species(db_session, **species))
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, [("sp", LOG)], entry=entry)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is expected


# ---------------------------------------------------------------------------
# thermo
# ---------------------------------------------------------------------------


def _link_thermo(session, thermo, links, entry):
    for role, logged, options in map(_link, links):
        owner = _entry(session) if options.get("stranger") else entry
        attach_thermo_source_calculation(
            session,
            thermo=thermo,
            calculation=_calc(
                session,
                logged=logged,
                type=options.get("type", _ROLE_TYPE[role]),
                energy=options.get("energy", STATED),
                entry=owner,
            ),
            role=ThermoCalculationRole(role),
        )


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        pytest.param([], NONE, id="no-links"),
        pytest.param([("imported", LOG)], NONE, id="imported-only"),
        pytest.param([("opt", LOG)], PARTIAL, id="opt-only"),
        pytest.param([("sp", LOG)], PARTIAL, id="energy-without-freq"),
        pytest.param([("freq", LOG)], PARTIAL, id="freq-without-energy"),
        pytest.param([("sp", NO_LOG), ("freq", NO_LOG)], CALCULATIONS, id="sp-freq-no-logs"),
        pytest.param([("sp", LOG), ("freq", NO_LOG)], CALCULATIONS, id="freq-without-log"),
        pytest.param([("composite", NO_LOG), ("freq", LOG)], CALCULATIONS, id="energy-without-log"),
        pytest.param([("sp", LOG), ("freq", LOG)], WITH_OUTPUTS, id="sp-freq-logged"),
        pytest.param([("composite", LOG), ("freq", LOG), ("opt", NO_LOG)], WITH_OUTPUTS, id="opt-log-not-required"),
        pytest.param([("opt", LOG), ("freq", LOG)], PARTIAL, id="opt-role-is-not-an-energy"),
        pytest.param([("sp", LOG, {"type": CalculationType.opt}), ("freq", LOG)], WITH_OUTPUTS, id="opt-in-the-sp-role"),
        pytest.param([("sp", LOG), ("freq", LOG, {"type": CalculationType.sp})], PARTIAL, id="sp-in-the-freq-role"),
        pytest.param(
            [("sp", LOG, {"stranger": True}), ("freq", LOG, {"stranger": True})], PARTIAL, id="both-of-another-species"
        ),
        pytest.param([("sp", LOG), ("freq", LOG, {"stranger": True})], PARTIAL, id="freq-of-another-species"),
    ],
)
def test_thermo_basis_from_its_own_links(db_session, links, expected) -> None:
    entry = _entry(db_session)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    _link_thermo(db_session, thermo, links, entry)
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is expected


@pytest.mark.parametrize(
    ("own", "linked", "expected"),
    [
        pytest.param([], [("sp", LOG), ("freq", LOG)], WITH_OUTPUTS, id="both-roles-through-statmech"),
        pytest.param([], [("sp", LOG), ("freq", NO_LOG)], CALCULATIONS, id="statmech-freq-without-log"),
        pytest.param([("sp", LOG)], [("freq", LOG)], WITH_OUTPUTS, id="energy-own-freq-through-statmech"),
        pytest.param([("freq", LOG)], [("sp", NO_LOG)], CALCULATIONS, id="freq-own-energy-through-statmech"),
        pytest.param([], [("freq", LOG)], PARTIAL, id="statmech-freq-only"),
        pytest.param([], [("imported", LOG)], NONE, id="statmech-imported-only"),
        pytest.param([], [], NONE, id="statmech-without-links"),
    ],
)
def test_thermo_meets_a_role_through_the_statmech_it_links(db_session, own, linked, expected) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, linked, entry=entry)
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id)
    _link_thermo(db_session, thermo, own, entry)
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is expected


@pytest.mark.parametrize(
    ("own", "expected"),
    [
        pytest.param([], NONE, id="no-own-links"),
        pytest.param([("sp", LOG)], PARTIAL, id="own-energy-only"),
    ],
)
def test_thermo_never_counts_an_unrelated_statmech_of_the_same_entry(db_session, own, expected) -> None:
    entry = _entry(db_session)
    sibling = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, sibling, [("sp", LOG), ("freq", LOG)], entry=entry)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    _link_thermo(db_session, thermo, own, entry)
    assert _one(db_session, SubmissionRecordType.statmech, sibling) is WITH_OUTPUTS
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is expected


def test_thermo_linked_to_an_empty_statmech_ignores_a_complete_sibling(db_session) -> None:
    entry = _entry(db_session)
    sibling = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, sibling, [("sp", LOG), ("freq", LOG)], entry=entry)
    linked = make_statmech(db_session, species_entry=entry)
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=linked.id)
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is NONE


def test_thermo_does_not_count_a_statmech_of_another_species_entry(db_session) -> None:
    other = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=other)
    _link_statmech(db_session, statmech, [("sp", LOG), ("freq", LOG)], entry=other)
    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session), statmech_id=statmech.id)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is WITH_OUTPUTS
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is NONE


def test_thermo_does_not_count_a_stranger_link_of_its_own_statmech(db_session) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, statmech, [("sp", LOG, {"stranger": True}), ("freq", LOG)], entry=entry)
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id)
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is PARTIAL


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        pytest.param([("imported", LOG)], NONE, id="imported-only"),
        pytest.param([("sp", NO_LOG)], CALCULATIONS, id="energy-no-log"),
        pytest.param([("sp", LOG)], WITH_OUTPUTS, id="energy-logged"),
    ],
)
def test_monatomic_thermo_needs_energy_only(db_session, links, expected) -> None:
    entry = _atom_entry(db_session)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    _link_thermo(db_session, thermo, links, entry)
    assert _one(db_session, SubmissionRecordType.thermo, thermo) is expected


# ---------------------------------------------------------------------------
# transport
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("links", "expected"),
    [
        pytest.param([], NONE, id="no-links"),
        pytest.param([("dipole", LOG)], PARTIAL, id="dipole-only"),
        pytest.param([("polarizability", LOG), ("supporting_geometry", LOG)], PARTIAL, id="no-full-transport"),
        pytest.param([("full_transport", NO_LOG)], CALCULATIONS, id="full-transport-no-log"),
        pytest.param([("full_transport", LOG), ("full_transport", NO_LOG)], CALCULATIONS, id="one-of-two-without-log"),
        pytest.param([("full_transport", LOG)], WITH_OUTPUTS, id="full-transport-logged"),
        pytest.param([("full_transport", LOG), ("dipole", NO_LOG)], WITH_OUTPUTS, id="dipole-log-not-required"),
        pytest.param([("full_transport", LOG, {"stranger": True})], PARTIAL, id="full-transport-of-another-species"),
        pytest.param(
            [("full_transport", LOG), ("full_transport", NO_LOG, {"stranger": True})],
            WITH_OUTPUTS,
            id="uncounted-full-transport-needs-no-log",
        ),
    ],
)
def test_transport_basis(db_session, links, expected) -> None:
    entry = _entry(db_session)
    transport = make_transport(db_session, species_entry=entry)
    for role, logged, options in map(_link, links):
        attach_transport_source_calculation(
            db_session,
            transport=transport,
            calculation=_calc(
                db_session, logged=logged, entry=_entry(db_session) if options.get("stranger") else entry
            ),
            role=TransportCalculationRole(role),
        )
    assert _one(db_session, SubmissionRecordType.transport, transport) is expected


@pytest.mark.parametrize("type_", list(CalculationType))
def test_transport_source_of_any_calculation_type_counts(db_session, type_) -> None:
    entry = _entry(db_session)
    transport = make_transport(db_session, species_entry=entry)
    attach_transport_source_calculation(
        db_session,
        transport=transport,
        calculation=_calc(db_session, logged=LOG, type=type_, entry=entry),
        role=TransportCalculationRole.full_transport,
    )
    assert _one(db_session, SubmissionRecordType.transport, transport) is WITH_OUTPUTS


# ---------------------------------------------------------------------------
# kinetics
# ---------------------------------------------------------------------------


class _Reaction:
    """R1 + R2 -> P1 with a transition state.

    ``participants`` names the sides whose structure participants are stored.
    ``reaction_entry`` builds the record on an existing entry instead.
    """

    def __init__(
        self, session, *, reactants=None, products=None, participants=("reactant", "product"), reaction_entry=None
    ):
        self.session = session
        self.reactants = reactants if reactants is not None else [_entry(session), _entry(session)]
        self.products = products if products is not None else [_entry(session)]
        if reaction_entry is not None:
            self.entry = reaction_entry
        else:
            reaction = make_chem_reaction(
                session,
                reactants=[entry.species for entry in self.reactants],
                products=[entry.species for entry in self.products],
            )
            self.entry = make_reaction_entry(
                session,
                reaction=reaction,
                reactant_entries=self.reactants if "reactant" in participants else [],
                product_entries=self.products if "product" in participants else [],
            )
        self.ts_entry = _ts_entry(session, self.entry)
        stranger = _entry(session)
        self.owners = {
            "ts_energy": (None, self.ts_entry),
            "freq": (None, self.ts_entry),
            "irc": (None, self.ts_entry),
            "r1": (self.reactants[0], None),
            "r2": (self.reactants[-1], None),
            "p1": (self.products[0], None),
            "stranger": (stranger, None),
            "second_ts": (None, _ts_entry(session, self.entry)),
            "other_ts": (None, _ts_entry(session, _reaction_entry(session, [stranger], [_entry(session)]))),
            "reverse_ts": (None, _ts_entry(session, _reaction_entry(session, self.products, self.reactants))),
        }

    def kinetics(self, links, *, network_kinetics_id=None):
        kinetics = make_kinetics(self.session, reaction_entry=self.entry, network_kinetics_id=network_kinetics_id)
        for role, owner, logged, options in ((*link[:3], link[3] if len(link) > 3 else {}) for link in links):
            entry, ts_entry = self.owners[owner]
            calc = _calc(
                self.session,
                logged=logged,
                type=options.get("type", _ROLE_TYPE[role]),
                energy=options.get("energy", STATED),
                entry=entry,
                ts_entry=ts_entry,
            )
            self.session.add(
                KineticsSourceCalculation(
                    kinetics_id=kinetics.id, calculation_id=calc.id, role=KineticsCalculationRole(role)
                )
            )
        self.session.flush()
        return kinetics


def _full(*, unlogged: str | None = None, without: str | None = None, **changed):
    """Every required link of ``_Reaction``; one may be dropped or left without a log.

    A keyword names a link and replaces its owner (``freq="other_ts"``) or its
    calculation type (``freq=CalculationType.sp``).
    """
    links = {
        "ts_energy": ("ts_energy", "ts_energy"),
        "freq": ("freq", "freq"),
        "r1": ("reactant_energy", "r1"),
        "r2": ("reactant_energy", "r2"),
        "p1": ("product_energy", "p1"),
    }
    out = []
    for name, (role, owner) in links.items():
        if name == without:
            continue
        change = changed.get(name)
        if isinstance(change, CalculationType):
            out.append((role, owner, name != unlogged, {"type": change}))
        else:
            out.append((role, change or owner, name != unlogged))
    return out


_KINETICS_CASES = [
    pytest.param([], NONE, id="no-links"),
    pytest.param(_full(), WITH_OUTPUTS, id="all-roles-logged"),
    pytest.param([(role, owner, NO_LOG) for role, owner, _ in _full()], CALCULATIONS, id="all-roles-no-logs"),
    pytest.param(_full(ts_energy="other_ts", freq="other_ts"), PARTIAL, id="ts-links-of-another-reaction"),
    pytest.param(_full(ts_energy="other_ts"), PARTIAL, id="ts-energy-of-another-reaction"),
    pytest.param(_full(freq="other_ts"), PARTIAL, id="ts-freq-of-another-reaction"),
    pytest.param(_full(ts_energy="r1", freq="r1"), PARTIAL, id="ts-links-owned-by-a-reactant"),
    pytest.param(_full(ts_energy="second_ts", freq="second_ts"), WITH_OUTPUTS, id="another-ts-entry-of-this-reaction"),
    pytest.param(_full(freq="second_ts"), PARTIAL, id="ts-energy-and-freq-of-different-ts-entries"),
    pytest.param(_full(ts_energy="second_ts"), PARTIAL, id="ts-freq-and-energy-of-different-ts-entries"),
    pytest.param(
        [*_full(), ("freq", "second_ts", LOG)], WITH_OUTPUTS, id="a-second-ts-entry-with-a-freq-only-changes-nothing"
    ),
    pytest.param(
        [*_full(freq="second_ts"), ("ts_energy", "second_ts", LOG)],
        WITH_OUTPUTS,
        id="one-ts-entry-with-both-beside-one-with-an-energy-only",
    ),
    pytest.param(
        [*_full(), ("ts_energy", "second_ts", NO_LOG)], CALCULATIONS, id="every-ts-energy-of-the-reaction-needs-a-log"
    ),
    pytest.param(_full(ts_energy="reverse_ts", freq="reverse_ts"), WITH_OUTPUTS, id="ts-entry-of-the-reverse-reaction"),
    pytest.param(_full(ts_energy=CalculationType.composite), WITH_OUTPUTS, id="composite-ts-energy"),
    pytest.param(_full(ts_energy=CalculationType.opt), PARTIAL, id="opt-as-ts-energy"),
    pytest.param(_full(freq=CalculationType.sp), PARTIAL, id="sp-as-ts-freq"),
    pytest.param(_full(r1=CalculationType.opt), PARTIAL, id="opt-as-reactant-energy"),
    pytest.param(_full(p1=CalculationType.freq), PARTIAL, id="freq-as-product-energy"),
    pytest.param(
        [*_full(), ("reactant_energy", "stranger", NO_LOG), ("ts_energy", "other_ts", NO_LOG)],
        WITH_OUTPUTS,
        id="uncounted-links-need-no-log",
    ),
    pytest.param(_full(without="ts_energy"), PARTIAL, id="missing-ts-energy"),
    pytest.param(_full(without="freq"), PARTIAL, id="missing-ts-freq"),
    pytest.param(_full(without="r1"), PARTIAL, id="missing-first-reactant-energy"),
    pytest.param(_full(without="r2"), PARTIAL, id="missing-second-reactant-energy"),
    pytest.param(_full(without="p1"), PARTIAL, id="missing-product-energy"),
    pytest.param(_full(unlogged="ts_energy"), CALCULATIONS, id="ts-energy-without-log"),
    pytest.param(_full(unlogged="freq"), CALCULATIONS, id="ts-freq-without-log"),
    pytest.param(_full(unlogged="r2"), CALCULATIONS, id="reactant-energy-without-log"),
    pytest.param(_full(unlogged="p1"), CALCULATIONS, id="product-energy-without-log"),
    pytest.param(
        [("reactant_energy", "r1", LOG), ("reactant_energy", "r2", LOG), ("product_energy", "p1", LOG)],
        PARTIAL,
        id="species-energies-only",
    ),
    pytest.param([("irc", "irc", LOG)], PARTIAL, id="irc-only"),
    pytest.param([*_full(), ("irc", "irc", NO_LOG)], WITH_OUTPUTS, id="irc-log-not-required"),
    pytest.param(
        [*_full(without="r2"), ("reactant_energy", "stranger", LOG)],
        PARTIAL,
        id="reactant-energy-of-another-species",
    ),
    pytest.param(
        [*_full(without="r2"), ("reactant_energy", "r1", LOG)],
        PARTIAL,
        id="two-energies-of-one-reactant",
    ),
]


@pytest.mark.parametrize(("links", "expected"), _KINETICS_CASES)
def test_kinetics_basis(db_session, links, expected) -> None:
    kinetics = _Reaction(db_session).kinetics(links)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is expected


def test_kinetics_one_energy_covers_a_species_named_twice(db_session) -> None:
    atom = _atom_entry(db_session)
    reaction = _Reaction(db_session, reactants=[atom, atom])
    kinetics = reaction.kinetics(_full(without="r2"))
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is WITH_OUTPUTS


@pytest.mark.parametrize("participants", [(), ("reactant",), ("product",)])
def test_kinetics_on_a_reaction_entry_missing_a_side_is_never_complete(db_session, participants) -> None:
    reaction = _Reaction(db_session, participants=participants)
    kinetics = reaction.kinetics(_full())
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is PARTIAL


def _sibling(session, entry):
    """Another entry of the same species."""
    return make_species_entry(session, entry.species, stereo_label=f"sibling-of-{entry.id}")


def _ts_of(session, reactants, products):
    """A transition-state entry of a new reaction entry ``reactants -> products``."""
    reaction = make_chem_reaction(
        session,
        reactants=[entry.species for entry in reactants],
        products=[entry.species for entry in products],
    )
    entry = make_reaction_entry(session, reaction=reaction, reactant_entries=reactants, product_entries=products)
    return _ts_entry(session, entry)


# The record is A + B -> C; each case is the reaction entry its transition state is of .
_TS_ENTRY_CASES = [
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a, b], [c]), WITH_OUTPUTS, id="A+B->C"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [b, a], [c]), WITH_OUTPUTS, id="B+A->C"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [c], [a, b]), WITH_OUTPUTS, id="C->A+B"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [c], [a]), PARTIAL, id="C->A"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [c], [a, b, d]), PARTIAL, id="C->A+B+D"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a], [c]), PARTIAL, id="A->C"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a, b, d], [c]), PARTIAL, id="A+B+D->C"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a, b], [d]), PARTIAL, id="A+B->D"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a, c], [b]), PARTIAL, id="A+C->B"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a], [b]), PARTIAL, id="A->B"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [_sibling(s, a), b], [c]), PARTIAL, id="another-entry-of-A"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [c], [_sibling(s, a), b]), PARTIAL, id="reverse-other-entry-of-A"),
    pytest.param(lambda s, a, b, c, d: _ts_of(s, [a, b], [_sibling(s, c)]), PARTIAL, id="another-entry-of-C"),
]


@pytest.mark.parametrize(("ts_entry_of", "expected"), _TS_ENTRY_CASES)
def test_kinetics_counts_a_transition_state_of_the_same_species_entries(db_session, ts_entry_of, expected) -> None:
    world = _Reaction(db_session)
    a, b, c, d = world.reactants[0], world.reactants[1], world.products[0], _entry(db_session)
    world.owners["case_ts"] = (None, ts_entry_of(db_session, a, b, c, d))
    kinetics = world.kinetics(_full(ts_energy="case_ts", freq="case_ts"))
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is expected


# The record is 2 A -> C, its reaction entry naming one entry of A twice.
@pytest.mark.parametrize(
    ("ts_entry_of", "expected"),
    [
        pytest.param(lambda s, a, c: _ts_of(s, [a, a], [c]), WITH_OUTPUTS, id="2A->C"),
        pytest.param(lambda s, a, c: _ts_of(s, [c], [a, a]), WITH_OUTPUTS, id="C->2A"),
        pytest.param(lambda s, a, c: _ts_of(s, [c], [a]), PARTIAL, id="C->A"),
        pytest.param(lambda s, a, c: _ts_of(s, [a], [c]), PARTIAL, id="A->C"),
        pytest.param(lambda s, a, c: _ts_of(s, [c], [a, a, a]), PARTIAL, id="C->3A"),
        pytest.param(lambda s, a, c: _ts_of(s, [c, c], [a, a]), PARTIAL, id="2C->2A"),
    ],
)
def test_kinetics_holds_a_transition_state_to_how_often_an_entry_is_named(db_session, ts_entry_of, expected) -> None:
    a, c = _entry(db_session), _entry(db_session)
    world = _Reaction(db_session, reactants=[a, a], products=[c])
    world.owners["case_ts"] = (None, ts_entry_of(db_session, a, c))
    kinetics = world.kinetics(_full(without="r2", ts_energy="case_ts", freq="case_ts"))
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is expected


# ---------------------------------------------------------------------------
# network solve
# ---------------------------------------------------------------------------

_CONVENTIONS = {
    "energy_zero_convention": EnergyZeroConvention.entrance_channel,
    "correction_convention": EnergyCorrectionConvention.electronic_plus_zpe,
}


class _Solve:
    """A well and a two-species state joined by one saddle-point channel."""

    #: Sources a complete solve cites, in the order ``build`` reads them.
    COMPLETE = ("well", "pair_first", "pair_second", "barrier", "well_freq", "barrier_freq")

    def __init__(self, session, *, kind=NetworkSolveKind.computed, dimer=False):
        self.session = session
        self.well_entry, self.first, self.second = _entry(session), _entry(session), _entry(session)
        self.reaction_entry = _reaction_entry(session, [self.well_entry], [self.first, self.second])
        self.ts_entry = _ts_entry(session, self.reaction_entry)
        network = make_network(session, name=None)
        self.well = make_network_state(
            session, network=network, kind=NetworkStateKind.well, composition_hash=f"well-{self.well_entry.id}"
        )
        self.pair = make_network_state(
            session, network=network, kind=NetworkStateKind.bimolecular, composition_hash=f"pair-{self.first.id}"
        )
        attach_network_state_participant(session, state=self.well, species_entry=self.well_entry)
        # ``dimer``: the second state is one species taken twice.
        attach_network_state_participant(
            session, state=self.pair, species_entry=self.first, stoichiometry=2 if dimer else 1
        )
        if not dimer:
            attach_network_state_participant(session, state=self.pair, species_entry=self.second)
        self.network = network
        self.channel = make_network_channel(session, network=network, source_state=self.well, sink_state=self.pair)
        literature_id = make_literature(session).id if kind is NetworkSolveKind.reported else None
        self.solve = make_network_solve(session, network=network, kind=kind, literature_id=literature_id)

    def build(
        self,
        sources,
        *,
        unlogged=(),
        states=("well", "pair"),
        barrier=True,
        pair_direct=False,
        zpe=None,
        owners=None,
        types=None,
        extra=(),
        path=None,
        convention=None,
        no_energy=None,
    ):
        """Store the state energies and barrier, citing each name in ``sources``.

        ``path`` stores a micro-reaction of the channel: ``saddle`` names the
        barrier's transition state, ``other_saddle`` another one, ``barrierless``
        none. ``no_energy`` maps a source to ``NULL_ENERGY`` or ``NO_RESULT``. ``convention`` replaces the correction convention of every energy
        and barrier.

        ``owners`` and ``types`` replace the owner or calculation type of a named
        source. ``extra`` adds ``second_well`` (a well with a sourced energy and
        no frequency of its own), ``empty_state`` (a state with an unsourced
        energy and no participants), ``state_without_energy`` (a state of the
        network the solve states no energy for) or ``stray_freq`` (an unlogged
        ``well_freq`` of a species outside the network).
        """
        session = self.session
        owners = owners or {}
        types = types or {}
        conventions = {**_CONVENTIONS, **({"correction_convention": convention} if convention else {})}
        if path is not None:
            named = {
                "saddle": self.ts_entry,
                "other_saddle": _ts_entry(session, self.reaction_entry),
                "barrierless": None,
            }[path]
            session.add(
                NetworkChannelMicroReaction(
                    channel_id=self.channel.id,
                    reaction_entry_id=self.reaction_entry.id,
                    transition_state_entry_id=named.id if named is not None else None,
                )
            )

        def calc(name, *, type=CalculationType.sp, entry=None, ts_entry=None):
            who = owners.get(name)
            if who == "stranger":
                entry, ts_entry = _entry(session), None
            elif who == "fragment":
                entry, ts_entry = self.first, None
            elif who == "well":
                entry, ts_entry = self.well_entry, None
            elif who == "other_ts":
                entry, ts_entry = None, _ts_entry(session, self.reaction_entry)
            return _calc(
                session,
                logged=name not in unlogged,
                type=types.get(name, type),
                energy=(no_energy or {}).get(name, STATED),
                entry=entry,
                ts_entry=ts_entry,
            )

        if "well" in states:
            session.add(
                NetworkSolveStateEnergy(
                    solve_id=self.solve.id,
                    state_id=self.well.id,
                    energy_kj_mol=-30.0,
                    source_calculation_id=calc("well", entry=self.well_entry).id if "well" in sources else None,
                    **conventions,
                )
            )
        if "pair" in states:
            direct = calc("pair_first", entry=self.first).id if pair_direct and "pair_first" in sources else None
            session.add(
                NetworkSolveStateEnergy(
                    solve_id=self.solve.id,
                    state_id=self.pair.id,
                    energy_kj_mol=0.0,
                    source_calculation_id=direct,
                    **conventions,
                )
            )
            session.flush()
            if not pair_direct:
                for name, entry in (("pair_first", self.first), ("pair_second", self.second)):
                    if name in sources:
                        session.add(
                            NetworkSolveStateEnergySource(
                                solve_id=self.solve.id,
                                state_id=self.pair.id,
                                species_entry_id=entry.id,
                                calculation_id=calc(name, entry=entry).id,
                                zpe_calculation_id=(
                                    _calc(session, logged=zpe, type=CalculationType.freq, entry=entry).id
                                    if zpe is not None
                                    else None
                                ),
                            )
                        )
        if barrier:
            session.add(
                NetworkSolveChannelBarrier(
                    solve_id=self.solve.id,
                    channel_id=self.channel.id,
                    reaction_entry_id=self.reaction_entry.id,
                    transition_state_entry_id=self.ts_entry.id,
                    forward_barrier_kj_mol=100.0,
                    reverse_barrier_kj_mol=70.0,
                    source_calculation_id=calc("barrier", ts_entry=self.ts_entry).id if "barrier" in sources else None,
                    **conventions,
                )
            )
        role_owner = {
            "well_freq": (CalculationType.freq, self.well_entry, None),
            "barrier_freq": (CalculationType.freq, None, self.ts_entry),
            "master_equation_run": (CalculationType.sp, self.well_entry, None),
        }
        for name, (type_, entry, ts_entry) in role_owner.items():
            if name in sources:
                attach_network_solve_source_calculation(
                    session,
                    solve=self.solve,
                    calculation=calc(name, type=type_, entry=entry, ts_entry=ts_entry),
                    role=NetworkSolveCalculationRole(name),
                )
        if "second_well" in extra:
            entry = _entry(session)
            state = make_network_state(
                session, network=self.network, kind=NetworkStateKind.well, composition_hash=f"well-{entry.id}"
            )
            attach_network_state_participant(session, state=state, species_entry=entry)
            session.add(
                NetworkSolveStateEnergy(
                    solve_id=self.solve.id,
                    state_id=state.id,
                    energy_kj_mol=-10.0,
                    source_calculation_id=_calc(session, logged=LOG, entry=entry).id,
                    **_CONVENTIONS,
                )
            )
        if "empty_state" in extra:
            state = make_network_state(
                session,
                network=self.network,
                kind=NetworkStateKind.bimolecular,
                composition_hash=f"empty-{self.solve.id}",
            )
            session.add(
                NetworkSolveStateEnergy(solve_id=self.solve.id, state_id=state.id, energy_kj_mol=5.0, **_CONVENTIONS)
            )
        if "state_without_energy" in extra:
            entry = _entry(session)
            state = make_network_state(
                session, network=self.network, kind=NetworkStateKind.bimolecular, composition_hash=f"bare-{entry.id}"
            )
            attach_network_state_participant(session, state=state, species_entry=entry)
        if "stray_freq" in extra:
            attach_network_solve_source_calculation(
                session,
                solve=self.solve,
                calculation=_calc(session, logged=NO_LOG, type=CalculationType.freq, entry=_entry(session)),
                role=NetworkSolveCalculationRole.well_freq,
            )
        session.flush()
        return self.solve


def _complete(*, without: str | None = None):
    return tuple(name for name in _Solve.COMPLETE if name != without)


_SOLVE_CASES = [
    pytest.param({"sources": ()}, NONE, id="nothing-cited"),
    pytest.param({"sources": _complete()}, WITH_OUTPUTS, id="everything-cited-and-logged"),
    pytest.param({"sources": _complete(), "unlogged": _Solve.COMPLETE}, CALCULATIONS, id="everything-cited-no-logs"),
    pytest.param({"sources": _complete(without="well")}, PARTIAL, id="well-energy-unsourced"),
    pytest.param({"sources": _complete(without="pair_second")}, PARTIAL, id="one-participant-unsourced"),
    pytest.param({"sources": _complete(without="barrier")}, PARTIAL, id="barrier-unsourced"),
    pytest.param({"sources": _complete(without="well_freq")}, PARTIAL, id="missing-well-freq"),
    pytest.param({"sources": _complete(without="barrier_freq")}, PARTIAL, id="missing-barrier-freq"),
    pytest.param({"sources": _complete(), "unlogged": ("well",)}, CALCULATIONS, id="well-energy-without-log"),
    pytest.param({"sources": _complete(), "unlogged": ("pair_second",)}, CALCULATIONS, id="participant-without-log"),
    pytest.param({"sources": _complete(), "unlogged": ("barrier",)}, CALCULATIONS, id="barrier-without-log"),
    pytest.param({"sources": _complete(), "unlogged": ("well_freq",)}, CALCULATIONS, id="well-freq-without-log"),
    pytest.param({"sources": _complete(), "unlogged": ("barrier_freq",)}, CALCULATIONS, id="barrier-freq-without-log"),
    pytest.param({"sources": _complete(), "pair_direct": True}, PARTIAL, id="pair-energy-sourced-directly"),
    pytest.param({"sources": _complete(), "owners": {"well": "stranger"}}, PARTIAL, id="well-energy-of-an-outsider"),
    pytest.param(
        {"sources": _complete(), "owners": {"pair_second": "stranger"}}, PARTIAL, id="participant-energy-of-an-outsider"
    ),
    pytest.param(
        {"sources": _complete(), "owners": {"pair_second": "fragment"}},
        PARTIAL,
        id="participant-energy-of-the-other-fragment",
    ),
    pytest.param({"sources": _complete(), "owners": {"barrier": "other_ts"}}, PARTIAL, id="barrier-of-another-ts"),
    pytest.param({"sources": _complete(), "owners": {"barrier": "well"}}, PARTIAL, id="barrier-owned-by-a-species"),
    pytest.param({"sources": _complete(), "owners": {"well_freq": "fragment"}}, PARTIAL, id="well-freq-of-a-fragment"),
    pytest.param({"sources": _complete(), "owners": {"well_freq": "stranger"}}, PARTIAL, id="well-freq-of-an-outsider"),
    pytest.param(
        {"sources": _complete(), "owners": {"barrier_freq": "other_ts"}}, PARTIAL, id="barrier-freq-of-another-ts"
    ),
    pytest.param(
        {"sources": _complete(), "owners": {"barrier_freq": "well"}}, PARTIAL, id="barrier-freq-owned-by-a-species"
    ),
    pytest.param(
        {"sources": _complete(), "types": {"well_freq": CalculationType.sp}}, PARTIAL, id="sp-as-well-freq"
    ),
    pytest.param(
        {"sources": _complete(), "types": {"barrier_freq": CalculationType.opt}}, PARTIAL, id="opt-as-barrier-freq"
    ),
    pytest.param({"sources": _complete(), "extra": ("second_well",)}, PARTIAL, id="second-well-without-its-freq"),
    pytest.param({"sources": _complete(), "extra": ("empty_state",)}, PARTIAL, id="state-without-participants"),
    pytest.param({"sources": _complete(), "extra": ("stray_freq",)}, WITH_OUTPUTS, id="uncounted-freq-needs-no-log"),
    pytest.param(
        {"sources": ("master_equation_run",), "states": (), "barrier": False},
        PARTIAL,
        id="no-state-energies-and-no-barrier",
    ),
    pytest.param({"sources": _complete(), "zpe": NO_LOG}, WITH_OUTPUTS, id="zpe-log-not-required"),
    pytest.param(
        {"sources": (*_complete(), "master_equation_run"), "unlogged": ("master_equation_run",)},
        WITH_OUTPUTS,
        id="master-equation-log-not-required",
    ),
    pytest.param({"sources": ("master_equation_run",)}, PARTIAL, id="master-equation-run-only"),
    pytest.param(
        {"sources": _complete(without="barrier_freq"), "barrier": False},
        WITH_OUTPUTS,
        id="no-barrier-needs-no-barrier-freq",
    ),
    pytest.param({"sources": ("well_freq", "barrier_freq"), "states": ()}, PARTIAL, id="no-state-energies"),
    pytest.param(
        {"sources": ("well", "well_freq", "barrier", "barrier_freq"), "states": ("well",)},
        PARTIAL,
        id="energy-for-the-well-only",
    ),
    pytest.param(
        {"sources": ("pair_first", "pair_second", "barrier", "barrier_freq"), "states": ("pair",)},
        PARTIAL,
        id="energy-for-the-bimolecular-state-only",
    ),
    pytest.param(
        {"sources": _complete(), "extra": ("state_without_energy",)}, PARTIAL, id="network-state-without-energy"
    ),
    pytest.param({"sources": _complete(), "path": "saddle"}, WITH_OUTPUTS, id="saddle-path-with-its-barrier"),
    pytest.param(
        {"sources": _complete(without="barrier_freq"), "barrier": False, "path": "saddle"},
        PARTIAL,
        id="every-state-sourced-but-the-saddle-path-has-no-barrier",
    ),
    pytest.param(
        {"sources": _complete(), "path": "other_saddle"}, PARTIAL, id="barrier-of-another-ts-than-the-path-names"
    ),
    pytest.param(
        {"sources": _complete(without="barrier_freq"), "barrier": False, "path": "barrierless"},
        WITH_OUTPUTS,
        id="barrierless-path-needs-no-barrier",
    ),
    *(
        pytest.param({"sources": _complete(), "types": {name: type_}}, expected, id=f"{type_.value}-as-{name}-energy")
        for name in ("well", "pair_second", "barrier")
        for type_, expected in (
            (CalculationType.sp, WITH_OUTPUTS),
            (CalculationType.opt, WITH_OUTPUTS),
            (CalculationType.composite, WITH_OUTPUTS),
            (CalculationType.freq, WITH_OUTPUTS),
            (CalculationType.irc, PARTIAL),
            (CalculationType.scan, PARTIAL),
            (CalculationType.path_search, PARTIAL),
            (CalculationType.conf, PARTIAL),
        )
    ),
    *(
        pytest.param(
            {"sources": _complete(), "types": {name: type_}, "convention": EnergyCorrectionConvention.electronic_only},
            expected,
            id=f"{type_.value}-as-{name}-electronic-energy",
        )
        for name in ("well", "pair_second", "barrier")
        for type_, expected in (
            (CalculationType.sp, WITH_OUTPUTS),
            (CalculationType.opt, WITH_OUTPUTS),
            (CalculationType.composite, WITH_OUTPUTS),
            (CalculationType.freq, PARTIAL),
            (CalculationType.scan, PARTIAL),
        )
    ),
]


@pytest.mark.parametrize(("build", "expected"), _SOLVE_CASES)
def test_network_solve_basis(db_session, build, expected) -> None:
    solve = _Solve(db_session).build(**build)
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is expected


@pytest.mark.parametrize(
    ("unlogged", "expected"),
    [((), WITH_OUTPUTS), (("pair_first",), CALCULATIONS)],
)
def test_one_species_taken_twice_is_sourced_by_its_one_calculation(db_session, unlogged, expected) -> None:
    solve = _Solve(db_session, dimer=True).build(_complete(without="pair_second"), pair_direct=True, unlogged=unlogged)
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is expected


@pytest.mark.parametrize(
    ("convention", "expected"),
    [
        (EnergyCorrectionConvention.electronic_only, {"sp", "opt", "composite"}),
        (EnergyCorrectionConvention.electronic_plus_zpe, {"sp", "opt", "freq", "composite"}),
        (EnergyCorrectionConvention.atom_and_bond_corrected, {"sp", "opt", "freq", "composite"}),
        (EnergyCorrectionConvention.thermal_enthalpy_298k, {"sp", "opt", "freq", "composite"}),
        (EnergyCorrectionConvention.other, {"sp", "opt", "freq", "composite"}),
    ],
)
def test_energy_source_types_the_upload_route_accepts(convention, expected) -> None:
    assert {type_.value for type_ in accepted_energy_source_types(convention)} == expected


def test_a_solve_of_a_network_without_states_is_never_complete(db_session) -> None:
    solve = make_network_solve(
        db_session, network=make_network(db_session, name=None), kind=NetworkSolveKind.computed, literature_id=None
    )
    attach_network_solve_source_calculation(
        db_session,
        solve=solve,
        calculation=_calc(db_session, logged=LOG, entry=_entry(db_session)),
        role=NetworkSolveCalculationRole.master_equation_run,
    )
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is PARTIAL


def test_reported_network_solve_is_none_whatever_it_cites(db_session) -> None:
    solve = _Solve(db_session, kind=NetworkSolveKind.reported).build(_complete())
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is NONE


# ---------------------------------------------------------------------------
# kinetics through a network fit
# ---------------------------------------------------------------------------


def _fit(session, solve_world):
    return make_network_kinetics(
        session,
        channel=solve_world.channel,
        solve=solve_world.solve,
        model_kind=NetworkKineticsModelKind.chebyshev,
    )


def _channel_reaction(session, world, reaction_entry) -> None:
    session.add(NetworkChannelMicroReaction(channel_id=world.channel.id, reaction_entry_id=reaction_entry.id))
    session.flush()


def _on_channel(session, world):
    """A kinetics world on the reaction entry the solve's channel is made of."""
    _channel_reaction(session, world, world.reaction_entry)
    return _Reaction(
        session,
        reactants=[world.well_entry],
        products=[world.first, world.second],
        reaction_entry=world.reaction_entry,
    )


@pytest.mark.parametrize(
    ("solve_build", "solve_kind", "own_links", "expected"),
    [
        pytest.param({"sources": _complete()}, NetworkSolveKind.computed, [], WITH_OUTPUTS, id="logged-solve"),
        pytest.param(
            {"sources": _complete(), "unlogged": ("barrier",)},
            NetworkSolveKind.computed,
            [],
            CALCULATIONS,
            id="solve-without-one-log",
        ),
        pytest.param(
            {"sources": _complete(without="well_freq")}, NetworkSolveKind.computed, [], PARTIAL, id="partial-solve"
        ),
        pytest.param({"sources": _complete()}, NetworkSolveKind.reported, [], NONE, id="reported-solve"),
        pytest.param(
            {"sources": _complete()},
            NetworkSolveKind.reported,
            [("reactant_energy", "r1", LOG)],
            PARTIAL,
            id="reported-solve-own-partial-links",
        ),
        pytest.param(
            {"sources": _complete(without="well_freq")},
            NetworkSolveKind.computed,
            [(role, owner, NO_LOG) for role, owner, _ in _full(r2="p1")],
            PARTIAL,
            id="own-partial-links-and-a-partial-solve",
        ),
    ],
)
def test_kinetics_takes_the_basis_of_the_solve_of_its_own_reaction(
    db_session, solve_build, solve_kind, own_links, expected
) -> None:
    world = _Solve(db_session, kind=solve_kind)
    world.build(**solve_build)
    reaction = _on_channel(db_session, world)
    kinetics = reaction.kinetics(own_links, network_kinetics_id=_fit(db_session, world).id)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is expected


def test_kinetics_own_links_stronger_than_its_solve(db_session) -> None:
    world = _Solve(db_session)
    world.build(_complete(without="well_freq"))
    reaction = _on_channel(db_session, world)
    links = [
        ("ts_energy", "ts_energy", NO_LOG),
        ("freq", "freq", NO_LOG),
        ("reactant_energy", "r1", NO_LOG),
        ("product_energy", "p1", NO_LOG),
        ("product_energy", "r2", NO_LOG),
    ]
    reaction.owners["r2"] = (world.second, None)
    kinetics = reaction.kinetics(links, network_kinetics_id=_fit(db_session, world).id)
    assert _one(db_session, SubmissionRecordType.network_solve, world.solve) is PARTIAL
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is CALCULATIONS


def test_kinetics_takes_nothing_from_a_fit_of_another_reaction(db_session) -> None:
    world = _Solve(db_session)
    world.build(_complete())
    _channel_reaction(db_session, world, world.reaction_entry)
    fit = _fit(db_session, world)
    assert _one(db_session, SubmissionRecordType.network_solve, world.solve) is WITH_OUTPUTS

    unrelated = _Reaction(db_session)
    bare = unrelated.kinetics([], network_kinetics_id=fit.id)
    linked = unrelated.kinetics([("reactant_energy", "r1", LOG)], network_kinetics_id=fit.id)
    assert _one(db_session, SubmissionRecordType.kinetics, bare) is NONE
    assert _one(db_session, SubmissionRecordType.kinetics, linked) is PARTIAL


def test_kinetics_takes_nothing_from_a_channel_without_micro_reactions(db_session) -> None:
    world = _Solve(db_session)
    world.build(_complete())
    reaction = _Reaction(
        db_session,
        reactants=[world.well_entry],
        products=[world.first, world.second],
        reaction_entry=world.reaction_entry,
    )
    kinetics = reaction.kinetics([], network_kinetics_id=_fit(db_session, world).id)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is NONE


def test_kinetics_on_another_entry_of_the_channel_reaction_takes_the_solve(db_session) -> None:
    world = _Solve(db_session)
    world.build(_complete())
    _channel_reaction(db_session, world, world.reaction_entry)
    sibling = make_reaction_entry(
        db_session,
        reaction=world.reaction_entry.reaction,
        reactant_entries=[world.well_entry],
        product_entries=[world.first, world.second],
    )
    kinetics = make_kinetics(db_session, reaction_entry=sibling, network_kinetics_id=_fit(db_session, world).id)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is WITH_OUTPUTS


# ---------------------------------------------------------------------------
# derive_basis itself
# ---------------------------------------------------------------------------


def test_only_an_output_log_counts_as_an_output(db_session) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    for role in (StatmechCalculationRole.sp, StatmechCalculationRole.freq):
        calc = _calc(db_session, logged=NO_LOG, type=_ROLE_TYPE[role.value], entry=entry)
        for kind in (ArtifactKind.input, ArtifactKind.checkpoint, ArtifactKind.ancillary):
            attach_artifact(db_session, calculation=calc, kind=kind, filename=f"{kind.value}.dat")
        attach_statmech_source_calculation(db_session, statmech=statmech, calculation=calc, role=role)
    assert _one(db_session, SubmissionRecordType.statmech, statmech) is CALCULATIONS


def test_a_batch_is_one_statement_and_answers_every_existing_id(db_session) -> None:
    entry = _entry(db_session)
    bare = make_statmech(db_session, species_entry=entry)
    partial = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, partial, [("sp", LOG)], entry=entry)
    backed = make_statmech(db_session, species_entry=entry)
    _link_statmech(db_session, backed, [("sp", LOG), ("freq", LOG)], entry=entry)
    missing = backed.id + 10_000_000

    statements: list[str] = []
    connection = db_session.connection()

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        derived = derive_basis(
            db_session, SubmissionRecordType.statmech, [bare.id, partial.id, backed.id, backed.id, missing]
        )
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert derived == {bare.id: NONE, partial.id: PARTIAL, backed.id: WITH_OUTPUTS}
    assert len(statements) == 1


def test_no_ids_runs_no_statement(db_session) -> None:
    assert derive_basis(db_session, SubmissionRecordType.thermo, []) == {}


@pytest.mark.parametrize(
    "record_type",
    [
        SubmissionRecordType.calculation,
        SubmissionRecordType.species_entry,
        SubmissionRecordType.network,
        SubmissionRecordType.conformer_group,
    ],
)
def test_a_record_type_without_a_basis_is_refused(db_session, record_type) -> None:
    with pytest.raises(ValueError, match="carry no evidence basis"):
        derive_basis(db_session, record_type, [1])


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (NONE, PARTIAL, PARTIAL),
        (PARTIAL, CALCULATIONS, CALCULATIONS),
        (WITH_OUTPUTS, CALCULATIONS, WITH_OUTPUTS),
        (NONE, NONE, NONE),
    ],
)
def test_stronger_basis(first, second, expected) -> None:
    assert stronger_basis(first, second) is expected
    assert stronger_basis(second, first) is expected


# ---------------------------------------------------------------------------
# a calculation counts as an energy only when it states one
# ---------------------------------------------------------------------------

_ENERGY_TYPES = [CalculationType.sp, CalculationType.opt, CalculationType.composite]
_NO_ENERGY = [NULL_ENERGY, NO_RESULT]


@pytest.mark.parametrize("state", _NO_ENERGY, ids=["result-without-value", "no-result"])
@pytest.mark.parametrize("type_", _ENERGY_TYPES, ids=lambda t: t.value)
@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_a_single_point_without_an_energy_is_not_an_energy_source(db_session, record, type_, state) -> None:
    entry = _entry(db_session)
    links = [("sp", LOG, {"type": type_, "energy": state}), ("freq", LOG)]
    if record == "statmech":
        product = make_statmech(db_session, species_entry=entry)
        _link_statmech(db_session, product, links, entry=entry)
    else:
        product = make_thermo_scalar(db_session, species_entry=entry)
        _link_thermo(db_session, product, links, entry)
    assert _one(db_session, SubmissionRecordType[record], product) is PARTIAL


@pytest.mark.parametrize("state", _NO_ENERGY, ids=["result-without-value", "no-result"])
@pytest.mark.parametrize("name", ["ts_energy", "r1", "p1"])
@pytest.mark.parametrize("type_", [CalculationType.sp, CalculationType.composite], ids=lambda t: t.value)
def test_a_kinetics_energy_without_a_value_is_not_an_energy_source(db_session, name, type_, state) -> None:
    links = [
        (role, owner, LOG, {"type": type_, "energy": state} if label == name else {})
        for label, (role, owner) in {
            "ts_energy": ("ts_energy", "ts_energy"),
            "freq": ("freq", "freq"),
            "r1": ("reactant_energy", "r1"),
            "r2": ("reactant_energy", "r2"),
            "p1": ("product_energy", "p1"),
        }.items()
    ]
    kinetics = _Reaction(db_session).kinetics(links)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is PARTIAL


@pytest.mark.parametrize("state", _NO_ENERGY, ids=["result-without-value", "no-result"])
@pytest.mark.parametrize("name", ["well", "pair_second", "barrier"])
@pytest.mark.parametrize("type_", _ENERGY_TYPES, ids=lambda t: t.value)
def test_a_network_energy_without_a_value_is_not_an_energy_source(db_session, name, type_, state) -> None:
    solve = _Solve(db_session).build(_complete(), types={name: type_}, no_energy={name: state})
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is PARTIAL


@pytest.mark.parametrize("name", ["well", "pair_second", "barrier"])
@pytest.mark.parametrize(
    ("convention", "basis"),
    [
        (EnergyCorrectionConvention.electronic_only, PARTIAL),
        (EnergyCorrectionConvention.electronic_plus_zpe, WITH_OUTPUTS),
        (EnergyCorrectionConvention.atom_and_bond_corrected, WITH_OUTPUTS),
    ],
    ids=["electronic_only", "electronic_plus_zpe", "atom_and_bond_corrected"],
)
def test_a_composite_holding_only_its_zero_point_energy_sources_every_convention_but_electronic_only(
    db_session, name, convention, basis
) -> None:
    solve = _Solve(db_session).build(
        _complete(), types={name: CalculationType.composite}, convention=convention
    )
    db_session.execute(
        text("UPDATE calc_composite_result SET electronic_energy_hartree = NULL, e0_hartree = -1.0")
    )
    db_session.expire_all()

    assert _one(db_session, SubmissionRecordType.network_solve, solve) is basis


def test_a_composite_states_an_energy_in_either_of_its_two_fields(db_session) -> None:
    entry = _entry(db_session)
    for field in ("electronic_energy_hartree", "e0_hartree"):
        calc = _calc(db_session, logged=LOG, type=CalculationType.composite, entry=entry, energy=NO_RESULT)
        db_session.add(
            CalculationCompositeResult(calculation_id=calc.id, assembly=CompositeAssembly.program_run, **{field: -2.0})
        )
        statmech = make_statmech(db_session, species_entry=entry)
        attach_statmech_source_calculation(
            db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.composite
        )
        _link_statmech(db_session, statmech, [("freq", LOG)], entry=entry)
        assert _one(db_session, SubmissionRecordType.statmech, statmech) is WITH_OUTPUTS


# ---------------------------------------------------------------------------
# an assembled composite is logged only when its recipe is bound and every slot is filled
# ---------------------------------------------------------------------------


def _with_composite(db_session, record, composite, entry):
    freq = _calc(db_session, logged=LOG, type=CalculationType.freq, entry=entry)
    if record == "statmech":
        product = make_statmech(db_session, species_entry=entry)
        attach_statmech_source_calculation(
            db_session, statmech=product, calculation=composite, role=StatmechCalculationRole.composite
        )
        attach_statmech_source_calculation(
            db_session, statmech=product, calculation=freq, role=StatmechCalculationRole.freq
        )
    else:
        product = make_thermo_scalar(db_session, species_entry=entry)
        attach_thermo_source_calculation(
            db_session, thermo=product, calculation=composite, role=ThermoCalculationRole.composite
        )
        attach_thermo_source_calculation(db_session, thermo=product, calculation=freq, role=ThermoCalculationRole.freq)
    return _one(db_session, SubmissionRecordType[record], product)


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_assembled_composite_with_an_unfilled_slot_is_not_logged(db_session, record) -> None:
    entry = _entry(db_session)
    composite = _composite(
        db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(LOG,), scheme_terms=2
    )
    assert _with_composite(db_session, record, composite, entry) is CALCULATIONS


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_assembled_composite_with_every_slot_filled_is_logged(db_session, record) -> None:
    entry = _entry(db_session)
    composite = _composite(
        db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(LOG, LOG), scheme_terms=2
    )
    assert _with_composite(db_session, record, composite, entry) is WITH_OUTPUTS


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_assembled_composite_without_a_bound_scheme_is_not_logged(db_session, record) -> None:
    entry = _entry(db_session)
    composite = _composite(
        db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(LOG, LOG), scheme_terms=0
    )
    assert _with_composite(db_session, record, composite, entry) is CALCULATIONS


def test_an_input_that_fills_a_slot_of_the_wrong_term_leaves_the_scheme_slot_unfilled(db_session) -> None:
    entry = _entry(db_session)
    composite = _composite(
        db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(LOG,), scheme_terms=1
    )
    db_session.execute(
        text("UPDATE calc_composite_input SET term_position = 5 WHERE calculation_id = :id"),
        {"id": composite.id},
    )
    assert _with_composite(db_session, "statmech", composite, entry) is CALCULATIONS


# ---------------------------------------------------------------------------
# every conformer a record names needs its own energy and frequencies
# ---------------------------------------------------------------------------


def _basin(session, entry):
    """A conformer group of the entry and one observation of it."""
    group = make_conformer_group(session, entry)
    return group, make_conformer_observation(session, conformer_group=group)


def _record_with(db_session, record, entry, calcs):
    """``calcs`` is ``(role, observation or None)``; every calculation is logged and states its energy."""
    if record == "statmech":
        product = make_statmech(db_session, species_entry=entry)
        attach = attach_statmech_source_calculation
        key, roles = "statmech", StatmechCalculationRole
    else:
        product = make_thermo_scalar(db_session, species_entry=entry)
        attach = attach_thermo_source_calculation
        key, roles = "thermo", ThermoCalculationRole
    for role, observation in calcs:
        calc = _calc(
            db_session,
            logged=LOG,
            type=CalculationType.freq if role == "freq" else CalculationType.sp,
            entry=entry,
            observation=observation,
        )
        attach(db_session, **{key: product}, calculation=calc, role=roles(role))
    return _one(db_session, SubmissionRecordType[record], product)


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_each_conformer_the_record_names_needs_its_own_energy(db_session, record) -> None:
    entry = _entry(db_session)
    (_, a), (_, b) = _basin(db_session, entry), _basin(db_session, entry)
    assert _record_with(db_session, record, entry, [("freq", a), ("freq", b), ("sp", a)]) is PARTIAL


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_each_conformer_the_record_names_needs_its_own_frequencies(db_session, record) -> None:
    entry = _entry(db_session)
    (_, a), (_, b) = _basin(db_session, entry), _basin(db_session, entry)
    assert _record_with(db_session, record, entry, [("sp", a), ("sp", b), ("freq", a)]) is PARTIAL


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_conformers_with_their_own_energy_and_frequencies_are_complete(db_session, record) -> None:
    entry = _entry(db_session)
    (_, a), (_, b) = _basin(db_session, entry), _basin(db_session, entry)
    calcs = [("sp", a), ("freq", a), ("sp", b), ("freq", b)]
    assert _record_with(db_session, record, entry, calcs) is WITH_OUTPUTS


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_energy_without_a_basin_covers_no_basin_of_two(db_session, record) -> None:
    entry = _entry(db_session)
    (_, a), (_, b) = _basin(db_session, entry), _basin(db_session, entry)
    assert _record_with(db_session, record, entry, [("sp", None), ("freq", a), ("freq", b)]) is PARTIAL


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_an_energy_without_a_basin_covers_a_single_basin_record(db_session, record) -> None:
    entry = _entry(db_session)
    a = _basin(db_session, entry)[1]
    assert _record_with(db_session, record, entry, [("sp", None), ("freq", a)]) is WITH_OUTPUTS


@pytest.mark.parametrize("record", ["statmech", "thermo"])
def test_two_observations_of_one_basin_are_one_conformer(db_session, record) -> None:
    entry = _entry(db_session)
    group, first = _basin(db_session, entry)
    second = make_conformer_observation(db_session, conformer_group=group)
    assert _record_with(db_session, record, entry, [("sp", first), ("freq", second)]) is WITH_OUTPUTS


def test_a_calculation_that_is_not_counted_names_no_conformer(db_session) -> None:
    entry = _entry(db_session)
    a = _basin(db_session, entry)[1]
    other = _entry(db_session)
    stranger = _basin(db_session, other)[1]
    calcs = [("sp", a), ("freq", a)]
    entry_record = make_statmech(db_session, species_entry=entry)
    for role, observation in calcs:
        attach_statmech_source_calculation(
            db_session,
            statmech=entry_record,
            calculation=_calc(
                db_session,
                logged=LOG,
                type=CalculationType.freq if role == "freq" else CalculationType.sp,
                entry=entry,
                observation=observation,
            ),
            role=StatmechCalculationRole(role),
        )
    attach_statmech_source_calculation(
        db_session,
        statmech=entry_record,
        calculation=_calc(db_session, logged=LOG, type=CalculationType.freq, entry=other, observation=stranger),
        role=StatmechCalculationRole.freq,
    )
    assert _one(db_session, SubmissionRecordType.statmech, entry_record) is WITH_OUTPUTS

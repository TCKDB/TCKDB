"""Truth tables for the evidence basis of each product record type.

Every expectation is a literal; none is computed by the code under test.
A link is written as ``(role, logged)``: ``logged`` attaches an
``output_log`` artifact to that link's calculation.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event

from app.db.models.common import (
    ArtifactKind,
    CalculationType,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    EvidenceBasis,
    KineticsCalculationRole,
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
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.network_pdep import (
    NetworkSolveChannelBarrier,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
)
from app.db.models.statmech import Statmech
from app.services.evidence_basis import derive_basis, stronger_basis
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_network_solve_source_calculation,
    attach_network_state_participant,
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_literature,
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

WITH_OUTPUTS = EvidenceBasis.calculations_with_outputs
CALCULATIONS = EvidenceBasis.calculations
PARTIAL = EvidenceBasis.partial_calculations
NONE = EvidenceBasis.none

LOG = True
NO_LOG = False


def _entry(session, *, smiles: str | None = None, multiplicity: int = 1):
    return make_species_entry(session, make_species(session, smiles=smiles, multiplicity=multiplicity))


def _atom_entry(session):
    return _entry(session, smiles="[H]", multiplicity=2)


def _calc(session, *, logged: bool, type=CalculationType.sp, entry=None, ts_entry=None):
    calc = make_calculation(
        session,
        type=type,
        species_entry_id=entry.id if entry is not None else None,
        transition_state_entry_id=ts_entry.id if ts_entry is not None else None,
    )
    if logged:
        attach_artifact(session, calculation=calc)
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
]


def _link_statmech(session, statmech, links, *, entry=None, ts_entry=None):
    for role, logged in links:
        attach_statmech_source_calculation(
            session,
            statmech=statmech,
            calculation=_calc(session, logged=logged, entry=entry, ts_entry=ts_entry),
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


# ---------------------------------------------------------------------------
# thermo
# ---------------------------------------------------------------------------


def _link_thermo(session, thermo, links, entry):
    for role, logged in links:
        attach_thermo_source_calculation(
            session,
            thermo=thermo,
            calculation=_calc(session, logged=logged, entry=entry),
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
    ],
)
def test_transport_basis(db_session, links, expected) -> None:
    entry = _entry(db_session)
    transport = make_transport(db_session, species_entry=entry)
    for role, logged in links:
        attach_transport_source_calculation(
            db_session,
            transport=transport,
            calculation=_calc(db_session, logged=logged, entry=entry),
            role=TransportCalculationRole(role),
        )
    assert _one(db_session, SubmissionRecordType.transport, transport) is expected


# ---------------------------------------------------------------------------
# kinetics
# ---------------------------------------------------------------------------


class _Reaction:
    """R1 + R2 -> P1 with a transition state."""

    def __init__(self, session, *, reactants=None, products=None, participants=True):
        self.session = session
        self.reactants = reactants if reactants is not None else [_entry(session), _entry(session)]
        self.products = products if products is not None else [_entry(session)]
        if participants:
            self.entry = _reaction_entry(session, self.reactants, self.products)
        else:
            reaction = make_chem_reaction(
                session,
                reactants=[entry.species for entry in self.reactants],
                products=[entry.species for entry in self.products],
            )
            self.entry = make_reaction_entry(session, reaction=reaction, reactant_entries=[], product_entries=[])
        self.ts_entry = _ts_entry(session, self.entry)
        self.owners = {
            "ts_energy": (None, self.ts_entry),
            "freq": (None, self.ts_entry),
            "irc": (None, self.ts_entry),
            "r1": (self.reactants[0], None),
            "r2": (self.reactants[-1], None),
            "p1": (self.products[0], None),
            "stranger": (_entry(session), None),
        }

    def kinetics(self, links, *, network_kinetics_id=None):
        kinetics = make_kinetics(self.session, reaction_entry=self.entry, network_kinetics_id=network_kinetics_id)
        for role, owner, logged in links:
            entry, ts_entry = self.owners[owner]
            calc = _calc(self.session, logged=logged, entry=entry, ts_entry=ts_entry)
            self.session.add(
                KineticsSourceCalculation(
                    kinetics_id=kinetics.id, calculation_id=calc.id, role=KineticsCalculationRole(role)
                )
            )
        self.session.flush()
        return kinetics


def _full(*, unlogged: str | None = None, without: str | None = None):
    """Every required link of ``_Reaction``; one may be dropped or left without a log."""
    links = {
        "ts_energy": ("ts_energy", "ts_energy"),
        "freq": ("freq", "freq"),
        "r1": ("reactant_energy", "r1"),
        "r2": ("reactant_energy", "r2"),
        "p1": ("product_energy", "p1"),
    }
    return [(role, owner, name != unlogged) for name, (role, owner) in links.items() if name != without]


_KINETICS_CASES = [
    pytest.param([], NONE, id="no-links"),
    pytest.param(_full(), WITH_OUTPUTS, id="all-roles-logged"),
    pytest.param([(role, owner, NO_LOG) for role, owner, _ in _full()], CALCULATIONS, id="all-roles-no-logs"),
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


def test_kinetics_on_a_reaction_entry_without_participants_is_never_complete(db_session) -> None:
    reaction = _Reaction(db_session, participants=False)
    kinetics = reaction.kinetics(_full())
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is PARTIAL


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

    def __init__(self, session, *, kind=NetworkSolveKind.computed):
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
        attach_network_state_participant(session, state=self.pair, species_entry=self.first)
        attach_network_state_participant(session, state=self.pair, species_entry=self.second)
        self.channel = make_network_channel(session, network=network, source_state=self.well, sink_state=self.pair)
        literature_id = make_literature(session).id if kind is NetworkSolveKind.reported else None
        self.solve = make_network_solve(session, network=network, kind=kind, literature_id=literature_id)

    def build(self, sources, *, unlogged=(), states=("well", "pair"), barrier=True, pair_direct=False, zpe=None):
        """Store the state energies and barrier, citing each name in ``sources``."""
        session = self.session

        def calc(name, *, type=CalculationType.sp, entry=None, ts_entry=None):
            return _calc(session, logged=name not in unlogged, type=type, entry=entry, ts_entry=ts_entry)

        if "well" in states:
            session.add(
                NetworkSolveStateEnergy(
                    solve_id=self.solve.id,
                    state_id=self.well.id,
                    energy_kj_mol=-30.0,
                    source_calculation_id=calc("well", entry=self.well_entry).id if "well" in sources else None,
                    **_CONVENTIONS,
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
                    **_CONVENTIONS,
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
                    **_CONVENTIONS,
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
    pytest.param({"sources": _complete(), "pair_direct": True}, WITH_OUTPUTS, id="pair-energy-sourced-directly"),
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
]


@pytest.mark.parametrize(("build", "expected"), _SOLVE_CASES)
def test_network_solve_basis(db_session, build, expected) -> None:
    solve = _Solve(db_session).build(**build)
    assert _one(db_session, SubmissionRecordType.network_solve, solve) is expected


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
            [(role, owner, NO_LOG) for role, owner, _ in _full()],
            CALCULATIONS,
            id="own-links-stronger-than-the-solve",
        ),
    ],
)
def test_kinetics_takes_the_basis_of_its_network_solve(
    db_session, solve_build, solve_kind, own_links, expected
) -> None:
    world = _Solve(db_session, kind=solve_kind)
    world.build(**solve_build)
    kinetics = _Reaction(db_session).kinetics(own_links, network_kinetics_id=_fit(db_session, world).id)
    assert _one(db_session, SubmissionRecordType.kinetics, kinetics) is expected


# ---------------------------------------------------------------------------
# derive_basis itself
# ---------------------------------------------------------------------------


def test_only_an_output_log_counts_as_an_output(db_session) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    for role in (StatmechCalculationRole.sp, StatmechCalculationRole.freq):
        calc = _calc(db_session, logged=NO_LOG, entry=entry)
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

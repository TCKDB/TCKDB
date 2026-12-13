"""What ``include=trust`` costs per additional record, on each of the five surfaces.

``trust`` was kept out of every search vocabulary for a reason, and the
reason does not go away because the decision did: only the detail paths
eager-loaded the graph the evidence evaluator walks, so a search page that
legalised the token could demand that graph once per record.

Counted from source at the point of the change, the chains are **9** tuple
entries on transport, 14 on kinetics, 19 on statmech, 20 on thermo and **23
on transition-states** — the last being the only four-hop chain, the only one
rooted on a *collection* (``TransitionStateEntry.calculations``) rather than
a scalar relationship, and the surface observed returning the largest page
(34 records). So this is not a uniform risk, and a single aggregate case
would hide a 2.5× spread between the cheapest and the most expensive. Each
surface gets its own test and can fail while the others pass.

**What is measured is the marginal cost of the token, and its slope.** For
each surface: statements for a page without ``trust``, statements for the
same page with it, at two page sizes. The number that must not grow is
``with - without``. A batched implementation pays a fixed number of
``selectinload`` round trips for the whole page, so that delta is the same
at 4 records as at 20. A per-record implementation pays the chain once per
row, so the delta grows with the page — and *that* is the regression, not
the absolute count.

Pinning the delta rather than the total is deliberate twice over. The total
moves whenever a fixture gains provenance, which is not a regression; and
the ideal fix for a slope that *has* regressed is to batch, which takes the
total down and would fail an equality assertion on the total.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db.models.common import (
    CalculationType,
    StatmechCalculationRole,
    TransitionStateEntryStatus,
    TransportCalculationRole,
)
from app.schemas.reads.scientific_kinetics_search import KineticsSearchRequest
from app.schemas.reads.scientific_statmech_search import StatmechSearchRequest
from app.schemas.reads.scientific_thermo_search import ThermoSearchRequest
from app.schemas.reads.scientific_transition_state_search import (
    TransitionStatesSearchRequest,
)
from app.schemas.reads.scientific_transport_search import TransportSearchRequest
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.kinetics_search import search_kinetics
from app.services.scientific_read.statmech_search import search_statmech
from app.services.scientific_read.thermo_search import search_thermo
from app.services.scientific_read.transition_states_search import (
    search_transition_states,
)
from app.services.scientific_read.transport_search import search_transport
from tests.services.scientific_read._factories import (
    attach_statmech_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    make_transport,
    next_inchi_key,
)

_SMALL_PAGE = 4
_LARGE_PAGE = 20

#: How much the *marginal* cost of ``include=trust`` may grow between a
#: 4-record page and a 20-record page. Zero is the honest target — a
#: ``selectinload`` chain applied to the page query issues the same number of
#: round trips whatever ``limit`` is — and a small allowance absorbs
#: statements that legitimately follow the data rather than the page (an
#: ``IN`` list that happens to split, a batch that empties). It is nowhere
#: near the 16 additional records' worth of chain a per-record
#: implementation would spend.
_ALLOWED_GROWTH = 2


def _count_statements(session: Session, run: Callable[[], Any]) -> int:
    """Statements issued while *run* executes."""
    count = 0
    engine = session.connection().engine

    @event.listens_for(engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):
        nonlocal count
        count += 1

    try:
        run()
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return count


def _marginal_cost(
    session: Session,
    *,
    search: Callable[..., Any],
    request_for: Callable[[int, list[str]], Any],
    limit: int,
    token: str = "trust",
) -> int:
    """Statements the *token* adds to a page of *limit* records.

    The catalogue-names lookup is loaded once per session on the first level read, so the first arm of a pair would
    otherwise carry its statements and the other would not. It is warmed first and never counted.
    """
    catalogue_names(session)
    without_response: list[Any] = []
    without = _count_statements(
        session,
        lambda: without_response.append(search(session, request_for(limit, []))),
    )
    with_response: list[Any] = []
    with_trust = _count_statements(
        session,
        lambda: with_response.append(search(session, request_for(limit, [token]))),
    )
    # A page that is not full is not comparable with one that is, and an
    # empty page would make every assertion below vacuous.
    assert len(without_response[0].records) == limit, (
        f"page of {limit} returned {len(without_response[0].records)} records"
    )
    assert len(with_response[0].records) == limit
    return with_trust - without


def _assert_slope_is_flat(
    name: str, small: int, large: int, *, token: str = "trust"
) -> None:
    assert small > 0, (
        f"{name}: include={token} cost zero extra statements, which means "
        f"the token did nothing. An assertion over no work proves nothing."
    )
    assert large <= small + _ALLOWED_GROWTH, (
        f"{name}: include={token} costs {small} extra statements on a "
        f"{_SMALL_PAGE}-record page and {large} on a {_LARGE_PAGE}-record "
        f"page — {(large - small) / (_LARGE_PAGE - _SMALL_PAGE):.2f} per "
        f"additional record. The evidence graph is being loaded per record "
        f"rather than per page. Batch it, or cap and paginate; do not "
        f"un-legalise the token."
    )


# ---------------------------------------------------------------------------
# Fixtures — one page-worth of records per surface, all under one parent so
# the page is full and deterministic.
# ---------------------------------------------------------------------------


@pytest.fixture
def thermo_page(db_session):
    species = make_species(db_session, inchi_key=next_inchi_key("CST"))
    entry = make_species_entry(db_session, species)
    for _ in range(_LARGE_PAGE):
        make_thermo_scalar(db_session, species_entry=entry)
    return entry


@pytest.fixture
def kinetics_page(db_session):
    reactant = make_species(db_session, smiles="[CH3]", inchi_key=next_inchi_key("CSKR"))
    product = make_species(db_session, smiles="[OH]", inchi_key=next_inchi_key("CSKP"))
    chem = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    entry = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )
    for _ in range(_LARGE_PAGE):
        make_kinetics(db_session, reaction_entry=entry)
    return entry


@pytest.fixture
def transition_states_page(db_session):
    sp_a = make_species(db_session, inchi_key=next_inchi_key("CSTA"))
    sp_b = make_species(db_session, inchi_key=next_inchi_key("CSTB"))
    chem = make_chem_reaction(db_session, reactants=[sp_a], products=[sp_b])
    rxe = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, sp_a)],
        product_entries=[make_species_entry(db_session, sp_b)],
    )
    ts = make_transition_state(db_session, reaction_entry=rxe)
    for _ in range(_LARGE_PAGE):
        entry = make_transition_state_entry(
            db_session,
            transition_state=ts,
            status=TransitionStateEntryStatus.optimized,
        )
        # Evidence for the evaluator to walk. Without a calculation under
        # the entry the 23-entry chain has nothing to expand and the test
        # would measure an empty graph.
        make_calculation(
            db_session,
            type=CalculationType.freq,
            transition_state_entry_id=entry.id,
        )
    return ts


@pytest.fixture
def statmech_page(db_session):
    species = make_species(db_session, inchi_key=next_inchi_key("CSSM"))
    entry = make_species_entry(db_session, species)
    for _ in range(_LARGE_PAGE):
        sm = make_statmech(db_session, species_entry=entry)
        calc = make_calculation(
            db_session, type=CalculationType.freq, species_entry_id=entry.id
        )
        attach_statmech_source_calculation(
            db_session,
            statmech=sm,
            calculation=calc,
            role=StatmechCalculationRole.freq,
        )
    return entry


@pytest.fixture
def ts_owned_statmech_page(db_session):
    """Twenty TS-owned statmech records, each on its OWN transition-state entry.

    One entry per record is the point: a lazy ``Statmech.transition_state_entry`` load is
    answered from the identity map when many records share an entry, which would hide the
    per-row query this fixture exists to expose.
    """
    from app.db.models.common import ScientificOriginKind, StatmechTreatmentKind
    from app.db.models.statmech import Statmech

    sp_a = make_species(db_session, inchi_key=next_inchi_key("CSSA"))
    sp_b = make_species(db_session, inchi_key=next_inchi_key("CSSB"))
    chem = make_chem_reaction(db_session, reactants=[sp_a], products=[sp_b])
    rxe = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, sp_a)],
        product_entries=[make_species_entry(db_session, sp_b)],
    )
    ts = make_transition_state(db_session, reaction_entry=rxe)
    for _ in range(_LARGE_PAGE):
        entry = make_transition_state_entry(db_session, transition_state=ts)
        sm = Statmech(
            transition_state_entry_id=entry.id,
            scientific_origin=ScientificOriginKind.computed,
            statmech_treatment=StatmechTreatmentKind.rrho,
        )
        db_session.add(sm)
        db_session.flush()
        calc = make_calculation(
            db_session, type=CalculationType.freq, transition_state_entry_id=entry.id
        )
        attach_statmech_source_calculation(
            db_session, statmech=sm, calculation=calc, role=StatmechCalculationRole.freq
        )
    return ts


@pytest.fixture
def transport_page(db_session):
    species = make_species(db_session, inchi_key=next_inchi_key("CSTR"))
    entry = make_species_entry(db_session, species)
    for _ in range(_LARGE_PAGE):
        tr = make_transport(db_session, species_entry=entry)
        calc = make_calculation(
            db_session, type=CalculationType.sp, species_entry_id=entry.id
        )
        attach_transport_source_calculation(
            db_session,
            transport=tr,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )
    return entry


# ---------------------------------------------------------------------------
# One test per surface
# ---------------------------------------------------------------------------


def test_thermo_search_trust_does_not_scale_with_page_size(
    db_session, thermo_page
):
    """20-entry chain, six root relationships.

    The tempting implementation here was to forward ``trust`` into
    ``get_species_thermo``, which the search already calls once per matched
    species entry. That would have loaded the graph for every candidate the
    search walked rather than for the page it returns — a cost proportional
    to the corpus, which this test could not even see, since it holds the
    corpus fixed and varies ``limit``. The page-scoped attach is what makes
    the number below stay put.
    """
    def request_for(limit: int, include: list[str]) -> ThermoSearchRequest:
        return ThermoSearchRequest(
            species_entry_ref=thermo_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session, search=search_thermo, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=search_thermo, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/thermo/search", small, large)


def test_kinetics_search_trust_does_not_scale_with_page_size(
    db_session, kinetics_page
):
    """14-entry chain, two root relationships. Same shape as thermo."""
    def request_for(limit: int, include: list[str]) -> KineticsSearchRequest:
        return KineticsSearchRequest(
            reaction_entry_ref=kinetics_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session, search=search_kinetics, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=search_kinetics, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/kinetics/search", small, large)


def test_transition_states_search_trust_does_not_scale_with_page_size(
    db_session, transition_states_page
):
    """The expensive one, and the one a staged rollout would have deferred.

    23 tuple entries, four hops, rooted on a collection, on the surface
    observed returning 34 records. If any of the five was going to force
    ``trust`` to stay off search, it was this — so its number is the one
    worth reading in a review, and this test exists to make it readable
    rather than inferred from an aggregate.
    """
    def request_for(
        limit: int, include: list[str]
    ) -> TransitionStatesSearchRequest:
        return TransitionStatesSearchRequest(
            transition_state_ref=transition_states_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session,
        search=search_transition_states,
        request_for=request_for,
        limit=_SMALL_PAGE,
    )
    large = _marginal_cost(
        db_session,
        search=search_transition_states,
        request_for=request_for,
        limit=_LARGE_PAGE,
    )
    _assert_slope_is_flat("/transition-states/search", small, large)


def test_statmech_search_trust_does_not_scale_with_page_size(
    db_session, statmech_page
):
    """19-entry chain — the one the original policy comment was written about.

    It is not the most expensive of the five; measurement moved that title
    to transition states. It is still the only chain with a ``torsions``
    subtree, which fans out per record and then loads each torsion's source
    scan calculation three further ways, so it is the one where a per-record
    load would be worst *per row*.
    """
    def request_for(limit: int, include: list[str]) -> StatmechSearchRequest:
        return StatmechSearchRequest(
            species_entry_ref=statmech_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/statmech/search", small, large)


def test_ts_owned_statmech_search_trust_does_not_scale_with_page_size(
    db_session, ts_owned_statmech_page
):
    """A TS-owned record's rubric reads its transition-state entry; that load must be batched per page.

    ``computed_ts_statmech`` asks ``transition_state_entry_present``, which touches the
    relationship. Without ``selectinload(Statmech.transition_state_entry)`` in the shared
    eager-load tuple that is one query per record, and the slope below grows with the page.
    """
    def request_for(limit: int, include: list[str]) -> StatmechSearchRequest:
        return StatmechSearchRequest(
            model_kind="rrho",
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/statmech/search (TS-owned)", small, large)


def test_species_statmech_read_trust_does_not_scale_with_page_size(
    db_session, statmech_page
):
    """The per-species statmech read batches the trust graph like search does.

    Kills: removing ``STATMECH_TRUST_EAGER_LOADS`` from the species
    materializer (the evaluator then lazy-loads the graph once per row).
    """
    from app.services.scientific_read.species_statmech import get_species_statmech

    def read(session, request):
        limit, include = request
        return get_species_statmech(
            session, species_entry_id=statmech_page.id, include=include, limit=limit
        )

    def request_for(limit: int, include: list[str]):
        return (limit, include)

    small = _marginal_cost(
        db_session, search=read, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=read, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/species-entries/{id}/statmech", small, large)


def test_transport_search_trust_does_not_scale_with_page_size(
    db_session, transport_page
):
    """The cheapest of the five, and the one with no prior observation at all.

    Nine tuple entries: no ``torsions`` subtree, and none of ``lot``,
    ``software_release``, ``workflow_tool_release``, ``scf_stability`` or
    ``child_dependencies``. The transport table is empty on the hosted
    instance, so without this fixture no response from that surface would ever
    been seen. The cost objection was weakest exactly where the evidence was
    thinnest.
    """
    def request_for(limit: int, include: list[str]) -> TransportSearchRequest:
        return TransportSearchRequest(
            species_entry_ref=transport_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session, search=search_transport, request_for=request_for, limit=_SMALL_PAGE
    )
    large = _marginal_cost(
        db_session, search=search_transport, request_for=request_for, limit=_LARGE_PAGE
    )
    _assert_slope_is_flat("/transport/search", small, large)


# ---------------------------------------------------------------------------
# The other token that has a field
# ---------------------------------------------------------------------------


def test_ts_search_entries_resolves_one_sibling_list_per_parent(
    db_session, transition_states_page
):
    """``include=entries`` groups by parent instead of resolving per record.

    Every record on this fixture's page shares one transition state, which
    is the realistic clustered case: several entries of the same saddle
    point routinely match the same filter. Grouped, the sibling list is
    resolved once for the page; per record, it would be resolved once per
    row, each time returning the same list.
    """
    def request_for(
        limit: int, include: list[str]
    ) -> TransitionStatesSearchRequest:
        return TransitionStatesSearchRequest(
            transition_state_ref=transition_states_page.public_ref,
            include=include,
            limit=limit,
        )

    small = _marginal_cost(
        db_session,
        search=search_transition_states,
        request_for=request_for,
        limit=_SMALL_PAGE,
        token="entries",
    )
    large = _marginal_cost(
        db_session,
        search=search_transition_states,
        request_for=request_for,
        limit=_LARGE_PAGE,
        token="entries",
    )
    _assert_slope_is_flat(
        "/transition-states/search", small, large, token="entries"
    )


# ---------------------------------------------------------------------------
# ``include=calculation_settings``: resolved for the returned page, in a fixed number of statements
# ---------------------------------------------------------------------------


def _linked_calculations(db_session, entry):
    """An optimisation, a frequency and a single point, each with a level of theory, a program and a reported grid."""
    from app.db.models.calculation import CalculationParameter, CalculationParameterVocab
    from app.db.models.common import ArtifactKind, ParameterSource, ParameterStatementKind
    from tests.services.scientific_read._factories import make_lot, make_software_release

    lot = make_lot(db_session, method="b3lyp", basis="def2tzvp")
    release = make_software_release(db_session, name="orca", version="6.0.0")
    calcs = [
        make_calculation(db_session, type=ctype, species_entry_id=entry.id, lot_id=lot.id, software_release_id=release.id)
        for ctype in (CalculationType.opt, CalculationType.freq, CalculationType.sp)
    ]
    if db_session.get(CalculationParameterVocab, "grid.angular_max") is None:
        db_session.add(CalculationParameterVocab(canonical_key="grid.angular_max"))
        db_session.flush()
    db_session.add(
        CalculationParameter(
            calculation_id=calcs[0].id,
            raw_key="AngularGrid",
            raw_value="302",
            canonical_key="grid.angular_max",
            canonical_value="302",
            source=ParameterSource.parser,
            artifact_kind=ArtifactKind.output_log,
            statement_kind=ParameterStatementKind.reported,
        )
    )
    db_session.flush()
    return calcs


@pytest.fixture
def thermo_settings_page(db_session):
    from app.db.models.common import ThermoCalculationRole
    from app.db.models.thermo import ThermoSourceCalculation

    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CSTS")))
    for _ in range(_LARGE_PAGE):
        thermo = make_thermo_scalar(db_session, species_entry=entry)
        for calc, role in zip(
            _linked_calculations(db_session, entry),
            (ThermoCalculationRole.opt, ThermoCalculationRole.freq, ThermoCalculationRole.sp),
            strict=True,
        ):
            db_session.add(ThermoSourceCalculation(thermo_id=thermo.id, calculation_id=calc.id, role=role))
    db_session.flush()
    return entry


@pytest.fixture
def statmech_settings_page(db_session):
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CSSS")))
    for _ in range(_LARGE_PAGE):
        sm = make_statmech(db_session, species_entry=entry)
        for calc, role in zip(
            _linked_calculations(db_session, entry),
            (StatmechCalculationRole.opt, StatmechCalculationRole.freq, StatmechCalculationRole.sp),
            strict=True,
        ):
            attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc, role=role)
    return entry


def test_thermo_search_calculation_settings_does_not_scale_with_page_size(db_session, thermo_settings_page):
    """Built for the returned page only. Kills: forwarding the token into ``get_species_thermo`` (a block per candidate)
    and building one block per record (statements per record)."""

    def request_for(limit: int, include: list[str]) -> ThermoSearchRequest:
        return ThermoSearchRequest(species_entry_ref=thermo_settings_page.public_ref, include=include, limit=limit)

    small = _marginal_cost(
        db_session, search=search_thermo, request_for=request_for, limit=_SMALL_PAGE, token="calculation_settings"
    )
    large = _marginal_cost(
        db_session, search=search_thermo, request_for=request_for, limit=_LARGE_PAGE, token="calculation_settings"
    )
    # A fixed handful of statements (calculations, parameters, logs, warnings, plus their eager loads). Forwarding the
    # token into ``get_species_thermo`` would build a block for every one of the 20 candidates whatever ``limit`` is,
    # which the slope above cannot see; this bound can.
    assert small <= 12, f"/thermo/search include=calculation_settings costs {small} extra statements for {_SMALL_PAGE} records"
    _assert_slope_is_flat("/thermo/search", small, large, token="calculation_settings")


def test_species_thermo_calculation_settings_does_not_scale_with_page_size(db_session, thermo_settings_page):
    from app.schemas.reads.scientific_thermo import ThermoReadRequest
    from app.services.scientific_read.thermo import get_species_thermo

    def read(session, request):
        limit, include = request
        return get_species_thermo(
            session,
            species_entry_id=thermo_settings_page.id,
            request=ThermoReadRequest(include=include, limit=limit),
        )

    def request_for(limit: int, include: list[str]):
        return (limit, include)

    small = _marginal_cost(db_session, search=read, request_for=request_for, limit=_SMALL_PAGE, token="calculation_settings")
    large = _marginal_cost(db_session, search=read, request_for=request_for, limit=_LARGE_PAGE, token="calculation_settings")
    _assert_slope_is_flat("/species-entries/{id}/thermo", small, large, token="calculation_settings")
    # Attached inside the per-candidate loop, every candidate (20 here) pays whatever ``limit`` is, so the slope is flat
    # and only an absolute bound sees it.
    assert small <= 12, f"/species-entries/{{id}}/thermo include=calculation_settings costs {small} extra statements for {_SMALL_PAGE} records"


def test_statmech_search_calculation_settings_does_not_scale_with_page_size(db_session, statmech_settings_page):
    def request_for(limit: int, include: list[str]) -> StatmechSearchRequest:
        return StatmechSearchRequest(species_entry_ref=statmech_settings_page.public_ref, include=include, limit=limit)

    small = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_SMALL_PAGE, token="calculation_settings"
    )
    large = _marginal_cost(
        db_session, search=search_statmech, request_for=request_for, limit=_LARGE_PAGE, token="calculation_settings"
    )
    _assert_slope_is_flat("/statmech/search", small, large, token="calculation_settings")

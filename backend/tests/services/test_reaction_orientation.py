"""The orientation helper: entry sides, the sides a direction runs between, how two pairs of sides relate."""

from __future__ import annotations

import random

import pytest

from app.db.models.common import KineticsDirection, RateOrientationBasis, SideRelation
from app.services.reaction_orientation import (
    Sides,
    effective_sides,
    entry_sides,
    orientation,
    rate_orientation,
    rate_orientations,
    relation,
    stoichiometries,
)
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
)

FORWARD, REVERSE, NET = KineticsDirection.forward, KineticsDirection.reverse, KineticsDirection.net


def _random_sides(rng: random.Random) -> Sides:
    """Sides of one to four molecules from five species, so repeats (stoichiometry > 1) and equal sides are common."""

    def side() -> tuple[str, ...]:
        return tuple(rng.choice("ABCDE") for _ in range(rng.randint(1, 4)))

    consumes = side()
    produces = tuple(rng.sample(consumes, len(consumes))) if rng.random() < 0.2 else side()
    return Sides(consumes, produces)


def _cases() -> list[Sides]:
    rng = random.Random(20261202)
    cases = [_random_sides(rng) for _ in range(500)]
    # Not vacuous: the sample holds a stoichiometry above one, equal sides and unequal sides.
    assert any(max(stoichiometries(s.consumes)) > 1 for s in cases)
    assert any(s.symmetric for s in cases) and any(not s.symmetric for s in cases)
    return cases


def test_effective_sides_swap_identity_over_random_sides():
    """A rate stated forward on an entry and reverse on the entry written the other way round is one rate."""
    for sides in _cases():
        forward = effective_sides(sides, FORWARD)
        reverse = effective_sides(sides, REVERSE)
        assert forward == sides
        assert reverse == Sides(consumes=sides.produces, produces=sides.consumes)
        assert effective_sides(sides.swapped(), REVERSE) == forward
        assert effective_sides(sides.swapped(), FORWARD) == reverse
        assert effective_sides(reverse, REVERSE) == forward
        expected = SideRelation.symmetric if sides.symmetric else SideRelation.opposite
        assert relation(forward, reverse) is expected


@pytest.mark.parametrize("direction", [None, NET, "net"])
def test_no_one_way_direction_has_no_effective_sides(direction):
    assert effective_sides(Sides(("A",), ("B",)), direction) is None


def test_effective_sides_accept_the_stored_token():
    sides = Sides(("A",), ("B", "C"))
    assert effective_sides(sides, "forward") == sides
    assert effective_sides(sides, "reverse") == sides.swapped()


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (Sides(("A", "B"), ("C",)), Sides(("B", "A"), ("C",)), SideRelation.same),
        (Sides(("A", "B"), ("C",)), Sides(("C",), ("A", "B")), SideRelation.opposite),
        (Sides(("H", "H2"), ("H2", "H")), Sides(("H2", "H"), ("H", "H2")), SideRelation.symmetric),
        (Sides(("A", "A"), ("B",)), Sides(("A",), ("B",)), SideRelation.unrelated),
        (Sides(("A",), ("B",)), Sides(("A",), ("C",)), SideRelation.unrelated),
    ],
)
def test_relation_compares_sides_as_multisets(a, b, expected):
    assert relation(a, b) is expected
    assert relation(b, a) is expected


@pytest.mark.parametrize(
    ("sides", "direction", "basis"),
    [
        (Sides(("A",), ("B",)), FORWARD, RateOrientationBasis.entry_as_written),
        (Sides(("A",), ("B",)), REVERSE, RateOrientationBasis.entry_reversed),
        (Sides(("H", "H2"), ("H2", "H")), FORWARD, RateOrientationBasis.symmetric),
        (Sides(("H", "H2"), ("H2", "H")), REVERSE, RateOrientationBasis.symmetric),
        (Sides(("A",), ("B",)), NET, RateOrientationBasis.net_of_entry),
        (Sides(("H", "H2"), ("H2", "H")), NET, RateOrientationBasis.net_of_entry),
        (Sides(("A",), ("B",)), None, RateOrientationBasis.not_recorded),
        (Sides(("H", "H2"), ("H2", "H")), None, RateOrientationBasis.not_recorded),
    ],
)
def test_orientation_basis(sides, direction, basis):
    assert orientation(sides, direction)[0] is basis


def _block(sides, direction, ref="rxe_x"):
    return rate_orientation(sides, direction, reaction_entry_ref=ref).model_dump(mode="json")


def test_the_same_rate_deposited_both_ways_round_states_the_same_sides():
    as_written = _block(Sides(("spe_a",), ("spe_b",)), FORWARD, "rxe_one")
    reversed_entry = _block(Sides(("spe_b",), ("spe_a",)), REVERSE, "rxe_two")
    assert as_written["consumes"] == reversed_entry["consumes"] == [{"species_entry_ref": "spe_a", "stoichiometry": 1}]
    assert as_written["produces"] == reversed_entry["produces"] == [{"species_entry_ref": "spe_b", "stoichiometry": 1}]
    assert (as_written["basis"], reversed_entry["basis"]) == ("entry_as_written", "entry_reversed")
    assert (as_written["reaction_entry_ref"], reversed_entry["reaction_entry_ref"]) == ("rxe_one", "rxe_two")


def test_stoichiometry_follows_the_rate_when_the_entry_is_written_the_other_way_round():
    """2 A -> B deposited as B -> 2 A, reverse."""
    block = _block(Sides(("spe_b",), ("spe_a", "spe_a")), REVERSE)
    assert block["consumes"] == [{"species_entry_ref": "spe_a", "stoichiometry": 2}]
    assert block["produces"] == [{"species_entry_ref": "spe_b", "stoichiometry": 1}]
    assert block["basis"] == "entry_reversed"


def test_a_degenerate_entry_is_symmetric():
    block = _block(Sides(("spe_h", "spe_h2"), ("spe_h2", "spe_h")), REVERSE)
    assert block["basis"] == "symmetric"
    # Each side in the order it is written, so the two lists hold the same items in opposite order.
    assert block["consumes"] == [
        {"species_entry_ref": "spe_h2", "stoichiometry": 1},
        {"species_entry_ref": "spe_h", "stoichiometry": 1},
    ]
    assert block["produces"] == block["consumes"][::-1]


def test_species_are_listed_in_the_order_written_not_by_ref():
    block = _block(Sides(("spe_z", "spe_a", "spe_z"), ("spe_m",)), FORWARD)
    assert block["consumes"] == [
        {"species_entry_ref": "spe_z", "stoichiometry": 2},
        {"species_entry_ref": "spe_a", "stoichiometry": 1},
    ]


@pytest.mark.parametrize("direction", [FORWARD, REVERSE, NET, None])
def test_an_entry_with_no_participant_is_not_symmetric_and_states_nothing(direction):
    empty = Sides((), ())
    assert empty.symmetric is False
    assert orientation(empty, direction) == (RateOrientationBasis.not_recorded, None)
    assert relation(empty, empty) is SideRelation.unrelated


def test_no_direction_states_no_sides_and_a_net_rate_is_labelled():
    sides = Sides(("spe_a",), ("spe_b",))
    assert _block(sides, None) == {
        "consumes": None,
        "produces": None,
        "basis": "not_recorded",
        "reaction_entry_ref": "rxe_x",
    }
    assert _block(sides, NET) == {
        "consumes": None,
        "produces": None,
        "basis": "net_of_entry",
        "reaction_entry_ref": "rxe_x",
    }


def test_entry_sides_and_rate_orientations_read_the_entry_s_own_participants(db_session):
    a = make_species_entry(db_session, make_species(db_session, smiles="[CH3]", multiplicity=2, inchi_key=next_inchi_key("ROA")))
    b = make_species_entry(db_session, make_species(db_session, smiles="CC", multiplicity=1, inchi_key=next_inchi_key("ROB")))
    reaction = make_chem_reaction(db_session, reactants=[a.species, a.species], products=[b.species])
    # The entry is written the other way round from its graph reaction.
    entry = make_reaction_entry(db_session, reaction=reaction, reactant_entries=[b], product_entries=[a, a])
    assert entry_sides(entry) == Sides(consumes=(b.id,), produces=(a.id, a.id))

    rows = [make_kinetics(db_session, reaction_entry=entry, direction=d) for d in (FORWARD, REVERSE, None)]
    blocks = rate_orientations(db_session, rows)
    forward, reverse, unstated = (blocks[row.id].model_dump(mode="json") for row in rows)
    assert forward["consumes"] == [{"species_entry_ref": b.public_ref, "stoichiometry": 1}]
    assert forward["produces"] == [{"species_entry_ref": a.public_ref, "stoichiometry": 2}]
    assert reverse["consumes"] == forward["produces"] and reverse["produces"] == forward["consumes"]
    assert unstated["basis"] == "not_recorded" and unstated["consumes"] is None
    assert {block["reaction_entry_ref"] for block in (forward, reverse, unstated)} == {entry.public_ref}

"""Which two kinetics records are a rate and its reverse, whichever way round their entries are written."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.consistency.kinetics import pairing_reason

# species entry id -> species id. Entries 11 and 12 are two entries of species 1.
SPECIES_OF = {11: 1, 12: 1, 21: 2, 31: 3}


def _entry(reactants: list[int], products: list[int], *, reaction_id: int = 7):
    participants = [
        SimpleNamespace(
            species_entry_id=entry_id,
            species_entry=SimpleNamespace(species_id=SPECIES_OF[entry_id]),
            role=role,
            participant_index=index,
        )
        for role, side in (("reactant", reactants), ("product", products))
        for index, entry_id in enumerate(side, start=1)
    ]
    return SimpleNamespace(reaction_id=reaction_id, structure_participants=participants)


def _rate(entry, direction):
    return SimpleNamespace(reaction_entry=entry, direction=direction)


A_TO_B = ([11], [21])
B_TO_A = ([21], [11])
TWO_A_TO_B = ([11, 11], [21])
B_TO_TWO_A = ([21], [11, 11])


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        # One entry, both directions.
        ((A_TO_B, "forward"), (A_TO_B, "reverse"), None),
        # Two entries of one reaction written opposite ways.
        ((A_TO_B, "forward"), (B_TO_A, "forward"), None),
        ((A_TO_B, "reverse"), (B_TO_A, "reverse"), None),
        ((TWO_A_TO_B, "forward"), (B_TO_TWO_A, "forward"), None),
        ((TWO_A_TO_B, "forward"), (TWO_A_TO_B, "reverse"), None),
        # The same rate twice.
        ((A_TO_B, "forward"), (A_TO_B, "forward"), "not_opposite_directions"),
        ((A_TO_B, "forward"), (B_TO_A, "reverse"), "not_opposite_directions"),
        ((TWO_A_TO_B, "forward"), (B_TO_TWO_A, "reverse"), "not_opposite_directions"),
        # A direction is missing.
        ((A_TO_B, None), (A_TO_B, "reverse"), "direction_not_recorded"),
        ((A_TO_B, "forward"), (B_TO_A, None), "direction_not_recorded"),
        # Opposite at species level, but another entry of the species.
        ((A_TO_B, "forward"), (([21], [12]), "forward"), "species_entries_differ"),
        ((A_TO_B, "forward"), (([12], [21]), "reverse"), "species_entries_differ"),
        # The same way round at species level, on another entry of the species.
        ((A_TO_B, "forward"), (([12], [21]), "forward"), "not_opposite_directions"),
    ],
)
def test_pairing_reason(first, second, expected):
    (first_sides, first_direction), (second_sides, second_direction) = first, second
    forward = _rate(_entry(*first_sides), first_direction)
    reverse = _rate(_entry(*second_sides), second_direction)
    assert pairing_reason(forward, reverse) == expected
    assert pairing_reason(reverse, forward) == expected


def test_records_of_different_reactions_are_not_a_pair():
    forward = _rate(_entry(*A_TO_B, reaction_id=7), "forward")
    reverse = _rate(_entry([31], [11], reaction_id=8), "forward")
    assert pairing_reason(forward, reverse) == "different_reactions"


@pytest.mark.parametrize("directions", [("forward", "forward"), ("forward", "reverse"), ("reverse", "reverse")])
def test_an_entry_with_two_equal_sides_pairs_with_itself_in_any_direction(directions):
    entry = _entry([11], [11])
    assert pairing_reason(_rate(entry, directions[0]), _rate(entry, directions[1])) is None

"""The CHEMKIN line is written from the side a rate consumes, and only for a rate with a stated one-way direction."""

from __future__ import annotations

import pytest

from app.api.error_contract import CodedValueError
from app.db.models.common import ArrheniusAUnits, KineticsDirection, KineticsModelKind
from app.services.scientific_read.chemkin_serialize import refuse_export_without_reaction_line
from tests.services.scientific_read.test_chemkin_serialize_kinetics import (
    _arr_entry,
    _kinetics,
    _reaction,
    _reaction_lines,
    _serialize,
    _species,
)


def _rate(direction, *, reversible=None, a=1.0e12):
    return _kinetics(
        model_kind=KineticsModelKind.modified_arrhenius,
        a=a,
        a_units=ArrheniusAUnits.cm3_mol_s,
        n=0.0,
        ea_kj_mol=0.0,
        direction=direction,
        reversible=reversible,
    )


def _world():
    return [_species(1, "[H]", "H"), _species(2, "[O][O]", "O2"), _species(3, "[O]O", "HO2")]


def _main_lines(export) -> list[str]:
    return [ln for ln in _reaction_lines(export.files["chem.inp"]) if "=" in ln]


def test_a_reverse_record_is_exported_as_the_reverse_line():
    """A rate of HO2 -> H + O2 stored as ``reverse`` on the entry H + O2 -> HO2 is written with HO2 on the left."""
    rxn = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(KineticsDirection.reverse), ref="R1")
    export, _ = _serialize(_world(), [rxn])
    (line,) = _main_lines(export)
    assert line.startswith("H1O2 <=> H1 + O2 ")


def test_the_same_rate_deposited_both_ways_round_exports_the_same_line():
    as_written = _reaction(["HO2-e"], ["H-e", "O2-e"], _rate(KineticsDirection.forward), ref="R1")
    reversed_entry = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(KineticsDirection.reverse), ref="R2")
    (one,) = _main_lines(_serialize(_world(), [as_written])[0])
    (other,) = _main_lines(_serialize(_world(), [reversed_entry])[0])
    assert one == other == "H1O2 <=> H1 + O2   1.00000000E+12 0.00000000E+00 0.00000000E+00"


def test_a_record_with_no_direction_is_a_gap_and_never_a_line():
    rxn = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(None), ref="R1")
    export, _ = _serialize(_world(), [rxn])
    assert _main_lines(export) == []
    (gap,) = [g for g in export.gaps if g.kind == "kinetics_direction"]
    assert gap.ref == "R1-e"
    assert gap.detail == "direction not recorded: no line written"


@pytest.mark.parametrize(("record", "arrow", "assumed"), [(True, "<=>", False), (False, "=>", False), (None, "<=>", True)])
def test_the_arrow_is_the_record_s_own_statement_and_an_unstated_one_is_reported_as_assumed(record, arrow, assumed):
    rxn = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(KineticsDirection.forward, reversible=record), ref="R1")
    export, _ = _serialize(_world(), [rxn])
    (line,) = _main_lines(export)
    assert line.startswith(f"H1 + O2 {arrow} H1O2 ")
    gaps = [(g.ref, g.detail) for g in export.gaps if g.kind == "kinetics_reversible"]
    assert gaps == ([("R1-e", "reversible not stated: written <=> (assumed)")] if assumed else [])


def _no_terms():
    """A multi-term record with no terms: a plain ``kinetics`` gap, not a direction gap."""
    return _kinetics(model_kind=KineticsModelKind.multi_arrhenius, arrhenius_entries=[])


def _two_terms():
    return _kinetics(
        model_kind=KineticsModelKind.multi_arrhenius,
        arrhenius_entries=[_arr_entry(1, 1.0e12, 0.0, 0.0), _arr_entry(2, 2.0e12, 0.0, 5.0)],
    )


def test_reaction_lines_counts_lines_and_not_records():
    two_terms = _reaction(["H-e", "O2-e"], ["HO2-e"], _two_terms(), ref="R1")
    export, _ = _serialize(_world(), [two_terms])
    assert len(_main_lines(export)) == 2
    assert export.reaction_lines == 2
    assert export.counts()["reaction_lines"] == 2


def test_direction_gaps_counts_only_direction_gaps():
    written = _reaction(["HO2-e"], ["H-e", "O2-e"], _rate(KineticsDirection.forward), ref="R1")
    no_direction = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(None), ref="R2")
    no_terms = _reaction(["H-e", "O2-e"], ["HO2-e"], _no_terms(), ref="R3")
    export, _ = _serialize(_world(), [written, no_direction, no_terms])
    assert export.counts()["gaps_by_kind"]["kinetics"] == 1
    assert export.counts()["gaps_by_kind"]["kinetics_direction"] == 1
    assert export.direction_gaps == 1
    refuse_export_without_reaction_line(export)


def test_a_direction_gap_beside_another_kinetics_gap_is_refused():
    no_direction = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(None), ref="R1")
    no_terms = _reaction(["H-e", "O2-e"], ["HO2-e"], _no_terms(), ref="R2")
    export, _ = _serialize(_world(), [no_direction, no_terms])
    assert export.reaction_lines == 0
    with pytest.raises(CodedValueError) as refused:
        refuse_export_without_reaction_line(export)
    assert refused.value.code == "export_no_reaction_direction"
    assert refused.value.context == {"reactions": 2, "without_direction": 1}


def test_no_line_for_another_reason_alone_is_not_this_refusal():
    no_terms = _reaction(["H-e", "O2-e"], ["HO2-e"], _no_terms(), ref="R1")
    export, _ = _serialize(_world(), [no_terms])
    assert export.reaction_lines == 0
    refuse_export_without_reaction_line(export)


def test_a_species_only_export_is_not_refused():
    export, _ = _serialize(_world(), [])
    refuse_export_without_reaction_line(export)


_REF_OF_NAME = {"H1": "H-e", "O2": "O2-e", "H1O2": "HO2-e"}


def _read_back(line: str) -> tuple[list[str], list[str]]:
    """The two sides of an exported line as species-entry refs: what a reader of the file deposits, as ``forward``."""
    equation = line.split("   ")[0]
    left, right = equation.split(" <=> ")
    return [_REF_OF_NAME[n] for n in left.split(" + ")], [_REF_OF_NAME[n] for n in right.split(" + ")]


def test_export_read_back_and_export_again_is_a_fixed_point_over_random_sides():
    """Covers repeated species (stoichiometry above one) and entries whose two sides are equal."""
    import random

    rng = random.Random(20261203)
    refs = sorted(_REF_OF_NAME.values())
    checked = repeated = equal = 0
    for _ in range(200):
        consumes = [rng.choice(refs) for _ in range(rng.randint(1, 3))]
        produces = list(consumes) if rng.random() < 0.15 else [rng.choice(refs) for _ in range(rng.randint(1, 3))]
        direction = rng.choice([KineticsDirection.forward, KineticsDirection.reverse])
        opposite = KineticsDirection.reverse if direction is KineticsDirection.forward else KineticsDirection.forward

        (first,) = _main_lines(_serialize(_world(), [_reaction(consumes, produces, _rate(direction), ref="R1")])[0])
        (mirrored,) = _main_lines(_serialize(_world(), [_reaction(produces, consumes, _rate(opposite), ref="R2")])[0])
        assert mirrored == first

        left, right = _read_back(first)
        assert (left, right) == ((consumes, produces) if direction is KineticsDirection.forward else (produces, consumes))
        (again,) = _main_lines(
            _serialize(_world(), [_reaction(left, right, _rate(KineticsDirection.forward), ref="R3")])[0]
        )
        assert again == first

        checked += 1
        repeated += len(set(consumes)) < len(consumes) or len(set(produces)) < len(produces)
        equal += sorted(consumes) == sorted(produces)
    assert checked == 200 and repeated > 20 and equal > 10

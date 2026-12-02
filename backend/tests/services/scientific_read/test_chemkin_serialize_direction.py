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


@pytest.mark.parametrize("direction", [None, KineticsDirection.net])
def test_a_record_with_no_one_way_direction_is_a_gap_and_never_a_line(direction):
    rxn = _reaction(["H-e", "O2-e"], ["HO2-e"], _rate(direction), ref="R1")
    export, _ = _serialize(_world(), [rxn])
    assert _main_lines(export) == []
    (gap,) = [g for g in export.gaps if g.kind == "kinetics_direction"]
    assert gap.ref == "R1-e"
    assert gap.detail == (
        "direction not recorded: no line written" if direction is None else "net rate of the entry: no line written"
    )


@pytest.mark.parametrize(
    ("record", "reaction", "arrow"),
    [(True, False, "<=>"), (False, True, "=>"), (None, True, "<=>"), (None, False, "=>")],
)
def test_the_arrow_is_the_record_s_own_statement_else_the_reaction_s(record, reaction, arrow):
    rxn = _reaction(
        ["H-e", "O2-e"], ["HO2-e"], _rate(KineticsDirection.forward, reversible=record), ref="R1", reversible=reaction
    )
    export, _ = _serialize(_world(), [rxn])
    (line,) = _main_lines(export)
    assert line.startswith(f"H1 + O2 {arrow} H1O2 ")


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

"""Building the sum groups and the Ea conversion a producer needs before it judges a rate.

Each test names the mutation it kills.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tckdb_schemas.enums import ActivationEnergyUnits, ArrheniusAUnits
from tckdb_schemas.fragments.kinetics_arrhenius import (
    A_UNIT_FACTORS,
    CAL_TO_J,
    EA_TO_KJ_MOL,
    ArrheniusSumGroup,
    ArrheniusTerm,
    arrhenius_entries_sum_group,
    ea_to_kj_mol,
    judge_arrhenius_sums,
    kinetics_sum_groups,
    plog_sum_groups,
    plog_terms_sum_groups,
)

AVOGADRO = 6.02214076e23

_UNIT_KEYS = {"a_units": ArrheniusAUnits, "reported_ea_units": ActivationEnergyUnits}


def _object(data):
    """The same payload as attribute objects, the shape the server's models have."""
    if isinstance(data, dict):
        return SimpleNamespace(**{k: _object(v) for k, v in data.items()})
    if isinstance(data, list):
        return [_object(v) for v in data]
    return data


def _enums(data):
    """The same payload with unit tokens as enum members."""
    if isinstance(data, dict):
        return {k: (_UNIT_KEYS[k](v) if k in _UNIT_KEYS and v is not None else _enums(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [_enums(v) for v in data]
    return data


def _shapes(payload):
    """A payload as a dict of strings, a dict of enums, and attribute objects of both."""
    return [payload, _enums(payload), _object(payload), _object(_enums(payload))]


MULTI_ARRHENIUS = {
    "model_kind": "multi_arrhenius",
    "a_units": "cm3_mol_s",
    "arrhenius_entries": [
        {"entry_index": 1, "a": 1e13, "a_units": None, "n": 0.5, "reported_ea": 10.0, "reported_ea_units": "kcal_mol"},
        {
            "entry_index": 2,
            "a": -2e5,
            "a_units": "cm3_mol_s",
            "n": None,
            "reported_ea": 500.0,
            "reported_ea_units": "cal_mol",
        },
        {"entry_index": 3, "a": 3e12, "n": 0.0, "reported_ea": 20000.0, "reported_ea_units": "j_mol"},
        {"entry_index": 4, "a": 4e11, "n": 1.5, "reported_ea": None, "reported_ea_units": None},
    ],
    "plog_entries": [],
    "plog_terms": [],
}
MULTI_ARRHENIUS_GROUPS = [
    ArrheniusSumGroup(
        "arrhenius_entries",
        (
            ArrheniusTerm(1e13, 0.5, 10.0 * 4.184),
            ArrheniusTerm(-2e5, 0.0, 500.0 * (4.184 * 1e-3)),
            ArrheniusTerm(3e12, 0.0, 20000.0 * 1e-3),
            ArrheniusTerm(4e11, 1.5, 0.0),
        ),
        ("cm3_mol_s", "cm3_mol_s", "cm3_mol_s", "cm3_mol_s"),
    )
]

PLOG = {
    "model_kind": "plog",
    "a_units": "per_s",
    "arrhenius_entries": [],
    "plog_entries": [
        {"entry_index": 1, "pressure_bar": 1.0, "a": 1e10, "n": 1.0, "ea_kj_mol": 5.0},
        {"entry_index": 2, "pressure_bar": 10.0, "a": 2e10, "n": None, "ea_kj_mol": None},
        {"entry_index": 3, "pressure_bar": 1.0, "a": -3e9, "a_units": "per_s", "n": 0.5, "ea_kj_mol": 2.0},
    ],
    "plog_terms": [],
}
PLOG_GROUPS = [
    ArrheniusSumGroup(
        "plog_entries",
        (ArrheniusTerm(1e10, 1.0, 5.0), ArrheniusTerm(-3e9, 0.5, 2.0)),
        ("per_s", "per_s"),
        1.0,
    ),
    ArrheniusSumGroup("plog_entries", (ArrheniusTerm(2e10, 0.0, 0.0),), ("per_s",), 10.0),
]

MULTI_PLOG = {
    "model_kind": "multi_plog",
    "a_units": "per_s",
    "arrhenius_entries": [],
    "plog_entries": [],
    "plog_terms": [
        [
            {"entry_index": 1, "pressure_bar": 1.0, "a": 1e10, "n": 0.0, "ea_kj_mol": 1.0},
            {"entry_index": 2, "pressure_bar": 1.0, "a": 5e9, "n": 0.0, "ea_kj_mol": 30.0},
            {"entry_index": 3, "pressure_bar": 10.0, "a": 2e10, "n": 0.0, "ea_kj_mol": 1.0},
        ],
        [
            {"entry_index": 1, "pressure_bar": 0.1, "a": 1e9, "n": 1.0, "ea_kj_mol": None},
            {"entry_index": 2, "pressure_bar": 100.0, "a": 3e9, "n": 1.0, "ea_kj_mol": None},
        ],
    ],
}
MULTI_PLOG_GROUPS = [
    ArrheniusSumGroup(
        "plog_terms[0]", (ArrheniusTerm(1e10, 0.0, 1.0), ArrheniusTerm(5e9, 0.0, 30.0)), ("per_s", "per_s"), 1.0
    ),
    ArrheniusSumGroup("plog_terms[0]", (ArrheniusTerm(2e10, 0.0, 1.0),), ("per_s",), 10.0),
    ArrheniusSumGroup("plog_terms[1]", (ArrheniusTerm(1e9, 1.0, 0.0),), ("per_s",), 0.1),
    ArrheniusSumGroup("plog_terms[1]", (ArrheniusTerm(3e9, 1.0, 0.0),), ("per_s",), 100.0),
]

MIXED_UNITS = {
    "model_kind": "multi_arrhenius",
    "a_units": None,
    "arrhenius_entries": [
        {"entry_index": 1, "a": 1e-10, "a_units": "cm3_molecule_s", "n": 0.0},
        {"entry_index": 2, "a": 1e13, "a_units": "cm3_mol_s", "n": 0.0},
        {"entry_index": 3, "a": 5e12, "n": 0.0},
    ],
}
MIXED_UNITS_GROUPS = [
    ArrheniusSumGroup(
        "arrhenius_entries",
        (ArrheniusTerm(1e-10 * AVOGADRO), ArrheniusTerm(1e13), ArrheniusTerm(5e12)),
        ("cm3_molecule_s", "cm3_mol_s", None),
    )
]

CASES = [
    pytest.param(MULTI_ARRHENIUS, MULTI_ARRHENIUS_GROUPS, id="multi_arrhenius"),
    pytest.param(PLOG, PLOG_GROUPS, id="plog_repeated_pressures"),
    pytest.param(MULTI_PLOG, MULTI_PLOG_GROUPS, id="multi_plog_two_grids"),
    pytest.param(MIXED_UNITS, MIXED_UNITS_GROUPS, id="mixed_units"),
]


@pytest.mark.parametrize(("payload", "expected"), CASES)
def test_a_record_builds_the_same_groups_from_every_shape(payload, expected) -> None:
    """Kills a builder that reads only dicts or only attributes, or that treats an enum and its token differently."""
    for shape in _shapes(payload):
        assert kinetics_sum_groups(shape) == expected


def test_a_negative_term_is_kept_with_its_sign() -> None:
    """Kills a builder that takes the magnitude of A."""
    assert kinetics_sum_groups(MULTI_ARRHENIUS)[0].terms[1].a == -2e5


def test_plog_pressure_groups_follow_first_appearance_not_sorted_order() -> None:
    """Kills groups sorted by pressure, and groups that merge by position."""
    record = {
        "plog_entries": [
            {"pressure_bar": 10.0, "a": 1.0, "n": 0.0, "ea_kj_mol": 0.0},
            {"pressure_bar": 1.0, "a": 2.0, "n": 0.0, "ea_kj_mol": 0.0},
            {"pressure_bar": 10.0, "a": 3.0, "n": 0.0, "ea_kj_mol": 0.0},
        ]
    }
    groups = kinetics_sum_groups(record)
    assert [g.pressure_bar for g in groups] == [10.0, 1.0]
    assert [t.a for t in groups[0].terms] == [1.0, 3.0]


def test_a_repeated_pressure_in_two_terms_is_two_groups() -> None:
    """Kills grouping by pressure across the terms of a multi_plog record."""
    record = {
        "plog_terms": [
            [{"pressure_bar": 1.0, "a": 1.0, "n": 0.0, "ea_kj_mol": 0.0}],
            [{"pressure_bar": 1.0, "a": 2.0, "n": 0.0, "ea_kj_mol": 0.0}],
        ]
    }
    assert [(g.field, len(g.terms)) for g in kinetics_sum_groups(record)] == [("plog_terms[0]", 1), ("plog_terms[1]", 1)]


def test_a_record_that_is_not_multi_arrhenius_builds_no_arrhenius_group() -> None:
    """Kills a builder that groups the entries of any record kind."""
    assert kinetics_sum_groups({**MULTI_ARRHENIUS, "model_kind": "arrhenius"}) == []
    assert kinetics_sum_groups({k: v for k, v in MULTI_ARRHENIUS.items() if k != "model_kind"}) == []


def test_a_multi_arrhenius_record_with_no_entries_builds_no_group() -> None:
    """Kills a group of zero terms."""
    assert kinetics_sum_groups({"model_kind": "multi_arrhenius", "arrhenius_entries": []}) == []
    assert arrhenius_entries_sum_group([]) is None


def test_no_unit_anywhere_is_a_factor_of_one_and_a_none_token() -> None:
    """Kills a builder that raises, or invents a unit, when none is stated."""
    record = {
        "model_kind": "multi_arrhenius",
        "arrhenius_entries": [{"a": 2.0, "n": 0.0}, {"a": 3.0, "n": 0.0}],
    }
    assert kinetics_sum_groups(record) == [
        ArrheniusSumGroup("arrhenius_entries", (ArrheniusTerm(2.0), ArrheniusTerm(3.0)), (None, None))
    ]


def test_the_default_unit_fills_a_term_that_states_none() -> None:
    """Kills a builder that ignores the record's unit."""
    entries = [{"a": 2.0, "n": 0.0}, {"a": 1.0, "a_units": "cm3_molecule_s", "n": 0.0}]
    group = arrhenius_entries_sum_group(entries, default_units="cm3_molecule_s")
    assert group is not None
    assert group.units == ("cm3_molecule_s", "cm3_molecule_s")
    assert group.terms[0].a == 2.0 * AVOGADRO
    assert arrhenius_entries_sum_group(entries, default_units=ArrheniusAUnits.cm3_molecule_s) == group


def test_a_network_fit_names_its_own_field_and_takes_the_fit_unit() -> None:
    """Kills a builder that hard-codes the field label or ignores the fit's rate units."""
    entries = [
        {"pressure_bar": 2.0, "a": 1e10, "n": 1.0, "ea_kj_mol": 3.0},
        {"pressure_bar": 2.0, "a": 4.0, "a_units": "per_s", "n": 0.0, "ea_kj_mol": 0.0},
    ]
    assert plog_sum_groups(entries, default_units="per_s", field="plog.entries") == [
        ArrheniusSumGroup("plog.entries", (ArrheniusTerm(1e10, 1.0, 3.0), ArrheniusTerm(4.0)), ("per_s", "per_s"), 2.0)
    ]
    assert plog_sum_groups(entries)[0].field == "plog_entries"
    assert plog_terms_sum_groups([entries])[0].field == "plog_terms[0]"


def test_the_groups_feed_the_judgement_the_server_runs() -> None:
    """Kills a group that the shared judgement cannot read: a sum that is negative everywhere is refused."""
    record = {"plog_entries": [{"pressure_bar": 1.0, "a": -1.0, "n": 0.0, "ea_kj_mol": 0.0}] * 2}
    refusal = judge_arrhenius_sums(kinetics_sum_groups(record), tmin_k=300.0, tmax_k=1000.0).refusal
    assert refusal is not None
    assert refusal.context["field"] == "plog_entries"
    assert refusal.context["pressure_bar"] == 1.0


def test_an_unknown_a_unit_is_refused_rather_than_guessed() -> None:
    """Kills a builder that treats an unknown unit as a factor of one."""
    with pytest.raises(KeyError):
        kinetics_sum_groups({"plog_entries": [{"pressure_bar": 1.0, "a": 1.0, "a_units": "per_year"}]})


# ---------------------------------------------------------------------------
# Ea conversion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("units", "factor"),
    [
        ("kj_mol", 1.0),
        ("j_mol", 1e-3),
        ("cal_mol", 4.184 * 1e-3),
        ("kcal_mol", 4.184),
    ],
)
def test_ea_converts_to_kj_mol_with_the_thermochemical_calorie(units, factor) -> None:
    """Kills a wrong factor, the wrong calorie, and a result that differs in the last bit from value * factor."""
    assert ea_to_kj_mol(12.5, units) == 12.5 * factor
    assert ea_to_kj_mol(12.5, ActivationEnergyUnits(units)) == 12.5 * factor


def test_the_ea_table_covers_every_unit_of_the_enum() -> None:
    """Kills a unit added to the enum with no factor."""
    assert set(EA_TO_KJ_MOL) == {u.value for u in ActivationEnergyUnits}
    assert CAL_TO_J == 4.184


def test_an_unknown_ea_unit_raises_naming_it() -> None:
    """Kills a conversion that guesses kJ/mol for an unknown unit."""
    with pytest.raises(ValueError, match="furlong"):
        ea_to_kj_mol(1.0, "furlong")


def test_the_a_unit_table_is_the_one_the_builder_reads() -> None:
    """Kills a builder with a private unit table."""
    for token, (_, factor) in A_UNIT_FACTORS.items():
        group = arrhenius_entries_sum_group([{"a": 1.0, "a_units": token}])
        assert group is not None
        assert group.terms[0].a == factor

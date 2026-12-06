"""The thermo a mechanism file may hold: the codes, their sentences and the in-place filter."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.db.models.common import EnthalpyReferenceKind, ThermoTargetKind
from app.services.scientific_read.export import ExportGap
from app.services.scientific_read.mechanism_plan import (
    CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED,
    CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED,
    CODE_THERMO_TARGET_NOT_STATED,
    THERMO_OMISSION_MESSAGES,
    leave_out_thermo_outside_mechanism,
    thermo_mechanism_omission_codes,
)

ENSEMBLE = ThermoTargetKind.equilibrium_ensemble
SINGLE = ThermoTargetKind.single_conformer
FORMATION = EnthalpyReferenceKind.formation_298k


def _thermo(target, reference, ref="thm_a"):
    return SimpleNamespace(public_ref=ref, thermodynamic_target_kind=target, enthalpy_reference_kind=reference)


@pytest.mark.parametrize(
    ("target", "reference", "codes"),
    [
        (ENSEMBLE, FORMATION, []),
        (SINGLE, FORMATION, [CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED]),
        (None, FORMATION, [CODE_THERMO_TARGET_NOT_STATED]),
        (ENSEMBLE, None, [CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED]),
        (SINGLE, None, [CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED, CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED]),
        (None, None, [CODE_THERMO_TARGET_NOT_STATED, CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED]),
    ],
)
def test_omission_codes_over_the_target_and_reference_matrix(target, reference, codes):
    assert thermo_mechanism_omission_codes(_thermo(target, reference)) == codes


def test_a_declared_value_is_never_judged_by_truthiness():
    class Falsy(str):
        def __bool__(self):
            return False

    assert thermo_mechanism_omission_codes(_thermo(ENSEMBLE, FORMATION)) == []
    # An unknown (non-member) value is not the declared ensemble target or the formation reference.
    assert thermo_mechanism_omission_codes(_thermo(Falsy("other"), Falsy("other"))) == [
        CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED,
        CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED,
    ]


def test_every_code_has_a_message_and_no_message_is_orphaned():
    codes = {
        CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED,
        CODE_THERMO_TARGET_NOT_STATED,
        CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED,
    }
    assert set(THERMO_OMISSION_MESSAGES) == codes
    assert all(THERMO_OMISSION_MESSAGES[code].strip() for code in codes)


def test_the_enum_members_the_guard_decides_over_are_pinned():
    """A new target or reference member must be judged by the guard before it can be exported."""
    assert {m.value for m in ThermoTargetKind} == {"equilibrium_ensemble", "single_conformer"}
    assert {m.value for m in EnthalpyReferenceKind} == {"formation_298k"}


def _record(se_id, *thermos):
    return SimpleNamespace(
        species_entry=SimpleNamespace(id=se_id, public_ref=f"spe_{se_id}"),
        thermos=[SimpleNamespace(thermo=t) for t in thermos],
    )


def test_the_filter_keeps_display_order_and_lists_each_left_out_record():
    keep_a, keep_b = _thermo(ENSEMBLE, FORMATION, "thm_a"), _thermo(ENSEMBLE, FORMATION, "thm_b")
    single, unstated = _thermo(SINGLE, FORMATION, "thm_s"), _thermo(None, None, "thm_n")
    only = _thermo(SINGLE, FORMATION, "thm_o")
    mixed, emptied, untouched = _record(1, single, keep_a, unstated, keep_b), _record(2, only), _record(3, keep_a)
    record_set = SimpleNamespace(species_records=[mixed, emptied, untouched], gaps=[])

    left_out = leave_out_thermo_outside_mechanism(record_set)

    assert [t.thermo.public_ref for t in mixed.thermos] == ["thm_a", "thm_b"]
    assert emptied.thermos == []
    assert [t.thermo.public_ref for t in untouched.thermos] == ["thm_a"]
    assert left_out.thermo_refs == {"thm_s", "thm_n", "thm_o"}
    assert left_out.emptied_species_entry_ids == {2}
    assert [(g.kind, g.ref, g.thermo_ref, g.reason_code) for g in record_set.gaps] == [
        ("thermo", "spe_1", "thm_s", CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED),
        ("thermo", "spe_1", "thm_n", CODE_THERMO_TARGET_NOT_STATED),
        ("thermo", "spe_2", "thm_o", CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED),
    ]
    msg = THERMO_OMISSION_MESSAGES
    assert [g.detail for g in record_set.gaps] == [
        msg[CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED],
        f"{msg[CODE_THERMO_TARGET_NOT_STATED]}; {msg[CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED]}",
        msg[CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED],
    ]


def test_a_gap_states_its_code_and_record_only_when_it_has_them():
    plain = ExportGap(kind="thermo", ref="spe_1", detail="no qualifying thermo record at or above min_review_status")
    coded = ExportGap(kind="thermo", ref="spe_1", detail="d", thermo_ref="thm_a", reason_code="c")

    assert plain.to_dict() == {
        "kind": "thermo",
        "ref": "spe_1",
        "detail": "no qualifying thermo record at or above min_review_status",
    }
    assert coded.to_dict() == {
        "kind": "thermo",
        "ref": "spe_1",
        "detail": "d",
        "thermo_ref": "thm_a",
        "reason_code": "c",
    }

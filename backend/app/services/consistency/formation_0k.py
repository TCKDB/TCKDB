"""A thermo record's formation enthalpy at 0 K against its formation enthalpy at 298.15 K.

The two stored values are related by

    dfH(298) = dfH(0) + [H(298) - H(0)]_species - sum_e nu_e [H(298) - H(0)]_e

where the sum runs over the elements of the species in their standard reference states. The species increment is
computed from the cited statmech: a rigid-rotor harmonic-oscillator sum over the modes of its one frequency
calculation, with no zero-point term because dfH(0) already holds it. The element increments come from
:mod:`app.chemistry.element_reference_enthalpy`. A value that is Arkane's E0 (dfH(0) less the element increments) shows
as a residual equal to the element term.

Run on request and whenever a deposit is stored. Advisory only: it states the residual and never writes either
enthalpy, and it never fills one enthalpy from the other. A record the check cannot judge says why and has no residual.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from math import isfinite

from sqlalchemy import select
from sqlalchemy.orm import object_session
from tckdb_schemas.enthalpy_reference import shared_enthalpy_reference

from app.chemistry import element_reference_enthalpy as elements
from app.chemistry.rrho_enthalpy import ATOM, LINEAR, NONLINEAR, T298_K, thermal_increment
from app.db.models.calculation import CalculationFreqMode
from app.db.models.common import (
    EnthalpyReferenceKind,
    FrequencyScaleKind,
    RigidRotorKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    TorsionTreatmentKind,
)
from app.services.consistency import engine
from app.services.consistency.core import AdvisoryResult, encoded, finding, snapshot, thermo_inputs
from app.services.consistency.stoichiometry import entry_facts, species_scope_reason
from app.services.trust.rubrics import FORMATION_0K_298K_CONSISTENCY

RUNNER = "formation_0k_298k_consistency"

AGREE = "formation_0k_and_298k_agree"
DISAGREE = "formation_0k_and_298k_disagree"
H298_ABSENT = "formation_298k_absent_not_judged"
H0_ABSENT = "formation_0k_absent_not_judged"
OUT_OF_SCOPE = "species_out_of_scope_not_judged"
REFERENCE_NOT_STATED = "enthalpy_reference_not_stated_not_judged"
PHASE_NOT_GAS = "phase_not_gas_not_judged"
ELEMENT_OUTSIDE_TABLE = "element_outside_reference_table_not_judged"
STATMECH_NOT_CITED = "statmech_not_cited_not_judged"
INCREMENT_UNAVAILABLE = "statmech_increment_unavailable_not_judged"

#: Increment-unavailable details.
ANOTHER_SUBJECT = "statmech_of_another_subject"
TREATMENT_NOT_RRHO = "treatment_not_rrho"
TORSION_NOT_RIGID = "torsion_not_rigid"
MODEL_NOT_PLAIN_RRHO = "model_not_plain_rrho"
ROTOR_KIND_NOT_STATED = "rotor_kind_not_stated"
ROTOR_KIND_CONTRADICTS_STRUCTURE = "rotor_kind_contradicts_structure"
NO_FREQUENCY_CALCULATION = "no_frequency_calculation"
FREQUENCY_CALCULATION_AMBIGUOUS = "frequency_calculation_ambiguous"
IMAGINARY_MODE = "imaginary_mode"
NONPOSITIVE_FREQUENCY = "nonpositive_frequency"
MODE_COUNT_MISMATCH = "mode_count_mismatch"

#: Residuals of 1 kJ/mol and under are within the rigid-rotor harmonic sum's distance from tabulated increments (about
#: 0.5 kJ/mol for small molecules, light hydrides included) plus rounding of reported values (about 0.1); the smallest
#: convention error this check exists to catch is one H atom's element increment, 4.2 kJ/mol.
TOLERANCE_KJ_MOL = 1.0

RELATION = "dfH(298) = dfH(0) + [H(298) - H(0)]_species - sum_e nu_e [H(298) - H(0)]_e"

SUMMARY, ELEMENT = "summary", "element"

#: Scale factors of these kinds are the ones that scale the frequencies of a thermal sum.
_THERMAL_SCALE_KINDS = frozenset({FrequencyScaleKind.fundamental, FrequencyScaleKind.enthalpy})

#: Recipe contributions a factor scales when it moves the thermal sum.
_THERMAL_CONTRIBUTIONS = frozenset({"fundamental", "vibrational_enthalpy"})


def _payload(thermo, reason, detail=None, **figures):
    payload = {
        "part": SUMMARY, "unit": "kJ/mol", "temperature_k": T298_K, "reason": reason, "detail": detail,
        "h298_kj_mol": thermo.h298_kj_mol, "h0_kj_mol": thermo.enthalpy_formation_0k_kj_mol,
        "h298_uncertainty_kj_mol": thermo.h298_uncertainty_kj_mol,
        "h0_uncertainty_kj_mol": thermo.enthalpy_formation_0k_uncertainty_kj_mol,
        "tolerance_kj_mol": TOLERANCE_KJ_MOL, "element_source": elements.SOURCE_LABEL,
        "species_increment_kj_mol": None, "element_increment_kj_mol": None, "elements_outside_table": None,
        "predicted_h298_kj_mol": None, "residual_kj_mol": None, "within_tolerance": None, "frequency_scale": None,
        "statmech": None, "mode_count": None, "expected_mode_count": None,
    }
    payload.update(figures)
    return payload


def _element_rows(composition):
    rows = []
    for symbol in sorted(composition):
        reference = elements.ELEMENT_REFERENCE_ENTHALPY[symbol]
        per_atom = elements.increment_per_atom_kj_mol(symbol)
        rows.append({
            "part": ELEMENT, "element": symbol, "count": composition[symbol],
            "reference_state": reference.reference_state, "increment_per_atom_kj_mol": per_atom,
            "contribution_kj_mol": composition[symbol] * per_atom,
        })
    return rows


def _plain_rrho(statmech):
    recipe = statmech.model_declaration.recipe if statmech.model_declaration is not None else None
    if not recipe:
        return True
    return not (recipe.get("rotors") or recipe.get("excluded_mode_indices") or recipe.get("projected_mode_indices")
                or recipe.get("vibrational_scheme") not in (None, "harmonic"))


def _shape(statmech, atom_count):
    """The rotor shape the statmech states, or the detail token that says it cannot."""
    kind, linear = statmech.rigid_rotor_kind, statmech.is_linear
    if atom_count == 1:
        if kind in (None, RigidRotorKind.atom) and not linear:
            return ATOM, None
        return None, ROTOR_KIND_CONTRADICTS_STRUCTURE
    if kind is None and linear is None:
        return None, ROTOR_KIND_NOT_STATED
    kind_is_linear = None if kind is None else kind is RigidRotorKind.linear
    if kind is RigidRotorKind.atom or (kind_is_linear is not None and linear is not None and kind_is_linear != linear):
        return None, ROTOR_KIND_CONTRADICTS_STRUCTURE
    return (LINEAR if (linear if kind_is_linear is None else kind_is_linear) else NONLINEAR), None


def _modes(session, statmech):
    """The one frequency calculation's modes as (frequency, is_imaginary) rows, or a detail token."""
    calculation_ids = sorted({link.calculation_id for link in statmech.source_calculations
                              if link.role is StatmechCalculationRole.freq})
    if not calculation_ids:
        return None, NO_FREQUENCY_CALCULATION
    if len(calculation_ids) > 1:
        return None, FREQUENCY_CALCULATION_AMBIGUOUS
    rows = session.execute(
        select(CalculationFreqMode.mode_index, CalculationFreqMode.frequency_cm1, CalculationFreqMode.is_imaginary)
        .where(CalculationFreqMode.calculation_id == calculation_ids[0]).order_by(CalculationFreqMode.mode_index)
    ).all()
    return [(index, frequency, imaginary) for index, frequency, imaginary in rows], None


def _recipe_applies_scale(statmech):
    """Whether the declared recipe says the factor scaled the thermal sum; None when it does not say."""
    recipe = (statmech.model_declaration.recipe if statmech.model_declaration is not None else None) or {}
    application, contributions = recipe.get("scale_application"), recipe.get("scale_contributions") or []
    if application == "not_applied":
        return False
    if application == "applied" and contributions:
        return bool(_THERMAL_CONTRIBUTIONS & set(contributions))
    return None


def _scale(statmech):
    """The factor applied to the modes and what was decided: the recipe where it states one, else the factor's kind."""
    factor = statmech.frequency_scale_factor
    if factor is None:
        return 1.0, {"applied": False, "value": None, "kind": None, "decided_by": None}
    declared = _recipe_applies_scale(statmech)
    applied = factor.scale_kind in _THERMAL_SCALE_KINDS if declared is None else declared
    scale = {"applied": applied, "value": factor.value, "kind": factor.scale_kind.value,
             "decided_by": "factor_kind" if declared is None else "recipe"}
    return (factor.value if applied else 1.0), scale


def _increment(thermo, statmech, atom_count):
    """The species increment, or (None, detail, figures) when the statmech cannot give it."""
    if statmech.species_entry_id != thermo.species_entry_id or statmech.transition_state_entry_id is not None:
        return None, ANOTHER_SUBJECT, {}
    if statmech.statmech_treatment is not StatmechTreatmentKind.rrho:
        return None, TREATMENT_NOT_RRHO, {}
    treated = [t for t in statmech.torsions if t.invalidated_reason is None]
    if any(t.treatment_kind is not TorsionTreatmentKind.rigid_top for t in treated):
        return None, TORSION_NOT_RIGID, {}
    if not _plain_rrho(statmech):
        return None, MODEL_NOT_PLAIN_RRHO, {}
    shape, detail = _shape(statmech, atom_count)
    if detail:
        return None, detail, {}
    factor, scale = _scale(statmech)
    figures = {"frequency_scale": scale}
    levels = [(level.energy_cm1, level.degeneracy) for level in statmech.electronic_levels]
    frequencies = []
    modes = []
    if shape != ATOM:
        modes, detail = _modes(object_session(thermo), statmech)
        if detail:
            return None, detail, figures
        expected = 3 * atom_count - (5 if shape == LINEAR else 6)
        figures.update(mode_count=len(modes), expected_mode_count=expected)
        if any(imaginary for _, _, imaginary in modes):
            return None, IMAGINARY_MODE, figures
        if any(not frequency > 0 or not isfinite(frequency) for _, frequency, _ in modes):
            return None, NONPOSITIVE_FREQUENCY, figures
        if len(modes) != expected:
            return None, MODE_COUNT_MISMATCH, figures
        frequencies = [frequency * factor for _, frequency, _ in modes]
    return (thermal_increment(shape, frequencies, levels), modes), None, figures


def compare_formation_0k(thermo):
    """Pure comparison of one thermo record's formation enthalpies at 0 K and 298.15 K."""
    refs = [thermo.public_ref, thermo.species_entry.public_ref]
    inputs = {
        "target": thermo_inputs(thermo), "species_entry": snapshot(thermo.species_entry, ("species",)),
        "relation": RELATION, "tolerance_kj_mol": TOLERANCE_KJ_MOL, "element_source": elements.SOURCE,
        "policy": "classical-rotor;harmonic-modes-without-zpe;scale-fundamental-or-enthalpy;one-freq-calculation",
    }

    def result(payload, rows=()):
        findings = (finding(thermo, payload, refs), *(finding(thermo, row, refs) for row in rows))
        return AdvisoryResult(thermo, RUNNER, FORMATION_0K_298K_CONSISTENCY, findings, encoded(inputs))

    def skip(reason, detail=None, **figures):
        return result(_payload(thermo, reason, detail, **figures))

    h298, h0 = thermo.h298_kj_mol, thermo.enthalpy_formation_0k_kj_mol
    if h298 is None:
        return skip(H298_ABSENT)
    if h0 is None:
        return skip(H0_ABSENT)
    if not (isfinite(h298) and isfinite(h0)):
        raise ValueError("a stored formation enthalpy is not finite")
    detail = species_scope_reason(thermo.species_entry)
    if detail:
        return skip(OUT_OF_SCOPE, detail)
    kind, detail = shared_enthalpy_reference([thermo.enthalpy_reference_kind])
    if detail:
        return skip(REFERENCE_NOT_STATED, detail)
    if kind != EnthalpyReferenceKind.formation_298k.value:
        raise ValueError(f"the 0 K and 298 K comparison is defined only on formation_298k, not {kind!r}")
    detail = engine.gas_state_reason(thermo, quantity="h")
    if detail:
        return skip(PHASE_NOT_GAS, detail)
    composition = entry_facts(thermo.species_entry).composition
    outside = sorted(symbol for symbol in composition if symbol not in elements.ELEMENT_REFERENCE_ENTHALPY)
    if outside:
        return skip(ELEMENT_OUTSIDE_TABLE, elements_outside_table=outside)
    statmech = thermo.statmech
    if statmech is None:
        return skip(STATMECH_NOT_CITED)
    inputs["statmech"] = snapshot(statmech, (
        "electronic_levels", "torsions", "source_calculations", "frequency_scale_factor", "model_declaration"))
    figures = {"statmech": statmech.public_ref}
    found, detail, more = _increment(thermo, statmech, sum(composition.values()))
    figures.update(more)
    if detail:
        return skip(INCREMENT_UNAVAILABLE, detail, **figures)
    increment, modes = found
    inputs["modes"] = [list(mode) for mode in modes]
    rows = _element_rows(composition)
    inputs["elements"] = rows
    element_term = sum(row["contribution_kj_mol"] for row in rows)
    predicted = h0 + increment.total - element_term
    residual = h298 - predicted
    within = abs(residual) <= TOLERANCE_KJ_MOL
    return result(_payload(
        thermo, AGREE if within else DISAGREE, **figures, element_increment_kj_mol=element_term,
        species_increment_kj_mol={
            "translation": increment.translation, "rotation": increment.rotation, "vibration": increment.vibration,
            "electronic": increment.electronic, "total": increment.total},
        predicted_h298_kj_mol=predicted, residual_kj_mol=residual, within_tolerance=within), rows)


def assemble(messages: Iterable[str | dict]) -> dict:
    """The stored findings of one run as one mapping: the summary, with the element rows listed beside it."""
    parts = [json.loads(m) if isinstance(m, str) else m for m in messages]
    summary = next((dict(p) for p in parts if p.get("part") == SUMMARY), {})
    summary.pop("part", None)
    summary["elements"] = [{k: v for k, v in p.items() if k != "part"} for p in parts if p.get("part") == ELEMENT]
    return summary

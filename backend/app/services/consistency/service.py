"""Resolve public references and explicitly invoke one advisory check."""
from sqlalchemy import select

from app.db.models.kinetics import Kinetics
from app.db.models.species import ConformerGroup, SpeciesEntry
from app.db.models.thermo import Thermo
from app.services.consistency.core import AdvisoryResult, currency, record_result
from app.services.consistency.formation_0k import compare_formation_0k
from app.services.consistency.gibbs import compare_gibbs
from app.services.consistency.hess import compare_hess
from app.services.consistency.isotope_identity import compare_isotope_identity
from app.services.consistency.kinetics import compare_kinetics
from app.services.consistency.kirchhoff import compare_kirchhoff
from app.services.consistency.record_checks import outcome_of_result
from app.services.consistency.thermo import compare_thermo
from app.services.consistency.wide_basin import compare_wide_basin


def _resolve(session, model, ref, prefix):
    if not isinstance(ref, str) or not ref.startswith(prefix):
        raise ValueError(f"expected a {prefix} public reference")
    record = session.scalar(select(model).where(model.public_ref == ref))
    if record is None:
        raise ValueError(f"no record with public reference {ref!r}")
    return record


def compare(session, *, check, target_ref, comparison_thermo_ref=None, reverse_kinetics_ref=None,
            thermo_mapping=None, temperature_grid=()):
    """Read-only resolution: no preferred records, no autoflush, no hidden trigger."""
    with session.no_autoflush:
        if check == "thermo-kinetics":
            if comparison_thermo_ref is not None:
                raise ValueError("thermo-kinetics uses an explicit species-entry/thermo mapping")
            forward = _resolve(session, Kinetics, target_ref, "kin_")
            reverse = _resolve(session, Kinetics, reverse_kinetics_ref, "kin_")
            mapping = {}
            for entry_ref, thermo_ref in (thermo_mapping or {}).items():
                entry = _resolve(session, SpeciesEntry, entry_ref, "spe_")
                mapping[entry.id] = _resolve(session, Thermo, thermo_ref, "thm_")
            return compare_kinetics(forward, reverse, mapping, temperature_grid=temperature_grid)
        if check == "isotope-identity":
            if comparison_thermo_ref is not None or reverse_kinetics_ref is not None or thermo_mapping or temperature_grid:
                raise ValueError("isotope-identity takes a species-entry reference alone")
            return compare_isotope_identity(_resolve(session, SpeciesEntry, target_ref, "spe_"))
        if check == "wide-basin":
            if comparison_thermo_ref is not None or reverse_kinetics_ref is not None or thermo_mapping or temperature_grid:
                raise ValueError("wide-basin takes a conformer-group reference alone")
            return compare_wide_basin(_resolve(session, ConformerGroup, target_ref, "cg_"))
        if check == "hess":
            if comparison_thermo_ref is not None or reverse_kinetics_ref is not None or temperature_grid:
                raise ValueError("hess uses the kinetics record's own reaction energy and a spe=thm[:rep] mapping")
            kinetics = _resolve(session, Kinetics, target_ref, "kin_")
            mapping, selection = {}, {}
            for entry_ref, value in (thermo_mapping or {}).items():
                thermo_ref, _, representation = value.partition(":")
                entry = _resolve(session, SpeciesEntry, entry_ref, "spe_")
                mapping[entry.id] = _resolve(session, Thermo, thermo_ref, "thm_")
                if representation:
                    selection[entry.id] = representation
            return compare_hess(kinetics, mapping, representations=selection)
        if reverse_kinetics_ref is not None or thermo_mapping:
            raise ValueError("reverse kinetics and thermo mapping apply only to thermo-kinetics")
        thermo = _resolve(session, Thermo, target_ref, "thm_")
        if check == "thermo":
            neighbour = (_resolve(session, Thermo, comparison_thermo_ref, "thm_")
                         if comparison_thermo_ref is not None else None)
            return compare_thermo(thermo, comparison=neighbour, temperature_grid=temperature_grid)
        if check == "gibbs-self":
            if comparison_thermo_ref is not None or temperature_grid:
                raise ValueError("gibbs-self uses the target thermo's own stored Gibbs point temperatures")
            return compare_gibbs(thermo)
        if check == "formation-0k-298k":
            if comparison_thermo_ref is not None or temperature_grid:
                raise ValueError("formation-0k-298k takes a thermo reference alone")
            return compare_formation_0k(thermo)
        if check == "kirchhoff":
            neighbour = (_resolve(session, Thermo, comparison_thermo_ref, "thm_")
                         if comparison_thermo_ref is not None else None)
            return compare_kirchhoff(thermo, comparison=neighbour, temperature_grid=temperature_grid)
        if check == "external-cp":
            if comparison_thermo_ref is not None or temperature_grid:
                raise ValueError("external-cp uses observation temperatures and the target thermo")
            from app.services.external_comparison import cp
            result = cp.compare_thermo_with_cp_observations(session, thermo.id)
            return AdvisoryResult(thermo, cp.RUNNER, cp.EXTERNAL_CP_COMPARISON,
                                  cp.findings_for_result(result),
                                  result.inputs_json)
        raise ValueError("unknown advisory check")


def invoke(session, *, commit=False, **request):
    """Dry-run by default; commit=True stages one append for caller transaction control."""
    result = compare(session, **request)
    row = record_result(session, result, outcome=outcome_of_result(result)) if commit else None
    return result, row


def current(session, **request):
    """Resolve live inputs before classifying this check's own latest row."""
    result = compare(session, **request)
    return currency(session, result)

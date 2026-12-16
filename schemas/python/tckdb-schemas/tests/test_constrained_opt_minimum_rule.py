"""A conformer whose primary optimisation states constraints is not held to the species-minimum rule.

The optimisation stops at a constrained point, not at a stationary point of the molecule, so a frequency on that
conformer may carry an imaginary mode without contradicting the declared minimum. A frequency on an unconstrained
optimisation is judged exactly as before.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tckdb_schemas.bundle_source_rules import (
    is_constrained_geometry_search,
    minimum_rule_exempt_calculation_keys,
    minimum_rule_exempt_conformer_keys,
)
from tckdb_schemas.workflows.computed_reaction_upload import BundleSpeciesIn
from tckdb_schemas.workflows.computed_species_upload import ComputedSpeciesUploadRequest
from tckdb_schemas.workflows.conformer_upload import ConformerUploadRequest

_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LOT = {"method": "B3LYP", "basis": "6-31G(d)"}
_CH4 = "5\nCH4\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\nH -0.629 0.629 -0.629\nH 0.629 -0.629 -0.629"
_STRETCHED = "5\nCH4\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\nH -0.629 0.629 -0.629\nH 1.4 -1.4 -1.4"
_BOND = {"constraint_index": 1, "constraint_kind": "bond", "atom1_index": 1, "atom2_index": 5}
_IMAGINARY = {"n_imag": 1, "imag_freq_cm1": -500.0}


def _opt(key: str, *, constrained: bool) -> dict:
    calc = {"key": key, "type": "opt", "software_release": _SOFTWARE, "level_of_theory": _LOT, "opt_converged": True}
    if constrained:
        calc["constraints"] = [dict(_BOND)]
    return calc


def _freq(key: str, **anchor) -> dict:
    return {
        "key": key,
        "type": "freq",
        "software_release": _SOFTWARE,
        "level_of_theory": _LOT,
        "freq_n_imag": 1,
        "freq_imag_freq_cm1": -500.0,
        **anchor,
    }


def _species(calculations: list[dict], *, constrained: bool = True) -> dict:
    return {
        "key": "ch4",
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {"key": "stretched", "geometry": {"key": "g-stretched", "xyz_text": _STRETCHED}, "calculation": _opt("opt-s", constrained=constrained)},
            {"key": "minimum", "geometry": {"key": "g-min", "xyz_text": _CH4}, "calculation": _opt("opt-m", constrained=False)},
        ],
        "calculations": calculations,
    }


def _codes(species: BundleSpeciesIn) -> list[str]:
    return [finding.code for finding in species.stationary_point_findings()]


def test_only_an_optimisation_with_constraints_is_a_constrained_geometry_search() -> None:
    species = BundleSpeciesIn.model_validate(_species([]))
    stretched, minimum = (c.calculation for c in species.conformers)
    assert is_constrained_geometry_search(stretched)
    assert not is_constrained_geometry_search(minimum)


def test_a_scan_coordinate_is_not_a_constraint() -> None:
    class Calc:
        type = "scan"
        constraints = [object()]

    assert not is_constrained_geometry_search(Calc())

    class OptWithoutConstraints:
        type = "opt"
        constraints: list = []

    assert not is_constrained_geometry_search(OptWithoutConstraints())


@pytest.mark.parametrize(
    "anchor",
    [{"conformer_key": "stretched", "geometry_key": "g-stretched"}, {"geometry_key": "g-stretched"}],
    ids=["by conformer_key", "by geometry_key"],
)
def test_a_frequency_anchored_to_a_constrained_conformer_is_not_judged(anchor: dict) -> None:
    species = BundleSpeciesIn.model_validate(_species([_freq("f", **anchor)]))
    assert minimum_rule_exempt_conformer_keys(species.conformers) == {"stretched"}
    assert minimum_rule_exempt_calculation_keys(species.conformers, species.calculations) == {"f"}
    assert "n_imag_contradicts_minimum" not in _codes(species)


@pytest.mark.parametrize(
    "anchor",
    [{"conformer_key": "minimum", "geometry_key": "g-min"}, {"geometry_key": "g-min"}],
    ids=["by conformer_key", "by geometry_key"],
)
def test_a_frequency_anchored_to_an_unconstrained_conformer_is_still_refused(anchor: dict) -> None:
    with pytest.raises(ValidationError) as caught:
        BundleSpeciesIn.model_validate(_species([_freq("f", **anchor)]))
    assert "n_imag_contradicts_minimum" in str(caught.value)


def test_a_frequency_that_names_no_conformer_is_not_exempt() -> None:
    species = BundleSpeciesIn.model_validate(_species([]))

    class Unanchored:
        key = "f"
        conformer_key = None
        geometry_key = None

    class OnAGeometryNoConformerDeclares:
        key = "g"
        conformer_key = None
        geometry_key = "g-elsewhere"

    assert minimum_rule_exempt_calculation_keys(species.conformers, [Unanchored(), OnAGeometryNoConformerDeclares()]) == set()


def test_the_conformers_own_unconstrained_primary_is_not_exempt() -> None:
    species = BundleSpeciesIn.model_validate(_species([], constrained=False))
    assert minimum_rule_exempt_conformer_keys(species.conformers) == set()


def _computed_species_opt(constrained: bool) -> dict:
    calc = _opt("opt0", constrained=constrained)
    calc["opt_result"] = {"converged": calc.pop("opt_converged")}
    return calc


def _computed_species(*, constrained: bool) -> dict:
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": _STRETCHED},
                "primary_calculation": _computed_species_opt(constrained),
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": _SOFTWARE,
                        "level_of_theory": _LOT,
                        "freq_result": dict(_IMAGINARY),
                    }
                ],
            }
        ],
    }


def test_computed_species_exempts_the_frequencies_of_a_constrained_conformer() -> None:
    ComputedSpeciesUploadRequest.model_validate(_computed_species(constrained=True))


def test_computed_species_still_refuses_the_same_frequency_on_an_unconstrained_conformer() -> None:
    with pytest.raises(ValidationError) as caught:
        ComputedSpeciesUploadRequest.model_validate(_computed_species(constrained=False))
    assert "n_imag_contradicts_minimum" in str(caught.value)


def _conformer_upload(*, constrained: bool) -> dict:
    calculation = {"type": "opt", "software_release": _SOFTWARE, "level_of_theory": _LOT}
    if constrained:
        calculation["constraints"] = [dict(_BOND)]
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "geometry": {"xyz_text": _STRETCHED},
        "calculation": calculation,
        "additional_calculations": [
            {"type": "freq", "software_release": _SOFTWARE, "level_of_theory": _LOT, "freq_result": dict(_IMAGINARY)}
        ],
    }


def test_conformer_upload_exempts_the_frequencies_of_a_constrained_primary() -> None:
    request = ConformerUploadRequest.model_validate(_conformer_upload(constrained=True))
    assert "n_imag_contradicts_minimum" not in [f.code for f in request.stationary_point_findings()]


def test_conformer_upload_still_refuses_the_same_frequency_on_an_unconstrained_primary() -> None:
    with pytest.raises(ValidationError) as caught:
        ConformerUploadRequest.model_validate(_conformer_upload(constrained=False))
    assert "n_imag_contradicts_minimum" in str(caught.value)


def test_an_exempt_frequency_still_gets_the_completeness_finding() -> None:
    """The exemption drops the verdict on the modes; a mode list shorter than 3N - 6 is still called out."""
    short = _freq("f", conformer_key="stretched", geometry_key="g-stretched")
    short["freq_frequencies_cm1"] = [-500.0, 1300.0, 1500.0]
    species = BundleSpeciesIn.model_validate(_species([short]))
    assert minimum_rule_exempt_calculation_keys(species.conformers, species.calculations) == {"f"}
    codes = _codes(species)
    assert "n_imag_contradicts_minimum" not in codes
    assert "freq_list_incomplete_for_geometry" in codes, codes


def _refined(conformer: str, *, parent: str, constrained: bool = False) -> dict:
    calc = _opt("full", constrained=constrained)
    calc.update(
        {
            "conformer_key": conformer,
            "geometry_key": f"g-{conformer}",
            "depends_on": [{"parent_calculation_key": parent, "role": "optimized_from"}],
        }
    )
    return calc


def test_a_constrained_pre_optimisation_refined_by_a_later_optimisation_is_judged_by_the_refinement() -> None:
    species = BundleSpeciesIn.model_validate(_species([_refined("stretched", parent="opt-s")]))
    assert is_constrained_geometry_search(species.conformers[0].calculation)
    assert minimum_rule_exempt_conformer_keys(species.conformers) == {"stretched"}, "without the anchored calculations"
    assert minimum_rule_exempt_conformer_keys(species.conformers, species.calculations) == set()
    assert minimum_rule_exempt_calculation_keys(species.conformers, species.calculations) == set()


def test_a_frequency_on_a_refined_constrained_pre_optimisation_is_refused() -> None:
    with pytest.raises(ValidationError) as caught:
        BundleSpeciesIn.model_validate(
            _species([_refined("stretched", parent="opt-s"), _freq("f", conformer_key="stretched", geometry_key="g-stretched")])
        )
    assert "n_imag_contradicts_minimum" in str(caught.value)


def test_a_refinement_that_is_itself_constrained_keeps_the_conformer_exempt() -> None:
    species = BundleSpeciesIn.model_validate(
        _species([_refined("stretched", parent="opt-s", constrained=True), _freq("f", conformer_key="stretched", geometry_key="g-stretched")])
    )
    assert minimum_rule_exempt_conformer_keys(species.conformers, species.calculations) == {"stretched"}
    assert "n_imag_contradicts_minimum" not in _codes(species)


def test_an_optimisation_that_is_not_optimized_from_the_constrained_one_does_not_replace_it() -> None:
    other = _refined("stretched", parent="opt-m")
    species = BundleSpeciesIn.model_validate(_species([other, _freq("f", conformer_key="stretched", geometry_key="g-stretched")]))
    assert minimum_rule_exempt_conformer_keys(species.conformers, species.calculations) == {"stretched"}

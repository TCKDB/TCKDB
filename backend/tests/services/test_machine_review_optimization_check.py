"""The optimisation check the reviewer is given: what is computed from stored rows and which verdict it reaches."""

from __future__ import annotations

import json

import pytest

from app.db.models.calculation import CalculationGeometryValidation, CalculationInputGeometry, CalculationOptResult
from app.db.models.common import (
    ArtifactKind,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationInputGeometrySource,
    CalculationType,
    ValidationStatus,
)
from app.schemas.fragments.geometry import GeometryPayload
from app.services.geometry_resolution import resolve_geometry_payload
from app.services.geometry_validation import DEFAULT_RMSD_WARNING_THRESHOLD
from app.services.input_geometry_extraction import (
    InputGeometryOutcomeKind,
    _atoms_to_xyz_text,
    extract_and_link_input_geometry,
    extract_input_geometry,
)
from app.services.machine_review.agent import optimization_check as oc
from app.services.machine_review.agent.optimization_check import (
    ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM,
    ALREADY_OPTIMIZED_MAX_STEPS,
    LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM,
    classify_optimization,
    make_optimization_check_provider,
    optimization_check_payload,
    optimization_check_targets,
)
from tests.services.scientific_read._factories import (
    attach_dependency,
    attach_geometry_atoms,
    attach_input_geometry,
    attach_output_geometry,
    make_calculation,
    make_geometry,
    make_lot,
    make_software_release,
    make_species,
    make_species_entry,
)

WATER = [[0.0, 0.0, 0.1173], [0.0, 0.7572, -0.4692], [0.0, -0.7572, -0.4692]]
SYMBOLS = ["O", "H", "H"]


def _classify(**over):
    base = {
        "n_steps": 8,
        "converged": True,
        "rmsd_angstrom": 0.4,
        "large_change_threshold_angstrom": 1.0,
    }
    return classify_optimization(**{**base, **over})


# --- the verdict -------------------------------------------------------------------------------------


def test_the_thresholds_are_named_and_the_large_change_default_is_the_stored_validation_default():
    assert ALREADY_OPTIMIZED_MAX_STEPS == 2
    assert ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM == 0.01
    assert LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM == DEFAULT_RMSD_WARNING_THRESHOLD == 1.0


def test_a_one_step_converged_opt_that_barely_moved_is_an_already_optimised_start_and_its_twin_is_ok():
    assert _classify(n_steps=1, rmsd_angstrom=0.0002) == ("already_optimized_start", [])
    assert _classify(n_steps=8, rmsd_angstrom=0.0002) == ("ok", [])
    assert _classify(n_steps=1, rmsd_angstrom=0.2) == ("ok", [])


def test_a_non_converged_opt_is_not_converged_before_anything_else():
    assert _classify(converged=False, rmsd_angstrom=0.0)[0] == "not_converged"
    assert _classify(converged=False, rmsd_angstrom=1.6)[0] == "not_converged"
    assert _classify(converged=False, n_steps=None, rmsd_angstrom=None)[0] == "not_converged"


def test_a_change_above_the_threshold_is_a_large_change_and_one_below_is_not():
    assert _classify(rmsd_angstrom=1.6) == ("large_change", [])
    assert _classify(rmsd_angstrom=0.4)[0] == "ok"
    assert _classify(rmsd_angstrom=1.0)[0] == "ok"
    assert _classify(rmsd_angstrom=0.6, large_change_threshold_angstrom=0.5)[0] == "large_change"
    assert _classify(n_steps=1, rmsd_angstrom=1.6)[0] == "large_change"


def test_missing_facts_give_unknown_and_name_what_is_missing():
    verdict, because = _classify(
        n_steps=None, converged=None, rmsd_angstrom=None, rmsd_unknown_reason="no_input_geometry"
    )
    assert verdict == "unknown"
    assert because == ["n_steps_not_recorded", "convergence_not_recorded", "no_input_geometry"]
    verdict, because = _classify(n_steps=None, rmsd_angstrom=0.4)
    assert (verdict, because) == ("unknown", ["n_steps_not_recorded"])
    verdict, because = _classify(rmsd_angstrom=None, rmsd_unknown_reason="atoms_differ")
    assert (verdict, because) == ("unknown", ["atoms_differ"])
    verdict, because = _classify(converged=None)
    assert (verdict, because) == ("unknown", ["convergence_not_recorded"])


def test_an_input_that_is_the_output_row_is_a_placeholder_whatever_the_step_count():
    for steps in (1, 15):
        verdict, because = _classify(n_steps=steps, rmsd_angstrom=0.0, input_is_output=True)
        assert verdict == "unknown" and because == ["input_is_output"]
    verdict, because = _classify(n_steps=None, rmsd_angstrom=0.0, input_is_output=True)
    assert verdict == "unknown" and because == ["n_steps_not_recorded", "input_is_output"]
    assert _classify(n_steps=1, converged=False, rmsd_angstrom=0.0, input_is_output=True)[0] == "not_converged"


def test_a_short_opt_that_never_recorded_convergence_is_not_an_already_optimised_start():
    verdict, because = _classify(n_steps=1, converged=None, rmsd_angstrom=0.0002)
    assert (verdict, because) == ("unknown", ["convergence_not_recorded"])


# --- rows --------------------------------------------------------------------------------------------


def _geometry(session, coords=WATER, symbols=SYMBOLS):
    geometry = make_geometry(session, natoms=len(symbols))
    attach_geometry_atoms(session, geometry=geometry, symbols=symbols, coords=[list(c) for c in coords])
    return geometry


def _shifted(delta):
    return [[x + delta, y, z] for x, y, z in WATER]


def _stretched(factor):
    return [[x, y * factor, z] for x, y, z in WATER]


def _owned(session, type_):
    entry = make_species_entry(session, make_species(session))
    return make_calculation(session, type=type_, species_entry_id=entry.id)


def _opt(session, *, lot=None, n_steps=None, converged=True, with_result=True):
    calc = _owned(session, CalculationType.opt)
    if lot is not None:
        calc.lot_id = lot.id
        session.flush()
    if with_result:
        session.add(CalculationOptResult(calculation_id=calc.id, converged=converged, n_steps=n_steps))
        session.flush()
    return calc


def _check(session, calc, offered=None):
    offered = offered if offered is not None else frozenset({("calculation", str(calc.id))})
    return optimization_check_payload(session, calc.id, offered)


def test_a_one_step_opt_started_from_the_converged_geometry_of_its_parent_is_an_already_optimised_start(db_session):
    lot = make_lot(db_session)
    parent = _opt(db_session, lot=lot, n_steps=14)
    converged = _geometry(db_session)
    attach_output_geometry(db_session, calculation=parent, geometry=converged)
    child = _opt(db_session, lot=lot, n_steps=1)
    attach_input_geometry(db_session, calculation=child, geometry=converged)
    attach_output_geometry(db_session, calculation=child, geometry=_geometry(db_session, _shifted(0.0001)))
    attach_dependency(db_session, parent=parent, child=child, role=CalculationDependencyRole.optimized_from)

    status, payload = _check(db_session, child, frozenset({("calculation", str(child.id)), ("calculation", str(parent.id))}))

    assert status == "ok"
    assert payload["verdict"] == "already_optimized_start" and payload["unknown_because"] == []
    assert (payload["n_steps"], payload["converged"]) == (1, True)
    assert payload["rmsd_angstrom"] < ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM
    assert payload["rmsd_source"] == "computed"
    assert payload["input_from"] == {
        "public_ref": parent.public_ref,
        "record_type": "calculation",
        "record_ref": str(parent.id),
        "type": "opt",
        "level": "wb97xd/def2tzvp",
        "same_level": True,
        "link": "optimized_from",
    }
    json.dumps(payload)


def test_the_source_calculation_is_named_without_a_record_ref_when_it_was_not_offered_and_differs_in_level(db_session):
    parent = _opt(db_session, lot=make_lot(db_session, method="b3lyp", basis="6-31g"), n_steps=9)
    converged = _geometry(db_session)
    attach_output_geometry(db_session, calculation=parent, geometry=converged)
    child = _opt(db_session, lot=make_lot(db_session), n_steps=6)
    attach_input_geometry(db_session, calculation=child, geometry=converged)
    attach_output_geometry(db_session, calculation=child, geometry=_geometry(db_session, _shifted(0.3)))
    attach_dependency(db_session, parent=parent, child=child)

    _, payload = _check(db_session, child)

    source = payload["input_from"]
    assert source["public_ref"] == parent.public_ref and source["same_level"] is False
    assert "record_ref" not in source and "record_type" not in source
    assert source["level"] != "wb97xd/def2tzvp"


def test_a_producing_calculation_is_found_from_a_shared_geometry_only_when_it_was_offered(db_session):
    producer = _opt(db_session, n_steps=7)
    shared = _geometry(db_session)
    attach_output_geometry(db_session, calculation=producer, geometry=shared)
    child = _opt(db_session, n_steps=5)
    attach_input_geometry(db_session, calculation=child, geometry=shared)
    attach_output_geometry(db_session, calculation=child, geometry=_geometry(db_session, _shifted(0.2)))

    _, hidden = _check(db_session, child)
    assert hidden["input_from"] is None

    _, shown = _check(db_session, child, frozenset({("calculation", str(child.id)), ("calculation", str(producer.id))}))
    assert shown["input_from"]["public_ref"] == producer.public_ref
    assert shown["input_from"]["link"] == "output_geometry"
    assert shown["input_from"]["record_ref"] == str(producer.id)


def test_a_shared_geometry_names_the_opt_that_produced_it_before_a_freq_that_re_emitted_it(db_session):
    freq = _owned(db_session, CalculationType.freq)
    producer = _opt(db_session, n_steps=7)
    shared = _geometry(db_session)
    attach_output_geometry(db_session, calculation=freq, geometry=shared)
    attach_output_geometry(db_session, calculation=producer, geometry=shared, role=CalculationGeometryRole.initial)
    child = _opt(db_session, n_steps=5)
    attach_input_geometry(db_session, calculation=child, geometry=shared)
    attach_output_geometry(db_session, calculation=child, geometry=_geometry(db_session, _shifted(0.2)))
    offered = frozenset({("calculation", str(c.id)) for c in (child, producer, freq)})

    _, payload = _check(db_session, child, offered)

    assert payload["input_from"]["public_ref"] == producer.public_ref and payload["input_from"]["type"] == "opt"


def test_a_non_converged_opt_is_not_converged(db_session):
    calc = _opt(db_session, n_steps=100, converged=False)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _shifted(0.2)))
    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "not_converged" and payload["converged"] is False


def test_a_large_geometry_change_without_a_stored_validation_uses_the_default_threshold_and_a_computed_rmsd(db_session):
    calc = _opt(db_session, n_steps=30)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _stretched(3.0)))
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "large_change"
    assert payload["rmsd_source"] == "computed" and payload["rmsd_angstrom"] > 1.0
    assert payload["large_change_threshold_angstrom"] == 1.0 and payload["threshold_source"] == "default"


def _validation(session, calc, input_geometry, output_geometry, *, rmsd, threshold):
    session.add(
        CalculationGeometryValidation(
            calculation_id=calc.id,
            input_geometry_id=input_geometry.id if input_geometry is not None else None,
            output_geometry_id=output_geometry.id,
            species_smiles="O",
            is_isomorphic=True,
            rmsd=rmsd,
            validation_status=ValidationStatus.passed,
            rmsd_warning_threshold=threshold,
        )
    )
    session.flush()


def test_a_stored_validation_for_the_same_geometry_pair_supplies_the_rmsd_and_the_threshold(db_session):
    calc = _opt(db_session, n_steps=12)
    start, end = _geometry(db_session, _shifted(0.1)), _geometry(db_session)
    attach_input_geometry(db_session, calculation=calc, geometry=start)
    attach_output_geometry(db_session, calculation=calc, geometry=end)
    _validation(db_session, calc, start, end, rmsd=0.7, threshold=0.5)

    _, payload = _check(db_session, calc)

    assert payload["rmsd_angstrom"] == 0.7 and payload["rmsd_source"] == "geometry_validation"
    assert payload["large_change_threshold_angstrom"] == 0.5 and payload["threshold_source"] == "geometry_validation"
    assert payload["verdict"] == "large_change"


def test_a_stored_validation_for_another_geometry_pair_is_not_trusted_and_the_rmsd_is_recomputed(db_session):
    calc = _opt(db_session, n_steps=12)
    stale, start, end = _geometry(db_session, _shifted(5.0)), _geometry(db_session, _stretched(1.01)), _geometry(db_session)
    attach_input_geometry(db_session, calculation=calc, geometry=start)
    attach_output_geometry(db_session, calculation=calc, geometry=end)
    _validation(db_session, calc, stale, end, rmsd=3.0, threshold=0.5)

    _, payload = _check(db_session, calc)

    assert payload["rmsd_source"] == "computed" and payload["rmsd_angstrom"] < 0.1
    assert payload["verdict"] == "ok"
    assert payload["large_change_threshold_angstrom"] == 0.5 and payload["threshold_source"] == "geometry_validation"


def test_an_opt_with_no_step_count_no_result_and_no_geometry_is_unknown_and_says_what_is_missing(db_session):
    calc = _opt(db_session, with_result=False)
    status, payload = _check(db_session, calc)
    assert status == "ok" and payload["verdict"] == "unknown"
    assert payload["n_steps"] is None and payload["converged"] is None
    assert payload["rmsd_angstrom"] is None and payload["rmsd_source"] is None
    assert payload["unknown_because"] == [
        "n_steps_not_recorded",
        "convergence_not_recorded",
        "no_input_geometry",
    ]


def test_an_output_geometry_without_an_input_geometry_is_unknown_for_the_input(db_session):
    calc = _opt(db_session, n_steps=9)
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "unknown" and payload["unknown_because"] == ["no_input_geometry"]
    assert payload["n_steps"] == 9 and payload["input_geometry_source"] is None


def test_an_output_that_is_missing_is_named(db_session):
    calc = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    _, payload = _check(db_session, calc)
    assert payload["unknown_because"] == ["no_output_geometry"]


def test_geometries_with_different_atoms_have_no_rmsd(db_session):
    calc = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, WATER[:2], SYMBOLS[:2]))
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    _, payload = _check(db_session, calc)
    assert payload["rmsd_angstrom"] is None and payload["unknown_because"] == ["atoms_differ"]
    swapped = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=swapped, geometry=_geometry(db_session, WATER, ["H", "O", "H"]))
    attach_output_geometry(db_session, calculation=swapped, geometry=_geometry(db_session))
    assert _check(db_session, swapped)[1]["unknown_because"] == ["atoms_differ"]


def test_a_declared_input_that_is_the_output_row_is_a_placeholder_and_not_an_optimised_start(db_session):
    calc = _opt(db_session, n_steps=15)
    same = _geometry(db_session)
    attach_input_geometry(db_session, calculation=calc, geometry=same)
    attach_output_geometry(db_session, calculation=calc, geometry=same)
    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "unknown" and payload["unknown_because"] == ["input_is_output"]
    assert payload["rmsd_angstrom"] is None and payload["rmsd_source"] is None
    assert payload["input_is_output"] is True

    short = _opt(db_session, n_steps=1)
    other = _geometry(db_session)
    attach_input_geometry(db_session, calculation=short, geometry=other)
    attach_output_geometry(db_session, calculation=short, geometry=other)
    _, short_payload = _check(db_session, short)
    assert short_payload["verdict"] == "unknown" and short_payload["unknown_because"] == ["input_is_output"]
    assert short_payload["rmsd_angstrom"] is None and short_payload["rmsd_source"] is None
    assert short_payload["input_is_output"] is True

    distinct = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=distinct, geometry=_geometry(db_session, _shifted(0.2)))
    attach_output_geometry(db_session, calculation=distinct, geometry=_geometry(db_session))
    assert _check(db_session, distinct)[1]["input_is_output"] is False


def test_the_input_geometry_source_is_reported(db_session):
    calc = _opt(db_session, n_steps=9)
    link = attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _shifted(0.2)))
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    assert _check(db_session, calc)[1]["input_geometry_source"] == "deposited"
    link.source = CalculationInputGeometrySource.extracted_from_artifact
    db_session.flush()
    assert _check(db_session, calc)[1]["input_geometry_source"] == "extracted_from_artifact"


def test_the_final_output_is_used_and_the_lowest_input_order(db_session):
    calc = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _shifted(0.2)), input_order=1)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _shifted(9.0)), input_order=2)
    attach_output_geometry(
        db_session, calculation=calc, geometry=_geometry(db_session, _shifted(40.0)), role=CalculationGeometryRole.initial, output_order=1
    )
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session), role=CalculationGeometryRole.final, output_order=2)
    _, payload = _check(db_session, calc)
    assert payload["rmsd_angstrom"] == pytest.approx(0.0, abs=1e-6)  # a pure translation is aligned away


def test_a_calculation_that_is_not_an_optimisation_or_does_not_exist_is_not_available(db_session):
    freq = _owned(db_session, CalculationType.freq)
    status, payload = _check(db_session, freq)
    assert (status, payload["error"], payload["reason"]) == ("not_available", "not_available", "not_an_optimization")
    status, payload = optimization_check_payload(db_session, 987654321, frozenset())
    assert (status, payload["reason"]) == ("not_available", "record_not_found")


def test_the_targets_are_the_offered_optimisations_in_id_order_and_skip_everything_else(db_session):
    first, second = _opt(db_session), _opt(db_session)
    freq = _owned(db_session, CalculationType.freq)
    offered = frozenset(
        {
            ("calculation", str(second.id)),
            ("calculation", str(first.id)),
            ("calculation", str(freq.id)),
            ("calculation", "777777777"),
            ("calculation", "not-an-id"),
            ("thermo", str(first.id)),
        }
    )
    assert optimization_check_targets(db_session, offered) == (
        ("calculation", str(first.id)),
        ("calculation", str(second.id)),
    )
    assert optimization_check_targets(db_session, frozenset()) == ()


def test_the_provider_answers_for_a_pair_and_rolls_its_session_back(db_session):
    calc = _opt(db_session, n_steps=9)
    closed = []

    class Session:
        def __enter__(self):
            return db_session

        def __exit__(self, *exc):
            closed.append(True)

    provider = make_optimization_check_provider(lambda: Session(), frozenset({("calculation", str(calc.id))}))
    status, payload = provider("calculation", str(calc.id))
    assert status == "ok" and payload["record_ref"] == str(calc.id) and closed == [True]
    assert provider("calculation", "abc")[0] == "not_available"


def test_a_payload_stays_small_and_ascii(db_session):
    calc = _opt(db_session, n_steps=9)
    attach_input_geometry(db_session, calculation=calc, geometry=_geometry(db_session, _shifted(0.2)))
    attach_output_geometry(db_session, calculation=calc, geometry=_geometry(db_session))
    _, payload = _check(db_session, calc)
    text = json.dumps(payload)
    assert text.isascii() and len(text) < 1024
    assert oc.OPTIMIZATION_VERDICTS == (
        "not_converged",
        "large_change",
        "already_optimized_start",
        "ok",
        "unknown",
    )
    assert payload["verdict"] in oc.OPTIMIZATION_VERDICTS


# A Gaussian optimisation log whose first ("Input orientation") geometry is the water below.
_WATER_LOG = """\
 Entering Gaussian System, Link 0=g16
                          Input orientation:
 ---------------------------------------------------------------------
 Center     Atomic      Atomic             Coordinates (Angstroms)
 Number     Number       Type             X           Y           Z
 ---------------------------------------------------------------------
      1          8           0        0.000000    0.000000    0.118351
      2          1           0        0.000000    0.761187   -0.469725
      3          1           0        0.000000   -0.761187   -0.469725
 ---------------------------------------------------------------------
"""


def _water_opt_started_at_its_output(session, *, n_steps, converged=True, deposited_placeholder=False):
    """An opt whose stored output geometry is exactly the first geometry of ``_WATER_LOG``."""
    species = make_species(session, smiles="O")
    entry = make_species_entry(session, species)
    release = make_software_release(session, name="Gaussian", version="16")
    calc = make_calculation(
        session, type=CalculationType.opt, species_entry_id=entry.id, software_release_id=release.id
    )
    session.add(CalculationOptResult(calculation_id=calc.id, converged=converged, n_steps=n_steps))
    parsed = extract_input_geometry(
        software="gaussian", artifact_kind=ArtifactKind.output_log, text=_WATER_LOG
    )
    output = resolve_geometry_payload(session, GeometryPayload(xyz_text=_atoms_to_xyz_text(parsed.atoms)))
    attach_output_geometry(session, calculation=calc, geometry=output)
    if deposited_placeholder:
        attach_input_geometry(session, calculation=calc, geometry=output)
    session.flush()
    return calc, output


def _read_the_log(session, calc):
    return extract_and_link_input_geometry(session, calc, candidates=[(ArtifactKind.output_log, _WATER_LOG)])


def test_a_start_read_from_the_log_that_equals_the_output_is_an_already_optimised_start(db_session):
    calc, output = _water_opt_started_at_its_output(db_session, n_steps=1)
    assert _check(db_session, calc)[1]["unknown_because"] == ["no_input_geometry"]

    assert _read_the_log(db_session, calc).kind is InputGeometryOutcomeKind.identical_to_output

    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "already_optimized_start" and payload["unknown_because"] == []
    assert payload["input_is_output"] is False
    assert payload["rmsd_angstrom"] == 0.0 and payload["rmsd_source"] == "computed"
    assert payload["input_geometry_source"] == "extracted_from_artifact"
    links = db_session.query(CalculationInputGeometry).filter_by(calculation_id=calc.id).all()
    assert [(link.geometry_id, link.input_order) for link in links] == [(output.id, 1)]


def test_reading_the_log_turns_a_deposited_placeholder_into_an_extracted_start(db_session):
    calc, output = _water_opt_started_at_its_output(db_session, n_steps=2, deposited_placeholder=True)
    before = _check(db_session, calc)[1]
    assert before["verdict"] == "unknown" and before["unknown_because"] == ["input_is_output"]

    assert _read_the_log(db_session, calc).kind is InputGeometryOutcomeKind.identical_to_output

    _, payload = _check(db_session, calc)
    assert payload["verdict"] == "already_optimized_start" and payload["input_is_output"] is False
    assert payload["input_geometry_source"] == "extracted_from_artifact"
    links = db_session.query(CalculationInputGeometry).filter_by(calculation_id=calc.id).all()
    assert len(links) == 1 and links[0].geometry_id == output.id


def test_reading_the_log_twice_changes_nothing_the_second_time(db_session):
    calc, output = _water_opt_started_at_its_output(db_session, n_steps=1)
    assert _read_the_log(db_session, calc).kind is InputGeometryOutcomeKind.identical_to_output
    assert _read_the_log(db_session, calc).kind is InputGeometryOutcomeKind.identical_to_output
    links = db_session.query(CalculationInputGeometry).filter_by(calculation_id=calc.id).all()
    assert len(links) == 1 and links[0].geometry_id == output.id
    assert _check(db_session, calc)[1]["verdict"] == "already_optimized_start"


def test_a_read_start_that_equals_the_output_still_yields_not_converged_and_the_step_threshold(db_session):
    unconverged, _ = _water_opt_started_at_its_output(db_session, n_steps=1, converged=False)
    _read_the_log(db_session, unconverged)
    assert _check(db_session, unconverged)[1]["verdict"] == "not_converged"

    long_run, _ = _water_opt_started_at_its_output(db_session, n_steps=5)
    _read_the_log(db_session, long_run)
    payload = _check(db_session, long_run)[1]
    assert payload["verdict"] == "unknown" and payload["unknown_because"] == ["start_equals_output_after_steps"]

    unrecorded, _ = _water_opt_started_at_its_output(db_session, n_steps=None)
    _read_the_log(db_session, unrecorded)
    payload = _check(db_session, unrecorded)[1]
    assert payload["verdict"] == "unknown" and payload["unknown_because"] == ["n_steps_not_recorded"]

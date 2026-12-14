"""The sentences for a Hessian stored after a rigid alignment, and for a frame that still does not fit."""

from __future__ import annotations

from tckdb_schemas.deposit_warning_messages import context_problems, render_message

ALIGNED = "hessian_frame_aligned_to_input_geometry"
MISMATCH = "hessian_not_stored_geometry_mismatch"
CONTEXT = {
    "rotation_angle_deg": 0.648,
    "max_deviation_angstrom": 3e-11,
    "rms_deviation_angstrom": 2e-11,
    "tolerance_angstrom": 0.001,
    "depositor_supplied": {"artifact_filename": "freq.out"},
}


def test_the_aligned_sentence_carries_the_angle_the_residual_and_the_tolerance() -> None:
    message = render_message(ALIGNED, CONTEXT)
    assert "0.648 degrees" in message
    assert "3e-11 Angstrom at most" in message
    assert "2e-11 Angstrom RMS" in message
    assert "0.001 Angstrom" in message
    assert "freq.out" not in message


def test_the_aligned_sentence_without_its_numbers_is_the_fixed_one() -> None:
    fixed = render_message(ALIGNED, None)
    assert "rigid motion" in fixed
    assert render_message(ALIGNED, {"rotation_angle_deg": 1.0}) == fixed


def test_a_translation_only_frame_is_not_called_a_rotation() -> None:
    message = render_message(ALIGNED, {**CONTEXT, "rotation_angle_deg": 0.0})
    assert "only by a translation" in message
    assert "rotation of" not in message
    assert "0.001 Angstrom" in message


def test_the_aligned_context_is_accepted() -> None:
    assert context_problems(ALIGNED, CONTEXT) == []


def test_a_frame_refusal_states_the_residual_and_the_tolerance() -> None:
    context = {"reason": "frame", "aligned_max_deviation_angstrom": 0.0203, "tolerance_angstrom": 0.001, "reflection": False}
    message = render_message(MISMATCH, context)
    assert "differs from the calculation's input geometry by up to 0.02 Angstrom after the best rotation" in message
    assert "0.001 Angstrom" in message
    assert "mirror image" not in message


def test_a_frame_refusal_names_a_mirror_image() -> None:
    context = {"reason": "frame", "aligned_max_deviation_angstrom": 1.4, "tolerance_angstrom": 0.001, "reflection": True}
    assert "is a mirror image of the calculation's input geometry" in render_message(MISMATCH, context)
    assert context_problems(MISMATCH, context) == []


def test_a_frame_refusal_without_the_residual_keeps_the_earlier_sentence() -> None:
    message = render_message(MISMATCH, {"reason": "frame"})
    assert "different atoms, order or orientation" in message


def test_a_frame_refusal_for_different_atoms_names_atoms_and_order() -> None:
    context = {"reason": "frame", "tolerance_angstrom": 0.001}
    message = render_message(MISMATCH, context)
    assert "different atoms or atom order" in message
    assert "orientation" not in message
    assert context_problems(MISMATCH, context) == []

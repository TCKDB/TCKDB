"""A NULL energy-transfer origin leaves the reproducibility snapshot of a stored solve unchanged."""

from __future__ import annotations

from app.db.models.common import ScientificOriginKind
from app.db.models.network_pdep import NetworkSolveEnergyTransfer
from app.services.reproducibility_rubric import _mapped_columns


def _row(**extra) -> NetworkSolveEnergyTransfer:
    return NetworkSolveEnergyTransfer(
        solve_id=1, scope="network_wide", model="single_exponential_down", alpha0_cm_inv=300.0, **extra
    )


def test_a_row_that_states_no_origin_snapshots_without_the_new_columns() -> None:
    """Regression guard: it passes before the columns exist, and must keep passing once they do."""
    columns = _mapped_columns(_row())
    assert "scientific_origin" not in columns
    assert "literature_id" not in columns


def test_a_row_that_states_an_origin_snapshots_it() -> None:
    columns = _mapped_columns(_row(scientific_origin=ScientificOriginKind.estimated))
    assert columns["scientific_origin"] == "estimated"

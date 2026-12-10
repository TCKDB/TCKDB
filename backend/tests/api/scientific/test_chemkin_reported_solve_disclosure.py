"""CHEMKIN export must not silently publish transcribed rates as its own.

A reported solve's rates were read out of a publication, not derived by this database. A mechanism file has no
field for provenance, only ``!`` comments that simulators routinely strip, so a reported solve's PLOG or Chebyshev
block written there would be indistinguishable from a derived one.

A reported solve is reference tier, and a selection never considers one, so the selected network export cannot be
asked for it. The export still checks the stored tier of the solve it resolved (``refuse_reference_solve``) and
fails closed. This test is a tripwire on both files: a file that reads network kinetics must carry that check, and
the retired ``include_reported`` switch must not come back.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_SERIALIZERS = (
    Path(__file__).parents[3] / "app" / "services" / "scientific_read" / "chemkin_serialize.py",
    # The selected network export writes network kinetics into CHEMKIN, so it must refuse a reference-tier solve.
    Path(__file__).parents[3] / "app" / "services" / "network_selection" / "export.py",
)

# Any of these appearing in the serializer means network kinetics have started
# reaching mechanism output.
_NETWORK_KINETICS_MARKERS = (
    "NetworkKinetics",
    "network_kinetics",
    "NetworkSolve",
    "network_solve",
)

# If they have, the tier of the solve must be read: a bare ``kind`` or ``model_kind`` is not a check (the serializer
# already uses both for classic kinetics, so a loose marker would pass while the hole is open).
_TIER_CHECK_MARKERS = (
    "refuse_reference_solve",
    "ReferenceSubjectShown",
    "is_reference_tier",
)

#: The retired switch and the annotation path it opened: a reported solve is never exported.
_RETIRED = ("include_reported", "reported_solve_requires_include_reported", "origin_note")


def _code(serializer: Path) -> str:
    source = serializer.read_text()
    # Comments and docstrings mention these words legitimately; only look at code.
    code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
    return re.sub(r'""".*?"""', "", code, flags=re.DOTALL)


@pytest.mark.parametrize("serializer", _SERIALIZERS, ids=lambda p: p.name)
def test_a_serializer_that_emits_network_kinetics_checks_the_tier_of_the_solve(serializer: Path) -> None:
    code = _code(serializer)
    if not any(marker in code for marker in _NETWORK_KINETICS_MARKERS):
        return  # No live gap: the export still covers only the classic table.

    assert any(marker in code for marker in _TIER_CHECK_MARKERS), (
        f"{serializer.name} now reads network kinetics but never reads the tier of the solve, so a reference-tier "
        "(reported) solve's rates could enter a mechanism file indistinguishable from rates this database derived. "
        "Check the stored basis of the solve and refuse a reference-tier one."
    )


@pytest.mark.parametrize("serializer", _SERIALIZERS, ids=lambda p: p.name)
def test_the_retired_reported_solve_switch_is_gone(serializer: Path) -> None:
    code = _code(serializer)
    assert not [name for name in _RETIRED if name in code]

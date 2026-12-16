"""Read the full point group an output log prints, to check a statmech's external symmetry number against it.

Only a line that prints the *full* point group is read: Gaussian ``Full point group`` and Q-Chem
``Molecular Point Group``. Never read, because they say nothing about the symmetry number:

* any ``Largest (concise) Abelian subgroup`` line (ethane is ``D3d``, and printed as its Abelian subgroup ``C2h``);
* Molpro's ``Point group`` (Molpro works in Abelian groups only);
* ORCA's thermochemistry ``Point Group`` line (the D2h-reduced group; its manual maps ``C-infinity-v`` to ``C2v``);
* Q-Chem's optimiser ``Point Group: c1`` line.

A log that prints no full point group is silent: a program run without symmetry (Q-Chem ``SYM_IGNORE``) prints none,
and Gaussian ``NoSymm`` still prints the full group, so nothing here tries to tell whether symmetry was switched off.

The reader notes the group on the session, per calculation, for the collector that checks the statmech records citing
that calculation (:func:`app.services.statmech_resolution.collect_statmech_external_symmetry_warnings`). Nothing is
stored or changed here, and nothing raises: artifact upload is canonical.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re

from sqlalchemy.orm import Session
from tckdb_schemas.symmetry_number import normalise_point_group

from app.db.models.calculation import Calculation
from app.db.models.common import ArtifactKind
from app.schemas.fragments.artifact import ArtifactIn
from app.services.deposit_warnings import POINT_GROUPS_KEY
from app.services.ess_software_detection import detect_software_from_text
from app.services.output_log_coverage import note_output_log_read

logger = logging.getLogger(__name__)

#: Line-anchored, so an echoed input line or a prose mention never matches.
_FULL_POINT_GROUP = {
    "gaussian": re.compile(r"^[ \t]*Full point group[ \t]+(\S+)", re.MULTILINE),
    "qchem": re.compile(r"^[ \t]*Molecular Point Group[ \t]+(\S+)", re.MULTILINE),
}


#: Where the program prints the frequencies. The group the frequencies were run at is the last one printed before it,
#: which in a multi-step composite log is not the last one in the file (a later step is a different geometry).
_FREQUENCY_BLOCK = {
    "gaussian": re.compile(r"^[ \t]*Harmonic frequencies", re.MULTILINE),
    "qchem": re.compile(r"VIBRATIONAL ANALYSIS"),
}


def parse_full_point_group(text: str) -> tuple[str, str] | None:
    """``(program, canonical point group)`` of the full point group the log prints, or ``None``.

    A log with a frequency block gives the last group printed before its last frequency block, the group of the
    geometry the frequencies were run at (a later step of a composite log is another geometry). A log without one
    gives the last group it prints, that of the final geometry. ``None`` for a program that prints no full group, for
    a log that prints none, and for a label that is not a finite point group.
    """
    program = detect_software_from_text(text)
    pattern = _FULL_POINT_GROUP.get(program or "")
    if pattern is None:
        return None
    frequency_blocks = list(_FREQUENCY_BLOCK[program].finditer(text)) if program in _FREQUENCY_BLOCK else []
    matches = pattern.findall(text[: frequency_blocks[-1].start()]) if frequency_blocks else []
    matches = matches or pattern.findall(text)
    if not matches:
        return None
    canonical = normalise_point_group(matches[-1])
    return None if canonical is None else (program, canonical)  # type: ignore[return-value]


def note_output_log_point_group(session: Session, calculation_id: int, program: str, point_group: str) -> None:
    """The output log of this calculation printed ``point_group`` (kept for the rest of the request)."""
    session.info.setdefault(POINT_GROUPS_KEY, {}).setdefault(calculation_id, set()).add((program, point_group))


def noted_point_group(session: Session, calculation_id: int) -> tuple[str, str] | None:
    """The one full point group the calculation's logs printed in this request; ``None`` when none, or when they differ."""
    seen = session.info.get(POINT_GROUPS_KEY, {}).get(calculation_id, set())
    groups = {group for _program, group in seen}
    if len(groups) != 1:
        return None
    return min(seen)


def try_note_point_group_from_output_upload(session: Session, calculation: Calculation, artifact_in: ArtifactIn) -> None:
    """Note the full point group of an uploaded output log on the session; never raises.

    ``artifact_in.kind`` is typed against the ``tckdb_schemas`` enum while ``ArtifactKind`` here is the parallel ORM
    enum; both are ``(str, Enum)`` with the same members, so a value comparison works across the boundary.
    """
    if artifact_in.kind != ArtifactKind.output_log:
        return
    try:
        text = base64.b64decode(artifact_in.content_base64, validate=True).decode("utf-8", errors="replace")
        found = parse_full_point_group(text)
        if found is None:
            return
        note_output_log_point_group(session, calculation.id, *found)
        note_output_log_read(session, calculation.id, "point_group")
    except (binascii.Error, ValueError):
        return
    except Exception:
        logger.warning("point group read failed for artifact '%s'", artifact_in.filename, exc_info=True)

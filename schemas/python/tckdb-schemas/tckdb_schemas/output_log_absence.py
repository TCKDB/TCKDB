"""Block-tier check for a calculation that states its program wrote no output log.

A calculation can state ``output_log_absence: not_produced``: the program wrote no native output log. That is a
different claim from a log that exists and was not attached, which is the absence of any statement. A statement and
an ``output_log`` artifact for the same calculation contradict each other, so the pair is refused
(``calculation_output_log_contradiction``). So is the statement on an assembled composite: no program ran it, so
there is no program to have written, or not written, a log.

The statement is provenance only. It changes what a reader is told about a missing log; it changes no trust tier,
check, approval gate, review status or selection.

The function takes plain values and raises :class:`CodedValidationError`, so the wire models, the client and the
backend's artifact-attach route run the same rule. The two carriers of inline artifacts (``CalculationIn`` and
``CalculationInBundle``) call it from their validators; a calculation whose logs arrive later is checked when they
are attached.
"""

from __future__ import annotations

from collections.abc import Iterable

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.enums import ArtifactKind, OutputLogAbsence

#: Field description shared by every carrier, so the producer contract states the rule where a producer reads it.
OUTPUT_LOG_ABSENCE_DESCRIPTION = (
    "Optional statement that this calculation's program wrote no native output log ('not_produced'). It applies "
    "to a program run: an assembled composite ran no program and cannot state it. Omitted: nothing is stated, "
    "which does not mean a log exists or that one was withheld. Sent together with an output_log artifact for "
    "the same calculation, inline or attached later, it is refused with calculation_output_log_contradiction. "
    "Provenance only: it changes no trust, review or selection outcome."
)

__all__ = [
    "OUTPUT_LOG_ABSENCE_DESCRIPTION",
    "W_CALCULATION_OUTPUT_LOG_CONTRADICTION",
    "check_output_log_absence",
    "check_output_log_absence_needs_a_program",
]

W_CALCULATION_OUTPUT_LOG_CONTRADICTION = "calculation_output_log_contradiction"


def check_output_log_absence(
    statement: OutputLogAbsence | str | None,
    artifact_kinds: Iterable[ArtifactKind | str],
    *,
    location: str,
    context: dict | None = None,
) -> None:
    """Refuse a calculation that states no output log was produced and also carries one.

    :param statement: The calculation's ``output_log_absence``, or ``None`` when it states nothing.
    :param artifact_kinds: The kind of each artifact sent for the calculation, in request order.
    :param location: Where the calculation sits in the request, for the refusal's context.
    :param context: Further structured facts to carry in the refusal.
    :raises CodedValidationError: ``calculation_output_log_contradiction``, naming the first ``output_log``.
    """
    if statement is None:
        return
    for index, kind in enumerate(artifact_kinds):
        kind_value = kind.value if isinstance(kind, ArtifactKind) else kind
        if kind_value == ArtifactKind.output_log.value:
            raise CodedValidationError(
                W_CALCULATION_OUTPUT_LOG_CONTRADICTION,
                (
                    "The calculation states that its program wrote no output log (output_log_absence: "
                    "not_produced) and also carries an output_log artifact. Drop the statement, or drop the log."
                ),
                context={"location": location, "artifact_index": index, **(context or {})},
                message_prefix=False,
            )


def check_output_log_absence_needs_a_program(
    statement: OutputLogAbsence | str | None,
    *,
    assembled: bool,
    context: dict | None = None,
) -> None:
    """Refuse the statement on a calculation no program ran.

    An assembled composite is arithmetic over other deposited calculations. Stating that a program wrote no log
    for it contradicts the record: there was no program.

    :param statement: The calculation's ``output_log_absence``, or ``None`` when it states nothing.
    :param assembled: Whether the calculation is an assembled composite.
    :param context: Further structured facts to carry in the refusal.
    :raises CodedValidationError: ``calculation_output_log_contradiction``.
    """
    if statement is None or not assembled:
        return
    raise CodedValidationError(
        W_CALCULATION_OUTPUT_LOG_CONTRADICTION,
        (
            "The calculation states that its program wrote no output log (output_log_absence: not_produced), but an "
            "assembled composite is arithmetic over other calculations and no program ran it. Drop the statement; "
            "state it on the calculations that were run."
        ),
        context={"field": "output_log_absence", "composite_assembly": "assembled", **(context or {})},
        message_prefix=False,
    )

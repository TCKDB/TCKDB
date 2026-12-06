"""Input custody, findings and isolated persistence for advisory comparisons."""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import Enum
from math import isfinite

from sqlalchemy import inspect
from tckdb_schemas.fragments.version import VersionRef

from app.services.machine_review.context_hash import MachineReviewEvidenceContext, build_machine_review_context_hash
from app.services.machine_review.derivation import MachineReviewOutcome, derive_machine_review_status
from app.services.machine_review.persistence import create_record_machine_review_row
from app.services.machine_review.query import (
    SCIENTIFIC_CHECK_PROVIDER,
    MachineReviewRecordFamily,
    get_latest_record_machine_review_row,
    get_record_machine_review_currency_for_record,
)
from app.services.machine_review.read_model import RecordMachineReview
from app.services.machine_review.recipe import active_rubric
from app.services.machine_review.schemas import MachineReviewCategory, MachineReviewFinding, MachineReviewSeverity
from app.services.snapshot_defaults import is_unchanged_default

#: The version of the logic every scientific-check runner stands for, stamped beside the runner's name on the review's
#: prompt axis. These runners have no prompt: the name says which check ran and this says which logic of it. A change to
#: one check's meaning is a new version of that check's rubric, which restales only that check's reviews.
RUNNER_LOGIC_VERSION = 1


def canonical(value):
    if isinstance(value, float) and not isfinite(value):
        return {"nonfinite_float": repr(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (tuple, list)):
        return [canonical(v) for v in value]
    return value


def encoded(value):
    return json.dumps(canonical(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def snapshot(row, relationships=(), *, exclude=frozenset()):
    """Capture stored inputs, excluding clocks and actor metadata; lists are sets of rows.

    Relationships are explicitly bounded by the caller, never recursively discovered.
    JSON array ordering is preserved because it may encode coefficients or raw evidence.
    """
    if row is None:
        return None
    result = {}
    mapper = inspect(type(row))
    table = mapper.local_table.name
    for column in mapper.columns:
        value = getattr(row, column.key)
        if column.key in {"created_at", "updated_at", "retrieved_at", "created_by", "created_by_id"}:
            continue
        if column.key in exclude:
            continue
        # A column added after reviews were stored stays out of the hash while
        # it holds its pre-existing value, so adding it restales nothing.
        if is_unchanged_default(table, column.key, value):
            continue
        if isinstance(value, (date, datetime)):
            continue
        result[column.key] = canonical(value)
    for name in relationships:
        value = getattr(row, name)
        result[name] = sorted((snapshot(v) for v in value), key=encoded) if isinstance(value, list) else snapshot(value)
    return result


#: Thermo columns no consistency check reads, kept out of the context hash so a
#: stored review stays current when one is added. ``energy_level_of_theory_id``
#: is a depositor's declaration; D1-D6 and the external Cp comparison never use it.
#: The target and protocol declarations (H298 selection) are the same kind of claim and
#: are excluded the same way. They stay in the reproducibility-assessment snapshot
#: (``snapshot_defaults``), the digest a declaration is part of.
THERMO_HASH_EXCLUDED_COLUMNS = frozenset(
    {
        "energy_level_of_theory_id",
        "thermodynamic_target_kind",
        "target_conformer_group_id",
        "thermodynamic_target_declared_by",
        "protocol_declaration",
    }
)


#: Kinetics columns no consistency check reads, kept out of the context hash for the same
#: reason: ``energy_level_of_theory_id`` and ``reversible`` are depositor's declarations.
KINETICS_HASH_EXCLUDED_COLUMNS = frozenset({"energy_level_of_theory_id", "reversible"})


def thermo_inputs(thermo):
    return snapshot(thermo, ("nasa", "nasa9_intervals", "points", "wilhoit", "source_calculations",
                            "literature", "software_release", "workflow_tool_release"),
                    exclude=THERMO_HASH_EXCLUDED_COLUMNS)


def temperatures(values):
    grid = tuple(sorted({float(t) for t in values}))
    if any(not isfinite(t) or t <= 0 for t in grid):
        raise ValueError("temperatures must be finite and positive")
    return grid


def finding(target, payload, refs=()):
    return MachineReviewFinding(
        severity=MachineReviewSeverity.info, category=MachineReviewCategory.consistency,
        record_type=target.__tablename__, record_ref=target.public_ref,
        message=encoded(payload), evidence_keys=tuple(sorted(set(refs))),
    )


@dataclass(frozen=True)
class AdvisoryResult:
    target: object
    runner: str
    rubric: object
    findings: tuple
    inputs_json: str

    @property
    def digest(self):
        return build_machine_review_context_hash(MachineReviewEvidenceContext(
            record_type=self.target.__tablename__, record_ref=self.target.public_ref,
            rubric_name=self.rubric.name, rubric_version=self.rubric.version,
            notes=(self.inputs_json,),
        ))

    @property
    def prompt(self) -> VersionRef:
        """The runner as the review's prompt axis: a deterministic runner has no prompt, so its name stands in."""
        return VersionRef(name=self.runner, version=RUNNER_LOGIC_VERSION)

    @property
    def rubric_ref(self) -> VersionRef:
        """The current ref of this check's own rubric: the one rubric a review of this check is stamped with."""
        return active_rubric(self.rubric)


def record_result(session, result, *, outcome=None):
    """Append exactly one review; transaction ownership stays with the caller.

    ``outcome`` is the check's ``(ScientificCheckOutcome, code)`` when it states one.
    """
    target = result.target
    review = RecordMachineReview(
        record_type=target.__tablename__, record_ref=target.public_ref, record_id=target.id,
        findings=result.findings,
        status=derive_machine_review_status(result.findings, MachineReviewOutcome.completed),
        model=result.runner, provider=SCIENTIFIC_CHECK_PROVIDER,
        reviewed_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    return create_record_machine_review_row(
        session, record_type=target.__tablename__, record_id=target.id, review=review,
        context_digest=result.digest, prompt=result.prompt, rubric=result.rubric_ref,
        check_outcome=outcome[0] if outcome else None, check_code=outcome[1] if outcome else None,
    )


def latest_recorded(session, result):
    """Latest recorded is not a claim of currency against live inputs."""
    return get_latest_record_machine_review_row(
        session, record_type=result.target.__tablename__, record_id=result.target.id,
        family=MachineReviewRecordFamily.scientific_check, model=result.runner,
    )


def currency(session, live_result):
    """Caller supplies a freshly resolved comparison, never a historical snapshot."""
    return get_record_machine_review_currency_for_record(
        session, record_type=live_result.target.__tablename__, record_id=live_result.target.id,
        current_context=live_result.digest, active_prompt=live_result.prompt,
        active_rubric=live_result.rubric_ref,
        family=MachineReviewRecordFamily.scientific_check, model=live_result.runner,
    )

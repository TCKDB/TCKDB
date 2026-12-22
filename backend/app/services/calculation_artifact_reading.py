"""Read the artifacts uploaded with one calculation, as every upload route that stores them does.

A route that has stored a calculation's artifacts calls :func:`read_uploaded_calculation_artifacts` once, after the
calculation's geometries are attached. Each reader is best-effort and never raises; what they leave unread is
named by the one ``output_log_not_fully_read`` warning of :mod:`app.services.output_log_coverage`.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.calculation import Calculation, CalculationArtifact
from app.schemas.fragments.artifact import ArtifactIn
from app.services.calculation_parameter_extraction import inputs_first, try_extract_parameters_from_artifact_upload
from app.services.charge_multiplicity_extraction import try_reconcile_charge_multiplicity_from_output_upload
from app.services.hessian_extraction import try_extract_hessian_from_artifact_upload
from app.services.input_geometry_extraction import try_extract_input_geometry_from_artifact_upload
from app.services.output_log_coverage import try_output_log_coverage_warning
from app.services.output_log_ending import judge_output_logs, output_log_ending_warnings
from app.services.point_group_extraction import try_note_point_group_from_output_upload
from app.services.software_banner_extraction import try_reconcile_software_from_output_uploads
from app.services.sp_energy_extraction import try_reconcile_sp_energy_from_output_upload


def read_uploaded_calculation_artifacts(
    session: Session,
    calculation: Calculation,
    artifacts: Sequence[ArtifactIn],
    *,
    rows: Sequence[CalculationArtifact],
    field: str,
    written_by: int | None = None,
    takes_input_geometry: bool = True,
) -> list[UploadWarning]:
    """Run every reader over the artifacts just stored for ``calculation`` and return the warnings they earn.

    ``rows`` are the stored artifact rows in the order of ``artifacts``.
    ``field`` locates the artifacts in the payload (``calculations['<key>'].artifacts``). Decks are read before
    logs, because a log is read against the decks the calculation already has. ``takes_input_geometry`` is ``False``
    for a route whose calculations cannot carry one (a Hessian is then refused for that reason).
    """
    warnings: list[UploadWarning] = []
    for artifact_in in inputs_first(artifacts):
        try_extract_parameters_from_artifact_upload(
            session, calculation, artifact_in, warnings=warnings, field=field
        )
        sp_warning = try_reconcile_sp_energy_from_output_upload(session, calculation, artifact_in)
        if sp_warning is not None:
            warnings.append(sp_warning)
        warnings.extend(try_reconcile_charge_multiplicity_from_output_upload(calculation, artifact_in))
        hessian_warning = try_extract_hessian_from_artifact_upload(
            session, calculation, artifact_in, field=field, written_by=written_by, takes_input_geometry=takes_input_geometry
        )
        if hessian_warning is not None:
            warnings.append(hessian_warning)
        try_extract_input_geometry_from_artifact_upload(session, calculation, artifact_in)
        try_note_point_group_from_output_upload(session, calculation, artifact_in)
    software_warning = try_reconcile_software_from_output_uploads(session, calculation, artifacts)
    if software_warning is not None:
        warnings.append(software_warning)
    coverage_warning = try_output_log_coverage_warning(session, calculation, artifacts, field=field)
    if coverage_warning is not None:
        warnings.append(coverage_warning)
    warnings.extend(output_log_ending_warnings(judge_output_logs(session, artifacts, rows), field=field))
    return warnings

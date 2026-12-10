"""The license block of every licensed record in a scientific read response.

One boundary hook (:func:`stamp_record_licenses`, called from ``apply_internal_ids_visibility``) walks the finished
response, collects the public ref of every licensed record model in it, asks
:func:`~app.services.data_license.record_licenses_by_ref` once, and writes each record's ``license`` block. The
response envelope carries the notice texts those blocks cite, once, in ``license_notices``. A response with no licensed
record in it costs no statement.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.schemas.reads.scientific_analytics import (
    KineticsAnalyticsRecord,
    StatmechAnalyticsRecord,
    ThermoAnalyticsRecord,
)
from app.schemas.reads.scientific_calculation import CalculationCoreBlock
from app.schemas.reads.scientific_common import RecordLicenseBlock
from app.schemas.reads.scientific_conformer import ConformerGroupCoreBlock, ConformerObservationCoreBlock
from app.schemas.reads.scientific_geometry import ScientificGeometryResponse
from app.schemas.reads.scientific_kinetics import KineticsRecord
from app.schemas.reads.scientific_network import NetworkSolveCoreBlock
from app.schemas.reads.scientific_network_kinetics import NetworkKineticsCoreBlock
from app.schemas.reads.scientific_species_calculations import CalculationCoreBlock as SpeciesCalculationCoreBlock
from app.schemas.reads.scientific_statmech import StatmechCoreBlock
from app.schemas.reads.scientific_thermo import ThermoRecord
from app.schemas.reads.scientific_transport import TransportCoreBlock
from app.services.data_license import (
    CALCULATION,
    CONFORMER_GROUP,
    CONFORMER_OBSERVATION,
    GEOMETRY,
    KINETICS,
    NETWORK_KINETICS,
    NETWORK_SOLVE,
    STATMECH,
    THERMO,
    TRANSPORT,
    RecordLicense,
    notices_for,
    record_licenses_by_ref,
)
from app.services.scientific_read.ref_guard import current_ref_guard_context

#: Record model -> (record kind, the attribute holding its public ref). A subclass (a reference-tier item) is the
#: same record. Every model that carries a ``license`` field is listed here, and a test holds the list against the
#: registry of subject models.
LICENSED_MODELS: dict[type[BaseModel], tuple[str, str]] = {
    ThermoRecord: (THERMO, "thermo_ref"),
    KineticsRecord: (KINETICS, "kinetics_ref"),
    StatmechCoreBlock: (STATMECH, "statmech_ref"),
    TransportCoreBlock: (TRANSPORT, "transport_ref"),
    NetworkSolveCoreBlock: (NETWORK_SOLVE, "network_solve_ref"),
    NetworkKineticsCoreBlock: (NETWORK_KINETICS, "network_kinetics_ref"),
    ThermoAnalyticsRecord: (THERMO, "thermo_ref"),
    KineticsAnalyticsRecord: (KINETICS, "kinetics_ref"),
    StatmechAnalyticsRecord: (STATMECH, "statmech_ref"),
    CalculationCoreBlock: (CALCULATION, "calculation_ref"),
    SpeciesCalculationCoreBlock: (CALCULATION, "calculation_ref"),
    ScientificGeometryResponse: (GEOMETRY, "geometry_ref"),
    ConformerGroupCoreBlock: (CONFORMER_GROUP, "conformer_group_ref"),
    ConformerObservationCoreBlock: (CONFORMER_OBSERVATION, "conformer_observation_ref"),
}

_SCALARS = (str, int, float, bool, bytes, type(None))


class LicenseNoticeUnplaceable(RuntimeError):
    """A response holds a record whose license cites a notice, and the response has no field to carry the text."""


def _spec_of(model: BaseModel) -> tuple[str, str] | None:
    for cls in type(model).__mro__:
        spec = LICENSED_MODELS.get(cls)  # type: ignore[call-overload]
        if spec is not None:
            return spec
    return None


def _collect(node: Any, found: list[tuple[BaseModel, str, str]]) -> None:
    """Every licensed record model under ``node``, with its kind and ref."""
    if isinstance(node, _SCALARS):
        return
    if isinstance(node, BaseModel):
        spec = _spec_of(node)
        if spec is not None:
            ref = getattr(node, spec[1], None)
            if isinstance(ref, str):
                found.append((node, spec[0], ref))
        for value in node.__dict__.values():
            _collect(value, found)
        return
    if isinstance(node, dict):
        for value in node.values():
            _collect(value, found)
    elif isinstance(node, (list, tuple, set)):
        for value in node:
            _collect(value, found)


def stamp_record_licenses(payload: BaseModel) -> None:
    """Write the ``license`` block of every licensed record in ``payload``, and the envelope's ``license_notices``.

    Does nothing outside a scientific request (no session to ask) and nothing, at no cost, for a response holding no
    licensed record.

    :raises LicenseNoticeUnplaceable: a record cites a notice and the response has no ``license_notices`` field.
    """
    ctx = current_ref_guard_context()
    if ctx is None:
        return
    found: list[tuple[BaseModel, str, str]] = []
    _collect(payload, found)
    if not found:
        return
    refs: dict[str, set[str]] = {}
    for _, kind, ref in found:
        refs.setdefault(kind, set()).add(ref)
    licenses = record_licenses_by_ref(ctx.session, refs)
    used: list[RecordLicense] = []
    for model, _, ref in found:
        record = licenses.get(ref)
        if record is None:
            continue
        model.license = RecordLicenseBlock(  # type: ignore[attr-defined]
            identifier=record.identifier,
            notice_key=record.notice_key,
            derived_from_programs=list(record.derived_from_programs),
        )
        used.append(record)
    notices = notices_for(used)
    if not notices:
        return
    if not hasattr(payload, "license_notices"):
        raise LicenseNoticeUnplaceable(type(payload).__name__)
    payload.license_notices = notices  # type: ignore[attr-defined]


__all__ = ["LICENSED_MODELS", "LicenseNoticeUnplaceable", "stamp_record_licenses"]

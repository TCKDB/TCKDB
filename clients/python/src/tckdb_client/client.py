"""Synchronous TCKDB API client.

This module is intentionally small. It owns:

- base-URL normalization and path joining
- API-key + ``Idempotency-Key`` header injection
- request/response wrapping (so callers can see the
  ``Idempotency-Replayed`` header without re-parsing)
- HTTP status to structured exception mapping

It does not own payload construction, schema validation, or any
chemistry semantics — those belong in producer-specific adapters.
"""

from __future__ import annotations

import json as _json
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import quote

import httpx

from tckdb_client.curation_types import RecordSourceTask, RecordSourceTaskPage, SubmissionApprovalPlan
from tckdb_client.errors import (
    TCKDBAuthenticationError,
    TCKDBConflictError,
    TCKDBConnectionError,
    TCKDBForbiddenError,
    TCKDBHTTPError,
    TCKDBIdempotencyConflictError,
    TCKDBReferenceTierError,
    TCKDBUnexpectedResponseError,
    TCKDBValidationError,
)
from tckdb_client.idempotency import validate_idempotency_key
from tckdb_client.pagination import iter_keyset_records, iter_reference_records
from tckdb_client.retry import RetryPolicy
from tckdb_client.scientific_types import (
    ArtifactRecord,
    ArtifactSearchResponse,
    CalculationAnalyticsRecord,
    CalculationAnalyticsResponse,
    CalculationDetailResponse,
    CalculationSearchResponse,
    BasisSetCatalogueDetailResponse,
    CatalogueBrowseResponse,
    CompositeSchemeDetailResponse,
    MethodCatalogueDetailResponse,
    ConformerGroupDetailResponse,
    ConformerObservationDetailResponse,
    ConformerRecord,
    ConformerSearchResponse,
    EnergyCorrectionSchemeDetailResponse,
    EnergyCorrectionSchemeRecord,
    EnergyCorrectionSchemeSearchResponse,
    FrequencyScaleFactorDetailResponse,
    FrequencyScaleFactorRecord,
    FrequencyScaleFactorSearchResponse,
    JSONDict,
    KineticsAnalyticsRecord,
    KineticsAnalyticsResponse,
    KineticsRecord,
    KineticsSearchResponse,
    KineticsSelectionRequest,
    KineticsSelectionResponse,
    LevelOfTheoryDetailResponse,
    LevelOfTheoryRecord,
    LevelOfTheorySearchResponse,
    LiteratureDetailResponse,
    LiteratureLinkedRecord,
    LiteratureRecordsResponse,
    NetworkKineticsBatchEvaluateResponse,
    NetworkKineticsEvaluateResponse,
    NetworkKineticsRecord,
    NetworkKineticsSearchResponse,
    NetworkRecord,
    NetworkSearchResponse,
    NetworkSelectedKineticsExport,
    NetworkSelectionRequest,
    NetworkSelectionResponse,
    NetworkSolveDetailResponse,
    NetworkSolveRecord,
    NetworkSolveSearchResponse,
    ReactionKineticsResponse,
    ReactionRecord,
    ReactionSearchResponse,
    SpeciesBrowseResponse,
    SpeciesCalculationRecord,
    SpeciesCalculationsSearchResponse,
    SpeciesObservationsResponse,
    SpeciesRecord,
    SpeciesSearchResponse,
    SpeciesStructureRecord,
    SpeciesStructureSearchResponse,
    SpeciesThermoResponse,
    StatmechAnalyticsRecord,
    StatmechAnalyticsResponse,
    StatmechRecord,
    StatmechSearchResponse,
    ThermoAnalyticsRecord,
    ThermoAnalyticsResponse,
    ThermoRecord,
    ThermoSearchResponse,
    SelectionOrderingBrowseResponse,
    SelectionOrderingDetailResponse,
    ThermoSelectionRequest,
    StatmechSelectionResponse,
    RelativeConformerEnergyCompareManifest,
    RelativeConformerEnergyCompareResponse,
    RelativeConformerEnergyManifest,
    RelativeConformerEnergyResponse,
    StructureSelectionResponse,
    ThermoSelectionResponse,
    TransitionStateDetailResponse,
    TransitionStateEntryDetailResponse,
    TransitionStateEntryRecord,
    TransitionStateSearchResponse,
    TransportRecord,
    TransportSearchResponse,
)

API_KEY_HEADER = "X-API-Key"
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_REPLAYED_HEADER = "Idempotency-Replayed"
REQUEST_ID_HEADER = "X-Request-ID"

# Sentinel used by :meth:`TCKDBClient.upload` to distinguish the
# builder-form ``upload(builder)`` call from the legacy
# ``upload(endpoint, payload)`` call without confusing it with a
# caller-provided ``None`` payload.
_UNSET: Any = object()

# Client-identity headers sent on every request so the server can
# enforce a minimum supported ``tckdb-client`` version on writes.
# See backend/app/api/client_version.py for the matching server check.
CLIENT_NAME_HEADER = "X-TCKDB-Client-Name"
CLIENT_VERSION_HEADER = "X-TCKDB-Client-Version"
CLIENT_NAME = "tckdb-client"

_ScientificSearchMethod = Literal["GET", "POST"]


def _item_encoding(item: Any, override: str | None) -> str:
    """How an artifact plan item travels: the call's choice, else the item's own, else as is."""
    return override if override is not None else getattr(item, "content_encoding", "identity")


def _require_declared_raw(src: Any, fields: dict[str, Any], *, sha256: str | None, size: int | None) -> None:
    """Refuse a declared ``sha256`` or ``bytes`` that is not the raw file's, before a frame is sent for it."""
    if size is not None and size != fields["bytes"]:
        raise ValueError(f"artifact {src}: declared bytes={size:,} but the file holds {fields['bytes']:,}.")
    if sha256 is not None and sha256 != fields["sha256"]:
        raise ValueError(f"artifact {src}: declared sha256 does not match the file's content.")


def _require_calculation_ref(value: object, *, where: str) -> None:
    """Refuse anything but a ``calc_`` ref before an artifact request is made.

    ``POST /calculations/{calculation_ref}/artifacts`` takes the ref only (a row
    id is a 422 ``invalid_handle``), so a plan item or call that holds just the
    integer fails here with the reason instead of after a round trip.
    """
    if not isinstance(value, str) or not value.startswith("calc_") or len(value) <= len("calc_"):
        raise ValueError(
            f"{where} must be the calculation's public 'calc_' ref (the "
            "calculation_ref an upload response returns); the server takes no "
            f"row id for an artifact upload. Got {value!r}."
        )


def _selection_path(species_entry_ref: str) -> str:
    """Path of the thermo-selection endpoint for a public ``spe_`` ref (integer ids are refused)."""
    if not isinstance(species_entry_ref, str) or not species_entry_ref.startswith("spe_"):
        raise ValueError(
            "species_entry_ref must be a public species-entry ref starting with 'spe_'; "
            f"got {species_entry_ref!r}."
        )
    return f"/scientific/species-entries/{species_entry_ref}/thermo/select"


def _selection_body(
    *,
    target: Mapping[str, Any],
    policy: str | None,
    result_mode: str | None,
    min_review_status: str | None,
    temperature_k: float | None,
    phase: str | None,
    filters: Mapping[str, Any] | None = None,
    eligibility: Mapping[str, Any] | None = None,
    ordering: str | None = None,
) -> ThermoSelectionRequest:
    """The request body: ``target`` plus whichever optional fields were supplied (never defaults of ours)."""
    body: dict[str, Any] = {"target": dict(target)}
    for key, value in (
        ("policy", policy), ("ordering", ordering), ("result_mode", result_mode),
        ("min_review_status", min_review_status), ("temperature_k", temperature_k), ("phase", phase),
        ("filters", dict(filters) if filters is not None else None),
        ("eligibility", dict(eligibility) if eligibility is not None else None),
    ):
        if value is not None:
            body[key] = value
    return body  # type: ignore[return-value]


def _network_export_path(network_ref: str) -> str:
    """Path of the selected-export endpoint for a public ``net_`` ref (integer ids are refused)."""
    if not isinstance(network_ref, str) or not network_ref.startswith("net_"):
        raise ValueError(f"network_ref must be a public network ref starting with 'net_'; got {network_ref!r}.")
    return f"/scientific/networks/{quote(network_ref, safe='')}/kinetics/export-selected"


def _network_selection_path(network_ref: str) -> str:
    """Path of the network-selection endpoint for a public ``net_`` ref (integer ids are refused)."""
    if not isinstance(network_ref, str) or not network_ref.startswith("net_"):
        raise ValueError(
            f"network_ref must be a public network ref starting with 'net_'; got {network_ref!r}."
        )
    return f"/scientific/networks/{quote(network_ref, safe='')}/kinetics/select"


def _network_selection_body(
    *,
    coefficient_basis: str,
    temperature_min_k: float,
    temperature_max_k: float,
    pressure_min_bar: float,
    pressure_max_bar: float,
    bath: Mapping[str, Any],
    partition: Mapping[str, Any],
    **optional: Any,
) -> NetworkSelectionRequest:
    """The request body: the question as stated plus whichever optional fields were supplied.

    Optional fields that are ``None`` are dropped, never sent as JSON null, and the client invents no default of
    the question.
    """
    body: dict[str, Any] = {
        "coefficient_basis": coefficient_basis,
        "temperature_min_k": temperature_min_k,
        "temperature_max_k": temperature_max_k,
        "pressure_min_bar": pressure_min_bar,
        "pressure_max_bar": pressure_max_bar,
        "bath": dict(bath),
        "partition": dict(partition),
    }
    for key, value in optional.items():
        if value is None:
            continue
        if key == "regime":
            value = dict(value)
        elif key in ("outputs", "boundaries"):
            value = [dict(item) for item in value]
        elif key in ("filters", "eligibility"):
            value = dict(value)
        body[key] = value
    return body  # type: ignore[return-value]


def _kinetics_selection_path(reaction_entry_ref: str) -> str:
    """Path of the kinetics-selection endpoint for a public ``rxe_`` ref (integer ids are refused)."""
    if not isinstance(reaction_entry_ref, str) or not reaction_entry_ref.startswith("rxe_"):
        raise ValueError(
            "reaction_entry_ref must be a public reaction-entry ref starting with 'rxe_'; "
            f"got {reaction_entry_ref!r}."
        )
    return f"/scientific/reaction-entries/{quote(reaction_entry_ref, safe='')}/kinetics/select"


def _kinetics_selection_body(
    *,
    reactant_side: Sequence[str],
    target: Mapping[str, Any],
    coefficient_basis: str,
    temperature_min_k: float,
    temperature_max_k: float,
    pressure: Mapping[str, Any],
    collider: Mapping[str, Any] | None,
    policy: str | None,
    mode: str | None,
    min_review_status: str | None,
    phase: str | None,
    filters: Mapping[str, Any] | None = None,
    eligibility: Mapping[str, Any] | None = None,
) -> KineticsSelectionRequest:
    """The request body: the question as stated plus whichever optional fields were supplied (no defaults of ours)."""
    body: dict[str, Any] = {
        "reactant_side": list(reactant_side),
        "target": dict(target),
        "coefficient_basis": coefficient_basis,
        "temperature_min_k": temperature_min_k,
        "temperature_max_k": temperature_max_k,
        "pressure": dict(pressure),
    }
    for key, value in (
        ("collider", dict(collider) if collider is not None else None),
        ("policy", policy), ("mode", mode), ("min_review_status", min_review_status), ("phase", phase),
        ("filters", dict(filters) if filters is not None else None),
        ("eligibility", dict(eligibility) if eligibility is not None else None),
    ):
        if value is not None:
            body[key] = value
    return body  # type: ignore[return-value]


class _Unset:
    """Marks an argument the caller did not give (so ``None`` can still mean JSON null where that is meaningful)."""

    _instance: "_Unset | None" = None

    def __new__(cls) -> "_Unset":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:  # pragma: no cover - cosmetic
        return "UNSET"


UNSET: Any = _Unset()
"""Default of ``quantity`` on the structure selection methods: not sent, so the server's default applies. Pass
``quantity=None`` to send JSON null (evidence-only qualification, which asks for no energy)."""

_STRUCTURE_SELECTION_PREFIXES = {
    "species-entries": ("spe_", "species_entry_ref", "a public species-entry ref starting with 'spe_'"),
    "transition-state-entries": (
        "tse_", "transition_state_entry_ref", "a public transition-state-entry ref starting with 'tse_'"
    ),
}


def _structure_selection_path(family: str, ref: str, operation: str) -> str:
    """Path of a structure selection endpoint for a public entry ref (integer ids are refused)."""
    prefix, name, what = _STRUCTURE_SELECTION_PREFIXES[family]
    if not isinstance(ref, str) or not ref.startswith(prefix):
        raise ValueError(f"{name} must be {what}; got {ref!r}.")
    return f"/scientific/{family}/{quote(ref, safe='')}/{operation}/select"


_STRUCTURE_SELECTION_REFUSED = frozenset(
    {"bounds", "limit", "offset", "page", "page_size", "cursor", "max_candidates", "manifest_bytes", "sort", "rules", "apply_rules", "objective", "reference_model"}
)


def _structure_selection_body(fields: Mapping[str, Any]) -> dict[str, Any]:
    """The body: whichever fields were supplied, and never a default of ours.

    A field left ``None`` is not sent, except ``quantity``, where ``None`` is the way to ask for no energy and is sent
    as JSON null. The engineering bounds are the server's: this client refuses to carry one, a page, a sort or a rule.
    """
    refused = sorted(_STRUCTURE_SELECTION_REFUSED & fields.keys())
    if refused:
        raise ValueError(
            f"{refused!r} are not request fields: the bounds are the server's, a selection is over the complete "
            "authorized population (never a page) and a caller cannot author a rule or a sort."
        )
    body: dict[str, Any] = {}
    for key, value in fields.items():
        if isinstance(value, _Unset):
            continue
        if value is None and key != "quantity":
            continue
        if key in ("recipe", "filters", "eligibility") and value is not None:
            value = dict(value)
        elif key == "member_refs" and value is not None:
            value = list(value)
        body[key] = value
    return body


_RELATIVE_ENERGY_OPTIONAL = (
    "recipe", "member_refs", "coverage_requirement", "repeat_policy", "min_review_status",
    "require_stable_reference", "temperature_k",
)


def _relative_energy_path(species_entry_ref: str, operation: str = "") -> str:
    """Path of a relative conformer energy endpoint for a public species-entry ref (integer ids are refused)."""
    if not isinstance(species_entry_ref, str) or not species_entry_ref.startswith("spe_"):
        raise ValueError(
            f"species_entry_ref must be a public species-entry ref starting with 'spe_'; got {species_entry_ref!r}."
        )
    return f"/scientific/species-entries/{quote(species_entry_ref, safe='')}/conformers/relative-energies{operation}"


def _relative_energy_level(level_of_theory_ref: str | None, composite_scheme_ref: str | None) -> dict[str, str]:
    """The one level of a request: exactly one of the two refs, checked before any request so no ambiguous body is sent."""
    if (level_of_theory_ref is None) == (composite_scheme_ref is None):
        raise ValueError("Name exactly one level: level_of_theory_ref or composite_scheme_ref (not both, not neither).")
    if level_of_theory_ref is not None:
        return {"level_of_theory_ref": level_of_theory_ref}
    assert composite_scheme_ref is not None
    return {"composite_scheme_ref": composite_scheme_ref}


def _relative_energy_body(required: Mapping[str, Any], optional: Mapping[str, Any]) -> dict[str, Any]:
    """The required choices as given, then whichever optional fields were supplied. The client invents no default."""
    body: dict[str, Any] = dict(required)
    for key, value in optional.items():
        if value is None:
            continue
        if key == "member_refs":
            value = list(value)
        elif key == "recipe":
            value = dict(value)
        body[key] = value
    return body


def _relative_energy_level_object(level: Any, name: str) -> dict[str, str]:
    """A protocol's ``level``: a mapping holding exactly one of the two refs (checked before any request)."""
    if not isinstance(level, Mapping):
        raise ValueError(f"{name}['level'] must be a mapping with exactly one of level_of_theory_ref and composite_scheme_ref; got {level!r}.")
    unknown = sorted(set(level) - {"level_of_theory_ref", "composite_scheme_ref"})
    if unknown:
        raise ValueError(f"{name}['level'] has unknown field(s) {unknown!r}.")
    return _relative_energy_level(level.get("level_of_theory_ref"), level.get("composite_scheme_ref"))


def _relative_energy_protocol(protocol: Mapping[str, Any], name: str) -> dict[str, Any]:
    if not isinstance(protocol, Mapping) or "level" not in protocol:
        raise ValueError(f"{name} must be a mapping with a 'level' (and optionally a 'recipe'); got {protocol!r}.")
    out = dict(protocol)
    out["level"] = _relative_energy_level_object(protocol["level"], name)
    return out


_STATMECH_SELECTION_PATH = "/scientific/statmech/select"
_STATMECH_SELECTION_REFUSED = frozenset(
    {"bounds", "limit", "offset", "page", "page_size", "cursor", "max_candidates", "manifest_bytes", "sort", "rules"}
)
_STATMECH_TARGET_REFS = {
    "species_entry": ("species_entry_ref", "spe_"),
    "transition_state_entry": ("transition_state_entry_ref", "tse_"),
}


def _statmech_selection_body(request: Mapping[str, Any]) -> dict[str, Any]:
    """The body: exactly what the caller supplied, after the refusals this client makes before any request.

    The target's ref must be a string public ref of its kind (an integer id is refused), a candidate named in
    ``population.model_refs`` must be an ``sm_``/``smd_`` ref, and the engineering bounds are the server's: a bound, a
    page, a sort or a rule is refused. The client invents no default of the question and does not choose a candidate.
    """
    refused = sorted(_STATMECH_SELECTION_REFUSED & set(request))
    if refused:
        raise ValueError(
            f"{refused!r} are not request fields: the bounds are the server's, a selection is over the complete "
            "authorized population (never a page) and a caller cannot author a rule or a sort."
        )
    target = request.get("target")
    if not isinstance(target, Mapping):
        raise ValueError("a statmech selection request names its target: {'kind': ..., '<kind>_ref': ..., 'scope': ...}.")
    kind = target.get("kind")
    if kind not in _STATMECH_TARGET_REFS:
        raise ValueError(f"target.kind must be one of {sorted(_STATMECH_TARGET_REFS)}; got {kind!r}.")
    field, prefix = _STATMECH_TARGET_REFS[kind]
    ref = target.get(field)
    if not isinstance(ref, str) or not ref.startswith(prefix):
        raise ValueError(f"target.{field} must be a public ref starting with '{prefix}'; got {ref!r}.")
    population = request.get("population")
    if isinstance(population, Mapping):
        for candidate in population.get("model_refs") or ():
            if not isinstance(candidate, str) or not candidate.startswith(("sm_", "smd_")):
                raise ValueError(f"population.model_refs names public refs starting with 'sm_' or 'smd_'; got {candidate!r}.")
    return dict(request)


def _legacy_detail_code(detail: object) -> str | None:
    """Recover the stable prefix used by pre-structured-error servers."""

    if not isinstance(detail, str):
        return None
    prefix, separator, _tail = detail.partition(": ")
    if not separator or not prefix:
        return None
    if not all(ch.islower() or ch.isdigit() or ch == "_" for ch in prefix):
        return None
    return prefix


def _resolve_client_version() -> str:
    """Return the installed ``tckdb-client`` package version.

    Lazily imports the package-level ``__version__`` to avoid an
    ``__init__`` ↔ ``client`` import cycle at module load time.
    """
    from tckdb_client import __version__

    return __version__

UPLOAD_ENDPOINTS: dict[str, str] = {
    "conformer": "/uploads/conformers",
    "reaction": "/uploads/reactions",
    "kinetics": "/uploads/kinetics",
    "thermo": "/uploads/thermo",
    "statmech": "/uploads/statmech",
    "transport": "/uploads/transport",
    "transition_state": "/uploads/transition-states",
    "network": "/uploads/networks",
    "network_pdep": "/uploads/networks/pdep",
    "computed_reaction": "/uploads/computed-reaction",
    "computed_species": "/uploads/computed-species",
}

# Async job enqueue endpoints, keyed by the backend's ``UploadJobKind``.
# Deliberately not the same key set as ``UPLOAD_ENDPOINTS``: ``statmech`` and
# ``computed_species`` have synchronous upload endpoints but no job route, so
# enqueuing them must fail loudly rather than POST to a path that 404s.
JOB_ENDPOINTS: dict[str, str] = {
    "computed_reaction": "/jobs/computed-reaction",
    "conformer": "/jobs/conformer",
    "reaction": "/jobs/reaction",
    "kinetics": "/jobs/kinetics",
    "network": "/jobs/network",
    "network_pdep": "/jobs/network/pdep",
    "thermo": "/jobs/thermo",
    "transition_state": "/jobs/transition-state",
    "transport": "/jobs/transport",
}

# Mirrors the terminal members of the backend's ``UploadJobStatus``; the
# non-terminal ones (``queued``, ``processing``) are what ``wait_for_job``
# keeps polling through.
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset({"complete", "failed"})


@dataclass(frozen=True)
class ArtifactUploadBatchResult:
    """One server response from a batched artifact upload.

    Returned (one per ``calculation_id`` group) by
    :meth:`TCKDBClient.upload_artifacts` when
    ``batch_by_calculation=True``. Carries the server's
    ``ArtifactsUploadResult`` body verbatim alongside the
    bundle-local ``calculation_keys`` the builder layer minted, so
    producers can map a batch result back to their plan without
    re-walking the original list.

    Frozen so producers can safely store, sort, or aggregate batch
    results across multiple uploads. ``calculation_keys`` is a tuple
    in the same order as the items dispatched to the batch; the
    first entry is the one used in the idempotency key (see
    :meth:`TCKDBClient.upload_artifacts`).
    """

    calculation_id: int
    calculation_keys: tuple[str, ...]
    artifact_count: int
    response: Any
    #: The ``calc_`` ref the batch was addressed by, or ``None`` when the plan
    #: carried none and the integer id was used.
    calculation_ref: str | None = None
    #: HTTP status of the server's answer (201 for a stored batch, and the
    #: original 201 again for a replay).
    status_code: int | None = None
    #: The server's ``X-Request-ID`` for this call, for quoting to an operator.
    request_id: str | None = None
    #: ``True`` when the server replayed a stored response for this
    #: ``Idempotency-Key`` instead of storing the batch again.
    replayed: bool = False
    #: The ``warnings`` list from the response body (``UploadWarning`` dicts),
    #: as a tuple; empty when the server sent none.
    warnings: tuple[Any, ...] = ()


@dataclass(frozen=True)
class DownloadedArtifact:
    """An artifact download with the digests the server states for it.

    ``original_sha256`` is the stored record's digest (the one asked for);
    ``served_sha256`` is the digest of ``content``, which differs when the
    server replaced values in the file (``masking`` names the rule, e.g.
    ``gaussian_timing; version=1``). Each is ``None`` when the server did not
    state it (an older server serves the stored bytes unchanged).
    """

    content: bytes
    original_sha256: str | None
    served_sha256: str | None
    masking: str | None


@dataclass(frozen=True)
class TCKDBResponse:
    """Lightweight wrapper exposing status, headers, JSON, and replay flag.

    Returned by :meth:`TCKDBClient.request_json`. Convenience methods
    (``post_json``, ``upload``, ``bundle_*``) unwrap to ``data`` so the
    common case stays a one-liner; reach for the wrapper when you need
    to inspect the replay flag or other headers.
    """

    data: Any
    status_code: int
    headers: Mapping[str, str]

    @property
    def idempotency_replayed(self) -> bool:
        """``True`` when the server replayed a previously stored response."""
        target = IDEMPOTENCY_REPLAYED_HEADER.lower()
        for name, value in self.headers.items():
            if name.lower() == target:
                return isinstance(value, str) and value.lower() == "true"
        return False

    @property
    def request_id(self) -> str | None:
        """The server's ``X-Request-ID`` for this call, or ``None`` if absent."""
        target = REQUEST_ID_HEADER.lower()
        for name, value in self.headers.items():
            if name.lower() == target:
                return value if isinstance(value, str) and value else None
        return None


#: A 413 that carries no TCKDB code did not come from the API: an edge or proxy
#: page (HTML) or an empty body. The API's own 413s (``request_body_too_large``,
#: ``anonymous_body_too_large``, ``bundle_too_large``) carry a code and keep
#: their own message. Nothing from the response body is put in the message.
_UNCODED_413_MESSAGE = (
    "HTTP 413: the request body was too large for the server or a proxy in front of it, and the refusal "
    "did not state its limit. Behind Cloudflare Free/Pro the limit is 100,000,000 bytes, which is about "
    "71.5 MiB of files once they are base64-encoded into the JSON body. Send the files separately "
    "(TCKDBClient.upload_artifacts) or split the deposit into smaller requests."
)


_SOURCE_TASK_OUTCOMES = frozenset({"stands", "affected"})


class TCKDBClient:
    """Synchronous client for the TCKDB HTTP API.

    Parameters
    ----------
    base_url:
        API root, e.g. ``http://localhost:8010/api/v1``. Trailing
        slashes are stripped; path joining never duplicates ``/``.
    api_key:
        Optional API key. Required for authenticated endpoints; pass
        ``None`` for health checks against an open instance.
    timeout:
        Per-request timeout in seconds. Network/timeout failures are
        surfaced as :class:`TCKDBConnectionError`.
    transport:
        Optional ``httpx`` transport, primarily for tests
        (``httpx.MockTransport``). Production callers should leave this
        unset.
    retry:
        Optional :class:`~tckdb_client.retry.RetryPolicy`. Retrying is
        **off** unless one is supplied: a replayed write that the server
        already committed would duplicate a scientific record, so opting
        in is the caller's decision, not a default.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout: float = 30.0,
        *,
        transport: httpx.BaseTransport | None = None,
        retry: RetryPolicy | None = None,
    ) -> None:
        if not isinstance(base_url, str) or not base_url:
            raise ValueError("base_url must be a non-empty string.")
        if retry is not None and not isinstance(retry, RetryPolicy):
            raise TypeError("retry must be a RetryPolicy instance or None.")
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout
        self._retry = retry
        self._client = httpx.Client(
            timeout=timeout,
            transport=transport,
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TCKDBClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------
    # URL / header construction
    # ------------------------------------------------------------------

    @property
    def base_url(self) -> str:
        return self._base_url

    def _full_url(self, path: str) -> str:
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty string.")
        if path.startswith(("http://", "https://")):
            return path
        suffix = path if path.startswith("/") else "/" + path
        return self._base_url + suffix

    def _build_headers(
        self,
        *,
        authenticated: bool,
        json_body: bool,
        idempotency_key: str | None,
        extra: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Build outgoing request headers.

        Auth policy:

        - ``authenticated=True`` (default for writes/admin): an API
          key is required client-side. Missing key → ``TCKDBAuthenticationError``
          before the request goes out.
        - ``authenticated=False`` (scientific reads, health probe):
          the API key is attached **if available** so authenticated
          deployments can still bill the request against a user
          quota, but the request is not gated client-side. A missing
          key produces no client error — the backend decides whether
          the path is anonymously accessible and surfaces 401/403 if
          not.

        Public reads being anonymous-friendly in the client is not an
        abuse-control mechanism. Hosted deployments should enforce
        abuse limits server-side (rate limits, pagination caps, query
        timeouts, monitoring).
        """
        headers: dict[str, str] = {
            "Accept": "application/json",
            CLIENT_NAME_HEADER: CLIENT_NAME,
            CLIENT_VERSION_HEADER: _resolve_client_version(),
        }
        if json_body:
            headers["Content-Type"] = "application/json"
        if authenticated and not self._api_key:
            raise TCKDBAuthenticationError(
                "API key required for this request but none was configured.",
                status_code=None,
            )
        if self._api_key:
            headers[API_KEY_HEADER] = self._api_key
        if idempotency_key is not None:
            headers[IDEMPOTENCY_HEADER] = validate_idempotency_key(idempotency_key)
        if extra:
            # Caller-provided headers take precedence so advanced users
            # can override e.g. ``X-API-Key`` for a single request, but
            # the client-identity headers stay attached so server-side
            # compat checks still see them.
            headers.update(extra)
            headers[CLIENT_NAME_HEADER] = CLIENT_NAME
            headers[CLIENT_VERSION_HEADER] = _resolve_client_version()
        return headers

    # ------------------------------------------------------------------
    # Core request
    # ------------------------------------------------------------------

    def request_json(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        authenticated: bool = True,
        idempotency_key: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> TCKDBResponse:
        """Perform an HTTP request and return a :class:`TCKDBResponse`.

        ``params`` is forwarded to ``httpx``: list values produce repeated
        query parameters (``?include=a&include=b``), ``None`` values are
        dropped, ``bool`` values are serialized as ``"true"``/``"false"``.

        Network failures and timeouts raise :class:`TCKDBConnectionError`;
        non-success responses raise the appropriate
        :class:`TCKDBHTTPError` subclass.
        """
        response = self._send(
            method,
            path,
            json=json,
            params=params,
            authenticated=authenticated,
            idempotency_key=idempotency_key,
            extra_headers=extra_headers,
        )
        return self._handle_response(response)

    def _request_raw(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        accept: str = "application/octet-stream",
        authenticated: bool = False,
        refuse_html: bool = False,
    ) -> bytes:
        """Return only the body of :meth:`_request_raw_response`."""

        return self._request_raw_response(
            method,
            path,
            json=json,
            params=params,
            accept=accept,
            authenticated=authenticated,
            refuse_html=refuse_html,
        )[0]

    def _request_raw_response(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        accept: str = "application/octet-stream",
        authenticated: bool = False,
        refuse_html: bool = False,
    ) -> tuple[bytes, httpx.Headers]:
        """Perform a request whose body is *not* JSON and return it verbatim.

        Artifact downloads and the Chemkin export return opaque bytes.
        Routing them through :meth:`request_json` would decode them as text
        and corrupt anything that is not UTF-8, so they take this path —
        the error mapping and retry behaviour are shared, only the success
        branch differs.

        ``refuse_html`` is for endpoints whose success body can never be an
        HTML page (the NDJSON and Chemkin exports): a ``text/html`` 200 there
        is the web app answering instead of the API, and is raised as
        :class:`TCKDBUnexpectedResponseError` rather than returned as the
        export. Artifact downloads leave it off -- the server labels those by
        the stored filename, so an uploaded ``.html`` file is a legitimate
        ``text/html`` 200.
        """

        response = self._send(
            method,
            path,
            json=json,
            params=params,
            authenticated=authenticated,
            extra_headers={"Accept": accept},
        )
        if response.is_success:
            if refuse_html and _is_html(response):
                raise _unexpected_response_error(response, self._base_url)
            return response.content, response.headers
        parsed: Any = None
        text: str | None = None
        try:
            parsed = response.json()
        except ValueError:
            text = response.text or None
        raise self._build_http_error(
            status_code=response.status_code,
            parsed=parsed,
            text=text,
            headers=response.headers,
            path=response.url.path,
        )

    def _send(
        self,
        method: str,
        path: str,
        *,
        json: Any,
        params: Mapping[str, Any] | None,
        authenticated: bool,
        idempotency_key: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Issue the request, replaying it only when replay cannot duplicate work.

        Returns the raw response — including error responses — so the two
        callers can decode the body their own way. Transport failures still
        raise :class:`TCKDBConnectionError`, because there is no response
        to hand back.
        """

        url = self._full_url(path)
        headers = self._build_headers(
            authenticated=authenticated,
            json_body=json is not None,
            idempotency_key=idempotency_key,
            extra=extra_headers,
        )
        cleaned = _clean_params(params) if params else None
        policy = self._retry
        eligible = policy is not None and policy.method_is_retryable(
            method, has_idempotency_key=_carries_idempotency_key(headers)
        )
        max_attempts = policy.max_attempts if policy is not None and eligible else 1

        attempt = 0
        while True:
            attempt += 1
            try:
                response = self._client.request(
                    method, url, json=json, params=cleaned, headers=headers
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if policy is None or not eligible or attempt >= max_attempts:
                    if isinstance(exc, httpx.TimeoutException):
                        raise TCKDBConnectionError(
                            f"Request timed out: {exc}"
                        ) from exc
                    raise TCKDBConnectionError(f"Network error: {exc}") from exc
                policy.sleep(policy.delay_for(attempt))
                continue

            if (
                policy is None
                or not eligible
                or attempt >= max_attempts
                or response.is_success
                or not policy.status_is_retryable(response.status_code)
                # The status said "transient"; the body may contradict it.
                # TCKDB reports a store that did not answer and a store
                # that answered "the bytes are gone" at two statuses this
                # policy replays, and only one of them can ever clear.
                # Placed after the status check so a body is parsed only
                # when a retry is otherwise about to happen — the cost is
                # bounded by the retry rate, not the request rate.
                or not policy.code_is_retryable(_error_body_code(response))
                # A server asking for a longer pause than the caller
                # budgeted is not a transient blip; surface it now rather
                # than block for the maintenance window.
                or policy.retry_after_exceeds_budget(response.headers)
            ):
                return response
            policy.sleep(policy.delay_for(attempt, response.headers))

    def _handle_response(self, response: httpx.Response) -> TCKDBResponse:
        parsed: Any = None
        text: str | None = None
        try:
            parsed = response.json()
        except ValueError:
            text = response.text or None

        if response.is_success:
            # A JSON endpoint that answered 2xx with a body that is not JSON
            # did not answer as the API. Returning the text as ``data`` (the
            # old behaviour) handed callers an HTML string where they index a
            # dict, and they failed far away with a bare TypeError.
            # An empty body (204, or a 200 with no content) is still ``None``.
            if text is not None:
                raise _unexpected_response_error(response, self._base_url)
            return TCKDBResponse(
                data=parsed,
                status_code=response.status_code,
                headers=dict(response.headers),
            )

        raise self._build_http_error(
            status_code=response.status_code,
            parsed=parsed,
            text=text,
            headers=response.headers,
            path=response.url.path,
        )

    @staticmethod
    def _build_http_error(
        *,
        status_code: int,
        parsed: Any,
        text: str | None,
        headers: Mapping[str, str],
        path: str | None = None,
    ) -> TCKDBHTTPError:
        code: str | None = None
        detail: object | None = None
        if isinstance(parsed, dict):
            raw_code = parsed.get("code")
            code = raw_code if isinstance(raw_code, str) else None
            detail = parsed.get("detail", parsed)
            if code is None:
                code = _legacy_detail_code(detail)
        elif parsed is not None:
            detail = parsed

        message = (
            detail if isinstance(detail, str) and detail
            else f"HTTP {status_code}"
        )
        if status_code == 413 and code is None:
            message = _UNCODED_413_MESSAGE

        kwargs = dict(
            status_code=status_code,
            code=code,
            detail=detail,
            response_json=parsed,
            response_text=text,
            headers=headers,
        )

        if status_code == 401:
            return TCKDBAuthenticationError(message, **kwargs)
        if status_code == 403:
            return TCKDBForbiddenError(message, **kwargs)
        if status_code == 422:
            return TCKDBValidationError(message, **kwargs)
        if status_code == 409:
            if code == "idempotency_conflict":
                return TCKDBIdempotencyConflictError(message, **kwargs)
            return TCKDBConflictError(message, **kwargs)
        if status_code == 404 and code == TCKDBReferenceTierError.CODE:
            context = parsed.get("context") if isinstance(parsed, dict) else None
            context = context if isinstance(context, dict) else {}
            record_type = context.get("record_type")
            include_with = context.get("include_with")
            return TCKDBReferenceTierError(
                f"{message} {_reference_tier_hint(path)}",
                record_type=record_type if isinstance(record_type, str) else None,
                include_with=include_with if isinstance(include_with, str) else "include_reference=true",
                **kwargs,
            )
        return TCKDBHTTPError(message, **kwargs)

    # ------------------------------------------------------------------
    # Convenience methods
    # ------------------------------------------------------------------

    def health(self) -> dict:
        """Unauthenticated health probe."""
        return self.request_json(
            "GET", "/health", authenticated=False
        ).data

    def readyz(self) -> Any:
        """Readiness probe: ``/health`` says the process is up, this says
        its dependencies (database, object store) answered."""
        return self.request_json("GET", "/readyz", authenticated=False).data

    def status(self) -> Any:
        """Operational summary: what is wrong with the deployment, and why.

        ``health`` and ``readyz`` answer yes/no for a load balancer. This
        returns a per-component breakdown — database schema revision, whether
        the upload worker is actually running, how long the oldest queued job
        has waited — so a caller can tell *what* is degraded rather than only
        *that* something is.

        Returns HTTP 200 even when degraded, deliberately: a non-200 would be
        indistinguishable from the outage it is describing. Check the
        ``status`` field, not the HTTP code.
        """
        return self.request_json("GET", "/status", authenticated=False).data

    def get_meta(self) -> Any:
        """Deployment metadata — versions, limits, and enabled features.

        Read this before assuming a capability exists: the same client
        talks to hosted TCKDB and to self-hosted instances that may be
        running an older build.
        """
        return self.request_json("GET", "/meta", authenticated=False).data

    def me(self) -> dict:
        """Return the authenticated user profile (``GET /auth/me``)."""
        return self.request_json("GET", "/auth/me").data

    def get_json(self, path: str) -> Any:
        return self.request_json("GET", path).data

    def get_calculation(
        self,
        calculation_ref_or_id: str | int,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> CalculationDetailResponse:
        """Fetch one scientific calculation, optionally including its environment."""
        return self.request_json(
            "GET",
            f"/scientific/calculations/{calculation_ref_or_id}",
            params={"include": include, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_calculation_hessian(
        self,
        calculation_id: int,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /calculations/{calculation_id}/hessian`` — the stored Cartesian Hessian.

        Returns the packed lower triangle exactly as TCKDB stored it — no
        re-derivation, no unit conversion (native hartree/bohr²). Raises
        the appropriate :class:`~tckdb_client.errors.TCKDBHTTPError`
        (404, ``hessian_not_found``) when the calculation carries no
        stored Hessian. Under ``profile="curated"`` a rejected or deprecated
        calculation answers 404 as an unknown id does; one that is merely
        unreviewed is served.
        """
        return self.request_json(
            "GET",
            f"/calculations/{calculation_id}/hessian",
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def search_calculations(
        self,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
        **filters: Any,
    ) -> CalculationSearchResponse:
        """Search scientific calculations; ``include`` may request execution_environment."""
        return self._request_scientific_search(
            "/scientific/calculations/search",
            filters,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def post_json(
        self,
        path: str,
        payload: Any,
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        return self.request_json(
            "POST", path, json=payload, idempotency_key=idempotency_key
        ).data

    def upload(
        self,
        target: Any,
        payload: Any = _UNSET,
        *,
        idempotency_key: str | None = None,
        warn_on_dropped_fields: bool = False,
    ) -> Any:
        """POST an upload payload.

        Two argument forms are supported:

        - ``client.upload(endpoint, payload_dict)`` — the long-standing
          raw-dict form. ``endpoint`` accepts a short name from
          :data:`UPLOAD_ENDPOINTS`, an explicit path starting with
          ``/``, or an absolute URL.
        - ``client.upload(builder_object)`` — builder form.
          ``builder_object`` must expose ``upload_kind`` (matching a
          key in :data:`UPLOAD_ENDPOINTS`) and a ``to_payload()``
          method. The builder is asked once for its payload, which is
          posted to the resolved endpoint.

        The two forms are kept structurally distinct on purpose: a raw
        dict is **not** accepted by the single-arg form. Passing a
        dict to the single-arg form raises ``TypeError`` rather than
        guessing an endpoint from the payload shape — see
        ``clients/python/docs/builder_api_mvp.md`` §7.

        ``warn_on_dropped_fields`` applies only to the builder form.
        When True, the client calls ``upload_object.emission_diagnostics()``
        (if defined) and re-emits any ``level="warning"`` entry through
        :func:`warnings.warn` before dispatch. Use this on producer
        code paths that aggregate user input — a builder object that
        carries data the backend won't persist is usually a portability
        risk worth surfacing.
        """
        if payload is _UNSET:
            return self._upload_builder_object(
                target,
                idempotency_key=idempotency_key,
                warn_on_dropped_fields=warn_on_dropped_fields,
            )

        if not isinstance(target, str):
            raise TypeError(
                "client.upload(endpoint, payload) requires endpoint to be "
                f"a string, got {type(target).__name__}. For builder "
                "objects, call client.upload(builder_object) with a "
                "single argument."
            )

        endpoint = target
        if endpoint in UPLOAD_ENDPOINTS:
            path = UPLOAD_ENDPOINTS[endpoint]
        elif endpoint.startswith(("/", "http://", "https://")):
            path = endpoint
        else:
            raise ValueError(
                f"Unknown upload endpoint: {endpoint!r}. "
                f"Pass an explicit path starting with '/' or one of "
                f"{sorted(UPLOAD_ENDPOINTS)}."
            )
        return self.post_json(path, payload, idempotency_key=idempotency_key)

    def _upload_builder_object(
        self,
        obj: Any,
        *,
        idempotency_key: str | None,
        warn_on_dropped_fields: bool = False,
    ) -> Any:
        """Dispatch a builder upload object to its registered endpoint."""
        if isinstance(obj, dict):
            raise TypeError(
                "client.upload(...) does not accept raw dicts in the "
                "single-argument form. Use client.upload(endpoint, "
                "payload_dict) for raw payloads."
            )
        if not hasattr(obj, "upload_kind") or not hasattr(obj, "to_payload"):
            raise TypeError(
                "Builder upload object must define an 'upload_kind' "
                "string and a 'to_payload()' method. Got "
                f"{type(obj).__name__}."
            )
        kind = obj.upload_kind
        if not isinstance(kind, str) or kind not in UPLOAD_ENDPOINTS:
            raise TypeError(
                f"Unknown upload_kind {kind!r}; expected one of "
                f"{sorted(UPLOAD_ENDPOINTS)}."
            )
        if warn_on_dropped_fields and hasattr(obj, "emission_diagnostics"):
            # Surface each warning-level diagnostic via the standard
            # ``warnings`` machinery so producer pipelines can filter,
            # capture, or escalate them with the usual tools.
            import warnings as _warnings

            for diag in obj.emission_diagnostics():
                if diag.level == "warning":
                    _warnings.warn(
                        f"[{diag.code}] {diag.path}: {diag.message}",
                        UserWarning,
                        stacklevel=3,
                    )
        payload = obj.to_payload()
        if not isinstance(payload, dict):
            raise TypeError(
                f"{type(obj).__name__}.to_payload() must return a dict, "
                f"got {type(payload).__name__}."
            )
        return self.post_json(
            UPLOAD_ENDPOINTS[kind], payload, idempotency_key=idempotency_key
        )

    # ------------------------------------------------------------------
    # Async job lifecycle
    # ------------------------------------------------------------------

    def enqueue_job(
        self,
        kind: str,
        payload: Any,
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        """Enqueue an upload as an async job and return the enqueue response.

        ``kind`` accepts a short name from :data:`JOB_ENDPOINTS` or an explicit
        path starting with ``/``. An unrecognised short name raises before any
        request is issued -- a kind with no job route (``statmech``,
        ``computed_species``) would otherwise POST to a path that 404s, and a
        404 arriving after the payload has crossed the wire reads like a server
        fault rather than a caller mistake.
        """
        if kind in JOB_ENDPOINTS:
            path = JOB_ENDPOINTS[kind]
        elif kind.startswith(("/", "http://", "https://")):
            path = kind
        else:
            raise ValueError(
                f"Unknown job kind: {kind!r}. Pass an explicit path starting "
                f"with '/' or one of {sorted(JOB_ENDPOINTS)}."
            )
        return self.post_json(path, payload, idempotency_key=idempotency_key)

    def get_job_status(self, job_id: str) -> Any:
        """Fetch one job's current status document."""
        if not job_id:
            raise ValueError("job_id must be a non-empty string.")
        return self.get_json(f"/jobs/{job_id}")

    def wait_for_job(
        self,
        job_id: str,
        *,
        timeout: float | None = None,
        poll_interval: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> Any:
        """Poll ``job_id`` until it reaches a terminal state, and return it.

        A ``failed`` job is *returned*, not raised: failure is a legitimate
        outcome the caller needs the error payload for, whereas never reaching
        a terminal state is not, and raises ``TimeoutError``.

        ``sleep`` and ``monotonic`` are injectable so the polling loop can be
        tested without real time passing.
        """
        deadline = None if timeout is None else monotonic() + timeout
        while True:
            status_doc = self.get_job_status(job_id)
            status = (status_doc or {}).get("status")
            if status in TERMINAL_JOB_STATUSES:
                return status_doc
            if deadline is not None and monotonic() >= deadline:
                raise TimeoutError(
                    f"Job {job_id!r} did not reach a terminal state within "
                    f"{timeout}s (last status: {status!r})."
                )
            sleep(poll_interval)

    # ------------------------------------------------------------------
    # Artifact upload (second-phase)
    # ------------------------------------------------------------------

    def upload_artifact(
        self,
        calculation_ref: str,
        path: "str | Path",
        kind: str,
        *,
        sha256: str | None = None,
        bytes: int | None = None,
        filename: str | None = None,
        idempotency_key: str | None = None,
        content_encoding: str = "identity",
        zstd_level: int = 3,
    ) -> Any:
        """POST a single artifact to a calculation.

        Reads the local file at ``path``, base64-encodes its contents,
        and posts the resulting ``ArtifactIn`` payload to
        ``/api/v1/calculations/{calculation_ref}/artifacts``. The
        endpoint accepts an inline batch wrapper — this helper sends a
        single-item batch.

        ``calculation_ref`` is the calculation's ``calc_`` ref (what upload
        responses return as ``calculation_ref``). The server takes no row id
        there, so anything else raises ``ValueError`` before a request is made.

        ``filename`` defaults to the path's basename; supply an
        explicit value when uploading from a temp file with a synthetic
        name. The server's filename validation (extension allowlist,
        no path separators, NFC-normalized) still applies.

        ``content_encoding="zstd"`` sends the file as one zstd frame at
        ``zstd_level`` (1 to 19), with the raw file's ``sha256`` and ``bytes``
        declared beside it; a ``sha256`` or ``bytes`` you pass must be the raw
        file's. The default, ``"identity"``, sends the file as is. An older
        server answers a zstd upload with 422 ``extra_forbidden``.
        """
        import base64
        import pathlib

        from tckdb_client.builders.artifact import (
            ensure_content_encoding,
            ensure_zstd_level,
            zstd_wire_fields,
        )

        _require_calculation_ref(calculation_ref, where="upload_artifact")
        ensure_content_encoding(content_encoding)
        ensure_zstd_level(zstd_level)
        src = pathlib.Path(path)
        if not src.exists():
            raise ValueError(f"artifact file does not exist: {src}")
        if not src.is_file():
            raise ValueError(f"artifact path is not a file: {src}")
        content = src.read_bytes()
        artifact_in: dict[str, Any] = {"kind": kind, "filename": filename or src.name}
        if content_encoding == "zstd":
            fields = zstd_wire_fields(content, zstd_level)
            _require_declared_raw(src, fields, sha256=sha256, size=bytes)
            artifact_in.update(fields)
        else:
            artifact_in["content_base64"] = base64.b64encode(content).decode("ascii")
            if sha256 is not None:
                artifact_in["sha256"] = sha256
            if bytes is not None:
                artifact_in["bytes"] = bytes

        return self.post_json(
            f"/calculations/{calculation_ref}/artifacts",
            {"artifacts": [artifact_in]},
            idempotency_key=idempotency_key,
        )

    def upload_thermoml(
        self,
        path: "str | Path",
        *,
        rights: dict[str, Any],
        idempotency_key: str,
        doi: str | None = None,
        filename: str | None = None,
    ) -> Any:
        """POST a standalone ThermoML XML document to
        ``/api/v1/uploads/thermoml`` — not the NIST bulk
        archive path, which is a backend-only CLI
        (``backend/scripts/thermoml_cp_import.py --archive``).

        Reads the local file at ``path``, base64-encodes its contents,
        and posts a ``ThermoMLUploadRequest``-shaped payload — the same
        read-encode-post shape as :meth:`upload_artifact`, the only
        other typed method that sends inline file bytes. Always commits
        — this route has no preview mode (see the backend route's own
        docstring); run the same file through the backend CLI's default
        (no ``--commit``) dry run instead if a preview is wanted.

        ``rights`` is required (unlike every other typed upload method's
        optional rights) — see ``ThermoMLUploadRequest.rights`` on the
        backend for why: this route's whole content is a document the
        caller is asserting the right to submit, with no NIST/TRC
        ``source_terms`` to fall back on. Pass e.g.
        ``{"license": "CC0-1.0", "depositor_attests_right_to_license": True}``.

        ``idempotency_key`` is required (unlike every other typed upload
        method's optional key): this route itself requires the
        ``Idempotency-Key`` header (it is optional on other upload routes)
        and refuses a keyless request at the wire, so a default of
        ``None`` here would just defer that failure to the server for no
        benefit.

        ``doi`` overrides the file's own ``Citation/sDOI`` only when the
        file carries none; a value that disagrees with the file's own
        ``sDOI`` is refused (``thermoml_doi_conflict``).
        """
        import base64
        import pathlib

        src = pathlib.Path(path)
        if not src.exists():
            raise ValueError(f"ThermoML file does not exist: {src}")
        if not src.is_file():
            raise ValueError(f"ThermoML path is not a file: {src}")
        content = src.read_bytes()
        payload: dict[str, Any] = {
            "filename": filename or src.name,
            "content_base64": base64.b64encode(content).decode("ascii"),
            "rights": rights,
        }
        if doi is not None:
            payload["doi"] = doi

        return self.post_json(
            "/uploads/thermoml", payload, idempotency_key=idempotency_key
        )

    def upload_artifacts(
        self,
        plan: "Iterable[Any]",
        *,
        idempotency_key_prefix: str | None = None,
        batch_by_calculation: bool = False,
        content_encoding: str | None = None,
        zstd_level: int | None = None,
    ) -> "list[Any] | list[ArtifactUploadBatchResult]":
        """Execute a builder-produced artifact plan.

        Each entry in ``plan`` must expose ``calculation_id``, the
        calculation's ``calculation_ref`` (``calc_`` ref), ``path``, ``kind``, and the optional ``sha256``, ``bytes``,
        ``label``, ``calculation_key`` fields — i.e. the shape of
        :class:`tckdb_client.builders.PlannedArtifactUpload`.

        Two dispatch modes:

        - **``batch_by_calculation=False`` (default).** Each item is
          uploaded in its own POST, in caller order. The first
          failure propagates immediately; partial progress is the
          caller's responsibility to handle. Returns a list of
          per-artifact server responses, one per plan item.
        - **``batch_by_calculation=True``.** Items are grouped by
          ``calculation_id`` (insertion-order-preserving) and each
          group is sent in a single POST to
          ``/calculations/{calculation_ref}/artifacts``. The
          per-calculation request is **atomic** server-side: any
          per-artifact validation failure in the batch rejects the
          whole batch with 422 and no DB rows or S3 writes survive,
          and a pass-2 storage failure compensates earlier S3 writes
          before returning 503. Returns a list of
          :class:`ArtifactUploadBatchResult` records, one per request,
          preserving caller-supplied group order and intra-group item order.
          A calculation's files are split into several requests when
          together they exceed 64 MiB (the builders' inline budget), so one
          request stays under the proxy body limit; the first request keeps
          the key below, later ones end in ``artifact-batch-2``, ``-3``, ….
          Atomicity is then per request, not per calculation. With zstd, the
          limit on the wire is counted in frame bytes and the raw files of one
          request are held to the server's 200 MiB total, so a request also
          ends when the next file would pass either.

        ``content_encoding`` and ``zstd_level`` apply to every item when
        given; otherwise each item's own (``PlannedArtifactUpload.content_encoding``,
        ``zstd_level``) is used, and a plain item is sent as is.

        **Pre-dispatch validation** (both modes): every plan item
        must be a ``PlannedArtifactUpload``-like object with a
        non-empty string ``kind``, an int ``calculation_id``, a ``calc_``
        ``calculation_ref`` (the server takes no row id in the path), and a
        local ``path`` that exists and is a regular file. Any failure
        raises ``TypeError`` / ``ValueError`` *before* the first HTTP
        request is issued so a malformed plan cannot leave the
        server in a half-uploaded state.

        **Idempotency keys**:

        - ``batch_by_calculation=False``:
          ``f"{prefix}:{calculation_key}:{kind}"`` per artifact, same
          as before.
        - ``batch_by_calculation=True``:
          ``f"{prefix}:{first_calculation_key}:artifact-batch"`` per
          group — one key per batch POST. The ``first_calculation_key``
          is the ``calculation_key`` of the first item in the group's
          caller-order slice; deterministic for the same plan.

        Server-side atomicity is the load-bearing premise for batch
        mode. See the backend route
        ``POST /api/v1/calculations/{calculation_ref}/artifacts`` and
        its tests in
        ``backend/tests/api/test_api_calculation_artifacts.py``
        (``TestBatchAtomicity`` + ``TestStorageFailure``).
        """
        import base64
        import pathlib

        from tckdb_client.builders.artifact import (
            ensure_content_encoding,
            ensure_zstd_level,
            zstd_wire_fields,
        )
        from tckdb_client.idempotency import validate_idempotency_key

        items = list(plan)
        if content_encoding is not None:
            ensure_content_encoding(content_encoding)
        if zstd_level is not None:
            ensure_zstd_level(zstd_level)

        # --- Pre-dispatch validation (both modes) -------------------
        # Validate every item up front so a malformed plan never
        # leaves the server in a half-uploaded state.
        for i, item in enumerate(items):
            calc_id = getattr(item, "calculation_id", None)
            if not isinstance(calc_id, int) or isinstance(calc_id, bool):
                raise TypeError(
                    f"upload_artifacts: plan[{i}].calculation_id must "
                    f"be an int, got {type(calc_id).__name__}."
                )
            kind = getattr(item, "kind", None)
            if not isinstance(kind, str) or not kind.strip():
                raise ValueError(
                    f"upload_artifacts: plan[{i}].kind must be a "
                    f"non-empty string, got {kind!r}."
                )
            raw_path = getattr(item, "path", None)
            if raw_path is None:
                raise ValueError(
                    f"upload_artifacts: plan[{i}].path is required."
                )
            src = pathlib.Path(raw_path)
            if not src.exists():
                raise ValueError(
                    f"upload_artifacts: plan[{i}] artifact file does "
                    f"not exist: {src}"
                )
            if not src.is_file():
                raise ValueError(
                    f"upload_artifacts: plan[{i}] artifact path is "
                    f"not a regular file: {src}"
                )
            _require_calculation_ref(
                getattr(item, "calculation_ref", None),
                where=f"upload_artifacts: plan[{i}].calculation_ref",
            )

        if not batch_by_calculation:
            return self._upload_artifacts_sequential(
                items,
                idempotency_key_prefix=idempotency_key_prefix,
                content_encoding=content_encoding,
                zstd_level=zstd_level,
            )

        # --- Batch mode --------------------------------------------
        # Group by calculation_id; insertion-order-preserving (Py 3.7+
        # dict iteration order) so caller-supplied group order is
        # stable across runs.
        groups: dict[int, list[Any]] = {}
        for item in items:
            groups.setdefault(item.calculation_id, []).append(item)
        # Address each calculation by its ``calc_`` ref (every item in a group
        # names the same calculation, so the first item's ref stands for the
        # group; pre-dispatch validation has checked each one).
        group_ref: dict[int, str] = {
            cid: grp[0].calculation_ref for cid, grp in groups.items()
        }

        # One request must stay under the inline budget (the proxy body limit),
        # so a calculation's files are split into several requests by size.
        from tckdb_client.builders import artifact as artifact_limits

        # A zstd item is compressed here, once, for its frame size; the request is cut on frame bytes
        # (the wire) and on raw bytes (the server's cap on one request).
        framed: dict[int, dict[str, Any]] = {}
        for item in items:
            if _item_encoding(item, content_encoding) == "zstd":
                level = zstd_level if zstd_level is not None else getattr(item, "zstd_level", 3)
                fields = zstd_wire_fields(pathlib.Path(item.path).read_bytes(), ensure_zstd_level(level))
                _require_declared_raw(
                    pathlib.Path(item.path),
                    fields,
                    sha256=getattr(item, "sha256", None),
                    size=getattr(item, "bytes", None),
                )
                framed[id(item)] = fields

        chunks: list[tuple[int, int, list[Any]]] = []
        for calc_id, group_items in groups.items():
            current: list[Any] = []
            used_wire = used_raw = 0
            n = 0
            for item in group_items:
                raw = pathlib.Path(item.path).stat().st_size
                wire = raw
                if id(item) in framed:
                    encoded = framed[id(item)]["content_base64"]
                    wire = len(encoded) // 4 * 3 - encoded.count("=")
                if current and (
                    used_wire + wire > artifact_limits.INLINE_TOTAL_BUDGET_BYTES
                    or used_raw + raw > artifact_limits.MAX_TOTAL_UPLOAD_BYTES
                ):
                    chunks.append((calc_id, n, current))
                    current, used_wire, used_raw, n = [], 0, 0, n + 1
                current.append(item)
                used_wire += wire
                used_raw += raw
            chunks.append((calc_id, n, current))

        results: list[ArtifactUploadBatchResult] = []
        for calc_id, chunk_no, group_items in chunks:
            artifact_payloads: list[dict[str, Any]] = []
            calc_keys: list[str] = []
            for item in group_items:
                src = pathlib.Path(item.path)
                artifact_in: dict[str, Any] = {
                    "kind": item.kind,
                    "filename": (
                        getattr(item, "filename", None) or src.name
                    ),
                }
                if id(item) in framed:
                    artifact_in.update(framed[id(item)])
                else:
                    artifact_in["content_base64"] = (
                        base64.b64encode(src.read_bytes()).decode("ascii")
                    )
                    if getattr(item, "sha256", None) is not None:
                        artifact_in["sha256"] = item.sha256
                    if getattr(item, "bytes", None) is not None:
                        artifact_in["bytes"] = item.bytes
                artifact_payloads.append(artifact_in)
                calc_keys.append(
                    getattr(item, "calculation_key", str(calc_id))
                )

            idem: str | None = None
            if idempotency_key_prefix is not None:
                first_key = calc_keys[0] if calc_keys else str(calc_id)
                # The first request of a calculation keeps the long-standing
                # key; later ones (only when the files exceed the budget) are
                # numbered so each distinct body has its own key.
                suffix = "artifact-batch" if chunk_no == 0 else f"artifact-batch-{chunk_no + 1}"
                idem = validate_idempotency_key(
                    f"{idempotency_key_prefix}:{first_key}:{suffix}"
                )

            http = self.request_json(
                "POST",
                f"/calculations/{group_ref[calc_id]}/artifacts",
                json={"artifacts": artifact_payloads},
                idempotency_key=idem,
            )
            body = http.data
            body_warnings = (
                body.get("warnings") if isinstance(body, dict) else None
            )
            results.append(
                ArtifactUploadBatchResult(
                    calculation_id=calc_id,
                    calculation_keys=tuple(calc_keys),
                    artifact_count=len(artifact_payloads),
                    response=body,
                    calculation_ref=group_ref[calc_id],
                    status_code=http.status_code,
                    request_id=http.request_id,
                    replayed=http.idempotency_replayed,
                    warnings=tuple(body_warnings or ()),
                )
            )
        return results

    def _upload_artifacts_sequential(
        self,
        items: "list[Any]",
        *,
        idempotency_key_prefix: str | None,
        content_encoding: str | None = None,
        zstd_level: int | None = None,
    ) -> list[Any]:
        """One POST per artifact (legacy default path).

        Pre-dispatch validation in ``upload_artifacts`` has already
        confirmed every item is well-formed and points at a real
        file; this helper just dispatches.
        """
        from tckdb_client.idempotency import validate_idempotency_key

        results: list[Any] = []
        for item in items:
            calc_id = item.calculation_id
            idem: str | None = None
            if idempotency_key_prefix is not None:
                idem = validate_idempotency_key(
                    f"{idempotency_key_prefix}:"
                    f"{getattr(item, 'calculation_key', calc_id)}:"
                    f"{item.kind}"
                )
            results.append(
                self.upload_artifact(
                    item.calculation_ref,
                    item.path,
                    item.kind,
                    sha256=getattr(item, "sha256", None),
                    bytes=getattr(item, "bytes", None),
                    idempotency_key=idem,
                    content_encoding=_item_encoding(item, content_encoding),
                    zstd_level=zstd_level if zstd_level is not None else getattr(item, "zstd_level", 3),
                )
            )
        return results

    def bundle_dry_run(self, bundle: Any) -> Any:
        """POST a contribution bundle to ``/bundles/dry-run`` (no idempotency)."""
        return self.post_json("/bundles/dry-run", bundle)

    def bundle_submit(
        self,
        bundle: Any,
        *,
        idempotency_key: str | None = None,
    ) -> Any:
        """POST a contribution bundle to ``/bundles/submit``."""
        return self.post_json(
            "/bundles/submit", bundle, idempotency_key=idempotency_key
        )

    def delete_record(self, record_type: str, public_ref: str, reason: str) -> Any:
        """Delete one scientific record, approved or never approved (admin only), by POSTing
        ``{record_type, public_ref, reason}`` to ``/admin/record-deletions``.

        Returns the audit entry the server wrote; its ``first_approved_at`` is ``None`` for a
        record that was never approved. The server refuses with ``record_deletion_cited`` (409,
        ``context.cited_by`` lists what to delete first), ``record_deletion_in_published_release``
        (409) or ``record_deleted`` (410), each raised as a :class:`TCKDBHTTPError` subclass.
        """
        return self.post_json(
            "/admin/record-deletions",
            {"record_type": record_type, "public_ref": public_ref, "reason": reason},
        )

    # ------------------------------------------------------------------
    # Curator methods
    # ------------------------------------------------------------------
    #
    # Server-gated to curators and admins: the client sends the key it holds and surfaces the server's 403.
    # A rejected source withdraws the records that rest on it through the chain of required sources; a deprecated
    # source withdraws only its direct dependents.

    def approval_plan(self, submission_id: int) -> SubmissionApprovalPlan:
        """``GET /submissions/{submission_id}/approval-plan`` — what approving the submission would do.

        Nothing is changed. The plan lists, by public ref, the records it would approve, deprecate or refuse; a
        refused entry carries its ``reason`` code and the unapproved ``required_sources`` it rests on.
        """
        return self.request_json("GET", f"/submissions/{int(submission_id)}/approval-plan").data

    def list_record_source_tasks(
        self,
        *,
        state: Literal["open", "resolved", "all"] | None = None,
        offset: int | None = None,
        limit: int | None = None,
    ) -> RecordSourceTaskPage:
        """``GET /record-source-tasks`` — tasks for approved records whose required source was withdrawn.

        Only the arguments that are set are sent; the server lists ``open`` tasks by default.
        """
        return self.request_json(
            "GET", "/record-source-tasks", params={"state": state, "offset": offset, "limit": limit}
        ).data

    def get_record_source_task(self, task_ref: str) -> RecordSourceTask:
        """``GET /record-source-tasks/{task_ref}`` — one task by its public ref.

        An unknown ref raises a 404 ``handle_not_found``; a ref of another type raises a 422
        ``handle_type_mismatch``.
        """
        return self.request_json("GET", f"/record-source-tasks/{quote(task_ref, safe='')}").data

    def resolve_record_source_task(
        self,
        task_ref: str,
        outcome: Literal["stands", "affected"],
        note: str | None = None,
    ) -> RecordSourceTask:
        """``POST /record-source-tasks/{task_ref}/resolve`` — close a task with the curator's answer.

        ``outcome`` is required. ``stands`` stops the withdrawal at this record: no record above it is withdrawn by
        that source through it, while the source keeps the status it had when the task was resolved. ``affected``
        leaves it withdrawn. Any other value raises :class:`ValueError` before a request is sent. ``note`` is sent
        only when given.

        The server refuses an unknown ref with 404 ``handle_not_found``, a ref of another type or a missing
        ``outcome`` with 422 (``handle_type_mismatch`` for the former), and a caller who is not a curator with 403.
        """
        if outcome not in _SOURCE_TASK_OUTCOMES:
            raise ValueError(f"outcome must be one of {sorted(_SOURCE_TASK_OUTCOMES)}; got {outcome!r}")
        body: dict[str, Any] = {"outcome": outcome}
        if note is not None:
            body["note"] = note
        return self.request_json("POST", f"/record-source-tasks/{quote(task_ref, safe='')}/resolve", json=body).data

    # ------------------------------------------------------------------
    # Scientific read/query methods (/api/v1/scientific/*)
    # ------------------------------------------------------------------
    #
    # Thin wrappers over the backend scientific read API. They serialize
    # parameters and return parsed JSON; they do NOT rank, select, or
    # interpret responses, and they hold no ARC/RMG-specific logic.

    def search_species(
        self,
        *,
        smiles: str | None = None,
        inchi: str | None = None,
        inchi_key: str | None = None,
        formula: str | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        electronic_state_kind: str | None = None,
        species_entry_kind: str | None = None,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> SpeciesSearchResponse:
        """``GET /scientific/species/search`` — discover species by identity.

        At least one identifier (``smiles``, ``inchi``, ``inchi_key``,
        ``formula``, ``species_ref``, ``species_entry_ref``) must be
        supplied. Returns the parsed ``ScientificSpeciesSearchResponse``
        JSON envelope.
        """
        params = {
            "smiles": smiles,
            "inchi": inchi,
            "inchi_key": inchi_key,
            "formula": formula,
            "charge": charge,
            "multiplicity": multiplicity,
            "electronic_state_kind": electronic_state_kind,
            "species_entry_kind": species_entry_kind,
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/species/search",
            params=params,
            authenticated=False,
        ).data

    def browse_species(
        self,
        *,
        formula: str | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        electronic_state_kind: str | None = None,
        species_entry_kind: str | None = None,
        elements: str | None = None,
        elem_mode: str | None = None,
        max_heavy_atoms: int | None = None,
        min_heavy_atoms: int | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include_without_data: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> SpeciesBrowseResponse:
        """``GET /scientific/species/browse`` -- list species, no identifier required.

        The sibling of :meth:`search_species` for "what does this archive
        hold" rather than "find this species": every parameter here is
        species-level (narrows which species are candidates) except the
        five review/entry filters, which behave exactly as they do on
        ``search_species``. No identifier parameter exists on this method
        at all -- ``smiles`` / ``inchi`` / ``inchi_key`` / ``species_ref``
        / ``species_entry_ref`` are not accepted by the backend route and
        are not offered here.

        ``elements`` is a comma-separated list of element symbols (e.g.
        ``"C,N,S"``); ``elem_mode`` is ``"all"`` (default -- every listed
        element must be present) or ``"any"`` (at least one is enough).
        ``max_heavy_atoms`` / ``min_heavy_atoms`` bound the species' non-
        hydrogen atom count, inclusive on both ends.

        A species entry that holds no data (no calculation, conformer group, thermo, statmech or transport record) is
        left out of the listing; ``include_without_data=True`` lists it. ``request["without_data"]["not_shown"]`` in
        the response counts the entries left out, and is the number the switch adds.

        ``include`` accepts only ``"review"``, ``"internal_ids"`` and
        ``"all"`` on this endpoint. Unlike ``search_species``, the four
        section tokens (``"thermo"``, ``"statmech"``, ``"transport"``,
        ``"conformers"``) are refused here with 422
        ``unknown_include_token`` -- their payload is a raw integer-
        primary-key array, which is fine to hand to a caller who supplied
        an identifier but not to an unauthenticated, identifier-free,
        whole-corpus listing. This method does not offer them.

        Server-side bounds this method does not mirror or re-validate:
        ``limit`` is capped at 200, ``elements`` accepts at most 10
        comma-separated symbols and 256 characters. A violation surfaces
        as a 422 from the request rather than a client-side exception --
        deliberately, so the two bounds cannot drift apart the way a
        duplicated constant would.

        Returns the parsed ``ScientificSpeciesBrowseResponse`` JSON
        envelope -- field-for-field identical to ``search_species``'s
        response (see :data:`tckdb_client.scientific_types.SpeciesBrowseResponse`).
        """
        params = {
            "formula": formula,
            "charge": charge,
            "multiplicity": multiplicity,
            "electronic_state_kind": electronic_state_kind,
            "species_entry_kind": species_entry_kind,
            "elements": elements,
            "elem_mode": elem_mode,
            "max_heavy_atoms": max_heavy_atoms,
            "min_heavy_atoms": min_heavy_atoms,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include_without_data": include_without_data,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/species/browse",
            params=params,
            authenticated=False,
        ).data

    def search_reactions(
        self,
        *,
        reactants: list[str] | None = None,
        products: list[str] | None = None,
        reactant_entry_refs: list[str] | None = None,
        product_entry_refs: list[str] | None = None,
        orientation: str | None = None,
        match: str | None = None,
        family: str | None = None,
        reaction_ref: str | None = None,
        reaction_entry_ref: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: str = "POST",
    ) -> ReactionSearchResponse:
        """``GET|POST /scientific/reactions/search`` — discover reaction entries.

        Defaults to ``POST`` because reactant/product SMILES often contain
        characters (``[`` ``]`` ``+``) that round-trip awkwardly through
        query strings. Pass ``method_http='GET'`` to force the GET form. Returns
        the parsed ``ScientificReactionSearchResponse`` JSON envelope.

        ``reaction_ref`` / ``reaction_entry_ref`` may be supplied
        as standalone identity filters (no SMILES required).

        ``reactant_entry_refs`` / ``product_entry_refs`` name species entries (``spe_...``) as the reactants and
        products: the reactions of their species are found, and each record's ``entry_orientation`` is
        ``"as_queried"`` or ``"opposite"`` by whether the named entries are among the entry's reactants and products
        the way they are named. Named by SMILES alone, an entry whose two sides are different entries of one species
        (Z-but-2-ene to E-but-2-ene) has ``entry_orientation`` ``"same_species_different_entries"``.

        ``match`` selects how the supplied species lists are compared with a
        stored reaction side. The server default is ``"contains"`` — set
        containment per role, so ``reactants=["NN"]`` alone means "every
        reaction with NN among its reactants" and leaves the product side
        unconstrained. ``match="exact"`` asks for precisely one equation,
        both sides, counts included; it is what this endpoint did
        unconditionally before the parameter existed. Left ``None`` the
        field is not sent and the server default applies.
        """
        common = {
            "reactants": reactants,
            "products": products,
            "reactant_entry_refs": reactant_entry_refs,
            "product_entry_refs": product_entry_refs,
            "orientation": orientation,
            "match": match,
            "family": family,
            "reaction_ref": reaction_ref,
            "reaction_entry_ref": reaction_entry_ref,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        if method_http.upper() == "GET":
            return self.request_json(
                "GET",
                "/scientific/reactions/search",
                params={**common, "profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
                authenticated=False,
            ).data
        body = {k: v for k, v in common.items() if v is not None}
        return self.request_json(
            "POST",
            "/scientific/reactions/search",
            json=body,
            params={"profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
            authenticated=False,
        ).data

    def browse_reactions(
        self,
        *,
        family: str | None = None,
        reactant_smiles: str | list[str] | None = None,
        product_smiles: str | list[str] | None = None,
        orientation: str | None = None,
        has_kinetics: bool | None = None,
        has_transition_state: bool | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> ReactionSearchResponse:
        """``GET /scientific/reactions/browse`` -- list reaction entries, no filter required.

        The sibling of :meth:`search_reactions` for "what does this
        archive hold" rather than "find this reaction": no parameter here
        is required, unlike ``search_reactions``, which 422s
        (``missing_reaction_search_filter``) on a request with neither a
        chemistry filter nor an explicit ref. ``reactant_smiles`` /
        ``product_smiles`` each accept one exact-match SMILES string or a
        list of several -- the browse analogue of ``search_reactions``'s
        ``reactants`` / ``products`` lists, narrowing an open listing by
        set containment on one or both sides. A list serializes as a
        repeated query parameter (``?reactant_smiles=C&reactant_smiles=O``);
        every supplied SMILES must appear among a reaction's participants,
        and if any of them fails to resolve to a species TCKDB has, the
        server returns an empty result rather than a partial match. There
        is no ``reaction_ref`` / ``reaction_entry_ref`` parameter here; a
        caller who already has one wants :meth:`search_reactions`.

        ``orientation`` selects which way round an entry may be written
        relative to the query -- the same vocabulary
        :meth:`search_reactions` uses (``"as_queried"``, ``"opposite"``,
        ``"any"``).

        The server default with a side given is ``"as_queried"``:
        ``reactant_smiles`` matches only an entry's reactants as written
        and ``product_smiles`` only its products. Pass
        ``orientation="any"`` to also match an entry written the other
        way round. ``entry_orientation`` on each record says how that
        entry is written relative to the query: ``"as_queried"``,
        ``"opposite"``, ``"symmetric"`` (its two sides are the same
        species entries) or ``"same_species_different_entries"`` (its two sides are different
        entries of one species). With neither side given it is ``None``, and
        ``"as_queried"`` or ``"opposite"`` is refused
        (``orientation_requires_reaction_sides``). Left ``None`` here,
        the parameter is not sent and the server default applies.

        Returns the parsed ``ScientificReactionSearchResponse`` JSON
        envelope -- field-for-field identical to ``search_reactions``'s
        response (see :data:`tckdb_client.scientific_types.ReactionRecord`,
        which now also carries ``formula``/``stoichiometry`` per
        participant).
        """
        params = {
            "family": family,
            "reactant_smiles": reactant_smiles,
            "product_smiles": product_smiles,
            "orientation": orientation,
            "has_kinetics": has_kinetics,
            "has_transition_state": has_transition_state,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/reactions/browse",
            params=params,
            authenticated=False,
        ).data

    def get_reaction_kinetics(
        self,
        reaction_entry_id: int | str,
        *,
        coverage_temperature_min_k: float | None = None,
        coverage_temperature_max_k: float | None = None,
        pressure_bar: float | None = None,
        pressure: float | None = None,
        model_kind: str | None = None,
        level_of_theory_id: int | None = None,
        level_of_theory_ref: str | None = None,
        software: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        scientific_origin: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        check_inputs: bool | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> ReactionKineticsResponse:
        """``GET /scientific/reaction-entries/{reaction_entry_id}/kinetics``.

        ``check_inputs=True`` (with ``include=['assessments']`` and ``limit`` of at most 10) compares each stored
        assessment's inputs with today's; without it a list reports ``inputs_unchecked``, never ``current``.

        ``reaction_entry_id`` accepts the integer
        ``reaction_entry.id`` or a public ref of the form ``rxe_...``.
        Supplying a ``chem_reaction.id`` or a wrong-prefix ref returns
        422 / 404. Returns the parsed ``ScientificReactionKineticsResponse``
        JSON envelope. Provenance keys are always present in each record;
        TS-chain fields are ``null`` for non-TS-backed kinetics.
        ``pressure_bar`` is canonical; ``pressure`` is a deprecated alias.
        """
        path = f"/scientific/reaction-entries/{reaction_entry_id}/kinetics"
        params = {
            "coverage_temperature_min_k": coverage_temperature_min_k,
            "coverage_temperature_max_k": coverage_temperature_max_k,
            "pressure_bar": pressure_bar,
            "pressure": pressure,
            "model_kind": model_kind,
            "level_of_theory_id": level_of_theory_id,
            "level_of_theory_ref": level_of_theory_ref,
            "software": software,
            "method": method,
            "basis": basis,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "scientific_origin": scientific_origin,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "check_inputs": check_inputs,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET", path, params=params, authenticated=False
        ).data

    def get_species_thermo(
        self,
        species_entry_id: int | str,
        *,
        coverage_temperature_min_k: float | None = None,
        coverage_temperature_max_k: float | None = None,
        model_kind: str | None = None,
        level_of_theory_id: int | None = None,
        level_of_theory_ref: str | None = None,
        software: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        scientific_origin: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        check_inputs: bool | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> SpeciesThermoResponse:
        """``GET /scientific/species-entries/{species_entry_id}/thermo``.

        ``check_inputs=True`` (with ``include=['assessments']`` and ``limit`` of at most 10) compares each stored
        assessment's inputs with today's; without it a list reports ``inputs_unchecked``, never ``current``.

        ``species_entry_id`` accepts the integer
        ``species_entry.id`` or a public ref of the form ``spe_...``.
        Supplying a ``species.id`` or a wrong-prefix ref returns 422 / 404.
        Returns the parsed ``ScientificSpeciesThermoResponse`` JSON
        envelope.
        """
        path = f"/scientific/species-entries/{species_entry_id}/thermo"
        params = {
            "coverage_temperature_min_k": coverage_temperature_min_k,
            "coverage_temperature_max_k": coverage_temperature_max_k,
            "model_kind": model_kind,
            "level_of_theory_id": level_of_theory_id,
            "level_of_theory_ref": level_of_theory_ref,
            "software": software,
            "method": method,
            "basis": basis,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "scientific_origin": scientific_origin,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "check_inputs": check_inputs,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET", path, params=params, authenticated=False
        ).data

    def select_species_thermo(
        self,
        species_entry_ref: str,
        *,
        target: Mapping[str, Any],
        policy: str | None = None,
        result_mode: str | None = None,
        min_review_status: str | None = None,
        temperature_k: float | None = None,
        phase: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        ordering: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> ThermoSelectionResponse:
        """``POST /scientific/species-entries/{ref}/thermo/select``.

        Selection of one species entry's thermo record for the
        gas-phase formation enthalpy at 298.15 K: which records are eligible, and the order a stored ordering gives
        them. An ordering only orders eligible records; it changes no value, and records that tie on every rule are
        returned as a tie. Read-only; the ordinary :meth:`get_species_thermo` browse order is unchanged.

        ``ordering`` is the ``ord_...`` ref of a stored ordering (see :meth:`list_selection_orderings`); omitted, the
        instance default applies. The answer's ``ordering`` names the ordering and version used.

        ``species_entry_ref`` must be a public ``spe_...`` ref; an integer id is
        refused here and by the server. ``target`` is required:
        ``{"kind": "equilibrium_ensemble"}`` or ``{"kind": "single_conformer",
        "conformer_group_ref": "cg_..."}``. ``policy`` is an administrative order: ``default`` (the server
        default), ``most_reviewed`` or ``latest``;
        ``result_mode`` is ``all`` (default) or ``first``. ``temperature_k`` and
        ``phase`` exist only so a conflicting value is refused by the server
        (422 ``thermo_selection_condition_conflict``), never silently changed.

        The result's ``outcome`` and ``basis`` are the server's explanation:
        report them verbatim. ``selection`` names a record only when the outcome
        supports one, and says so when the choice was administrative.

        ``filters`` narrows the candidates by facts first, with the thermo search's own vocabulary
        (``model_kind``, ``level_of_theory_ref``, ``software``); ``eligibility`` lifts named defaults
        (``include_rejected``, ``include_deprecated``, ``include_hard_failed_evidence``,
        ``include_confirmed_findings``). Both are sent only when given. The answer's ``filters``,
        ``eligibility`` and ``funnel`` say what each step did; ``curated`` cannot be overridden.
        """
        path = _selection_path(species_entry_ref)
        body: ThermoSelectionRequest = _selection_body(
            target=target, policy=policy, result_mode=result_mode,
            min_review_status=min_review_status, temperature_k=temperature_k, phase=phase,
            filters=filters, eligibility=eligibility, ordering=ordering,
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_species_thermo_selection_manifest(
        self,
        species_entry_ref: str,
        *,
        target: Mapping[str, Any],
        policy: str | None = None,
        result_mode: str | None = None,
        min_review_status: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        ordering: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> JSONDict:
        """``POST /scientific/species-entries/{ref}/thermo/select/manifest``.

        The replayable decision manifest for the same request as
        :meth:`select_species_thermo`: public refs only, enough to recompute the
        decision with no database.
        """
        body = _selection_body(
            target=target, policy=policy, result_mode=result_mode,
            min_review_status=min_review_status, temperature_k=None, phase=None,
            filters=filters, eligibility=eligibility, ordering=ordering,
        )
        return self.request_json(
            "POST", _selection_path(species_entry_ref) + "/manifest", json=body,
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def select_reaction_kinetics(
        self,
        reaction_entry_ref: str,
        *,
        reactant_side: Sequence[str],
        target: Mapping[str, Any],
        coefficient_basis: str,
        temperature_min_k: float,
        temperature_max_k: float,
        pressure: Mapping[str, Any],
        collider: Mapping[str, Any] | None = None,
        policy: str | None = None,
        mode: str | None = None,
        min_review_status: str | None = None,
        phase: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> KineticsSelectionResponse:
        """``POST /scientific/reaction-entries/{ref}/kinetics/select``.

        Selection among one reaction entry's stored rate coefficients, for one stated gas-phase
        question: which determinations are eligible and their display order. TCKDB ranks no method above another.
        Read-only; the ordinary :meth:`get_reaction_kinetics` browse order is unchanged.

        ``reaction_entry_ref`` must be a public ``rxe_...`` ref; an integer id is refused here and by the server.
        The question is required and is never defaulted: ``reactant_side`` (the species-entry refs the rate must
        consume, one per molecule; it must be one side of the entry, and the response's ``request.resolved_direction``
        says which), ``target`` (``{"kind": "whole_reaction"}``, or ``resolved_channel`` with
        ``transition_state_entry_ref`` or ``network_ref`` and ``channel_key``), ``coefficient_basis``
        (``elementary_coefficient``, ``third_body_kernel`` or ``composition_effective_coefficient``), the
        temperature window and ``pressure`` (``{"kind": "independent"}``, ``{"kind": "high_pressure_limit"}`` or
        ``{"kind": "finite", "min_bar": ..., "max_bar": ...}``). A ``collider``
        (``{"components": [{"species_ref": "spc_..."}]}``, with ``mole_fraction`` on each of two or more for a
        mixture) is required for a finite pressure and for a composition-effective coefficient. ``policy`` is an
        administrative order: ``default`` (the server default), ``most_reviewed`` or ``latest``; ``mode`` is ``all``
        (default) or ``first``. ``phase`` exists only so a conflicting value is refused by the server.

        The result's ``outcome`` and ``basis`` are the server's explanation: report them verbatim. ``selection``
        names a determination (with every eligible fitted representation of it) only when the outcome supports one,
        and says so when the choice was administrative. A population over the server's cap of 500 visible records
        is a 422 (``kinetics_selection_population_too_large``); this client never caps or pages it itself.
        """
        path = _kinetics_selection_path(reaction_entry_ref)
        body = _kinetics_selection_body(
            reactant_side=reactant_side, target=target, coefficient_basis=coefficient_basis,
            temperature_min_k=temperature_min_k, temperature_max_k=temperature_max_k, pressure=pressure,
            collider=collider, policy=policy, mode=mode, min_review_status=min_review_status, phase=phase,
            filters=filters, eligibility=eligibility,
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_reaction_kinetics_selection_manifest(
        self,
        reaction_entry_ref: str,
        *,
        reactant_side: Sequence[str],
        target: Mapping[str, Any],
        coefficient_basis: str,
        temperature_min_k: float,
        temperature_max_k: float,
        pressure: Mapping[str, Any],
        collider: Mapping[str, Any] | None = None,
        policy: str | None = None,
        mode: str | None = None,
        min_review_status: str | None = None,
        phase: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> JSONDict:
        """``POST /scientific/reaction-entries/{ref}/kinetics/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_reaction_kinetics`: public refs
        only, enough to recompute the decision with no database. It is a new snapshot of the current data, not a
        retrieval of an earlier selection.
        """
        body = _kinetics_selection_body(
            reactant_side=reactant_side, target=target, coefficient_basis=coefficient_basis,
            temperature_min_k=temperature_min_k, temperature_max_k=temperature_max_k, pressure=pressure,
            collider=collider, policy=policy, mode=mode, min_review_status=min_review_status, phase=phase,
            filters=filters, eligibility=eligibility,
        )
        return self.request_json(
            "POST", _kinetics_selection_path(reaction_entry_ref) + "/manifest", json=body,
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def select_species_calculations(
        self,
        species_entry_ref: str,
        *,
        intent: str | None = None,
        quantity: Any = UNSET,
        coverage_requirement: str | None = None,
        validation_claim: str | None = None,
        min_review_status: str | None = None,
        geometry_ref: str | None = None,
        member_refs: Sequence[str] | None = None,
        recipe: Mapping[str, Any] | None = None,
        require_stable_reference: bool | None = None,
        administrative_policy: str | None = None,
        result_mode: str | None = None,
        repeat_policy: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> StructureSelectionResponse:
        """``POST /scientific/species-entries/{ref}/calculations/select``.

        The lowest comparable recorded energy among one species entry's calculations, or (``protocol_coverage``) the
        protocols that cover every requested member, listed in display order. Read-only; browse orders are unchanged.
        ``intent`` is ``recorded_minimum`` (the server default) or ``protocol_coverage`` (which needs a fixed
        ``geometry_ref``).

        Values are ordered only inside one cohort (the same established recipe, quantity and energy convention);
        several cohorts end as ``incomparable_alternatives``. The answer is conditional on the authorized population
        the caller can see. A population over the server's bounds is a coded 422, never an answer from a prefix; this client
        never caps or pages it. Report ``outcome`` and ``basis`` verbatim. The client invents no default of the
        question: only the fields you pass are sent.
        """
        path = _structure_selection_path("species-entries", species_entry_ref, "calculations")
        body = _structure_selection_body(
            {
                "intent": intent, "quantity": quantity, "coverage_requirement": coverage_requirement,
                "validation_claim": validation_claim, "min_review_status": min_review_status,
                "geometry_ref": geometry_ref, "member_refs": member_refs,
                "recipe": recipe, "require_stable_reference": require_stable_reference,
                "administrative_policy": administrative_policy, "result_mode": result_mode,
                "repeat_policy": repeat_policy, "filters": filters, "eligibility": eligibility,
            }
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_species_calculation_selection_manifest(
        self,
        species_entry_ref: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
        **request: Any,
    ) -> JSONDict:
        """``POST /scientific/species-entries/{ref}/calculations/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_species_calculations` (pass the same
        keyword arguments). Public refs only. A new snapshot of the current data, not a saved decision. Its digests are
        checksums, not signatures.
        """
        path = _structure_selection_path("species-entries", species_entry_ref, "calculations") + "/manifest"
        return self.request_json(
            "POST", path, json=_structure_selection_body(request),
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def select_conformer_basins(
        self,
        species_entry_ref: str,
        *,
        intent: str | None = None,
        quantity: Any = UNSET,
        coverage_requirement: str | None = None,
        validation_claim: str | None = None,
        min_review_status: str | None = None,
        geometry_ref: str | None = None,
        member_refs: Sequence[str] | None = None,
        recipe: Mapping[str, Any] | None = None,
        require_stable_reference: bool | None = None,
        administrative_policy: str | None = None,
        result_mode: str | None = None,
        repeat_policy: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> StructureSelectionResponse:
        """``POST /scientific/species-entries/{ref}/conformers/select``.

        The lowest validated conformer basin of one cohort, the basins that support a claim, or the protocols
        that cover every requested member. ``intent`` is ``validated_minimum`` (the server default), ``qualify_evidence`` (pass
        ``quantity=None`` and a ``validation_claim``) or ``protocol_coverage``. A basin needs curvature evidence on
        its own geometry, judged by magnitude against the stored tau (never by counting imaginary modes). Repeated
        determinations of one basin are alternates, not independent confirmation. Report ``outcome`` and ``basis``
        verbatim.
        """
        path = _structure_selection_path("species-entries", species_entry_ref, "conformers")
        body = _structure_selection_body(
            {
                "intent": intent, "quantity": quantity, "coverage_requirement": coverage_requirement,
                "validation_claim": validation_claim, "min_review_status": min_review_status,
                "geometry_ref": geometry_ref, "member_refs": member_refs,
                "recipe": recipe, "require_stable_reference": require_stable_reference,
                "administrative_policy": administrative_policy, "result_mode": result_mode,
                "repeat_policy": repeat_policy, "filters": filters, "eligibility": eligibility,
            }
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_species_conformer_selection_manifest(
        self,
        species_entry_ref: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
        **request: Any,
    ) -> JSONDict:
        """``POST /scientific/species-entries/{ref}/conformers/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_conformer_basins`.
        """
        path = _structure_selection_path("species-entries", species_entry_ref, "conformers") + "/manifest"
        return self.request_json(
            "POST", path, json=_structure_selection_body(request),
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def select_transition_state_evidence(
        self,
        transition_state_entry_ref: str,
        *,
        intent: str | None = None,
        quantity: Any = UNSET,
        coverage_requirement: str | None = None,
        validation_claim: str | None = None,
        min_review_status: str | None = None,
        geometry_ref: str | None = None,
        member_refs: Sequence[str] | None = None,
        recipe: Mapping[str, Any] | None = None,
        require_stable_reference: bool | None = None,
        require_connectivity: bool | None = None,
        administrative_policy: str | None = None,
        result_mode: str | None = None,
        repeat_policy: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> StructureSelectionResponse:
        """``POST /scientific/transition-state-entries/{ref}/evidence/select``.

        Which saddle determinations of one transition state *entry* support a claim (by default a conventional
        first-order saddle), or are lowest. ``intent`` is ``validated_saddle`` (the server default),
        ``qualify_evidence`` (``quantity=None`` plus a ``validation_claim``) or ``protocol_coverage``. A higher-order
        characterization never implies first-order TST suitability; reactive connectivity is an additional claim
        (``require_connectivity``). Report ``outcome`` and ``basis`` verbatim.
        """
        path = _structure_selection_path("transition-state-entries", transition_state_entry_ref, "evidence")
        body = _structure_selection_body(
            {
                "intent": intent, "quantity": quantity, "coverage_requirement": coverage_requirement,
                "validation_claim": validation_claim, "min_review_status": min_review_status,
                "geometry_ref": geometry_ref, "member_refs": member_refs,
                "recipe": recipe, "require_stable_reference": require_stable_reference,
                "require_connectivity": require_connectivity, "administrative_policy": administrative_policy,
                "result_mode": result_mode, "repeat_policy": repeat_policy,
                "filters": filters, "eligibility": eligibility,
            }
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_transition_state_evidence_selection_manifest(
        self,
        transition_state_entry_ref: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
        **request: Any,
    ) -> JSONDict:
        """``POST /scientific/transition-state-entries/{ref}/evidence/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_transition_state_evidence`.
        """
        path = _structure_selection_path("transition-state-entries", transition_state_entry_ref, "evidence") + "/manifest"
        return self.request_json(
            "POST", path, json=_structure_selection_body(request),
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def relative_conformer_energies(
        self,
        species_entry_ref: str,
        *,
        reference_conformer_ref: str,
        energy_kind: str,
        certificate: str,
        level_of_theory_ref: str | None = None,
        composite_scheme_ref: str | None = None,
        recipe: Mapping[str, Any] | None = None,
        member_refs: Sequence[str] | None = None,
        coverage_requirement: str | None = None,
        repeat_policy: str | None = None,
        min_review_status: str | None = None,
        require_stable_reference: bool | None = None,
        temperature_k: float | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> RelativeConformerEnergyResponse:
        """``POST /scientific/species-entries/{ref}/conformers/relative-energies``.

        How much higher or lower in energy each conformer group of one species entry is than the conformer you
        name, at one level. A read: nothing is stored. The reference conformer, ``energy_kind``, ``certificate`` and
        the level are the scientific choices and have no default. Pass exactly one of ``level_of_theory_ref`` (a
        ``lot_`` ref) and ``composite_scheme_ref`` (a ``csch_`` ref), or ``ValueError`` is raised before any request.
        Optional fields left unset are not sent, so the server's own defaults apply. Report ``outcome`` and ``basis``
        verbatim; members are ordered by ref and the order is not a ranking.
        """
        path = _relative_energy_path(species_entry_ref)
        body = self._relative_energy_single_body(locals())
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_relative_conformer_energy_manifest(
        self,
        species_entry_ref: str,
        *,
        reference_conformer_ref: str,
        energy_kind: str,
        certificate: str,
        level_of_theory_ref: str | None = None,
        composite_scheme_ref: str | None = None,
        recipe: Mapping[str, Any] | None = None,
        member_refs: Sequence[str] | None = None,
        coverage_requirement: str | None = None,
        repeat_policy: str | None = None,
        min_review_status: str | None = None,
        require_stable_reference: bool | None = None,
        temperature_k: float | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> RelativeConformerEnergyManifest:
        """``POST /scientific/species-entries/{ref}/conformers/relative-energies/manifest``.

        The replayable manifest for the same request as :meth:`relative_conformer_energies`, returned exactly as the
        server sent it (not normalised or reordered), so it can be stored and replayed. It is a new snapshot of the
        current data, not a retrieval of an earlier answer.
        """
        path = _relative_energy_path(species_entry_ref, "/manifest")
        body = self._relative_energy_single_body(locals())
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def compare_relative_conformer_energies(
        self,
        species_entry_ref: str,
        *,
        reference_conformer_ref: str,
        energy_kind: str,
        certificate: str,
        candidate: Mapping[str, Any],
        reference: Mapping[str, Any],
        pairing: str,
        member_refs: Sequence[str] | None = None,
        coverage_requirement: str | None = None,
        repeat_policy: str | None = None,
        min_review_status: str | None = None,
        require_stable_reference: bool | None = None,
        temperature_k: float | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> RelativeConformerEnergyCompareResponse:
        """``POST /scientific/species-entries/{ref}/conformers/relative-energies/compare``.

        A descriptive comparison of two stored protocols on one species entry, against one named reference
        conformer. ``candidate`` and ``reference`` are protocols in the server's shape,
        ``{"level": {"level_of_theory_ref": "lot_..."}}`` (or ``composite_scheme_ref``), optionally with a
        ``"recipe"``. ``pairing`` (``same_geometry`` or ``same_basin``) is required. Deviations are candidate minus
        reference. The result is descriptive only: it names no better protocol, and every deviation depends on the
        reference conformer you named. Report ``outcome`` and ``claims["statement"]`` verbatim.
        """
        path = _relative_energy_path(species_entry_ref, "/compare")
        body = self._relative_energy_compare_body(locals())
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_relative_conformer_energy_comparison_manifest(
        self,
        species_entry_ref: str,
        *,
        reference_conformer_ref: str,
        energy_kind: str,
        certificate: str,
        candidate: Mapping[str, Any],
        reference: Mapping[str, Any],
        pairing: str,
        member_refs: Sequence[str] | None = None,
        coverage_requirement: str | None = None,
        repeat_policy: str | None = None,
        min_review_status: str | None = None,
        require_stable_reference: bool | None = None,
        temperature_k: float | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> RelativeConformerEnergyCompareManifest:
        """``POST /scientific/species-entries/{ref}/conformers/relative-energies/compare/manifest``.

        The replayable manifest for the same request as :meth:`compare_relative_conformer_energies`, returned
        exactly as the server sent it.
        """
        path = _relative_energy_path(species_entry_ref, "/compare/manifest")
        body = self._relative_energy_compare_body(locals())
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    @staticmethod
    def _relative_energy_single_body(args: Mapping[str, Any]) -> dict[str, Any]:
        return _relative_energy_body(
            {
                "reference_conformer_ref": args["reference_conformer_ref"],
                "energy_kind": args["energy_kind"],
                "level": _relative_energy_level(args["level_of_theory_ref"], args["composite_scheme_ref"]),
                "certificate": args["certificate"],
            },
            {k: args[k] for k in _RELATIVE_ENERGY_OPTIONAL},
        )

    @staticmethod
    def _relative_energy_compare_body(args: Mapping[str, Any]) -> dict[str, Any]:
        return _relative_energy_body(
            {
                "reference_conformer_ref": args["reference_conformer_ref"],
                "energy_kind": args["energy_kind"],
                "certificate": args["certificate"],
                "candidate": _relative_energy_protocol(args["candidate"], "candidate"),
                "reference": _relative_energy_protocol(args["reference"], "reference"),
                "pairing": args["pairing"],
            },
            {k: args[k] for k in _RELATIVE_ENERGY_OPTIONAL if k != "recipe"},
        )

    def select_statmech_models(
        self, request: Mapping[str, Any], *, profile: str | None = None, include_reference: bool | None = None
    ) -> StatmechSelectionResponse:
        """``POST /scientific/statmech/select``.

        Which supplied statistical models of one species or transition-state entry support a stated use
        (``intent="qualify"``), and, with ``intent="protocol_coverage"``, the qualified whole models listed in display order.
        ``request`` is the full body (see :class:`~tckdb_client.StatmechSelectionRequest`); the client sends it as given.
        It may carry ``filters`` (``model_kind``, ``method``, ``basis``, ``software``, ``software_version``,
        ``workflow_tool``, ``workflow_tool_version``) and ``eligibility`` (``include_rejected``, ``include_deprecated``,
        ``include_confirmed_findings``); the answer lists every default, whether it was applied and by whose choice.
        Read-only; browse orders are unchanged and no computed thermodynamic value is returned.

        TCKDB ranks no model above another, so the answer is the qualified models, a sole eligible model or
        incomparable alternatives (listed in display order, none preferred), never an invented ranking. A valid negative outcome is a
        200; a population over the server's bounds is a coded 422 (``statmech_selection_bound_exceeded``), never an answer
        from a prefix, and this client never caps or pages it. Report ``outcome``, ``basis`` and ``notices`` verbatim, and read
        each candidate's ``advisory``: an imported source whose own stationary-point statement was not re-judged, or a
        literature citation with no DOI or ISBN, is disclosed there.
        """
        return self.request_json(
            "POST", _STATMECH_SELECTION_PATH, json=_statmech_selection_body(request),
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_statmech_selection_manifest(
        self, request: Mapping[str, Any], *, profile: str | None = None, include_reference: bool | None = None
    ) -> JSONDict:
        """``POST /scientific/statmech/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_statmech_models`. Public refs only. A new
        snapshot of the current data, not a saved decision. Its digests are checksums, not signatures.
        """
        return self.request_json(
            "POST", _STATMECH_SELECTION_PATH + "/manifest", json=_statmech_selection_body(request),
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def select_network_kinetics(
        self,
        network_ref: str,
        *,
        coefficient_basis: str,
        temperature_min_k: float,
        temperature_max_k: float,
        pressure_min_bar: float,
        pressure_max_bar: float,
        bath: Mapping[str, Any],
        partition: Mapping[str, Any],
        scope: str | None = None,
        channel_key: str | None = None,
        observable: str | None = None,
        outputs: list[Mapping[str, Any]] | None = None,
        degeneracy_applied: bool | None = None,
        boundaries: list[Mapping[str, Any]] | None = None,
        regime: Mapping[str, Any] | None = None,
        source_composition_hash: str | None = None,
        sink_composition_hash: str | None = None,
        policy: str | None = None,
        mode: str | None = None,
        min_review_status: str | None = None,
        phase: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkSelectionResponse:
        """``POST /scientific/networks/{ref}/kinetics/select``.

        Selection among one network's stored pressure-dependent solves, for one stated gas-phase
        rate-coefficient question: which solves are eligible and their display order. TCKDB ranks no method above
        another. Read-only; the ordinary network reads are unchanged.

        ``network_ref`` must be a public ``net_...`` ref; an integer id is refused here and by the server, and
        ``channel_key`` is a body field, never part of the path. The question is required and never defaulted:
        ``coefficient_basis`` (``kernel`` or ``composition_effective``), the temperature and pressure windows (bar),
        ``bath`` (``{"components": [{"species_ref": "spe_..."}]}``, with ``mole_fraction`` on each of two or more
        for a mixture) and ``partition`` (``{"retained": [<composition hash>, ...], "eliminated": [...],
        "lumps": [[...]]}``). A single-channel question (``scope`` omitted or ``single_channel``) names
        ``channel_key`` and ``observable``; ``projected_bundle`` and ``full_network`` list ``outputs``
        (``[{"channel_key": ..., "observable": ...}]``) instead. ``policy`` is an administrative order:
        ``default`` (the server default), ``most_reviewed`` or ``latest``; ``mode`` is ``all`` (default) or ``first``.
        ``phase`` exists only so a conflicting value is refused by the server.

        The result's ``outcome`` and ``basis`` are the server's explanation: report them verbatim. ``selection``
        names a determination, or a declared product set of one solve, only when the outcome supports one, and says
        so when the choice was administrative. A population over a server bound (including the number of required
        outputs) is a 422 (``network_selection_population_too_large``); this client never caps or pages it itself.
        """
        path = _network_selection_path(network_ref)
        body = _network_selection_body(
            coefficient_basis=coefficient_basis, temperature_min_k=temperature_min_k,
            temperature_max_k=temperature_max_k, pressure_min_bar=pressure_min_bar, pressure_max_bar=pressure_max_bar,
            bath=bath, partition=partition, scope=scope, channel_key=channel_key, observable=observable,
            outputs=outputs, degeneracy_applied=degeneracy_applied, boundaries=boundaries, regime=regime,
            source_composition_hash=source_composition_hash, sink_composition_hash=sink_composition_hash,
            policy=policy, mode=mode, min_review_status=min_review_status, phase=phase,
            filters=filters, eligibility=eligibility,
        )
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_network_kinetics_selection_manifest(
        self,
        network_ref: str,
        *,
        coefficient_basis: str,
        temperature_min_k: float,
        temperature_max_k: float,
        pressure_min_bar: float,
        pressure_max_bar: float,
        bath: Mapping[str, Any],
        partition: Mapping[str, Any],
        scope: str | None = None,
        channel_key: str | None = None,
        observable: str | None = None,
        outputs: list[Mapping[str, Any]] | None = None,
        degeneracy_applied: bool | None = None,
        boundaries: list[Mapping[str, Any]] | None = None,
        regime: Mapping[str, Any] | None = None,
        source_composition_hash: str | None = None,
        sink_composition_hash: str | None = None,
        policy: str | None = None,
        mode: str | None = None,
        min_review_status: str | None = None,
        phase: str | None = None,
        filters: Mapping[str, Any] | None = None,
        eligibility: Mapping[str, Any] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> JSONDict:
        """``POST /scientific/networks/{ref}/kinetics/select/manifest``.

        The replayable decision manifest for the same request as :meth:`select_network_kinetics`: public refs only,
        enough to recompute the decision, and check the recorded assessments, with no database. It is a new snapshot
        of the current data, not a retrieval of an earlier selection.
        """
        body = _network_selection_body(
            coefficient_basis=coefficient_basis, temperature_min_k=temperature_min_k,
            temperature_max_k=temperature_max_k, pressure_min_bar=pressure_min_bar, pressure_max_bar=pressure_max_bar,
            bath=bath, partition=partition, scope=scope, channel_key=channel_key, observable=observable,
            outputs=outputs, degeneracy_applied=degeneracy_applied, boundaries=boundaries, regime=regime,
            source_composition_hash=source_composition_hash, sink_composition_hash=sink_composition_hash,
            policy=policy, mode=mode, min_review_status=min_review_status, phase=phase,
            filters=filters, eligibility=eligibility,
        )
        return self.request_json(
            "POST", _network_selection_path(network_ref) + "/manifest", json=body,
            params={"profile": profile, "include_reference": include_reference}, authenticated=False,
        ).data

    def export_selected_network_kinetics(
        self,
        network_ref: str,
        *,
        manifest: Mapping[str, Any],
        node_ref: str,
        representation_refs: list[str],
        format: str | None = None,
        allow_administrative_choice: bool | None = None,
        energy_units: str | None = None,
        naming_policy: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkSelectedKineticsExport:
        """``POST /scientific/networks/{ref}/kinetics/export-selected``.

        Serialise one network selection you saved from :meth:`get_network_kinetics_selection_manifest`. The server
        replays the manifest, re-runs the selection against its own content under one snapshot and refuses a stale,
        forged or incomplete manifest, a node the decision does not allow, anything but exactly one eligible
        representation per member, and any form it cannot serialise (a structured 422; nothing is exported).

        ``network_ref`` must be a public ``net_...`` ref. ``format`` is ``native`` (the server default) or
        ``chemkin`` (forward-only, no thermodynamics). ``allow_administrative_choice`` is false on the server unless
        you pass true, and then permits only an unranked leading-front choice. Optional fields that are ``None`` are
        dropped, never sent as JSON null. A selection never holds a reference-tier record, so ``include_reference`` has
        no effect here; the result's ``reference_tier`` counts the solve's reference-tier records left out.
        """
        path = _network_export_path(network_ref)
        body: dict[str, Any] = {
            "manifest": dict(manifest),
            "node_ref": node_ref,
            "representation_refs": list(representation_refs),
        }
        for key, value in (
            ("format", format), ("allow_administrative_choice", allow_administrative_choice),
            ("energy_units", energy_units), ("naming_policy", naming_policy),
        ):
            if value is not None:
                body[key] = value
        return self.request_json(
            "POST", path, json=body, params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_species_observations(
        self,
        species_entry_id: int | str,
        *,
        property_kind: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> SpeciesObservationsResponse:
        """``GET /scientific/species-entries/{species_entry_id}/observations``.

        ``species_entry_id`` accepts the integer ``species_entry.id`` or a
        public ref of the form ``spe_...``. ``property_kind=`` filters to
        one molecular-property-kind token.

        Unlike :meth:`get_species_thermo`, a ``molecular_property_
        observation`` is not a candidate product with review-rank
        selection semantics -- it is a raw external measurement, so there
        is no ``collapse`` / ``selection_policy`` here, and ``sort=`` is
        rejected server-side (v0), so this method does not accept one.
        Identity is resolved by construction: every record returned here
        was found by its owning species entry, so there is no separate
        identity *status* field asking whether a row has one. Each record's
        ``identity_basis`` instead says *how* it got one: an importer's
        automatic single-InChIKey match (``"external_identifier_match"``)
        or a curator's later judgement call through the identity-attach
        service (``"curator_attached"``).
        """
        path = f"/scientific/species-entries/{species_entry_id}/observations"
        params = {
            "property_kind": property_kind,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET", path, params=params, authenticated=False
        ).data

    def search_thermo(
        self,
        *,
        smiles: str | None = None,
        inchi: str | None = None,
        inchi_key: str | None = None,
        formula: str | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        electronic_state_kind: str | None = None,
        species_entry_kind: str | None = None,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        coverage_temperature_min_k: float | None = None,
        coverage_temperature_max_k: float | None = None,
        model_kind: str | None = None,
        level_of_theory_id: int | None = None,
        level_of_theory_ref: str | None = None,
        software: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        scientific_origin: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: str = "POST",
    ) -> ThermoSearchResponse:
        """``GET|POST /scientific/thermo/search`` — chemistry-first thermo search.

        Returns thermo records along with the resolved species/species_entry
        identity context, so callers don't have to chain
        ``search_species`` → ``get_species_thermo`` themselves. Defaults to
        POST (mirrors ``search_reactions``); pass ``method_http='GET'`` for the
        query-string form. ``species_ref``, ``species_entry_ref``,
        and ``level_of_theory_ref`` may be supplied as filter handles.


        The provenance filters (``method``, ``basis``, ``software``, ``software_version``, ``workflow_tool``,
        ``workflow_tool_version``, ``method_family``, ``dft_rung_min``, ``dft_rung_max``) are matched through ONE source
        calculation.
        """
        body = {
            "smiles": smiles,
            "inchi": inchi,
            "inchi_key": inchi_key,
            "formula": formula,
            "charge": charge,
            "multiplicity": multiplicity,
            "electronic_state_kind": electronic_state_kind,
            "species_entry_kind": species_entry_kind,
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "coverage_temperature_min_k": coverage_temperature_min_k,
            "coverage_temperature_max_k": coverage_temperature_max_k,
            "model_kind": model_kind,
            "level_of_theory_id": level_of_theory_id,
            "level_of_theory_ref": level_of_theory_ref,
            "software": software,
            "method": method,
            "basis": basis,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "scientific_origin": scientific_origin,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        if method_http.upper() == "GET":
            return self.request_json(
                "GET",
                "/scientific/thermo/search",
                params={**body, "profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
                authenticated=False,
            ).data
        return self.request_json(
            "POST",
            "/scientific/thermo/search",
            json={k: v for k, v in body.items() if v is not None},
            params={"profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
            authenticated=False,
        ).data

    def search_kinetics(
        self,
        *,
        reactants: list[str] | None = None,
        products: list[str] | None = None,
        reactant_entry_refs: list[str] | None = None,
        product_entry_refs: list[str] | None = None,
        orientation: str | None = None,
        match: str | None = None,
        family: str | None = None,
        reaction_ref: str | None = None,
        reaction_entry_ref: str | None = None,
        coverage_temperature_min_k: float | None = None,
        coverage_temperature_max_k: float | None = None,
        pressure_bar: float | None = None,
        pressure: float | None = None,
        model_kind: str | None = None,
        level_of_theory_id: int | None = None,
        level_of_theory_ref: str | None = None,
        software: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        scientific_origin: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: str = "POST",
    ) -> KineticsSearchResponse:
        """``GET|POST /scientific/kinetics/search`` — chemistry-first kinetics search.

        Returns kinetics records along with the resolved reaction/reaction_entry
        identity context. Defaults to POST because reactant/product SMILES
        encode awkwardly in URL query strings; pass ``method_http='GET'`` for the
        repeated-query-param form. Non-TS-backed kinetics surface with null
        TS-chain provenance fields, exactly like the entry-id detail endpoint.
        ``pressure_bar`` is canonical; ``pressure`` is a deprecated alias.
        ``match`` means what it means on :meth:`search_reactions` — reaction
        identity here is resolved by that same service — and defaults
        server-side to ``"contains"``.

        The provenance filters (``method``, ``basis``, ``software``, ``software_version``, ``workflow_tool``,
        ``workflow_tool_version``, ``method_family``, ``dft_rung_min``, ``dft_rung_max``) are matched through ONE source
        calculation.
        """
        body = {
            "reactants": reactants,
            "products": products,
            "reactant_entry_refs": reactant_entry_refs,
            "product_entry_refs": product_entry_refs,
            "orientation": orientation,
            "match": match,
            "family": family,
            "reaction_ref": reaction_ref,
            "reaction_entry_ref": reaction_entry_ref,
            "coverage_temperature_min_k": coverage_temperature_min_k,
            "coverage_temperature_max_k": coverage_temperature_max_k,
            "pressure_bar": pressure_bar,
            "pressure": pressure,
            "model_kind": model_kind,
            "level_of_theory_id": level_of_theory_id,
            "level_of_theory_ref": level_of_theory_ref,
            "software": software,
            "method": method,
            "basis": basis,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "scientific_origin": scientific_origin,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        if method_http.upper() == "GET":
            return self.request_json(
                "GET",
                "/scientific/kinetics/search",
                params={**body, "profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
                authenticated=False,
            ).data
        return self.request_json(
            "POST",
            "/scientific/kinetics/search",
            json={k: v for k, v in body.items() if v is not None},
            params={"profile": profile, **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor)},
            authenticated=False,
        ).data

    def search_species_calculations(
        self,
        *,
        smiles: str | None = None,
        inchi: str | None = None,
        inchi_key: str | None = None,
        formula: str | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        electronic_state_kind: str | None = None,
        species_entry_kind: str | None = None,
        species_id: int | None = None,
        species_entry_id: int | None = None,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        calculation_type: str | None = None,
        level_of_theory_id: int | None = None,
        level_of_theory_ref: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        workflow_tool: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        scientific_origin: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        ranking: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: str = "POST",
    ) -> SpeciesCalculationsSearchResponse:
        """``GET|POST /scientific/species-calculations/search`` — chemistry-first
        species calculation/conformer search.

        Returns calculation-centered records that include resolved species
        identity, energy or frequency results (whichever the calculation
        type produces), level of theory, software, conformer context (when
        present), geometry IDs, validation, review state, and provenance.
        ``include=['freq_modes']`` adds the per-mode harmonic frequency
        array. ``ranking='lowest_energy'`` requires
        ``calculation_type='sp'`` or ``calculation_type='opt'``.

        Defaults to POST. Pass ``method_http='GET'`` to use the
        query-string form. (The kwarg is named ``method_http`` rather than
        ``method`` to avoid colliding with the LoT ``method`` filter.)
        """
        body = {
            "smiles": smiles,
            "inchi": inchi,
            "inchi_key": inchi_key,
            "formula": formula,
            "charge": charge,
            "multiplicity": multiplicity,
            "electronic_state_kind": electronic_state_kind,
            "species_entry_kind": species_entry_kind,
            "species_id": species_id,
            "species_entry_id": species_entry_id,
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "calculation_type": calculation_type,
            "level_of_theory_id": level_of_theory_id,
            "level_of_theory_ref": level_of_theory_ref,
            "method": method,
            "basis": basis,
            "software": software,
            "workflow_tool": workflow_tool,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "scientific_origin": scientific_origin,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "ranking": ranking,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        if method_http.upper() == "GET":
            return self.request_json(
                "GET",
                "/scientific/species-calculations/search",
                params={**body, "profile": profile, "include_reference": include_reference},
                authenticated=False,
            ).data
        return self.request_json(
            "POST",
            "/scientific/species-calculations/search",
            json={k: v for k, v in body.items() if v is not None},
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def _request_scientific_search(
        self,
        path: str,
        parameters: Mapping[str, Any],
        *,
        method_http: _ScientificSearchMethod,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> Any:
        """Dispatch one scientific search through its GET or POST form.

        ``profile`` rides the query string in **both** forms. The backend
        resolves it from a router-level dependency that only reads the
        query, so a profile smuggled into the JSON body would be silently
        ignored and the answer would come back under the wrong contract. The reference-tier switch and the
        paging of its list ride the query string the same way.
        """

        reference = _reference_query(include_reference, reference_offset, reference_limit, reference_cursor)
        if not isinstance(method_http, str):
            raise ValueError("method_http must be 'GET' or 'POST'.")
        normalized_method = method_http.upper()
        if normalized_method not in {"GET", "POST"}:
            raise ValueError("method_http must be 'GET' or 'POST'.")
        if normalized_method == "GET":
            return self.request_json(
                "GET",
                path,
                params={**parameters, "profile": profile, **reference},
                authenticated=False,
            ).data
        return self.request_json(
            "POST",
            path,
            json={
                key: value
                for key, value in parameters.items()
                if value is not None
            },
            params={"profile": profile, **reference},
            authenticated=False,
        ).data

    def search_networks(
        self,
        *,
        network_ref: str | None = None,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        reaction_ref: str | None = None,
        reaction_entry_ref: str | None = None,
        surface_key: str | None = None,
        well_species_entry_ref: str | None = None,
        has_species: bool | None = None,
        has_reactions: bool | None = None,
        has_states: bool | None = None,
        has_channels: bool | None = None,
        has_solves: bool | None = None,
        has_kinetics: bool | None = None,
        has_chebyshev: bool | None = None,
        has_plog: bool | None = None,
        has_point_kinetics: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        temperature_min: float | None = None,
        temperature_max: float | None = None,
        pressure_min: float | None = None,
        pressure_max: float | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> NetworkSearchResponse:
        """Search pressure-dependence networks by chemistry and provenance.

        ``surface_key`` is ``<formula>.q<charge>`` of the network's states (``H4N2.q0``); the server puts the
        elements in Hill order and refuses any other shape. ``well_species_entry_ref`` is the species entry of a
        well of the network;
        ``species_entry_ref`` matches it in any role, bath gas included.
        """

        body = {
            "network_ref": network_ref,
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "reaction_ref": reaction_ref,
            "reaction_entry_ref": reaction_entry_ref,
            "surface_key": surface_key,
            "well_species_entry_ref": well_species_entry_ref,
            "has_species": has_species,
            "has_reactions": has_reactions,
            "has_states": has_states,
            "has_channels": has_channels,
            "has_solves": has_solves,
            "has_kinetics": has_kinetics,
            "has_chebyshev": has_chebyshev,
            "has_plog": has_plog,
            "has_point_kinetics": has_point_kinetics,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "temperature_min": temperature_min,
            "temperature_max": temperature_max,
            "pressure_min": pressure_min,
            "pressure_max": pressure_max,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/networks/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def browse_networks(
        self,
        *,
        network_ref: str | None = None,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        reaction_ref: str | None = None,
        reaction_entry_ref: str | None = None,
        surface_key: str | None = None,
        well_species_entry_ref: str | None = None,
        has_species: bool | None = None,
        has_reactions: bool | None = None,
        has_states: bool | None = None,
        has_channels: bool | None = None,
        has_solves: bool | None = None,
        has_kinetics: bool | None = None,
        has_chebyshev: bool | None = None,
        has_plog: bool | None = None,
        has_point_kinetics: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        temperature_min: float | None = None,
        temperature_max: float | None = None,
        pressure_min: float | None = None,
        pressure_max: float | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkSearchResponse:
        """``GET /scientific/networks/browse`` -- list networks, no filter required.

        The sibling of :meth:`search_networks` for "what does this
        archive hold" rather than "find this network": no parameter here
        is required, unlike ``search_networks``, which 422s
        (``missing_filter``) on a request with no meaningful filter.
        Unlike the reaction/transition-state/species browse methods,
        every parameter :meth:`search_networks` accepts is accepted here
        too, ``network_ref`` included -- a network has no owner/parent
        ref to exclude, so narrowing an open listing down to one exact
        ref is a legitimate call here.

        Unlike levels of theory, a network is not usage-derived: an
        empty network with no attached species or reactions still
        appears in an unfiltered call.

        Returns the parsed ``ScientificNetworkSearchResponse`` JSON
        envelope -- field-for-field identical to
        :meth:`search_networks`'s response.
        """
        params = {
            "network_ref": network_ref,
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "reaction_ref": reaction_ref,
            "reaction_entry_ref": reaction_entry_ref,
            "surface_key": surface_key,
            "well_species_entry_ref": well_species_entry_ref,
            "has_species": has_species,
            "has_reactions": has_reactions,
            "has_states": has_states,
            "has_channels": has_channels,
            "has_solves": has_solves,
            "has_kinetics": has_kinetics,
            "has_chebyshev": has_chebyshev,
            "has_plog": has_plog,
            "has_point_kinetics": has_point_kinetics,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "temperature_min": temperature_min,
            "temperature_max": temperature_max,
            "pressure_min": pressure_min,
            "pressure_max": pressure_max,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET",
            "/scientific/networks/browse",
            params=params,
            authenticated=False,
        ).data

    def search_network_kinetics(
        self,
        *,
        network_kinetics_ref: str | None = None,
        network_ref: str | None = None,
        network_solve_ref: str | None = None,
        source_species_entry_refs: list[str] | None = None,
        sink_species_entry_refs: list[str] | None = None,
        source_smiles: list[str] | None = None,
        sink_smiles: list[str] | None = None,
        model_kind: str | None = None,
        temperature_min: float | None = None,
        temperature_max: float | None = None,
        pressure_min: float | None = None,
        pressure_max: float | None = None,
        has_chebyshev: bool | None = None,
        has_plog: bool | None = None,
        has_points: bool | None = None,
        has_source_calculations: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> NetworkKineticsSearchResponse:
        """Search PDep kinetics with stoichiometric source/sink filters."""

        body = {
            "network_kinetics_ref": network_kinetics_ref,
            "network_ref": network_ref,
            "network_solve_ref": network_solve_ref,
            "source_species_entry_refs": source_species_entry_refs,
            "sink_species_entry_refs": sink_species_entry_refs,
            "source_smiles": source_smiles,
            "sink_smiles": sink_smiles,
            "model_kind": model_kind,
            "temperature_min": temperature_min,
            "temperature_max": temperature_max,
            "pressure_min": pressure_min,
            "pressure_max": pressure_max,
            "has_chebyshev": has_chebyshev,
            "has_plog": has_plog,
            "has_points": has_points,
            "has_source_calculations": has_source_calculations,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/network-kinetics/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
            reference_offset=reference_offset,
            reference_limit=reference_limit,
            reference_cursor=reference_cursor,
        )

    def evaluate_network_kinetics(
        self,
        network_kinetics_ref_or_id: int | str,
        *,
        temperature_k: float | list[float] | None = None,
        pressure_bar: float | list[float] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkKineticsEvaluateResponse:
        """``GET /scientific/network-kinetics/{ref}/evaluate`` -- server-side k(T,P).

        Evaluates one stored Chebyshev or PLOG fit at the Cartesian
        product of ``temperature_k`` x ``pressure_bar``, so a caller
        asking for several temperatures at several pressures (a chart
        grid) gets it in one request. Both accept either a single value
        or a list; a list serializes as a repeated query parameter
        (``?temperature_k=300&temperature_k=500``), the same pattern
        :meth:`browse_reactions` uses for its ``reactant_smiles`` /
        ``product_smiles`` lists.

        This is deliberately the *only* way to get a rate coefficient
        out of a stored PDep fit through this client -- there is no
        Chebyshev/PLOG evaluator here to call instead. The backend owns
        the arithmetic (see ``app/chemistry/network_kinetics_eval.py``)
        precisely so this client, the CLI, and the web page all read
        the same evaluated number rather than each reimplementing the
        reduced-variable Chebyshev expansion or the log-linear PLOG
        interpolation and risking three different answers for the same
        stored fit.

        Each returned point carries ``in_range``: ``False`` marks an
        extrapolation (still computed, never silently presented as
        interpolated) when the requested (T, P) falls outside the
        fit's own stated validity range on either axis. The grid size
        is capped server-side; a request that asks for too many points
        is refused with a coded 422
        (``network_kinetics_evaluate_grid_too_large``) rather than
        silently truncated.

        ``temperature_k`` / ``pressure_bar`` default to ``None`` and are
        then omitted from the request, matching every other filter/
        parameter on this client -- "at least one is required" is a
        server-side rule (422 ``network_kinetics_evaluate_missing_
        temperature`` / ``..._missing_pressure``), not a client-side
        one, the same division of responsibility ``search_network_kinetics``
        and every other typed method already use. A caller who actually
        wants a result must supply both; this signature does not
        second-guess that with a default temperature or pressure of its
        own invention, which would silently answer a different
        question than the one asked.

        :param network_kinetics_ref_or_id: Integer id or ``nkin_…`` ref.
        :param temperature_k: One or more temperatures, K.
        :param pressure_bar: One or more pressures, bar.
        :param profile: Read profile this read is answered under
            (``curated`` applies the approved floor to the records a list,
            search, browse, select or export returns and shows linked evidence badged).
            Forwarded like every other typed scientific read method;
            omitted, the server default applies.
        :param include_reference: Read a reference-tier fit. A reference-tier
            record is refused (404 ``record_is_reference_tier``, raised as
            :class:`~tckdb_client.TCKDBReferenceTierError`); pass
            ``include_reference=True`` to have the evaluation served.
        """
        params = {
            "temperature_k": temperature_k,
            "pressure_bar": pressure_bar,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET",
            f"/scientific/network-kinetics/{network_kinetics_ref_or_id}/evaluate",
            params=params,
            authenticated=False,
        ).data

    def evaluate_network_kinetics_batch(
        self,
        network_ref_or_id: int | str,
        *,
        temperature_k: list[float],
        pressure_bar: list[float],
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkKineticsBatchEvaluateResponse:
        """``POST /scientific/networks/{ref}/kinetics/evaluate`` -- one
        request, every stored fit on the network.

        The network-scoped companion to :meth:`evaluate_network_kinetics`:
        that method evaluates one stored fit, so a chart covering a whole
        network would need one call per fit (42 on the live hydrazine
        network -- 21 channels, each carrying both a Chebyshev and a PLOG
        fit). This method evaluates every stored fit for the network at
        one shared ``temperature_k`` x ``pressure_bar`` grid, in one
        request -- the batch call a k(T,P) chart needs.

        Response is keyed by ``network_kinetics_ref``, **not** by
        channel: a channel routinely carries more than one fit (a
        Chebyshev and a PLOG fit on the same channel is the norm on a
        real network, not an edge case), and the two are never picked,
        preferred, averaged, or otherwise collapsed into one value --
        they can disagree materially. Every stored fit's evaluated
        points are served; each entry also carries its ``channel_key``,
        composition-hash pair, and ``network_solve_ref`` so a caller can
        group and label the results honestly without a second request.

        Unlike :meth:`evaluate_network_kinetics`, both ``temperature_k``
        and ``pressure_bar`` are required lists here, not optional
        scalars-or-lists -- the grid is shared across every fit the
        network has, so there is no single-point convenience form to
        collapse to. Both travel in the JSON body, not the query string
        (a chart-quality grid across a real network's fit count is
        larger than this client's other POST-search-form bodies).

        The grid size is capped server-side in two ways: a per-fit cap
        shared with :meth:`evaluate_network_kinetics`
        (``network_kinetics_evaluate_grid_too_large``) and an aggregate
        ``fit_count * grid_size`` cap unique to this endpoint
        (``network_kinetics_batch_evaluate_grid_too_large``) -- both
        refused with a coded 422 rather than silently truncated, since
        this endpoint evaluates every stored fit unconditionally and has
        no channel filter to shrink ``fit_count`` instead.

        :param network_ref_or_id: Integer id or ``net_…`` ref.
        :param temperature_k: One or more temperatures, K. Required.
        :param pressure_bar: One or more pressures, bar. Required.
        :param profile: Read profile this read is answered under
            (``curated`` applies the approved floor to the records a list,
            search, browse, select or export returns and shows linked evidence badged).
            Forwarded like every other typed scientific read method;
            omitted, the server default applies. Rides the query string,
            not the JSON body -- the backend resolves it from a
            router-level dependency that only reads the query.
        :param include_reference: The reference-tier switch. Rides the query
            string, like ``profile``.
        """
        return self.request_json(
            "POST",
            f"/scientific/networks/{network_ref_or_id}/kinetics/evaluate",
            json={"temperature_k": temperature_k, "pressure_bar": pressure_bar},
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def search_network_solves(
        self,
        *,
        network_solve_ref: str | None = None,
        network_ref: str | None = None,
        kind: str | None = None,
        solve_method: str | None = None,
        temperature_min: float | None = None,
        temperature_max: float | None = None,
        pressure_min: float | None = None,
        pressure_max: float | None = None,
        has_bath_gas: bool | None = None,
        has_energy_transfer: bool | None = None,
        has_source_calculations: bool | None = None,
        has_kinetics: bool | None = None,
        has_chebyshev: bool | None = None,
        has_plog: bool | None = None,
        has_point_kinetics: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> NetworkSolveSearchResponse:
        """Search pressure-dependence network solves and their evidence.

        ``kind`` filters by origin: ``"computed"`` for solves whose
        master-equation inputs this database holds, ``"reported"`` for k(T,P)
        transcribed from a publication. Every solve record carries the same
        token, so the distinction is also readable without filtering.

        ``solve_method`` filters by master-equation method and takes one of
        the tokens a solve record's ``me_method`` carries:
        ``"modified_strong_collision"``, ``"reservoir_state"``,
        ``"chemically_significant_eigenvalues"``,
        ``"simulation_least_squares"`` or ``"other"``. The server refuses
        any other text with a 422.
        """

        body = {
            "network_solve_ref": network_solve_ref,
            "network_ref": network_ref,
            "kind": kind,
            "solve_method": solve_method,
            "temperature_min": temperature_min,
            "temperature_max": temperature_max,
            "pressure_min": pressure_min,
            "pressure_max": pressure_max,
            "has_bath_gas": has_bath_gas,
            "has_energy_transfer": has_energy_transfer,
            "has_source_calculations": has_source_calculations,
            "has_kinetics": has_kinetics,
            "has_chebyshev": has_chebyshev,
            "has_plog": has_plog,
            "has_point_kinetics": has_point_kinetics,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/network-solves/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
            reference_offset=reference_offset,
            reference_limit=reference_limit,
            reference_cursor=reference_cursor,
        )

    def search_statmech(
        self,
        *,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        statmech_ref: str | None = None,
        conformer_group_ref: str | None = None,
        conformer_observation_ref: str | None = None,
        transition_state_entry_ref: str | None = None,
        declared_conformer_group_ref: str | None = None,
        model_kind: str | None = None,
        scientific_origin: str | None = None,
        has_source_calculations: bool | None = None,
        has_freq_calculation: bool | None = None,
        has_rotor_scans: bool | None = None,
        has_torsions: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> StatmechSearchResponse:
        """Search statmech records by species, model, evidence, or provenance.

        ``transition_state_entry_ref`` selects records owned by that transition-state entry.
        ``declared_conformer_group_ref`` selects only records whose own model declaration is
        that basin; ``conformer_group_ref`` keeps its meaning of the group's owning species
        entry (every record of that entry).
        """

        body = {
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "statmech_ref": statmech_ref,
            "conformer_group_ref": conformer_group_ref,
            "conformer_observation_ref": conformer_observation_ref,
            "transition_state_entry_ref": transition_state_entry_ref,
            "declared_conformer_group_ref": declared_conformer_group_ref,
            "model_kind": model_kind,
            "scientific_origin": scientific_origin,
            "has_source_calculations": has_source_calculations,
            "has_freq_calculation": has_freq_calculation,
            "has_rotor_scans": has_rotor_scans,
            "has_torsions": has_torsions,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/statmech/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
            reference_offset=reference_offset,
            reference_limit=reference_limit,
            reference_cursor=reference_cursor,
        )

    def search_transport(
        self,
        *,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        transport_ref: str | None = None,
        model_kind: str | None = None,
        has_source_calculations: bool | None = None,
        has_lj_parameters: bool | None = None,
        has_dipole_moment: bool | None = None,
        has_polarizability: bool | None = None,
        has_rotational_relaxation: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> TransportSearchResponse:
        """Search transport records by species, parameters, or provenance."""

        body = {
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "transport_ref": transport_ref,
            "model_kind": model_kind,
            "has_source_calculations": has_source_calculations,
            "has_lj_parameters": has_lj_parameters,
            "has_dipole_moment": has_dipole_moment,
            "has_polarizability": has_polarizability,
            "has_rotational_relaxation": has_rotational_relaxation,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/transport/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
            reference_offset=reference_offset,
            reference_limit=reference_limit,
            reference_cursor=reference_cursor,
        )

    def search_artifacts(
        self,
        *,
        artifact_kind: str | None = None,
        filename: str | None = None,
        filename_contains: str | None = None,
        sha256: str | None = None,
        has_sha256: bool | None = None,
        has_bytes: bool | None = None,
        bytes_min: int | None = None,
        bytes_max: int | None = None,
        calculation_ref: str | None = None,
        calculation_type: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        species_entry_ref: str | None = None,
        transition_state_entry_ref: str | None = None,
        conformer_observation_ref: str | None = None,
        created_after: str | None = None,
        created_before: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> ArtifactSearchResponse:
        """Search artifact metadata; raw artifact bodies are never returned."""

        body = {
            "artifact_kind": artifact_kind,
            "filename": filename,
            "filename_contains": filename_contains,
            "sha256": sha256,
            "has_sha256": has_sha256,
            "has_bytes": has_bytes,
            "bytes_min": bytes_min,
            "bytes_max": bytes_max,
            "calculation_ref": calculation_ref,
            "calculation_type": calculation_type,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "species_entry_ref": species_entry_ref,
            "transition_state_entry_ref": transition_state_entry_ref,
            "conformer_observation_ref": conformer_observation_ref,
            "created_after": created_after,
            "created_before": created_before,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/artifacts/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def search_species_structures(
        self,
        *,
        query_smiles: str | None = None,
        query_smarts: str | None = None,
        query_inchi: str | None = None,
        query_inchi_key: str | None = None,
        mode: str | None = None,
        similarity_threshold: float | None = None,
        isomeric: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> SpeciesStructureSearchResponse:
        """Structure search: exact, substructure, or similarity.

        Distinct from ``search_species``, which matches identity handles.
        This one runs an RDKit query against the stored molecules, so
        ``query_smarts='[CX4H3]'`` finds every methyl-bearing species
        rather than requiring the caller to already know what it wants.
        Defaults to POST because SMARTS is full of characters that
        round-trip badly through a query string.

        A species is a constitution, so ``C/C=C/C`` and ``CC=CC`` find the
        same species. ``isomeric=True`` (exact mode, ``query_smiles``) keeps
        only the entries whose stereo descriptor is the one the query's
        stereo marks name -- the E entries of 2-butene for ``C/C=C/C``.
        """

        body = {
            "query_smiles": query_smiles,
            "query_smarts": query_smarts,
            "query_inchi": query_inchi,
            "query_inchi_key": query_inchi_key,
            "mode": mode,
            "similarity_threshold": similarity_threshold,
            "isomeric": isomeric,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/species/structure-search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
            reference_offset=reference_offset,
            reference_limit=reference_limit,
            reference_cursor=reference_cursor,
        )

    def search_conformers(
        self,
        *,
        species_ref: str | None = None,
        species_entry_ref: str | None = None,
        conformer_group_ref: str | None = None,
        conformer_observation_ref: str | None = None,
        selection_kind: str | None = None,
        has_selection: bool | None = None,
        assignment_scheme_ref: str | None = None,
        wide_basin: bool | None = None,
        min_span_deg: float | None = None,
        has_observations: bool | None = None,
        has_calculations: bool | None = None,
        has_geometries: bool | None = None,
        has_opt: bool | None = None,
        has_freq: bool | None = None,
        has_sp: bool | None = None,
        has_geometry_validation: bool | None = None,
        has_scf_stability: bool | None = None,
        evidence_match: str | None = None,
        include_constrained: bool | None = None,
        scientific_origin: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> ConformerSearchResponse:
        """Search conformer groups by species, evidence, or selection state.

        ``evidence_match`` picks the quantifier the ``has_*`` filters use
        over a group's observations: ``"any_observation"`` (the server
        default, and the historical behaviour) matches a group where at
        least one observation carries the evidence; ``"all_observations"``
        matches only groups where every observation does, and with
        ``has_x=False`` matches groups whose coverage is incomplete. A
        group with no observations matches neither under
        ``"all_observations"``. Leave it ``None`` to keep the default.

        ``wide_basin=True`` lists the groups whose optimised members are linked end to end but are not all within
        tolerance of each other (reported for curation, never split); ``False`` lists those whose members all are. A
        group with no optimised member matches neither. ``min_span_deg`` keeps groups whose largest torsion
        difference between two optimised members is at least that many degrees. Neither orders the result.

        A group made only of constrained optimisations (such as the points along a reaction path) is not a conformer
        of the molecule: it is left out and counted in the response's ``constrained_groups_omitted``.
        ``include_constrained=True`` lists those groups too.
        """

        body = {
            "species_ref": species_ref,
            "species_entry_ref": species_entry_ref,
            "conformer_group_ref": conformer_group_ref,
            "conformer_observation_ref": conformer_observation_ref,
            "selection_kind": selection_kind,
            "has_selection": has_selection,
            "assignment_scheme_ref": assignment_scheme_ref,
            "wide_basin": wide_basin,
            "min_span_deg": min_span_deg,
            "has_observations": has_observations,
            "has_calculations": has_calculations,
            "has_geometries": has_geometries,
            "has_opt": has_opt,
            "has_freq": has_freq,
            "has_sp": has_sp,
            "has_geometry_validation": has_geometry_validation,
            "has_scf_stability": has_scf_stability,
            "evidence_match": evidence_match,
            "include_constrained": include_constrained,
            "scientific_origin": scientific_origin,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/conformers/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def search_transition_states(
        self,
        *,
        reaction_ref: str | None = None,
        reaction_entry_ref: str | None = None,
        transition_state_ref: str | None = None,
        transition_state_entry_ref: str | None = None,
        status: str | None = None,
        charge: int | None = None,
        multiplicity: int | None = None,
        has_calculations: bool | None = None,
        has_opt: bool | None = None,
        has_freq: bool | None = None,
        has_sp: bool | None = None,
        has_irc: bool | None = None,
        has_path_search: bool | None = None,
        has_geometry_validation: bool | None = None,
        has_scf_stability: bool | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        workflow_tool: str | None = None,
        workflow_tool_version: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> TransitionStateSearchResponse:
        """Search transition-state *entries* by reaction and evidence.

        Entry-grained rather than identity-grained: calculations, IRC
        confirmation, and validation all attach to an entry, so a search
        over identities could not answer "which TS actually has an IRC".
        """

        body = {
            "reaction_ref": reaction_ref,
            "reaction_entry_ref": reaction_entry_ref,
            "transition_state_ref": transition_state_ref,
            "transition_state_entry_ref": transition_state_entry_ref,
            "status": status,
            "charge": charge,
            "multiplicity": multiplicity,
            "has_calculations": has_calculations,
            "has_opt": has_opt,
            "has_freq": has_freq,
            "has_sp": has_sp,
            "has_irc": has_irc,
            "has_path_search": has_path_search,
            "has_geometry_validation": has_geometry_validation,
            "has_scf_stability": has_scf_stability,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "workflow_tool": workflow_tool,
            "workflow_tool_version": workflow_tool_version,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/transition-states/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def search_energy_correction_schemes(
        self,
        *,
        energy_correction_scheme_ref: str | None = None,
        name: str | None = None,
        version: str | None = None,
        scheme_kind: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        literature_ref: str | None = None,
        has_corrections: bool | None = None,
        used_by_thermo: bool | None = None,
        used_by_calculation: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> EnergyCorrectionSchemeSearchResponse:
        """Search the reference library of energy-correction schemes."""

        body = {
            "energy_correction_scheme_ref": energy_correction_scheme_ref,
            "name": name,
            "version": version,
            "scheme_kind": scheme_kind,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "literature_ref": literature_ref,
            "has_corrections": has_corrections,
            "used_by_thermo": used_by_thermo,
            "used_by_calculation": used_by_calculation,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/energy-correction-schemes/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def search_frequency_scale_factors(
        self,
        *,
        frequency_scale_factor_ref: str | None = None,
        value: float | None = None,
        value_min: float | None = None,
        value_max: float | None = None,
        scale_kind: str | None = None,
        model_kind: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        software: str | None = None,
        software_version: str | None = None,
        literature_ref: str | None = None,
        used_by_statmech: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> FrequencyScaleFactorSearchResponse:
        """Search the reference library of frequency scale factors."""

        body = {
            "frequency_scale_factor_ref": frequency_scale_factor_ref,
            "value": value,
            "value_min": value_min,
            "value_max": value_max,
            "scale_kind": scale_kind,
            "model_kind": model_kind,
            "method": method,
            "basis": basis,
            "software": software,
            "software_version": software_version,
            "literature_ref": literature_ref,
            "used_by_statmech": used_by_statmech,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/frequency-scale-factors/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def search_levels_of_theory(
        self,
        *,
        level_of_theory_ref: str | None = None,
        lot_hash: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        dispersion: str | None = None,
        solvent: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        spin_treatment: str | None = None,
        has_correction_schemes: bool | None = None,
        has_frequency_scale_factors: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        method_http: _ScientificSearchMethod = "POST",
    ) -> LevelOfTheorySearchResponse:
        """Search the reference library of levels of theory.

        Only levels of theory with at least one attributing calculation
        are returned -- a level of theory nothing has ever run does not
        appear here, same discipline as ``search_energy_correction_schemes``
        / ``search_frequency_scale_factors``.
        """

        body = {
            "level_of_theory_ref": level_of_theory_ref,
            "lot_hash": lot_hash,
            "method": method,
            "basis": basis,
            "dispersion": dispersion,
            "solvent": solvent,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "spin_treatment": spin_treatment,
            "has_correction_schemes": has_correction_schemes,
            "has_frequency_scale_factors": has_frequency_scale_factors,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
        }
        return self._request_scientific_search(
            "/scientific/level-of-theories/search",
            body,
            method_http=method_http,
            profile=profile,
            include_reference=include_reference,
        )

    def browse_levels_of_theory(
        self,
        *,
        level_of_theory_ref: str | None = None,
        lot_hash: str | None = None,
        method: str | None = None,
        basis: str | None = None,
        dispersion: str | None = None,
        solvent: str | None = None,
        method_family: str | list[str] | None = None,
        dft_rung_min: int | None = None,
        dft_rung_max: int | None = None,
        spin_treatment: str | None = None,
        has_correction_schemes: bool | None = None,
        has_frequency_scale_factors: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> LevelOfTheorySearchResponse:
        """``GET /scientific/level-of-theories/browse`` -- list levels of theory, no filter required.

        The sibling of :meth:`search_levels_of_theory` for "what does
        this archive hold" rather than "find this level of theory": no
        parameter here is required, unlike ``search_levels_of_theory``,
        which 422s (``missing_filter``) on a request with no meaningful
        filter. Unlike the reaction/transition-state/species browse
        methods, every parameter :meth:`search_levels_of_theory` accepts
        is accepted here too, ``level_of_theory_ref`` included -- a
        level of theory has no owner/parent ref to exclude, so narrowing
        an open listing down to one exact ref is a legitimate call here.

        Only levels of theory with at least one attributing calculation
        are returned, same usage-derived discipline as
        :meth:`search_levels_of_theory`.

        Returns the parsed ``ScientificLevelOfTheorySearchResponse`` JSON
        envelope -- field-for-field identical to
        :meth:`search_levels_of_theory`'s response.
        """
        params = {
            "level_of_theory_ref": level_of_theory_ref,
            "lot_hash": lot_hash,
            "method": method,
            "basis": basis,
            "dispersion": dispersion,
            "solvent": solvent,
            "method_family": method_family,
            "dft_rung_min": dft_rung_min,
            "dft_rung_max": dft_rung_max,
            "spin_treatment": spin_treatment,
            "has_correction_schemes": has_correction_schemes,
            "has_frequency_scale_factors": has_frequency_scale_factors,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET",
            "/scientific/level-of-theories/browse",
            params=params,
            authenticated=False,
        ).data

    # ------------------------------------------------------------------
    # Analytics reads (/api/v1/scientific/analytics/*)
    # ------------------------------------------------------------------
    #
    # Flat, numeric, one row per record — the surface for building a
    # dataset rather than answering a chemistry question. GET only: every
    # filter is a scalar and a cursor is a short token, so the POST twin
    # the chemistry-first searches carry would add surface without
    # answering a question.
    #
    # Each takes ``cursor`` and returns ``next_cursor``. Prefer the
    # ``iter_*`` companions, which follow the cursor: offset paging over a
    # live corpus can skip or duplicate rows without saying so.

    def search_kinetics_analytics(
        self,
        *,
        scientific_origin: str | None = None,
        direction: str | None = None,
        model_kind: str | None = None,
        tunneling_model: str | None = None,
        pressure_context: str | None = None,
        degeneracy_min: float | None = None,
        degeneracy_max: float | None = None,
        pressure_min_bar: float | None = None,
        pressure_max_bar: float | None = None,
        a_min: float | None = None,
        a_max: float | None = None,
        n_min: float | None = None,
        n_max: float | None = None,
        ea_min_kj_mol: float | None = None,
        ea_max_kj_mol: float | None = None,
        has_uncertainty: bool | None = None,
        ea_uncertainty_min_kj_mol: float | None = None,
        ea_uncertainty_max_kj_mol: float | None = None,
        temperature_min_k: float | None = None,
        temperature_max_k: float | None = None,
        has_literature: bool | None = None,
        workflow_tool: str | None = None,
        has_transition_state_provenance: bool | None = None,
        has_statmech_provenance: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> KineticsAnalyticsResponse:
        """``GET /scientific/analytics/kinetics`` — flat kinetics rows.

        ``temperature_min_k`` / ``temperature_max_k`` are *coverage*
        filters: they select records whose own stated range spans the
        window, and records with no stated range never match.
        """

        params = {
            "scientific_origin": scientific_origin,
            "direction": direction,
            "model_kind": model_kind,
            "tunneling_model": tunneling_model,
            "pressure_context": pressure_context,
            "degeneracy_min": degeneracy_min,
            "degeneracy_max": degeneracy_max,
            "pressure_min_bar": pressure_min_bar,
            "pressure_max_bar": pressure_max_bar,
            "a_min": a_min,
            "a_max": a_max,
            "n_min": n_min,
            "n_max": n_max,
            "ea_min_kj_mol": ea_min_kj_mol,
            "ea_max_kj_mol": ea_max_kj_mol,
            "has_uncertainty": has_uncertainty,
            "ea_uncertainty_min_kj_mol": ea_uncertainty_min_kj_mol,
            "ea_uncertainty_max_kj_mol": ea_uncertainty_max_kj_mol,
            "temperature_min_k": temperature_min_k,
            "temperature_max_k": temperature_max_k,
            "has_literature": has_literature,
            "workflow_tool": workflow_tool,
            "has_transition_state_provenance": has_transition_state_provenance,
            "has_statmech_provenance": has_statmech_provenance,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "limit": limit,
            "cursor": cursor,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/analytics/kinetics",
            params=params,
            authenticated=False,
        ).data

    def search_thermo_analytics(
        self,
        *,
        scientific_origin: str | None = None,
        phase: str | None = None,
        model_kind: str | None = None,
        reference_pressure_min_bar: float | None = None,
        reference_pressure_max_bar: float | None = None,
        h298_min_kj_mol: float | None = None,
        h298_max_kj_mol: float | None = None,
        s298_min_j_mol_k: float | None = None,
        s298_max_j_mol_k: float | None = None,
        enthalpy_formation_0k_min_kj_mol: float | None = None,
        enthalpy_formation_0k_max_kj_mol: float | None = None,
        has_uncertainty: bool | None = None,
        h298_uncertainty_min_kj_mol: float | None = None,
        h298_uncertainty_max_kj_mol: float | None = None,
        has_literature: bool | None = None,
        workflow_tool: str | None = None,
        has_statmech_provenance: bool | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> ThermoAnalyticsResponse:
        """``GET /scientific/analytics/thermo`` — flat thermo rows.

        An ``h298`` range matches only records that declare ``formation_298k``; a record with no
        declared reference is left out of a range-filtered result.
        """

        params = {
            "scientific_origin": scientific_origin,
            "phase": phase,
            "model_kind": model_kind,
            "reference_pressure_min_bar": reference_pressure_min_bar,
            "reference_pressure_max_bar": reference_pressure_max_bar,
            "h298_min_kj_mol": h298_min_kj_mol,
            "h298_max_kj_mol": h298_max_kj_mol,
            "s298_min_j_mol_k": s298_min_j_mol_k,
            "s298_max_j_mol_k": s298_max_j_mol_k,
            "enthalpy_formation_0k_min_kj_mol": enthalpy_formation_0k_min_kj_mol,
            "enthalpy_formation_0k_max_kj_mol": enthalpy_formation_0k_max_kj_mol,
            "has_uncertainty": has_uncertainty,
            "h298_uncertainty_min_kj_mol": h298_uncertainty_min_kj_mol,
            "h298_uncertainty_max_kj_mol": h298_uncertainty_max_kj_mol,
            "has_literature": has_literature,
            "workflow_tool": workflow_tool,
            "has_statmech_provenance": has_statmech_provenance,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "limit": limit,
            "cursor": cursor,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/analytics/thermo",
            params=params,
            authenticated=False,
        ).data

    def search_statmech_analytics(
        self,
        *,
        scientific_origin: str | None = None,
        external_symmetry: int | None = None,
        is_linear: bool | None = None,
        point_group: str | None = None,
        statmech_treatment: str | None = None,
        rigid_rotor_kind: str | None = None,
        optical_isomers: int | None = None,
        rotational_constant_a_min_cm1: float | None = None,
        rotational_constant_a_max_cm1: float | None = None,
        rotational_constant_b_min_cm1: float | None = None,
        rotational_constant_b_max_cm1: float | None = None,
        rotational_constant_c_min_cm1: float | None = None,
        rotational_constant_c_max_cm1: float | None = None,
        has_frequency_scale_factor: bool | None = None,
        has_torsions: bool | None = None,
        has_electronic_levels: bool | None = None,
        electronic_level_count_min: int | None = None,
        electronic_level_count_max: int | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> StatmechAnalyticsResponse:
        """``GET /scientific/analytics/statmech`` — flat statmech rows.

        ``external_symmetry`` and ``optical_isomers`` are exact matches:
        they are small integers where a range would mostly express a
        question nobody asks.
        """

        params = {
            "scientific_origin": scientific_origin,
            "external_symmetry": external_symmetry,
            "is_linear": is_linear,
            "point_group": point_group,
            "statmech_treatment": statmech_treatment,
            "rigid_rotor_kind": rigid_rotor_kind,
            "optical_isomers": optical_isomers,
            "rotational_constant_a_min_cm1": rotational_constant_a_min_cm1,
            "rotational_constant_a_max_cm1": rotational_constant_a_max_cm1,
            "rotational_constant_b_min_cm1": rotational_constant_b_min_cm1,
            "rotational_constant_b_max_cm1": rotational_constant_b_max_cm1,
            "rotational_constant_c_min_cm1": rotational_constant_c_min_cm1,
            "rotational_constant_c_max_cm1": rotational_constant_c_max_cm1,
            "has_frequency_scale_factor": has_frequency_scale_factor,
            "has_torsions": has_torsions,
            "has_electronic_levels": has_electronic_levels,
            "electronic_level_count_min": electronic_level_count_min,
            "electronic_level_count_max": electronic_level_count_max,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "limit": limit,
            "cursor": cursor,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            "/scientific/analytics/statmech",
            params=params,
            authenticated=False,
        ).data

    def search_calculation_analytics(
        self,
        *,
        calculation_type: str | None = None,
        electronic_energy_min_hartree: float | None = None,
        electronic_energy_max_hartree: float | None = None,
        zpe_min_hartree: float | None = None,
        zpe_max_hartree: float | None = None,
        n_imag: int | None = None,
        converged: bool | None = None,
        t1_min: float | None = None,
        t1_max: float | None = None,
        d1_min: float | None = None,
        d1_max: float | None = None,
        s_squared_min: float | None = None,
        s_squared_max: float | None = None,
        method: str | None = None,
        basis: str | None = None,
        lot_ref: str | None = None,
        software: str | None = None,
        min_review_status: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> CalculationAnalyticsResponse:
        """``GET /scientific/analytics/calculations`` — flat calculation rows.

        The diagnostics filters (``t1_max``, ``d1_max``, ``s_squared_max``)
        are the reason this endpoint exists: selecting a training set on
        multireference character or spin contamination is not expressible
        through the chemistry-first searches.
        """

        params = {
            "calculation_type": calculation_type,
            "electronic_energy_min_hartree": electronic_energy_min_hartree,
            "electronic_energy_max_hartree": electronic_energy_max_hartree,
            "zpe_min_hartree": zpe_min_hartree,
            "zpe_max_hartree": zpe_max_hartree,
            "n_imag": n_imag,
            "converged": converged,
            "t1_min": t1_min,
            "t1_max": t1_max,
            "d1_min": d1_min,
            "d1_max": d1_max,
            "s_squared_min": s_squared_min,
            "s_squared_max": s_squared_max,
            "method": method,
            "basis": basis,
            "lot_ref": lot_ref,
            "software": software,
            "min_review_status": min_review_status,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "limit": limit,
            "cursor": cursor,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET",
            "/scientific/analytics/calculations",
            params=params,
            authenticated=False,
        ).data

    def iter_species(self, *, reference: bool = False, **parameters: Any) -> Iterator[SpeciesRecord]:
        """Lazily yield every species record matching ``search_species``.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_species, parameters, reference)

    def iter_species_browse(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[SpeciesRecord]:
        """Lazily yield every species record matching ``browse_species``.

        Named ``iter_species_browse`` rather than ``iter_species`` --
        already taken by :meth:`search_species`'s iterator -- even
        though the two yield the identical ``SpeciesRecord`` shape.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.browse_species, parameters, reference)

    def iter_reactions(self, *, reference: bool = False, **parameters: Any) -> Iterator[ReactionRecord]:
        """Lazily yield every reaction record matching ``search_reactions``.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_reactions, parameters, reference)

    def iter_thermo(self, *, reference: bool = False, **parameters: Any) -> Iterator[ThermoRecord]:
        """Lazily yield every thermo record matching ``search_thermo``.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_thermo, parameters, reference)

    def iter_kinetics(self, *, reference: bool = False, **parameters: Any) -> Iterator[KineticsRecord]:
        """Lazily yield every kinetics record matching ``search_kinetics``.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_kinetics, parameters, reference)

    def iter_species_calculations(
        self, **parameters: Any
    ) -> Iterator[SpeciesCalculationRecord]:
        """Lazily yield matching species-calculation records."""

        return iter_keyset_records(self.search_species_calculations, _records_only(parameters))

    def iter_networks(self, **parameters: Any) -> Iterator[NetworkRecord]:
        """Lazily yield every network matching ``search_networks``."""

        return iter_keyset_records(self.search_networks, _records_only(parameters))

    def iter_network_solves(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[NetworkSolveRecord]:
        """Lazily yield network-solve records matching the supplied filters.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_network_solves, parameters, reference)

    def iter_network_kinetics(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[NetworkKineticsRecord]:
        """Lazily yield PDep kinetics records matching the supplied filters.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_network_kinetics, parameters, reference)

    def iter_statmech(self, *, reference: bool = False, **parameters: Any) -> Iterator[StatmechRecord]:
        """Lazily yield statmech records matching the supplied filters.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_statmech, parameters, reference)

    def iter_transport(self, *, reference: bool = False, **parameters: Any) -> Iterator[TransportRecord]:
        """Lazily yield transport records matching the supplied filters.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_transport, parameters, reference)

    def iter_artifacts(self, **parameters: Any) -> Iterator[ArtifactRecord]:
        """Lazily yield artifact metadata records matching the filters."""

        return iter_keyset_records(self.search_artifacts, _records_only(parameters))

    def iter_species_structures(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[SpeciesStructureRecord]:
        """Lazily yield every structure-search hit matching the filters.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_species_structures, parameters, reference)

    def iter_conformers(self, **parameters: Any) -> Iterator[ConformerRecord]:
        """Lazily yield conformer groups matching the supplied filters."""

        return iter_keyset_records(self.search_conformers, _records_only(parameters))

    def iter_transition_states(
        self, **parameters: Any
    ) -> Iterator[TransitionStateEntryRecord]:
        """Lazily yield transition-state entries matching the filters."""

        return iter_keyset_records(self.search_transition_states, _records_only(parameters))

    def iter_energy_correction_schemes(
        self, **parameters: Any
    ) -> Iterator[EnergyCorrectionSchemeRecord]:
        """Lazily yield energy-correction schemes matching the filters."""

        return iter_keyset_records(self.search_energy_correction_schemes, _records_only(parameters))

    def iter_frequency_scale_factors(
        self, **parameters: Any
    ) -> Iterator[FrequencyScaleFactorRecord]:
        """Lazily yield frequency scale factors matching the filters."""

        return iter_keyset_records(self.search_frequency_scale_factors, _records_only(parameters))

    def iter_levels_of_theory(
        self, **parameters: Any
    ) -> Iterator[LevelOfTheoryRecord]:
        """Lazily yield levels of theory matching the filters."""

        return iter_keyset_records(self.search_levels_of_theory, _records_only(parameters))

    def iter_literature_records(
        self, literature_ref_or_id: int | str, *, reference: bool = False, **parameters: Any
    ) -> Iterator[LiteratureLinkedRecord]:
        """Lazily yield every record linked to one literature reference.

        The reference is a path segment, not a filter, so it is bound here
        and stays fixed across pages.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        def fetch_page(**page_parameters: Any) -> Any:
            return self.get_literature_records(
                literature_ref_or_id, **page_parameters
            )

        return _iterate_records(fetch_page, parameters, reference)

    # Keyset iterators. These follow ``next_cursor`` rather than counting
    # offsets, so a dataset build over a corpus that is still being written
    # to neither skips nor duplicates rows.

    def iter_kinetics_analytics(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[KineticsAnalyticsRecord]:
        """Lazily yield kinetics analytics rows, traversing by cursor.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_kinetics_analytics, parameters, reference)

    def iter_thermo_analytics(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[ThermoAnalyticsRecord]:
        """Lazily yield thermo analytics rows, traversing by cursor.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_thermo_analytics, parameters, reference)

    def iter_statmech_analytics(
        self, *, reference: bool = False, **parameters: Any
    ) -> Iterator[StatmechAnalyticsRecord]:
        """Lazily yield statmech analytics rows, traversing by cursor.

        ``reference=True`` yields the reference-tier records (``reference_records`` or ``reference_entries``)
        instead of the records, following ``reference_pagination.next_cursor``; ``reference_offset`` starts it
        part-way and ``reference_limit`` sizes its pages.
        """

        return _iterate_records(self.search_statmech_analytics, parameters, reference)

    def iter_calculation_analytics(
        self, **parameters: Any
    ) -> Iterator[CalculationAnalyticsRecord]:
        """Lazily yield calculation analytics rows, traversing by cursor."""

        return iter_keyset_records(self.search_calculation_analytics, _records_only(parameters))

    def get_reaction_full(
        self,
        reaction_entry_id: int | str,
        *,
        include: list[str] | None = None,
        include_review: str | None = None,
        min_review_status: str | None = None,
        include_deprecated: bool | None = None,
        include_rejected: bool | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/reaction-entries/{reaction_entry_id}/full``.

        ``reaction_entry_id`` accepts the integer
        ``reaction_entry.id`` or a public ref of the form ``rxe_...``.
        Composite scientific read joining species, kinetics, transition
        states, calculations, and review summary into one document. Returns
        the parsed ``ScientificReactionFullResponse`` JSON envelope. The
        backend never fabricates TS links for non-TS-backed kinetics.
        """
        path = f"/scientific/reaction-entries/{reaction_entry_id}/full"
        params = {
            "include": include,
            "include_review": include_review,
            "min_review_status": min_review_status,
            "include_deprecated": include_deprecated,
            "include_rejected": include_rejected,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET", path, params=params, authenticated=False
        ).data

    def get_geometry(
        self,
        geometry_handle: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/geometries/{geometry_handle}``.

        Follow-up read that returns the full coordinate payload behind
        a geometry ref. ``geometry_handle`` accepts the integer
        ``geometry.id`` or a public ref of the form ``geom_…`` —
        wrong-prefix refs return 422, unknown refs return 404. The
        response surfaces ``symbols`` + ``coords`` (Ångström,
        Cartesian) plus a compact provenance summary listing every
        calculation that produced or consumed the geometry.

        ``geometry_id`` is hidden by default and restored
        only when ``include=internal_ids`` is supplied and the
        deployment allows it.
        """
        path = f"/scientific/geometries/{geometry_handle}"
        params = {"include": include, "profile": profile, "include_reference": include_reference}
        return self.request_json(
            "GET", path, params=params, authenticated=False
        ).data

    def get_network_solve(
        self,
        network_solve_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> NetworkSolveDetailResponse:
        """``GET /scientific/network-solves/{network_solve_ref_or_id}``.

        ``network_solve_ref_or_id`` accepts either an integer database id or
        a public ``nsolve_…`` ref. Optional repeated ``include`` tokens expose
        bounded detail sections such as bath gas, energy transfer, source
        calculations, kinetics, and review history.

        A reference-tier solve (one not backed by calculations with output
        files) is refused: the 404 ``record_is_reference_tier`` raises
        :class:`~tckdb_client.TCKDBReferenceTierError`. Pass
        ``include_reference=True`` to read it; it then comes under
        ``reference_record`` and ``record`` is ``None``.
        """

        path = f"/scientific/network-solves/{network_solve_ref_or_id}"
        return self.request_json(
            "GET", path, params={"include": include, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def _get_scientific_detail(
        self,
        path: str,
        *,
        include: list[str] | None,
        profile: str | None,
        include_reference: bool | None,
    ) -> Any:
        """Fetch one ``{request, review_summary, record}`` detail envelope."""

        return self.request_json(
            "GET",
            path,
            params={"include": include, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_conformer_group(
        self,
        conformer_group_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> ConformerGroupDetailResponse:
        """``GET /scientific/conformer-groups/{ref_or_id}``.

        ``include`` opens bounded sections — ``observations``,
        ``selections``, ``calculations``, ``geometries``,
        ``review_history`` — which are omitted by default because a group
        can carry hundreds of observations.
        """

        return self._get_scientific_detail(
            f"/scientific/conformer-groups/{conformer_group_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_conformer_observation(
        self,
        conformer_observation_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> ConformerObservationDetailResponse:
        """``GET /scientific/conformer-observations/{ref_or_id}``."""

        return self._get_scientific_detail(
            "/scientific/conformer-observations/"
            f"{conformer_observation_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_transition_state(
        self,
        transition_state_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> TransitionStateDetailResponse:
        """``GET /scientific/transition-states/{ref_or_id}`` — one TS identity."""

        return self._get_scientific_detail(
            f"/scientific/transition-states/{transition_state_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_transition_state_entry(
        self,
        transition_state_entry_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> TransitionStateEntryDetailResponse:
        """``GET /scientific/transition-state-entries/{ref_or_id}``."""

        return self._get_scientific_detail(
            "/scientific/transition-state-entries/"
            f"{transition_state_entry_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_energy_correction_scheme(
        self,
        energy_correction_scheme_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> EnergyCorrectionSchemeDetailResponse:
        """``GET /scientific/energy-correction-schemes/{ref_or_id}``."""

        return self._get_scientific_detail(
            "/scientific/energy-correction-schemes/"
            f"{energy_correction_scheme_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_frequency_scale_factor(
        self,
        frequency_scale_factor_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> FrequencyScaleFactorDetailResponse:
        """``GET /scientific/frequency-scale-factors/{ref_or_id}``."""

        return self._get_scientific_detail(
            "/scientific/frequency-scale-factors/"
            f"{frequency_scale_factor_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_level_of_theory(
        self,
        level_of_theory_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> LevelOfTheoryDetailResponse:
        """``GET /scientific/level-of-theories/{ref_or_id}``.

        The methods-surface reference page: identity (method, basis,
        dispersion, solvent, spin treatment), the correction schemes and
        frequency scale factor(s) actually deposited against it
        (``include=correction_schemes,frequency_scale_factors``), a
        bounded usage list (``include=used_by``), and which software (and
        workflow tool) ran calculations at this level of theory
        (``include=software``).
        """

        return self._get_scientific_detail(
            f"/scientific/level-of-theories/{level_of_theory_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_composite_scheme(
        self,
        composite_scheme_ref: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> CompositeSchemeDetailResponse:
        """``GET /scientific/composite-schemes/{ref}``.

        The recipe behind a composite level of theory (CBS-QB3, G4, ...):
        its identity, the levels the recipe runs internally, its terms and
        their inputs, and the levels of theory bound to it. A level's own
        ``composite_scheme`` summary (``level_of_theory.composite_scheme``,
        ``null`` for an ordinary level) carries the ref to pass here. A
        ``named_method`` scheme has no terms recorded. Refs only: no
        database id. An unknown ref is a 404.
        """

        return self._get_scientific_detail(
            f"/scientific/composite-schemes/{composite_scheme_ref}",
            include=None,
            profile=profile,
            include_reference=include_reference,
        )

    def browse_methods(
        self,
        *,
        kind: str | None = None,
        method_family: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> CatalogueBrowseResponse:
        """``GET /scientific/methods`` -- every method and dispersion correction in the catalogue, in key order, unpaged.

        ``kind`` is ``method`` or ``dispersion_correction``; ``method_family`` one of the method families. Each card
        carries its names, definition, references and usage. ``uncatalogued`` lists the method and dispersion keys
        that shown levels of theory use and no entry names, with their usage; the same filters apply. Nothing is ranked.
        """

        return self.request_json(
            "GET",
            "/scientific/methods",
            params={
                "kind": kind, "method_family": method_family,
                "profile": profile, "include_reference": include_reference,
            },
            authenticated=False,
        ).data

    def get_method(
        self,
        method_handle: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> MethodCatalogueDetailResponse:
        """``GET /scientific/methods/{handle}`` -- one catalogue method and the levels of theory that use it.

        The handle is an ``mcat_`` ref or any spelling that keys to the entry (``gfn2``, ``wB97X-D``). An unknown
        handle is a 404.
        """

        return self._get_scientific_detail(
            f"/scientific/methods/{quote(method_handle, safe='')}",
            include=None, profile=profile, include_reference=include_reference,
        )

    def list_selection_orderings(
        self,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> SelectionOrderingBrowseResponse:
        """``GET /scientific/selection-orderings`` -- every published ordering, newest version of each name first.

        Each card carries its ``ordering_ref``, name, version, rules (a closed vocabulary), digest and a sentence per
        rule; ``is_instance_default`` marks the one a selection applies when it names none. The list is the same under
        every read profile.
        """

        return self.request_json(
            "GET",
            "/scientific/selection-orderings",
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_selection_ordering(
        self,
        ordering_ref: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> SelectionOrderingDetailResponse:
        """``GET /scientific/selection-orderings/{ordering_ref}`` -- one published ordering by its ``ord_`` ref."""

        return self._get_scientific_detail(
            f"/scientific/selection-orderings/{quote(ordering_ref, safe='')}",
            include=None, profile=profile, include_reference=include_reference,
        )

    def browse_basis_sets(
        self,
        *,
        role: str | None = None,
        family: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> CatalogueBrowseResponse:
        """``GET /scientific/basis-sets`` -- every basis set in the catalogue, in key order, unpaged.

        ``role`` is ``orbital``, ``auxiliary_correlation``, ``auxiliary_coulomb`` or ``cabs``; ``family`` a family name
        as written (``Karlsruhe def2``). ``uncatalogued`` lists the basis-set keys that shown levels of theory use and
        no entry names, with their usage; it is empty under a role or family filter. Nothing is ranked.
        """

        return self.request_json(
            "GET",
            "/scientific/basis-sets",
            params={"role": role, "family": family, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_basis_set(
        self,
        basis_set_handle: str,
        *,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> BasisSetCatalogueDetailResponse:
        """``GET /scientific/basis-sets/{handle}`` -- one catalogue basis set and the levels of theory that use it.

        The handle is a ``bcat_`` ref or any spelling that keys to the entry (``def2tzvp``). A name that contains ``/``
        (``aug-cc-pVTZ/C``) cannot be one path segment; pass the ``catalogue_ref`` a card carries. An unknown handle is
        a 404.
        """

        return self._get_scientific_detail(
            f"/scientific/basis-sets/{quote(basis_set_handle, safe='')}",
            include=None, profile=profile, include_reference=include_reference,
        )

    def get_literature(
        self,
        literature_ref_or_id: int | str,
        *,
        include: list[str] | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> LiteratureDetailResponse:
        """``GET /scientific/literature/{ref_or_id}`` — one reference."""

        return self._get_scientific_detail(
            f"/scientific/literature/{literature_ref_or_id}",
            include=include,
            profile=profile,
            include_reference=include_reference,
        )

    def get_literature_records(
        self,
        literature_ref_or_id: int | str,
        *,
        record_type: str | None = None,
        include_rejected: bool | None = None,
        include_deprecated: bool | None = None,
        sort: str | None = None,
        include: list[str] | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
        reference_offset: int | None = None,
        reference_limit: int | None = None,
        reference_cursor: str | None = None,
    ) -> LiteratureRecordsResponse:
        """``GET /scientific/literature/{ref_or_id}/records``.

        Every scientific record that cites, or was derived from, this
        reference — the "what came out of this paper" read.
        """

        params = {
            "record_type": record_type,
            "include_rejected": include_rejected,
            "include_deprecated": include_deprecated,
            "sort": sort,
            "include": include,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            **_reference_query(include_reference, reference_offset, reference_limit, reference_cursor),
        }
        return self.request_json(
            "GET",
            f"/scientific/literature/{literature_ref_or_id}/records",
            params=params,
            authenticated=False,
        ).data

    def _get_calculation_points(
        self,
        calculation_ref_or_id: int | str,
        suffix: str,
        *,
        include_geometries: bool | None,
        include: list[str] | None,
        sort: str | None,
        offset: int | None,
        cursor: str | None,
        limit: int | None,
        profile: str | None,
        include_reference: bool | None,
    ) -> Any:
        """Fetch one point series hanging off a calculation."""

        params = {
            "include_geometries": include_geometries,
            "include": include,
            "sort": sort,
            "offset": offset,
            "cursor": cursor,
            "limit": limit,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self.request_json(
            "GET",
            f"/scientific/calculations/{calculation_ref_or_id}/{suffix}",
            params=params,
            authenticated=False,
        ).data

    def get_calculation_irc(
        self,
        calculation_ref_or_id: int | str,
        *,
        include_geometries: bool | None = None,
        include: list[str] | None = None,
        sort: str | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/calculations/{ref_or_id}/irc`` — the IRC path.

        ``include_geometries=True`` attaches coordinates to every point,
        which is what makes the response large; it is off by default.
        """

        return self._get_calculation_points(
            calculation_ref_or_id,
            "irc",
            include_geometries=include_geometries,
            include=include,
            sort=sort,
            offset=offset,
            cursor=cursor,
            limit=limit,
            profile=profile,
            include_reference=include_reference,
        )

    def get_calculation_scan(
        self,
        calculation_ref_or_id: int | str,
        *,
        include_geometries: bool | None = None,
        include: list[str] | None = None,
        sort: str | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/calculations/{ref_or_id}/scan`` — scan points."""

        return self._get_calculation_points(
            calculation_ref_or_id,
            "scan",
            include_geometries=include_geometries,
            include=include,
            sort=sort,
            offset=offset,
            cursor=cursor,
            limit=limit,
            profile=profile,
            include_reference=include_reference,
        )

    def get_calculation_path_search(
        self,
        calculation_ref_or_id: int | str,
        *,
        include_geometries: bool | None = None,
        include: list[str] | None = None,
        sort: str | None = None,
        offset: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/calculations/{ref_or_id}/path-search``."""

        return self._get_calculation_points(
            calculation_ref_or_id,
            "path-search",
            include_geometries=include_geometries,
            include=include,
            sort=sort,
            offset=offset,
            cursor=cursor,
            limit=limit,
            profile=profile,
            include_reference=include_reference,
        )

    def download_artifact(
        self, sha256: str, *, profile: str | None = None, include_reference: bool | None = None
    ) -> bytes:
        """``GET /scientific/artifacts/{sha256}/download`` — the raw file.

        Returns the body as served. A Gaussian output log has its timing
        values replaced by a fixed placeholder, so its digest differs from
        the one asked for; :meth:`download_artifact_with_digests` returns the
        digests the server states. Every other file is returned untouched and
        hashes to the digest asked for.
        """

        return self.download_artifact_with_digests(sha256, profile=profile, include_reference=include_reference).content

    def download_artifact_with_digests(
        self, sha256: str, *, profile: str | None = None, include_reference: bool | None = None
    ) -> DownloadedArtifact:
        """``GET /scientific/artifacts/{sha256}/download`` with the stated digests.

        ``served_sha256`` is what ``content`` should hash to; it equals
        ``original_sha256`` unless ``masking`` is set.
        """

        digest = sha256.strip() if isinstance(sha256, str) else ""
        if not digest:
            raise ValueError("sha256 must be a non-empty content digest.")
        content, headers = self._request_raw_response(
            "GET",
            f"/scientific/artifacts/{digest}/download",
            params={"profile": profile, "include_reference": include_reference},
        )
        masking = headers.get("X-TCKDB-Masking")
        return DownloadedArtifact(
            content=content,
            original_sha256=headers.get("X-TCKDB-Artifact-SHA256"),
            served_sha256=headers.get("X-TCKDB-Served-SHA256"),
            masking=None if masking in (None, "none") else masking,
        )

    # ------------------------------------------------------------------
    # Vocabularies
    # ------------------------------------------------------------------
    #
    # What this deployment actually holds, not what the schema permits.
    # A caller filtering on ``method='wb97xd'`` wants to know whether any
    # record uses that spelling before it gets an empty result set.

    def get_meta_methods(self, *, profile: str | None = None, include_reference: bool | None = None) -> Any:
        """``GET /scientific/meta/methods`` — methods present in the corpus."""

        return self.request_json(
            "GET",
            "/scientific/meta/methods",
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_basis_sets(self, *, profile: str | None = None, include_reference: bool | None = None) -> Any:
        """``GET /scientific/meta/basis-sets``."""

        return self.request_json(
            "GET",
            "/scientific/meta/basis-sets",
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_software(
        self,
        *,
        record_kind: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/meta/software`` — software used by ≥1 calculation.

        ``record_kind`` (``"species"`` or ``"transition_state"``) narrows
        to software used on calculations owned by that kind of record;
        omitted, it is any kind.
        """

        return self.request_json(
            "GET",
            "/scientific/meta/software",
            params={"record_kind": record_kind, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_workflow_tools(
        self,
        *,
        record_kind: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Any:
        """``GET /scientific/meta/workflow-tools`` — tools used by ≥1 calculation.

        Mirrors :meth:`get_meta_software`: ``record_kind`` optionally
        narrows by owner kind.
        """

        return self.request_json(
            "GET",
            "/scientific/meta/workflow-tools",
            params={"record_kind": record_kind, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_software_versions(
        self, software: str, *, profile: str | None = None, include_reference: bool | None = None
    ) -> Any:
        """``GET /scientific/meta/software-versions`` — one software's releases.

        ``software`` is required by the endpoint (422
        ``missing_version_parent`` without it): it backs a dependent
        dropdown, and an unscoped call would merge every package's
        version strings into one list with no way to say which package a
        given version belongs to.
        """

        return self.request_json(
            "GET",
            "/scientific/meta/software-versions",
            params={"software": software, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_workflow_tool_versions(
        self, workflow_tool: str, *, profile: str | None = None, include_reference: bool | None = None
    ) -> Any:
        """``GET /scientific/meta/workflow-tool-versions`` — one tool's releases.

        Mirrors :meth:`get_meta_software_versions`: ``workflow_tool`` is
        required for the same reason.
        """

        return self.request_json(
            "GET",
            "/scientific/meta/workflow-tool-versions",
            params={"workflow_tool": workflow_tool, "profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    def get_meta_reaction_families(self, *, profile: str | None = None, include_reference: bool | None = None) -> Any:
        """``GET /scientific/meta/reaction-families``."""

        return self.request_json(
            "GET",
            "/scientific/meta/reaction-families",
            params={"profile": profile, "include_reference": include_reference},
            authenticated=False,
        ).data

    # ------------------------------------------------------------------
    # Bulk exports
    # ------------------------------------------------------------------

    def _export_ndjson(
        self, path: str, params: Mapping[str, Any]
    ) -> Iterator[JSONDict]:
        """Issue an NDJSON export and parse it one object per line."""

        payload = self._request_raw(
            "GET",
            path,
            params=params,
            accept="application/x-ndjson",
            refuse_html=True,
        )
        return _iter_ndjson(payload.decode("utf-8"))

    def export_ndjson(
        self,
        *,
        reaction_ref: list[str] | str | None = None,
        species_ref: list[str] | str | None = None,
        reaction_family: str | None = None,
        all: bool | None = None,
        min_review_status: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Iterator[JSONDict]:
        """``GET /scientific/export/ndjson`` — one JSON object per line.

        Streams the composed scientific document for each seed record: every qualifying thermo, transport and
        kinetics record of each species and reaction, in display order. Nothing is picked (there is no
        ``selection_policy``; the server refuses it). Returns an iterator so a large export does not have to be
        held in memory all at once.
        """

        params = {
            "reaction_ref": reaction_ref,
            "species_ref": species_ref,
            "reaction_family": reaction_family,
            "all": all,
            "min_review_status": min_review_status,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self._export_ndjson("/scientific/export/ndjson", params)

    def export_ml_species(
        self,
        *,
        species_ref: list[str] | str | None = None,
        all: bool | None = None,
        min_review_status: str | None = None,
        lot_ref: str | None = None,
        element: list[str] | str | None = None,
        include_hessian: bool | None = None,
        limit: int | None = None,
        offset: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Iterator[JSONDict]:
        """``GET /scientific/export/ml/species.ndjson`` — ML-shaped species rows.

        ``include_hessian`` is off by default: a Hessian is O(3N x 3N)
        floats per record and most consumers do not want it.
        """

        params = {
            "species_ref": species_ref,
            "all": all,
            "min_review_status": min_review_status,
            "lot_ref": lot_ref,
            "element": element,
            "include_hessian": include_hessian,
            "limit": limit,
            "offset": offset,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self._export_ndjson(
            "/scientific/export/ml/species.ndjson", params
        )

    def export_ml_reactions(
        self,
        *,
        reaction_ref: list[str] | str | None = None,
        reaction_family: str | None = None,
        all: bool | None = None,
        min_review_status: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> Iterator[JSONDict]:
        """``GET /scientific/export/ml/reactions.ndjson``."""

        params = {
            "reaction_ref": reaction_ref,
            "reaction_family": reaction_family,
            "all": all,
            "min_review_status": min_review_status,
            "limit": limit,
            "offset": offset,
            "profile": profile,
            "include_reference": include_reference,
        }
        return self._export_ndjson(
            "/scientific/export/ml/reactions.ndjson", params
        )

    def export_chemkin(
        self,
        seed: Mapping[str, Any],
        *,
        min_review_status: str | None = None,
        thermo_refs: Sequence[str] | None = None,
        transport_refs: Sequence[str] | None = None,
        kinetics_refs: Sequence[str] | None = None,
        ordering: str | None = None,
        energy_units: str | None = None,
        include_transport: bool | None = None,
        naming_policy: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> bytes:
        """``POST /scientific/export/chemkin`` — a Chemkin mechanism archive.

        ``seed`` selects what goes in the mechanism (explicit refs, a
        family, or everything); the remaining arguments control how it is
        rendered. Returns the archive bytes.

        Chemkin holds exactly one thermo, transport and kinetics record per species or reaction, and the server never
        picks one. Where a species or reaction has several candidates, name the record in ``thermo_refs`` /
        ``transport_refs`` / ``kinetics_refs`` (typically taken from the ``select_*`` methods); otherwise the server
        refuses with 422 ``export_selection_ambiguous``, naming every ambiguous subject and its candidate refs.

        ``ordering`` is the ``ord_...`` ref of a stored ordering (see :meth:`list_selection_orderings`). It applies to
        thermo only: a species with several thermo candidates and none named in ``thermo_refs`` takes the one that
        ordering ranks first, and a tie in the first tier is still refused with 422 ``export_selection_ambiguous``,
        whose entry then carries ``tied_refs`` and ``ordering``. Omitted, it is not sent and the server picks nothing.
        An unknown ref is 404 ``handle_not_found``, another kind of ref 422 ``handle_type_mismatch`` and a string
        that is not a ref 422 ``invalid_handle``.
        """

        return self._export_mechanism(
            "/scientific/export/chemkin",
            seed,
            min_review_status=min_review_status,
            thermo_refs=thermo_refs,
            transport_refs=transport_refs,
            kinetics_refs=kinetics_refs,
            ordering=ordering,
            energy_units=energy_units,
            include_transport=include_transport,
            naming_policy=naming_policy,
            profile=profile,
            include_reference=include_reference,
        )

    def export_cantera(
        self,
        seed: Mapping[str, Any],
        *,
        min_review_status: str | None = None,
        thermo_refs: Sequence[str] | None = None,
        transport_refs: Sequence[str] | None = None,
        kinetics_refs: Sequence[str] | None = None,
        ordering: str | None = None,
        energy_units: str | None = None,
        include_transport: bool | None = None,
        naming_policy: str | None = None,
        profile: str | None = None,
        include_reference: bool | None = None,
    ) -> bytes:
        """``POST /scientific/export/cantera`` — a Cantera YAML mechanism archive.

        Takes what :meth:`export_chemkin` takes and returns the bytes of a zip holding ``mechanism.yaml`` (a Cantera
        input file) and ``manifest.json``. ``energy_units`` is the activation-energy unit of the file's ``units``
        block. The server never picks a record: name one in ``thermo_refs`` / ``transport_refs`` / ``kinetics_refs``
        where a species or reaction has several, or the request is refused with 422 ``export_selection_ambiguous``.
        ``ordering`` names a stored ordering for thermo, as for :meth:`export_chemkin`.

        ``manifest.json`` lists every gap: a species or reaction the file does not hold, and why.
        """

        return self._export_mechanism(
            "/scientific/export/cantera",
            seed,
            min_review_status=min_review_status,
            thermo_refs=thermo_refs,
            transport_refs=transport_refs,
            kinetics_refs=kinetics_refs,
            ordering=ordering,
            energy_units=energy_units,
            include_transport=include_transport,
            naming_policy=naming_policy,
            profile=profile,
            include_reference=include_reference,
        )

    def _export_mechanism(
        self,
        path: str,
        seed: Mapping[str, Any],
        *,
        min_review_status: str | None,
        thermo_refs: Sequence[str] | None,
        transport_refs: Sequence[str] | None,
        kinetics_refs: Sequence[str] | None,
        ordering: str | None,
        energy_units: str | None,
        include_transport: bool | None,
        naming_policy: str | None,
        profile: str | None,
        include_reference: bool | None,
    ) -> bytes:
        """Post the request body the mechanism exports share and return the archive bytes."""

        if not isinstance(seed, Mapping):
            raise TypeError(
                "seed must be a mapping describing what to export, e.g. "
                "{'reaction_refs': [...]} or {'all_reactions': True}."
            )
        body = {
            "seed": dict(seed),
            "min_review_status": min_review_status,
            "thermo_refs": list(thermo_refs) if thermo_refs is not None else None,
            "transport_refs": list(transport_refs) if transport_refs is not None else None,
            "kinetics_refs": list(kinetics_refs) if kinetics_refs is not None else None,
            "ordering": ordering,
            "energy_units": energy_units,
            "include_transport": include_transport,
            "naming_policy": naming_policy,
        }
        return self._request_raw(
            "POST",
            path,
            json={k: v for k, v in body.items() if v is not None},
            params={"profile": profile, "include_reference": include_reference},
            refuse_html=True,
        )


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _carries_idempotency_key(headers: Mapping[str, str]) -> bool:
    """``True`` when the outgoing headers carry a usable idempotency key.

    A blank key is no key: the server cannot collapse a replay onto it, so
    treating it as present would enable exactly the unsafe retry the policy
    exists to prevent.
    """

    target = IDEMPOTENCY_HEADER.lower()
    for name, value in headers.items():
        if name.lower() == target:
            return isinstance(value, str) and bool(value.strip())
    return False


def _error_body_code(response: httpx.Response) -> str | None:
    """The ``code`` field of an error body, or ``None`` if there is not one.

    Read at the retry decision point rather than from the raised
    exception, because that is where the choice is made and the raise is
    two layers later. Nothing streams here — ``httpx.Client.request`` has
    already read the body — so the ``code`` really is in scope, and the
    only cost is a ``json.loads`` on a response about to be replayed
    anyway.

    Every failure returns ``None``: a body that is not JSON (an artifact
    download's error page, a proxy's HTML 502), a JSON array or scalar, a
    missing or non-string ``code``. ``None`` means "no opinion", which
    :meth:`~tckdb_client.retry.RetryPolicy.code_is_retryable` answers by
    letting the status decide — so an unreadable body can never be the
    reason a transient failure stopped being retried.

    Deliberately not shared with ``_build_http_error``'s legacy-detail
    sniffing. That reconstructs a code the server *should* have sent so an
    old deployment still raises the right exception type; this reads only a
    code the server actually did send, because inferring one and then
    refusing to retry on the inference would abandon a request on a guess.
    """

    try:
        parsed = response.json()
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    code = parsed.get("code")
    return code if isinstance(code, str) else None


#: The API root every ``base_url`` should end in. Used only to word the
#: hint in :func:`_unexpected_response_error`; the client never appends it.
_API_ROOT_SUFFIX = "/api/v1"


def _is_html(response: httpx.Response) -> bool:
    content_type = response.headers.get("content-type", "")
    if content_type.split(";", 1)[0].strip().lower() in {"text/html", "application/xhtml+xml"}:
        return True
    head = response.content[:512].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html"))


def _unexpected_response_error(
    response: httpx.Response, base_url: str
) -> TCKDBUnexpectedResponseError:
    """Build the error for a 2xx body that is not what the endpoint returns.

    Names the URL that was requested and, when the body is an HTML page and
    ``base_url`` does not already end in ``/api/v1``, the likely cause: a
    base URL pointing at the site root, where the web app answers every
    path with its own page. The client does not append ``/api/v1`` itself --
    its documented contract is that ``base_url`` *is* the API root -- so the
    message says what to pass instead.
    """

    url = str(response.request.url)
    method = response.request.method
    content_type = response.headers.get("content-type") or None
    shown_type = content_type or "no content-type"
    if _is_html(response):
        what = f"an HTML page ({shown_type}), not JSON"
        if not base_url.endswith(_API_ROOT_SUFFIX):
            hint = (
                " The base URL must point at the API root, not the web "
                f"site: e.g. {base_url}{_API_ROOT_SUFFIX} "
                f"(base URL used: {base_url})."
            )
        else:
            hint = (
                " The base URL already ends in /api/v1, so something in "
                "front of the API (a proxy or the web app) answered "
                f"instead (base URL used: {base_url})."
            )
    else:
        what = f"a body that is not JSON ({shown_type})"
        hint = (
            " Check that the base URL points at a TCKDB API root, e.g. "
            f"https://host/api/v1 (base URL used: {base_url})."
        )
    message = (
        f"{method} {url} returned HTTP {response.status_code} with {what}."
        + hint
    )
    return TCKDBUnexpectedResponseError(
        message,
        url=url,
        content_type=content_type,
        status_code=response.status_code,
        response_text=response.text or None,
        headers=response.headers,
    )


def _iter_ndjson(payload: str) -> Iterator[JSONDict]:
    """Parse one JSON object per line, ignoring blank separator lines."""

    for line in payload.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        yield _json.loads(stripped)


def _records_only(parameters: Mapping[str, Any]) -> dict[str, Any]:
    """An iterator's filters, refusing the reference-tier switch: an iterator yields records, not the reference list."""
    for name in ("include_reference", "reference"):
        if name in parameters:
            raise TypeError(
                f"{name} is not an argument of this iterator. It yields records; where the route lists reference "
                "records, pass reference=True to iterate those instead."
            )
    return dict(parameters)


def _iterate_records(fetch_page: Any, parameters: Mapping[str, Any], reference: bool) -> Iterator[Any]:
    """Walk the records of a search, or with ``reference`` the reference-tier records it lists apart."""
    filters = _records_only(parameters)
    if reference:
        return iter_reference_records(fetch_page, filters)
    return iter_keyset_records(fetch_page, filters)


def _reference_tier_hint(path: str | None) -> str:
    """What to do about a refused reference-tier read: where the record comes depends on the kind of route."""
    if path is None:
        return "Repeat the read with include_reference=True."
    if "/scientific/" in path and not path.rstrip("/").endswith("/evaluate"):
        return "Repeat the read with include_reference=True to get it under reference_record."
    return (
        "Repeat the read with include_reference=True; the record is then served in the normal body and the "
        "X-TCKDB-Record-Tier response header says it is reference tier."
    )


def _reference_query(
    include_reference: bool | None,
    reference_offset: int | None,
    reference_limit: int | None,
    reference_cursor: str | None,
) -> dict[str, Any]:
    """The query keys of the reference-tier switch and the paging of the list it lifts."""
    return {
        "include_reference": include_reference,
        "reference_offset": reference_offset,
        "reference_limit": reference_limit,
        "reference_cursor": reference_cursor,
    }


def _clean_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """Drop ``None`` entries and serialize ``bool`` as lowercase string.

    Lists are passed through (``httpx`` repeats them as separate query
    parameters). Empty lists are dropped — supplying ``include=[]`` is
    semantically equivalent to omitting the parameter.
    """
    out: dict[str, Any] = {}
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "true" if value else "false"
            continue
        if isinstance(value, list) and not value:
            continue
        out[key] = value
    return out


__all__ = [
    "TCKDBClient",
    "TCKDBResponse",
    "UPLOAD_ENDPOINTS",
    "API_KEY_HEADER",
    "IDEMPOTENCY_HEADER",
    "IDEMPOTENCY_REPLAYED_HEADER",
    "CLIENT_NAME",
    "CLIENT_NAME_HEADER",
    "CLIENT_VERSION_HEADER",
]

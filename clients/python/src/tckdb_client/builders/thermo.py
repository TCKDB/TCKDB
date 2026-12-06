"""Thermo builder for the computed-reaction upload path.

Targets ``BundleThermoIn`` in ``app/schemas/workflows/computed_reaction_upload.py``.
That wire shape supports three representations — scalar (h298 / s298 at
optional temperature bounds), NASA polynomial coefficients, and
tabulated points — surfaced here as three factories:

- :meth:`Thermo.scalar`
- :meth:`Thermo.nasa`
- :meth:`Thermo.points`

``source_calculations`` is accepted on every factory for forward
compatibility with future thermo endpoints that carry calc provenance
(see ``ThermoInBundle`` in
``app/schemas/workflows/computed_species_upload.py``). The
computed-reaction ``BundleThermoIn`` does **not** have a
``source_calculations`` field today, so
:class:`tckdb_client.builders.uploads.ComputedReactionUpload` rejects
non-empty values rather than silently dropping them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math

from pydantic import ValidationError
from tckdb_schemas.enthalpy_reference import (
    enthalpy_reference_error,
    enthalpy_reference_not_stated,
)
from tckdb_schemas.thermo import ThermoNASACreate, ThermoPointCreate, ThermoStateFields
from tckdb_schemas.thermo_declarations import (
    ThermoProtocolDeclaration,
    thermo_declaration_error,
)
from typing import TYPE_CHECKING, Any, Callable

from tckdb_client.builders.validation import (
    TCKDBBuilderValidationError,
    ensure_optional_non_empty_str,
)

if TYPE_CHECKING:  # pragma: no cover — type-only import
    from tckdb_client.builders.calculation import Calculation

__all__ = ["Thermo"]


# Backend ``ThermoCalculationRole`` enum. The builder accepts the
# same string tokens the server already accepts — there are no
# user-facing aliases to normalise for thermo (unlike kinetics' A
# units), so the alias map is identity-only and exists for symmetry
# with ``kinetics._resolve_source_role``.
_THERMO_ROLE_ALIASES: dict[str, str] = {
    "opt": "opt",
    "freq": "freq",
    "sp": "sp",
    "composite": "composite",
    "imported": "imported",
}

# NASA polynomials always carry seven coefficients per temperature range
# (``a1..a7`` low, ``b1..b7`` high) — see ``ThermoNASABase`` in
# ``app/schemas/entities/thermo.py``.
_NASA_COEFF_COUNT = 7


def _resolve_thermo_role(role: str) -> str:
    if not isinstance(role, str) or not role.strip():
        raise TCKDBBuilderValidationError(
            "Thermo source_calculations keys must be non-empty strings."
        )
    resolved = _THERMO_ROLE_ALIASES.get(role.strip())
    if resolved is None:
        raise TCKDBBuilderValidationError(
            f"unknown thermo source-calculation role {role!r}; "
            f"supported: {sorted(_THERMO_ROLE_ALIASES)}."
        )
    return resolved


def _normalise_thermo_source_calculations(value: Any) -> list[tuple[str, Any]]:
    """Coerce the user's ``source_calculations`` value into ``[(role, calc), …]``.

    Mirrors :func:`tckdb_client.builders.kinetics._normalise_source_calculations`
    — accepts ``dict[str, Calculation]``, ``dict[str, list[Calculation]]``,
    or ``list[(role, Calculation)]``. Kept as a separate helper so the
    thermo role vocabulary (which differs from kinetics') stays
    co-located with this module.
    """
    if not value:
        return []

    from tckdb_client.builders.calculation import Calculation as _Calculation
    from tckdb_client.builders.sources import SourceCalculations as _SourceCalculations

    if isinstance(value, _SourceCalculations):
        value = value.as_list()
        if not value:
            return []

    pairs: list[tuple[str, Any]] = []

    if isinstance(value, dict):
        for role, item in value.items():
            wire_role = _resolve_thermo_role(role)
            if isinstance(item, _Calculation):
                pairs.append((wire_role, item))
                continue
            if isinstance(item, (list, tuple)):
                for sub in item:
                    if not isinstance(sub, _Calculation):
                        raise TCKDBBuilderValidationError(
                            f"Thermo.source_calculations[{role!r}] list "
                            "entries must be Calculation builders, got "
                            f"{type(sub).__name__}."
                        )
                    pairs.append((wire_role, sub))
                continue
            raise TCKDBBuilderValidationError(
                f"Thermo.source_calculations[{role!r}] must be a "
                "Calculation builder or a list of them, got "
                f"{type(item).__name__}."
            )
        return pairs

    if isinstance(value, (list, tuple)):
        for i, entry in enumerate(value):
            if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                raise TCKDBBuilderValidationError(
                    "Thermo.source_calculations list entries must be "
                    f"(role, Calculation) 2-tuples; entry {i} is "
                    f"{type(entry).__name__}."
                )
            role, calc = entry
            wire_role = _resolve_thermo_role(role)
            if not isinstance(calc, _Calculation):
                raise TCKDBBuilderValidationError(
                    f"Thermo.source_calculations[{i}] expected a "
                    f"Calculation, got {type(calc).__name__}."
                )
            pairs.append((wire_role, calc))
        return pairs

    raise TCKDBBuilderValidationError(
        "Thermo.source_calculations must be a dict, list of "
        f"(role, Calculation) tuples, or None; got {type(value).__name__}."
    )


def _check_optional_temperature(name: str, value: float | None) -> float | None:
    """Validate an optional temperature scalar (``None`` or ``> 0``)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TCKDBBuilderValidationError(
            f"Thermo.{name} must be numeric, got {type(value).__name__}."
        )
    if value <= 0:
        raise TCKDBBuilderValidationError(
            f"Thermo.{name} must be > 0, got {value!r}."
        )
    return float(value)


def _check_optional_scalar(name: str, value: float | None) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TCKDBBuilderValidationError(
            f"Thermo.{name} must be numeric, got {type(value).__name__}."
        )
    return float(value)


def _normalise_protocol(value: Any) -> dict[str, Any] | None:
    """Coerce ``protocol`` to the plain dict the wire carries.

    Accepts a ``ThermoProtocolDeclaration`` or a dict. Supporting calculations
    are not given here: a builder cannot know the local keys the assembler
    mints, so name the calculations with ``protocol_calculations`` instead.
    Absent stays absent and ``departures: []`` (an explicit "no departures")
    stays ``[]``.
    """
    if value is None:
        return None
    try:
        model = (
            value
            if isinstance(value, ThermoProtocolDeclaration)
            else ThermoProtocolDeclaration.model_validate(value)
        )
    except ValidationError as exc:
        # A coded refusal (an unsupported version) keeps its code in the message,
        # as every other builder refusal of a coded rule does.
        coded = exc.errors()[0].get("ctx", {}).get("error")
        if coded is not None and hasattr(coded, "code"):
            raise TCKDBBuilderValidationError(f"{coded.code}: {coded.detail}") from exc
        raise TCKDBBuilderValidationError(f"Thermo.protocol: {exc}") from exc
    raw = model.model_dump(mode="json", exclude_none=True)
    if raw.pop("supporting_calculations", None):
        raise TCKDBBuilderValidationError(
            "Thermo.protocol must not carry supporting_calculations; pass the "
            "Calculation builders as protocol_calculations so the assembler can "
            "name them by bundle key."
        )
    return raw


class _Omitted(Enum):
    value = "omitted"


class _Unset(Enum):
    """Sentinel: the caller did not pass ``enthalpy_reference_kind``."""

    value = "unset"


_UNSET = _Unset.value

#: The declaration the factories fill in when the argument is omitted and the
#: record carries enthalpy content: formation enthalpy at 298.15 K, plus the
#: species' own increment from 298.15 K at other temperatures.
DEFAULT_ENTHALPY_REFERENCE_KIND = "formation_298k"


def _resolve_enthalpy_reference_kind(
    kind: "str | None | _Unset",
    *,
    h298_kj_mol: float | None,
    nasa_block: dict[str, Any] | None,
    point_table: list[dict[str, Any]],
) -> str | None:
    """Default an omitted ``enthalpy_reference_kind`` when there is enthalpy content.

    Only an omitted argument (:data:`_UNSET`) triggers the default; an explicit
    value, including ``None``, is returned unchanged. "Has enthalpy content" is
    decided by the shared rule in ``tckdb_schemas.enthalpy_reference``: the
    record is one the server warns about as ``thermo_enthalpy_reference_not_stated``
    when it carries no declaration.
    """
    if kind is not _UNSET:
        return kind  # type: ignore[return-value]
    if enthalpy_reference_not_stated({
        "enthalpy_reference_kind": None,
        "h298_kj_mol": h298_kj_mol,
        "nasa": nasa_block,
        "points": point_table,
    }):
        return DEFAULT_ENTHALPY_REFERENCE_KIND
    return None


@dataclass(eq=False)
class Thermo:
    """One thermo block attached to a species.

    Construct via :meth:`scalar`, :meth:`nasa`, or :meth:`points`. The
    bare constructor is reserved for internal use and tests. Multiple
    representations may coexist on a single ``Thermo`` (a NASA fit can
    carry h298 / s298 from the same data, for instance) — the backend's
    ``BundleThermoIn`` simply emits whichever fields are present.

    **Thermodynamic target.** ``thermodynamic_target`` is a required keyword on
    the constructor and every factory, so a caller states it on purpose:
    ``"equilibrium_ensemble"`` when the values describe the species' thermally
    equilibrated conformer ensemble, ``"single_conformer"`` when they describe
    the species' own conformer in this upload, or ``None`` when the source does
    not say. It is never defaulted. ``None`` leaves the target out of the
    payload; the server accepts the record with the warning
    ``thermo_target_not_stated`` and it cannot be approved until a target is
    stated.

    **Enthalpy declaration default.** The factories take
    ``enthalpy_reference_kind`` with an omitted-argument sentinel. When it is
    omitted and the record carries enthalpy content (an H298 scalar, a NASA
    fit, or points with H or G -- judged by the shared rule in
    ``tckdb_schemas.enthalpy_reference``), it is set to ``"formation_298k"``:
    formation enthalpy at 298.15 K plus the species' own increment from
    298.15 K (negative below it). The built payload carries the field. An
    explicit value wins, and an explicit ``None`` stays ``None``: the
    server accepts the record with the warning
    ``thermo_enthalpy_reference_not_stated`` and it cannot be approved until
    the reference is stated.
    With no enthalpy content nothing is set.

    ``source_calculations`` is held on the builder for forward
    compatibility; the computed-reaction endpoint does not consume
    it today (see module docstring).
    """

    enthalpy_reference_kind: str | None = None
    phase: str | None | _Omitted = _Omitted.value
    reference_pressure_bar: float | None | _Omitted = _Omitted.value
    enthalpy_formation_0k_kj_mol: float | None = None
    enthalpy_formation_0k_uncertainty_kj_mol: float | None = None
    h298_uncertainty_kj_mol: float | None = None
    s298_uncertainty_j_mol_k: float | None = None
    h298_kj_mol: float | None = None
    s298_j_mol_k: float | None = None
    tmin_k: float | None = None
    tmax_k: float | None = None
    # Internal field names intentionally differ from the wire-side
    # ``nasa`` / ``points`` because the public class also exposes
    # factories named :meth:`nasa` and :meth:`points`. A dataclass
    # field with the same name as a classmethod gets silently shadowed
    # by the descriptor — leaving instances reading ``self.points`` as
    # a bound method. The wire emission in :meth:`to_payload` still
    # writes the backend's ``nasa`` / ``points`` keys.
    nasa_block: dict[str, Any] | None = None
    point_table: list[dict[str, Any]] = field(default_factory=list)
    note: str | None = None
    label: str | None = None
    source_calculations: list[tuple[str, Any]] = field(default_factory=list)
    # What the values are claimed to describe: ``"equilibrium_ensemble"`` or
    # ``"single_conformer"`` (the species' own conformer in this upload).
    # An attributed claim, never inferred, never defaulted; ``None`` states none.
    thermodynamic_target: str | None = field(kw_only=True)
    # How the values were produced: a ``ThermoProtocolDeclaration`` (or the
    # equivalent dict) without supporting calculations, plus the
    # ``Calculation`` builders those calculations are named by.
    protocol: Any = None
    protocol_calculations: list[Any] = field(default_factory=list)

    # Tag for diagnostics / error messages; not emitted on the wire.
    _kind: str = field(default="generic", init=False, repr=False)

    @property
    def kind(self) -> str:
        """Return the thermo representation kind.

        One of ``"scalar"`` / ``"nasa"`` / ``"points"`` for instances
        built through the matching factory; ``"generic"`` for the bare
        constructor. The viewer surfaces consume this for previews
        (see :class:`UploadSummary`); the wire shape is unaffected.
        """
        return self._kind

    def __post_init__(self) -> None:
        error = enthalpy_reference_error({
            "enthalpy_reference_kind": self.enthalpy_reference_kind,
            "h298_kj_mol": self.h298_kj_mol,
            "nasa": self.nasa_block,
            "points": self.point_table,
        })
        if error is not None:
            raise TCKDBBuilderValidationError(f"{error[0]}: {error[1]}")
        if self.thermodynamic_target is not None and not isinstance(self.thermodynamic_target, str):
            raise TCKDBBuilderValidationError(
                "Thermo.thermodynamic_target must be 'equilibrium_ensemble' or "
                "'single_conformer'."
            )
        self.protocol = _normalise_protocol(self.protocol)
        if self.protocol_calculations and self.protocol is None:
            raise TCKDBBuilderValidationError(
                "Thermo.protocol_calculations needs a protocol to be part of."
            )
        target_for_check: dict[str, Any] | None = None
        if self.thermodynamic_target is not None:
            target_for_check = {"kind": self.thermodynamic_target}
            if self.thermodynamic_target == "single_conformer":
                # The conformer a single_conformer target names is the species'
                # own, which the assembler resolves to its bundle key; a
                # placeholder stands in so the shared rule judges the rest.
                target_for_check["conformer_key"] = "<assembler>"
        declaration_error = thermo_declaration_error(
            {"thermodynamic_target": target_for_check, "protocol": self.protocol}
        )
        if declaration_error is not None:
            raise TCKDBBuilderValidationError(f"{declaration_error[0]}: {declaration_error[1]}")
        try:
            state = {name: getattr(self, name) for name in (
                "phase", "reference_pressure_bar", "enthalpy_formation_0k_kj_mol",
                "enthalpy_formation_0k_uncertainty_kj_mol") if getattr(self, name) is not _Omitted.value}
            state["thermodynamic_target"] = target_for_check
            ThermoStateFields.model_validate(state)
            if self.nasa_block is not None:
                ThermoNASACreate.model_validate(self.nasa_block)
            for point in self.point_table:
                ThermoPointCreate.model_validate(point)
        except ValidationError as exc:
            raise TCKDBBuilderValidationError(str(exc)) from exc
        for name in ("h298_kj_mol", "s298_j_mol_k", "tmin_k", "tmax_k",
                     "h298_uncertainty_kj_mol", "s298_uncertainty_j_mol_k"):
            value = _check_optional_scalar(name, getattr(self, name))
            if value is not None and (not math.isfinite(value) or ("uncertainty" in name and value < 0)):
                raise TCKDBBuilderValidationError(f"Thermo.{name} must be finite and uncertainty nonnegative.")
        # The factories do the upfront validation; this default path
        # still sanitises optional scalars so the bare constructor is
        # not a backdoor.
        self.h298_kj_mol = _check_optional_scalar("h298_kj_mol", self.h298_kj_mol)
        self.s298_j_mol_k = _check_optional_scalar(
            "s298_j_mol_k", self.s298_j_mol_k
        )
        self.tmin_k = _check_optional_temperature("tmin_k", self.tmin_k)
        self.tmax_k = _check_optional_temperature("tmax_k", self.tmax_k)
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise TCKDBBuilderValidationError(
                f"Thermo: tmin_k ({self.tmin_k}) must be <= "
                f"tmax_k ({self.tmax_k})."
            )
        self.note = ensure_optional_non_empty_str(self.note, field="note") \
            if self.note is not None else None
        # Allow empty strings for ``note`` to round-trip cleanly, but
        # whitespace-only is treated as no note.
        if self.label is not None:
            self.label = ensure_optional_non_empty_str(self.label, field="label")

    # ----- factories ------------------------------------------------

    @classmethod
    def scalar(
        cls,
        *,
        enthalpy_reference_kind: str | None | _Unset = _UNSET,
        phase: str | None | _Omitted = _Omitted.value,
        reference_pressure_bar: float | None | _Omitted = _Omitted.value,
        enthalpy_formation_0k_kj_mol: float | None = None,
        enthalpy_formation_0k_uncertainty_kj_mol: float | None = None,
        h298_uncertainty_kj_mol: float | None = None,
        s298_uncertainty_j_mol_k: float | None = None,
        h298_kj_mol: float | None = None,
        s298_j_mol_k: float | None = None,
        tmin_k: float | None = None,
        tmax_k: float | None = None,
        source_calculations: (
            "dict[str, Calculation]"
            " | dict[str, list[Calculation]]"
            " | list[tuple[str, Calculation]]"
            " | None"
        ) = None,
        label: str | None = None,
        note: str | None = None,
        thermodynamic_target: str | None,
        protocol: "ThermoProtocolDeclaration | dict[str, Any] | None" = None,
        protocol_calculations: "list[Calculation] | None" = None,
    ) -> "Thermo":
        """Scalar h298 / s298 thermo, with optional temperature bounds.

        At least one of ``h298_kj_mol`` / ``s298_j_mol_k`` must be
        supplied — empty scalar blocks would be rejected by the
        server's validators downstream (and are meaningless anyway).
        """
        if h298_kj_mol is None and s298_j_mol_k is None and enthalpy_formation_0k_kj_mol is None:
            raise TCKDBBuilderValidationError(
                "Thermo.scalar requires at least one of h298_kj_mol or "
                "s298_j_mol_k or enthalpy_formation_0k_kj_mol."
            )
        enthalpy_reference_kind = _resolve_enthalpy_reference_kind(
            enthalpy_reference_kind, h298_kj_mol=h298_kj_mol, nasa_block=None, point_table=[]
        )
        out = cls(
            phase=phase,
            reference_pressure_bar=reference_pressure_bar,
            enthalpy_reference_kind=enthalpy_reference_kind,
            enthalpy_formation_0k_kj_mol=enthalpy_formation_0k_kj_mol,
            enthalpy_formation_0k_uncertainty_kj_mol=enthalpy_formation_0k_uncertainty_kj_mol,
            h298_uncertainty_kj_mol=h298_uncertainty_kj_mol,
            s298_uncertainty_j_mol_k=s298_uncertainty_j_mol_k,
            h298_kj_mol=h298_kj_mol,
            s298_j_mol_k=s298_j_mol_k,
            tmin_k=tmin_k,
            tmax_k=tmax_k,
            label=label,
            note=note,
            source_calculations=_normalise_thermo_source_calculations(
                source_calculations
            ),
            thermodynamic_target=thermodynamic_target,
            protocol=protocol,
            protocol_calculations=list(protocol_calculations or []),
        )
        out._kind = "scalar"
        return out

    @classmethod
    def nasa(
        cls,
        *,
        coeffs_low: list[float],
        coeffs_high: list[float],
        t_low: float,
        t_mid: float,
        t_high: float,
        enthalpy_reference_kind: str | None | _Unset = _UNSET,
        phase: str | None | _Omitted = _Omitted.value,
        reference_pressure_bar: float | None | _Omitted = _Omitted.value,
        enthalpy_formation_0k_kj_mol: float | None = None,
        enthalpy_formation_0k_uncertainty_kj_mol: float | None = None,
        h298_uncertainty_kj_mol: float | None = None,
        s298_uncertainty_j_mol_k: float | None = None,
        h298_kj_mol: float | None = None,
        s298_j_mol_k: float | None = None,
        source_calculations: (
            "dict[str, Calculation]"
            " | dict[str, list[Calculation]]"
            " | list[tuple[str, Calculation]]"
            " | None"
        ) = None,
        label: str | None = None,
        note: str | None = None,
        thermodynamic_target: str | None,
        protocol: "ThermoProtocolDeclaration | dict[str, Any] | None" = None,
        protocol_calculations: "list[Calculation] | None" = None,
    ) -> "Thermo":
        """NASA 7-coefficient polynomial thermo.

        ``coeffs_low`` and ``coeffs_high`` must each have exactly
        seven entries (``a1..a7`` / ``b1..b7`` in the backend wire
        shape). ``t_low < t_mid < t_high`` is enforced locally because
        the backend's ``ThermoNASABase`` validator also rejects
        out-of-order bounds.
        """
        if not isinstance(coeffs_low, (list, tuple)) or len(coeffs_low) != _NASA_COEFF_COUNT:
            raise TCKDBBuilderValidationError(
                f"Thermo.nasa coeffs_low must be a length-{_NASA_COEFF_COUNT} "
                "list of floats."
            )
        if not isinstance(coeffs_high, (list, tuple)) or len(coeffs_high) != _NASA_COEFF_COUNT:
            raise TCKDBBuilderValidationError(
                f"Thermo.nasa coeffs_high must be a length-{_NASA_COEFF_COUNT} "
                "list of floats."
            )
        cleaned_low: list[float] = []
        cleaned_high: list[float] = []
        for label_in, lst, out in (
            ("coeffs_low", coeffs_low, cleaned_low),
            ("coeffs_high", coeffs_high, cleaned_high),
        ):
            for i, c in enumerate(lst):
                if isinstance(c, bool) or not isinstance(c, (int, float)):
                    raise TCKDBBuilderValidationError(
                        f"Thermo.nasa {label_in}[{i}] must be numeric, "
                        f"got {type(c).__name__}."
                    )
                out.append(float(c))
        t_low_f = _check_optional_temperature("t_low", t_low)
        t_mid_f = _check_optional_temperature("t_mid", t_mid)
        t_high_f = _check_optional_temperature("t_high", t_high)
        assert t_low_f is not None and t_mid_f is not None and t_high_f is not None
        if not (t_low_f < t_mid_f < t_high_f):
            raise TCKDBBuilderValidationError(
                "Thermo.nasa requires t_low < t_mid < t_high, got "
                f"({t_low_f}, {t_mid_f}, {t_high_f})."
            )

        nasa_dict: dict[str, Any] = {
            "t_low": t_low_f,
            "t_mid": t_mid_f,
            "t_high": t_high_f,
        }
        for i, value in enumerate(cleaned_low, start=1):
            nasa_dict[f"a{i}"] = value
        for i, value in enumerate(cleaned_high, start=1):
            nasa_dict[f"b{i}"] = value

        enthalpy_reference_kind = _resolve_enthalpy_reference_kind(
            enthalpy_reference_kind, h298_kj_mol=h298_kj_mol, nasa_block=nasa_dict, point_table=[]
        )
        out = cls(
            phase=phase,
            reference_pressure_bar=reference_pressure_bar,
            enthalpy_reference_kind=enthalpy_reference_kind,
            enthalpy_formation_0k_kj_mol=enthalpy_formation_0k_kj_mol,
            enthalpy_formation_0k_uncertainty_kj_mol=enthalpy_formation_0k_uncertainty_kj_mol,
            h298_uncertainty_kj_mol=h298_uncertainty_kj_mol,
            s298_uncertainty_j_mol_k=s298_uncertainty_j_mol_k,
            h298_kj_mol=h298_kj_mol,
            s298_j_mol_k=s298_j_mol_k,
            tmin_k=t_low_f,
            tmax_k=t_high_f,
            nasa_block=nasa_dict,
            label=label,
            note=note,
            source_calculations=_normalise_thermo_source_calculations(
                source_calculations
            ),
            thermodynamic_target=thermodynamic_target,
            protocol=protocol,
            protocol_calculations=list(protocol_calculations or []),
        )
        out._kind = "nasa"
        return out

    @classmethod
    def points(
        cls,
        points: list[dict[str, Any]],
        *,
        tmin_k: float | None = None,
        tmax_k: float | None = None,
        enthalpy_reference_kind: str | None | _Unset = _UNSET,
        phase: str | None | _Omitted = _Omitted.value,
        reference_pressure_bar: float | None | _Omitted = _Omitted.value,
        enthalpy_formation_0k_kj_mol: float | None = None,
        enthalpy_formation_0k_uncertainty_kj_mol: float | None = None,
        h298_uncertainty_kj_mol: float | None = None,
        s298_uncertainty_j_mol_k: float | None = None,
        h298_kj_mol: float | None = None,
        s298_j_mol_k: float | None = None,
        source_calculations: (
            "dict[str, Calculation]"
            " | dict[str, list[Calculation]]"
            " | list[tuple[str, Calculation]]"
            " | None"
        ) = None,
        label: str | None = None,
        note: str | None = None,
        thermodynamic_target: str | None,
        protocol: "ThermoProtocolDeclaration | dict[str, Any] | None" = None,
        protocol_calculations: "list[Calculation] | None" = None,
    ) -> "Thermo":
        """Tabulated thermo points (``temperature_k`` + cp/h/s/g).

        Each point is a dict with at minimum ``temperature_k`` (>0).
        Optional value keys: ``cp_j_mol_k``, ``h_kj_mol``,
        ``s_j_mol_k``, ``g_kj_mol`` (see
        ``app/schemas/entities/thermo.py::ThermoPointBase``).
        """
        if not isinstance(points, (list, tuple)) or not points:
            raise TCKDBBuilderValidationError(
                "Thermo.points requires a non-empty list of point dicts."
            )
        cleaned: list[dict[str, Any]] = []
        for i, p in enumerate(points):
            if not isinstance(p, dict):
                raise TCKDBBuilderValidationError(
                    f"Thermo.points[{i}] must be a dict, got "
                    f"{type(p).__name__}."
                )
            t = p.get("temperature_k")
            if t is None:
                raise TCKDBBuilderValidationError(
                    f"Thermo.points[{i}] missing required temperature_k."
                )
            t_f = _check_optional_temperature(
                f"points[{i}].temperature_k", t
            )
            assert t_f is not None
            entry: dict[str, Any] = {"temperature_k": t_f}
            for key in ("cp_j_mol_k", "h_kj_mol", "s_j_mol_k", "g_kj_mol"):
                if key in p and p[key] is not None:
                    val = p[key]
                    if isinstance(val, bool) or not isinstance(val, (int, float)):
                        raise TCKDBBuilderValidationError(
                            f"Thermo.points[{i}].{key} must be numeric, "
                            f"got {type(val).__name__}."
                        )
                    entry[key] = float(val)
            cleaned.append(entry)

        enthalpy_reference_kind = _resolve_enthalpy_reference_kind(
            enthalpy_reference_kind, h298_kj_mol=h298_kj_mol, nasa_block=None, point_table=cleaned
        )
        out = cls(
            phase=phase,
            reference_pressure_bar=reference_pressure_bar,
            enthalpy_reference_kind=enthalpy_reference_kind,
            enthalpy_formation_0k_kj_mol=enthalpy_formation_0k_kj_mol,
            enthalpy_formation_0k_uncertainty_kj_mol=enthalpy_formation_0k_uncertainty_kj_mol,
            h298_uncertainty_kj_mol=h298_uncertainty_kj_mol,
            s298_uncertainty_j_mol_k=s298_uncertainty_j_mol_k,
            h298_kj_mol=h298_kj_mol,
            s298_j_mol_k=s298_j_mol_k,
            tmin_k=tmin_k,
            tmax_k=tmax_k,
            point_table=cleaned,
            label=label,
            note=note,
            source_calculations=_normalise_thermo_source_calculations(
                source_calculations
            ),
            thermodynamic_target=thermodynamic_target,
            protocol=protocol,
            protocol_calculations=list(protocol_calculations or []),
        )
        out._kind = "points"
        return out

    # ----- assembly helpers ----------------------------------------

    def source_calculations_iter(self):
        """Iterate over ``(role, Calculation)`` source-link entries."""
        yield from self.source_calculations

    def to_payload(
        self,
        *,
        allow_source_calculations: bool = False,
        calc_key_lookup: Callable[[Any], str] | None = None,
        conformer_key: str | None = None,
    ) -> dict[str, Any]:
        """Render the dict accepted by ``BundleThermoIn`` / ``ThermoInBundle``.

        Two switches gate the most variable part of the wire shape:

        - ``allow_source_calculations`` — emit the
          ``source_calculations`` field when ``True``. The
          computed-reaction ``BundleThermoIn`` schema does not carry
          this field; the computed-species ``ThermoInBundle`` does.
          The upload-level assembler passes the right flag for its
          endpoint.
        - ``calc_key_lookup`` — a callable that resolves a
          :class:`Calculation` builder to its bundle-local key. Required
          whenever ``allow_source_calculations`` is True and the
          builder has registered source calculations; the assembler
          forwards its :class:`KeyMinter` lookup here so the on-wire
          ``calculation_key`` values resolve into the bundle's global
          calc namespace without any ``id()`` use. Also needed for
          ``protocol_calculations``, which name the protocol's supporting
          calculations the same way, whatever ``allow_source_calculations`` says.
        - ``conformer_key`` — the bundle-local key of the species' own
          conformer, which a ``single_conformer`` target names. Required
          exactly when ``thermodynamic_target`` is ``"single_conformer"``.
        """
        out: dict[str, Any] = {}
        for name in ("phase", "reference_pressure_bar", "enthalpy_reference_kind"):
            value = getattr(self, name)
            if value is not _Omitted.value:
                out[name] = value
        for name in ("enthalpy_formation_0k_kj_mol", "enthalpy_formation_0k_uncertainty_kj_mol",
                     "h298_uncertainty_kj_mol", "s298_uncertainty_j_mol_k"):
            value = getattr(self, name)
            if value is not None:
                out[name] = value
        if self.h298_kj_mol is not None:
            out["h298_kj_mol"] = self.h298_kj_mol
        if self.s298_j_mol_k is not None:
            out["s298_j_mol_k"] = self.s298_j_mol_k
        if self.tmin_k is not None:
            out["tmin_k"] = self.tmin_k
        if self.tmax_k is not None:
            out["tmax_k"] = self.tmax_k
        if self.nasa_block is not None:
            out["nasa"] = dict(self.nasa_block)
        if self.point_table:
            out["points"] = [dict(p) for p in self.point_table]
        if self.note is not None:
            out["note"] = self.note
        if self.thermodynamic_target is not None:
            target: dict[str, Any] = {"kind": self.thermodynamic_target}
            if self.thermodynamic_target == "single_conformer":
                if conformer_key is None:
                    raise TCKDBBuilderValidationError(
                        "Thermo.thermodynamic_target='single_conformer' names the "
                        "species' own conformer, but this upload declares none for "
                        "the species. Attach the species' calculations (an opt "
                        "anchors the conformer), or declare 'equilibrium_ensemble'."
                    )
                target["conformer_key"] = conformer_key
            out["thermodynamic_target"] = target
        if self.protocol is not None:
            protocol = dict(self.protocol)
            if self.protocol_calculations:
                if calc_key_lookup is None:
                    raise TCKDBBuilderValidationError(
                        "Thermo.to_payload needs a calc_key_lookup callable so the "
                        "protocol's supporting calculations resolve to bundle-local keys."
                    )
                protocol["supporting_calculations"] = [
                    {"calculation_key": calc_key_lookup(calc)}
                    for calc in self.protocol_calculations
                ]
            out["protocol"] = protocol
        if allow_source_calculations and self.source_calculations:
            if calc_key_lookup is None:
                raise TCKDBBuilderValidationError(
                    "Thermo.to_payload(allow_source_calculations=True) "
                    "requires a calc_key_lookup callable so source "
                    "calculations resolve to bundle-local keys."
                )
            out["source_calculations"] = [
                {
                    "calculation_key": calc_key_lookup(calc),
                    "role": role,
                }
                for role, calc in self.source_calculations
            ]
        return out

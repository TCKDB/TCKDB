"""Kinetics builder + factory and the SDK's small unit vocabulary.

The builder exposes :meth:`Kinetics.modified_arrhenius` only — that covers
the kinetics fits workflow tools such as ARC and Arkane produce today. Future factories
(plain Arrhenius, Lindemann, multi-channel PDep) plug in here without
disturbing the wire shape of existing uploads.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Iterator

from pydantic import BaseModel, ValidationError
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import arrhenius_a_refusal
from tckdb_schemas.fragments.kinetics_bath_gas import check_kinetics_bath_gas
from tckdb_schemas.kinetics_declarations import (
    KineticsApplicabilityDeclaration,
    KineticsDeterminationDeclaration,
    KineticsProtocolDeclaration,
    kinetics_declaration_error,
)

from tckdb_client.builders.validation import (
    TCKDBBuilderValidationError,
    ensure_optional_non_empty_str,
)

if TYPE_CHECKING:  # pragma: no cover — type-only import
    from tckdb_client.builders.calculation import Calculation
    from tckdb_client.builders.species import Species

__all__ = ["Kinetics"]


# ---------------------------------------------------------------------------
# Unit vocabulary
# ---------------------------------------------------------------------------

# Arrhenius-A user-facing aliases → backend ``ArrheniusAUnits`` value.
# Kept intentionally small; producers with exotic units should reach
# for the raw payload form instead of expanding this map.
_A_UNIT_ALIASES: dict[str, str] = {
    # per-second
    "s^-1": "per_s",
    "1/s": "per_s",
    "s-1": "per_s",
    "per_s": "per_s",
    # cm3/mol/s
    "cm3/mol/s": "cm3_mol_s",
    "cm3 mol s": "cm3_mol_s",
    "cm3_mol_s": "cm3_mol_s",
    # cm3/molecule/s
    "cm3/molecule/s": "cm3_molecule_s",
    "cm3_molecule_s": "cm3_molecule_s",
    # m3/mol/s
    "m3/mol/s": "m3_mol_s",
    "m3_mol_s": "m3_mol_s",
}

# Ea aliases → (backend ``ActivationEnergyUnits`` enum value,
# multiplier-to-kJ/mol). The builder always emits ``kj_mol`` on the
# wire (server-side enum) so producers only ever have to think in
# their familiar units up-front.
_EA_UNIT_HANDLERS: dict[str, tuple[str, float]] = {
    "kJ/mol": ("kj_mol", 1.0),
    "kj/mol": ("kj_mol", 1.0),
    "kj_mol": ("kj_mol", 1.0),
    "kcal/mol": ("kj_mol", 4.184),
    "kcal_mol": ("kj_mol", 4.184),
}

# ``PressureContext`` tokens the server accepts.
_PRESSURE_CONTEXTS: frozenset[str] = frozenset(
    {"high_p_limit", "apparent_at_pressure", "pressure_dependent"}
)

# Kinetics source-role aliases accepted by ``source_calculations``
# kwargs → backend ``KineticsCalculationRole`` enum value.
_SOURCE_ROLE_ALIASES: dict[str, str] = {
    "reactant_energy": "reactant_energy",
    "product_energy": "product_energy",
    "ts_energy": "ts_energy",
    "freq": "freq",
    "irc": "irc",
    "fit_source": "fit_source",
}

_DEGENERACY_CONVENTIONS = {"already_applied", "not_applied", "unknown"}


def _declaration_dict(value: Any, model: type[BaseModel], name: str) -> dict[str, Any] | None:
    """Coerce a declaration to the plain dict the wire carries (a model or a dict is accepted).

    Absent stays absent, and a stated empty ``departures`` list stays ``[]``. A coded refusal
    (an unsupported version) keeps its code in the message, as every builder refusal of a
    coded rule does.
    """
    if value is None:
        return None
    try:
        validated = value if isinstance(value, model) else model.model_validate(value)
    except ValidationError as exc:
        coded = exc.errors()[0].get("ctx", {}).get("error")
        if coded is not None and hasattr(coded, "code"):
            raise TCKDBBuilderValidationError(f"{coded.code}: {coded.detail}") from exc
        raise TCKDBBuilderValidationError(f"Kinetics.{name}: {exc}") from exc
    return validated.model_dump(mode="json", exclude_none=True, exclude_defaults=True)


def _protocol_dict(value: Any) -> dict[str, Any] | None:
    raw = _declaration_dict(value, KineticsProtocolDeclaration, "protocol")
    if raw is None:
        return None
    if raw.pop("supporting_calculations", None):
        raise TCKDBBuilderValidationError(
            "Kinetics.protocol must not carry supporting_calculations; pass "
            "(purpose, Calculation) pairs as protocol_calculations so the assembler can "
            "name them by bundle key."
        )
    return raw


def _resolve_a_units(value: str) -> str:
    """Map a user-facing Arrhenius-A unit string to the wire enum value."""
    if not isinstance(value, str) or not value.strip():
        raise TCKDBBuilderValidationError(
            "Kinetics A_units must be a non-empty string."
        )
    resolved = _A_UNIT_ALIASES.get(value.strip())
    if resolved is None:
        raise TCKDBBuilderValidationError(
            f"unknown Arrhenius A unit {value!r}; supported: "
            f"{sorted(set(_A_UNIT_ALIASES))}."
        )
    return resolved


def _resolve_ea(value: float, units: str) -> tuple[float, str]:
    """Convert ``(Ea, Ea_units)`` to ``(Ea_kJ_per_mol, 'kj_mol')``."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TCKDBBuilderValidationError(
            f"Kinetics Ea must be numeric, got {type(value).__name__}."
        )
    if not isinstance(units, str) or not units.strip():
        raise TCKDBBuilderValidationError(
            "Kinetics Ea_units must be a non-empty string."
        )
    handler = _EA_UNIT_HANDLERS.get(units.strip())
    if handler is None:
        raise TCKDBBuilderValidationError(
            f"unknown Ea units {units!r}; supported: "
            f"{sorted(set(_EA_UNIT_HANDLERS))}."
        )
    wire_unit, multiplier = handler
    return float(value) * multiplier, wire_unit


def _normalise_source_calculations(value: Any) -> list[tuple[str, Any]]:
    """Coerce the user's ``source_calculations`` value into ``[(role, calc), …]``.

    Accepts three input shapes so callers don't have to pre-flatten:

    - ``None`` / empty → empty list.
    - ``dict`` where values are :class:`Calculation` builders.
    - ``dict`` where values are lists of :class:`Calculation` builders.
    - ``list`` of ``(role, Calculation)`` tuples — explicit duplicate roles.

    The returned list preserves caller order (insertion order for
    dicts on CPython 3.7+; literal order for tuples). Role names are
    routed through :func:`_resolve_source_role` so we surface a clean
    validation error before reaching payload time.
    """
    if not value:
        return []

    # Import here to dodge the calculation ↔ kinetics circular
    # import that would otherwise occur if Calculation grew a
    # reference to Kinetics in the future.
    from tckdb_client.builders.calculation import Calculation as _Calculation
    from tckdb_client.builders.sources import SourceCalculations as _SourceCalculations

    # Producers may pass a ``SourceCalculations`` helper directly; the
    # canonical list-of-tuples shape it emits is exactly what the
    # remainder of this function expects, so flatten and fall through.
    if isinstance(value, _SourceCalculations):
        value = value.as_list()
        if not value:
            return []

    pairs: list[tuple[str, Any]] = []

    if isinstance(value, dict):
        for role, item in value.items():
            wire_role = _resolve_source_role(role)
            if isinstance(item, _Calculation):
                pairs.append((wire_role, item))
                continue
            if isinstance(item, (list, tuple)):
                for sub in item:
                    if not isinstance(sub, _Calculation):
                        raise TCKDBBuilderValidationError(
                            f"Kinetics.source_calculations[{role!r}] "
                            "list entries must be Calculation builders, "
                            f"got {type(sub).__name__}."
                        )
                    pairs.append((wire_role, sub))
                continue
            raise TCKDBBuilderValidationError(
                f"Kinetics.source_calculations[{role!r}] must be a "
                "Calculation builder or a list of them, got "
                f"{type(item).__name__}."
            )
        return pairs

    if isinstance(value, (list, tuple)):
        for i, entry in enumerate(value):
            if (
                not isinstance(entry, (list, tuple))
                or len(entry) != 2
            ):
                raise TCKDBBuilderValidationError(
                    "Kinetics.source_calculations list entries must be "
                    f"(role, Calculation) 2-tuples; entry {i} is "
                    f"{type(entry).__name__}."
                )
            role, calc = entry
            wire_role = _resolve_source_role(role)
            if not isinstance(calc, _Calculation):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.source_calculations[{i}] expected a "
                    f"Calculation, got {type(calc).__name__}."
                )
            pairs.append((wire_role, calc))
        return pairs

    raise TCKDBBuilderValidationError(
        "Kinetics.source_calculations must be a dict, list of "
        f"(role, Calculation) tuples, or None; got {type(value).__name__}."
    )


def _resolve_source_role(role: str) -> str:
    if not isinstance(role, str) or not role.strip():
        raise TCKDBBuilderValidationError(
            "Kinetics source_calculations keys must be non-empty strings."
        )
    resolved = _SOURCE_ROLE_ALIASES.get(role.strip())
    if resolved is None:
        raise TCKDBBuilderValidationError(
            f"unknown kinetics source-calculation role {role!r}; "
            f"supported: {sorted(set(_SOURCE_ROLE_ALIASES))}."
        )
    return resolved


# ---------------------------------------------------------------------------
# Kinetics
# ---------------------------------------------------------------------------


@dataclass
class Kinetics:
    """One kinetics fit attached to a reaction.

    Construct via :meth:`modified_arrhenius`; the bare constructor is
    reserved for internal use and tests. The ``model_kind`` field is
    the discriminator that selects which factory built the object —
    Only ``"modified_arrhenius"`` is supported.

    The Arrhenius parameters are stored in the wire-ready form: ``a``
    is the pre-exponential factor, ``a_units`` is the backend enum
    value (e.g. ``"cm3_mol_s"``), and ``reported_ea`` is already in
    kJ/mol because the builder converts up front.
    """

    model_kind: str
    a: float
    a_units: str
    n: float
    reported_ea: float
    reported_ea_units: str
    tmin_k: float | None = None
    tmax_k: float | None = None
    degeneracy: float | None = None
    degeneracy_convention: str = "unknown"
    tunneling_model: str | None = None
    note: str | None = None
    label: str | None = None
    #: Reference temperature of ``a``, K: ``k = A (T/T0)^n exp(-Ea/RT)``.
    #: 1 K is the plain ``A T^n`` form and is not sent.
    t0_k: float = 1.0
    #: ``"forward"``, relative to this fit's own reactant/product order (a reverse fit
    #: swaps the keys). Never inferred; only sent when stated.
    direction: str | None = None
    #: Whether the reverse rate follows from equilibrium (``True``) or the rate is one-way
    #: (``False``). Never inferred; only sent when stated.
    reversible: bool | None = None
    #: What the fit is a representation of (``KineticsDeterminationDeclaration`` or its
    #: dict). Needs ``direction`` and the upload's literature or workflow tool.
    determination: Any = None
    #: What the coefficient is (``KineticsApplicabilityDeclaration`` or its dict).
    applicability: Any = None
    #: How the rate was produced (``KineticsProtocolDeclaration`` or its dict, without
    #: supporting calculations) and the ``(purpose, Calculation)`` pairs it rests on.
    protocol: Any = None
    protocol_calculations: list[tuple[str, Any]] = field(default_factory=list)
    #: ``"high_p_limit"``, ``"apparent_at_pressure"`` or ``"pressure_dependent"``. Never inferred.
    pressure_context: str | None = None
    #: The pressure of an ``apparent_at_pressure`` rate, bar.
    pressure_bar: float | None = None
    #: The bath gas the rate was obtained for, as ``(Species, mole_fraction)`` pairs. The species
    #: join the upload's species list (identity only unless the assembler is given more) and are
    #: named on the wire by their bundle key. Never inferred; not valid at ``high_p_limit``.
    bath_gas: list[tuple[Any, float]] = field(default_factory=list)
    # role → Calculation builder. Order-preserving from the user's
    # source_calculations dict; payload emission walks this list to
    # produce ``(calculation_key, role)`` entries.
    source_calculations: list[tuple[str, Any]] = field(default_factory=list)
    _validated: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.direction is not None and self.direction != "forward":
            raise TCKDBBuilderValidationError(
                "Kinetics.direction must be 'forward' (a bundle fit is stored under its own "
                "reactant/product order: swap the keys for a reverse fit), got "
                f"{self.direction!r}."
            )
        if self.reversible is not None and not isinstance(self.reversible, bool):
            raise TCKDBBuilderValidationError("Kinetics.reversible must be a bool or None.")
        self.determination = _declaration_dict(
            self.determination, KineticsDeterminationDeclaration, "determination"
        )
        self.applicability = _declaration_dict(
            self.applicability, KineticsApplicabilityDeclaration, "applicability"
        )
        self.protocol = _protocol_dict(self.protocol)
        self._validate_pressure_and_bath_gas()
        if self.protocol_calculations and self.protocol is None:
            raise TCKDBBuilderValidationError(
                "Kinetics.protocol_calculations needs a protocol to be part of."
            )
        for purpose, _calc in self.protocol_calculations:
            if not isinstance(purpose, str):
                raise TCKDBBuilderValidationError(
                    "Kinetics.protocol_calculations entries are (purpose, Calculation) pairs."
                )
        # The shared rule judges everything a builder can know: the upload's source and the
        # reactant count are the assembler's, so those two rules are left to it and the server.
        error = kinetics_declaration_error(
            {
                "direction": self.direction,
                "scientific_origin": "computed",
                "model_kind": self.model_kind,
                "is_third_body": False,
                "pressure_context": self.pressure_context,
                "pressure_bar": self.pressure_bar,
                # Fractions only: whether the species agree with a declared collider is judged where
                # species are resolved (the server), never by comparing spellings here.
                "bath_gas": [{"mole_fraction": fraction} for _species, fraction in self.bath_gas],
                "determination": self.determination,
                "applicability": self.applicability,
                "protocol": self.protocol,
            }
        )
        if error is not None:
            raise TCKDBBuilderValidationError(f"{error[0]}: {error[1]}")
        self._validated = True

    def _validate_pressure_and_bath_gas(self) -> None:
        """Hold the pressure context and bath gas to the rules the server applies."""
        if self.pressure_context is not None and self.pressure_context not in _PRESSURE_CONTEXTS:
            raise TCKDBBuilderValidationError(
                f"Kinetics.pressure_context must be one of {sorted(_PRESSURE_CONTEXTS)!r}, "
                f"got {self.pressure_context!r}."
            )
        if self.pressure_bar is not None:
            if isinstance(self.pressure_bar, bool) or not isinstance(self.pressure_bar, (int, float)):
                raise TCKDBBuilderValidationError("Kinetics.pressure_bar must be numeric.")
            if not math.isfinite(self.pressure_bar) or self.pressure_bar <= 0:
                raise TCKDBBuilderValidationError(
                    f"Kinetics.pressure_bar must be finite and > 0, got {self.pressure_bar!r}."
                )
        if self.pressure_context == "apparent_at_pressure" and self.pressure_bar is None:
            raise TCKDBBuilderValidationError(
                "pressure_context='apparent_at_pressure' requires pressure_bar."
            )
        from tckdb_client.builders.species import Species

        entries: list[tuple[Any, float]] = []
        for index, item in enumerate(self.bath_gas):
            if not (isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], Species)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.bath_gas[{index}] must be a (Species, mole_fraction) pair."
                )
            species, fraction = item
            if isinstance(fraction, bool) or not isinstance(fraction, (int, float)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.bath_gas[{index}] mole_fraction must be numeric."
                )
            if not (0 < fraction <= 1):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.bath_gas[{index}] mole_fraction must be in (0, 1], got {fraction!r}."
                )
            entries.append((species, float(fraction)))
        self.bath_gas = entries
        try:
            check_kinetics_bath_gas(
                pressure_context=self.pressure_context,
                mole_fractions=[fraction for _sp, fraction in entries],
                # Species builders are distinct by ``is`` (the minter keys them that way): each
                # component is identified by the position of the first one that is the same object.
                identities=[
                    next(first for first, (other, _f) in enumerate(entries) if other is species)
                    for species, _fraction in entries
                ],
                field="Kinetics.bath_gas",
            )
        except CodedValidationError as exc:
            raise TCKDBBuilderValidationError(f"{exc.code}: {exc.detail}") from exc

    # ----- factories ------------------------------------------------

    @classmethod
    def modified_arrhenius(
        cls,
        A: float,
        A_units: str,
        n: float,
        Ea: float,
        Ea_units: str = "kJ/mol",
        *,
        Tmin: float | None = None,
        Tmax: float | None = None,
        degeneracy: float | None = None,
        degeneracy_convention: str = "unknown",
        tunneling_model: str | None = None,
        source_calculations: (
            "dict[str, Calculation]"
            " | dict[str, list[Calculation]]"
            " | list[tuple[str, Calculation]]"
            " | None"
        ) = None,
        label: str | None = None,
        note: str | None = None,
        T0: float | None = None,
        direction: str | None = None,
        reversible: bool | None = None,
        determination: "KineticsDeterminationDeclaration | dict[str, Any] | None" = None,
        applicability: "KineticsApplicabilityDeclaration | dict[str, Any] | None" = None,
        protocol: "KineticsProtocolDeclaration | dict[str, Any] | None" = None,
        protocol_calculations: "list[tuple[str, Calculation]] | None" = None,
        pressure_context: str | None = None,
        pressure_bar: float | None = None,
        bath_gas: "list[tuple[Species, float]] | None" = None,
    ) -> "Kinetics":
        """Build a modified-Arrhenius kinetics record.

        ``T0`` is the reference temperature ``A`` was fitted at, in K, so the
        rate is ``A (T/T0)^n exp(-Ea/RT)``. Leave it out for the plain
        ``A T^n`` form (T0 = 1 K). Pass the fit's own T0 rather than folding
        ``A / T0**n`` into ``A``: the server then keeps what was fitted.

        ``direction``, ``reversible``, ``determination``, ``applicability`` and ``protocol`` are optional,
        attributed claims (``tckdb_schemas.kinetics_declarations``), checked here by the same
        rule the server applies and never inferred or defaulted. A ``protocol``'s supporting
        calculations are given as ``protocol_calculations``, ``(purpose, Calculation)`` pairs
        the assembler names by bundle key.

        ``pressure_context`` / ``pressure_bar`` state what the rate means with respect to
        pressure (an ``apparent_at_pressure`` rate needs its pressure). ``bath_gas`` is the
        collider the rate was obtained for, as ``(Species, mole_fraction)`` pairs summing to 1:
        stated only where the producer knows it, never inferred, and refused at
        ``high_p_limit``. Its species are added to the upload's species list by the assembler.

        ``A`` must be strictly positive and numeric. ``A_units`` is
        normalised via the SDK's unit alias map (see module docstring).
        ``Ea`` is converted to kJ/mol up front so the on-wire value is
        always in the backend's ``kj_mol`` enum; ``Ea_units`` controls
        only the *input* units. ``degeneracy`` is optional; when supplied,
        it must be finite and strictly positive.

        ``source_calculations`` accepts three shapes so producers don't
        have to pre-flatten their data:

        - ``dict[str, Calculation]`` — one calc per role.
        - ``dict[str, list[Calculation]]`` — multiple calcs per role
          (e.g. two ``reactant_energy`` entries for a bimolecular
          reaction).
        - ``list[tuple[str, Calculation]]`` — explicit ordering and
          duplicate roles. The most flexible form; preserves caller
          order verbatim.

        Roles: ``reactant_energy``, ``product_energy``,
        ``ts_energy``, ``freq``, ``irc``, ``fit_source``. The
        :class:`tckdb_client.builders.uploads.ComputedReactionUpload`
        assembler resolves each :class:`Calculation` to its
        bundle-local key at payload time.
        """
        if isinstance(A, bool) or not isinstance(A, (int, float)):
            raise TCKDBBuilderValidationError(
                f"Kinetics.A must be numeric, got {type(A).__name__}."
            )
        refusal = arrhenius_a_refusal(float(A), field="Kinetics.A", alone=True)
        if refusal is not None:
            raise TCKDBBuilderValidationError(f"{refusal.code}: {refusal.detail}")
        if isinstance(n, bool) or not isinstance(n, (int, float)):
            raise TCKDBBuilderValidationError(
                f"Kinetics.n must be numeric, got {type(n).__name__}."
            )

        a_units_wire = _resolve_a_units(A_units)
        ea_kj, ea_units_wire = _resolve_ea(Ea, Ea_units)

        if Tmin is not None:
            if isinstance(Tmin, bool) or not isinstance(Tmin, (int, float)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.Tmin must be numeric, got {type(Tmin).__name__}."
                )
            if Tmin <= 0:
                raise TCKDBBuilderValidationError(
                    f"Kinetics.Tmin must be > 0, got {Tmin!r}."
                )
        if Tmax is not None:
            if isinstance(Tmax, bool) or not isinstance(Tmax, (int, float)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.Tmax must be numeric, got {type(Tmax).__name__}."
                )
            if Tmax <= 0:
                raise TCKDBBuilderValidationError(
                    f"Kinetics.Tmax must be > 0, got {Tmax!r}."
                )
        if Tmin is not None and Tmax is not None and Tmin > Tmax:
            raise TCKDBBuilderValidationError(
                f"Kinetics: Tmin ({Tmin}) must be <= Tmax ({Tmax})."
            )

        if T0 is not None:
            if isinstance(T0, bool) or not isinstance(T0, (int, float)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.T0 must be numeric, got {type(T0).__name__}."
                )
            if not math.isfinite(T0) or T0 <= 0:
                raise TCKDBBuilderValidationError(
                    f"Kinetics.T0 must be finite and > 0, got {T0!r}."
                )

        if degeneracy is not None:
            if isinstance(degeneracy, bool) or not isinstance(degeneracy, (int, float)):
                raise TCKDBBuilderValidationError(
                    f"Kinetics.degeneracy must be numeric, got "
                    f"{type(degeneracy).__name__}."
                )
            if not math.isfinite(degeneracy) or degeneracy <= 0:
                raise TCKDBBuilderValidationError(
                    "Kinetics.degeneracy must be finite and > 0, got "
                    f"{degeneracy!r}."
                )
        if degeneracy_convention not in _DEGENERACY_CONVENTIONS:
            raise TCKDBBuilderValidationError(
                "Kinetics.degeneracy_convention must be one of "
                f"{sorted(_DEGENERACY_CONVENTIONS)!r}, got "
                f"{degeneracy_convention!r}."
            )

        tunneling_model_clean = ensure_optional_non_empty_str(
            tunneling_model, field="tunneling_model"
        )
        label_clean = ensure_optional_non_empty_str(label, field="label")
        note_clean = ensure_optional_non_empty_str(note, field="note")

        resolved_sources = _normalise_source_calculations(source_calculations)

        return cls(
            model_kind="modified_arrhenius",
            a=float(A),
            a_units=a_units_wire,
            n=float(n),
            reported_ea=ea_kj,
            reported_ea_units=ea_units_wire,
            tmin_k=float(Tmin) if Tmin is not None else None,
            tmax_k=float(Tmax) if Tmax is not None else None,
            degeneracy=float(degeneracy) if degeneracy is not None else None,
            degeneracy_convention=degeneracy_convention,
            tunneling_model=tunneling_model_clean,
            note=note_clean,
            label=label_clean,
            t0_k=float(T0) if T0 is not None else 1.0,
            direction=direction,
            reversible=reversible,
            determination=determination,
            applicability=applicability,
            protocol=protocol,
            protocol_calculations=list(protocol_calculations or []),
            pressure_context=pressure_context,
            pressure_bar=float(pressure_bar) if pressure_bar is not None else None,
            bath_gas=list(bath_gas or []),
            source_calculations=resolved_sources,
        )

    # ----- assembly helpers ----------------------------------------

    def source_calculations_iter(self) -> Iterator[tuple[str, Any]]:
        """Iterate over ``(role, Calculation)`` source-link entries."""
        yield from self.source_calculations

    def to_payload(
        self,
        *,
        reactant_keys: list[str],
        product_keys: list[str],
        calc_key_lookup,
        species_key_lookup=None,
    ) -> dict[str, Any]:
        """Render the kinetics record as a ``BundleKineticsIn`` dict.

        ``calc_key_lookup(Calculation) -> str`` is supplied by the
        upload-level key minter so the kinetics record's
        ``source_calculations`` resolve to bundle-local keys without
        leaking ``id()``-based lookups into the payload tree.
        """
        out: dict[str, Any] = {
            "reactant_keys": list(reactant_keys),
            "product_keys": list(product_keys),
            "model_kind": self.model_kind,
            "a": self.a,
            "a_units": self.a_units,
            "n": self.n,
            "reported_ea": self.reported_ea,
            "reported_ea_units": self.reported_ea_units,
        }
        if self.t0_k != 1.0:
            out["t0_k"] = self.t0_k
        if self.tmin_k is not None:
            out["tmin_k"] = self.tmin_k
        if self.tmax_k is not None:
            out["tmax_k"] = self.tmax_k
        if self.degeneracy is not None:
            out["degeneracy"] = self.degeneracy
        out["degeneracy_convention"] = self.degeneracy_convention
        if self.tunneling_model is not None:
            out["tunneling_model"] = self.tunneling_model
        if self.note is not None:
            out["note"] = self.note
        if self.pressure_context is not None:
            out["pressure_context"] = self.pressure_context
        if self.pressure_bar is not None:
            out["pressure_bar"] = self.pressure_bar
        if self.bath_gas:
            if species_key_lookup is None:
                raise TCKDBBuilderValidationError(
                    "Kinetics.bath_gas requires a species_key_lookup so each component resolves "
                    "to the bundle's species key."
                )
            out["bath_gas"] = [
                {"species_key": species_key_lookup(species), "mole_fraction": fraction}
                for species, fraction in self.bath_gas
            ]
        if self.direction is not None:
            out["direction"] = self.direction
        if self.reversible is not None:
            out["reversible"] = self.reversible
        if self.determination is not None:
            out["determination"] = dict(self.determination)
        if self.applicability is not None:
            out["applicability"] = dict(self.applicability)
        if self.protocol is not None:
            protocol = dict(self.protocol)
            if self.protocol_calculations:
                protocol["supporting_calculations"] = [
                    {"calculation_key": calc_key_lookup(calc), "purpose": purpose}
                    for purpose, calc in self.protocol_calculations
                ]
            out["protocol"] = protocol
        if self.source_calculations:
            out["source_calculations"] = [
                {
                    "calculation_key": calc_key_lookup(calc),
                    "role": role,
                }
                for role, calc in self.source_calculations
            ]
        return out

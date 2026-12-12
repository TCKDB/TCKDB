"""Parsers for a full Arkane pressure-dependence run.

Reuses ``scripts.arc_ingestion.arkane_conformer_parser.parse_arkane_conformer``
(the existing per-block statmech regex parser) applied to each ``conformer(...)``
block, and adds NEW parsers the arc_ingestion package did not have:

- ``parse_all_conformers`` -- extract every ``conformer(...)`` block by label
  (the reused arc_ingestion parser only returned the *last* block).
- ``parse_pdep_reactions`` -- the NEW ``pdepreaction(...) / Chebyshev(...)``
  parser (arc_ingestion only handled modified-Arrhenius ``kinetics(...)``).
- ``parse_input_file`` -- Arkane ``input.py`` DSL (species / transitionState /
  reaction / network / pressureDependence / energyTransfer).
- ``parse_data_file`` -- per-species ``Data/<x>.py`` (bonds, symmetry, spin,
  optical isomers, ``Log(...)`` paths).
- ``parse_supporting_information`` -- the clean per-species scalar CSV.

Style follows the arc_ingestion convention: regex / balanced-bracket text
extraction over the file text, never ``exec``-ing the Arkane file.
"""

from __future__ import annotations

import ast
import csv
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

# Reuse the existing arc_ingestion per-block statmech parser.
from scripts.arc_ingestion.arkane_conformer_parser import (
    ArkaneConformer,
    parse_arkane_conformer,
)

# ---------------------------------------------------------------------------
# Shared balanced-paren block extraction
# ---------------------------------------------------------------------------


def _iter_call_blocks(text: str, call_name: str):
    """Yield the full ``call_name(...)`` block text for each top-level call.

    Uses balanced-paren walking (the same technique as the arc_ingestion
    conformer parser) so nested parens / brackets do not truncate a block.
    Only matches ``call_name`` when it begins a line (optionally indented),
    which keeps it from matching substrings inside other tokens.
    """
    pattern = re.compile(rf"^[ \t]*{re.escape(call_name)}\(", re.MULTILINE)
    for m in pattern.finditer(text):
        open_idx = text.index("(", m.start())
        depth = 0
        for i in range(open_idx, len(text)):
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    yield text[m.start() : i + 1]
                    break


def extract_first_call(text: str, call_name: str) -> str | None:
    """Return the first ``call_name(...)`` block anywhere in ``text``.

    Unlike ``_iter_call_blocks`` this is not line-anchored, so it matches
    calls nested inside other blocks (e.g. ``SingleExponentialDown(...)`` or
    ``LevelOfTheory(...)`` inside a ``species(...)`` call). Balanced-paren
    walking tolerates inner parens such as ``basis="aug-cc-pV(T+d)Z"``.
    """
    m = re.search(rf"{re.escape(call_name)}\(", text)
    if not m:
        return None
    open_idx = text.index("(", m.start())
    depth = 0
    for i in range(open_idx, len(text)):
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[m.start() : i + 1]
    return None


def strip_commented_lines(text: str) -> str:
    """Drop whole-line comments so commented-out Arkane blocks are ignored.

    ``output.py`` contains many commented-out ``pdepreaction(...)`` blocks
    (only 21 are active). A line whose first non-space char is ``#`` is
    removed entirely; inline trailing comments are left untouched.
    """
    kept = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    return "\n".join(kept)


# ---------------------------------------------------------------------------
# output.py conformer blocks (species + TS statmech)
# ---------------------------------------------------------------------------


def parse_all_conformers(text: str) -> dict[str, ArkaneConformer]:
    """Parse every ``conformer(...)`` block in Arkane output text, keyed by label.

    Each block is handed to the reused arc_ingestion ``parse_arkane_conformer``.
    """
    result: dict[str, ArkaneConformer] = {}
    for block in _iter_call_blocks(text, "conformer"):
        conf = parse_arkane_conformer(block)
        if not re.search(r"\bspin_multiplicity\s*=\s*\d", block):
            # The shared parser answers 1 for a block that states none; 0 here means "not stated".
            conf.spin_multiplicity = 0
        if conf.label:
            result[conf.label] = conf
    return result


# ---------------------------------------------------------------------------
# output.py pdepreaction / Chebyshev blocks  (NEW)
# ---------------------------------------------------------------------------


@dataclass
class ChebyshevFit:
    """A parsed Chebyshev k(T,P) fit from a ``pdepreaction`` block."""

    reactants: list[str]
    products: list[str]
    coefficients: list[list[float]]  # n_temperature rows x n_pressure cols
    kunits: str                       # e.g. 's^-1', 'cm^3/(mol*s)'
    tmin_value: float
    tmax_value: float
    temperature_units: str            # 'K', as labelled in the file
    pmin_value: float
    pmax_value: float
    pressure_units: str               # 'bar' or 'atm', as labelled in the file

    @property
    def n_temperature(self) -> int:
        return len(self.coefficients)

    @property
    def n_pressure(self) -> int:
        return len(self.coefficients[0]) if self.coefficients else 0


def _extract_str_list(block: str, name: str) -> list[str]:
    """Extract ``name = ['a', 'b']`` as a list of strings."""
    m = re.search(rf"{name}\s*=\s*(\[[^\]]*\])", block)
    if not m:
        return []
    return [str(x) for x in ast.literal_eval(m.group(1))]


def _extract_value_units(block: str, name: str) -> tuple[float, str] | None:
    """Extract ``name = (value, 'units')`` (single- or multi-line).

    The leading ``\\b`` word boundary keeps a short name (notably ``A``) from
    matching the tail of a longer identifier (e.g. a hypothetical ``xA=(...)``);
    all Arkane keys handled here start on a word boundary in the source.
    """
    pattern = rf"\b{name}\s*=\s*\(\s*([-\d.eE+]+)\s*,\s*['\"]([^'\"]+)['\"]\s*,?\s*\)"
    m = re.search(pattern, block, re.DOTALL)
    if not m:
        return None
    return float(m.group(1)), m.group(2)


def _extract_chebyshev_coeffs(block: str) -> list[list[float]]:
    """Extract the ``coeffs = [[...], [...]]`` 2D grid from a Chebyshev block."""
    m = re.search(r"coeffs\s*=\s*(\[)", block)
    if not m:
        return []
    start = m.start(1)
    depth = 0
    end = start
    for i in range(start, len(block)):
        if block[i] == "[":
            depth += 1
        elif block[i] == "]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    grid = ast.literal_eval(block[start:end])
    return [[float(v) for v in row] for row in grid]


@dataclass
class SkippedPdepReaction:
    """A ``pdepreaction`` block the Chebyshev parser did not turn into a fit."""

    reactants: list[str]
    products: list[str]
    reason: str


def parse_pdep_reactions_with_skips(
    text: str,
) -> tuple[list[ChebyshevFit], list[SkippedPdepReaction]]:
    """Parse active ``pdepreaction(...)`` blocks, returning fits and skips.

    Commented-out blocks (leading ``#``) are dropped first. Chebyshev blocks
    become :class:`ChebyshevFit`; any non-Chebyshev block is recorded as a
    :class:`SkippedPdepReaction` (fail-loud, never silently dropped).
    """
    clean = strip_commented_lines(text)
    fits: list[ChebyshevFit] = []
    skips: list[SkippedPdepReaction] = []
    for block in _iter_call_blocks(clean, "pdepreaction"):
        reactants = _extract_str_list(block, "reactants")
        products = _extract_str_list(block, "products")
        if "Chebyshev(" not in block:
            kind_m = re.search(r"kinetics\s*=\s*([A-Za-z_]+)\(", block)
            kind = kind_m.group(1) if kind_m else "unknown"
            skips.append(
                SkippedPdepReaction(reactants, products, f"non-Chebyshev ({kind})")
            )
            continue
        coeffs = _extract_chebyshev_coeffs(block)

        kunits_m = re.search(r"kunits\s*=\s*['\"]([^'\"]+)['\"]", block)
        kunits = kunits_m.group(1) if kunits_m else ""

        tmin = _extract_value_units(block, "Tmin")
        tmax = _extract_value_units(block, "Tmax")
        pmin = _extract_value_units(block, "Pmin")
        pmax = _extract_value_units(block, "Pmax")
        if not (tmin and tmax and pmin and pmax):
            raise ValueError(
                f"pdepreaction {reactants}->{products} missing T/P bounds."
            )
        if pmin[1] != pmax[1]:
            raise ValueError("Chebyshev Pmin/Pmax units differ.")
        if tmin[1] != tmax[1]:
            raise ValueError("Chebyshev Tmin/Tmax units differ.")

        fits.append(
            ChebyshevFit(
                reactants=reactants,
                products=products,
                coefficients=coeffs,
                kunits=kunits,
                tmin_value=tmin[0],
                tmax_value=tmax[0],
                temperature_units=tmin[1],
                pmin_value=pmin[0],
                pmax_value=pmax[0],
                pressure_units=pmin[1],
            )
        )
    return fits, skips


def parse_pdep_reactions(text: str) -> list[ChebyshevFit]:
    """Parse every *active* ``pdepreaction(...)`` Chebyshev block."""
    fits, _skips = parse_pdep_reactions_with_skips(text)
    return fits


# ---------------------------------------------------------------------------
# output.py pdepreaction / PDepArrhenius (PLOG) blocks  (NEW)
# ---------------------------------------------------------------------------


@dataclass
class PlogArrhenius:
    """One pressure-indexed modified-Arrhenius term of a PLOG fit.

    Units are kept as the raw Arkane labels; conversion to enum tokens / kJ/mol
    happens in the builder (mirroring how :class:`ChebyshevFit` keeps ``kunits``
    raw).
    """

    pressure_value: float
    a_value: float
    a_units: str          # raw Arkane token, e.g. 's^-1', 'cm^3/(mol*s)'
    n: float
    ea_value: float
    ea_units: str         # raw Arkane token, e.g. 'kJ/mol'


@dataclass
class PlogFit:
    """A parsed PLOG (``PDepArrhenius``) k(T,P) fit from a ``pdepreaction`` block.

    The ``arrhenius`` list is parallel to ``pressures``: one modified-Arrhenius
    term per discrete pressure, in file order.
    """

    reactants: list[str]
    products: list[str]
    pressure_units: str               # 'bar' or 'atm', as labelled in the file
    entries: list[PlogArrhenius]      # one per pressure, ordered
    tmin_value: float | None = None
    tmax_value: float | None = None
    temperature_units: str | None = None


def parse_pdep_arrhenius_reactions(text: str) -> list[PlogFit]:
    """Parse every *active* ``pdepreaction(...)`` ``PDepArrhenius`` (PLOG) block.

    Commented-out blocks (leading ``#``) are dropped first. Non-PLOG blocks
    (e.g. Chebyshev) are simply not matched here — this is the PLOG-only
    counterpart of :func:`parse_pdep_reactions` and is used when merging a
    second (PLOG-fit) Arkane run onto a Chebyshev-fit network.
    """
    clean = strip_commented_lines(text)
    fits: list[PlogFit] = []
    for block in _iter_call_blocks(clean, "pdepreaction"):
        if "PDepArrhenius(" not in block:
            continue
        reactants = _extract_str_list(block, "reactants")
        products = _extract_str_list(block, "products")

        pm = re.search(
            r"pressures\s*=\s*\(\s*(\[[^\]]*\])\s*,\s*['\"]([^'\"]+)['\"]",
            block,
            re.DOTALL,
        )
        if not pm:
            raise ValueError(
                f"PDepArrhenius {reactants}->{products} missing pressures=([...],'unit')."
            )
        pressures = [float(x) for x in ast.literal_eval(pm.group(1))]
        pressure_units = pm.group(2)

        arr_blocks = list(_iter_call_blocks(block, "Arrhenius"))
        if len(arr_blocks) != len(pressures):
            raise ValueError(
                f"PDepArrhenius {reactants}->{products} has {len(pressures)} "
                f"pressures but {len(arr_blocks)} Arrhenius terms."
            )

        entries: list[PlogArrhenius] = []
        tmin_value = tmax_value = None
        temperature_units: str | None = None
        # strict: lengths are already enforced by the equality check above.
        for pressure, ab in zip(pressures, arr_blocks, strict=True):
            a = _extract_value_units(ab, "A")
            ea = _extract_value_units(ab, "Ea")
            n_m = re.search(r"\bn\s*=\s*([-\d.eE+]+)", ab)
            if not (a and ea and n_m):
                raise ValueError(
                    f"PDepArrhenius {reactants}->{products} Arrhenius term "
                    f"missing A/n/Ea."
                )
            # A PLOG term is stored at T0 = 1 K (there is no per-term T0 column),
            # so a term fitted at another T0 would be silently mis-stored.
            term_t0 = _extract_value_units(ab, "T0")
            if term_t0 and term_t0[0] != 1.0:
                raise ValueError(
                    f"PDepArrhenius {reactants}->{products} Arrhenius term has "
                    f"T0={term_t0[0]} {term_t0[1]}; PLOG terms are stored at T0 = 1 K. "
                    f"Rescale A to A / T0**n before ingesting."
                )
            entries.append(
                PlogArrhenius(
                    pressure_value=pressure,
                    a_value=a[0],
                    a_units=a[1],
                    n=float(n_m.group(1)),
                    ea_value=ea[0],
                    ea_units=ea[1],
                )
            )
            # Temperature bounds are identical across terms; capture the first.
            if tmin_value is None:
                tmin = _extract_value_units(ab, "Tmin")
                tmax = _extract_value_units(ab, "Tmax")
                if tmin and tmax:
                    tmin_value, temperature_units = tmin
                    tmax_value = tmax[0]

        fits.append(
            PlogFit(
                reactants=reactants,
                products=products,
                pressure_units=pressure_units,
                entries=entries,
                tmin_value=tmin_value,
                tmax_value=tmax_value,
                temperature_units=temperature_units,
            )
        )
    return fits


# ---------------------------------------------------------------------------
# input.py DSL  (NEW)
# ---------------------------------------------------------------------------


@dataclass
class CollisionModel:
    """A species' ``collisionModel = TransportData(...)``, each quantity as ``(value, units)`` as written."""

    sigma: tuple[float, str] | None = None
    epsilon: tuple[float, str] | None = None
    dipole_moment: tuple[float, str] | None = None
    polarizability: tuple[float, str] | None = None
    rotational_relaxation: float | None = None
    comment: str | None = None


@dataclass
class InputSpecies:
    label: str
    data_file: str | None            # e.g. 'Data/N2H4.py' (None for bath gas)
    smiles: str | None
    reactive: bool = True
    e0_kj_mol: float | None = None   # for non-ab-initio species (bath gas)
    spin_multiplicity: int | None = None
    optical_isomers: int | None = None
    collision_model: CollisionModel | None = None


@dataclass
class InputTransitionState:
    label: str
    data_file: str | None
    e0_kj_mol: float | None = None   # set for the literature-Arrhenius stubs


@dataclass
class InputReaction:
    label: str
    reactants: list[str]
    products: list[str]
    transition_state: str | None
    has_ab_initio_ts: bool           # True when TS carries a Data/ file


@dataclass
class EnergyTransfer:
    model: str
    alpha0_cm_inv: float | None
    t_ref_k: float | None
    t_exponent: float | None


@dataclass
class PressureDependence:
    tmin_k: float
    tmax_k: float
    pmin_bar: float
    pmax_bar: float
    grain_size_value: float
    grain_size_units: str
    grain_count: int | None
    method: str | None
    interpolation_model: str | None
    n_cheb_t: int | None
    n_cheb_p: int | None
    # ``activeJRotor`` / ``activeKRotor`` as written; None when the block does not set the keyword.
    active_j_rotor: bool | None = None
    active_k_rotor: bool | None = None


@dataclass
class ArkaneInput:
    species: dict[str, InputSpecies]
    transition_states: dict[str, InputTransitionState]
    reactions: list[InputReaction]
    network_label: str | None
    isomers: list[str]
    reactant_channels: list[list[str]]
    bath_gas: dict[str, float]
    pressure_dependence: PressureDependence | None
    energy_transfer: EnergyTransfer | None
    freq_scale_factor: float | None
    opt_method: str | None
    opt_basis: str | None
    opt_software: str | None
    energy_method: str | None
    energy_basis: str | None
    energy_software: str | None


def _first(pattern: str, text: str, flags: int = 0) -> str | None:
    m = re.search(pattern, text, flags)
    return m.group(1) if m else None


def _parse_collision_model(block: str) -> CollisionModel | None:
    """Read the ``TransportData(...)`` of one ``species(...)`` block."""
    body = extract_first_call(block, "TransportData")
    if body is None:
        return None
    relaxation = _first(r"\brotrelaxcollnum\s*=\s*([-\d.eE+]+)", body)
    return CollisionModel(
        sigma=_extract_value_units(body, "sigma"),
        epsilon=_extract_value_units(body, "epsilon"),
        dipole_moment=_extract_value_units(body, "dipoleMoment"),
        polarizability=_extract_value_units(body, "polarizability"),
        rotational_relaxation=float(relaxation) if relaxation else None,
        comment=_first(r'comment\s*=\s*"""(.*?)"""', body, re.DOTALL)
        or _first(r"comment\s*=\s*['\"]([^'\"]*)['\"]", body),
    )


def _keyword_flag(block: str, name: str) -> bool | None:
    """``name = True|False`` on a line of its own that is not commented out; None when absent."""
    value = _first(rf"^[ \t]*{name}\s*=\s*(True|False)\b", block, re.MULTILINE)
    return None if value is None else value == "True"


@dataclass
class ArkaneLogHeader:
    """What the banner of an ``arkane.log`` states about the program that ran."""

    version: str | None
    rmg_py_commit: str | None


def parse_arkane_log(text: str) -> ArkaneLogHeader:
    """Read the Arkane version and the RMG-Py git HEAD from the first banner of an ``arkane.log``."""
    banner = re.search(r"\(Arkane\)\s*#\s*\n(?:#.*\n)*?#\s*Version:\s*(\S+)", text)
    commit = re.search(r"The current git HEAD for RMG-Py is:\s*\n\s*([0-9a-f]{40})\b", text)
    return ArkaneLogHeader(
        version=banner.group(1) if banner else None,
        rmg_py_commit=commit.group(1) if commit else None,
    )


def parse_input_file(text: str) -> ArkaneInput:
    """Parse an Arkane ``input.py``."""
    species: dict[str, InputSpecies] = {}
    transition_states: dict[str, InputTransitionState] = {}
    reactions: list[InputReaction] = []

    # --- species(...) blocks ---
    for block in _iter_call_blocks(text, "species"):
        # Positional form: species('LABEL', 'Data/x.py', ...). Both ``.py``
        # (regex/Log statmech) and ``.yml`` (Arkane YAML statmech) data-file
        # suffixes are recognised so a ``.yml``-declared species is not silently
        # dropped (which would orphan the channels that reference it).
        pos = re.match(
            r"species\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+\.(?:py|yml))['\"]",
            block,
        )
        label = None
        data_file = None
        if pos:
            label = pos.group(1)
            data_file = pos.group(2)
        else:
            label = _first(r"label\s*=\s*['\"]([^'\"]+)['\"]", block)
        if label is None:
            continue
        smiles = _first(r"SMILES\(\s*['\"]([^'\"]*)['\"]\s*\)", block)
        reactive_raw = _first(r"reactive\s*=\s*(True|False)", block)
        reactive = reactive_raw != "False"
        e0 = _extract_value_units(block, "E0") if "E0" in block else None
        spin = _first(r"spinMultiplicity\s*=\s*(\d+)", block)
        optical = _first(r"opticalIsomers\s*=\s*(\d+)", block)
        species[label] = InputSpecies(
            label=label,
            data_file=data_file,
            smiles=smiles,
            reactive=reactive,
            e0_kj_mol=(e0[0] if e0 and e0[1] == "kJ/mol" else None),
            spin_multiplicity=int(spin) if spin else None,
            optical_isomers=int(optical) if optical else None,
            collision_model=_parse_collision_model(block),
        )

    # --- transitionState(...) blocks ---
    for block in _iter_call_blocks(text, "transitionState"):
        pos = re.match(
            r"transitionState\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+\.py)['\"]",
            block,
        )
        if pos:
            transition_states[pos.group(1)] = InputTransitionState(
                label=pos.group(1), data_file=pos.group(2)
            )
            continue
        label = _first(r"label\s*=\s*['\"]([^'\"]+)['\"]", block)
        if label is None:
            continue
        e0 = _extract_value_units(block, "E0")
        transition_states[label] = InputTransitionState(
            label=label,
            data_file=None,
            e0_kj_mol=(e0[0] if e0 else None),
        )

    # --- reaction(...) blocks ---
    for block in _iter_call_blocks(text, "reaction"):
        label = _first(r"label\s*=\s*['\"]([^'\"]+)['\"]", block) or ""
        reactants = _extract_str_list(block, "reactants")
        products = _extract_str_list(block, "products")
        ts = _first(r"transitionState\s*=\s*['\"]([^'\"]+)['\"]", block)
        has_ai = bool(
            ts and ts in transition_states and transition_states[ts].data_file
        )
        reactions.append(
            InputReaction(
                label=label,
                reactants=reactants,
                products=products,
                transition_state=ts,
                has_ab_initio_ts=has_ai,
            )
        )

    # --- network(...) block ---
    isomers: list[str] = []
    reactant_channels: list[list[str]] = []
    bath_gas: dict[str, float] = {}
    network_label: str | None = None
    net_blocks = list(_iter_call_blocks(text, "network"))
    if net_blocks:
        nb = net_blocks[0]
        network_label = _first(r"label\s*=\s*['\"]([^'\"]+)['\"]", nb)
        iso_m = re.search(r"isomers\s*=\s*(\[.*?\])", nb, re.DOTALL)
        if iso_m:
            isomers = [str(x) for x in ast.literal_eval(iso_m.group(1))]
        rc_m = re.search(r"reactants\s*=\s*(\[.*?\])\s*,\s*bathGas", nb, re.DOTALL)
        if rc_m:
            for tup in ast.literal_eval(rc_m.group(1)):
                reactant_channels.append([str(x) for x in tup])
        bg_m = re.search(r"bathGas\s*=\s*(\{.*?\})", nb, re.DOTALL)
        if bg_m:
            bath_gas = {
                str(k): float(v) for k, v in ast.literal_eval(bg_m.group(1)).items()
            }

    # --- pressureDependence(...) block ---
    pdep: PressureDependence | None = None
    pd_blocks = list(_iter_call_blocks(text, "pressureDependence"))
    if pd_blocks:
        pb = pd_blocks[0]
        tmin = _extract_value_units(pb, "Tmin")
        tmax = _extract_value_units(pb, "Tmax")
        pmin = _extract_value_units(pb, "Pmin")
        pmax = _extract_value_units(pb, "Pmax")
        grain = _extract_value_units(pb, "maximumGrainSize")
        gcount = _first(r"minimumGrainCount\s*=\s*(\d+)", pb)
        method = _first(r"method\s*=\s*['\"]([^'\"]+)['\"]", pb)
        interp_m = re.search(
            r"interpolationModel\s*=\s*\(\s*['\"]([^'\"]+)['\"]\s*,\s*(\d+)\s*,\s*(\d+)",
            pb,
        )
        pdep = PressureDependence(
            tmin_k=tmin[0] if tmin else 0.0,
            tmax_k=tmax[0] if tmax else 0.0,
            pmin_bar=_to_bar(pmin) if pmin else 0.0,
            pmax_bar=_to_bar(pmax) if pmax else 0.0,
            grain_size_value=grain[0] if grain else 0.0,
            grain_size_units=grain[1] if grain else "",
            grain_count=int(gcount) if gcount else None,
            method=method,
            interpolation_model=interp_m.group(1) if interp_m else None,
            n_cheb_t=int(interp_m.group(2)) if interp_m else None,
            n_cheb_p=int(interp_m.group(3)) if interp_m else None,
            active_j_rotor=_keyword_flag(pb, "activeJRotor"),
            active_k_rotor=_keyword_flag(pb, "activeKRotor"),
        )

    # --- energyTransferModel (first SingleExponentialDown found) ---
    et: EnergyTransfer | None = None
    body = extract_first_call(text, "SingleExponentialDown")
    if body:
        alpha = _extract_value_units(body, "alpha0")
        t0 = _extract_value_units(body, "T0")
        n = _first(r"\bn\s*=\s*([-\d.eE+]+)", body)
        et = EnergyTransfer(
            model="single_exponential_down",
            alpha0_cm_inv=alpha[0] if alpha else None,
            t_ref_k=t0[0] if t0 else None,
            t_exponent=float(n) if n else None,
        )

    # --- level of theory ---
    # Match over comment-stripped text so a commented-out LOT block (e.g. a
    # disabled ``CompositeLevelOfTheory`` left above the live declaration) is
    # never read as the run's actual level of theory.
    clean_lot = strip_commented_lines(text)
    fsf = _first(r"frequencyScaleFactor\s*=\s*([-\d.eE+]+)", clean_lot)

    def _lot_from_block(b: str):
        return (
            _first(r"method\s*=\s*['\"]([^'\"]+)['\"]", b),
            _first(r"basis\s*=\s*['\"]([^'\"]+)['\"]", b),
            _first(r"software\s*=\s*['\"]([^'\"]+)['\"]", b),
        )

    def _lot_fields(prefix: str):
        km = re.search(rf"{prefix}\s*=\s*LevelOfTheory\(", clean_lot)
        if not km:
            return None, None, None
        b = extract_first_call(clean_lot[km.start():], "LevelOfTheory") or ""
        return _lot_from_block(b)

    # CompositeLevelOfTheory(freq=..., energy=...) — distinct freq and energy LOTs.
    om, ob, osw = _lot_fields("freq")
    em, eb, esw = _lot_fields("energy")

    # Bare single-LOT declaration: ``modelChemistry = LevelOfTheory(...)``. Here
    # one LOT covers both the geometry/frequency and the single-point energy, so
    # both the opt and energy slots take the same method/basis/software.
    if om is None and em is None:
        mm = re.search(r"modelChemistry\s*=\s*LevelOfTheory\(", clean_lot)
        if mm:
            b = extract_first_call(clean_lot[mm.start():], "LevelOfTheory") or ""
            sm, sb, ssw = _lot_from_block(b)
            om, ob, osw = sm, sb, ssw
            em, eb, esw = sm, sb, ssw

    return ArkaneInput(
        species=species,
        transition_states=transition_states,
        reactions=reactions,
        network_label=network_label,
        isomers=isomers,
        reactant_channels=reactant_channels,
        bath_gas=bath_gas,
        pressure_dependence=pdep,
        energy_transfer=et,
        freq_scale_factor=float(fsf) if fsf else None,
        opt_method=om,
        opt_basis=ob,
        opt_software=osw,
        energy_method=em,
        energy_basis=eb,
        energy_software=esw,
    )


def _to_bar(value_units: tuple[float, str]) -> float:
    value, units = value_units
    if units == "bar":
        return value
    if units == "atm":
        return value * 1.01325
    raise ValueError(f"Unexpected pressure units {units!r}.")


# ---------------------------------------------------------------------------
# Data/<species>.py  (NEW)
# ---------------------------------------------------------------------------


@dataclass
class DataFile:
    bonds: dict[str, int]
    external_symmetry: int | None
    spin_multiplicity: int | None
    optical_isomers: int | None
    energy_log: str | None       # embedded (home-dir) path
    geometry_log: str | None
    frequencies_log: str | None
    scan_logs: list[str] = field(default_factory=list)


def parse_data_file(text: str) -> DataFile:
    """Parse a per-species ``Data/<x>.py`` file (regex, never exec).

    Whole-line comments are stripped first (reusing
    :func:`strip_commented_lines`, the same helper applied to ``output.py`` /
    ``input.py``) so a commented-out field is never parsed. This matters for a
    disabled hindered rotor: a line like
    ``#rotors = [HinderedRotor(scanLog=Log(...))]`` must NOT yield a ``scanLog``
    (and hence a spurious ``<species>_scan`` calculation) for a rotor the author
    deliberately turned off. Live (non-commented) fields are unaffected.
    """
    text = strip_commented_lines(text)
    bonds: dict[str, int] = {}
    bm = re.search(r"bonds\s*=\s*(\{[^}]*\})", text)
    if bm:
        bonds = {str(k): int(v) for k, v in ast.literal_eval(bm.group(1)).items()}

    def _log(name: str) -> str | None:
        m = re.search(rf"{name}\s*=\s*Log\(\s*['\"]([^'\"]+)['\"]", text)
        return m.group(1) if m else None

    scan_logs = re.findall(r"scanLog\s*=\s*Log\(\s*['\"]([^'\"]+)['\"]", text)

    return DataFile(
        bonds=bonds,
        external_symmetry=(
            int(_first(r"externalSymmetry\s*=\s*(\d+)", text) or 0) or None
        ),
        spin_multiplicity=(
            int(_first(r"spinMultiplicity\s*=\s*(\d+)", text) or 0) or None
        ),
        optical_isomers=(
            int(_first(r"opticalIsomers\s*=\s*(\d+)", text) or 0) or None
        ),
        energy_log=_log("energy"),
        geometry_log=_log("geometry"),
        frequencies_log=_log("frequencies"),
        scan_logs=list(scan_logs),
    )


def resolve_log_path(embedded_path: str, run_dir: Path, *, data_root: Path | None = None) -> Path:
    """Resolve an embedded ``Log('/home/.../Data/<x>/<f>')`` path onto disk.

    Gotcha #3: the embedded paths point at the author's home directory. We
    re-root them at the run's data directory by keeping the tail after the
    innermost directory named ``Data``/``data``, ``data_<tag>`` or
    ``Data-<tag>``, else only the file name. Both the capitalised ``Data``
    (older runs) and lowercase ``data`` (newer runs) layouts are honoured:
    whichever directory actually exists under ``run_dir`` is used as the root.
    With ``data_root``, a file not found under the run's data directory is looked for under it, with the same
    containment guard.
    """
    return _resolve_log(embedded_path, run_dir, data_root)[1]


_DATA_DIRECTORY = re.compile(r"data([_-].*)?", re.IGNORECASE)


def named_data_directory(embedded_path: str) -> str | None:
    """The innermost ``Data``/``data``/``data_<tag>``/``Data-<tag>`` directory an embedded path names, if any."""
    named = [part for part in embedded_path.split("/")[:-1] if _DATA_DIRECTORY.fullmatch(part)]
    return named[-1] if named else None


def _resolve_log(embedded_path: str, run_dir: Path, data_root: Path | None) -> tuple[Path, Path]:
    """The directory a log's tail is rooted at, and the log's path under it."""
    parts = embedded_path.split("/")
    named = [i for i, part in enumerate(parts[:-1]) if _DATA_DIRECTORY.fullmatch(part)]
    tail = "/".join(parts[named[-1] + 1:]) if named else Path(embedded_path).name
    # Prefer whichever data directory exists on disk (Data then data); default
    # to capitalised ``Data`` so behaviour is unchanged for the common layout.
    run_root = _data_root(run_dir)
    in_run = _inside(run_root, (run_root / tail).resolve())
    if data_root is None or in_run.exists():
        return run_root, in_run
    extra_root = Path(data_root).resolve()
    in_extra = _inside(extra_root, (extra_root / tail).resolve())
    return (extra_root, in_extra) if in_extra.exists() else (run_root, in_run)


def _data_root(run_dir: Path) -> Path:
    data_root = (run_dir / "Data").resolve()
    if not data_root.exists():
        lowercase_root = (run_dir / "data").resolve()
        if lowercase_root.exists():
            data_root = lowercase_root
    return data_root


def _inside(data_root: Path, resolved: Path) -> Path:
    # Containment guard: a crafted ``..`` tail or a symlink must not escape the data root.
    if data_root not in resolved.parents and resolved != data_root:
        raise ValueError(
            f"Resolved Log() path {resolved} escapes the run data directory "
            f"{data_root}; refusing to read."
        )
    return resolved


_IRC_LOG_NAME = re.compile(r"irc([_-][^/]*)?\.(out|log)", re.IGNORECASE)


def find_irc_logs(
    frequencies_log: str,
    run_dir: Path,
    *,
    other_frequency_logs: Iterable[str] = (),
    data_root: Path | None = None,
) -> tuple[list[Path], str | None]:
    """IRC logs staged in a transition state's data directory, sorted by name, and why none were looked for.

    That directory is the one holding its frequency log; a log is ``irc.out`` or ``irc_<tag>.out`` (``.log`` too).
    Each is held to the same containment guard as :func:`resolve_log_path`. A frequency log directly in the data
    root, or in a directory that holds another transition state's frequency log (``other_frequency_logs``), has no
    directory of its own, so nothing is taken from it and the reason is returned.
    """
    root, frequencies_path = _resolve_log(frequencies_log, run_dir, data_root)
    ts_dir = frequencies_path.parent
    if ts_dir == root:
        return [], "its frequency log is in the data root, shared by every transition state"
    if any(resolve_log_path(other, run_dir, data_root=data_root).parent == ts_dir for other in other_frequency_logs):
        return [], "its frequency log's directory also holds another transition state's frequency log"
    if not ts_dir.is_dir():
        return [], None
    logs = []
    for candidate in sorted(ts_dir.iterdir()):
        if _IRC_LOG_NAME.fullmatch(candidate.name):
            _inside(root, candidate.resolve())
            if candidate.is_file():
                logs.append(candidate)
    return logs, None


@dataclass(frozen=True)
class IrcLogLevel:
    """What an IRC log states about itself: the program, its version, and the method, basis and spin of its route."""

    software: str
    software_version: str
    method: str
    basis: str
    spin_treatment: str | None = None


_IRC_KEYWORD = re.compile(r"\birc\b", re.IGNORECASE)


def split_spin_prefix(method: str) -> tuple[str, str | None]:
    """``("ub2plypd3")`` -> ``("b2plypd3", "unrestricted")``; a bare or not-prefixed method is returned as it is.

    A ``ro`` / ``r`` / ``u`` prefix is a spin treatment only when what is left is a known method and the whole is not
    one that merely starts that way (``RPBE``), as :func:`app.services.parameter_reconciliation._method_keys` reads it.
    """
    from tckdb_schemas.method_families import CLASSIFICATION, SPIN_PREFIXES
    from tckdb_schemas.method_names import method_identity_key

    from app.services.parameter_reconciliation import _NOT_SPIN_PREFIXED

    key = method_identity_key(method)
    if key in _NOT_SPIN_PREFIXED:
        return method, None
    spin = {"ro": "restricted_open", "r": "restricted", "u": "unrestricted"}
    for prefix in SPIN_PREFIXES:
        if key.startswith(prefix) and method_identity_key(method[len(prefix) :]) in CLASSIFICATION:
            return method[len(prefix) :], spin[prefix]
    return method, None


def read_irc_log_level(text: str) -> tuple[IrcLogLevel | None, str | None]:
    """Read a Gaussian IRC log's program, version, method, basis and spin from the log itself.

    Returns ``(level, None)``, or ``(None, reason)`` when the log does not state all four: another program, no
    version banner, no ``irc`` route, an ``irc`` route without ``method/basis`` (Gaussian would run it at its default
    level, which the log does not name), or IRC routes at different levels. A spin prefix on the method
    (``ub2plypd3``) is split off as ``spin_treatment``. Nothing is taken from the transition state's other
    calculations. Imports the backend's Gaussian parser.
    """
    from tckdb_schemas.ess_software_detection import detect_software_from_text

    from app.services import gaussian_parameter_parser as gaussian

    program = detect_software_from_text(text)
    if program != "gaussian":
        return None, f"program not read (only Gaussian IRC logs are; found {program or 'none recognised'})"
    banner = gaussian.parse_software_version(text)
    if not banner:
        return None, "no Gaussian version banner"
    routes = [route for route in gaussian.all_route_texts(text) if _IRC_KEYWORD.search(route)]
    if not routes:
        return None, "no irc route"
    levels = [gaussian.parse_method_basis(route) for route in routes]
    if not all(levels):
        return None, "an irc route states no method/basis"
    found: dict[tuple[str, str, str | None], tuple[str, str, str | None]] = {}
    for level in levels:
        method, spin = split_spin_prefix(level["method"])
        found.setdefault((method.lower(), level["basis"].lower(), spin), (method, level["basis"], spin))
    if len(found) > 1:
        return None, "irc routes state different levels"
    method, basis, spin = next(iter(found.values()))
    return IrcLogLevel("Gaussian", banner["version"], method, basis, spin), None


# ---------------------------------------------------------------------------
# supporting_information.csv  (NEW)
# ---------------------------------------------------------------------------


@dataclass
class SupportingInfo:
    label: str
    symmetry_number: int | None
    optical_isomers: int | None
    point_group: str | None
    rotational_constants_cm_inv: list[float]
    frequencies_cm_inv: list[float]   # imaginary entries stored negative
    n_imag: int
    electronic_energy_j_mol: float | None
    e0_zpe_j_mol: float | None
    e0_corrected_j_mol: float | None
    xyz_text: str | None
    t1_diagnostic: float | None
    d1_diagnostic: float | None


def _parse_freq_token(tok: str) -> float | None:
    tok = tok.strip()
    if not tok or tok == "-":
        return None
    if tok.endswith("i"):
        return -float(tok[:-1])
    return float(tok)


def _parse_csv_xyz(raw: str) -> str | None:
    """Convert the CSV coordinate string into an XYZ text block."""
    raw = raw.strip()
    if not raw or raw == "-":
        return None
    atoms = [a.strip() for a in raw.split(",") if a.strip()]
    lines = []
    for a in atoms:
        parts = a.split()
        if len(parts) != 4:
            return None
        sym, x, y, z = parts
        lines.append(f"{sym} {x} {y} {z}")
    return f"{len(lines)}\n\n" + "\n".join(lines)


def _csv_num(row: dict[str, str], key: str) -> float | None:
    """Read ``key`` from a supporting-information CSV row as a float."""
    v = (row.get(key) or "").strip()
    if not v or v == "-":
        return None
    return float(v)


def _csv_int(row: dict[str, str], key: str) -> int | None:
    """Read ``key`` from a supporting-information CSV row as an int."""
    v = _csv_num(row, key)
    return int(v) if v is not None else None


def parse_supporting_information(path: Path) -> dict[str, SupportingInfo]:
    """Parse ``supporting_information.csv`` into a label -> SupportingInfo map."""
    out: dict[str, SupportingInfo] = {}
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            label = (row.get("Label") or "").strip()
            if not label:
                continue

            freqs_raw = (
                row.get("Calculated Frequencies (unscaled and prior to "
                        "projection, cm^-1)") or ""
            )
            freqs = [
                f for f in (_parse_freq_token(t) for t in freqs_raw.split(","))
                if f is not None
            ]
            n_imag = sum(1 for f in freqs if f < 0)

            rot_raw = (row.get("Rotational constant (cm-1)") or "").strip()
            rot = [
                float(t) for t in rot_raw.split(",")
                if t.strip() and t.strip() != "-"
            ] if rot_raw and rot_raw != "-" else []

            out[label] = SupportingInfo(
                label=label,
                symmetry_number=_csv_int(row, "Symmetry Number"),
                optical_isomers=_csv_int(row, "Number of optical isomers"),
                point_group=((row.get("Symmetry Group") or "").strip() or None),
                rotational_constants_cm_inv=rot,
                frequencies_cm_inv=freqs,
                n_imag=n_imag,
                electronic_energy_j_mol=_csv_num(
                    row, "Electronic energy (J/mol)"
                ),
                e0_zpe_j_mol=_csv_num(
                    row, "E0 (electronic energy + ZPE, J/mol)"
                ),
                e0_corrected_j_mol=_csv_num(
                    row, "E0 with atom and bond corrections (J/mol)"
                ),
                xyz_text=_parse_csv_xyz(
                    row.get("Atom XYZ coordinates (angstrom)") or ""
                ),
                t1_diagnostic=_csv_num(row, "T1 diagnostic"),
                d1_diagnostic=_csv_num(row, "D1 diagnostic"),
            )
    return out

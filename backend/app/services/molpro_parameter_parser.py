"""Parse Molpro log files to extract execution parameters and SP energy.

Pure-function parser: takes text, returns structured dicts compatible with
the :class:`CalculationParameter` model.  **No DB dependency** — mirrors
:mod:`app.services.orca_parameter_parser` and
:mod:`app.services.gaussian_parameter_parser`.

Molpro echoes its input deck near the top of the ``.out`` log (between the
``Variables initialized`` and ``Commands initialized`` banners), so the deck
is recovered from that echo.  Three method families are supported, matching the
real fixtures in ``tests/fixtures/molpro/``:

* **CCSD(T)-F12 / cc-pVTZ-F12** (closed-shell ``ccsd(t)-f12`` and open-shell
  ``uccsd(t)-f12``).  SP energy is F12a or F12b as the declared method names it,
  else by the F12a/F12b-by-basis convention.
* **MRCI and MRCI-F12** (a ``{rhf}`` → ``{casscf}`` → ``{mrci}`` chain).
  SP energy is the line the declared method names (``+Q``: Davidson, relaxed
  reference); nothing is read without a declared method.
* **Plain CCSD(T)** (``ccsd(t)`` and ``uccsd(t)``).  SP energy is the one
  ``!CCSD(T) total energy`` / ``!RHF-UCCSD(T) energy`` line of a single-geometry job.

Deck settings read: ``memory`` and ``maxit`` (requested, canonical) and ``gprint`` (requested, a raw row in the
``output`` section with no canonical key: it lists print options, not a verbosity tier). Log lines read as used:
the core treatment and the SCF level shifts (reported).

Parse only what appears in these real jobs — the canonical vocabulary grows
from observed outputs, never from the Molpro manual.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from app.chemistry.method_names import method_identity_key
from app.parser_registry import PARSERS

PARSER = PARSERS.get("molpro_parameters")


# ---------------------------------------------------------------------------
# Minimal element → atomic-number table (for MRCI positional-wf charge
# derivation).  Kept local so the parser stays free of chemistry-package
# and DB imports, matching the ORCA parser's self-contained style.
# ---------------------------------------------------------------------------

_SYMBOL_TO_Z: dict[str, int] = {
    "H": 1, "He": 2, "Li": 3, "Be": 4, "B": 5, "C": 6, "N": 7, "O": 8,
    "F": 9, "Ne": 10, "Na": 11, "Mg": 12, "Al": 13, "Si": 14, "P": 15,
    "S": 16, "Cl": 17, "Ar": 18, "K": 19, "Ca": 20, "Sc": 21, "Ti": 22,
    "V": 23, "Cr": 24, "Mn": 25, "Fe": 26, "Co": 27, "Ni": 28, "Cu": 29,
    "Zn": 30, "Ga": 31, "Ge": 32, "As": 33, "Se": 34, "Br": 35, "Kr": 36,
    "I": 53,
}


# ---------------------------------------------------------------------------
# Input-deck echo extraction
# ---------------------------------------------------------------------------

_ECHO_START = re.compile(r"Variables initialized", re.IGNORECASE)
_ECHO_END = re.compile(r"Commands initialized", re.IGNORECASE)


def _extract_deck_lines(text: str) -> list[str]:
    """Return the echoed Molpro input-deck lines.

    Molpro echoes the deck between ``Variables initialized`` and
    ``Commands initialized``.  When those markers are absent (e.g. a raw
    ``.in`` uploaded directly) the whole text is treated as the deck.
    """
    lines = text.splitlines()
    start = end = None
    for i, line in enumerate(lines):
        if start is None and _ECHO_START.search(line):
            start = i + 1
            continue
        if start is not None and _ECHO_END.search(line):
            end = i
            break
    if start is not None and end is not None and end > start:
        return [ln.strip() for ln in lines[start:end]]
    # Fallback: no echo markers — treat the full text as the deck.
    return [ln.strip() for ln in lines]


# ---------------------------------------------------------------------------
# Value-type guessing
# ---------------------------------------------------------------------------


def _guess_value_type(val: str) -> str:
    """Heuristic type hint for a raw value string."""
    if val.lower() in ("true", "false", "on", "off", "yes", "no"):
        return "bool"
    try:
        int(val)
        return "int"
    except ValueError:
        pass
    try:
        float(val)
        return "float"
    except ValueError:
        pass
    return "string"


# ---------------------------------------------------------------------------
# Method family detection
# ---------------------------------------------------------------------------

_CCSD_LINE = re.compile(r"\bu?ccsd\(t\)-f12\b", re.IGNORECASE)
_PLAIN_CCSD_T_COMMANDS = frozenset({"ccsd(t)", "uccsd(t)"})
_MRCI_F12_LINE = re.compile(r"\bmrci-f12\b", re.IGNORECASE)
_MRCI_LINE = re.compile(r"\{?\s*mrci\b", re.IGNORECASE)


def _non_comment_deck_lines(deck_lines: list[str]) -> list[str]:
    """Drop Molpro comment/title lines from a deck.

    Molpro comment and title lines start with ``*`` (the deck title is
    ``***,<name>``).  These must never feed method/basis classification —
    a title like ``***,CH4 vs mrci benchmark`` would otherwise poison the
    family detection and silently drop a genuine CCSD(T)-F12 energy.
    """
    return [ln for ln in deck_lines if not ln.lstrip().startswith("*")]


def _detect_method_family(deck_lines: list[str]) -> str:
    """Classify the deck's top correlation method.

    Returns one of ``"mrci_f12"``, ``"mrci"``, ``"ccsd_f12"``, ``"ccsd_t"`` or
    ``"unknown"``.  ``mrci-f12`` is checked first so it is never confused
    with plain ``mrci``.  Comment/title lines are excluded so a title
    string can never poison the classification.
    """
    joined = "\n".join(_non_comment_deck_lines(deck_lines))
    if _MRCI_F12_LINE.search(joined):
        return "mrci_f12"
    if _MRCI_LINE.search(joined):
        return "mrci"
    if _CCSD_LINE.search(joined):
        return "ccsd_f12"
    if any(command in _PLAIN_CCSD_T_COMMANDS for command, _ in _statements(deck_lines)):
        return "ccsd_t"
    return "unknown"


# ---------------------------------------------------------------------------
# Method / basis extraction
# ---------------------------------------------------------------------------

_BASIS_RE = re.compile(r"^basis\s*=\s*(\S+?);?\s*$", re.IGNORECASE)
_REFERENCE_METHODS = ("rhf", "hf", "casscf", "multi")


def parse_method_basis(text: str) -> dict | None:
    """Extract method, basis and reference chain from the deck echo.

    Returns a dict shaped like the ORCA parser's
    (``method``/``basis``/``aux_basis``/``cabs_basis``) plus a
    ``reference_methods`` list for multireference (MRCI) chains.
    """
    deck_lines = _extract_deck_lines(text)

    basis: str | None = None
    for line in deck_lines:
        m = _BASIS_RE.match(line)
        if m:
            basis = m.group(1)
            break

    family = _detect_method_family(deck_lines)
    method: str | None = None
    references: list[str] = []

    for line in deck_lines:
        low = line.lower().lstrip("{").strip()
        token = low.rstrip(";").strip()
        # Correlation method (primary)
        cm = _CCSD_LINE.search(line)
        if cm:
            method = cm.group(0).lower()
            continue
        if family in ("mrci", "mrci_f12") and token in ("mrci", "mrci-f12"):
            method = token
            continue
        # Reference steps in a multireference chain
        if family in ("mrci", "mrci_f12") and token in _REFERENCE_METHODS:
            ref = token
            if ref not in references:
                references.append(ref)

    if method is None and family in ("mrci", "mrci_f12"):
        method = "mrci-f12" if family == "mrci_f12" else "mrci"

    if method is None and basis is None:
        return None

    return {
        "method": method,
        "basis": basis,
        "aux_basis": None,
        "cabs_basis": None,
        "reference_methods": references or None,
    }


# ---------------------------------------------------------------------------
# Charge / multiplicity  (handles both wf syntaxes)
# ---------------------------------------------------------------------------

# Keyword form (CCSD(T)-F12 decks):  wf,spin=0,charge=0
_WF_KEYWORD_RE = re.compile(r"\bwf\b[^\n]*", re.IGNORECASE)
_WF_SPIN_KW = re.compile(r"spin\s*=\s*(-?\d+)", re.IGNORECASE)
_WF_CHARGE_KW = re.compile(r"charge\s*=\s*(-?\d+)", re.IGNORECASE)
# Positional form (MRCI decks):  wf,18,1,0   (nelec, sym, spin)
_WF_POSITIONAL_RE = re.compile(
    r"\bwf\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(-?\d+)", re.IGNORECASE
)

_GEOM_START = re.compile(r"geometry\s*=\s*\{", re.IGNORECASE)


def _sum_atomic_numbers(deck_lines: list[str]) -> int | None:
    """Sum atomic numbers of the atoms in the echoed geometry block."""
    total = 0
    found = False
    in_geom = False
    for line in deck_lines:
        if not in_geom:
            if _GEOM_START.search(line):
                in_geom = True
            continue
        atom_part = line.split("}")[0] if "}" in line else line
        parts = atom_part.split()
        if parts:
            sym = parts[0].strip().capitalize()
            z = _SYMBOL_TO_Z.get(sym)
            if z is not None and len(parts) >= 4:
                total += z
                found = True
        if "}" in line:
            break
    return total if found else None


def parse_charge_multiplicity(text: str) -> dict | None:
    """Extract charge and multiplicity from the ``wf`` directive.

    Supports both Molpro ``wf`` syntaxes:

    * **Keyword** (CCSD(T)-F12 decks): ``wf,spin=<2S>,charge=<q>`` — charge
      is read directly.
    * **Positional** (MRCI decks): ``wf,<nelec>,<sym>,<2S>`` — charge is
      derived as ``sum(atomic_numbers) - nelec`` from the echoed geometry.

    In both cases Molpro ``spin`` is ``2S`` (unpaired electrons), so
    ``multiplicity = spin + 1``.  Returns ``None`` if no ``wf`` line found.
    """
    found = parse_all_charge_multiplicity(text)
    if not found:
        return None
    # Return the historical two-key shape: ``charge_is_declared`` is an
    # extra signal for the reconciliation path only and must not leak into
    # the parameter-extraction payload this function has always produced.
    first = found[0]
    return {"charge": first["charge"], "multiplicity": first["multiplicity"]}


def parse_all_charge_multiplicity(text: str) -> list[dict]:
    """Return one entry per ``wf`` directive in the deck, in deck order.

    :func:`parse_charge_multiplicity` reports only the first directive,
    which is the right answer for parameter extraction. A multi-state MRCI
    deck carries several ``wf`` lines that may declare different spins, so
    a caller cross-checking the declared multiplicity against the log needs
    all of them and requires agreement before trusting the value — see
    :mod:`app.services.charge_multiplicity_reconciliation`.

    Each entry additionally carries ``charge_is_declared``: ``True`` only
    when the deck stated the charge outright. In the keyword form an
    omitted ``charge=`` falls back to Molpro's neutral default and in the
    positional form the charge is *derived* from the echoed geometry, so
    neither is a value the log actually declared. The reconciliation path
    treats those as unknown rather than inferring, while
    ``parse_charge_multiplicity``'s long-standing ``charge`` value is
    unchanged for parameter extraction.
    """
    deck_lines = _extract_deck_lines(text)
    found: list[dict] = []

    for line in _deck_text(deck_lines).split("\n"):
        if not _WF_KEYWORD_RE.search(line):
            continue

        spin_m = _WF_SPIN_KW.search(line)
        charge_m = _WF_CHARGE_KW.search(line)
        if spin_m is not None:
            # Keyword form
            spin = int(spin_m.group(1))
            charge = int(charge_m.group(1)) if charge_m else 0
            found.append({
                "charge": charge,
                "multiplicity": spin + 1,
                "charge_is_declared": charge_m is not None,
            })
            continue

        pos_m = _WF_POSITIONAL_RE.search(line)
        if pos_m is not None:
            # Positional form: nelec, sym, spin
            nelec = int(pos_m.group(1))
            spin = int(pos_m.group(3))
            z_sum = _sum_atomic_numbers(deck_lines)
            charge = (z_sum - nelec) if z_sum is not None else None
            found.append({
                "charge": charge,
                "multiplicity": spin + 1,
                "charge_is_declared": False,
            })

    return found


# ---------------------------------------------------------------------------
# Software version
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r"Version\s+(\d+\.\d+(?:\.\d+)?)\s+linked", re.IGNORECASE)


def parse_software_version(text: str) -> dict | None:
    """Extract the Molpro version, e.g. ``Version 2026.1 linked ...``."""
    m = _VERSION_RE.search(text)
    if m:
        return {
            "name": "molpro",
            "version": m.group(1),
            "build": None,
            "release_date_raw": None,
        }
    return None


# ---------------------------------------------------------------------------
# Execution-parameter extraction (deck)
# ---------------------------------------------------------------------------

# memory,Total=5250,m;   or   memory,752,m;
_MEMORY_RE = re.compile(
    r"^memory\s*,\s*(?:total\s*=\s*)?(\d+)\s*,\s*([a-zA-Z]+)", re.IGNORECASE
)
# maxit,999;   (SCF max iterations)
_MAXIT_RE = re.compile(r"^maxit\s*,\s*(\d+)", re.IGNORECASE)
# gprint,orbitals;   (print options)
_GPRINT_RE = re.compile(r"^gprint\s*,\s*([^;!]*?)\s*(?:;|!|$)", re.IGNORECASE)

#: Molpro memory unit letter → recorded unit tag.  ``m`` is mega-*words*
#: (8 bytes/word), NOT megabytes — so it maps to ``memory.raw`` (a
#: unit-tagged string), never the MB-specific ``memory.maxcore_mb``.
_MEMORY_UNIT = {"m": "MW", "k": "kW", "g": "GW"}

# F12 explicit-correlation ansatz (output body), e.g.
#   Using MP2-F12 with ansatz 3C(FIX)
#   F12a corrections for ansatz F12/3C(FIX) added to CCSD energy
_ANSATZ_RE = re.compile(
    r"ansatz\s+(?:F12/)?(\d\*?[A-Z]\([A-Z,]+\))", re.IGNORECASE
)


def _parse_deck_parameters(deck_lines: list[str], family: str) -> list[dict]:
    """Extract execution parameters from the echoed deck."""
    params: list[dict] = []
    for line in deck_lines:
        mem = _MEMORY_RE.match(line)
        if mem:
            unit = _MEMORY_UNIT.get(mem.group(2).lower(), mem.group(2))
            params.append({
                "raw_key": "memory",
                "canonical_key": "memory.raw",
                "raw_value": mem.group(1),
                "canonical_value": mem.group(1),
                "section": "resource",
                "value_type": "int",
                "unit": unit,
            })
            continue
        maxit = _MAXIT_RE.match(line)
        if maxit:
            params.append({
                "raw_key": "maxit",
                "canonical_key": "scf.max_cycles",
                "raw_value": maxit.group(1),
                "canonical_value": maxit.group(1),
                "section": "scf",
                "value_type": "int",
            })
            continue
        gprint = _GPRINT_RE.match(line)
        if gprint and gprint.group(1):
            # A print-option list, not a verbosity tier: kept as a raw row with no canonical key.
            params.append({
                "raw_key": "gprint",
                "canonical_key": None,
                "raw_value": gprint.group(1),
                "canonical_value": None,
                "section": "output",
                "value_type": "string",
            })
    return params


def _parse_f12_ansatz(text: str) -> list[dict]:
    """Extract the F12 explicit-correlation ansatz from the output body.

    Emitted as a single ``f12.ansatz`` parameter (e.g. ``3C(FIX)``).  This
    is a genuinely new, observed canonical key seeded alongside the parser.
    """
    m = _ANSATZ_RE.search(text)
    if not m:
        return []
    ansatz = m.group(1).upper()
    return [{
        "raw_key": "ansatz",
        "canonical_key": "f12.ansatz",
        "raw_value": ansatz,
        "canonical_value": ansatz,
        "section": "f12",
        "value_type": "string",
    }]


# ---------------------------------------------------------------------------
# Single-point electronic energy  (F12a/F12b-by-basis convention, Hartree)
# ---------------------------------------------------------------------------


def _detect_f12_ansatz_choice(text: str) -> str:
    """Return ``"a"`` or ``"b"`` for the F12a/F12b energy selection.

    ``vtz``/``vdz`` basis → F12a; ``vqz``/``v5z``/… → F12b.
    Defaults to F12a when the basis is absent/ambiguous (the cc-pVTZ-F12
    case).

    The scan is scoped to the deck's ``basis=`` directive only — never the
    whole log — so a stray ``vqz`` token elsewhere in the output body (a
    ``gprint,basis`` library echo, an auxiliary-basis line, etc.) cannot
    silently flip a genuine cc-pVTZ-F12 job to F12b and return the wrong
    energy.
    """
    basis = ""
    for line in _extract_deck_lines(text):
        m = _BASIS_RE.match(line)
        if m:
            basis = m.group(1).lower()
            break
    if any(hb in basis for hb in ("vqz", "v5z", "v6z", "v7z", "v8z")):
        return "b"
    return "a"


def _f12_convention(text: str, declared: set[str]) -> str:
    """``"a"`` or ``"b"``: the one convention the declared method's forms name, else the one the basis selects."""
    named = {key[-1] for key in declared if key.endswith(("-f12a", "-f12b"))}
    return named.pop() if len(named) == 1 else _detect_f12_ansatz_choice(text)


def _parse_ccsd_f12_energy(text: str, want: str) -> float | None:
    """Extract the CCSD(T)-F12a/F12b total energy (Hartree).

    Handles both real fixture formats:

    * **Closed-shell**: ``!CCSD(T)-F12a total energy   <E>`` /
      ``!CCSD(T)-F12b total energy   <E>`` — the label itself carries the
      ansatz tag.
    * **Open-shell**: ``!RHF-UCCSD(T)-F12 energy   <E>`` appears twice with
      no ``a``/``b`` in the label; the F12a block precedes the F12b block,
      so the surrounding ``...-F12a``/``...-F12b`` markers disambiguate.

    A single forward scan tracks the "current" ansatz from any ``F12a`` /
    ``F12b`` marker and assigns each ``!...CCSD(T)... energy`` line to it.
    Returns the last value seen for the requested ansatz.
    """
    current: str | None = None
    candidate: dict[str, float] = {}
    for raw in text.splitlines():
        low = raw.lower()
        # F12b is checked first: the block-transition line
        # "F12b corrections ... added to CCSD(T)-F12a energy" contains both
        # tags but means we are entering the F12b block.
        if "f12b" in low:
            current = "b"
        elif "f12a" in low:
            current = "a"
        stripped = raw.strip()
        if (
            stripped.startswith("!")
            and "ccsd(t)" in low
            and "energy" in low
            and current is not None
        ):
            try:
                candidate[current] = float(stripped.split()[-1])
            except (ValueError, IndexError):
                continue
    return candidate.get(want)


_NUMBER = r"(-?\d+\.\d+)"
_DAVIDSON_RELAXED = re.compile(
    rf"^\s*Cluster corrected energies\s+{_NUMBER}\s+\(Davidson,\s*relaxed reference\)\s*$", re.MULTILINE
)
_MRCI_STATE_ENERGY = re.compile(rf"^\s*!MRCI STATE\s+\d+\.\d+\s+Energy\s+{_NUMBER}\s*$", re.MULTILINE)
_MRCI_RESULT = re.compile(rf"^\s*MRCI/\S+ energy=\s*{_NUMBER}\s*$", re.MULTILINE)
_MRCI_F12_RESULT = re.compile(rf"^\s*MRCI-F12/\S+ energy=\s*{_NUMBER}\s*$", re.MULTILINE)
_SINGLES_CORRECTED = re.compile(
    rf"^\s*Singles corrected total energy for state\s+\d+\s+{_NUMBER}\s*$", re.MULTILINE
)
#: The method key of a Davidson-corrected multireference CI name and the form the declared-method lines below use.
_MRCI_DAVIDSON_FORM = {"mrci+davidson": "mrci+q", "mrci-f12+davidson": "mrci-f12+q"}
#: Declared multireference CI methods (canonical) and the printed line each one's energy is.
_MRCI_DECLARED_LINE = {
    "mrci": {"mrci": "total", "mrci+q": "davidson"},
    "mrci_f12": {"mrci-f12": "f12_total", "mrci-f12+q": "davidson"},
}


def canonical_declared_method(method: str) -> str:
    """``mrci``, ``mrci+q``, ``mrci-f12`` or ``mrci-f12+q`` for a declared spelling of one; else the method's key.

    The spellings that are one method are the ones the level-of-theory key groups
    (``tckdb_schemas.method_names``); this function reads that key and only renames its Davidson forms.
    """
    key = method_identity_key(method)
    return _MRCI_DAVIDSON_FORM.get(key, key)


def _declared_forms(declared_method: str | Iterable[str] | None) -> set[str]:
    """The canonical forms of the declared method, given as one name or as every form it is compared under."""
    if declared_method is None:
        return set()
    names = [declared_method] if isinstance(declared_method, str) else declared_method
    return {canonical_declared_method(name) for name in names}


def _only(values: list[str]) -> float | None:
    return float(values[0]) if len(values) == 1 else None


def _parse_mrci_energy(text: str, family: str, declared: set[str]) -> float | None:
    """The multireference CI energy (Hartree) the declared method names; ``None`` without a declaration.

    * ``MRCI``: the ``MRCI/<basis> energy=`` result line, which is the ``!MRCI STATE`` energy when that is printed.
    * ``MRCI+Q``, ``MRCI-F12+Q``: ``Cluster corrected energies ... (Davidson, relaxed reference)``, the value the
      program keeps as its Davidson energy.
    * ``MRCI-F12``: the ``MRCI-F12/<basis> energy=`` result line, which is the singles-corrected total.

    Each line must be printed once, so a multi-state job is not read.
    """
    lines = {_MRCI_DECLARED_LINE[family][key] for key in declared if key in _MRCI_DECLARED_LINE[family]}
    line = lines.pop() if len(lines) == 1 else None
    if line == "davidson":
        return _only(_DAVIDSON_RELAXED.findall(text))
    if line == "total":
        result = _only(_MRCI_RESULT.findall(text))
        states = [float(value) for value in _MRCI_STATE_ENERGY.findall(text)]
        if result is None or len(states) > 1 or any(abs(result - state) > 1.0e-9 for state in states):
            return None
        return result
    if line == "f12_total":
        result = _only(_MRCI_F12_RESULT.findall(text))
        singles = _only(_SINGLES_CORRECTED.findall(text))
        if result is None or singles is None or abs(result - singles) > 1.0e-9:
            return None
        return result
    return None


_PLAIN_CCSD_T_ENERGY = re.compile(
    r"^\s*!(?:RHF-U)?CCSD\(T\) (?:total )?energy\s+(-?\d+\.\d+)\s*$", re.MULTILINE
)


def _parse_ccsd_t_energy(text: str) -> float | None:
    """The plain CCSD(T) total energy (Hartree) of a single-geometry job.

    ``None`` when the deck holds a directive that moves the geometry or one outside the tables below, or the log
    prints the energy line more than once: the line then may belong to one of several geometries.
    """
    single_geometry = (set(COMMAND_LEVELS) | _NON_METHOD_DIRECTIVES) - _GEOMETRY_MOVING_DIRECTIVES
    if any(command not in single_geometry for command, _ in _statements(_extract_deck_lines(text))):
        return None
    energies = _PLAIN_CCSD_T_ENERGY.findall(text)
    return float(energies[0]) if len(energies) == 1 else None


def parse_sp_energy(text: str, declared_method: str | Iterable[str] | None = None) -> float | None:
    """Parse the single-point electronic energy in Hartree.

    ``declared_method`` is the declared method, or every form it is compared under. A multireference CI energy is
    the line the declared method names and is not read without a declaration. A CCSD(T)-F12 energy is F12a or F12b
    as the declared method names it, else by basis; then plain CCSD(T). Nothing is read from a deck that optimises
    or runs frequencies: its log holds energies at more than one geometry. Molpro's native unit is Hartree.
    """
    deck_lines = _extract_deck_lines(text)
    if any(command in _NOT_SINGLE_POINT for command, _ in _statements(deck_lines)):
        return None
    family = _detect_method_family(deck_lines)
    declared = _declared_forms(declared_method)

    if family in ("mrci", "mrci_f12"):
        return _parse_mrci_energy(text, family, declared)
    if family == "ccsd_t":
        return _parse_ccsd_t_energy(text)
    return _parse_ccsd_f12_energy(text, _f12_convention(text, declared))


# ---------------------------------------------------------------------------
# Deck statements
# ---------------------------------------------------------------------------

#: Deck command -> the level-of-theory names its energy is deposited under. ``ccsd(t)-f12`` prints an F12a and an
#: F12b energy and its ``a``/``b`` forms only that one; ``mrci`` prints the MRCI energy and its cluster-corrected
#: (Davidson) energy. A declared multireference name is compared as ``canonical_declared_method`` gives it.
COMMAND_LEVELS: dict[str, tuple[str, ...]] = {
    "hf": ("hf",),
    "rhf": ("rhf",),
    "casscf": ("casscf",),
    "mp2": ("mp2",),
    "ccsd(t)": ("ccsd(t)",),
    "uccsd(t)": ("uccsd(t)",),
    "rccsd(t)": ("rccsd(t)",),
    "ccsd(t)-f12": ("ccsd(t)-f12", "ccsd(t)-f12a", "ccsd(t)-f12b"),
    "ccsd(t)-f12a": ("ccsd(t)-f12a", "ccsd(t)-f12"),
    "ccsd(t)-f12b": ("ccsd(t)-f12b", "ccsd(t)-f12"),
    "uccsd(t)-f12": ("uccsd(t)-f12", "uccsd(t)-f12a", "uccsd(t)-f12b"),
    "uccsd(t)-f12a": ("uccsd(t)-f12a", "uccsd(t)-f12"),
    "uccsd(t)-f12b": ("uccsd(t)-f12b", "uccsd(t)-f12"),
    "rccsd(t)-f12": ("rccsd(t)-f12", "rccsd(t)-f12a", "rccsd(t)-f12b"),
    "mrci": ("mrci", "mrci+q"),
    "mrci-f12": ("mrci-f12", "mrci-f12+q"),
}
#: Commands that may come before the command whose level the job is.
_EARLIER_STEP_COMMANDS = frozenset({"hf", "rhf", "casscf", "mp2"})
#: Deck directives that name no method. A statement outside both tables makes the level not determinable.
_NON_METHOD_DIRECTIVES = frozenset(
    {
        "memory", "geometry", "basis", "int", "maxit", "wf", "file", "gprint", "optg", "frequencies", "thermo",
        "print", "set", "gthresh", "symmetry",
    }
)
#: Directives after which the log holds energies at more than one geometry.
_GEOMETRY_MOVING_DIRECTIVES = frozenset({"optg", "frequencies"})
#: No single-point energy is read from a deck with one of these; ``freq`` is declined, not read as ``frequencies``.
_NOT_SINGLE_POINT = _GEOMETRY_MOVING_DIRECTIVES | {"freq"}
#: Molpro's short basis names and the set each stands for (manual: basis-set tutorial and the F12 chapter).
BASIS_ALIASES: dict[str, str] = {
    "vdz": "cc-pvdz",
    "vtz": "cc-pvtz",
    "vqz": "cc-pvqz",
    "avdz": "aug-cc-pvdz",
    "avtz": "aug-cc-pvtz",
    "avqz": "aug-cc-pvqz",
    "vdz-f12": "cc-pvdz-f12",
    "vtz-f12": "cc-pvtz-f12",
    "vqz-f12": "cc-pvqz-f12",
}
#: A correlation-consistent name written in full stands for itself; any other name outside the table is not compared.
_FULL_BASIS_NAME = re.compile(r"^(aug-)?cc-p")

_GEOMETRY_BLOCK = re.compile(r"geometry\s*=\s*\{([^}]*)\}", re.IGNORECASE)
_SETTING_BASIS = re.compile(r"^\s*SETTING BASIS\s*=\s*(\S+)\s*$", re.MULTILINE)


def _deck_text(deck_lines: list[str]) -> str:
    """The deck without title lines and ``!`` comments."""
    return "\n".join(line.split("!", 1)[0] for line in _non_comment_deck_lines(deck_lines))


def _statements(deck_lines: list[str]) -> list[tuple[str, str]]:
    """``(command, rest)`` per deck statement, lower-cased; the geometry block is one ``geometry`` statement."""
    deck = _GEOMETRY_BLOCK.sub("geometry;", _deck_text(deck_lines))
    statements: list[tuple[str, str]] = []
    for raw in re.split(r"[;{}\n]", deck):
        statement = raw.strip().lower()
        if not statement:
            continue
        head, _, rest = statement.partition(",")
        if "=" in head:
            head, _, value = head.partition("=")
            rest = value.strip() + ("," + rest if rest else "")
        statements.append((head.strip(), rest.strip()))
    return statements


def deck_runs_frequencies(text: str) -> bool:
    """Whether the deck the log echoes has a ``frequencies`` (or ``freq``) statement."""
    return any(command in ("frequencies", "freq") for command, _ in _statements(_extract_deck_lines(text)))


def _open_shell_variant(command: str) -> str | None:
    """``u`` or ``r`` for an unrestricted or partially spin-adapted coupled-cluster command."""
    return command[0] if command[0] in "ur" and command[1:].startswith("ccsd") else None


def _reference_spin_treatments(commands: list[str]) -> tuple[str, ...] | None:
    """The spin treatments of the SCF reference a coupled-cluster deck runs on; ``None`` when the deck states none.

    A coupled-cluster deck whose SCF step is ``hf``/``rhf``, or has no SCF card, runs on a restricted reference:
    Molpro's ``hf`` is the spin-restricted program for closed and open shells (ROHF), and ``uccsd`` and ``rccsd`` are
    the amplitude variants on it (Molpro manual, open-shell correlation methods). A deck with a ``uhf`` card is not
    determinable here, and one whose orbitals come from ``casscf`` states no such reference.
    """
    if "ccsd" not in commands[-1] or "casscf" in commands[:-1]:
        return None
    return ("restricted", "restricted_open")


def parse_level_of_theory(text: str) -> dict | None:
    """The level the deck ran, as ``{"methods", "basis", "open_shell_variant", "reference_spin_treatments"}``.

    ``None`` when not determinable. ``reference_spin_treatments`` is the SCF reference the deck allows
    (:func:`_reference_spin_treatments`).

    The level is the last method command of the deck; the commands before it may only be ``hf``, ``rhf``,
    ``casscf``, ``mp2`` or the same command again. Not determinable when a statement is in neither table above, a
    method command carries an option, no method is named, the basis is not one ``basis=<name>`` that is a full
    correlation-consistent name or a row of ``BASIS_ALIASES``, or the log's ``SETTING BASIS`` lines say otherwise.
    """
    commands: list[str] = []
    bases: set[str] = set()
    for command, rest in _statements(_extract_deck_lines(text)):
        if command == "basis":
            bases.add(rest)
        elif command in COMMAND_LEVELS:
            if rest:
                return None
            commands.append(command)
        elif command not in _NON_METHOD_DIRECTIVES:
            return None
    if not commands or len(bases) != 1:
        return None
    level = commands[-1]
    if any(command != level and command not in _EARLIER_STEP_COMMANDS for command in commands):
        return None
    (written,) = bases
    if any(set_basis.lower() != written for set_basis in _SETTING_BASIS.findall(text)):
        return None
    basis = BASIS_ALIASES.get(written) or (written if _FULL_BASIS_NAME.match(written) else None)
    if basis is None or "," in basis or "=" in basis:
        return None
    return {
        "methods": list(COMMAND_LEVELS[level]),
        "basis": basis,
        "open_shell_variant": _open_shell_variant(level),
        "reference_spin_treatments": _reference_spin_treatments(commands),
    }


# ---------------------------------------------------------------------------
# What the programs of the log state: electrons, spin, core orbitals
# ---------------------------------------------------------------------------

_NUCLEAR_CHARGE = re.compile(r"^\s*NUCLEAR CHARGE:\s+(\d+)\s*$", re.MULTILINE)
_SCF_ELECTRONS = re.compile(r"^\s*NELEC=\s*(\d+)\s+SYM=\s*\d+\s+MS2=\s*(-?\d+)\b", re.MULTILINE)
_CI_ELECTRONS = re.compile(r"^\s*Number of electrons:\s+(\d+)\s*$", re.MULTILINE)
_CI_VALENCE_ELECTRONS = re.compile(r"^\s*Number of electrons in valence space:\s+(\d+)\s*$", re.MULTILINE)
_ATOM_TABLE = re.compile(
    r"ATOMIC COORDINATES[ \t]*\n\s*NR\s+ATOM\s+CHARGE\s+X\s+Y\s+Z[ \t]*\n\s*((?:[ \t]*\d+[ \t]+\S+.*\n)+)"
)


def _atom_tables(text: str) -> list[list[tuple[str, float, float, float, float]]]:
    """Each ``ATOMIC COORDINATES`` table as ``(label, charge, x, y, z)`` rows (bohr)."""
    tables = []
    for block in _ATOM_TABLE.findall(text):
        rows = []
        for line in block.splitlines():
            parts = line.split()
            if len(parts) != 6:
                return []
            try:
                rows.append((parts[1], float(parts[2]), float(parts[3]), float(parts[4]), float(parts[5])))
            except ValueError:
                return []
        tables.append(rows)
    return tables


def _element_of(label: str) -> str:
    return re.sub(r"\d+$", "", label).capitalize()


def _deck_electrons_and_spins(text: str) -> tuple[set[int], set[int]]:
    """Every electron count and every spin (2S) the deck writes: ``wf`` cards of any step, ``spin=``, ``set,spin=``."""
    electrons: set[int] = set()
    spins: set[int] = set()
    for command, rest in _statements(_extract_deck_lines(text)):
        fields = [field.strip() for field in rest.split(",")] if rest else []
        if command == "spin" and fields and re.fullmatch(r"-?\d+", fields[0]):
            spins.add(int(fields[0]))
        if command not in ("wf", "set"):
            continue
        for position, field in enumerate(fields):
            name, _, value = field.partition("=")
            if not re.fullmatch(r"-?\d+", value if value else name):
                continue
            if value and name.strip() == "nelec":
                electrons.add(int(value))
            elif value and name.strip() == "spin":
                spins.add(int(value))
            elif not value and command == "wf" and position == 0:
                electrons.add(int(name))
            elif not value and command == "wf" and position == 2:
                spins.add(int(name))
    return electrons, spins


def electron_counts_disagree(text: str) -> bool:
    """Whether the deck's cards and the programs' printed counts name more than one electron count."""
    deck_electrons, _ = _deck_electrons_and_spins(text)
    printed = {int(n) for n, _ in _SCF_ELECTRONS.findall(text)} | {int(n) for n in _CI_ELECTRONS.findall(text)}
    return len(printed | deck_electrons) > 1


def parse_stated_charge_multiplicity(text: str) -> tuple[int | None, int | None]:
    """Charge and multiplicity from what the programs of the log print; either is ``None`` when not stated once.

    The charge is ``NUCLEAR CHARGE`` minus the electron count (``NELEC=`` of the SCF, ``Number of electrons:`` of
    the CI), read only when each is printed with one value, every electron count the deck writes is that value and
    every atom's printed charge is its atomic number. The multiplicity is ``MS2`` of the SCF plus one, when every
    spin the deck writes is that ``MS2``; the deck's one spin when no SCF prints it.
    """
    nuclear = set(_NUCLEAR_CHARGE.findall(text))
    scf = _SCF_ELECTRONS.findall(text)
    deck_electrons, deck_spins = _deck_electrons_and_spins(text)
    printed = {int(n) for n, _ in scf} | {int(n) for n in _CI_ELECTRONS.findall(text)}
    spins = {int(ms2) for _, ms2 in scf} | deck_spins
    tables = _atom_tables(text)
    all_electron_nuclei = bool(tables) and all(
        _SYMBOL_TO_Z.get(_element_of(label)) == charge for table in tables for label, charge, *_ in table
    )
    charge = None
    if len(nuclear) == 1 and len(printed) == 1 and len(printed | deck_electrons) == 1 and all_electron_nuclei:
        charge = int(nuclear.pop()) - printed.pop()
    multiplicity = spins.pop() + 1 if len(spins) == 1 else None
    return charge, multiplicity


_INNER_CORE = re.compile(r"^\s*NUMBER OF INNER CORE ORBITALS:\s+(\d+)", re.MULTILINE)
_OUTER_CORE = re.compile(r"^\s*NUMBER OF OUTER CORE ORBITALS:\s+(\d+)", re.MULTILINE)
_CORRELATED_CORE = re.compile(r"^\s*Number of core orbitals:\s+(\d+)", re.MULTILINE)
_CLOSED_SHELL = re.compile(r"^\s*Number of closed-shell orbitals:\s+(\d+)", re.MULTILINE)
_ACTIVE = re.compile(r"^\s*Number of active\s+orbitals:\s+(\d+)", re.MULTILINE)
_PROGRAM = re.compile(r"PROGRAM \* (\S+)")
#: Programs whose block states the orbitals a correlated method left out, and how an all-electron block is known:
#: the CI programs print the electrons of the valence space, the others the orbitals that hold the electrons.
_CORRELATED_PROGRAMS = {"CCSD": "orbitals", "MP2": "orbitals", "RMP2": "orbitals", "CI": "electrons", "MRCI-F12": "electrons"}
_OTHER_PROGRAMS = frozenset({"SEWARD", "RHF-SCF", "MULTI", "OPT", "FREQUENCIES", "HESSIAN"})


def _block_core(block: str, accounting: str, available: int, electrons: int | None) -> str | None:
    """``frozen_core`` or ``all_electron`` for one correlated program block; ``None`` when it does not say.

    The program prints no core line when it freezes nothing, so a block without one is all-electron only when
    its own counts hold every electron.
    """
    core = {int(n) for n in _CORRELATED_CORE.findall(block)}
    if core:
        return "frozen_core" if core == {available} else None
    if accounting == "electrons":
        total = set(_CI_ELECTRONS.findall(block))
        return "all_electron" if len(total) == 1 and total == set(_CI_VALENCE_ELECTRONS.findall(block)) else None
    closed = {int(n) for n in _CLOSED_SHELL.findall(block)}
    active = {int(n) for n in _ACTIVE.findall(block)}
    if len(closed) != 1 or len(active) > 1 or electrons is None:
        return None
    return "all_electron" if 2 * closed.pop() + sum(active) == electrons else None


def parse_reported_parameters(text: str) -> list[dict]:
    """Settings the log prints as used: whether the correlated programs froze the core orbitals.

    One row when every correlated program block of the log states the same treatment: ``frozen_core`` when each
    froze all the core orbitals the integral program counted, ``all_electron`` when each froze none. No row for a
    partial core, a molecule with no core, a block that does not say, or a program outside the tables above.
    """
    inner = {int(n) for n in _INNER_CORE.findall(text)}
    outer = {int(n) for n in _OUTER_CORE.findall(text)}
    if len(inner) != 1 or len(outer) != 1:
        return []
    available = inner.pop() + outer.pop()
    if available == 0:
        return []
    scf_electrons = {int(n) for n, _ in _SCF_ELECTRONS.findall(text)}
    electrons = scf_electrons.pop() if len(scf_electrons) == 1 else None
    headers = list(_PROGRAM.finditer(text))
    treatments: set[str | None] = set()
    for header, following in zip(headers, [*headers[1:], None], strict=True):
        name = header.group(1)
        if name in _OTHER_PROGRAMS:
            continue
        if name not in _CORRELATED_PROGRAMS:
            return []
        block = text[header.end() : following.start() if following else len(text)]
        treatments.add(_block_core(block, _CORRELATED_PROGRAMS[name], available, electrons))
    if len(treatments) != 1 or None in treatments:
        return []
    (value,) = treatments
    return [{
        "raw_key": "Number of core orbitals",
        "raw_value": str(available if value == "frozen_core" else 0),
        "canonical_key": "core.frozen",
        "canonical_value": value,
        "section": "method",
        "value_type": "enum",
        "statement_kind": "reported",
    }]


_LEVEL_SHIFTS = re.compile(r"^\s*level shifts:\s*((?:-?\d+\.\d+\s*\(\w+\)\s*)+)$", re.IGNORECASE | re.MULTILINE)
_SHIFT_PAIR = re.compile(r"(-?\d+\.\d+)\s*\((\w+)\)")


def _reported_level_shift(text: str) -> list[dict]:
    """The SCF level shifts the log prints, one row when every printed line gives the same pairs.

    Molpro prints the shift of the closed-shell and open-shell orbitals, and from 2022 the minimum gap too.
    """
    printed = {" ".join(m.group(1).split()) for m in _LEVEL_SHIFTS.finditer(text)}
    if len(printed) != 1:
        return []
    (line,) = printed
    pairs = _SHIFT_PAIR.findall(line)
    return [{
        "raw_key": "Level shifts",
        "raw_value": line,
        "canonical_key": "scf.level_shift",
        "canonical_value": ",".join(f"{label.lower()}={float(value)!r}" for value, label in pairs),
        "section": "scf",
        "value_type": "string",
        "unit": "Eh",
        "statement_kind": "reported",
    }]


def parse_reported_settings(text: str) -> list[dict]:
    """Every setting the log prints as used: the core treatment and the SCF level shifts."""
    return parse_reported_parameters(text) + _reported_level_shift(text)


# ---------------------------------------------------------------------------
# Starting geometry of an optimisation
# ---------------------------------------------------------------------------

BOHR_TO_ANGSTROM = 0.529177210903
#: The echoed deck and the program's first coordinate table must agree to this, in angstrom.
_GEOMETRY_AGREEMENT_ANGSTROM = 1.0e-5
_CARTESIAN_ROW = re.compile(r"^([A-Za-z]{1,2})\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)$")


def parse_starting_geometry(text: str) -> tuple[list[tuple[str, float, float, float]] | None, str | None]:
    """``(atoms in angstrom, None)`` from the echoed deck's Cartesian block, or ``(None, reason)``.

    Read only from one ``geometry={...}`` block of ``element x y z`` rows that the program's first
    ``ATOMIC COORDINATES`` table (bohr) repeats atom for atom. The block is in angstrom unless it says ``bohr``;
    the table settles a unit the block gets wrong.
    """
    blocks = _GEOMETRY_BLOCK.findall(_deck_text(_extract_deck_lines(text)))
    if len(blocks) != 1:
        return None, "the Molpro log does not echo exactly one geometry block"
    rows = [row.strip() for row in re.split(r"[;\n]", blocks[0]) if row.strip()]
    scale = 1.0
    if rows and rows[0].lower() in ("angstrom", "bohr"):
        scale = BOHR_TO_ANGSTROM if rows[0].lower() == "bohr" else 1.0
        rows = rows[1:]
    atoms: list[tuple[str, float, float, float]] = []
    for row in rows:
        match = _CARTESIAN_ROW.match(row)
        if match is None:
            return None, "the Molpro geometry block is not Cartesian 'element x y z' rows"
        x, y, z = (float(match.group(i)) * scale for i in (2, 3, 4))
        atoms.append((match.group(1).capitalize(), x, y, z))
    if not atoms:
        return None, "the Molpro geometry block is empty"
    tables = _atom_tables(text)
    if not tables or len(tables[0]) != len(atoms):
        return None, "the Molpro log has no first coordinate table to confirm the echoed geometry"
    for (element, x, y, z), (label, _, bx, by, bz) in zip(atoms, tables[0], strict=True):
        printed = (bx * BOHR_TO_ANGSTROM, by * BOHR_TO_ANGSTROM, bz * BOHR_TO_ANGSTROM)
        if _element_of(label) != element or any(
            abs(a - b) > _GEOMETRY_AGREEMENT_ANGSTROM for a, b in zip((x, y, z), printed, strict=True)
        ):
            return None, "the echoed Molpro geometry is not the one the program's first coordinate table prints"
    return atoms, None


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def parse_molpro_log(
    text: str | None = None,
    path: str | Path | None = None,
) -> dict:
    """Parse a Molpro log and return structured parameter data.

    :param text: Raw log text (provide one of ``text`` or ``path``).
    :param path: Path to a log file.
    :returns: Dict with the same shape as the ORCA/Gaussian parsers:
        ``parameters``, ``parameters_json``, ``software``,
        ``charge_multiplicity``, ``method_basis``, ``parser``,
        plus Molpro's ``sp_electronic_energy_hartree`` and
        ``method_family``.
    """
    if text is None and path is not None:
        text = Path(path).read_text()
    if text is None:
        raise ValueError("Provide text or path")

    deck_lines = _extract_deck_lines(text)
    family = _detect_method_family(deck_lines)

    params = _parse_deck_parameters(deck_lines, family)
    if family == "ccsd_f12":
        params += _parse_f12_ansatz(text)

    parameters_json: dict = {
        "deck_lines": deck_lines,
        "method_family": family,
        "parameters": params,
    }

    return {
        "parameters": params,
        "parameters_json": parameters_json,
        "software": parse_software_version(text),
        "charge_multiplicity": parse_charge_multiplicity(text),
        "method_basis": parse_method_basis(text),
        "level_of_theory": parse_level_of_theory(text),
        "method_family": family,
        "sp_electronic_energy_hartree": parse_sp_energy(text),
        "parser": PARSER.stamp().model_dump(),
    }


def parse_hessian(text: str) -> tuple[int, list[float]] | None:
    """Cartesian Hessian (hartree/bohr²) from a Molpro output log.

    Mirrors Arkane's ``MolproLog.load_force_constant_matrix`` for the
    ``Force Constants (Second Derivatives of the Energy) in [a.u.]`` block
    (emitted when the deck contains ``print,hessian``). Molpro already prints
    in atomic units, so the packed lower triangle is stored verbatim. Returns
    ``(natoms, packed_lower_triangle)`` or ``None`` when the block is absent.

    NOTE (deferred): unlike ORCA's ``.hess``, a Molpro log offers no clean
    in-frame geometry to cross-check the matrix's orientation against the
    bound geometry (Molpro reorients to its own frame by default and the
    force-constant block carries atom-axis labels, not coordinates). The
    orientation cross-check the hook applies to ORCA is therefore not
    available here; binding relies on the exactly-one-input-geometry and
    atom-count guards. Revisit if a reliable in-frame coordinate block is
    identified in the Molpro output.
    """
    from app.services.hessian_parsing import (
        MOLPRO_HESSIAN_MARKER,
        parse_triangular_force_constants,
    )

    return parse_triangular_force_constants(text, marker=MOLPRO_HESSIAN_MARKER)

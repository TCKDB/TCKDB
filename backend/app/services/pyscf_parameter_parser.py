"""Parse PySCF output logs: version, charge and spin, level of theory, settings, starting geometry and energy.

Pure-function parser: takes text, returns structured values. **No DB dependency**; it mirrors
:mod:`app.services.qchem_parameter_parser`.

A PySCF log is what the script's ``verbose = 4`` printed. It opens with a banner and the ``[INPUT]`` block of the
molecule, then prints one block per SCF object, each opened by ``******** <class '...'> ********`` and a ``method =``
line; a geometry optimisation prints one block per step and the gradient blocks between them.

Only what the real logs under ``tests/fixtures/pyscf/`` print is read. A Hessian, convergence, termination, a failure
kind and frequencies are not read: no reader exists for them and no fixture prints a Hessian matrix.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from tckdb_schemas.method_keys import REFITTED_DISPERSION_FUNCTIONALS

from app.chemistry.basis_set_names import basis_identity_key
from app.chemistry.method_families import UNCLASSIFIED, classify_method
from app.parser_registry import PARSERS
from app.services.parameter_closed_values import canonical_or_none

PARSER = PARSERS.get("pyscf_parameters")

Atom = tuple[str, float, float, float]

_DOUBLE_HYBRID_RUNG = 5


def _normalised(text: str) -> str:
    return text.replace("\r\n", "\n")


# ---------------------------------------------------------------------------
# SCF blocks
# ---------------------------------------------------------------------------

_HEADER = re.compile(r"^\*{8} .+ \*{8}[ \t]*$", re.MULTILINE)
_SCF_HEADER = re.compile(r"^\*{8} <class '[\w.]+'> \*{8}[ \t]*$")
_GRADIENT_HEADER = re.compile(r"^\*{8} <class '[\w.]+'> for <class '[\w.]+'> \*{8}[ \t]*$")
_METHOD = re.compile(r"^method = (\S+)[ \t]*$")


class _Blocks:
    """The header blocks of a log: the SCF ones, and how many other steps the log runs.

    An SCF block is a header followed by a ``method =`` line. A gradient header (``... for <class ...>``) is a step of
    an optimisation; any other header, or an SCF-looking header with no ``method =`` line, is a step this reader does
    not know and is counted in ``foreign``.
    """

    def __init__(self, text: str) -> None:
        text = _normalised(text)
        matches = list(_HEADER.finditer(text))
        self.scf: list[tuple[str, str]] = []  # (method, block text)
        self.gradients = 0
        self.foreign = 0
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[match.start() : end]
            header = match.group(0)
            if _GRADIENT_HEADER.match(header):
                self.gradients += 1
                continue
            lines = block.splitlines()[1:]
            first = next((line for line in lines if line.strip()), "")
            method = _METHOD.match(first) if _SCF_HEADER.match(header) else None
            if method is None:
                self.foreign += 1
            else:
                self.scf.append((method.group(1), block))


# ---------------------------------------------------------------------------
# Program version
# ---------------------------------------------------------------------------

_VERSION = re.compile(r"^PySCF version (\d+(?:\.\d+)+)[ \t]*$", re.MULTILINE)


def parse_software_version(text: str) -> dict | None:
    """``{"name": "pyscf", "version": ...}`` when every banner line names one release; ``None`` otherwise."""
    versions = set(_VERSION.findall(_normalised(text)))
    if len(versions) != 1:
        return None
    return {"name": "pyscf", "version": versions.pop(), "build": None, "release_date_raw": None}


# ---------------------------------------------------------------------------
# Charge and multiplicity
# ---------------------------------------------------------------------------

_CHARGE = re.compile(r"^\[INPUT\] charge = (-?\d+)[ \t]*$", re.MULTILINE)
#: The log's own label says what the number is: ``spin`` is ``2S`` (the number of unpaired electrons), not ``2S+1``.
_SPIN = re.compile(r"^\[INPUT\] spin \(= nelec alpha-beta = 2S\) = (-?\d+)[ \t]*$", re.MULTILINE)


def parse_charge_multiplicity(text: str) -> tuple[int, int] | None:
    """``(charge, multiplicity)`` the ``[INPUT]`` block states; ``None`` when it states neither or the blocks differ.

    The printed spin is ``2S``, so the multiplicity ``2S + 1`` is its magnitude plus one. PySCF allows a negative
    ``spin`` (more beta than alpha electrons), which names the same multiplicity as its magnitude.
    """
    text = _normalised(text)
    charges, spins = set(_CHARGE.findall(text)), set(_SPIN.findall(text))
    if len(charges) != 1 or len(spins) != 1:
        return None
    return int(charges.pop()), abs(int(spins.pop())) + 1


# ---------------------------------------------------------------------------
# Dispersion correction
# ---------------------------------------------------------------------------

#: PySCF prints these two lines through ``logger.info`` (``pyscf/scf/dispersion.py``, ``get_dispersion``), so only a log
#: written at ``verbose`` 4 or more has them. ``get_dispersion`` runs when an SCF object first evaluates its total
#: energy (the line sits just before ``init E=``), and again for each gradient and Hessian, which print the same pair
#: in their own blocks.
_DISPERSION_VERBOSITY = 4
_DISPERSION_ENGINE = re.compile(r"^Calc dispersion correction with (DFTD[34])\.[ \t]*\n(?:Parameters: (.*?)[ \t]*$)?", re.MULTILINE)
_DISPERSION_VERSION = re.compile(r"\bversion=(\w+)")
_VERBOSE = re.compile(r"^\[INPUT\] verbose = (\d+)[ \t]*$", re.MULTILINE)
_INIT_ENERGY = re.compile(r"^init E= ", re.MULTILINE)
#: The token the ``version=`` of a DFTD3 line names, in the vocabulary the other programs' readers fill for
#: ``dispersion.correction``. A version outside the closed set (``d3bjm``, ``d3zerom``, ``d3op``) is read as raw only.
_VERSION_DISPERSION = {"d3bj": "d3_bj", "d3zero": "d3_zero", "d4": "d4"}
_DISPERSION_SUFFIX = re.compile(r"^(.+)-(d3bj|d3zero|d4)$")


def _block_dispersion(block: str) -> tuple[str, str | None] | bool | None:
    """``(raw, canonical)`` a block's dispersion lines state; ``False`` when they contradict each other, else ``None``.

    The ``version=`` token is preferred. A DFTD4 line carries none, so the engine word names it; a DFTD3 line without a
    ``version=`` says only that some D3 ran, so it is raw (``d3``) with no canonical value and is never guessed.
    """
    found: set[tuple[str, str | None]] = set()
    for engine, parameters in _DISPERSION_ENGINE.findall(block):
        version = _DISPERSION_VERSION.search(parameters)
        if version is not None:
            raw = version.group(1).lower()
        else:
            raw = "d4" if engine == "DFTD4" else "d3"
        found.add((raw, canonical_or_none("dispersion.correction", _VERSION_DISPERSION.get(raw))[1]))
    if len(found) > 1:
        return False
    return found.pop() if found else None


def _could_have_shown_dispersion(text: str, block: str) -> bool:
    """Whether this SCF block would have printed the dispersion lines had a correction run.

    The ``[INPUT] verbose`` of every molecule block is at the level the lines are printed at, the block printed another
    line of that level (``init E=``, which follows the energy evaluation the dispersion is added in), and the block
    completed an energy evaluation (a ``converged SCF energy`` line).
    """
    levels = {int(level) for level in _VERBOSE.findall(text)}
    return (
        bool(levels)
        and min(levels) >= _DISPERSION_VERBOSITY
        and _INIT_ENERGY.search(block) is not None
        and _CONVERGED_ENERGY.search(block) is not None
    )


def parse_dispersion(text: str) -> tuple[str | None, str | None] | None:
    """``(raw, canonical)`` the log states, ``("none", "none")`` when it could have shown a correction and shows none.

    ``canonical`` is a ``dispersion.correction`` token (``d3_bj``, ``d3_zero``, ``d4``) or ``None`` for a correction the
    closed set does not name; ``None`` is returned when the log says nothing the reader can use: the blocks disagree, a
    log written below the level the lines are printed at, or one with no completed energy evaluation. Unknown is not
    absent.
    """
    text = _normalised(text)
    states: set[tuple[str | None, str | None]] = set()
    for _, block in _Blocks(text).scf:
        stated = _block_dispersion(block)
        if stated is False:
            return None
        if stated is not None:
            states.add(stated)
        elif _could_have_shown_dispersion(text, block):
            states.add(("none", "none"))
    return states.pop() if len(states) == 1 else None


# ---------------------------------------------------------------------------
# Level of theory
# ---------------------------------------------------------------------------

_XC = re.compile(r"^XC functionals = (\S+)[ \t]*$", re.MULTILINE)
_BASIS_LINE = re.compile(r"^basis = (.*?)[ \t]*$", re.MULTILINE)
_REFERENCE = re.compile(r"^(RKS|UKS)(?:_Scanner)?$")
_REFERENCE_SPIN_TREATMENT = {"RKS": ("restricted",), "UKS": ("unrestricted",)}
_NOT_ONE_FUNCTIONAL = re.compile(r"[,*+]")


def _functional(blocks: _Blocks) -> str | None:
    """The one functional every SCF block names, as a single token; ``None`` otherwise."""
    if not blocks.scf or blocks.foreign:
        return None
    found: set[str] = set()
    for _, block in blocks.scf:
        names = _XC.findall(block)
        if len(names) != 1 or _NOT_ONE_FUNCTIONAL.search(names[0]):
            return None
        found.add(names[0])
    return found.pop() if len(found) == 1 else None


def _basis(text: str) -> str | None:
    """The one basis name the log prints, as a single token; a per-element or several-valued basis is declined."""
    values = _BASIS_LINE.findall(text)
    if not values or any(not value or re.search(r"\s", value) for value in values) or len(set(values)) != 1:
        return None
    return values[0]


def _reference_spin_treatments(blocks: _Blocks) -> tuple[str, ...] | None:
    treatments = set()
    for method, _ in blocks.scf:
        match = _REFERENCE.match(method)
        if match is None:
            return None
        treatments.add(_REFERENCE_SPIN_TREATMENT[match.group(1)])
    return treatments.pop() if len(treatments) == 1 else None


#: PySCF echoes ``XC functionals`` and ``basis`` as the script spelled them, and reads a basis name with its hyphens
#: and underscores dropped (``ccpvdz``, ``631g*``) and a libxc functional with underscores (``wb97x_d``).
_PYSCF_DIFFUSE_PREFIX = re.compile(r"^(heavy-?aug|d-?aug|aug|jun|may|apr)-?(?=cc-?p)")
_DIFFUSE_SPELLING = {"heavyaug": "heavy-aug", "daug": "d-aug"}
#: PySCF also spells a Pople polarisation star as ``s`` (``631gs`` is 6-31G*, ``631+gss`` is 6-31+G**).
_POPLE_BASIS = re.compile(r"^(321|631|6311)(\+{0,2})g(\*{0,2}|s{1,2}|\([a-z,]+\))$")
_POPLE_HYPHENATED = {"321": "3-21", "631": "6-31", "6311": "6-311"}
_KNOWN_BASIS_FORM = re.compile(
    r"^(?:"
    r"(?:(?:heavy-aug|d-aug|aug|jun|may|apr)-)?cc-p(?:w?c)?v[dtq56]z"
    r"|def2-(?:sv\(p\)|(?:svp|[tq]zvpp?)d?)"
    r"|sto-3g"
    r"|(?:3-21|6-31|6-311)\+{0,2}g(?:\*{0,2}|\([a-z,]+\))"
    r")$"
)


def _catalogue_functional(token: str) -> str | None:
    """The functional as the method names spell it (``wb97x_d`` is ``wb97x-d``); ``None`` when it is not a known method.

    An unknown functional is not a disagreement with anything, so it is left unread.
    """
    name = token.strip().lower().replace("_", "-")
    return name if classify_method(name) != UNCLASSIFIED else None


def _functional_without_dispersion(printed: str, text: str) -> str | None:
    """The catalogue functional of the printed name; a ``-d3bj`` or ``-d4`` suffix the dispersion lines confirm is dropped.

    ``XC functionals = b3lyp-d3bj`` is the functional ``b3lyp`` and, from the ``Calc dispersion correction`` lines, the
    dispersion ``d3_bj``. A suffix the lines do not state, a functional refitted with its dispersion (``wb97x-d3bj``) and
    a stem the catalogue does not know keep the whole name.
    """
    suffix = _DISPERSION_SUFFIX.match(printed.strip().lower())
    if suffix is not None and suffix.group(1) not in REFITTED_DISPERSION_FUNCTIONALS:
        stated = parse_dispersion(text)
        if stated is not None and stated[1] == _VERSION_DISPERSION[suffix.group(2)]:
            stem = _catalogue_functional(suffix.group(1))
            if stem is not None:
                return stem
    return _catalogue_functional(printed)


def _catalogue_basis(token: str) -> str | None:
    """The basis as the catalogue spells it (``ccpvdz`` is ``cc-pvdz``, ``631g*`` is ``6-31g*``); ``None`` when unknown.

    Only the spellings PySCF itself shortens are rewritten: the family hyphens of Dunning, Karlsruhe def2 and Pople
    names. A basis that is not one of those forms has no catalogue spelling here; :func:`_log_basis` keys it instead.
    """
    name = token.strip().lower().replace("_", "-")
    name = _PYSCF_DIFFUSE_PREFIX.sub(lambda m: _DIFFUSE_SPELLING.get(m.group(1), m.group(1)) + "-", name)
    name = (basis_identity_key(name) or "").replace("sto3g", "sto-3g")
    pople = _POPLE_BASIS.match(name)
    if pople is not None:
        name = f"{_POPLE_HYPHENATED[pople.group(1)]}{pople.group(2)}g{pople.group(3).replace('s', '*')}"
    return name if _KNOWN_BASIS_FORM.match(name) else None


def is_known_basis_spelling(name: str) -> bool:
    """Whether ``name`` is a basis in the spelling :func:`_catalogue_basis` returns (a Dunning, def2, STO-3G or Pople form)."""
    return _KNOWN_BASIS_FORM.match(name.strip().lower()) is not None


#: A basis token that is a file path or a data structure rather than a name: PySCF loads a basis from a file and
#: prints whatever it was given, so a path or a repr can stand where a name does.
_NOT_A_BASIS_NAME = re.compile(r"[/\\'\"{}\[\]:=.]")


def _log_basis(token: str) -> str | None:
    """The basis the log printed, comparable with a declared one; ``None`` for a path or a data structure.

    A known spelling is returned in the catalogue's form. Any other name is returned under the identity key every
    program compares basis names by (:func:`app.chemistry.basis_set_names.basis_identity_key`).
    """
    known = _catalogue_basis(token)
    if known is not None:
        return known
    if _NOT_A_BASIS_NAME.search(token):
        return None
    return basis_identity_key(token.strip())


def parse_method_basis(text: str) -> dict | None:
    """``{"method", "methods", "basis", ...}`` of the SCF the log ran; ``None`` when no functional and basis are settled.

    The functional is the ``XC functionals`` line every SCF block repeats and the basis the one ``basis =`` line, each a
    single token, written in the catalogue's spelling. A functional that is not a known method is left out (``method``
    ``None``, ``methods`` empty). A basis outside the known spellings is read under its identity key; a basis that is a
    file path or a data structure is left out (``basis`` ``None``), and a log in which neither is read gives ``None``. The SCF reference comes from ``method = RKS`` or ``UKS`` (a ``_Scanner`` suffix is the optimiser's own
    wrapper); any other method gives no reference.
    """
    text = _normalised(text)
    blocks = _Blocks(text)
    printed_functional, printed_basis = _functional(blocks), _basis(text)
    if printed_functional is None or printed_basis is None:
        return None
    functional, basis = _functional_without_dispersion(printed_functional, text), _log_basis(printed_basis)
    if functional is None and basis is None:
        return None
    return {
        "method": functional,
        "methods": [functional] if functional else [],
        "basis": basis,
        "open_shell_variant": None,
        "reference_spin_treatments": _reference_spin_treatments(blocks),
    }


# ---------------------------------------------------------------------------
# Settings the SCF reports
# ---------------------------------------------------------------------------

_SYMMETRY = re.compile(r"^\[INPUT\] symmetry (\S+)", re.MULTILINE)

#: ``(key, section)`` of each setting line an SCF block prints, in the order the program prints them. The check-file
#: path, the memory figure, the library version and the function reprs (which carry a memory address) are not settings
#: and are not read.
_SETTING_KEYS: dict[str, str] = {
    "initial guess": "general",
    "damping factor": "scf",
    "level_shift factor": "scf",
    "DIIS": "scf",
    "diis_start_cycle": "scf",
    "diis_space": "scf",
    "diis_damp": "scf",
    "SCF conv_tol": "scf",
    "SCF conv_tol_grad": "scf",
    "SCF max_cycles": "scf",
    "direct_scf": "scf",
    "direct_scf_tol": "scf",
    "grids dens level": "grid",
    "symmetrized grids": "grid",
    "small_rho_cutoff": "scf",
}
_SETTING_LINE = re.compile(r"^(" + "|".join(re.escape(key) for key in _SETTING_KEYS) + r")(?: = |: )(\S.*?)[ \t]*$", re.MULTILINE)


def _value_type(value: str) -> str:
    if value in ("True", "False"):
        return "bool"
    if re.fullmatch(r"[+-]?\d+", value):
        return "int"
    if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value):
        return "float"
    return "string"


def _reported_row(raw_key, raw_value, canonical_key, canonical_value, section, value_type, unit=None) -> dict:
    return {
        "raw_key": raw_key,
        "raw_value": raw_value,
        "canonical_key": canonical_key,
        "canonical_value": canonical_value,
        "section": section,
        "value_type": value_type,
        "unit": unit,
        "statement_kind": "reported",
    }


def _setting_row(key: str, value: str) -> dict:
    section, value_type = _SETTING_KEYS[key], _value_type(value)
    canonical_key: str | None = None
    canonical_value: str | None = None
    unit: str | None = None
    if key == "SCF conv_tol" and value_type in ("float", "int"):
        number = float(value)
        if math.isfinite(number) and number > 0:
            canonical_key, canonical_value, unit = "scf.tol_energy_eh", repr(number), "Eh"
    elif key == "SCF max_cycles" and value_type == "int" and int(value) > 0:
        canonical_key, canonical_value = "scf.max_cycles", str(int(value))
    elif key == "initial guess" and re.fullmatch(r"\S+", value):
        canonical_key, canonical_value = "guess.strategy", value.lower()
    return _reported_row(key, value, canonical_key, canonical_value, section, value_type, unit)


def _block_settings(block: str) -> dict[str, dict]:
    """The settings of one SCF block, each key stated once; a key the block prints twice is not read."""
    seen: dict[str, list[str]] = {}
    for key, value in _SETTING_LINE.findall(block):
        seen.setdefault(key, []).append(value)
    return {key: _setting_row(key, values[0]) for key, values in seen.items() if len(values) == 1}


def parse_reported_parameters(text: str) -> list[dict]:
    """The settings the log reports as used: the ``[INPUT]`` symmetry and the lines each SCF block prints.

    A setting is kept only when every SCF block prints it and all print the same value; one that the blocks do not all
    state alike is not reported at all. ``symmetry False`` is the one symmetry statement read. A dispersion correction
    the ``Calc dispersion correction`` lines name is reported as ``dispersion.correction`` (:func:`parse_dispersion`); a
    log without one reports no row, since no line says "none".
    """
    text = _normalised(text)
    blocks = _Blocks(text)
    if not blocks.scf:
        return []
    per_block = [_block_settings(block) for _, block in blocks.scf]
    rows: list[dict] = []
    symmetry = set(_SYMMETRY.findall(text))
    if symmetry == {"False"}:
        rows.append(_reported_row("symmetry", "False", "symmetry.disabled", "true", "symmetry", "bool"))
    first = per_block[0]
    rows.extend(row for key, row in first.items() if all(block.get(key) == row for block in per_block))
    dispersion = parse_dispersion(text)
    if dispersion is not None and dispersion[0] != "none":
        raw, canonical = dispersion
        rows.append(_reported_row("dispersion", raw, "dispersion.correction" if canonical else None, canonical, "dispersion", "string"))
    return rows


# ---------------------------------------------------------------------------
# Single-point energy
# ---------------------------------------------------------------------------

_CONVERGED_ENERGY = re.compile(r"^converged SCF energy = (-?\d+\.\d+(?:[eE][+-]?\d+)?)\b", re.MULTILINE)
_NOT_CONVERGED = re.compile(r"^SCF not converged\.", re.MULTILINE)


def parse_sp_energy(text: str, declared_method: object = None) -> float | None:
    """The ``converged SCF energy`` (hartree) of a log that is one SCF run, else ``None``.

    PySCF does not raise when an SCF fails to converge: it prints ``SCF not converged.`` and carries on, so a log
    with that line has no energy. A log of several SCF runs (an optimisation) or with another step beside the SCF
    (a gradient, a post-SCF method) is not a single point and is declined, as is a double-hybrid functional whose total
    energy is not the SCF energy.
    """
    text = _normalised(text)
    blocks = _Blocks(text)
    if len(blocks.scf) != 1 or blocks.gradients or blocks.foreign:
        return None
    if _NOT_CONVERGED.search(text):
        return None
    functional = _functional(blocks)
    if functional is None or classify_method(functional).dft_rung == _DOUBLE_HYBRID_RUNG:
        return None
    energies = _CONVERGED_ENERGY.findall(text)
    if len(energies) != 1:
        return None
    energy = float(energies[0])
    return energy if math.isfinite(energy) else None


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

_NUM_ATOMS = re.compile(r"^\[INPUT\] num\. atoms = (\d+)[ \t]*$", re.MULTILINE)
_INPUT_HEAD = re.compile(r"^\[INPUT\] Symbol\b", re.MULTILINE)
#: ``index element x y z AA x y z Bohr magmom``: the angstrom columns are read, whatever ``Mole.unit`` was.
_ATOM_ROW = re.compile(
    r"^\[INPUT\]\s+(\d+)\s+([A-Z][a-z]?)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+AA"
    r"\s+-?\d+\.\d+\s+-?\d+\.\d+\s+-?\d+\.\d+\s+Bohr\s+\S+[ \t]*$"
)


def parse_starting_geometry(text: str) -> tuple[list[Atom] | None, str | None]:
    """``(atoms in angstrom, None)`` from the one ``[INPUT]`` block of the log, else ``(None, reason)``.

    The block must be the only one, its element rows must be plain element symbols (a ghost or labelled atom is
    declined) numbered from 1, and their count must equal the ``num. atoms`` line.
    """
    text = _normalised(text)
    counts = _NUM_ATOMS.findall(text)
    if not _INPUT_HEAD.search(text):
        return None, "the PySCF log prints no [INPUT] atom block"
    if len(counts) != 1 or len(_INPUT_HEAD.findall(text)) != 1:
        return None, "the PySCF log prints more than one [INPUT] atom block"
    atoms: list[Atom] = []
    for index, line in enumerate(match.group(0) for match in re.finditer(r"^\[INPUT\]\s+\d+\s+\S.*$", text, re.MULTILINE)):
        row = _ATOM_ROW.match(line)
        if row is None:
            return None, "a PySCF [INPUT] atom row is not a plain element with angstrom coordinates"
        if int(row.group(1)) != index + 1:
            return None, "the PySCF [INPUT] atom rows are not numbered from 1"
        atoms.append((row.group(2), float(row.group(3)), float(row.group(4)), float(row.group(5))))
    if not atoms or len(atoms) != int(counts[0]):
        return None, "the PySCF [INPUT] atom rows do not match its atom count"
    return atoms, None


# ---------------------------------------------------------------------------
# The whole log
# ---------------------------------------------------------------------------


def parse_pyscf_log(text: str | None = None, path: str | Path | None = None) -> dict:
    """Parse a PySCF output log and return the structured parameter data.

    A PySCF log states no request of its own (the script is not echoed), so ``parameters`` is empty and the settings
    come from :func:`parse_reported_parameters`.

    :returns: ``parameters``, ``parameters_json``, ``software``, ``charge_multiplicity``, ``method_basis``,
        ``method_basis_jobs`` and ``parser``, the shape the other programs' parsers return.
    """
    if text is None and path is not None:
        text = Path(path).read_text(errors="replace")
    if text is None:
        raise ValueError("Provide text or path")
    pair = parse_charge_multiplicity(text)
    return {
        "parameters": [],
        "parameters_json": {"echo": [], "parameters": []},
        "software": parse_software_version(text),
        "charge_multiplicity": {"charge": pair[0], "multiplicity": pair[1]} if pair else None,
        "method_basis": parse_method_basis(text),
        "method_basis_jobs": [],
        "parser": PARSER.stamp().model_dump(),
    }

"""Shared software identity normalization used by schema and backend layers."""

import re

from tckdb_schemas.utils import normalize_required_text

#: Each program's one stored name, keyed by :func:`program_key` of any spelling.
CANONICAL_PROGRAM_NAMES: dict[str, str] = {
    "arc": "ARC",
    "rmg": "RMG",
    "arkane": "Arkane",
    "gaussian": "Gaussian",
    "orca": "ORCA",
    "molpro": "Molpro",
    "qchem": "Q-Chem",
    "psi4": "Psi4",
    "pyscf": "PySCF",
    "xtb": "xtb",
    "nwchem": "NWChem",
    "turbomole": "TURBOMOLE",
    "cfour": "CFOUR",
    "terachem": "TeraChem",
}


def normalize_software_name(name: str) -> str:
    """Return a program's canonical name for any case, spacing or separator spelling; other names are unchanged."""
    normalized = normalize_required_text(name)
    return CANONICAL_PROGRAM_NAMES.get(program_key(normalized), normalized)


def program_key(name: str | None) -> str:
    """A program's name folded for comparison: case, whitespace, dots, hyphens and underscores removed."""
    return re.sub(r"[\s._-]+", "", (name or "").strip().lower())

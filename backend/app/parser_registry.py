"""The parsers TCKDB owns, held in a registry keyed by (name, version).

A value TCKDB extracts from an uploaded file -- the execution-control parameters of a calculation, a Hessian, a ThermoML
record, a CCCBDB table -- is stamped with the parser that produced it: the parser's stable ``name`` beside its
``version``. This registry is where those names and integer versions live; a parser module asks it for its own entry
(``PARSERS.get("gaussian_parameters")``) instead of restating a version string of its own.

Only parsers TCKDB owns are here. A parser a *producer* owns (a client's own log reader) arrives on the wire as a
:class:`~tckdb_schemas.fragments.version.ParserStamp` whose version is the producer's text, recorded as given and never
renumbered.

The stored stamp is text on both fields (``parser_name``, ``parser_version``), because the same column also holds a
producer's version. A TCKDB parser writes ``str(integer version)``.
"""

from __future__ import annotations

from dataclasses import dataclass

from tckdb_schemas.fragments.version import ParserStamp

from app.versioning import VersionRegistry


@dataclass(frozen=True)
class ParserInfo:
    """One parser TCKDB owns: its stable name and its integer version."""

    name: str
    version: int

    def stamp(self) -> ParserStamp:
        """The stamp recorded beside a value this parser produced: the name, and the version spelled as text."""
        return ParserStamp(name=self.name, version=str(self.version))


PARSERS: VersionRegistry[ParserInfo] = VersionRegistry("parsers", startup_checked=True)
for _name in (
    "gaussian_parameters",
    "orca_parameters",
    "molpro_parameters",
    "psi4_parameters",
    "qchem_parameters",
    "pyscf_parameters",
    "hessian",
    "qchem_mass_weighted_hessian",
    "composite_log",
    "thermoml_cp",
    "thermoml_cp_mapping",
    "cccbdb_experimental_species",
    "cccbdb_payload_builder",
    "cccbdb_form_resolver",
    "cccbdb_resolver_diagnostics",
):
    PARSERS.register(_name, 1, ParserInfo(_name, 1), current=True)
del _name
PARSERS.validate()

#: What TCKDB reads from, or cross-checks against, the output log of a fully supported program.
OUTPUT_LOG_READS: tuple[str, ...] = (
    "settings",
    "single_point_energy",
    "charge_multiplicity",
    "program_version",
    "level_of_theory_check",
    "input_geometry",
    "hessian",
    "point_group",
)

_ALL_READS = frozenset(OUTPUT_LOG_READS)
#: ORCA prints the point group of its thermochemistry in the D2h-reduced form, and Molpro an Abelian group, so
#: neither says what the rotational symmetry number is; only the programs that print the full group read it.
_WITHOUT_POINT_GROUP = _ALL_READS - {"point_group"}

#: What is read from each accepted program's output log. Every reader dispatches on this program name, and
#: ``tests/services/test_output_log_coverage.py`` holds each of them to its row.
OUTPUT_LOG_READ_BY_PROGRAM: dict[str, frozenset[str]] = {
    "gaussian": _ALL_READS,
    # The Hessian of an ORCA job is read from its ``.hess`` file; the log does not hold the matrix.
    "orca": _WITHOUT_POINT_GROUP,
    "molpro": _WITHOUT_POINT_GROUP,
    "psi4": frozenset({"charge_multiplicity"}),
    "xtb": frozenset({"program_version"}),
    "qchem": _ALL_READS,
    "nwchem": frozenset(),
    "turbomole": frozenset(),
    "cfour": frozenset(),
    # No PySCF log prints a Hessian matrix, and none read so far runs with symmetry on, so neither is read.
    "pyscf": _WITHOUT_POINT_GROUP - {"hessian"},
    "terachem": frozenset(),
}

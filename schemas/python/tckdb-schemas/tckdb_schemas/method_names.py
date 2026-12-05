"""The identity key of a level-of-theory method name.

A method name is written in whatever case a producer prefers. Some producers
lower-case every method they emit (ARC does: ``arc/level.py``, ``Level.lower``);
Gaussian, ORCA and Molpro inputs are written in mixed or upper case:

====================  =======================  =======================
method                lower-cased (e.g. ARC)   Gaussian / ORCA / Molpro
====================  =======================  =======================
DLPNO-CCSD(T)-F12     ``dlpno-ccsd(t)-f12``    ``DLPNO-CCSD(T)-F12``
CCSD(T)-F12a          ``ccsd(t)-f12a``         ``CCSD(T)-F12a``
B3LYP                 ``b3lyp``                ``B3LYP``
====================  =======================  =======================

``level_of_theory.lot_hash`` hashed the method as written, so an upload
of ``ccsd(t)-f12/cc-pvtz-f12`` and a stored ``CCSD(T)-F12/cc-pVTZ-F12`` were
two levels of theory.

:func:`method_identity_key` is the string the hash is taken over. The verbatim
name is still what the row stores and what every read shows.

The case rule, and why it is safe
---------------------------------
The key is the name with surrounding whitespace removed, lower-cased (as the
basis key is, and as Postgres's ``lower`` does over the stored column).
Every program above reads method names case-insensitively, and no two
methods differ only by case: ``F12a`` and ``F12b`` are different
approximations, but they differ by a letter, not by its case.

Curated aliases
----------------------------
Some methods are spelled with different punctuation by different producers
while naming one functional. :data:`NAME_ALIASES` and :data:`SUFFIX_ALIASES`
are a curated table of exactly those, and nothing else. Every entry carries
its citations and a scope. The rule for an entry is that a chemist can
justify it from a manual or a paper, not that the two strings look alike.

**Scope is by program, and this key cannot see the program.** The hash of a
level of theory is taken over ``method``, ``basis``, ``aux_basis``,
``cabs_basis``, ``dispersion``, ``solvent``, ``solvent_model`` and
``spin_treatment``, plus the typed method qualifiers when stated (``_level_of_theory_hash``). The software that ran a
calculation is a different table (``software_release``, reached through the
calculation), and ``LevelOfTheoryRef`` carries none. So the key has no program
to consult, and an entry is admitted only if it is true for every program
checked (Gaussian, ORCA 5/6, Psi4, Q-Chem, PySCF; Molpro and TeraChem are not
checked):

* the alias is program-independent (``programs=None``), meaning every program
  checked that accepts the spelling means the same functional by it. This
  concerns alias *spellings*, not stems: B3LYP itself differs between codes
  (VWN3 in Gaussian, VWN5 in ORCA), and stems already join across codes under
  the case rule, which this table neither causes nor worsens. And
* a spelling that means different things in different programs is left out.
  Gaussian ``wB97XD`` is the Chai and Head-Gordon 2008 functional with its
  own damped dispersion, and ORCA's ``wB97X-D3`` is a different
  parametrisation (zero-damped D3), so they stay two keys, and so do
  ``wb97x-d3``, ``wb97x-d4`` and ``wb97x-d3bj``. A program-scoped entry needs
  the program in the hash first; a test refuses one until then.

Method strings in which dispersion is folded in (``b3lyp-d3(bj)``) are the
same identity as a method with the dispersion in its own column
(``b3lyp`` with ``dispersion=d3bj``), for the stems and suffixes listed in
the server's dispersion-name module. That join is made by
``level_identity_keys``, which needs both
fields; this key is the method alone and equates only spellings of the same
folded name.

The table is deliberately small and stays out of anything it cannot cite:
``hf`` / ``rhf``, ``f12a`` / ``f12b``, ``b3lyp`` / ``ub3lyp``, ``b3lyp-d3``
(zero damping in Psi4, BJ damping in ORCA), and every ``wb97x-d3`` family
member are separate keys. A split is recoverable, because the merge script
joins it later; a false merge is not.

The canonical key of each alias is Gaussian's keyword spelling, lower-cased.

Multireference CI
----------------------------------
``mrci+q``, ``mrci(q)``, ``mrci+q(davidson)`` and the same three written after ``mrcisd`` key to ``mrci+davidson``;
``mrcisd`` keys to ``mrci``; ``mrci-f12+q``, ``mrci-f12(q)`` and ``mrci-f12+q(davidson)`` key to
``mrci-f12+davidson``. Whitespace is not significant inside these names (``MRCI + Q``). Molpro prints one
Davidson-corrected energy and keeps it in ``ENERGD``, and its manual calls that value "mrci+q (Davidson corrected)";
its MRCI-F12 takes the same options. Molpro also prints a Pople-corrected energy (``ENERGP``); a Pople spelling
(``mrci+p``, ``mrci+q(pople)``) is not aliased. The Davidson correction itself comes in a fixed-reference and a
relaxed-reference form (Molpro 2025 manual, "Cluster corrections for multi-state MRCI"); no spelling here names
either, so they are one key. Checked: the Molpro 2024/2025 and ORCA 5/6 manuals. Not checked: any other program.

The key groups spellings within the level-of-theory model; it does not claim that two programs' MRCI+Q is the same
number. ORCA's is an uncontracted selected MRCI with a configurable Davidson variant and Molpro's is internally
contracted, so the same level can carry different energies in different programs. The program is a property of the
calculation, never of the level.

The Molpro reader (``molpro_parameter_parser.canonical_declared_method``) reads this key, so what it compares as one
declared method and what the level hashes as one method is one list (:func:`_mrci_aliases`).

Named composite methods
----------------------------------
``cbsqb3``, ``rocbsqb3``, ``cbs4m`` and ``cbsapno`` (Arkane's hyphen-free
spelling) key to the hyphenated forms, and ``g4(mp2)``, ``g3(mp2)`` and
``g3(mp2)b3`` to the Gaussian keywords ``g4mp2``, ``g3mp2`` and ``g3mp2b3``.
What stays apart, on purpose: ``w1`` / ``w1u`` / ``w1bd`` / ``w1ro`` (four
recipes), ``cbs-qb3`` / ``rocbs-qb3`` (restricted-open-shell, no spin
correction), ``w1-bd`` (no source writes it, so no alias), and every
correction-table name (``cbs-qb3-paraskevas``, ``cbsqb32023``): those select a
set of BAC parameters in Arkane, not a method, and are warned about on upload
(``level_of_theory_method_names_correction_table``) and never aliased.

The server's SQL twin of this key is built from the same table and agrees with
it on every real method name; its only divergences are exotic Unicode and edge
whitespace that the wire schema already removes.

This module is pure and imports nothing from the backend.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class MethodAlias:
    """One curated method spelling and the spelling it is keyed as.

    :param alias: The lower-cased spelling to rewrite. For a suffix alias this
        is what follows the ``-`` at the end of the method name.
    :param canonical: What it is keyed as, in the same position.
    :param programs: ``None`` when the alias is true in every program. A tuple
        of program names would scope it; the key cannot see a program, so the
        table refuses a scoped entry (see the module docstring).
    :param citations: Program-manual sections or papers that justify it.
    """

    alias: str
    canonical: str
    programs: tuple[str, ...] | None
    citations: tuple[str, ...]


#: Spellings of the Davidson correction on a multireference CI name, as written after the base name.
MRCI_DAVIDSON_SPELLINGS: tuple[str, ...] = ("+q", "(q)", "+q(davidson)", "+davidson")
#: Base names of the multireference CI methods and the base each is keyed as. ``MRCISD`` is MRCI: the method
#: is singles-and-doubles CI over a multireference.
_MRCI_BASES: tuple[tuple[str, str], ...] = (("mrci", "mrci"), ("mrcisd", "mrci"), ("mrci-f12", "mrci-f12"))
_MRCI_CITATIONS = (
    "Molpro 2024 and 2025 manuals, 'Variables' and the MRCI examples: ENERGD(istate) is 'Total energy for state "
    "istate including Davidson correction (set only in CI)', and the manual's own comment on eda=energd is 'save "
    "mrci+q (Davidson corrected) energy'.",
    "Molpro 2025 manual, MRCI example output: '!Cluster corrected energies ... (Davidson, relaxed reference)' "
    "beside a separate '(Pople, relaxed reference)' line; the Pople energy is ENERGP.",
    "Molpro 2025 manual, 'Explicitly correlated MRCI-F12': appending -F12 to the MRCI command is the only "
    "change, 'all other options work as described before'; Shiozaki, Knizia, Werner, J. Chem. Phys. 134, 034113 "
    "(2011), doi:10.1063/1.3528720.",
    "ORCA 5.0.4 and 6.1 manuals, multireference CI chapter: the Davidson-corrected CI energy is written MRCI+Q. "
    "Grouping the spellings is a statement about the level-of-theory name, not about the number: the two "
    "programs' MRCI differ in their contraction, so the same level can carry different energies in different "
    "programs, and the program is on the calculation.",
)


_MRCISD_CITATIONS = (
    "ORCA 6.1 manual, 3.19.15 Keywords, Table 3.52 (simple input keywords for the MRCI module): 'MRCI' 'Initiates "
    "a multireference configuration interaction calculation with single and double excitations', so the "
    "singles-and-doubles name MRCISD names the same method.",
    "Molpro 2025 manual, 'Coupled cluster and CI methods' keyword list: 'mrci' is 'multi-reference CI with "
    "internally contracted doubles'.",
    "TCKDB's Molpro reader compares a declared MRCISD as MRCI, so the level of theory and the reader use one "
    "spelling list.",
)


def _mrci_aliases() -> tuple[MethodAlias, ...]:
    """Every spelling of a multireference CI name that is not already its own key.

    One list builds the key, the SQL twin and the Molpro reader's comparison, so none of them can name a
    spelling the others do not. A Pople correction is another quantity and has no alias. No spelling says whether
    the Davidson correction takes a fixed or a relaxed reference, so none is split on it.
    """
    out: list[MethodAlias] = []
    for base, keyed_base in _MRCI_BASES:
        if base != keyed_base:
            out.append(MethodAlias(alias=base, canonical=keyed_base, programs=None, citations=_MRCISD_CITATIONS))
        for suffix in MRCI_DAVIDSON_SPELLINGS:
            alias, canonical = base + suffix, keyed_base + "+davidson"
            if alias != canonical:
                out.append(MethodAlias(alias=alias, canonical=canonical, programs=None, citations=_MRCI_CITATIONS))
    return tuple(out)


#: Whole-name aliases, matched after strip and lower-case.
_CURATED_ALIASES: tuple[MethodAlias, ...] = (
    MethodAlias(
        alias="wb97x-d",
        canonical="wb97xd",
        programs=None,
        citations=(
            "J.-D. Chai and M. Head-Gordon, Phys. Chem. Chem. Phys. 10, 6615 (2008): "
            "omega-B97X-D, with its own damped dispersion.",
            "Gaussian 09/16 manual, DFT Methods: keyword wB97XD, "
            "'the latest functional from Head-Gordon and coworkers, which includes "
            "empirical dispersion' (Chai08a).",
            "Q-Chem manual (METHOD wB97X-D) and Psi4 manual (functional 'wb97x-d'): "
            "the same 2008 functional under the hyphenated spelling.",
            "ORCA 5.0.4 and 6.1 manuals, DFT keyword tables: no bare wB97X-D exists "
            "(only wB97X-D3, -D3BJ, -D4, -V), so the hyphenated spelling cannot "
            "mean anything else there. wB97X-D3 is a different key.",
            "PySCF 2.13.1 (pyscf/scf/dispersion.py) lists wb97x-d as not supported, "
            "so it accepts no competing meaning; older PySCF mapped WB97X-D to libxc "
            "WB97X_D, which is exchange-correlation only (no dispersion): a "
            "different calculation under the same name, but one that PySCF itself "
            "has dropped. A record whose producer was such a PySCF is the known "
            "risk of this entry.",
            "Not checked: Molpro and TeraChem. The claim is 'every program "
            "checked', not every program.",
        ),
    ),
    MethodAlias(
        alias="m06-2x",
        canonical="m062x",
        programs=None,
        citations=(
            "Y. Zhao and D. G. Truhlar, Theor. Chem. Acc. 120, 215 (2008): M06-2X.",
            "Gaussian keyword M062X and ORCA 6.1 manual Table 3.12 keyword M062X "
            "(hyb_mgga_x_m06_2x + mgga_c_m06_2x); Q-Chem and Psi4 write M06-2X.",
        ),
    ),
    # Named composite methods. The canonical key is the Gaussian
    # spelling, so rows stored that way keep their hash. Every spelling
    # below names the same recipe in every program that accepts it; only
    # Gaussian documents these as keywords (the server's composite-method catalogue).
    MethodAlias(
        alias="cbsqb3",
        canonical="cbs-qb3",
        programs=None,
        citations=(
            "Arkane (RMG-Py arkane/modelchem.py, standardize_name, 62eb728c0) removes "
            "hyphens and spaces and lower-cases every model-chemistry name, so it writes "
            "CBS-QB3 as 'cbsqb3'.",
            "Gaussian 09 manual, CBS Methods: keyword CBS-QB3 (Montgomery et al., "
            "J. Chem. Phys. 110, 2822 (1999), doi:10.1063/1.477924); ARC "
            "data/ess_methods.yml (d9f47ab9) writes 'cbs-qb3'.",
            "rag-drg level-of-theory card: CBS-QB3 'also written: cbs-qb3, cbsqb3'.",
            "ROCBS-QB3 is a different recipe (Wood et al., doi:10.1063/1.2335438) and "
            "keeps its own key.",
        ),
    ),
    MethodAlias(
        alias="rocbsqb3",
        canonical="rocbs-qb3",
        programs=None,
        citations=(
            "Arkane standardize_name (hyphens removed), as for cbsqb3.",
            "Gaussian 09 manual, CBS Methods: 'ROCBS-QB3 [Wood06]'; ARC "
            "data/ess_methods.yml writes 'rocbs-qb3'.",
            "Wood et al., J. Chem. Phys. 125, 094106 (2006), doi:10.1063/1.2335438: "
            "restricted-open-shell variant, a different recipe from CBS-QB3.",
        ),
    ),
    MethodAlias(
        alias="cbs4m",
        canonical="cbs-4m",
        programs=None,
        citations=(
            "Arkane standardize_name (hyphens removed), as for cbsqb3.",
            "Gaussian 09 manual, CBS Methods: keyword CBS-4M; ARC data/ess_methods.yml "
            "writes 'cbs-4m'.",
            "Montgomery, Ochterski, Petersson, J. Chem. Phys. 112, 6532 (2000), "
            "doi:10.1063/1.481224.",
        ),
    ),
    MethodAlias(
        alias="cbsapno",
        canonical="cbs-apno",
        programs=None,
        citations=(
            "Arkane standardize_name (hyphens removed), as for cbsqb3.",
            "Gaussian 09 manual, CBS Methods: keyword CBS-APNO; ARC "
            "data/ess_methods.yml writes 'cbs-apno'.",
            "Montgomery, Ochterski, Petersson, J. Chem. Phys. 101, 5900 (1994), "
            "doi:10.1063/1.467306 (CBS-QCI/APNO).",
        ),
    ),
    MethodAlias(
        alias="g4(mp2)",
        canonical="g4mp2",
        programs=None,
        citations=(
            "Curtiss, Redfern, Raghavachari, J. Chem. Phys. 127, 124105 (2007), "
            "doi:10.1063/1.2770701: the paper names the method G4(MP2).",
            "Gaussian 09 manual, G1-G4: keyword G4MP2 requests the fourth-generation "
            "methods [Curtiss07, Curtiss07a]; ARC data/ess_methods.yml writes 'g4mp2'.",
        ),
    ),
    MethodAlias(
        alias="g3(mp2)",
        canonical="g3mp2",
        programs=None,
        citations=(
            "Gaussian 09 manual, G1-G4: 'G3MP2 requests the similarly modified G3(MP2) "
            "method [Curtiss99]'.",
            "Curtiss et al., J. Chem. Phys. 110, 4703 (1999), doi:10.1063/1.478385.",
        ),
    ),
    MethodAlias(
        alias="g3(mp2)b3",
        canonical="g3mp2b3",
        programs=None,
        citations=(
            "Gaussian 09 manual, G1-G4: the G3 variants using B3LYP structures and "
            "frequencies [Baboul99] 'are requested with the G3B3 and G3MP2B3 keywords'; "
            "G3MP2 is the manual's gloss of G3(MP2), so G3(MP2)B3 is the same recipe "
            "with the parenthesis written. ARC data/ess_methods.yml writes 'g3mp2b3'.",
            "Baboul et al., J. Chem. Phys. 110, 7650 (1999), doi:10.1063/1.478676.",
            "secondary: the Zipse group's teaching pages (zipse.cup.uni-muenchen.de, "
            "'Overview of Gaussian theories') write the method literally as 'G3(MP2)B3' "
            "and describe it as G3(MP2) with Becke3LYP/6-31G(d) geometries and ZPE.",
        ),
    ),
)

NAME_ALIASES: tuple[MethodAlias, ...] = (*_CURATED_ALIASES, *_mrci_aliases())

#: Trailing ``-<alias>`` spellings of Grimme's D3 dispersion with Becke-Johnson
#: damping, folded into a method name. Matched after strip and lower-case.
SUFFIX_ALIASES: tuple[MethodAlias, ...] = (
    MethodAlias(
        alias="d3(bj)",
        canonical="d3bj",
        programs=None,
        citations=(
            "Psi4 manual, DFTD3 interface: '-D3BJ2B, -D3BJ, -D3(BJ)' are one row, "
            "D3 with Becke-Johnson rational damping.",
            "ORCA 6.1 manual 3.4 (Dispersion Corrections): keyword D3BJ.",
            "S. Grimme, S. Ehrlich, L. Goerigk, J. Comput. Chem. 32, 1456 (2011).",
        ),
    ),
    MethodAlias(
        alias="gd3bj",
        canonical="d3bj",
        programs=None,
        citations=(
            "Gaussian 16 manual, EmpiricalDispersion=GD3BJ: Grimme's D3 with "
            "Becke-Johnson damping.",
            "S. Grimme, S. Ehrlich, L. Goerigk, J. Comput. Chem. 32, 1456 (2011).",
        ),
    ),
)

_NAME_MAP = {a.alias: a.canonical for a in NAME_ALIASES}

#: The names whitespace is not significant in: every spelling of a multireference CI name and every key it maps to.
#: ``MRCI + Q`` and ``MRCI+Q`` are one name; a longer name that only starts with ``mrci`` keeps its spaces.
MRCI_NAME_KEYS: frozenset[str] = frozenset(
    {a.alias for a in NAME_ALIASES if a.alias.startswith("mrci")}
    | {a.canonical for a in NAME_ALIASES if a.canonical.startswith("mrci")}
    | {name for pair in _MRCI_BASES for name in pair}
)

#: One ``(pattern, replacement)`` per suffix alias, read by the Python key and
#: by its SQL twin, so they cannot list different suffixes. A pattern needs a
#: non-empty stem before the hyphen. ``.`` matches a newline in Postgres, so
#: the Python side compiles with DOTALL. No canonical spelling is itself an
#: alias, so the rules are order-independent and the key is idempotent.
SUFFIX_RULES: tuple[tuple[str, str], ...] = tuple(
    ("^(.+)-" + re.escape(a.alias) + "$", "\\1-" + a.canonical) for a in SUFFIX_ALIASES
)
_WHITESPACE = re.compile(r"\s+")
_SUFFIX_COMPILED = tuple((re.compile(p, re.DOTALL), r) for p, r in SUFFIX_RULES)


def method_identity_key(name: str) -> str:
    """Return the identity key of a method name.

    The key is only for hashing and comparison. It is never stored in place
    of the verbatim name and never shown.

    :param name: A method name as a producer wrote it.
    :returns: The name, stripped and lower-cased, then rewritten through the
        curated alias table (:data:`NAME_ALIASES`, :data:`SUFFIX_ALIASES`).
        Idempotent.
    """

    key = name.strip().lower()
    compact = _WHITESPACE.sub("", key)
    if compact in MRCI_NAME_KEYS:
        key = compact
    if key in _NAME_MAP:
        return _NAME_MAP[key]
    for pattern, replacement in _SUFFIX_COMPILED:
        key = pattern.sub(replacement, key)
    return key

__all__ = ["MRCI_DAVIDSON_SPELLINGS", "MRCI_NAME_KEYS", "NAME_ALIASES", "SUFFIX_ALIASES", "SUFFIX_RULES", "MethodAlias", "method_identity_key"]

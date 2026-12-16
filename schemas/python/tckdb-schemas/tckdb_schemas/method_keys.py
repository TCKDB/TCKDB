"""The keys a method name is compared under: which spellings of a method name are the same method.

A producer reading a route, a keyword line or an input deck and the server reading a stored level of theory must
agree on this, so the rule lives here and both call :func:`method_comparison_keys`. The table of known methods is
:data:`tckdb_schemas.method_families.CLASSIFICATION` and the base key of one name is
:func:`tckdb_schemas.method_names.method_identity_key`.

The rule, applied to a name's identity key and repeated so that the forms combine:

- A trailing core-correlation option, frozen-core ``(FC)`` or all-electron ``(Full)``, is dropped (``CCSD(T,Full)`` ->
  ``CCSD(T)``, ``MP2(FC)`` -> ``MP2``): the core treatment is compared as its own parameter, not as part of the method.
- A ``/RI`` or ``/RI-F12`` suffix is dropped (``CCSD(T)-F12/RI`` -> ``CCSD(T)-F12``).
- An ``RI-`` prefix is dropped only when what is left is a known method (``RI-MP2`` -> ``MP2``).
- A spin prefix (``RO``, ``R``, ``U``) is dropped only when what is left is a known method and the whole name is not
  in :data:`NOT_SPIN_PREFIXED`, the names that merely start that way or are another method: ``UB3LYP`` -> ``B3LYP``, ``ROHF`` -> ``HF``,
  but ``RPBE`` is not ``PBE``, ``R2SCAN`` is not ``2SCAN`` and ``ROCBS-QB3`` is not ``CBS-QB3``.
- A dispersion suffix (``-D2``, ``-D3``, ``-D3BJ``, ``-D3ZERO``, ``-D4``) is dropped only when the same dispersion is
  also stated apart (``B3LYP-D3BJ`` against a deck that has ``B3LYP`` and ``D3BJ``), what is left is a known method and
  that method is not in :data:`REFITTED_DISPERSION_FUNCTIONALS`. With nothing stated apart ``B3LYP-D3BJ`` keeps only
  its own key. A refitted functional is not its base plus a dispersion, so ``wB97X-D3`` and ``B97-D3`` keep only their
  own keys whatever is stated apart, and are not ``wB97X`` and ``B97``.
- ``PBE1PBE`` is ``PBE0``.

The name itself always stays a key, so a name is never compared as less than it was written.

Only the standard library and the two tables above are used.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

from tckdb_schemas.method_families import CLASSIFICATION, SPIN_PREFIXES
from tckdb_schemas.method_names import method_identity_key

__all__ = [
    "DISPERSION_SUFFIX_STATED",
    "METHOD_ALIASES",
    "NOT_SPIN_PREFIXED",
    "REFITTED_DISPERSION_FUNCTIONALS",
    "method_comparison_keys",
    "strip_core_option",
]

#: Method names that differ only in spelling from another method key (read-only: the server compares through it).
METHOD_ALIASES: Mapping[str, str] = MappingProxyType({"pbe1pbe": "pbe0"})

_DISPERSION_SUFFIX = re.compile(r"^(.+)-(d2|d3|d3bj|d3zero|d4)$")

#: The dispersions a method-name suffix stands for (a bare ``D3`` is either damping, by program). Read-only, like
#: :data:`METHOD_ALIASES`.
DISPERSION_SUFFIX_STATED: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "d2": frozenset({"d2"}),
        "d3": frozenset({"d3_bj", "d3_zero"}),
        "d3bj": frozenset({"d3_bj"}),
        "d3zero": frozenset({"d3_zero"}),
        "d4": frozenset({"d4"}),
    }
)

#: Functionals whose dispersion-suffixed forms are refits of the functional with the dispersion, not the base functional
#: plus a dispersion term, so the suffix is never dropped from them (``wB97X-D3`` is not ``wB97X``, ``B97-D3`` is not
#: ``B97``). The set holds the base name; ``method_families`` cannot tell them apart from ``B3LYP-D3BJ`` (it lists
#: ``b97-d3`` but not ``wb97x-d3``), so the table is stated here with the reason for each:
#:
#: - ``wb97x``, ``ωb97x``: ωB97X-D3 refits ωB97X (Lin et al., J. Chem. Theory Comput. 9, 263 (2013)) and ωB97X-D3BJ
#:   refits it with the BJ-damped term (Najibi and Goerigk, J. Chem. Theory Comput. 14, 5725 (2018)).
#: - ``wb97m``: ωB97M-D3BJ is the same kind of refit (Najibi and Goerigk, 2018).
#: - ``b97``: B97-D is Grimme's refit of B97 with a dispersion term (J. Comput. Chem. 27, 1787 (2006)); the method-family
#:   table already keys ``b97-<dispersion>`` apart from ``b97``.
#: - ``dsd-blyp``, ``dsd-pbep86``, ``dsd-pbeb95``, ``revdsd-pbep86``, ``revdsd-pbepbe``: the double-hybrid parameters
#:   are fitted together with the dispersion term (Kozuch and Martin, Phys. Chem. Chem. Phys. 13, 20104 (2011) and
#:   J. Comput. Chem. 34, 2327 (2013); Santra, Sylvetsky and Martin, J. Phys. Chem. A 123, 5129 (2019)).
#: - ``pwpb95``: PWPB95-D3 is fitted with the D3 term (Goerigk and Grimme, J. Chem. Theory Comput. 7, 291 (2011)).
REFITTED_DISPERSION_FUNCTIONALS: frozenset[str] = frozenset(
    {
        "wb97x", "ωb97x", "wb97m", "b97", "dsd-blyp", "dsd-pbep86", "dsd-pbeb95", "revdsd-pbep86", "revdsd-pbepbe",
        "pwpb95",
    }
)

#: Names that merely start with ``r`` or ``u`` (see ``method_families``), or that are a different method from the one
#: left after the prefix: not a spin prefix on a shorter method, so ``RPBE`` is not ``PBE``, ``R2SCAN`` is not ``2SCAN``
#: and ``ROCBS-QB3`` is not ``CBS-QB3`` (a different recipe, ``method_names``).
NOT_SPIN_PREFIXED: frozenset[str] = frozenset(
    {
        "r2scan", "r2scan-3c", "r2scan0", "r2scan50", "r2scanh", "rscan", "revpbe", "revpbe0", "revtpss", "revtpssh",
        "revdsd-pbep86", "revdsd-pbepbe", "rpbe", "rs2", "rs2c", "rs3", "rasscf", "rm1", "reaxff", "uff", "rocbs-qb3",
    }
)


def strip_core_option(method: str) -> str:
    """``CCSD(T,Full)`` -> ``ccsd(t)``; ``MP2(FC)`` -> ``mp2``: lower-case the method and drop a trailing core option."""
    lowered = method.strip().lower()
    lowered = re.sub(r",(full|fc|frozencore)\)$", ")", lowered)
    return re.sub(r"\((full|fc|frozencore)\)$", "", lowered)


def _is_known_method(key: str) -> bool:
    return method_identity_key(key) in CLASSIFICATION


def method_comparison_keys(name: str, dispersions: frozenset[str] = frozenset()) -> set[str]:
    """Every spelling a method can be compared under: its identity key and the forms a route or keyword line adds.

    ``dispersions`` are the dispersions the artifact states apart from the method name (``d2``, ``d3_bj``,
    ``d3_zero``, ``d4``). Two names name the same method when their key sets intersect. The rule is in the module
    docstring.
    """
    keys = {method_identity_key(name), method_identity_key(strip_core_option(name))}
    for _ in range(3):
        for key in list(keys):
            keys.add(re.sub(r"/ri(-f12)?$", "", key))
            if key.startswith("ri-") and _is_known_method(key[3:]):
                keys.add(key[3:])
            suffix = _DISPERSION_SUFFIX.match(key)
            if suffix and DISPERSION_SUFFIX_STATED[suffix.group(2)] & dispersions:
                stem = method_identity_key(suffix.group(1))
                if stem in CLASSIFICATION and stem not in REFITTED_DISPERSION_FUNCTIONALS:
                    keys.add(stem)
            if key not in NOT_SPIN_PREFIXED:
                for prefix in SPIN_PREFIXES:
                    if key.startswith(prefix) and _is_known_method(key[len(prefix):]):
                        keys.add(method_identity_key(key[len(prefix):]))
                        break
            if key in METHOD_ALIASES:
                keys.add(METHOD_ALIASES[key])
    return keys

"""Temporary: old backend _method_keys against tckdb_schemas.method_keys.method_comparison_keys."""

from itertools import combinations

from tckdb_schemas.method_families import CLASSIFICATION
from tckdb_schemas.method_keys import NOT_SPIN_PREFIXED, method_comparison_keys
from tckdb_schemas.method_names import NAME_ALIASES

from app.services.parameter_reconciliation import _method_keys

DISP = ["d2", "d3_bj", "d3_zero", "d4"]
DISP_SETS = [frozenset(), *[frozenset({d}) for d in DISP], frozenset({"d3_bj", "d3_zero"}), frozenset(DISP)]


def _variants(n: str) -> set[str]:
    out = {n, n.upper()}
    for p in ("u", "r", "ro"):
        out |= {p + n, (p + n).upper()}
    out |= {"ri-" + n, n + "/ri", n + "/ri-f12"}
    for s in ("-d2", "-d3", "-d3bj", "-d3zero", "-d4"):
        out |= {n + s, (n + s).upper()}
    out |= {n + "(fc)", n + "(full)", n[:-1] + ",full)" if n.endswith(")") else n + ",full)"}
    out |= {"u" + "ri-" + n + "-d3bj", "r" + n + "(full)", "ro" + n + "-d3", "uri-" + n + "/ri"}
    return out


def test_equivalence():
    names = set(CLASSIFICATION) | set(NOT_SPIN_PREFIXED) | {a.alias for a in NAME_ALIASES if hasattr(a, "alias")} | {"pbe1pbe"}
    aliases = [getattr(a, "name", None) or getattr(a, "alias", None) for a in NAME_ALIASES]
    names |= {a for a in aliases if isinstance(a, str)}
    count = 0
    diffs = []
    for n in sorted(names):
        for v in sorted(_variants(n)):
            for d in DISP_SETS:
                count += 1
                if _method_keys(v, d) != method_comparison_keys(v, d):
                    diffs.append((v, d))
    print(f"EQUIVALENCE compared={count} names={len(names)} differences={len(diffs)}")
    assert not diffs, diffs[:10]
    assert count >= 40000

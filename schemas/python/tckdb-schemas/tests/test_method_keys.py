"""The method comparison keys: which spellings of a method name are the same method."""

from __future__ import annotations

import pytest

from tckdb_schemas.method_keys import (
    DISPERSION_SUFFIX_STATED,
    METHOD_ALIASES,
    NOT_SPIN_PREFIXED,
    REFITTED_DISPERSION_FUNCTIONALS,
    method_comparison_keys,
    strip_core_option,
)
from tckdb_schemas.method_families import CLASSIFICATION
from tckdb_schemas.method_names import method_identity_key

NONE: frozenset[str] = frozenset()


@pytest.mark.parametrize(
    ("name", "dispersions", "expected"),
    [
        # A spin prefix is dropped when the rest is a known method; the prefixed spelling stays a key too.
        ("UB3LYP", NONE, {"b3lyp", "ub3lyp"}),
        ("UCCSD(T)", NONE, {"ccsd(t)", "uccsd(t)"}),
        ("RCCSD(T)", NONE, {"ccsd(t)", "rccsd(t)"}),
        ("ROCCSD(T)", NONE, {"ccsd(t)", "roccsd(t)"}),
        # A reference stays a reference: it gains no correlated method.
        ("ROHF", NONE, {"hf", "rohf"}),
        ("UHF", NONE, {"hf", "uhf"}),
        # A functional that merely starts with r or u is not a spin-prefixed shorter one, nor is a different recipe.
        ("RPBE", NONE, {"rpbe"}),
        ("ROCBS-QB3", NONE, {"rocbs-qb3"}),
        ("CBS-QB3", NONE, {"cbs-qb3"}),
        ("R2SCAN", NONE, {"r2scan"}),
        # RI prefix and suffix.
        ("RI-MP2", NONE, {"mp2", "ri-mp2"}),
        ("CCSD(T)-F12/RI", NONE, {"ccsd(t)-f12", "ccsd(t)-f12/ri"}),
        # A trailing core-correlation option, frozen-core or all-electron.
        ("CCSD(T,Full)", NONE, {"ccsd(t)", "ccsd(t,full)"}),
        ("MP2(FC)", NONE, {"mp2", "mp2(fc)"}),
        # A dispersion suffix is dropped only when that dispersion is stated apart.
        ("B3LYP-D3BJ", NONE, {"b3lyp-d3bj"}),
        ("B3LYP-D3BJ", frozenset({"d3_bj"}), {"b3lyp", "b3lyp-d3bj"}),
        ("B3LYP-D3BJ", frozenset({"d3_zero"}), {"b3lyp-d3bj"}),
        ("B3LYP-D3", frozenset({"d3_zero"}), {"b3lyp", "b3lyp-d3"}),
        ("B3LYP-D3", frozenset({"d3_bj"}), {"b3lyp", "b3lyp-d3"}),
        # With no dispersion stated apart, a dispersion-named functional is not its undamped base.
        ("wB97X-D3", NONE, {"wb97x-d3"}),
        ("B97-D3", NONE, {"b97-d3"}),
        # A refitted functional is not its base plus a dispersion, so a dispersion stated apart does not strip it.
        ("wB97X-D3", frozenset({"d3_zero"}), {"wb97x-d3"}),
        ("wB97X-D3BJ", frozenset({"d3_bj"}), {"wb97x-d3bj"}),
        ("wB97M-D3BJ", frozenset({"d3_bj"}), {"wb97m-d3bj"}),
        ("B97-D3", frozenset({"d3_bj"}), {"b97-d3"}),
        ("B97-D", frozenset({"d2"}), {"b97-d"}),
        ("UB97-D3", frozenset({"d3_bj"}), {"b97-d3", "ub97-d3"}),
        # A base plus a dispersion term is the base once the dispersion is stated apart.
        ("PBE0-D3BJ", frozenset({"d3_bj"}), {"pbe0", "pbe0-d3bj"}),
        ("TPSS-D3BJ", frozenset({"d3_bj"}), {"tpss", "tpss-d3bj"}),
        ("B3LYP-D4", frozenset({"d4"}), {"b3lyp", "b3lyp-d4"}),
        ("PWPB95-D3", frozenset({"d3_zero"}), {"pwpb95", "pwpb95-d3"}),
        ("PWPB95-D3BJ", frozenset({"d3_bj"}), {"pwpb95", "pwpb95-d3bj"}),
        # An alias.
        ("PBE1PBE", NONE, {"pbe0", "pbe1pbe"}),
        # Case and surrounding space do not matter.
        ("  ub3lyp ", NONE, {"b3lyp", "ub3lyp"}),
    ],
)
def test_comparison_keys(name: str, dispersions: frozenset[str], expected: set[str]) -> None:
    assert method_comparison_keys(name, dispersions) == expected


def test_combined_forms_compose() -> None:
    keys = method_comparison_keys("RCCSD(T)(Full)")
    assert "ccsd(t)" in keys
    keys = method_comparison_keys("UB3LYP-D3BJ", frozenset({"d3_bj"}))
    assert "b3lyp" in keys


def test_a_prefix_or_suffix_is_dropped_only_when_the_rest_is_a_known_method() -> None:
    every = frozenset({"d2", "d3_bj", "d3_zero", "d4"})
    assert method_comparison_keys("NOTAMETHOD-D3BJ", every) == {"notamethod-d3bj"}
    assert method_comparison_keys("RI-NOTAMETHOD", every) == {"ri-notamethod"}
    assert method_comparison_keys("UNOTAMETHOD", every) == {"unotamethod"}


@pytest.mark.parametrize(
    ("refit", "base", "dispersion"),
    [
        ("wB97X-D3", "wB97X", "d3_zero"),
        ("wB97X-D3", "wB97X", "d3_bj"),
        ("wB97X-D3BJ", "wB97X", "d3_bj"),
        ("wB97M-D3BJ", "wB97M", "d3_bj"),
        ("B97-D3", "B97", "d3_bj"),
        ("B97-D3BJ", "B97", "d3_bj"),
        ("B97-D2", "B97", "d2"),
        ("DSD-BLYP-D3BJ", "DSD-BLYP", "d3_bj"),
    ],
)
def test_a_refitted_dispersion_functional_is_not_its_base(refit: str, base: str, dispersion: str) -> None:
    stated = frozenset({dispersion})
    assert method_comparison_keys(refit, stated).isdisjoint(method_comparison_keys(base, stated))
    assert method_comparison_keys(refit, stated).isdisjoint(method_comparison_keys(base))


def test_refitted_dispersion_functionals_are_known_methods() -> None:
    assert isinstance(REFITTED_DISPERSION_FUNCTIONALS, frozenset)
    for stem in REFITTED_DISPERSION_FUNCTIONALS:
        assert stem in CLASSIFICATION


def test_default_dispersions_is_empty() -> None:
    assert method_comparison_keys("B3LYP-D3BJ") == method_comparison_keys("B3LYP-D3BJ", frozenset())


def test_returns_a_fresh_set() -> None:
    first = method_comparison_keys("UB3LYP")
    first.add("junk")
    assert "junk" not in method_comparison_keys("UB3LYP")


@pytest.mark.parametrize("name", sorted(NOT_SPIN_PREFIXED))
def test_not_spin_prefixed_names_keep_their_own_key(name: str) -> None:
    assert method_comparison_keys(name) == {method_identity_key(name)}


def test_not_spin_prefixed_contents() -> None:
    assert {"rpbe", "r2scan", "revpbe", "uff", "rasscf", "rm1", "reaxff", "rocbs-qb3"} <= NOT_SPIN_PREFIXED
    assert len(NOT_SPIN_PREFIXED) == 21
    assert isinstance(NOT_SPIN_PREFIXED, frozenset)


def test_every_not_spin_prefixed_name_starts_with_a_spin_prefix() -> None:
    # Each entry starts with a spin prefix; the set exists so that none is read as a shorter method.
    for name in NOT_SPIN_PREFIXED:
        assert name.startswith(("ro", "r", "u"))


def test_strip_core_option() -> None:
    assert strip_core_option("CCSD(T,Full)") == "ccsd(t)"
    assert strip_core_option("MP2(FC)") == "mp2"
    assert strip_core_option("MP2(Full)") == "mp2"
    assert strip_core_option("CCSD(T,FC)") == "ccsd(t)"
    assert strip_core_option("  B3LYP ") == "b3lyp"
    assert strip_core_option("CCSD(T)") == "ccsd(t)"


def test_constants() -> None:
    assert METHOD_ALIASES == {"pbe1pbe": "pbe0"}
    assert DISPERSION_SUFFIX_STATED["d3"] == frozenset({"d3_bj", "d3_zero"})
    assert DISPERSION_SUFFIX_STATED["d3bj"] == frozenset({"d3_bj"})
    assert DISPERSION_SUFFIX_STATED["d4"] == frozenset({"d4"})


def test_exported_tables_are_read_only() -> None:
    with pytest.raises(TypeError):
        METHOD_ALIASES["pbe0"] = "pbe"  # type: ignore[index]
    with pytest.raises(TypeError):
        DISPERSION_SUFFIX_STATED["d3"] = frozenset()  # type: ignore[index]
    with pytest.raises(TypeError):
        del METHOD_ALIASES["pbe1pbe"]  # type: ignore[attr-defined]
    assert all(isinstance(v, frozenset) for v in DISPERSION_SUFFIX_STATED.values())
    assert method_comparison_keys("PBE1PBE") == {"pbe1pbe", "pbe0"}


def test_rocbs_qb3_is_not_cbs_qb3() -> None:
    assert method_comparison_keys("ROCBS-QB3").isdisjoint(method_comparison_keys("CBS-QB3"))
    assert method_comparison_keys("rocbsqb3").isdisjoint(method_comparison_keys("cbs-qb3"))


@pytest.mark.parametrize(
    ("name", "stripped"),
    [
        ("UB3LYP", "b3lyp"),
        ("RB3LYP", "b3lyp"),
        ("ROB3LYP", "b3lyp"),
        ("UHF", "hf"),
        ("RHF", "hf"),
        ("ROHF", "hf"),
        ("UMP2", "mp2"),
        ("ROMP2", "mp2"),
        ("UCCSD(T)", "ccsd(t)"),
        ("ROCCSD(T)", "ccsd(t)"),
        ("RCCSD(T)-F12", "ccsd(t)-f12"),
    ],
)
def test_ordinary_spin_variants_still_strip(name: str, stripped: str) -> None:
    assert stripped in method_comparison_keys(name)

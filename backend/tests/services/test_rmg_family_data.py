"""The RMG-database family files kept as data, and the reader that parses them without running them."""

from __future__ import annotations

import hashlib
import json

import pytest
from tckdb_schemas.reaction_family import CANONICAL_REACTION_FAMILIES, TCKDB_REACTION_FAMILIES

from app.chemistry.reaction_families import rmg_groups
from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES, prepare_family
from app.chemistry.reaction_families.rmg_groups import (
    DATA_DIR,
    FamilyDataError,
    family_names,
    load_family,
    parse_adjacency_list,
    parse_family,
)


def test_every_copied_file_matches_its_manifest_digest() -> None:
    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["release_tag"] == "4.0.0"
    assert manifest["release_commit"] == "fc7bb138f9380f1274cc9645ef6586c83dda450e"
    assert manifest["copied_from_commit"].startswith("6391cc4f7")
    assert len(manifest["sha256"]) == manifest["family_count"] == 134
    for name, digest in manifest["sha256"].items():
        raw = (DATA_DIR / "families" / name / "groups.py").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest, name


def test_the_family_set_is_the_rmg_part_of_the_vocabulary_and_only_groups_files_are_copied() -> None:
    assert set(family_names()) == CANONICAL_REACTION_FAMILIES - TCKDB_REACTION_FAMILIES
    copied = sorted(p.name for p in (DATA_DIR / "families").rglob("*") if p.is_file())
    assert set(copied) == {"groups.py"}
    assert (DATA_DIR / "LICENSE.txt").read_text(encoding="utf-8").count("Permission is hereby granted") == 1


def test_every_family_header_parses_without_running_the_file() -> None:
    for name in family_names():
        family = load_family(name)
        assert family.reactant_templates and family.product_templates, name
        assert family.recipe, name
        for template in family.reactant_templates:
            assert family.reactant_alternatives(), name
            assert template in family.entries, (name, template)


def test_a_file_that_does_not_match_the_manifest_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rmg_groups, "manifest", lambda: {"sha256": {"H_Abstraction": "0" * 64}})
    rmg_groups.load_family.cache_clear()
    try:
        with pytest.raises(FamilyDataError):
            load_family("H_Abstraction")
    finally:
        rmg_groups.load_family.cache_clear()


def test_a_non_literal_argument_is_refused_not_evaluated() -> None:
    source = 'template(reactants=[__import__("os").getcwd()], products=["A"], ownReverse=False)\nrecipe(actions=[])\n'
    with pytest.raises(FamilyDataError):
        parse_family("Hostile", source)


def test_the_cation_families_consume_one_electron_and_allow_charged_species() -> None:
    cation = [name for name in family_names() if name.startswith("Cation_")]
    assert len(cation) == 6 and set(cation) <= set(IMPLEMENTED_FAMILIES)
    for name in cation:
        family = load_family(name)
        assert (family.electrons, family.allow_charged_species) == (-1, True), name
    neutral = load_family("H_Abstraction")
    assert (neutral.electrons, neutral.allow_charged_species) == (0, False)


def test_an_electron_count_that_is_not_an_integer_is_refused() -> None:
    with pytest.raises(FamilyDataError):
        parse_family("Toy", FORBIDDEN_SOURCE + 'electrons = "one"\n')


def test_a_family_whose_charge_actions_disagree_with_its_electrons_is_not_checked(monkeypatch) -> None:
    from dataclasses import replace

    from app.chemistry.reaction_families import derivation

    family = load_family("Cation_R_Recombination")
    monkeypatch.setattr(derivation, "load_family", lambda name: replace(family, electrons=0))
    derivation.prepare_family.cache_clear()
    try:
        assert derivation.prepare_family("Cation_R_Recombination") == "charge_actions_disagree_with_electrons"
    finally:
        derivation.prepare_family.cache_clear()


def test_recombination_root_splits_into_its_two_fragments_and_keeps_the_shared_label() -> None:
    family = load_family("R_Recombination")
    (root,) = family.reactant_alternatives()[0]
    parts = root.components()
    assert len(parts) == 2
    assert [a.label for p in parts for a in p.atoms] == ["*", "*"]


def test_a_label_with_a_quote_is_read() -> None:
    family = load_family("1,2_Insertion_carbene")
    assert "RR'" in family.reactant_templates


def test_adjacency_list_properties() -> None:
    group = parse_adjacency_list("1 *1 [Cd,Ct] u[0,1] p0 c0 r1 {2,[S,D]} {3,T}\n2 *2 R!H ux {1,S}\n3 H u0 {1,T}\n")
    first = group.atoms[0]
    assert first.atom_types == {"Cd", "Ct"} and first.radicals == {0, 1} and first.ring == {1}
    assert group.atoms[1].radicals is None
    assert {tuple(sorted(b.orders)) for b in group.bonds} == {("D", "S"), ("T",)}


def test_every_implemented_family_can_be_applied() -> None:
    for name in IMPLEMENTED_FAMILIES:
        prepared = prepare_family(name)
        assert not isinstance(prepared, str), (name, prepared)


FORBIDDEN_SOURCE = '''
template(reactants=["A"], products=["A"], ownReverse=False)
recipe(actions=[])
entry(index=1, label="A", group="1 *1 R u0", kinetics=None)
forbidden(label="bad", group="""
1 *1 R!H u0 {2,[S,D,T]} [3,[S,D,T]}
""", shortDesc="", longDesc="")
forbidden(label="fine", group="""
1 *1 Cs u0
""")
'''


def test_forbidden_groups_are_read_as_text_and_not_parsed_with_the_family() -> None:
    family = parse_family("Toy", FORBIDDEN_SOURCE)
    assert [label for label, _ in family.forbidden] == ["bad", "fine"]
    assert "[3,[S,D,T]}" in family.forbidden[0][1]  # an unreadable group does not stop the family loading


def test_a_non_literal_forbidden_argument_is_refused_not_evaluated() -> None:
    source = FORBIDDEN_SOURCE + 'forbidden(label="x", group=__import__("os").getcwd())\n'
    with pytest.raises(FamilyDataError):
        parse_family("Hostile", source)


def test_every_implemented_family_has_every_forbidden_group_compiled() -> None:
    total = 0
    for name in IMPLEMENTED_FAMILIES:
        prepared = prepare_family(name)
        assert not isinstance(prepared, str), (name, prepared)
        assert len(prepared.forbidden) == len(load_family(name).forbidden), name
        total += len(prepared.forbidden)
    assert total == 346


def test_a_family_with_an_unsupported_forbidden_group_is_not_checked_rather_than_half_applied(monkeypatch) -> None:
    from dataclasses import replace

    from app.chemistry.reaction_families import derivation

    family = load_family("H_Abstraction")
    monkeypatch.setattr(derivation, "load_family", lambda name: replace(family, forbidden=(("odd", "1 *1 Xx u0"),)))
    derivation.prepare_family.cache_clear()
    try:
        reason = derivation.prepare_family("H_Abstraction")
        assert isinstance(reason, str) and reason.startswith("unsupported_group:")
    finally:
        monkeypatch.undo()
        derivation.prepare_family.cache_clear()

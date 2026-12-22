"""The TCKDB family definitions: kept apart from RMG's, digest-checked, and never credited to RMG."""

from __future__ import annotations

import hashlib
import json

import pytest
from tckdb_schemas.reaction_family import CANONICAL_REACTION_FAMILIES

from app.chemistry.reaction_families import rmg_groups
from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES, RMG_IMPLEMENTED_FAMILIES, prepare_family
from app.chemistry.reaction_families.reaction import ParticipantInput, derive_reaction
from tests.services._reaction_family_corpus import reactions as corpus_reactions

NAMES = ("TCKDB_1,1_H2_elimination", "TCKDB_1,2_H2_elimination", "TCKDB_1,2_H_shift")


def _manifest() -> dict:
    return json.loads((rmg_groups.TCKDB_DATA_DIR / "manifest.json").read_text(encoding="utf-8"))


def test_the_definitions_match_their_manifest_and_are_prefixed() -> None:
    manifest = _manifest()
    assert manifest["source"] == "TCKDB" and manifest["version"]
    assert tuple(sorted(manifest["sha256"])) == NAMES == rmg_groups.tckdb_family_names()
    for name, digest in manifest["sha256"].items():
        assert name.startswith("TCKDB_")
        raw = (rmg_groups.TCKDB_DATA_DIR / "families" / name / "groups.py").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest, name
        assert not isinstance(prepare_family(name), str), prepare_family(name)


def test_the_two_sources_do_not_share_a_name_and_make_up_the_vocabulary() -> None:
    rmg = set(rmg_groups.family_names())
    assert len(rmg) == 134 and not rmg & set(NAMES)
    assert rmg | set(NAMES) == set(CANONICAL_REACTION_FAMILIES)
    assert set(RMG_IMPLEMENTED_FAMILIES) == {n for n in rmg if not n.startswith("Surface_")}
    assert len(IMPLEMENTED_FAMILIES) == len(RMG_IMPLEMENTED_FAMILIES) + len(NAMES)
    assert set(IMPLEMENTED_FAMILIES) == set(RMG_IMPLEMENTED_FAMILIES) | set(NAMES)


def test_the_origin_of_every_name_is_read_from_the_manifest_that_holds_it() -> None:
    origins = {name: rmg_groups.family_origin(name) for name in CANONICAL_REACTION_FAMILIES}
    assert {n for n, origin in origins.items() if origin == "tckdb"} == set(NAMES)
    assert set(origins.values()) == {"rmg", "tckdb"}
    assert rmg_groups.family_origin("Not_a_family") is None


def test_the_digest_follows_the_definitions_and_the_version(monkeypatch: pytest.MonkeyPatch) -> None:
    real = rmg_groups.tckdb_family_digest()
    for change in ({"version": "999"}, {"sha256": {**_manifest()["sha256"], NAMES[0]: "0" * 64}}):
        monkeypatch.setattr(rmg_groups, "tckdb_manifest", lambda change=change: {**_manifest(), **change})
        assert rmg_groups.tckdb_family_digest() != real


def test_a_definition_that_does_not_match_its_manifest_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    tampered = {**_manifest(), "sha256": {**_manifest()["sha256"], NAMES[0]: "0" * 64}}
    monkeypatch.setattr(rmg_groups, "tckdb_manifest", lambda: tampered)
    rmg_groups.load_family.cache_clear()
    try:
        with pytest.raises(rmg_groups.FamilyDataError):
            rmg_groups.load_family(NAMES[0])
    finally:
        rmg_groups.load_family.cache_clear()


def test_no_reaction_of_the_rmg_model_gets_a_tckdb_family() -> None:
    """Every reaction of the formic-acid model, the ones of families RMG labels included (the fixture has its own)."""
    found = []
    for reaction in corpus_reactions():
        result = derive_reaction(
            [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in reaction.reactants],
            [ParticipantInput(s.smiles, s.charge, s.multiplicity, True) for s in reaction.products],
            with_evidence=False,
        )
        found += [(reaction.equation, m.family) for m in result.matches if m.family in NAMES]
    assert len(corpus_reactions()) >= 1100
    assert not found

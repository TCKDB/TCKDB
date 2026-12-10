"""The fail-closed guard of a selection: a reference-tier record named as a candidate or the answer fails the request."""

from __future__ import annotations

import pytest

from app.db.models.common import StatmechModelScopeKind
from app.db.models.statmech_declaration import StatmechModelDeclaration
from app.schemas.reads.scientific_selection_common import ProductSelectionAnswer
from app.services.scientific_read.ref_guard import (
    SELECTION_FAMILIES,
    ReferenceSubjectShown,
    refuse_reference_selection_subjects,
)
from tests.services.scientific_read._factories import make_conformer_group, make_literature
from tests.services.scientific_read._reference_world import build_reference_world

#: ``(family, key that holds the ref, world key prefix)``.
SUBJECTS = [
    ("thermo", "thermo_ref", "thm"),
    ("kinetics", "kinetics_ref", "kin"),
    ("statmech", "candidate_ref", "sm"),
    ("network", "solve_ref", "nsolve"),
    ("network", "kinetics_refs", "nkin"),
]
IDS = ["thermo", "kinetics", "statmech", "solve", "fit"]


def doc(key: str, ref: str) -> dict:
    return {"candidates": [{key: [ref] if key.endswith("refs") else ref}]}


@pytest.fixture
def world(db_session):
    return build_reference_world(db_session)


@pytest.mark.parametrize(("family", "key", "prefix"), SUBJECTS, ids=IDS)
def test_a_reference_record_at_a_subject_key_raises(db_session, world, family, key, prefix):
    with pytest.raises(ReferenceSubjectShown):
        refuse_reference_selection_subjects(db_session, doc(key, world.ref(f"{prefix}_r")), family=family)


@pytest.mark.parametrize(("family", "key", "prefix"), SUBJECTS, ids=IDS)
def test_a_scientific_record_passes_and_is_counted(db_session, world, family, key, prefix):
    """A guard that checked nothing would pass too: the count says it looked."""
    assert refuse_reference_selection_subjects(db_session, doc(key, world.ref(f"{prefix}_s")), family=family) == 1


def test_a_reference_declaration_is_judged_through_its_statmech(db_session, world):
    entry = world.extra["species_entry"]
    declarations = {}
    for key in ("sm_s", "sm_r"):
        row = StatmechModelDeclaration(
            statmech_id=world.records[key].id,
            schema_version=1,
            scope_kind=StatmechModelScopeKind.basin,
            conformer_group_id=make_conformer_group(db_session, entry).id,
            literature_id=make_literature(db_session).id,
            recipe={},
            content_hash="d" * 64,
        )
        db_session.add(row)
        db_session.flush()
        declarations[key] = row.public_ref
    assert refuse_reference_selection_subjects(db_session, doc("candidate_ref", declarations["sm_s"]), family="statmech") == 1
    with pytest.raises(ReferenceSubjectShown):
        refuse_reference_selection_subjects(db_session, doc("candidate_ref", declarations["sm_r"]), family="statmech")


def test_a_bundle_node_names_its_solve(db_session, world):
    reference = f"{world.ref('nsolve_r')}/product_set"
    with pytest.raises(ReferenceSubjectShown):
        refuse_reference_selection_subjects(db_session, {"selection": {"node_ref": reference}}, family="network")


def test_nested_evidence_is_not_a_candidate(db_session, world):
    """A supersession notice or an ensemble member may name a reference record; only the candidates are judged."""
    document = {
        "candidates": [
            {
                "candidate_ref": world.ref("sm_s"),
                "supersession": {"superseded_by": world.ref("sm_r")},
                "members": [world.ref("sm_r")],
            }
        ],
        "request": {"model_refs": [world.ref("sm_r")]},
    }
    assert refuse_reference_selection_subjects(db_session, document, family="statmech") == 1


def test_only_the_family_and_its_keys_are_read(db_session, world):
    assert refuse_reference_selection_subjects(db_session, doc("thermo_ref", world.ref("kin_r")), family="thermo") == 0
    assert refuse_reference_selection_subjects(db_session, {"note": world.ref("thm_r")}, family="thermo") == 0
    assert refuse_reference_selection_subjects(db_session, {"candidates": []}, family="thermo") == 0


def test_every_product_selection_response_has_a_guard_family():
    families = {"ThermoSelectionResponse": "thermo", "KineticsSelectionResponse": "kinetics",
                "StatmechSelectionResponse": "statmech", "NetworkSelectionResponse": "network"}
    assert {c.__name__ for c in ProductSelectionAnswer.__subclasses__()} == set(families)
    assert set(families.values()) == set(SELECTION_FAMILIES)

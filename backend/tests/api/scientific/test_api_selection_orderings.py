"""``GET /scientific/selection-orderings`` and ``/{ordering_ref}``: the published orderings, public and read-only."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tckdb_schemas.selection_ordering import OrderingRules, rules_digest

from app.db.models.selection_ordering import SelectionOrdering
from app.services.public_refs import generate_ref_for
from app.services.selection_orderings import (
    SEEDED_DEFAULT_NAME,
    SEEDED_DEFAULT_RULES,
    SEEDED_DEFAULT_VERSION,
    OrderingFault,
    resolve_ordering,
)

BASE = "/api/v1/scientific/selection-orderings"
MIGRATION = Path(__file__).parents[3] / "alembic" / "versions" / "c7a4e9d2b6f1_selection_orderings.py"


def test_the_list_holds_the_seeded_default_with_its_rules_and_is_public(client):
    response = client.get(BASE)
    assert response.status_code == 200, response.text
    records = response.json()["records"]
    assert [r["name"] for r in records] == [SEEDED_DEFAULT_NAME]
    card = records[0]
    assert card["version"] == 1 and card["author_kind"] == "instance" and card["is_instance_default"] is True
    assert card["rule_vocabulary"] == {"name": "selection_ordering_rules", "version": 1}
    assert [r["kind"] for r in card["rules"]] == ["review_rank", "method_group", "deposited_at"]
    assert re.fullmatch(r"[0-9a-f]{64}", card["rules_digest"]) and card["ordering_ref"].startswith("ord_")
    assert len(card["explanation"]) == 3 and "cc_benchmark" in card["explanation"][1]


def test_one_ordering_is_read_by_ref_and_unknown_or_foreign_refs_are_refused(client):
    card = client.get(BASE).json()["records"][0]
    detail = client.get(f"{BASE}/{card['ordering_ref']}")
    assert detail.status_code == 200 and detail.json()["record"] == card
    missing = client.get(f"{BASE}/ord_aaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert missing.status_code == 404 and missing.json()["code"] == "handle_not_found"
    foreign = client.get(f"{BASE}/spe_aaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert foreign.status_code == 422 and foreign.json()["code"] == "handle_type_mismatch"
    assert client.get(f"{BASE}/1").status_code == 422  # an integer id is never accepted


def test_there_is_no_write_route(client):
    ref = client.get(BASE).json()["records"][0]["ordering_ref"]
    for method, url in (("post", BASE), ("put", f"{BASE}/{ref}"), ("patch", f"{BASE}/{ref}"), ("delete", f"{BASE}/{ref}")):
        assert getattr(client, method)(url).status_code in (404, 405)


def test_a_published_version_cannot_be_updated_deleted_or_truncated(db_session):
    for statement in (
        "UPDATE selection_ordering SET name = 'other'",
        "DELETE FROM selection_ordering",
        "TRUNCATE selection_ordering CASCADE",
    ):
        with pytest.raises(DBAPIError):
            with db_session.begin_nested():
                db_session.execute(text(statement))


def test_the_migration_seed_is_the_backend_constant_with_its_digest_and_content_derived_ref(db_session):
    source = MIGRATION.read_text(encoding="utf-8")
    digest = re.search(r'_SEED_DIGEST = "([0-9a-f]{64})"', source).group(1)
    ref = re.search(r'_SEED_REF = "(ord_[0-9a-z]+)"', source).group(1)
    assert digest == rules_digest(SEEDED_DEFAULT_RULES)
    row = SelectionOrdering(name=SEEDED_DEFAULT_NAME, version=SEEDED_DEFAULT_VERSION, rules_digest=digest)
    assert generate_ref_for(row) == ref
    stored = db_session.query(SelectionOrdering).filter_by(name=SEEDED_DEFAULT_NAME).one()
    assert stored.public_ref == ref and stored.rules_digest == digest
    assert OrderingRules.model_validate(stored.rules) == OrderingRules.model_validate(SEEDED_DEFAULT_RULES)
    literal = re.search(r"_SEED_RULES = (\[.*?\n\])\n", source, re.S).group(1)
    assert OrderingRules.model_validate(ast.literal_eval(literal)).digest() == digest


def test_an_ordering_row_that_no_longer_reads_as_published_is_a_server_fault_not_a_fallback(db_session):
    spec = resolve_ordering(db_session, None)
    assert spec.label == "tckdb_default v1"
    row = db_session.query(SelectionOrdering).one()
    db_session.execute(text("ALTER TABLE selection_ordering DISABLE TRIGGER trg_append_only_selection_ordering"))
    try:
        db_session.execute(text("UPDATE selection_ordering SET rules_digest = repeat('0', 64)"))
        db_session.expire(row)
        with pytest.raises(OrderingFault, match="digest"):
            resolve_ordering(db_session, None)
    finally:
        db_session.execute(text("ALTER TABLE selection_ordering ENABLE TRIGGER trg_append_only_selection_ordering"))


def test_the_default_pointer_is_one_row_under_the_instance_scope(db_session):
    assert db_session.execute(text("SELECT scope FROM selection_ordering_default")).scalars().all() == ["instance"]
    with pytest.raises(DBAPIError):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE selection_ordering_default SET scope = 'other'"))


def test_no_user_identifier_appears_in_the_response(client):
    assert "created_by" not in json.dumps(client.get(BASE).json())

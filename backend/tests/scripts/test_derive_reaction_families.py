"""``derive_reaction_families.py``: dry-run, apply, stale-version recompute, idempotence, and the guard.

Runs the script's ``main()`` against the pytest transaction (the same device ``test_backfill_assumed_tau.py`` uses), so
nothing here writes to a real database.
"""

from __future__ import annotations

import contextlib
import importlib.util
import pathlib
import sys

import pytest
from sqlalchemy import func, select

from app.chemistry.reaction_families.derivation import METHOD_VERSION
from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute, RecordReviewStatus, SubmissionRecordType
from app.db.models.reaction import ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from tests.services.scientific_read._factories import set_review

_SCRIPT = pathlib.Path(__file__).parents[2] / "scripts" / "ops" / "derive_reaction_families.py"
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
RECOMBINATION = ([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)])
TRIPLET_CARBENE = ([("[CH2]", 3), ("C", 1)], [("CC", 1)])


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("derive_reaction_families", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _SessionProxy:
    """The test's own session, wearing the shape ``main`` expects (factory, context manager, ``commit``)."""

    def __init__(self, session) -> None:
        self._session = session

    def __getattr__(self, name):
        return getattr(self._session, name)

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def begin(self):
        return contextlib.nullcontext()


def _run(script, monkeypatch, db_session, *argv, db_name: str = "tckdb_test_derive_families"):
    import app.api.deps as deps
    from app.api.config import settings

    monkeypatch.setattr("sys.argv", ["derive_reaction_families.py", *argv], raising=False)
    monkeypatch.setattr(deps, "SessionLocal", _SessionProxy(db_session))
    monkeypatch.setattr(settings, "db_name", db_name)
    return script.main()


def _side(*specs: tuple[str, int]) -> list[dict]:
    return [{"species_entry": {"smiles": s, "charge": 0, "multiplicity": m}} for s, m in specs]


def _deposit(client, reactants, products, **family) -> int:
    response = client.post(
        "/api/v1/uploads/reactions", json={"reactants": _side(*reactants), "products": _side(*products), **family}
    )
    assert response.status_code == 201, response.text[:400]
    return response.json()["id"]


def _counts(capsys) -> dict[str, int]:
    out = capsys.readouterr().out
    return {
        line.split(":")[0].strip(): int(line.split(":")[1])
        for line in out.splitlines()
        if line.startswith("  ") and ":" in line
    }


@pytest.fixture
def entries(client, db_session):
    """Three entries: one missing its kept derivation, one computed under another version, one current."""
    missing = _deposit(client, *ABSTRACTION)
    stale = _deposit(client, *RECOMBINATION)
    current = _deposit(client, *TRIPLET_CARBENE)
    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, missing))
    db_session.get(ReactionEntryFamilyDerivation, stale).method_version = "another-version"
    db_session.flush()
    db_session.expire_all()
    return {"missing": missing, "stale": stale, "current": current}


def _header(db_session, entry_id):
    db_session.expire_all()
    return db_session.get(ReactionEntryFamilyDerivation, entry_id)


def test_a_dry_run_counts_each_state_and_writes_nothing(script, monkeypatch, db_session, entries, capsys) -> None:
    before = db_session.scalar(select(func.count()).select_from(ReactionEntryFamilyDerivation))

    for argv in ((), ("--dry-run",)):
        assert _run(script, monkeypatch, db_session, *argv) == 0
        counts = _counts(capsys)
        assert counts["missing"] >= 1 and counts["stale_version"] >= 1 and counts["current"] >= 1
        assert counts["stale_inputs"] == 0

    assert db_session.scalar(select(func.count()).select_from(ReactionEntryFamilyDerivation)) == before
    assert _header(db_session, entries["missing"]) is None
    assert _header(db_session, entries["stale"]).method_version == "another-version"


def test_apply_fills_what_is_missing_and_recomputes_what_was_computed_under_another_version(
    script, monkeypatch, db_session, entries, capsys
) -> None:
    assert _run(script, monkeypatch, db_session, "--apply", "--batch-size", "1") == 0
    capsys.readouterr()

    assert _header(db_session, entries["missing"]).method_version == METHOD_VERSION
    assert _header(db_session, entries["stale"]).method_version == METHOD_VERSION
    rows = db_session.execute(
        select(ReactionFamily.name)
        .join(ReactionEntryDerivedFamily, ReactionEntryDerivedFamily.reaction_family_id == ReactionFamily.id)
        .where(ReactionEntryDerivedFamily.reaction_entry_id.in_([entries["missing"], entries["stale"]]))
    ).scalars()
    assert sorted(rows) == ["H_Abstraction", "R_Recombination"]


def test_a_second_apply_finds_nothing_to_do(script, monkeypatch, db_session, entries, capsys) -> None:
    assert _run(script, monkeypatch, db_session, "--apply") == 0
    capsys.readouterr()

    assert _run(script, monkeypatch, db_session, "--apply") == 0
    counts = _counts(capsys)
    assert counts["missing"] == counts["stale_version"] == counts["stale_inputs"] == 0
    assert counts["current"] >= 3


def test_an_entry_whose_inputs_changed_is_found_and_recomputed(script, monkeypatch, db_session, entries, capsys) -> None:
    db_session.get(ReactionEntryFamilyDerivation, entries["current"]).inputs_digest = "0" * 64
    db_session.flush()

    assert _run(script, monkeypatch, db_session) == 0
    assert _counts(capsys)["stale_inputs"] == 1

    assert _run(script, monkeypatch, db_session, "--apply") == 0
    capsys.readouterr()
    assert _run(script, monkeypatch, db_session) == 0
    assert _counts(capsys)["stale_inputs"] == 0


def test_apply_replaces_the_rows_of_an_entry_instead_of_adding_to_them(script, monkeypatch, db_session, entries) -> None:
    family = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "Disproportionation"))
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=entries["stale"],
            reaction_family_id=family,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.as_written,
        )
    )
    db_session.flush()

    assert _run(script, monkeypatch, db_session, "--apply") == 0

    db_session.expire_all()
    names = db_session.scalars(
        select(ReactionFamily.name)
        .join(ReactionEntryDerivedFamily, ReactionEntryDerivedFamily.reaction_family_id == ReactionFamily.id)
        .where(ReactionEntryDerivedFamily.reaction_entry_id == entries["stale"])
    ).all()
    assert names == ["R_Recombination"]


def test_apply_refuses_a_database_that_is_not_a_test_database_without_the_deployed_flag(
    script, monkeypatch, db_session, entries, capsys
) -> None:
    assert _run(script, monkeypatch, db_session, "--apply", db_name="tckdb") == 2
    assert "Refusing --apply" in capsys.readouterr().err
    assert _header(db_session, entries["missing"]) is None

    assert _run(script, monkeypatch, db_session, "--apply", "--i-know-this-is-deployed", db_name="tckdb") == 0
    assert _header(db_session, entries["missing"]) is not None


def test_a_dry_run_is_allowed_on_a_deployed_database(script, monkeypatch, db_session, entries) -> None:
    assert _run(script, monkeypatch, db_session, db_name="tckdb") == 0


def test_the_output_is_counts_only(script, monkeypatch, db_session, entries, capsys) -> None:
    import re

    assert _run(script, monkeypatch, db_session, "--apply") == 0
    lines = capsys.readouterr().out.splitlines()

    shapes = (
        r"\d+ reaction entries\.",
        r"  (current|missing|stale_version|stale_inputs): \d+",
        r"Derived \d+ of \d+ entries that were not current\.",
    )
    assert lines and all(any(re.fullmatch(shape, line) for shape in shapes) for line in lines), lines


def test_rows_under_an_approved_entry_can_be_replaced(script, monkeypatch, db_session, entries) -> None:
    """The derived rows are recomputable, not frozen by the accepted-science rules."""
    approved = entries["stale"]
    set_review(
        db_session,
        record_type=SubmissionRecordType.reaction_entry,
        record_id=approved,
        status=RecordReviewStatus.approved,
    )

    assert _run(script, monkeypatch, db_session, "--apply") == 0

    assert _header(db_session, approved).method_version == METHOD_VERSION

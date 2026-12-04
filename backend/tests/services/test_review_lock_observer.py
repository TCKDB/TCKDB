"""The runtime check on review-row updates sees each way of writing a row that the source scan misses."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, SubmissionRecordType
from app.services.record_review import RecordRef, ensure_record_review
from tests import review_lock_observer
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

T = SubmissionRecordType

FORMS = """
from sqlalchemy import text

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.record_review import (
    RecordRef, ReviewChains, get_record_review, get_reviews_for_records, set_record_review_status,
)
from app.services.review_row_locks import lock_reviews

T = SubmissionRecordType


def locked_first(session, ref, other, actor):
    lock_reviews(session, [(ref.record_type, ref.record_id)])
    get_record_review(session, record_type=ref.record_type, record_id=ref.record_id).note = "x"
    session.flush()


def loop_over_a_lookup(session, ref, other, actor):
    for row in get_reviews_for_records(session, targets=[ref]).values():
        row.note = "x"
    session.flush()


def dict_indexed_row(session, ref, other, actor):
    rows = get_reviews_for_records(session, targets=[ref])
    rows[(ref.record_type, ref.record_id)].note = "x"
    session.flush()


def query_update(session, ref, other, actor):
    session.query(RecordReview).filter(
        RecordReview.record_type == ref.record_type, RecordReview.record_id == ref.record_id
    ).update({"note": "x"})


def schema_qualified_sql(session, ref, other, actor):
    session.execute(
        text(
            "UPDATE public.record_review SET note = 'x' "
            "WHERE record_id = :i AND record_type = CAST(:t AS submission_record_type)"
        ),
        {"i": ref.record_id, "t": ref.record_type.value},
    )


def setattr_form(session, ref, other, actor):
    row = get_record_review(session, record_type=ref.record_type, record_id=ref.record_id)
    setattr(row, "status", RecordReviewStatus.under_review)
    session.flush()


def an_unrelated_lock(session, ref, other, actor):
    lock_reviews(session, [])
    lock_reviews(session, [(other.record_type, other.record_id)])
    get_record_review(session, record_type=ref.record_type, record_id=ref.record_id).note = "x"
    session.flush()


def a_caller_that_says_it_holds_the_locks(session, ref, other, actor):
    set_record_review_status(
        session,
        record_type=ref.record_type,
        record_id=ref.record_id,
        status=RecordReviewStatus.under_review,
        actor=actor,
        chains=ReviewChains({}, {}),
    )
"""


@pytest.fixture
def forms(tmp_path: Path):
    path = tmp_path / "forms.py"
    path.write_text(FORMS)
    spec = importlib.util.spec_from_file_location("review_lock_forms", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    review_lock_observer.ENFORCED.append(str(tmp_path))
    review_lock_observer.drain()
    try:
        yield module
    finally:
        review_lock_observer.ENFORCED.remove(str(tmp_path))
        review_lock_observer.drain()


@pytest.fixture
def world(db_session):
    entry = make_species_entry(db_session, make_species(db_session))
    first, second = (make_thermo_scalar(db_session, species_entry=entry) for _ in range(2))
    for thermo in (first, second):
        ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    actor = AppUser(username="observer-curator", role=AppUserRole.curator)
    db_session.add(actor)
    db_session.flush()
    return RecordRef(T.thermo, first.id), RecordRef(T.thermo, second.id), actor


def test_a_row_locked_through_the_helper_first_is_not_reported(db_session, forms, world) -> None:
    ref, other, actor = world

    forms.locked_first(db_session, ref, other, actor)

    assert review_lock_observer.drain() == []


@pytest.mark.parametrize(
    "form",
    [
        "loop_over_a_lookup",
        "dict_indexed_row",
        "query_update",
        "schema_qualified_sql",
        "setattr_form",
        "an_unrelated_lock",
        "a_caller_that_says_it_holds_the_locks",
    ],
)
def test_each_way_of_updating_a_row_without_its_lock_is_reported(db_session, forms, world, form) -> None:
    ref, other, actor = world

    getattr(forms, form)(db_session, ref, other, actor)

    reported = review_lock_observer.drain()
    assert len(reported) == 1, reported
    assert f"thermo:{ref.record_id}" in reported[0]
    assert f"thermo:{other.record_id}" not in reported[0]


def test_a_statement_from_a_test_is_not_held_to_the_rule(db_session, world) -> None:
    ref, _, _ = world

    db_session.execute(
        text("UPDATE record_review SET note = 'x' WHERE record_id = :i AND record_type = 'thermo'"),
        {"i": ref.record_id},
    )

    assert review_lock_observer.drain() == []

"""The review-visibility primitives apply the reference-tier wall, and only under the wall."""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import select

from app.db.models.common import EvidenceBasis, RecordReviewStatus, ScientificOriginKind, SubmissionRecordType
from app.db.models.statmech import Statmech
from app.services.evidence_basis import APPROVABLE_BASES, SCIENTIFIC_RECORD_BASES
from app.services.scientific_read import reference_tier
from app.services.scientific_read.common import fetch_review_badges, shown_in_list, visible_statuses
from app.services.scientific_read.hidden_by_default import hidden_by_default_block
from app.services.scientific_read.profile import (
    EXPLORATORY,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.sql_review import join_review, visible_review_filter
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_statmech,
    next_inchi_key,
    set_review,
)

SM = SubmissionRecordType.statmech
ALL = set(RecordReviewStatus)


@pytest.fixture
def walled():
    token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True))
    yield
    reset_current_read_profile(token)


def _two_statmechs(session):
    entry = make_species_entry(session, make_species(session, inchi_key=next_inchi_key("PRM")))
    return make_statmech(session, species_entry=entry), make_statmech(session, species_entry=entry, backed=False)


def _visible_ids(session, visible=ALL):
    stmt, review = join_review(select(Statmech.id), Statmech.id, SM)
    stmt = stmt.where(visible_review_filter(review, visible, record_type=SM))
    return set(session.scalars(stmt))


def test_scientific_bases_are_the_approvable_bases():
    """The wall's population and the approval rule are one set; a change to either must change both."""
    assert SCIENTIFIC_RECORD_BASES == APPROVABLE_BASES == frozenset({EvidenceBasis.calculations_with_outputs})


def test_a_missing_basis_is_reference_tier():
    assert reference_tier.is_reference_tier(None)
    assert reference_tier.is_reference_tier(EvidenceBasis.calculations)
    assert not reference_tier.is_reference_tier(EvidenceBasis.calculations_with_outputs)


def test_the_sql_filter_drops_reference_rows_under_the_wall(db_session, walled):
    """Kills: removing the basis predicate from ``visible_review_filter``."""
    scientific, reference = _two_statmechs(db_session)
    assert _visible_ids(db_session) == {scientific.id}


def test_the_sql_filter_is_unchanged_without_the_wall(db_session):
    scientific, reference = _two_statmechs(db_session)
    assert _visible_ids(db_session) == {scientific.id, reference.id}


def test_a_record_without_a_review_row_is_reference_tier(db_session, walled):
    """A row that was never stamped has no scientific basis, so it is left out."""
    from app.db.models.common import ScientificOriginKind

    scientific, _reference = _two_statmechs(db_session)
    bare = Statmech(species_entry_id=scientific.species_entry_id, scientific_origin=ScientificOriginKind.computed)
    db_session.add(bare)
    db_session.flush()
    assert bare.id not in _visible_ids(db_session)
    assert scientific.id in _visible_ids(db_session)


def test_badges_carry_the_stored_basis_and_the_python_filter_uses_it(db_session, walled):
    scientific, reference = _two_statmechs(db_session)
    badges = fetch_review_badges(db_session, record_type=SM, record_ids=[scientific.id, reference.id])
    visible = visible_statuses(min_review_status=None, include_rejected=False, include_deprecated=False)
    assert [shown_in_list(badges[i], visible, SM) for i in (scientific.id, reference.id)] == [True, False]
    assert not badges[scientific.id].reference_tier
    assert badges[reference.id].reference_tier


def test_a_badge_built_without_the_basis_reads_as_reference_tier():
    """Fail closed: a badge nobody stamped is not a scientific one."""
    from app.schemas.reads.scientific_common import RecordReviewBadge

    assert RecordReviewBadge(status=RecordReviewStatus.not_reviewed).reference_tier


def test_a_non_product_type_is_never_walled(walled):
    assert not reference_tier.wall_active(SubmissionRecordType.calculation)
    assert reference_tier.wall_active(SubmissionRecordType.thermo)


def test_the_hidden_by_default_block_does_not_count_reference_records(db_session, walled):
    """The hidden-by-default counts describe what the request would otherwise list: scientific records."""
    scientific, reference = _two_statmechs(db_session)
    set_review(db_session, record_type=SM, record_id=reference.id, status=RecordReviewStatus.rejected)

    def counts():
        block = hidden_by_default_block(
            db_session,
            record_type=SM,
            ids=select(Statmech.id),
            include_rejected=False,
            include_deprecated=False,
        )
        return dict(block.counts)

    assert counts()["rejected"] == 0
    set_review(db_session, record_type=SM, record_id=scientific.id, status=RecordReviewStatus.rejected)
    assert counts()["rejected"] == 1


def test_the_count_is_over_the_status_the_request_would_have_listed(db_session, walled):
    scientific, reference = _two_statmechs(db_session)
    statuses = reference_tier.count_statuses(include_rejected=False, include_deprecated=False)
    count = reference_tier.reference_count_sql(
        db_session, record_type=SM, ids=select(Statmech.id), statuses=statuses
    )
    assert count == 1
    assert reference_tier.reference_count_sql(db_session, record_type=SM, ids=[reference.id], statuses=statuses) == 1
    assert reference_tier.reference_count_sql(db_session, record_type=SM, ids=[scientific.id], statuses=statuses) == 0


@pytest.fixture
def reference_listing():
    token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True, listing="reference"))
    yield
    reset_current_read_profile(token)


def test_the_listing_view_flips_the_population_primitives(db_session, reference_listing):
    """Under the reference listing the population primitives keep reference-tier rows only (the badge check and the SQL)."""
    scientific, reference = _two_statmechs(db_session)
    assert _visible_ids(db_session) == {reference.id}
    badges = fetch_review_badges(db_session, record_type=SM, record_ids=[scientific.id, reference.id])
    assert not shown_in_list(badges[scientific.id], ALL, SM)
    assert shown_in_list(badges[reference.id], ALL, SM)


def test_only_the_population_primitives_switch_under_the_reference_listing(db_session, reference_listing):
    """Kills: a listing view that leaks into the counts, the floor or the evidence rule (they stay scientific)."""
    from app.services.scientific_read.common import evidence_withheld_predicate, review_floor_predicate

    scientific, reference = _two_statmechs(db_session)
    assert reference_tier.listing_is_reference()
    # The evidence rule withholds a reference record from a shown record's links whichever list is being built.
    withheld = evidence_withheld_predicate(Statmech.id, SM)
    assert set(db_session.scalars(select(Statmech.id).where(withheld, Statmech.id.in_([scientific.id, reference.id])))) == {
        reference.id
    }
    # The record floor counts scientific records, so an availability facet still reads false for a reference one.
    floor = review_floor_predicate(Statmech.id, SM)
    assert set(db_session.scalars(select(Statmech.id).where(floor, Statmech.id.in_([scientific.id, reference.id])))) == {
        scientific.id
    }
    ids = reference_tier.reference_ids(db_session, record_type=SM, record_ids=[scientific.id, reference.id])
    assert ids == {reference.id}


def test_the_listing_view_does_not_touch_other_record_types(db_session, reference_listing):
    """A species entry is judged by its status alone under either listing."""
    from app.db.models.species import SpeciesEntry

    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("PRN")))
    stmt, review = join_review(select(SpeciesEntry.id), SpeciesEntry.id, SubmissionRecordType.species_entry)
    stmt = stmt.where(visible_review_filter(review, ALL, record_type=SubmissionRecordType.species_entry))
    assert entry.id in set(db_session.scalars(stmt))


def test_the_listing_drops_the_profile_floor(db_session):
    """The reference list shows what the count counts: the request's own statuses, not the curated floor."""
    from app.db.models.common import ProfileRecommendation, ReadProfile
    from app.services.scientific_read.common import visible_statuses
    from app.services.scientific_read.profile import CURATED

    for listing, expected in (("scientific", {RecordReviewStatus.approved}), ("reference", None)):
        token = set_current_read_profile(dataclasses.replace(CURATED, reference_wall=True, listing=listing))
        try:
            got = visible_statuses(min_review_status=None, include_rejected=False, include_deprecated=False)
        finally:
            reset_current_read_profile(token)
        if expected is not None:
            assert got == expected
        else:
            assert RecordReviewStatus.not_reviewed in got and RecordReviewStatus.approved in got
    assert ReadProfile.curated and ProfileRecommendation.approved_floor_only


def test_reported_as_covers_every_origin_and_solve_kind():
    """Kills: an origin or solve kind that the reference item's ``reported_as`` cannot say."""
    import typing

    from app.db.models.common import NetworkSolveKind, ScientificOriginKind
    from app.schemas.reads.scientific_common import ReportedAs

    assert {k.value for k in ScientificOriginKind} | {k.value for k in NetworkSolveKind} == set(typing.get_args(ReportedAs))


def test_a_reference_item_without_stored_facts_fails_the_list(db_session):
    """Kills: a missing fact that is labelled ``reported`` / ``none`` instead of failing the request."""
    from app.services.scientific_read import reference_list

    assert reference_list.reference_facts(db_session, ["thm_unknown", "zzz_unknown"]) == {}
    with pytest.raises(reference_list.ReferenceFactsMissing):
        reference_list.stored_fact({}, "thm_unknown", "reference_records[*]")
    with pytest.raises(reference_list.ReferenceFactsMissing):
        reference_list.stored_fact({}, None, "reference_records[*]")
    fact = (ScientificOriginKind.computed.value, EvidenceBasis.none)
    assert reference_list.stored_fact({"thm_a": fact}, "thm_a", "x") == fact


def test_reference_only_species_entry_sql_matches_the_orm_predicate(db_session):
    """Kills: a raw-SQL form of the entry predicate that drifts from the ORM one it is compiled from."""
    from sqlalchemy import text

    from tests.services.scientific_read._reference_world import build_entry_world

    world = build_entry_world(db_session)
    keys = ("sci", "ref", "empty", "calc", "mix_sci", "mix_ref")
    ids = [world.entries[k].id for k in keys]
    predicate = reference_tier.reference_only_species_entry_sql("se.id")
    raw = set(
        db_session.scalars(
            text(f"SELECT se.id FROM species_entry AS se WHERE se.id = ANY(:ids) AND {predicate}"), {"ids": ids}
        )
    )
    orm = reference_tier.reference_only_entry_ids(db_session, SubmissionRecordType.species_entry, ids)
    assert raw == orm == {world.entries["ref"].id, world.entries["mix_ref"].id}

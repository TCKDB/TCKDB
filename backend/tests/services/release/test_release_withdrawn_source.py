"""A release recommends no record resting on a rejected or deprecated source, and each selected line says what it rests on."""

from __future__ import annotations

import json
import re
from contextlib import contextmanager

import pytest
from sqlalchemy import event, text

from app.db.models.common import DatasetReleaseStatus, RecordReviewStatus, SubmissionRecordType
from app.db.models.network_pdep import NetworkSolveTransport
from app.schemas.reads.scientific_common import RestsOn
from app.services.record_review import set_record_review_status
from app.services.release import artifacts as artifacts_module
from app.services.release import curation as curation_module
from app.services.release.artifacts import render_artifacts
from app.services.release.curation import (
    ReleaseCurationError,
    add_selection,
    create_release,
    publish_release,
    resolve_selectable_record,
    supersede_selection,
)
from app.services.release.manifest import (
    freeze_manifest,
    render_manifest_document,
    snapshot_from_manifest,
    verify_release,
)
from app.services.scientific_read import profile as profile_module
from tests._approval_sources_world import T, deep_world, linked_calculations, stand
from tests.services.release._attest import deposit_and_attest
from tests.services.release._earlier_format import freeze_under_format_four
from tests.services.release._ts_statmech import make_ts_entry
from tests.services.scientific_read._backing import BACKING_LOGS, back_before_approval, store_backing_logs
from tests.services.scientific_read._factories import (
    make_kinetics,
    make_network,
    make_network_solve,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)

THERMO = SubmissionRecordType.thermo
STATMECH = SubmissionRecordType.statmech
SPECIES = SubmissionRecordType.species_entry
CODE = "selection_source_withdrawn"
WITHDRAWN = (RecordReviewStatus.rejected, RecordReviewStatus.deprecated)


# ---------------------------------------------------------------------------
# Worlds
# ---------------------------------------------------------------------------


def _approve(session, curator, record_type, record_id):
    back_before_approval(session, record_type, record_id, RecordReviewStatus.approved)
    set_record_review_status(
        session,
        record_type=record_type,
        record_id=record_id,
        status=RecordReviewStatus.approved,
        actor=curator,
        note="approved for release fixture",
    )


def _attested_thermo(session, curator, *, entry=None, statmech=None, h298=-10.0):
    """An approved, backed, licensed thermo of its own species entry (or of ``entry``)."""
    logs_before = frozenset(BACKING_LOGS)
    entry = entry or make_species_entry(session, make_species(session))
    thermo = make_thermo_scalar(
        session,
        species_entry=entry,
        h298_kj_mol=h298,
        s298_j_mol_k=250.0,
        statmech_id=statmech.id if statmech is not None else None,
        backed=None,
    )
    _approve(session, curator, THERMO, thermo.id)
    deposit_and_attest(session, depositor=curator, records=[(THERMO, thermo.id)])
    store_backing_logs(logs_before)
    return thermo


def _freq_of(session, record_type, record_id) -> int:
    (freq_id,) = [c for c, role in linked_calculations(session, record_type, record_id) if role == "freq"]
    return freq_id


def _select(session, release, curator, record_type, record):
    resolved = resolve_selectable_record(session, record.public_ref)
    return add_selection(
        session,
        release=release,
        record_type=record_type,
        record_id=record.id,
        subject_type=resolved.subject_type,
        subject_id=resolved.subject_id,
        rationale="Selected for the release.",
        selected_by=curator.id,
    )


def _new_release(session, policy, curator, tag):
    return create_release(
        session,
        tag=tag,
        title=f"release {tag}",
        curation_policy=policy,
        data_license="CC-BY-4.0",
        code_license="MIT",
        citation_text=f"TCKDB curated dataset release {tag}.",
        contact="tckdb-maintainers@example.org",
        changelog_entry="Release.",
        created_by=curator.id,
    )


def _world(session, policy, curator, tag, k):
    """A draft release holding ``k`` selections, each a thermo of a species entry of its own."""
    release = _new_release(session, policy, curator, tag)
    thermos = [_attested_thermo(session, curator, h298=-10.0 - i) for i in range(k)]
    selections = [_select(session, release, curator, THERMO, thermo) for thermo in thermos]
    return release, thermos, selections


def _ref_of_calculation(session, calculation_id: int) -> str:
    return session.scalar(text("SELECT public_ref FROM calculation WHERE id = :i"), {"i": calculation_id})


def _word_in(identifier: int, text: str) -> bool:
    return re.search(rf"\b{identifier}\b", text) is not None


@contextmanager
def _statements(session):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        seen.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", hook)


def _selected_lines(release_artifacts) -> list[dict]:
    (selected,) = [a for a in release_artifacts if a.path == "selected_records.ndjson"]
    return [json.loads(line) for line in selected.content.decode().splitlines()]


# ---------------------------------------------------------------------------
# The refusal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", WITHDRAWN, ids=lambda s: s.value)
def test_add_selection_refuses_thermo_with_withdrawn_freq(db_session, policy, curator, draft_release, status):
    thermo = _attested_thermo(db_session, curator)
    freq_id = _freq_of(db_session, THERMO, thermo.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=status)
    freq_ref = _ref_of_calculation(db_session, freq_id)

    with pytest.raises(ReleaseCurationError) as raised:
        _select(db_session, draft_release, curator, THERMO, thermo)

    message = str(raised.value)
    assert message.startswith(f"{CODE}:")
    assert thermo.public_ref in message and freq_ref in message and status.value in message
    assert not _word_in(thermo.id, message) and not _word_in(freq_id, message)


def test_publish_refuses_a_selection_whose_source_was_deprecated_after_selection(
    db_session, policy, curator, draft_release
):
    thermo = _attested_thermo(db_session, curator)
    selection = _select(db_session, draft_release, curator, THERMO, thermo)
    freq_id = _freq_of(db_session, THERMO, thermo.id)
    freq_ref = _ref_of_calculation(db_session, freq_id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.deprecated)

    with pytest.raises(ReleaseCurationError) as raised:
        publish_release(db_session, draft_release)

    message = str(raised.value)
    assert message.startswith(f"{CODE}:")
    for named in (selection.public_ref, thermo.public_ref, freq_ref, "deprecated"):
        assert named in message
    assert not _word_in(selection.id, message) and not _word_in(thermo.id, message)
    assert draft_release.status is DatasetReleaseStatus.draft


def test_a_sound_selection_still_publishes(db_session, policy, curator, draft_release):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)

    publish_release(db_session, draft_release)

    assert draft_release.status is DatasetReleaseStatus.published


# ---------------------------------------------------------------------------
# Constant cost
# ---------------------------------------------------------------------------


def test_publish_withdrawn_check_statements_constant_2_vs_10(db_session, policy, curator):
    checks: dict[int, int] = {}
    marked: dict[int, int] = {}
    for k in (2, 10):
        release, _thermos, _selections = _world(db_session, policy, curator, f"2026.08.{k}", k)
        with _statements(db_session) as seen:
            curation_module._assert_standing_selections_source_free(db_session, release)
        checks[k] = len(seen)
        marked[k] = sum("withdrawn_source" in statement for statement in seen)
    assert checks[2] == checks[10]
    assert marked == {2: 1, 10: 1}


def test_publish_approval_check_statements_constant_2_vs_10(db_session, policy, curator):
    counts: dict[int, int] = {}
    for k in (2, 10):
        release, _thermos, _selections = _world(db_session, policy, curator, f"2026.07.{k}", k)
        with _statements(db_session) as seen:
            curation_module._assert_standing_selections_still_approved(db_session, release)
        counts[k] = len(seen)
    assert counts[2] == counts[10]


def test_publish_approval_check_still_names_the_first_selection_that_lost_approval(
    db_session, policy, curator
):
    release, thermos, selections = _world(db_session, policy, curator, "2026.07.30", 4)
    for index in (3, 1):
        set_review(db_session, record_type=THERMO, record_id=thermos[index].id, status=RecordReviewStatus.under_review)

    with pytest.raises(ReleaseCurationError) as refused:
        curation_module._assert_standing_selections_still_approved(db_session, release)

    message = str(refused.value)
    assert message.startswith("selection_no_longer_approved:")
    assert selections[1].public_ref in message and selections[3].public_ref not in message
    assert "record_not_approved" in message


def _attested_kinetics(session, curator):
    """An approved, backed, licensed kinetics record of a reaction entry of its own."""
    logs_before = frozenset(BACKING_LOGS)
    reaction_entry = make_ts_entry(session).transition_state.reaction_entry
    kinetics = make_kinetics(session, reaction_entry=reaction_entry, backed=None)
    _approve(session, curator, SubmissionRecordType.kinetics, kinetics.id)
    deposit_and_attest(session, depositor=curator, records=[(SubmissionRecordType.kinetics, kinetics.id)])
    store_backing_logs(logs_before)
    return kinetics


def test_approval_refusals_of_a_mixed_batch_equal_those_of_each_record(db_session, policy, curator):
    kinds = {
        THERMO: lambda: _attested_thermo(db_session, curator, h298=-20.0),
        SubmissionRecordType.kinetics: lambda: _attested_kinetics(db_session, curator),
    }
    pairs = set()
    for record_type, build in kinds.items():
        sound, reopened = build(), build()
        set_review(db_session, record_type=record_type, record_id=reopened.id, status=RecordReviewStatus.under_review)
        pairs |= {(record_type, sound.id), (record_type, reopened.id)}

    together = curation_module._approval_refusals(db_session, pairs)
    one_by_one = {}
    for pair in pairs:
        one_by_one.update(curation_module._approval_refusals(db_session, {pair}))

    assert together == one_by_one
    assert {record_type for record_type, _ in together} == set(kinds)
    assert len(together) == 2
    assert all(reason.startswith("record_not_approved:") for reason in together.values())


def test_approval_refusals_name_a_record_without_a_review_row_as_not_reviewed(db_session, policy, curator):
    entry = make_species_entry(db_session, make_species(db_session))
    thermo = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=-10.0, s298_j_mol_k=250.0, backed=None)
    rows = db_session.scalar(
        text("SELECT count(*) FROM record_review WHERE record_type = 'thermo' AND record_id = :i"), {"i": thermo.id}
    )
    assert rows == 0

    refusals = curation_module._approval_refusals(db_session, {(THERMO, thermo.id)})

    assert set(refusals) == {(THERMO, thermo.id)}
    assert refusals[(THERMO, thermo.id)].startswith("record_not_approved:")
    assert "'not_reviewed'" in refusals[(THERMO, thermo.id)]


def test_publish_runs_one_withdrawn_statement_whatever_the_selection(db_session, policy, curator):
    counts: dict[int, int] = {}
    for k in (2, 10):
        release, _thermos, _selections = _world(db_session, policy, curator, f"2026.09.{k}", k)
        with _statements(db_session) as seen:
            publish_release(db_session, release)
            freeze_manifest(db_session, release, created_by=curator.id)
        counts[k] = sum("withdrawn_source" in statement for statement in seen)
    assert counts == {2: 1, 10: 1}


def test_selected_rests_on_build_statements_constant_2_vs_10(db_session, policy, curator):
    counts: dict[int, int] = {}
    for k in (2, 10):
        _release, thermos, _selections = _world(db_session, policy, curator, f"2026.10.{k}", k)
        pairs = {(THERMO, thermo.id) for thermo in thermos}
        with _statements(db_session) as seen:
            built = artifacts_module.selected_rests_on(db_session, pairs)
        assert set(built) == pairs
        counts[k] = len(seen)
    assert counts[2] == counts[10]
    assert counts[2] <= 2


# ---------------------------------------------------------------------------
# The line carries rests_on
# ---------------------------------------------------------------------------


def _publish_lines(session, release):
    publish_release(session, release)
    return _selected_lines(render_artifacts(session, release))


@pytest.mark.parametrize("reopen", (True, False), ids=("reopened", "never_approved"))
def test_a_source_that_is_not_approved_publishes_with_a_label(db_session, policy, curator, draft_release, reopen):
    thermo = _attested_thermo(db_session, curator)
    freq_id = _freq_of(db_session, THERMO, thermo.id)
    set_review(
        db_session,
        record_type=T.calculation,
        record_id=freq_id,
        status=RecordReviewStatus.under_review if reopen else RecordReviewStatus.not_reviewed,
    )
    _select(db_session, draft_release, curator, THERMO, thermo)

    (line,) = _publish_lines(db_session, draft_release)

    rests_on = line["review"]["rests_on"]
    assert rests_on["not_approved_required"] >= 1
    assert rests_on["sources_withdrawn"] is False
    assert draft_release.status is DatasetReleaseStatus.published


def test_the_line_carries_rests_on_in_the_badge_shape(db_session, policy, curator, draft_release):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)

    (line,) = _publish_lines(db_session, draft_release)

    rests_on = line["review"]["rests_on"]
    expected = {"required", "identities", "not_approved_required", "sources_withdrawn"}
    assert expected <= set(rests_on)
    assert rests_on["sources_withdrawn"] is False
    assert rests_on["required"]["approved"] >= 1
    assert RestsOn.model_validate(rests_on)


def test_bytes_do_not_depend_on_the_profile_the_caller_renders_under(db_session, policy, curator, draft_release):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)
    publish_release(db_session, draft_release)

    rendered = {}
    for name in ("exploratory", "curated"):
        token = profile_module.set_current_read_profile(getattr(profile_module, name.upper()))
        try:
            rendered[name] = next(
                a for a in render_artifacts(db_session, draft_release) if a.path == "selected_records.ndjson"
            )
        finally:
            profile_module.reset_current_read_profile(token)

    assert b'"rests_on"' in rendered["curated"].content
    assert rendered["exploratory"].content == rendered["curated"].content
    assert rendered["exploratory"].sha256 == rendered["curated"].sha256


def test_a_transition_state_line_has_no_rests_on(db_session, policy, curator, draft_release):
    ts_entry = make_ts_entry(db_session)
    logs_before = frozenset(BACKING_LOGS)
    _approve(db_session, curator, SubmissionRecordType.transition_state_entry, ts_entry.id)
    deposit_and_attest(
        db_session, depositor=curator, records=[(SubmissionRecordType.transition_state_entry, ts_entry.id)]
    )
    store_backing_logs(logs_before)
    _select(db_session, draft_release, curator, SubmissionRecordType.transition_state_entry, ts_entry)

    (line,) = _publish_lines(db_session, draft_release)

    assert "rests_on" in line["review"]
    assert line["review"]["rests_on"] is None


# ---------------------------------------------------------------------------
# What does not withdraw
# ---------------------------------------------------------------------------


def test_a_solve_citing_a_rejected_transport_is_selectable_and_publishes(
    db_session, policy, curator, draft_release
):
    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("WSR")))
    transport = make_transport(db_session, species_entry=lj_entry, backed=False)
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=transport.id))
    db_session.flush()
    logs_before = frozenset(BACKING_LOGS)
    _approve(db_session, curator, SubmissionRecordType.network_solve, solve.id)
    deposit_and_attest(db_session, depositor=curator, records=[(SubmissionRecordType.network_solve, solve.id)])
    store_backing_logs(logs_before)
    set_review(db_session, record_type=T.transport, record_id=transport.id, status=RecordReviewStatus.rejected)

    _select(db_session, draft_release, curator, SubmissionRecordType.network_solve, solve)
    (line,) = _publish_lines(db_session, draft_release)

    assert line["review"]["rests_on"]["sources_withdrawn"] is False


def _statmech_with_thermo(session, curator):
    logs_before = frozenset(BACKING_LOGS)
    entry = make_species_entry(session, make_species(session))
    statmech = make_statmech(session, species_entry=entry, backed=None)
    _approve(session, curator, STATMECH, statmech.id)
    deposit_and_attest(session, depositor=curator, records=[(STATMECH, statmech.id)])
    store_backing_logs(logs_before)
    thermo = _attested_thermo(session, curator, entry=entry, statmech=statmech)
    return entry, statmech, thermo


def test_a_deprecated_source_withdraws_one_step_only(db_session, policy, curator, draft_release):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    set_review(
        db_session,
        record_type=T.calculation,
        record_id=_freq_of(db_session, STATMECH, statmech.id),
        status=RecordReviewStatus.deprecated,
    )

    with pytest.raises(ReleaseCurationError) as refused:
        _select(db_session, draft_release, curator, STATMECH, statmech)
    _select(db_session, draft_release, curator, THERMO, thermo)
    (line,) = _publish_lines(db_session, draft_release)

    assert str(refused.value).startswith(f"{CODE}:")
    assert line["record_ref"] == thermo.public_ref


def test_a_rejected_source_two_steps_down_refuses_naming_the_root(db_session, policy, curator, draft_release):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    freq_ref = _ref_of_calculation(db_session, freq_id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)

    with pytest.raises(ReleaseCurationError) as refused:
        _select(db_session, draft_release, curator, THERMO, thermo)

    message = str(refused.value)
    assert message.startswith(f"{CODE}:")
    assert thermo.public_ref in message and freq_ref in message and "rejected" in message
    assert "a withdrawn source" not in message
    assert not _word_in(thermo.id, message) and not _word_in(freq_id, message)


def test_a_rejected_source_two_steps_down_is_named_at_publish(db_session, policy, curator, draft_release):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    selection = _select(db_session, draft_release, curator, THERMO, thermo)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    freq_ref = _ref_of_calculation(db_session, freq_id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)

    with pytest.raises(ReleaseCurationError) as refused:
        publish_release(db_session, draft_release)

    message = str(refused.value)
    assert message.startswith(f"{CODE}:")
    for named in (selection.public_ref, thermo.public_ref, freq_ref, "rejected"):
        assert named in message
    assert "a withdrawn source" not in message


def test_a_rejected_source_three_steps_down_is_named_at_publish(db_session, policy, curator, draft_release):
    world = deep_world(db_session)
    logs_before = frozenset(BACKING_LOGS)
    deposit_and_attest(db_session, depositor=curator, records=[(SubmissionRecordType.network_solve, world.solve.id)])
    store_backing_logs(logs_before)
    selection = _select(db_session, draft_release, curator, SubmissionRecordType.network_solve, world.solve)
    freq_ref = _ref_of_calculation(db_session, world.freq.id)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=RecordReviewStatus.rejected)

    with pytest.raises(ReleaseCurationError) as refused:
        publish_release(db_session, draft_release)

    message = str(refused.value)
    assert message.startswith(f"{CODE}:")
    for named in (selection.public_ref, world.solve.public_ref, freq_ref, "rejected"):
        assert named in message
    assert "a withdrawn source" not in message


def test_a_stands_resolution_lets_a_chain_selection_through(db_session, policy, curator, draft_release):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)
    stand(db_session, STATMECH, statmech.id, T.calculation, freq_id, RecordReviewStatus.rejected)

    selection = _select(db_session, draft_release, curator, THERMO, thermo)

    assert selection.record_id == thermo.id
    publish_release(db_session, draft_release)
    assert draft_release.status is DatasetReleaseStatus.published


def test_a_stands_resolution_on_the_record_itself_lets_it_through(db_session, policy, curator, draft_release):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)
    stand(db_session, THERMO, thermo.id, T.calculation, freq_id, RecordReviewStatus.rejected)

    _select(db_session, draft_release, curator, THERMO, thermo)

    publish_release(db_session, draft_release)
    assert draft_release.status is DatasetReleaseStatus.published


def test_a_stands_for_an_earlier_status_does_not_let_a_later_rejection_through(
    db_session, policy, curator, draft_release
):
    _entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)
    stand(db_session, STATMECH, statmech.id, T.calculation, freq_id, RecordReviewStatus.deprecated)

    with pytest.raises(ReleaseCurationError) as refused:
        _select(db_session, draft_release, curator, THERMO, thermo)

    assert str(refused.value).startswith(f"{CODE}:")


def test_supersede_refuses_a_replacement_with_a_withdrawn_source(db_session, policy, curator, draft_release):
    entry = make_species_entry(db_session, make_species(db_session))
    first = _attested_thermo(db_session, curator, entry=entry, h298=-10.0)
    second = _attested_thermo(db_session, curator, entry=entry, h298=-11.0)
    standing = _select(db_session, draft_release, curator, THERMO, first)
    freq_id = _freq_of(db_session, THERMO, second.id)
    freq_ref = _ref_of_calculation(db_session, freq_id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)

    with pytest.raises(ReleaseCurationError) as refused:
        supersede_selection(
            db_session,
            superseded=standing,
            record_id=second.id,
            rationale="A better candidate.",
            selected_by=curator.id,
        )

    message = str(refused.value)
    assert message.startswith(f"{CODE}:")
    assert second.public_ref in message and freq_ref in message
    assert not _word_in(second.id, message) and not _word_in(freq_id, message)


def test_supersede_refuses_a_replacement_resting_on_a_chain_root(db_session, policy, curator, draft_release):
    entry, statmech, thermo = _statmech_with_thermo(db_session, curator)
    other = _attested_thermo(db_session, curator, entry=entry, h298=-12.0)
    standing = _select(db_session, draft_release, curator, THERMO, other)
    freq_id = _freq_of(db_session, STATMECH, statmech.id)
    set_review(db_session, record_type=T.calculation, record_id=freq_id, status=RecordReviewStatus.rejected)

    with pytest.raises(ReleaseCurationError) as refused:
        supersede_selection(
            db_session, superseded=standing, record_id=thermo.id, rationale="Chain.", selected_by=curator.id
        )

    assert str(refused.value).startswith(f"{CODE}:")


def test_supersede_accepts_a_sound_replacement(db_session, policy, curator, draft_release):
    entry = make_species_entry(db_session, make_species(db_session))
    first = _attested_thermo(db_session, curator, entry=entry, h298=-10.0)
    second = _attested_thermo(db_session, curator, entry=entry, h298=-11.0)
    standing = _select(db_session, draft_release, curator, THERMO, first)

    replacement = supersede_selection(
        db_session, superseded=standing, record_id=second.id, rationale="Better.", selected_by=curator.id
    )

    assert replacement.record_id == second.id


# ---------------------------------------------------------------------------
# Format and frozen releases
# ---------------------------------------------------------------------------


def test_a_release_frozen_under_format_four_still_verifies_and_rebuilds(db_session, policy, curator, draft_release):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)
    publish_release(db_session, draft_release)

    manifest = freeze_under_format_four(db_session, draft_release, created_by=curator.id)

    assert manifest.manifest_format_version == 4
    assert manifest.document_json["format"] == {"name": "tckdb.dataset_release", "version": 4}
    (stored,) = [a for a in manifest.artifacts if a.path == "selected_records.ndjson"]
    assert "rests_on" not in stored.content.decode()
    report = verify_release(db_session, draft_release)
    assert report.ok, report.problems
    assert render_manifest_document(snapshot_from_manifest(manifest)) == manifest.document_json


def test_new_releases_freeze_under_format_five(db_session, policy, curator, draft_release):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)
    publish_release(db_session, draft_release)

    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)

    assert manifest.manifest_format_version == 5
    assert manifest.document_json["format"] == {"name": "tckdb.dataset_release", "version": 5}
    assert render_manifest_document(snapshot_from_manifest(manifest)) == manifest.document_json
    (stored,) = [a for a in manifest.artifacts if a.path == "selected_records.ndjson"]
    assert "rests_on" in stored.content.decode()


@pytest.mark.parametrize("status", WITHDRAWN, ids=lambda s: s.value)
def test_a_published_release_is_not_rewritten_when_a_source_is_withdrawn_later(
    db_session, policy, curator, draft_release, status
):
    thermo = _attested_thermo(db_session, curator)
    _select(db_session, draft_release, curator, THERMO, thermo)
    publish_release(db_session, draft_release)
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)
    before = {a.path: (a.sha256, bytes(a.content)) for a in manifest.artifacts}

    set_review(
        db_session,
        record_type=T.calculation,
        record_id=_freq_of(db_session, THERMO, thermo.id),
        status=status,
    )

    report = verify_release(db_session, draft_release)
    assert report.ok, report.problems
    assert draft_release.status is DatasetReleaseStatus.published
    db_session.expire_all()
    after = {a.path: (a.sha256, bytes(a.content)) for a in manifest.artifacts}
    assert after == before


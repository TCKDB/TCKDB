"""``conformer_basin_wide``: a converged optimisation that lands in a basin whose optimised structures are not all
within the matching tolerance of each other is told so, and the warning is stored on its conformer observation.

Butane at 0, 18 and 36 degrees with a 20 degree heavy-atom tolerance: 0 and 36 do not match each other, both match 18.
The basin is kept whole; the warning changes no group, shape, review status or selection.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning, DepositWarningRetirement
from app.db.models.species import ConformerGroup, ConformerObservation
from app.db.models.submission import SubmissionRecordLink
from app.services import conformer_resolution
from tests.services.test_conformer_basin_linkage import _BUTANE, butane

CODE = "conformer_basin_wide"
_CONFORMERS = "/api/v1/uploads/conformers"
_COMPUTED_SPECIES = "/api/v1/uploads/computed-species"
_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LEVEL = {"method": "B3LYP", "basis": "6-31G(d)"}
_ENTRY = {"smiles": _BUTANE, "charge": 0, "multiplicity": 1}


def _xyz(structure) -> str:
    lines = [str(len(structure.atoms)), "butane"]
    lines += [f"{s} {x:.6f} {y:.6f} {z:.6f}" for s, x, y, z in structure.atoms]
    return "\n".join(lines)


def _payload(degrees: float, calc_type: str = "opt") -> dict:
    calculation: dict = {"type": calc_type, "software_release": _SOFTWARE, "level_of_theory": _LEVEL}
    if calc_type == "sp":
        calculation["sp_result"] = {"electronic_energy_hartree": -158.4}
    return {
        "species_entry": dict(_ENTRY),
        "geometry": {"xyz_text": _xyz(butane("s", degrees, calc_type))},
        "calculation": calculation,
    }


def _post(client, degrees: float, calc_type: str = "opt") -> tuple[dict, list[dict]]:
    response = client.post(_CONFORMERS, json=_payload(degrees, calc_type))
    assert response.status_code in (200, 201), response.text[:800]
    body = response.json()
    return body, [w for w in body["warnings"] if w["code"] == CODE]


def _stored(client) -> list[DepositWarning]:
    return list(client._db_session.scalars(select(DepositWarning).where(DepositWarning.code == CODE)).all())


def _retired_ids(client) -> dict[int, DepositWarningRetirement]:
    rows = client._db_session.scalars(select(DepositWarningRetirement)).all()
    return {row.deposit_warning_id: row for row in rows}


def _current(client) -> list[DepositWarning]:
    """The ``conformer_basin_wide`` rows that no retirement has withdrawn."""
    retired = _retired_ids(client)
    return [w for w in _stored(client) if w.id not in retired]


def test_the_deposit_that_makes_a_basin_wide_is_warned_and_the_warning_is_stored_on_its_observation(client) -> None:
    _, first = _post(client, 0.0)
    _, second = _post(client, 18.0)
    assert first == [] and second == [] and _stored(client) == []

    body, (warning,) = _post(client, 36.0)
    assert warning["field"] == "geometry"
    assert warning["context"]["span_deg"] == pytest.approx(36.0, abs=1.0)
    assert warning["context"]["tolerance_heavy_deg"] == 20.0
    assert warning["context"]["tolerance_terminal_h_deg"] == 30.0
    assert warning["context"]["optimised_structures"] == 3
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "20 degrees" in warning["message"] and f"{warning['context']['span_deg']:.1f} degrees" in warning["message"]
    # The sentence is built from these four values alone: no id, nothing the depositor typed.
    assert set(warning["context"]) == {
        "span_deg", "tolerance_heavy_deg", "tolerance_terminal_h_deg", "optimised_structures"
    }

    session = client._db_session
    (stored,) = _stored(client)
    assert stored.record_type is SubmissionRecordType.conformer_observation
    assert stored.record_id == body["id"]
    assert stored.message == warning["message"]

    # Nothing else changed: one group, kept whole, with the stored shape.
    (group,) = session.scalars(select(ConformerGroup)).all()
    assert group.basin_is_clique is False
    assert group.basin_span_deg == pytest.approx(warning["context"]["span_deg"], abs=0.05)
    assert len(session.scalars(select(ConformerObservation)).all()) == 3

    ref = session.get(ConformerObservation, body["id"]).public_ref
    read = client.get(f"/api/v1/scientific/conformer-observations/{ref}")
    assert read.status_code == 200, read.text[:500]
    (record_warnings,) = [r for r in read.json()["record_warnings"] if r["record_ref"] == ref]
    assert [item["code"] for item in record_warnings["items"]] == [CODE]
    assert record_warnings["items"][0]["message"] == warning["message"]


def test_every_later_optimised_deposit_into_the_wide_basin_is_warned(client) -> None:
    for degrees in (0.0, 18.0, 36.0):
        _post(client, degrees)
    body, (warning,) = _post(client, 10.0)
    assert warning["context"]["optimised_structures"] == 4
    assert {w.record_id for w in _stored(client)} >= {body["id"]}
    assert len(_stored(client)) == 2


def test_a_deposit_that_bridges_two_basins_into_a_wide_one_is_warned(client) -> None:
    _, a = _post(client, 0.0)
    _, c = _post(client, 36.0)
    assert a == [] and c == []
    body, (warning,) = _post(client, 18.0)
    assert warning["context"]["span_deg"] == pytest.approx(36.0, abs=1.0)
    (stored,) = _stored(client)
    assert stored.record_id == body["id"]


def test_two_optimised_structures_within_tolerance_are_a_clique_and_earn_nothing(client) -> None:
    _, first = _post(client, 0.0)
    _, second = _post(client, 12.0)
    assert first == [] and second == [] and _stored(client) == []
    (group,) = client._db_session.scalars(select(ConformerGroup)).all()
    assert group.basin_is_clique is True


def test_a_single_point_filed_into_a_wide_basin_earns_nothing(client) -> None:
    for degrees in (0.0, 18.0, 36.0):
        _post(client, degrees)
    before = len(_stored(client))
    body, found = _post(client, 18.0, "sp")
    assert found == []
    assert len(_stored(client)) == before == 1
    session = client._db_session
    (wide,) = session.scalars(select(ConformerGroup).where(ConformerGroup.basin_is_clique.is_(False))).all()
    assert body["conformer_group_id"] == wide.id, "the single point is filed into the wide basin"


def _deferred_bridge(client) -> tuple[int, int]:
    """A bridging deposit whose merge is owed because an approved record points at the younger basin.

    Returns ``(bridge observation id, submission id of that deposit)``.
    """
    from tests.services.test_conformer_reassignment import _approve

    session = client._db_session
    a, _ = _post(client, 0.0)
    c, _ = _post(client, 36.0)
    _approve(session, SubmissionRecordType.conformer_observation, c["id"])
    body, found = _post(client, 18.0)
    assert found == [], "the merge is deferred, so the deposit sees two narrow basins"
    session.expire_all()
    assert session.get(ConformerObservation, c["id"]).conformer_group_id != session.get(
        ConformerObservation, body["id"]
    ).conformer_group_id
    submission_id = session.scalar(
        select(SubmissionRecordLink.submission_id).where(
            SubmissionRecordLink.record_type == SubmissionRecordType.conformer_observation,
            SubmissionRecordLink.record_id == body["id"],
        )
    )
    assert submission_id is not None
    return body["id"], submission_id


def _complete_the_owed_merges(client):
    from app.services.conformer_basin_store import entries_with_pending_merges
    from app.services.conformer_reassignment import reassign_conformer_groups

    session = client._db_session
    report = reassign_conformer_groups(
        session, repair_revision="test-wide-basin", species_entry_ids=entries_with_pending_merges(session)
    )
    session.expire_all()
    return report


def test_the_repair_that_completes_a_deferred_merge_into_a_wide_basin_warns_the_bridging_observation(client) -> None:
    bridge, submission_id = _deferred_bridge(client)
    assert _stored(client) == []

    report = _complete_the_owed_merges(client)
    assert report.merges_pending_completed == 1

    (stored,) = _stored(client)
    assert (stored.record_type, stored.record_id) == (SubmissionRecordType.conformer_observation, bridge)
    assert stored.submission_id == submission_id
    assert stored.field == "geometry"
    # The same four values, and the same sentence, a merge made at deposit time gives.
    assert set(stored.context) == {"span_deg", "tolerance_heavy_deg", "tolerance_terminal_h_deg", "optimised_structures"}
    assert stored.context["optimised_structures"] == 3
    assert stored.context["tolerance_heavy_deg"] == 20.0 and stored.context["tolerance_terminal_h_deg"] == 30.0
    assert stored.context["span_deg"] == pytest.approx(36.0, abs=1.0)
    assert stored.message == render_message(CODE, stored.context)
    assert stored.written_by_user_id is not None

    # A second run finds nothing owed and adds nothing.
    _complete_the_owed_merges(client)
    assert len(_stored(client)) == 1


def test_the_repair_warns_only_a_defining_deposit_in_a_basin_that_is_not_a_clique(client) -> None:
    from app.chemistry.basin_matching import BasinMatchParams
    from app.services.conformer_resolution import store_repaired_wide_basin_warnings

    params = BasinMatchParams.from_scheme_params(conformer_resolution.TORSION_BASIN_PARAMS)
    session = client._db_session
    narrow_a, _ = _post(client, 0.0)
    narrow_b, _ = _post(client, 12.0)
    assert store_repaired_wide_basin_warnings(session, [narrow_a["id"], narrow_b["id"]], params) == []
    assert _stored(client) == []

    wide, _ = _post(client, 36.0)
    _post(client, 18.0)
    single_point, _ = _post(client, 18.0, "sp")
    before = len(_stored(client))
    assert before >= 1, "the basin is wide now"
    assert store_repaired_wide_basin_warnings(session, [single_point["id"]], params) == [], "defines nothing"
    assert len(_stored(client)) == before
    # An optimised structure of the wide basin that was never warned is warned now, once.
    assert len(store_repaired_wide_basin_warnings(session, [narrow_a["id"]], params)) == 1
    assert store_repaired_wide_basin_warnings(session, [narrow_a["id"]], params) == []
    assert len(_stored(client)) == before + 1


def _species_conformer(key: str, degrees: float) -> dict:
    return {
        "key": key,
        "geometry": {"xyz_text": _xyz(butane(key, degrees))},
        "primary_calculation": {
            "key": f"{key}_opt",
            "type": "opt",
            "software_release": _SOFTWARE,
            "level_of_theory": _LEVEL,
            "opt_result": {"converged": True, "final_energy_hartree": -158.4},
        },
    }


def test_the_repair_warns_every_defining_observation_of_the_bridging_deposit_that_ends_in_the_wide_basin(client) -> None:
    from tests.services.test_conformer_reassignment import _approve

    session = client._db_session
    a, _ = _post(client, 0.0)
    c, _ = _post(client, 36.0)
    _approve(session, SubmissionRecordType.conformer_observation, c["id"])
    payload = {
        "species_entry": dict(_ENTRY),
        "conformers": [_species_conformer("p", 10.0), _species_conformer("q", 18.0)],
    }
    response = client.post(_COMPUTED_SPECIES, json=payload)
    assert response.status_code in (200, 201), response.text[:800]
    assert [w for w in response.json()["warnings"] if w["code"] == CODE] == [], "the merge is deferred"
    deposit = set(
        session.scalars(
            select(SubmissionRecordLink.record_id)
            .where(SubmissionRecordLink.record_type == SubmissionRecordType.conformer_observation)
            .where(SubmissionRecordLink.record_id.not_in([a["id"], c["id"]]))
        )
    )
    assert len(deposit) == 2

    report = _complete_the_owed_merges(client)
    assert report.merges_pending_completed >= 1

    stored = _stored(client)
    assert {w.record_id for w in stored} == deposit, "the 10 degree structure is warned as well as the 18 degree one"
    assert {w.field for w in stored} == {"geometry"}
    assert len({w.submission_id for w in stored}) == 1 and None not in {w.submission_id for w in stored}
    assert {w.context["optimised_structures"] for w in stored} == {4}
    assert a["id"] not in {w.record_id for w in stored} and c["id"] not in {w.record_id for w in stored}

    _complete_the_owed_merges(client)
    assert len(_stored(client)) == 2


def _deposit_species(client, degrees: list[float]) -> tuple[dict, list[int]]:
    """One computed-species deposit of conformers at ``degrees``; returns the response body and the observation ids."""
    session = client._db_session
    before = set(
        session.scalars(
            select(SubmissionRecordLink.record_id).where(
                SubmissionRecordLink.record_type == SubmissionRecordType.conformer_observation
            )
        )
    )
    payload = {
        "species_entry": dict(_ENTRY),
        "conformers": [_species_conformer(f"k{int(d)}", d) for d in degrees],
    }
    response = client.post(_COMPUTED_SPECIES, json=payload)
    assert response.status_code in (200, 201), response.text[:800]
    after = set(
        session.scalars(
            select(SubmissionRecordLink.record_id).where(
                SubmissionRecordLink.record_type == SubmissionRecordType.conformer_observation
            )
        )
    )
    return response.json(), sorted(after - before)


def _owed_merge_around_zero_and_thirty_six(client) -> None:
    from tests.services.test_conformer_reassignment import _approve

    _post(client, 0.0)
    c, _ = _post(client, 36.0)
    _approve(client._db_session, SubmissionRecordType.conformer_observation, c["id"])


def test_the_repair_adds_nothing_to_a_basin_already_warned_live_in_the_same_deposit(client) -> None:
    _owed_merge_around_zero_and_thirty_six(client)
    body, ids = _deposit_species(client, [10.0, 18.0, 110.0, 128.0, 146.0])
    live = [w for w in body["warnings"] if w["code"] == CODE]
    assert live and all(w["field"].startswith("conformers[") for w in live)
    live_rows = {(w.record_id, w.field) for w in _stored(client)}
    assert len(live_rows) == len(live)

    report = _complete_the_owed_merges(client)
    assert report.merges_pending_completed >= 1

    rows = [(w.record_id, w.field) for w in _stored(client)]
    assert len(rows) == len(set(rows)) and set(rows) >= live_rows
    repaired = {record_id for record_id, field in rows if field == "geometry"}
    live_ids = {record_id for record_id, _ in live_rows}
    assert repaired and repaired.isdisjoint(live_ids), "a basin already warned at deposit time is not warned again"
    assert repaired <= set(ids)


def test_the_repair_does_not_warn_a_basin_it_never_touched(client) -> None:
    _owed_merge_around_zero_and_thirty_six(client)
    _, first = _deposit_species(client, [10.0, 18.0, 110.0])
    second_body, second = _deposit_species(client, [128.0, 146.0])
    assert [w for w in second_body["warnings"] if w["code"] == CODE], "the 110 basin is wide live"
    untouched = first[-1]
    assert untouched not in {w.record_id for w in _stored(client)}
    before = {(w.record_id, w.field) for w in _stored(client)}

    _complete_the_owed_merges(client)

    after = {(w.record_id, w.field) for w in _stored(client)}
    assert untouched not in {record_id for record_id, _ in after}, "the 110 structure's basin was not part of the merge"
    added = after - before
    assert {record_id for record_id, _ in added} <= set(first[:2])
    assert added, "the structures of the merged basin are warned"


@pytest.mark.parametrize(
    "degrees",
    [[-18.0, -8.0, 10.0, 18.0], [-14.0, 10.0, 18.0, 46.0], [10.0, 18.0, 44.0, 54.0]],
)
def test_a_structure_of_the_bridging_deposit_is_warned_once_whether_live_or_by_the_repair(client, degrees) -> None:
    _owed_merge_around_zero_and_thirty_six(client)
    body, ids = _deposit_species(client, degrees)
    assert len(ids) == len(degrees)

    report = _complete_the_owed_merges(client)
    assert report.merges_pending_completed >= 1
    _complete_the_owed_merges(client)

    rows: dict[int, list[DepositWarning]] = {}
    for warning in _current(client):
        rows.setdefault(warning.record_id, []).append(warning)
    assert sorted(rows) == ids, "every structure of the deposit is warned"
    assert {len(found) for found in rows.values()} == {1}, {k: [w.field for w in v] for k, v in rows.items()}


@pytest.mark.parametrize("degrees", [[-18.0, -8.0, 10.0, 18.0], [-14.0, 10.0, 18.0, 46.0]])
def test_a_structure_warned_live_states_the_merged_basins_numbers_after_the_repair(client, degrees) -> None:
    _owed_merge_around_zero_and_thirty_six(client)
    _, ids = _deposit_species(client, degrees)
    live = {w.record_id: w for w in _stored(client)}
    assert live and set(live) <= set(ids)

    _complete_the_owed_merges(client)

    current = {w.record_id: w for w in _current(client)}
    assert sorted(current) == ids
    assert {tuple(sorted(w.context.items())) for w in current.values()} == {
        tuple(sorted(next(iter(current.values())).context.items()))
    }, "every structure of the group states the same numbers"
    assert {w.context["optimised_structures"] for w in current.values()} == {6}
    angles = [*degrees, 0.0, 36.0]
    assert {w.context["span_deg"] for w in current.values()} == {max(angles) - min(angles)}
    for record_id, old in live.items():
        assert current[record_id].field == old.field, "the payload path is kept"
        assert current[record_id].id != old.id
        retirement = _retired_ids(client)[old.id]
        assert retirement.retired_reason_code == "superseded_by_recheck"
        assert retirement.retired_by_user_id == old.written_by_user_id
    assert {current[i].field for i in ids if i not in live} <= {"geometry"}

    before = {w.id for w in _current(client)}
    _complete_the_owed_merges(client)
    assert {w.id for w in _current(client)} == before, "a second run changes nothing"


def test_a_basin_that_grows_again_after_a_restatement_keeps_one_live_row_per_structure(client) -> None:
    from app.chemistry.basin_matching import BasinMatchParams

    session = client._db_session
    params = BasinMatchParams.from_scheme_params(conformer_resolution.TORSION_BASIN_PARAMS)
    _owed_merge_around_zero_and_thirty_six(client)
    _, ids = _deposit_species(client, [10.0, 18.0])
    _complete_the_owed_merges(client)

    group_id = session.scalars(select(ConformerObservation.conformer_group_id).where(ConformerObservation.id == ids[0])).one()
    for degrees in (-6.0, 44.0):
        _post(client, degrees)
        members = list(
            session.scalars(
                select(ConformerObservation.id).where(ConformerObservation.conformer_group_id == group_id)
            )
        )
        conformer_resolution.store_repaired_wide_basin_warnings(session, members, params)
        session.expire_all()

    members = sorted(
        session.scalars(select(ConformerObservation.id).where(ConformerObservation.conformer_group_id == group_id))
    )
    assert len(members) == 6, "the basin grew twice after the restatement"
    live: dict[int, list[DepositWarning]] = {}
    for warning in _current(client):
        live.setdefault(warning.record_id, []).append(warning)
    assert set(ids) <= set(live) <= set(members)
    assert {len(rows) for rows in live.values()} == {1}, {k: [w.id for w in v] for k, v in live.items()}
    stated = {(w.context["optimised_structures"], w.context["span_deg"]) for rows in live.values() for w in rows}
    assert len(stated) == 1, "every structure states the same numbers"
    assert next(iter(stated))[0] == 6


def test_a_structure_linked_to_two_submissions_is_judged_per_submission(client) -> None:
    from sqlalchemy import text
    from tckdb_schemas.upload_warning import UploadWarning

    from app.db.models.submission import Submission
    from app.services import deposit_warnings
    from tests.services._machine_review_job_support import make_submission

    session = client._db_session
    _owed_merge_around_zero_and_thirty_six(client)
    _deposit_species(client, [10.0, 18.0])
    bridge = session.scalar(
        text("SELECT conformer_observation_id FROM conformer_group_merge_pending WHERE completed_at IS NULL")
    )
    first_submission = session.scalar(
        select(SubmissionRecordLink.submission_id).where(
            SubmissionRecordLink.record_type == SubmissionRecordType.conformer_observation,
            SubmissionRecordLink.record_id == bridge,
        )
    )
    creator = session.get(Submission, first_submission).created_by
    other = make_submission(session, creator)
    session.add(
        SubmissionRecordLink(
            submission_id=other.id, record_type=SubmissionRecordType.conformer_observation, record_id=bridge
        )
    )
    session.flush()
    other_field = "conformers['elsewhere'].geometry"
    assert deposit_warnings.insert_record_warning(
        session,
        submission_id=other.id,
        record_type=SubmissionRecordType.conformer_observation,
        record_id=bridge,
        warning=UploadWarning.from_code(field=other_field, code=CODE, context={"optimised_structures": 2}),
        written_by=creator,
    )

    _complete_the_owed_merges(client)

    mine = [w for w in _current(client) if w.record_id == bridge and w.submission_id == first_submission]
    theirs = [w for w in _current(client) if w.record_id == bridge and w.submission_id == other.id]
    assert [w.field for w in mine] == ["geometry"], "the first submission's own warning does not depend on the other's"
    assert [w.field for w in theirs] == [other_field], "the other submission's warning is restated with its own field"
    assert theirs[0].context["optimised_structures"] == mine[0].context["optimised_structures"] == 4


def test_a_warning_added_after_the_deposit_is_stored_once_with_plain_sql(client) -> None:
    import inspect

    from app.chemistry.basin_matching import BasinMatchParams
    from app.services import deposit_warnings
    from app.services.conformer_resolution import wide_basin_warning

    source = inspect.getsource(deposit_warnings.insert_record_warning)
    assert "DepositWarning" not in source and "pg_insert" not in source, "the repair runs inside Alembic revisions"

    session = client._db_session
    _post(client, 0.0)
    _post(client, 36.0)
    _post(client, 18.0)
    group = session.scalars(select(ConformerGroup).where(ConformerGroup.basin_is_clique.is_(False))).one()
    observation = session.scalars(
        select(ConformerObservation).where(ConformerObservation.conformer_group_id == group.id)
    ).first()
    stored_before = len(_stored(client))
    params = BasinMatchParams.from_scheme_params(conformer_resolution.TORSION_BASIN_PARAMS)
    shape = conformer_resolution._stored_basin_shape(session, group.id, fallback_key=observation.id)
    warning = wide_basin_warning(shape, params, defining=True, field="geometry")
    assert warning is not None
    args = {
        "submission_id": None,
        "record_type": SubmissionRecordType.conformer_observation,
        "record_id": observation.id,
        "warning": warning,
        "written_by": None,
    }
    first = deposit_warnings.insert_record_warning(session, **args)
    again = deposit_warnings.insert_record_warning(session, **args)
    assert (first, again) == (True, False)
    assert len(_stored(client)) == stored_before + 1


@pytest.mark.parametrize("order", ["abc", "acb", "bac", "cba"])
def test_the_computed_species_route_warns_every_optimised_conformer_of_a_wide_basin_in_any_order(client, order) -> None:
    degrees = {"a": 0.0, "b": 18.0, "c": 36.0}
    payload = {"species_entry": dict(_ENTRY), "conformers": [_species_conformer(k, degrees[k]) for k in order]}
    response = client.post(_COMPUTED_SPECIES, json=payload)
    assert response.status_code in (200, 201), response.text[:800]
    found = [w for w in response.json()["warnings"] if w["code"] == CODE]
    assert sorted(w["field"] for w in found) == [f"conformers['{k}'].geometry" for k in "abc"]
    # Every one states the final shape, so the three differ by their field alone.
    assert len({w["message"] for w in found}) == 1
    assert {w["context"]["optimised_structures"] for w in found} == {3}
    assert found[0]["context"]["span_deg"] == pytest.approx(36.0, abs=1.0)

    session = client._db_session
    stored = _stored(client)
    assert {w.record_type for w in stored} == {SubmissionRecordType.conformer_observation}
    assert sorted(w.record_id for w in stored) == sorted(session.scalars(select(ConformerObservation.id)).all())
    assert len(stored) == 3


def test_a_bundle_does_not_warn_structures_of_an_earlier_deposit(client) -> None:
    _post(client, 0.0)
    _post(client, 36.0)
    earlier = set(client._db_session.scalars(select(ConformerObservation.id)).all())
    payload = {"species_entry": dict(_ENTRY), "conformers": [_species_conformer("b", 18.0)]}
    response = client.post(_COMPUTED_SPECIES, json=payload)
    assert response.status_code in (200, 201), response.text[:800]
    assert [w["field"] for w in response.json()["warnings"] if w["code"] == CODE] == ["conformers['b'].geometry"]
    (stored,) = _stored(client)
    assert stored.record_id not in earlier


_COMPUTED_REACTION = "/api/v1/uploads/computed-reaction"


def _reaction_with_butane_conformers(order: str) -> dict:
    from tests.workflows.test_computed_reaction_upload import _minimal_payload, _species_block

    degrees = {"a": 0.0, "b": 18.0, "c": 36.0}
    payload = _minimal_payload()
    butane_block = _species_block("butane", _BUTANE, 0, 1, _xyz(butane("a", 0.0)), include_sp=False)
    butane_block["conformers"] = []
    for key in order:
        block = _species_block(key, _BUTANE, 0, 1, _xyz(butane(key, degrees[key])), include_sp=False)
        conformer = block["conformers"][0]
        conformer["key"] = f"butane-{key}"
        conformer["geometry"]["key"] = f"butane-{key}-geom"
        conformer["calculation"]["key"] = f"butane-{key}-opt"
        butane_block["conformers"].append(conformer)
    butane_block["calculations"] = []
    payload["species"].append(butane_block)
    return payload


@pytest.mark.parametrize("order", ["abc", "acb", "bac", "cab", "cba"])
def test_the_computed_reaction_route_warns_every_optimised_conformer_of_a_wide_basin_and_stores_it(client, order) -> None:
    response = client.post(_COMPUTED_REACTION, json=_reaction_with_butane_conformers(order))
    assert response.status_code in (200, 201), response.text[:800]
    found = [w for w in response.json()["warnings"] if w["code"] == CODE]
    assert sorted(w["field"] for w in found) == sorted(
        f"species['butane'].conformers['butane-{k}'].geometry" for k in "abc"
    )
    assert {w["context"]["optimised_structures"] for w in found} == {3}

    stored = _stored(client)
    assert len(stored) == 3
    assert {w.record_type for w in stored} == {SubmissionRecordType.conformer_observation}
    butane_observations = client._db_session.scalars(
        select(ConformerObservation.id)
        .join(ConformerGroup, ConformerGroup.id == ConformerObservation.conformer_group_id)
        .where(ConformerGroup.basin_is_clique.is_(False))
    ).all()
    assert sorted(w.record_id for w in stored) == sorted(butane_observations)


def _ethylperoxy_xyz(degrees: float) -> str:
    from tests.services.test_basin_matching import with_dihedral

    atoms = with_dihedral("CCO[O]", "[CH3][CH2]O[O]", degrees)
    return "\n".join([str(len(atoms)), "C2H5OO"] + [f"{s} {x:.6f} {y:.6f} {z:.6f}" for s, x, y, z in atoms])


def test_the_pdep_route_and_its_job_warn_and_store_on_the_conformer_observation(client) -> None:
    import app.workers.upload_worker as upload_worker
    from tests.api.test_api_network_reads import _pdep_payload
    from tests.workers.test_upload_worker_warnings import _enqueue

    entry = {"smiles": "CCO[O]", "charge": 0, "multiplicity": 2}
    for degrees in (60.0, 96.0):
        seed = {
            "species_entry": entry,
            "geometry": {"xyz_text": _ethylperoxy_xyz(degrees)},
            "calculation": {"type": "opt", "software_release": _SOFTWARE, "level_of_theory": _LEVEL},
        }
        response = client.post(_CONFORMERS, json=seed)
        assert response.status_code == 201, response.text[:800]
        assert [w for w in response.json()["warnings"] if w["code"] == CODE] == []

    def payload() -> dict:
        body = _pdep_payload()
        well = next(s for s in body["species"] if s["key"] == "ethylperoxy")
        well["conformers"][0]["geometry"]["xyz_text"] = _ethylperoxy_xyz(78.0)
        return body

    session = client._db_session
    before = set(session.scalars(select(ConformerObservation.id)).all())
    direct = client.post("/api/v1/uploads/networks/pdep", json=payload())
    assert direct.status_code in (200, 201), direct.text[:800]
    (warning,) = [w for w in direct.json()["warnings"] if w["code"] == CODE]
    assert warning["field"].startswith("species['ethylperoxy'].conformers[") and warning["field"].endswith(".geometry")
    assert warning["context"]["optimised_structures"] == 3
    assert warning["context"]["span_deg"] == pytest.approx(36.0, abs=1.5)
    (stored,) = _stored(client)
    assert stored.record_type is SubmissionRecordType.conformer_observation
    assert stored.record_id not in before
    session.expire_all()
    (group_id,) = {session.get(ConformerObservation, i).conformer_group_id for i in (*before, stored.record_id)}
    assert session.get(ConformerGroup, group_id).basin_is_clique is False

    job = _enqueue(client, "/api/v1/jobs/network/pdep", payload())
    upload_worker.run_one_job(session, job)
    read = client.get(f"/api/v1/jobs/{job.id}")
    assert read.status_code == 200, read.text[:600]
    (from_job,) = [w for w in read.json()["result"]["warnings"] if w["code"] == CODE]
    assert from_job["context"]["optimised_structures"] == 4
    rows = _stored(client)
    assert len(rows) == 2 and len({r.record_id for r in rows}) == 2
    assert {r.record_type for r in rows} == {SubmissionRecordType.conformer_observation}


def test_the_sentence_falls_back_when_the_context_is_missing() -> None:
    assert "20" not in render_message(CODE, None)
    assert render_message(CODE, {"span_deg": "wide"}) == render_message(CODE, None)


def _params():
    from app.chemistry.basin_matching import BasinMatchParams

    return BasinMatchParams.from_scheme_params(dict(conformer_resolution.TORSION_BASIN_PARAMS))


def test_the_warning_is_built_only_for_a_defining_structure_in_a_basin_that_is_not_a_clique() -> None:
    from app.chemistry.basin_linkage import BasinShape

    wide = BasinShape(medoid_key=2, is_clique=False, span_deg=36.04, distance_sums={1: 1.0, 2: 0.5, 3: 1.0})
    clique = BasinShape(medoid_key=1, is_clique=True, span_deg=12.0, distance_sums={1: 0.2, 2: 0.2})
    assert conformer_resolution.wide_basin_warning(clique, _params(), defining=True, field="geometry") is None
    assert conformer_resolution.wide_basin_warning(wide, _params(), defining=False, field="geometry") is None
    assert conformer_resolution.wide_basin_warning(None, _params(), defining=True, field="geometry") is None
    warning = conformer_resolution.wide_basin_warning(wide, _params(), defining=True, field="geometry")
    assert warning.code == CODE and warning.context["span_deg"] == 36.0
    assert "20 degrees for a heavy-atom or methyl rotor" in warning.message
    assert "30 degrees for a one- or two-hydrogen rotor" in warning.message


def test_a_rigid_wide_basin_is_described_without_a_torsion_span() -> None:
    """Structures of a molecule with no rotor are linked by RMSD: the basin has no torsion span to report."""
    from app.chemistry.basin_linkage import BasinShape

    rigid = BasinShape(medoid_key=2, is_clique=False, span_deg=0.0, distance_sums={1: 1.0, 2: 0.5, 3: 1.0})
    warning = conformer_resolution.wide_basin_warning(rigid, _params(), defining=True, field="geometry")
    assert warning.context == {"optimised_structures": 3}
    assert "of 3 optimised structures" in warning.message and "a wide basin" in warning.message
    assert "torsion" not in warning.message and "degrees" not in warning.message and "0.0" not in warning.message
    assert warning.message == render_message(CODE, warning.context)
    # A stored span of zero is never turned into a torsion claim either.
    stale = {"optimised_structures": 3, "span_deg": 0.0, "tolerance_heavy_deg": 20, "tolerance_terminal_h_deg": 30}
    assert render_message(CODE, stale) == warning.message


def test_every_workflow_that_settles_a_basin_collects_the_warnings_and_returns_them() -> None:
    """Each workflow that calls ``settle_conformer_basin`` extends a warning list with
    ``collect_wide_basin_warnings`` once, outside any loop, and that list leaves the workflow."""
    import ast
    from pathlib import Path

    def named(node: ast.AST, name: str) -> bool:
        return isinstance(node, ast.Name) and node.id == name

    workflows = Path(conformer_resolution.__file__).resolve().parents[1] / "workflows"
    settling = 0
    for path in sorted(workflows.glob("*.py")):
        tree = ast.parse(path.read_text())
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        if not any(named(c.func, "settle_conformer_basin") for c in calls):
            continue
        settling += 1
        sinks: list[str] = []
        for node in ast.walk(tree):
            value = None
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "extend" and node.args:
                value, target = node.args[0], node.func.value
            elif isinstance(node, ast.Assign):
                value, target = node.value, node.targets[0]
            if isinstance(value, ast.Call) and named(value.func, "collect_wide_basin_warnings"):
                assert isinstance(target, ast.Name), path.name
                sinks.append(target.id)
        assert len(sinks) == 1, f"{path.name} collects the basin warnings {len(sinks)} times"
        in_a_loop = [
            c
            for loop in ast.walk(tree)
            if isinstance(loop, (ast.For, ast.While))
            for c in ast.walk(loop)
            if isinstance(c, ast.Call) and named(c.func, "collect_wide_basin_warnings")
        ]
        assert not in_a_loop, f"{path.name} judges the basin before every structure is filed"
        sink = sinks[0]
        # The list leaves the workflow: as ``warnings=<list>``, as a ``"warnings"`` entry, by extending a list that
        # does, or because it is the caller's own list.
        leaving = {
            kw.value.id for c in calls for kw in c.keywords if kw.arg == "warnings" and isinstance(kw.value, ast.Name)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                leaving |= {
                    v.id
                    for k, v in zip(node.keys, node.values, strict=True)
                    if isinstance(k, ast.Constant) and k.value == "warnings" and isinstance(v, ast.Name)
                }
            if isinstance(node, ast.Assign) and any(named(n, "warnings") for n in ast.walk(node.value)):
                leaving |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        feeds = {
            c.func.value.id
            for c in calls
            if getattr(c.func, "attr", None) == "extend"
            and isinstance(c.func.value, ast.Name)
            and any(named(a, sink) for a in c.args)
        }
        assert sink in leaving or feeds & leaving, f"{path.name} never returns {sink}"
    assert settling == 4, f"{settling} workflows settle a basin: a route was added or removed"

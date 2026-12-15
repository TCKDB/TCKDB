"""H298 selection under a stored ordering, end to end over stored records.

Every record is built with its own source calculation at a real level of theory, so the method group is derived from the
record's own links. ``created_at`` is always set explicitly: records in one test transaction would otherwise share the
database's ``now()`` and "newest first" would silently be a full tie.
"""

from __future__ import annotations

import copy
import json

import pytest
from tckdb_schemas.selection_ordering import RULE_VOCABULARY_VERSION, rules_digest

from app.db.models.calculation import CalculationWavefunctionDiagnostic
from app.db.models.common import (
    CalculationType,
    SelectionOrderingAuthorKind,
    SubmissionRecordType,
    ThermoCalculationRole,
)
from app.db.models.common import RecordReviewStatus as S
from app.db.models.selection_ordering import SelectionOrdering
from app.services.thermo_selection import ReplayError, replay_decision, replay_matches
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    make_calculation,
    make_lot,
    set_review,
)
from tests.services.thermo_selection._support import make_thermo, species_entry_for

pytestmark = pytest.mark.usefixtures("stamped_scientific")

EQUILIBRIUM = {"target": {"kind": "equilibrium_ensemble"}}


def select(client, entry, body=None, *, manifest=False):
    url = f"/api/v1/scientific/species-entries/{entry.public_ref}/thermo/select" + ("/manifest" if manifest else "")
    return client.post(url, json=body or EQUILIBRIUM)


def record(session, entry, method, basis=None, *, age_days=0, status=None, t1=None):
    """A thermo record whose energy is one single-point calculation at ``method``/``basis``; optional stored T1."""
    thermo = make_thermo(session, entry, h298=-74.6, age_days=age_days)
    lot = make_lot(session, method=method, basis=basis)
    calc = make_calculation(session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id)
    attach_thermo_source_calculation(session, thermo=thermo, calculation=calc, role=ThermoCalculationRole.sp)
    if t1 is not None:
        session.add(CalculationWavefunctionDiagnostic(calculation_id=calc.id, t1_diagnostic=t1))
        session.flush()
    if status is not None:  # last: an approved record's links are immutable
        set_review(session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=status)
    return thermo


@pytest.fixture
def methyl(db_session):
    return species_entry_for(db_session, "Methyl")


@pytest.fixture
def methane(db_session):
    return species_entry_for(db_session, "Methane")


def ch3_set(session, entry):
    return {
        "xtb": record(session, entry, "GFN2-xTB", age_days=0),
        "b3lyp": record(session, entry, "B3LYP", "6-31G(d)", age_days=1),
        "qb3": record(session, entry, "CBS-QB3", age_days=2),
        "g4": record(session, entry, "G4", age_days=3),
        "cc": record(session, entry, "CCSD(T)-F12", "cc-pVTZ-F12", age_days=4),
    }


def test_the_seeded_default_applies_when_the_request_names_none_and_orders_a_ch3_style_set(client, db_session, methyl):
    r = ch3_set(db_session, methyl)
    body = select(client, methyl).json()
    assert body["outcome"] == "first_under_ordering"
    assert body["selection"]["thermo_ref"] == r["cc"].public_ref
    assert body["selection"]["basis"] == "first_under_ordering" and body["selection"]["administrative"] is False
    assert body["fronts"] == [[r[k].public_ref] for k in ("cc", "g4", "qb3", "b3lyp", "xtb")]
    assert body["basis"] == "first under ordering tckdb_default v1: method group (cc_benchmark before composite)"
    assert body["selection"]["explanation"] == body["basis"]
    assert body["ordering"]["name"] == "tckdb_default" and body["ordering"]["version"] == 1
    assert body["request"]["ordering"] == body["ordering"]["ordering_ref"]
    by_ref = {c["thermo_ref"]: c for c in body["candidates"]}
    assert [by_ref[r[k].public_ref]["ordering_values"]["method_group"] for k in ("cc", "g4", "qb3", "b3lyp", "xtb")] == [
        "cc_benchmark", "composite", "composite_unvalidated", "dft", "semiempirical"]
    assert [by_ref[r[k].public_ref]["ordering_tier"] for k in ("cc", "g4", "qb3", "b3lyp", "xtb")] == [1, 2, 3, 4, 5]
    assert all(set(c["ordering_values"]) == {"review_rank", "method_group", "deposited_at"} for c in by_ref.values())


def test_an_explicit_ordering_ref_is_honoured_and_an_unknown_or_foreign_ref_is_refused(client, db_session, methyl):
    r = ch3_set(db_session, methyl)
    default = select(client, methyl).json()
    default_ref = default["ordering"]["ordering_ref"]
    assert default["selection"]["thermo_ref"] == r["cc"].public_ref
    assert select(client, methyl, {**EQUILIBRIUM, "ordering": default_ref}).status_code == 200

    rules = [{"kind": "deposited_at", "direction": "newest_first"}]
    newest = SelectionOrdering(
        name="test_newest",
        version=1,
        author_kind=SelectionOrderingAuthorKind.instance,
        rule_vocabulary_version=RULE_VOCABULARY_VERSION,
        rules=rules,
        rules_digest=rules_digest(rules),
    )
    db_session.add(newest)
    db_session.flush()
    named = select(client, methyl, {**EQUILIBRIUM, "ordering": newest.public_ref}).json()
    assert named["ordering"]["ordering_ref"] == newest.public_ref != default_ref
    assert named["ordering"]["name"] == "test_newest" and named["request"]["ordering"] == newest.public_ref
    assert named["selection"]["thermo_ref"] == r["xtb"].public_ref  # newest deposited, not the CC record
    assert named["basis"].startswith("first under ordering test_newest v1")
    assert select(client, methyl).json()["selection"]["thermo_ref"] == r["cc"].public_ref  # the default is unchanged

    unknown = select(client, methyl, {**EQUILIBRIUM, "ordering": "ord_aaaaaaaaaaaaaaaaaaaaaaaaaa"})
    assert unknown.status_code == 404 and unknown.json()["code"] == "handle_not_found"
    foreign = select(client, methyl, {**EQUILIBRIUM, "ordering": methyl.public_ref})
    assert foreign.status_code == 422 and foreign.json()["code"] == "handle_type_mismatch"


def test_a_singlet_cc_record_with_a_high_t1_drops_below_multireference_and_above_composite(client, db_session, methane):
    cc = record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12", t1=0.03)
    mrci = record(db_session, methane, "MRCI+Q", "cc-pVTZ")
    g4 = record(db_session, methane, "G4")
    body = select(client, methane).json()
    by_ref = {c["thermo_ref"]: c for c in body["candidates"]}
    assert by_ref[cc.public_ref]["ordering_values"]["method_group"] == "coupled_cluster_high_t1"  # the flag is set first
    assert body["fronts"] == [[mrci.public_ref], [cc.public_ref], [g4.public_ref]]
    assert body["selection"]["thermo_ref"] == mrci.public_ref


def test_canonical_ccsdt_and_f12_ccsdt_tie_on_the_method_rule_and_the_next_rule_decides(client, db_session, methane):
    standard = record(db_session, methane, "CCSD(T)", "aug-cc-pVQZ", age_days=1)
    benchmark = record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12", age_days=5)
    body = select(client, methane).json()
    by_ref = {c["thermo_ref"]: c for c in body["candidates"]}
    assert by_ref[standard.public_ref]["ordering_values"]["method_group"] == "cc_standard"
    assert by_ref[benchmark.public_ref]["ordering_values"]["method_group"] == "cc_benchmark"
    assert body["selection"]["thermo_ref"] == standard.public_ref  # newer, not "better basis"
    assert body["basis"].startswith("first under ordering tckdb_default v1: deposited at (")


def test_a_small_basis_ccsdt_record_ranks_above_g4_and_above_mrci(client, db_session, methane):
    cc = record(db_session, methane, "CCSD(T)", "cc-pVDZ")
    g4 = record(db_session, methane, "G4")
    mrci = record(db_session, methane, "MRCI+Q", "cc-pVTZ")
    body = select(client, methane).json()
    assert body["fronts"] == [[cc.public_ref], [mrci.public_ref], [g4.public_ref]]
    assert body["selection"]["thermo_ref"] == cc.public_ref


def test_a_singlet_canonical_ccsdt_record_with_a_high_t1_drops_below_mrci(client, db_session, methane):
    cc = record(db_session, methane, "CCSD(T)", "cc-pVTZ", t1=0.03)
    mrci = record(db_session, methane, "MRCI+Q", "cc-pVTZ")
    g4 = record(db_session, methane, "G4")
    body = select(client, methane).json()
    by_ref = {c["thermo_ref"]: c for c in body["candidates"]}
    assert by_ref[cc.public_ref]["ordering_values"]["method_group"] == "coupled_cluster_high_t1"
    assert body["fronts"] == [[mrci.public_ref], [cc.public_ref], [g4.public_ref]]


def test_a_low_t1_cc_record_is_not_demoted(client, db_session, methane):
    cc = record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12", t1=0.015)
    record(db_session, methane, "MRCI+Q", "cc-pVTZ")
    assert select(client, methane).json()["selection"]["thermo_ref"] == cc.public_ref


def test_an_open_shell_cc_record_with_a_high_t1_is_not_demoted(client, db_session, methyl):
    cc = record(db_session, methyl, "CCSD(T)-F12", "cc-pVTZ-F12", t1=0.05)
    record(db_session, methyl, "MRCI+Q", "cc-pVTZ")
    body = select(client, methyl).json()
    assert body["selection"]["thermo_ref"] == cc.public_ref
    assert {c["thermo_ref"]: c for c in body["candidates"]}[cc.public_ref]["ordering_values"]["method_group"] == "cc_benchmark"


def test_an_approved_dft_record_beats_an_unreviewed_cc_record_by_review_rank(client, db_session, methane):
    dft = record(db_session, methane, "B3LYP", "6-31G(d)", status=S.approved)
    record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12")
    body = select(client, methane).json()
    assert body["selection"]["thermo_ref"] == dft.public_ref
    assert body["basis"] == "first under ordering tckdb_default v1: review rank (approved before not_reviewed)"


def test_a_full_tie_is_returned_as_a_tie_and_swapping_ids_changes_nothing(client, db_session, methane):
    a = record(db_session, methane, "B3LYP", "6-31G(d)")
    b = record(db_session, methane, "B3LYP", "6-31G(d)")
    body = select(client, methane).json()
    assert body["outcome"] == "incomparable_alternatives" and body["selection"] is None
    assert set(body["fronts"][0]) == {a.public_ref, b.public_ref} and len(body["fronts"]) == 1
    assert "tie under ordering tckdb_default v1" in body["basis"]
    first = select(client, methane, {**EQUILIBRIUM, "result_mode": "first"}).json()
    assert first["selection"]["basis"] == "administrative_first" and first["selection"]["administrative"] is True


def test_the_policy_changes_only_the_display_order_never_the_outcome(client, db_session, methane):
    cc = record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12", age_days=9)
    record(db_session, methane, "B3LYP", "6-31G(d)", age_days=0)
    for policy in ("default", "latest", "most_reviewed"):
        body = select(client, methane, {**EQUILIBRIUM, "policy": policy}).json()
        assert body["outcome"] == "first_under_ordering" and body["selection"]["thermo_ref"] == cc.public_ref
    latest = select(client, methane, {**EQUILIBRIUM, "policy": "latest"}).json()
    assert latest["administrative_order"][0] != cc.public_ref  # display order is the newest deposited
    assert latest["fronts"][0] == [cc.public_ref]


def test_a_record_with_no_level_of_theory_ranks_last_as_unclassified(client, db_session, methane):
    plain = make_thermo(db_session, methane)
    dft = record(db_session, methane, "B3LYP", "6-31G(d)")
    body = select(client, methane).json()
    assert body["fronts"] == [[dft.public_ref], [plain.public_ref]]


def test_the_manifest_records_the_ordering_and_replays_and_refuses_edited_rules(client, db_session, methane):
    record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12", age_days=3)
    record(db_session, methane, "G4", age_days=1)
    manifest = select(client, methane, manifest=True).json()
    assert manifest["format"]["version"] == 7 and manifest["policy"]["version"] == 2
    ordering = manifest["decision"]["ordering"]
    assert manifest["request"]["ordering_ref"] == ordering["ref"]
    assert ordering["name"] == "tckdb_default" and ordering["version"] == 1 and len(ordering["rules"]) == 3
    assert manifest["decision"]["decided_by"]["rule"] == "method_group"
    assert {c["method_group"] for c in manifest["candidates"]} == {"cc_benchmark", "composite"}
    assert replay_matches(manifest)

    edited = copy.deepcopy(manifest)
    edited["decision"]["ordering"]["rules"] = [{"kind": "review_rank"}]
    with pytest.raises(ReplayError, match="digest"):
        replay_decision(edited)
    future = copy.deepcopy(manifest)
    future["decision"]["ordering"]["rule_vocabulary_version"] = 2
    with pytest.raises(ReplayError, match="vocabulary"):
        replay_decision(future)
    old = copy.deepcopy(manifest)
    old["format"]["version"] = 6
    with pytest.raises(ReplayError, match="format"):
        replay_decision(old)
    renamed = copy.deepcopy(manifest)
    renamed["request"]["ordering_ref"] = "ord_aaaaaaaaaaaaaaaaaaaaaaaaaa"
    with pytest.raises(ReplayError, match="different ordering"):
        replay_decision(renamed)


def test_a_manifest_whose_candidate_group_was_edited_no_longer_matches(client, db_session, methane):
    record(db_session, methane, "CCSD(T)-F12", "cc-pVTZ-F12")
    record(db_session, methane, "G4")
    manifest = select(client, methane, manifest=True).json()
    edited = json.loads(json.dumps(manifest))
    for c in edited["candidates"]:
        c["method_group"] = "dft"
    assert replay_matches(edited) is False


def test_the_group_comes_from_the_record_own_declared_level_when_it_links_no_calculation(client, db_session, methane):
    lot = make_lot(db_session, method="G4", basis=None)
    declared = make_thermo(db_session, methane, energy_lot_id=lot.id)
    other = record(db_session, methane, "GFN2-xTB")
    body = select(client, methane).json()
    assert body["fronts"] == [[declared.public_ref], [other.public_ref]]

"""A mechanism export may name a stored ordering for thermo; with none named it never picks.

The fixture is one reactant with two approved, mechanism-ready thermo records: a coupled-cluster record deposited
earlier and a semiempirical record deposited later. The seeded default ranks the first ahead (method group), a
newest-first ordering ranks the second ahead (deposition time), so an export that ignores the ordering, or that ranks
with a rule of its own, cannot pass both. Each test names what it kills.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from tckdb_schemas.selection_ordering import RULE_VOCABULARY_VERSION, rules_digest

from app.db.models.common import (
    CalculationType,
    RecordReviewStatus,
    SelectionOrderingAuthorKind,
    SubmissionRecordType,
    ThermoCalculationRole,
)
from app.db.models.selection_ordering import SelectionOrdering
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    attach_thermo_nasa9,
    attach_thermo_source_calculation,
    break_custody,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_lot,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
    set_review,
)
from tests.services.thermo_selection._support import make_thermo

pytestmark = pytest.mark.usefixtures("stamped_scientific")

EXPORT = "/api/v1/scientific/export"
FORMATS = pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
APPROVED = RecordReviewStatus.approved

#: The NASA ``a6`` each record carries, so the file shows which record it was written from.
CC_A6, XTB_A6 = -1111.0, -2222.0


@pytest.fixture
def curator(login_as, _api_curator_user):
    login_as(_api_curator_user)


def _record(db_session, entry, method, basis=None, *, age_days, a6, status=APPROVED, form="nasa7", broken=False, above_298=False):
    """A gas, 1 atm, equilibrium-ensemble thermo with a polynomial and one source calculation at ``method``.

    ``form`` is ``nasa7`` (the default), ``nasa9`` or ``scalar`` (the H298 value only, which no file can hold);
    ``broken`` hard-fails the source calculation, so the evidence evaluation of the record hard-fails. ``above_298``
    stores no H298 scalar and a NASA-7 fit that starts at 400 K: a whole polynomial the file can hold, and a record that
    cannot answer H298 at 298.15 K.
    """
    thermo = make_thermo(
        db_session, entry, h298=None if above_298 else -74.6, age_days=age_days, reference_pressure_bar=1.01325
    )
    if form == "nasa7":
        nasa = attach_thermo_nasa(db_session, thermo=thermo, t_low=400.0 if above_298 else 200.0)
        nasa.a6 = a6
    elif form == "nasa9":
        attach_thermo_nasa9(db_session, thermo=thermo)
    lot = make_lot(db_session, method=method, basis=basis)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id)
    if broken:  # only a required role (the optimisation, not the single point) can hard-fail the record
        break_custody(db_session, calc)
    role = ThermoCalculationRole.opt if broken else ThermoCalculationRole.sp
    attach_thermo_source_calculation(db_session, thermo=thermo, calculation=calc, role=role)
    set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=status)
    return thermo


def _ordering(db_session, name, rules):
    row = SelectionOrdering(
        name=name,
        version=1,
        author_kind=SelectionOrderingAuthorKind.instance,
        rule_vocabulary_version=RULE_VOCABULARY_VERSION,
        rules=rules,
        rules_digest=rules_digest(rules),
    )
    db_session.add(row)
    db_session.flush()
    return row


@pytest.fixture
def newest(db_session):
    """Newest deposited first: the opposite of the seeded default on this fixture."""
    return _ordering(db_session, "test_newest", [{"kind": "deposited_at", "direction": "newest_first"}])


@pytest.fixture
def default_ordering(db_session):
    from app.services.selection_orderings import instance_default_row

    return instance_default_row(db_session)


def _reaction(db_session, records):
    """``C -> CO`` where the reactant has the thermo ``records`` (``(key, method, basis, age_days, a6)``, with an optional last ``dict`` of ``_record`` options) and the product one."""
    entries = {}
    for key, smiles in (("a", "C"), ("c", "CO")):
        entries[key] = make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("BO")))
    thermos = {
        key: _record(db_session, entries["a"], method, basis, age_days=age, a6=a6, **(extra[0] if extra else {}))
        for key, method, basis, age, a6, *extra in records
    }
    _record(db_session, entries["c"], "B3LYP", "6-31G(d)", age_days=1, a6=-3333.0)
    chem = make_chem_reaction(db_session, reactants=[entries["a"].species], products=[entries["c"].species])
    reaction_entry = make_reaction_entry(
        db_session, reaction=chem, reactant_entries=[entries["a"]], product_entries=[entries["c"]]
    )
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry, direction="forward")
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id, status=APPROVED)
    return {"reaction": reaction_entry, "entries": entries, "kinetics": kinetics, **thermos}


@pytest.fixture
def world(db_session):
    """The reactant has an older coupled-cluster record and a newer semiempirical one, both approved."""
    return _reaction(
        db_session,
        [("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6), ("xtb", "GFN2-xTB", None, 0, XTB_A6)],
    )


def _post(client, fmt, world, *, params=None, **body):
    return client.post(
        f"{EXPORT}/{fmt}", params=params, json={"seed": {"reaction_refs": [world["reaction"].public_ref]}, **body}
    )


def _package(response):
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    files = {name: archive.read(name).decode() for name in archive.namelist() if name != "manifest.json"}
    return files, json.loads(archive.read("manifest.json"))


def _holds(fmt, files, a6):
    """Whether the thermo of the file carries the NASA-7 block whose ``a6`` is ``a6``."""
    return (f"{a6:.8E}" in files["therm.dat"]) if fmt == "chemkin" else (f"{a6}," in files["mechanism.yaml"])


def _select(client, entry, ordering):
    body = {"target": {"kind": "equilibrium_ensemble"}, "ordering": ordering.public_ref}
    response = client.post(f"/api/v1/scientific/species-entries/{entry.public_ref}/thermo/select", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_without_an_ordering_the_export_still_refuses_to_pick(client, db_session, curator, world):
    """Kills: an export that applies the instance default ordering when none is named."""
    resp = _post(client, "chemkin", world)

    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "export_selection_ambiguous"
    (ambiguous,) = body["context"]["ambiguous"]
    assert set(ambiguous) == {"subject_kind", "subject_ref", "record_kind", "candidate_refs", "named_refs", "select_endpoint"}
    assert sorted(ambiguous["candidate_refs"]) == sorted([world["cc"].public_ref, world["xtb"].public_ref])
    assert set(body["context"]) == {"ambiguous", "unmatched", "resolve_with"}
    assert "ordering" not in body["detail"]


@FORMATS
def test_each_ordering_exports_the_record_it_ranks_first(client, db_session, curator, world, newest, default_ordering, fmt):
    """Kills: an export that ignores the ordering (A and B would give the same refusal or the same record)."""
    for ordering, winner, loser, a6 in (
        (default_ordering, world["cc"], world["xtb"], CC_A6),
        (newest, world["xtb"], world["cc"], XTB_A6),
    ):
        files, manifest = _package(_post(client, fmt, world, ordering=ordering.public_ref))
        assert manifest["records"] == "named"
        assert winner.public_ref in manifest["licenses"] and loser.public_ref not in manifest["licenses"]
        assert _holds(fmt, files, a6)
        assert not _holds(fmt, files, XTB_A6 if a6 == CC_A6 else CC_A6)


def test_the_export_pick_is_the_select_endpoints_pick_under_the_same_ordering(
    client, db_session, curator, world, newest, default_ordering
):
    """Kills: a second ranking in the export that drifts from the one the select endpoint applies."""
    for ordering in (default_ordering, newest):
        picked = _select(client, world["entries"]["a"], ordering)["selection"]["thermo_ref"]
        _, manifest = _package(_post(client, "chemkin", world, ordering=ordering.public_ref))
        (decision,) = manifest["thermo_ordering"]["decisions"]
        assert decision["thermo_ref"] == picked and picked in manifest["licenses"]


def test_a_first_tier_tie_is_refused_with_the_tied_refs_and_the_ordering(client, db_session, curator, newest):
    """Kills: a tie broken by id or display order; a refusal that does not say which records tied under which ordering."""
    world = _reaction(db_session, [("one", "GFN2-xTB", None, 0, XTB_A6), ("two", "GFN2-xTB", None, 0, CC_A6)])

    resp = _post(client, "chemkin", world, ordering=newest.public_ref)

    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "export_selection_ambiguous"
    (ambiguous,) = body["context"]["ambiguous"]
    assert sorted(ambiguous["tied_refs"]) == sorted([world["one"].public_ref, world["two"].public_ref])
    assert sorted(ambiguous["candidate_refs"]) == sorted(ambiguous["tied_refs"])
    assert ambiguous["ordering"] == {"ordering_ref": newest.public_ref, "name": "test_newest", "version": 1}
    assert "test_newest" in body["detail"]


def test_a_lower_tier_record_is_a_candidate_but_never_one_of_the_tied_refs(
    client, db_session, curator, newest, default_ordering
):
    """Kills: a tie report that lists every candidate instead of the first tier."""
    world = _reaction(
        db_session,
        [("one", "GFN2-xTB", None, 0, XTB_A6), ("two", "GFN2-xTB", None, 0, CC_A6), ("old", "B3LYP", "6-31G(d)", 9, -4444.0)],
    )

    resp = _post(client, "chemkin", world, ordering=newest.public_ref)

    (ambiguous,) = resp.json()["context"]["ambiguous"]
    assert sorted(ambiguous["tied_refs"]) == sorted([world["one"].public_ref, world["two"].public_ref])
    assert world["old"].public_ref in ambiguous["candidate_refs"] and world["old"].public_ref not in ambiguous["tied_refs"]


@FORMATS
def test_a_named_thermo_ref_beats_the_ordering(client, db_session, curator, world, default_ordering, fmt):
    """Kills: an ordering that overrides a record the request named."""
    files, manifest = _package(
        _post(client, fmt, world, ordering=default_ordering.public_ref, thermo_refs=[world["xtb"].public_ref])
    )

    assert _holds(fmt, files, XTB_A6) and not _holds(fmt, files, CC_A6)
    assert manifest["thermo_ordering"]["decisions"] == []
    assert manifest["thermo_ordering"]["ordering_ref"] == default_ordering.public_ref


def test_kinetics_is_not_ordered(client, db_session, curator, world, default_ordering):
    """Kills: an ordering that also picks among several kinetics records."""
    second = make_kinetics(db_session, reaction_entry=world["reaction"], direction="forward", a=2.0e12)
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=second.id, status=APPROVED)

    resp = _post(client, "chemkin", world, ordering=default_ordering.public_ref)

    assert resp.status_code == 422, resp.text
    (ambiguous,) = resp.json()["context"]["ambiguous"]
    assert ambiguous["record_kind"] == "kinetics" and ambiguous["subject_ref"] == world["reaction"].public_ref
    assert set(ambiguous) == {"subject_kind", "subject_ref", "record_kind", "candidate_refs", "named_refs", "select_endpoint"}


@pytest.mark.parametrize(
    ("ordering", "status", "code"),
    [
        ("ord_aaaaaaaaaaaaaaaaaaaaaaaaaa", 404, "handle_not_found"),
        ("spe_aaaaaaaaaaaaaaaaaaaaaaaaaa", 422, "handle_type_mismatch"),
        ("not a ref", 422, "invalid_handle"),
    ],
)
@FORMATS
def test_a_bad_ordering_ref_is_refused_before_the_record_set_is_built(client, curator, fmt, ordering, status, code):
    """Kills: resolving the ordering after the seed (a bad seed would hide it), or ignoring a ref that names nothing."""
    seed = {"reaction_refs": ["rxe_aaaaaaaaaaaaaaaaaaaaaaaaaa"]}
    assert client.post(f"{EXPORT}/{fmt}", json={"seed": seed}).json()["code"] == "export_seed_unresolved"

    resp = client.post(f"{EXPORT}/{fmt}", json={"seed": seed, "ordering": ordering})

    assert resp.status_code == status, resp.text
    assert resp.json()["code"] == code


@FORMATS
def test_the_manifest_cites_the_ordering_and_the_rule_that_decided(
    client, db_session, curator, world, newest, default_ordering, fmt
):
    """Kills: a manifest that does not say which ordering, version and rule produced the choice."""
    for ordering, winner, rule in ((default_ordering, world["cc"], "method_group"), (newest, world["xtb"], "deposited_at")):
        _, manifest = _package(_post(client, fmt, world, ordering=ordering.public_ref))
        block = manifest["thermo_ordering"]
        assert (block["ordering_ref"], block["name"], block["version"]) == (ordering.public_ref, ordering.name, ordering.version)
        assert block["rules_digest"] == ordering.rules_digest
        (decision,) = block["decisions"]
        assert decision["species_entry_ref"] == world["entries"]["a"].public_ref
        assert decision["thermo_ref"] == winner.public_ref
        assert decision["outcome"] == "first_under_ordering"
        assert decision["decided_by"]["rule"] == rule
        assert decision["basis"].startswith(f"first under ordering {ordering.name} v{ordering.version}")


def test_the_manifest_has_no_ordering_block_when_none_was_named(client, db_session, curator, world):
    """Kills: a manifest that reports an ordering on a request that named none."""
    _, manifest = _package(_post(client, "chemkin", world, thermo_refs=[world["cc"].public_ref]))
    assert "thermo_ordering" not in manifest


def test_the_ordering_block_survives_the_curated_profiles_withhold(client, db_session, curator, world, newest):
    """Kills: a decisions block keyed by thermo ref, which the curated document withhold refuses to place."""
    _, manifest = _package(_post(client, "chemkin", world, params={"profile": "curated"}, ordering=newest.public_ref))
    assert manifest["profile"] == "curated"
    (decision,) = manifest["thermo_ordering"]["decisions"]
    assert decision["thermo_ref"] == world["xtb"].public_ref


# -- what the ordering ranks: the candidates the file can write, after select's record-level exclusions -----------


@FORMATS
def test_a_first_choice_the_file_cannot_write_is_not_exported(client, db_session, curator, default_ordering, fmt):
    """Kills: ranking records the file cannot hold (the default ranks the H298-only coupled-cluster record first)."""
    world = _reaction(
        db_session,
        [
            ("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6, {"form": "scalar"}),
            ("xtb", "GFN2-xTB", None, 0, XTB_A6),
        ],
    )

    files, manifest = _package(_post(client, fmt, world, ordering=default_ordering.public_ref))

    assert _holds(fmt, files, XTB_A6) and not _holds(fmt, files, CC_A6)
    assert world["cc"].public_ref not in manifest["licenses"]
    (decision,) = manifest["thermo_ordering"]["decisions"]
    assert decision["thermo_ref"] == world["xtb"].public_ref
    assert decision["outcome"] == "sole_eligible_candidate"
    assert decision["not_ranked"] == [{"thermo_ref": world["cc"].public_ref, "reasons": ["not_writable_by_format"]}]


@FORMATS
def test_with_no_writable_candidate_the_export_refuses_exactly_as_without_an_ordering(
    client, db_session, curator, default_ordering, fmt
):
    """Kills: an ordering that exports a record the file cannot write when every candidate is such a record."""
    world = _reaction(
        db_session,
        [
            ("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6, {"form": "scalar"}),
            ("xtb", "GFN2-xTB", None, 0, XTB_A6, {"form": "scalar"}),
        ],
    )
    plain = _post(client, fmt, world)
    ordered = _post(client, fmt, world, ordering=default_ordering.public_ref)

    assert plain.status_code == ordered.status_code == 422, ordered.text
    assert plain.json()["code"] == ordered.json()["code"] == "export_selection_ambiguous"
    assert ordered.json()["context"] == plain.json()["context"]


def test_each_format_ranks_what_its_own_writer_can_write(client, db_session, curator, default_ordering):
    """Kills: one writability rule for both formats: Cantera writes a NASA-9-only record, CHEMKIN cannot."""
    world = _reaction(
        db_session,
        [
            ("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6, {"form": "nasa9"}),
            ("xtb", "GFN2-xTB", None, 0, XTB_A6),
        ],
    )

    _, chemkin = _package(_post(client, "chemkin", world, ordering=default_ordering.public_ref))
    _, cantera = _package(_post(client, "cantera", world, ordering=default_ordering.public_ref))

    (chemkin_decision,) = chemkin["thermo_ordering"]["decisions"]
    (cantera_decision,) = cantera["thermo_ordering"]["decisions"]
    assert chemkin_decision["thermo_ref"] == world["xtb"].public_ref
    assert cantera_decision["thermo_ref"] == world["cc"].public_ref
    assert cantera_decision["outcome"] == "first_under_ordering"


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_a_candidate_select_excludes_for_hard_failed_evidence_is_not_exported(
    client, db_session, curator, default_ordering, fmt
):
    """Kills: ranking a candidate whose evidence hard-fails, which the select endpoint leaves out of its ordering."""
    world = _reaction(
        db_session,
        [
            ("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6, {"broken": True}),
            ("xtb", "GFN2-xTB", None, 0, XTB_A6),
        ],
    )
    picked = _select(client, world["entries"]["a"], default_ordering)["selection"]["thermo_ref"]
    assert picked == world["xtb"].public_ref  # the select endpoint's own answer

    files, manifest = _package(_post(client, fmt, world, ordering=default_ordering.public_ref))

    assert _holds(fmt, files, XTB_A6) and not _holds(fmt, files, CC_A6)
    (decision,) = manifest["thermo_ordering"]["decisions"]
    assert decision["thermo_ref"] == picked
    assert decision["not_ranked"] == [{"thermo_ref": world["cc"].public_ref, "reasons": ["evidence_hard_fail"]}]


@FORMATS
def test_the_exclusions_are_the_record_level_ones_not_the_h298_ones(
    client, db_session, curator, default_ordering, fmt
):
    """Kills: applying select's H298 applicability to the export. The record cannot answer H298 at 298.15 K, so the
    select endpoint leaves it out; the export writes the whole polynomial, so it still ranks it, and it is first."""
    world = _reaction(
        db_session,
        [
            ("cc", "CCSD(T)-F12", "cc-pVTZ-F12", 4, CC_A6, {"above_298": True}),
            ("xtb", "GFN2-xTB", None, 0, XTB_A6),
        ],
    )
    assert _select(client, world["entries"]["a"], default_ordering)["selection"]["thermo_ref"] == world["xtb"].public_ref

    files, manifest = _package(_post(client, fmt, world, ordering=default_ordering.public_ref))

    assert _holds(fmt, files, CC_A6) and not _holds(fmt, files, XTB_A6)
    (decision,) = manifest["thermo_ordering"]["decisions"]
    assert decision["thermo_ref"] == world["cc"].public_ref and decision["not_ranked"] == []

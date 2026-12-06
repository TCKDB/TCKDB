"""``kinetics.reversible`` on uploads, and ``rate_orientation`` on every read that carries a kinetics record."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from sqlalchemy import select

from app.db.models.common import (
    ArrheniusAUnits,
    KineticsDirection,
    ReadProfile,
    RecordReviewStatus,
    SubmissionRecordType,
    ThermoTargetKind,
)
from app.db.models.kinetics import Kinetics
from app.services.scientific_read.profile import resolve_read_profile
from app.services.scientific_read.ref_guard import GATED_REF_RE, GATED_TYPES, withheld_evidence_refs
from tests.api.test_api_bundle_kinetics_evidence_parity import _bundle, _standalone
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)

_ROUTES = pytest.mark.parametrize("send", [_standalone, _bundle], ids=["standalone", "bundle"])


def _stored(db_session) -> Kinetics:
    return db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc())).first()


@_ROUTES
@pytest.mark.parametrize("stated", [True, False])
def test_a_stated_reversible_is_stored_on_the_record(client, db_session, send, stated):
    response = send(client, {"reversible": stated})
    assert response.status_code in (200, 201), response.text
    assert _stored(db_session).reversible is stated


@_ROUTES
def test_an_unstated_reversible_is_stored_as_null(client, db_session, send):
    response = send(client, {})
    assert response.status_code in (200, 201), response.text
    assert _stored(db_session).reversible is None


def _approved_species(db_session, smiles: str, tag: str):
    entry = make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key(tag)))
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    thermo.phase = "gas"
    thermo.reference_pressure_bar = 1.01325
    thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
    attach_thermo_nasa(db_session, thermo=thermo)
    set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=RecordReviewStatus.approved)
    return entry


def _rate(db_session, entry, direction, **kwargs):
    row = make_kinetics(db_session, reaction_entry=entry, direction=direction, **kwargs)
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=row.id, status=RecordReviewStatus.approved)
    return row


@pytest.fixture
def mirror(db_session):
    """One rate of ``C -> CO`` deposited twice: forward on ``C -> CO`` and reverse on ``CO -> C``.

    Both entries are of one reaction.
    """
    from types import SimpleNamespace

    c = _approved_species(db_session, "C", "RON")
    co = _approved_species(db_session, "CO", "ROO")
    written = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[c.species], products=[co.species]),
        reactant_entries=[c],
        product_entries=[co],
    )
    turned = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[co.species], products=[c.species]),
        reactant_entries=[co],
        product_entries=[c],
    )
    return SimpleNamespace(
        c=c,
        co=co,
        written=written,
        turned=turned,
        forward=_rate(db_session, written, KineticsDirection.forward),
        reverse=_rate(db_session, turned, KineticsDirection.reverse),
    )


def test_the_two_deposits_are_entries_of_one_reaction(mirror):
    assert mirror.written.reaction_id == mirror.turned.reaction_id
    assert mirror.written.id != mirror.turned.id


def _sides(block: dict) -> tuple:
    return block["consumes"], block["produces"]


def test_the_same_rate_deposited_both_ways_round_reads_with_one_orientation(client, mirror):
    blocks = {}
    for name, entry in (("written", mirror.written), ("turned", mirror.turned)):
        body = client.get(f"/api/v1/scientific/reaction-entries/{entry.id}/kinetics").json()
        (record,) = body["records"]
        blocks[name] = record["rate_orientation"]
    expected = (
        [{"species_entry_ref": mirror.c.public_ref, "stoichiometry": 1}],
        [{"species_entry_ref": mirror.co.public_ref, "stoichiometry": 1}],
    )
    assert _sides(blocks["written"]) == _sides(blocks["turned"]) == expected
    assert blocks["written"]["basis"] == "entry_as_written"
    assert blocks["turned"]["basis"] == "entry_reversed"
    assert blocks["written"]["reaction_entry_ref"] == mirror.written.public_ref
    assert blocks["turned"]["reaction_entry_ref"] == mirror.turned.public_ref


def _chemkin(client, entry) -> tuple[list[str], dict]:
    response = client.post("/api/v1/scientific/export/chemkin", json={"seed": {"reaction_refs": [entry.public_ref]}})
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    body = archive.read("chem.inp").decode().split("REACTIONS", 1)[1]
    lines = [line for line in body.splitlines()[1:] if "=" in line and not line.lstrip().startswith("!")]
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["counts"]["reaction_lines"] == len(lines) == int(response.headers["X-TCKDB-Reaction-Lines"])
    return lines, manifest


def test_the_same_rate_deposited_both_ways_round_exports_the_same_line(client, mirror, login_as, _api_curator_user):
    login_as(_api_curator_user)
    (written,), _ = _chemkin(client, mirror.written)
    (turned,), _ = _chemkin(client, mirror.turned)
    assert written == turned
    assert written.startswith("C1H4 <=> C1H4O1 ")


def test_a_rate_with_no_direction_is_never_a_line_and_is_always_labelled(
    client, db_session, mirror, login_as, _api_curator_user
):
    direction = None
    c2 = _approved_species(db_session, "CC", "ROP")
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[mirror.c.species], products=[c2.species]),
        reactant_entries=[mirror.c],
        product_entries=[c2],
    )
    _rate(db_session, entry, direction)

    (record,) = client.get(f"/api/v1/scientific/reaction-entries/{entry.id}/kinetics").json()["records"]
    block = record["rate_orientation"]
    assert block["basis"] == "not_recorded"
    assert block["consumes"] is None and block["produces"] is None

    login_as(_api_curator_user)
    # Beside a rate that has a direction: one line, one gap, both counted in the manifest and in the headers.
    response = client.post(
        "/api/v1/scientific/export/chemkin",
        json={"seed": {"reaction_refs": [mirror.written.public_ref, entry.public_ref]}},
    )
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    manifest = json.loads(archive.read("manifest.json"))
    body = archive.read("chem.inp").decode().split("REACTIONS", 1)[1]
    assert len([line for line in body.splitlines()[1:] if "=" in line]) == 1
    (gap,) = [g for g in manifest["gaps"] if g["kind"] == "kinetics_direction"]
    assert gap["ref"] == entry.public_ref
    assert gap["detail"] == "direction not recorded: no line written"
    assert manifest["counts"]["reactions"] == 2
    assert manifest["counts"]["reaction_lines"] == 1
    assert manifest["counts"]["gaps_by_kind"]["kinetics_direction"] == 1
    assert sum(manifest["counts"]["gaps_by_kind"].values()) == manifest["counts"]["gaps"]
    assert response.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert response.headers["X-TCKDB-Direction-Gaps"] == "1"

    # Alone, it would be a mechanism with no reaction: refused.
    refused = client.post("/api/v1/scientific/export/chemkin", json={"seed": {"reaction_refs": [entry.public_ref]}})
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "export_no_reaction_direction"
    assert refused.json()["context"] == {"reactions": 1, "without_direction": 1}


def test_an_export_of_species_alone_is_not_refused_for_want_of_a_direction(client, mirror, login_as, _api_curator_user):
    login_as(_api_curator_user)
    response = client.post(
        "/api/v1/scientific/export/chemkin", json={"seed": {"species_refs": [mirror.c.public_ref]}}
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-TCKDB-Reaction-Lines"] == "0"
    assert response.headers["X-TCKDB-Direction-Gaps"] == "0"


def test_every_kinetics_read_route_carries_the_block(client, mirror, login_as, _api_curator_user):
    entry, row = mirror.turned, mirror.reverse
    expected = {
        "consumes": [{"species_entry_ref": mirror.c.public_ref, "stoichiometry": 1}],
        "produces": [{"species_entry_ref": mirror.co.public_ref, "stoichiometry": 1}],
        "basis": "entry_reversed",
        "reaction_entry_ref": entry.public_ref,
    }

    detail = client.get(f"/api/v1/kinetics/{row.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["rate_orientation"] == expected

    listed = client.get("/api/v1/kinetics", params={"reaction_entry_id": entry.id})
    assert listed.status_code == 200, listed.text
    assert [item["rate_orientation"] for item in listed.json()["items"]] == [expected]

    search = client.post("/api/v1/scientific/kinetics/search", json={"reaction_entry_ref": entry.public_ref})
    assert search.status_code == 200, search.text
    assert [r["kinetics"]["rate_orientation"] for r in search.json()["records"]] == [expected]

    login_as(_api_curator_user)
    ndjson = client.get("/api/v1/scientific/export/ndjson", params={"reaction_ref": entry.public_ref})
    assert ndjson.status_code == 200, ndjson.text
    (reaction,) = [r for r in map(json.loads, ndjson.text.splitlines()) if r.get("record_type") == "reaction"]
    (exported,) = reaction["kinetics"]
    assert exported["rate_orientation"] == expected
    assert exported["reversible"] is None


def _reverse_block(mirror) -> dict:
    return {
        "consumes": [{"species_entry_ref": mirror.c.public_ref, "stoichiometry": 1}],
        "produces": [{"species_entry_ref": mirror.co.public_ref, "stoichiometry": 1}],
        "basis": "entry_reversed",
        "reaction_entry_ref": mirror.turned.public_ref,
    }


def test_the_analytics_kinetics_record_states_the_sides_of_a_reverse_rate(client, mirror):
    response = client.get("/api/v1/scientific/analytics/kinetics")
    assert response.status_code == 200, response.text[:600]
    record = next(r for r in response.json()["records"] if r["kinetics_ref"] == mirror.reverse.public_ref)
    assert record["rate_orientation"] == _reverse_block(mirror)
    assert record["reversible"] is None


def _select(client, entry, reactant_side: list[str]):
    return client.post(
        f"/api/v1/scientific/reaction-entries/{entry.public_ref}/kinetics/select",
        json={
            "reactant_side": reactant_side,
            "target": {"kind": "whole_reaction"},
            "coefficient_basis": "elementary_coefficient",
            "temperature_min_k": 500.0,
            "temperature_max_k": 1500.0,
            "pressure": {"kind": "independent"},
        },
    )


def test_a_selection_candidate_states_the_sides_of_a_reverse_rate(client, mirror):
    response = _select(client, mirror.turned, [mirror.c.public_ref])
    assert response.status_code == 200, response.text[:600]
    body = response.json()
    assert body["request"]["reactant_side"] == [mirror.c.public_ref]
    assert body["request"]["resolved_direction"] == "reverse"
    (candidate,) = [c for c in body["candidates"] if c["kinetics_ref"] == mirror.reverse.public_ref]
    assert candidate["direction"] == "reverse"
    assert candidate["rate_orientation"] == _reverse_block(mirror)


def _answer(body: dict, kinetics_ref: str) -> dict:
    (candidate,) = [c for c in body["candidates"] if c["kinetics_ref"] == kinetics_ref]
    orientation = candidate["rate_orientation"]
    return {
        "outcome": body["outcome"],
        "applicability": candidate["applicability"],
        "eligible": candidate["eligible"],
        "direction_reasons": sorted(r["code"] for r in candidate["reasons"] if "direction" in r["code"]),
        "consumes": orientation["consumes"],
        "produces": orientation["produces"],
    }


def test_the_same_rate_deposited_both_ways_round_gives_one_selection_answer_for_one_reactant_side(client, mirror):
    """Asking for the rate that consumes C: the forward record of ``C -> CO`` and the reverse record of ``CO -> C``."""
    written = _select(client, mirror.written, [mirror.c.public_ref])
    turned = _select(client, mirror.turned, [mirror.c.public_ref])
    assert written.status_code == 200 and turned.status_code == 200, (written.text[:400], turned.text[:400])
    assert written.json()["request"]["resolved_direction"] == "forward"
    assert turned.json()["request"]["resolved_direction"] == "reverse"
    one = _answer(written.json(), mirror.forward.public_ref)
    other = _answer(turned.json(), mirror.reverse.public_ref)
    assert one == other
    assert one["direction_reasons"] == []
    assert one["consumes"] == [{"species_entry_ref": mirror.c.public_ref, "stoichiometry": 1}]
    assert one["produces"] == [{"species_entry_ref": mirror.co.public_ref, "stoichiometry": 1}]


def test_asking_for_the_other_side_finds_no_rate_in_that_direction(client, mirror):
    """No reverse rate is derived: the only record of ``C -> CO`` consumes C, so it does not answer for CO."""
    response = _select(client, mirror.written, [mirror.co.public_ref])
    assert response.status_code == 200, response.text[:600]
    body = response.json()
    assert body["request"]["resolved_direction"] == "reverse"
    assert body["outcome"] == "no_applicable_candidate"
    (candidate,) = body["candidates"]
    assert "direction_mismatch" in [r["code"] for r in candidate["reasons"]]
    assert candidate["eligible"] is False


@pytest.mark.parametrize("side", ["both", "neither", "half"])
def test_a_reactant_side_that_is_not_a_side_of_the_entry_is_refused(client, db_session, mirror, side):
    stranger = _approved_species(db_session, "CC", "ROQ")
    asked = {
        "both": [mirror.c.public_ref, mirror.co.public_ref],
        "neither": [stranger.public_ref],
        "half": [mirror.c.public_ref, mirror.c.public_ref],
    }[side]
    response = _select(client, mirror.written, asked)
    assert response.status_code == 422, response.text[:600]
    body = response.json()
    assert body["code"] == "reactant_side_not_a_side_of_entry"
    assert body["context"] == {
        "reaction_entry_ref": mirror.written.public_ref,
        "sides": [[mirror.c.public_ref], [mirror.co.public_ref]],
    }


def test_the_refusal_names_only_refs_no_profile_withholds(client, db_session, mirror):
    """The context names a reaction entry and species entries: scoping parents, which the curated profile never hides.

    A species entry whose review is rejected is still named, as it is on every curated read of the reaction entry.
    """
    set_review(
        db_session,
        record_type=SubmissionRecordType.species_entry,
        record_id=mirror.co.id,
        status=RecordReviewStatus.rejected,
    )
    half = [mirror.c.public_ref, mirror.c.public_ref]
    bodies = {}
    for profile in ("exploratory", "curated"):
        response = client.post(
            f"/api/v1/scientific/reaction-entries/{mirror.written.public_ref}/kinetics/select",
            params={"profile": profile},
            json={
                "reactant_side": half,
                "target": {"kind": "whole_reaction"},
                "coefficient_basis": "elementary_coefficient",
                "temperature_min_k": 500.0,
                "temperature_max_k": 1500.0,
                "pressure": {"kind": "independent"},
            },
        )
        assert response.status_code == 422, response.text[:600]
        assert response.json()["code"] == "reactant_side_not_a_side_of_entry"
        bodies[profile] = response
    context = bodies["curated"].json()["context"]
    assert context == bodies["exploratory"].json()["context"] == {
        "reaction_entry_ref": mirror.written.public_ref,
        "sides": [[mirror.c.public_ref], [mirror.co.public_ref]],
    }
    named = [context["reaction_entry_ref"], *context["sides"][0], *context["sides"][1]]
    assert sorted(ref.split("_", 1)[0] for ref in named) == ["rxe", "spe", "spe"]
    assert not {"rxe", "spe"} & set(GATED_TYPES)
    assert [ref for ref in named if GATED_REF_RE.match(ref)] == []
    assert withheld_evidence_refs(db_session, named, profile=resolve_read_profile(db_session, profile=ReadProfile.curated)) == set()


def test_a_selection_on_an_entry_with_two_equal_sides_resolves_no_direction(client, db_session):
    """``A -> A``: the one side is both the reactants and the products, so neither direction is the one asked for."""
    a = _approved_species(db_session, "CC", "ROP")
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[a.species], products=[a.species]),
        reactant_entries=[a],
        product_entries=[a],
    )
    rate = _rate(db_session, entry, KineticsDirection.forward)
    response = _select(client, entry, [a.public_ref])
    assert response.status_code == 200, response.text[:600]
    body = response.json()
    assert body["request"]["reactant_side"] == [a.public_ref]
    assert body["request"]["resolved_direction"] is None
    (candidate,) = [c for c in body["candidates"] if c["kinetics_ref"] == rate.public_ref]
    assert candidate["rate_orientation"]["basis"] == "symmetric"
    assert [r["code"] for r in candidate["reasons"] if "direction" in r["code"]] == []


def test_the_old_selection_direction_field_is_refused(client, mirror):
    response = client.post(
        f"/api/v1/scientific/reaction-entries/{mirror.written.public_ref}/kinetics/select",
        json={
            "direction": "forward",
            "reactant_side": [mirror.c.public_ref],
            "target": {"kind": "whole_reaction"},
            "coefficient_basis": "elementary_coefficient",
            "temperature_min_k": 500.0,
            "temperature_max_k": 1500.0,
            "pressure": {"kind": "independent"},
        },
    )
    assert response.status_code == 422, response.text[:600]
    assert ("body", "direction") in [tuple(e["loc"]) for e in response.json()["detail"]]


def test_the_ml_reaction_export_states_the_sides_of_a_reverse_rate(
    client, db_session, mirror, login_as, _api_curator_user
):
    set_review(
        db_session,
        record_type=SubmissionRecordType.reaction_entry,
        record_id=mirror.turned.id,
        status=RecordReviewStatus.approved,
    )
    # A second record on the entry, stating its own reversibility before it is approved.
    stated = make_kinetics(db_session, reaction_entry=mirror.turned, direction=KineticsDirection.reverse, a=2.0e-12)
    stated.reversible = True
    db_session.flush()
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=stated.id, status=RecordReviewStatus.approved
    )
    login_as(_api_curator_user)
    response = client.get(
        "/api/v1/scientific/export/ml/reactions.ndjson", params={"reaction_ref": mirror.turned.public_ref}
    )
    assert response.status_code == 200, response.text[:600]
    (reaction,) = [r for r in map(json.loads, response.text.splitlines()) if r.get("record_type") == "ml_reaction"]
    by_ref = {k["kinetics_ref"]: k for k in reaction["kinetics"]}
    assert set(by_ref) == {mirror.reverse.public_ref, stated.public_ref}
    for exported in by_ref.values():
        assert exported["direction"] == "reverse"
        assert exported["rate_orientation"] == _reverse_block(mirror)
    assert by_ref[stated.public_ref]["reversible"] is True
    assert by_ref[mirror.reverse.public_ref]["reversible"] is None


@pytest.mark.parametrize("stated", [False, None])
def test_the_exported_contribution_bundle_carries_reversible_and_reingests_it(db_session, stated):
    from app.schemas.workflows.contribution_bundle import ContributionBundle
    from app.services.contribution_bundle_export import export_kinetics_bundle

    reactant = make_species(db_session, smiles="A", inchi_key=next_inchi_key("RVR"))
    product = make_species(db_session, smiles="B", inchi_key=next_inchi_key("RVP"))
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant], products=[product]),
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )
    kinetics = make_kinetics(
        db_session, reaction_entry=entry, direction=KineticsDirection.forward, a=1.0e10, a_units=ArrheniusAUnits.per_s
    )
    kinetics.reversible = stated
    db_session.flush()

    bundle = export_kinetics_bundle(
        db_session, kinetics_ids=[kinetics.id], title="Reversible", summary="Round trip.", exporter_label="tester"
    )
    reingested = ContributionBundle.model_validate(bundle.model_dump(mode="json"))
    (upload,) = reingested.records.kinetics_uploads
    assert upload.reversible is stated
    assert "reversible" not in type(upload.reaction).model_fields

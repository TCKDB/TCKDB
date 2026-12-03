"""``kinetics.reversible`` on uploads, and ``rate_orientation`` on every read that carries a kinetics record."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from sqlalchemy import func, select

from app.db.models.common import ArrheniusAUnits, KineticsDirection, RecordReviewStatus, SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.db.models.reaction import ChemReaction, ReactionEntry
from tests.api.test_api_bundle_kinetics_evidence_parity import _KINETICS, _REACTION, _bundle, _standalone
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


def _stored(db_session) -> tuple[Kinetics, ChemReaction]:
    kinetics = db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc())).first()
    entry = db_session.get(ReactionEntry, kinetics.reaction_entry_id)
    return kinetics, db_session.get(ChemReaction, entry.reaction_id)


@_ROUTES
def test_a_stated_reversible_that_agrees_with_the_reaction_is_stored_on_the_record(client, db_session, send):
    response = send(client, {"reversible": False})
    assert response.status_code in (200, 201), response.text
    kinetics, reaction = _stored(db_session)
    assert kinetics.reversible is False
    assert reaction.reversible is False  # what the reaction block of the payload states


@_ROUTES
def test_a_stated_reversible_that_contradicts_the_reaction_is_refused(client, db_session, send):
    before = db_session.scalar(select(func.count()).select_from(Kinetics))
    response = send(client, {"reversible": True})
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "kinetics_reversible_contradicts_reaction"
    assert body["context"] == {"kinetics_reversible": True, "reaction_reversible": False}
    assert db_session.scalar(select(func.count()).select_from(Kinetics)) == before


def test_the_kinetics_upload_names_the_two_values_it_refuses(client):
    response = client.post(
        _KINETICS,
        json={
            "reaction": _REACTION,
            "scientific_origin": "computed",
            "model_kind": "modified_arrhenius",
            "a": 1.0e13,
            "a_units": "cm3_mol_s",
            "reversible": True,
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "kinetics_reversible_contradicts_reaction"
    assert response.json()["context"] == {"kinetics_reversible": True, "reaction_reversible": False}


@_ROUTES
def test_an_unstated_reversible_is_stored_as_null(client, db_session, send):
    response = send(client, {})
    assert response.status_code in (200, 201), response.text
    kinetics, reaction = _stored(db_session)
    assert kinetics.reversible is None  # the reaction's statement is not copied onto the record
    assert reaction.reversible is False


def _approved_species(db_session, smiles: str, tag: str):
    entry = make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key(tag)))
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    thermo.phase = "gas"
    thermo.reference_pressure_bar = 1.01325
    attach_thermo_nasa(db_session, thermo=thermo)
    set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=RecordReviewStatus.approved)
    return entry


def _rate(db_session, entry, direction, **kwargs):
    row = make_kinetics(db_session, reaction_entry=entry, direction=direction, **kwargs)
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=row.id, status=RecordReviewStatus.approved)
    return row


@pytest.fixture
def mirror(db_session):
    """One rate of ``C -> CO`` deposited twice: forward on ``C -> CO`` and reverse on ``CO -> C``."""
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


@pytest.mark.parametrize(
    ("direction", "stated"),
    [(None, "direction not recorded"), (KineticsDirection.net, "net rate of the entry")],
)
def test_a_rate_with_no_one_way_direction_is_never_a_line_and_is_always_labelled(
    client, db_session, mirror, login_as, _api_curator_user, direction, stated
):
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
    assert block["basis"] == ("not_recorded" if direction is None else "net_of_entry")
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
    assert gap["detail"] == f"{stated}: no line written"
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


def test_a_selection_candidate_states_the_sides_of_a_reverse_rate(client, mirror):
    response = client.post(
        f"/api/v1/scientific/reaction-entries/{mirror.turned.public_ref}/kinetics/select",
        json={
            "direction": "reverse",
            "target": {"kind": "whole_reaction"},
            "coefficient_basis": "elementary_coefficient",
            "temperature_min_k": 500.0,
            "temperature_max_k": 1500.0,
            "pressure": {"kind": "independent"},
        },
    )
    assert response.status_code == 200, response.text[:600]
    (candidate,) = [c for c in response.json()["candidates"] if c["kinetics_ref"] == mirror.reverse.public_ref]
    assert candidate["direction"] == "reverse"
    assert candidate["rate_orientation"] == _reverse_block(mirror)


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
        reaction=make_chem_reaction(db_session, reactants=[reactant], products=[product], reversible=False),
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
    assert upload.reaction.reversible is False

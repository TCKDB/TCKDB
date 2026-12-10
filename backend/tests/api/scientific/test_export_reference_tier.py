"""Exports leave reference-tier records out, count them, and include one only when it is named and the switch is on.

``_export_reference_world`` gives every subject one scientific and one reference-tier record of each kind. Every test
of a count lowers ``min_review_status`` to ``not_reviewed``: under the default floor a reference-tier record is never
visible (it can never be approved), so the count is 0 by construction and would pass whether or not it counts anything.
"""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest
import yaml
from sqlalchemy import select

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.thermo import Thermo
from app.services.data_license import NC_LICENSE, ORCA_NOTICE_KEY
from app.services.scientific_read.export import licenses_for_seed
from tests.api.scientific._export_reference_world import EXPORT, ExportWorld, build_world
from tests.services.scientific_read._factories import set_review

FORMATS = pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
LOW = {"min_review_status": "not_reviewed"}


@pytest.fixture
def curator(login_as, _api_curator_user):
    return login_as(_api_curator_user)


@pytest.fixture
def world(db_session, curator) -> ExportWorld:
    return build_world(db_session)


def ndjson(client, world: ExportWorld, seed: str = "r1", **params) -> list[dict]:
    refs = world.r1 if seed == "r1" else world.r2
    response = client.get(f"{EXPORT}/ndjson", params={"reaction_ref": refs.public_ref, **params})
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


_REF_KEYS = {"thermos": "thermo_ref", "transports": "transport_ref", "kinetics": "kinetics_ref"}


def written_refs(lines: list[dict]) -> set[str]:
    return {record[ref_key] for line in lines for key, ref_key in _REF_KEYS.items() for record in line.get(key, [])}


def post(client, fmt: str, body: dict, **params):
    return client.post(f"{EXPORT}/{fmt}", json=body, params=params or None)


def package(response) -> dict[str, str]:
    assert response.status_code == 200, response.text
    zf = zipfile.ZipFile(io.BytesIO(response.content))
    return {name: zf.read(name).decode() for name in zf.namelist()}


def manifest_of(response) -> dict:
    return json.loads(package(response)["manifest.json"])


def block(not_shown: int, include_reference: str) -> dict:
    return {"not_shown": not_shown, "counted": "records", "include_reference": include_reference}


# ---------------------------------------------------------------------------
# NDJSON
# ---------------------------------------------------------------------------


def test_ndjson_leaves_reference_records_out_and_counts_them_exactly(client, world):
    lines = ndjson(client, world, **LOW)
    header, summary = lines[0], lines[-1]

    assert written_refs(lines) == {world.refs[k] for k in ("thermo_a", "thermo_b", "transport_a", "transport_b", "kinetics")}
    assert written_refs(lines).isdisjoint(world.reference)
    # One reference thermo per species, one reference transport on a, one reference kinetics: four, counted once each.
    assert header["reference_tier"] == summary["reference_tier"] == block(4, "not_applicable")


def test_ndjson_default_floor_leaves_them_out_and_has_nothing_to_count(client, world):
    lines = ndjson(client, world)

    assert written_refs(lines).isdisjoint(world.reference)
    assert written_refs(lines)  # the scientific records are still there
    assert lines[0]["reference_tier"] == lines[-1]["reference_tier"] == block(0, "not_applicable")


def test_ndjson_reference_only_subjects_are_gaps(client, world):
    lines = ndjson(client, world, seed="r2", **LOW)
    summary = lines[-1]

    assert written_refs(lines) == set()
    gaps = {(g["kind"], g["ref"]): g["reason_code"] for g in summary["gaps"]}
    assert gaps == {
        ("thermo", world.c.public_ref): "only_reference_tier",
        ("thermo", world.d.public_ref): "only_reference_tier",
        ("kinetics", world.r2.public_ref): "only_reference_tier",
    }
    # thermo of c and d, transport of c, kinetics of r2
    assert lines[0]["reference_tier"] == summary["reference_tier"] == block(4, "not_applicable")


def test_ndjson_header_notices_match_streamed_records(client, db_session, curator):
    """A reference-tier record that cites a licence notice must not put the notice in a header that does not write it."""
    world = build_world(db_session, orca_on_reference=True)
    held = licenses_for_seed(db_session, species_entry_ids=[world.a.id], reaction_entry_ids=[])
    assert any(lic.notice_key == ORCA_NOTICE_KEY for lic in held.values()), "the world must cite the notice"

    lines = ndjson(client, world, **LOW)

    assert lines[0]["license_notices"] == {} == lines[-1]["license_notices"]
    assert ORCA_NOTICE_KEY not in json.dumps(lines)


# ---------------------------------------------------------------------------
# CHEMKIN and Cantera: the default
# ---------------------------------------------------------------------------


@FORMATS
@pytest.mark.parametrize("floor", [LOW, {}], ids=["not_reviewed", "default_floor"])
def test_mechanism_default_exports_scientific_records_only_and_counts_the_rest(client, world, fmt, floor):
    manifest = manifest_of(post(client, fmt, {"seed": world.r1_seed(), **floor}))

    expected = {world.refs[k] for k in ("thermo_a", "thermo_b", "transport_a", "transport_b", "kinetics")}
    assert set(manifest["licenses"]) == expected
    assert manifest["reference_records"] == []
    assert manifest["reference_tier"] == block(4 if floor else 0, "named_records")


@FORMATS
def test_the_switch_alone_admits_nothing(client, world, fmt):
    manifest = manifest_of(post(client, fmt, {"seed": world.r1_seed(), **LOW}, include_reference="true"))

    assert manifest["reference_records"] == []
    assert world.reference.isdisjoint(manifest["licenses"])
    assert manifest["reference_tier"] == block(4, "named_records")


@FORMATS
def test_a_species_with_only_reference_thermo_is_a_gap(client, world, fmt):
    body = {"seed": {"species_refs": [world.a.public_ref, world.c.public_ref]}, **LOW}
    manifest = manifest_of(post(client, fmt, body))

    thermo_gaps = [g for g in manifest["gaps"] if g["kind"] == "thermo" and g["ref"] == world.c.public_ref]
    assert [g["reason_code"] for g in thermo_gaps] == ["only_reference_tier"]
    assert world.refs["thermo_c_ref"] not in manifest["licenses"]


@FORMATS
def test_no_species_refusal_says_the_thermo_is_reference_tier_not_below_the_floor(client, world, fmt):
    response = post(client, fmt, {"seed": world.r2_seed(), **LOW})

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_no_species_entry"
    assert payload["context"]["species_with_only_reference_thermo"] == 2
    assert "min_review_status" not in payload["context"]
    assert "reference" in payload["detail"] and "lower" not in payload["detail"].lower()


# ---------------------------------------------------------------------------
# CHEMKIN and Cantera: naming a reference record
# ---------------------------------------------------------------------------


KINDS = pytest.mark.parametrize(
    ("kind", "key", "field"),
    [
        ("thermo", "thermo_a_ref", "thermo_refs"),
        ("transport", "transport_a_ref", "transport_refs"),
        ("kinetics", "kinetics_ref", "kinetics_refs"),
    ],
)


@FORMATS
@KINDS
def test_a_named_reference_record_is_refused_without_the_switch(client, world, fmt, kind, key, field):
    body = {"seed": world.r1_seed(), **LOW, field: [world.refs[key]]}

    response = post(client, fmt, body)

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_ref_reference_tier"
    assert payload["context"]["reference_refs"] == [{"record_kind": kind, "ref": world.refs[key]}]
    assert payload["context"]["include_with"] == "include_reference=true"
    assert payload["context"]["min_review_status"] == "not_reviewed"


@FORMATS
def test_a_named_reference_record_is_refused_under_the_default_floor_too(client, world, fmt):
    response = post(client, fmt, {"seed": world.r1_seed(), "thermo_refs": [world.refs["thermo_a_ref"]]})

    assert response.status_code == 422 and response.json()["code"] == "export_ref_reference_tier"


@FORMATS
def test_the_switch_is_not_a_body_field(client, world, fmt):
    body = {"seed": world.r1_seed(), **LOW, "thermo_refs": [world.refs["thermo_a_ref"]], "include_reference": True}

    response = post(client, fmt, body)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "parameter_renamed"
    assert "?include_reference=true" in json.dumps(response.json()["detail"])


def named_body(world: ExportWorld, **extra) -> dict:
    return {
        "seed": world.r1_seed(),
        **LOW,
        "thermo_refs": [world.refs["thermo_a_ref"]],
        "transport_refs": [world.refs["transport_a_ref"]],
        "kinetics_refs": [world.refs["kinetics_ref"]],
        **extra,
    }


@FORMATS
def test_a_named_reference_record_with_the_switch_is_listed_marked_and_licensed(client, db_session, curator, fmt):
    world = build_world(db_session, orca_on_reference=True)

    response = post(client, fmt, named_body(world), include_reference="true")
    files = package(response)
    manifest = json.loads(files["manifest.json"])

    named = {world.refs["thermo_a_ref"], world.refs["transport_a_ref"], world.refs["kinetics_ref"]}
    assert {r["ref"] for r in manifest["reference_records"]} == named
    by_ref = {r["ref"]: r for r in manifest["reference_records"]}
    thermo = by_ref[world.refs["thermo_a_ref"]]
    assert thermo == {
        "tier": "reference",
        "record_kind": "thermo",
        "ref": world.refs["thermo_a_ref"],
        "subject_ref": world.a.public_ref,
        "reported_as": "computed",
        "evidence_basis": thermo["evidence_basis"],
        "literature_ref": world.literature_ref,
        "literature_doi": None,  # the registry did not resolve the DOI, so it is withheld
    }
    assert thermo["evidence_basis"] != "calculations"
    assert by_ref[world.refs["kinetics_ref"]]["subject_ref"] == world.r1.public_ref
    assert by_ref[world.refs["kinetics_ref"]]["literature_ref"] == world.literature_ref
    assert manifest["reference_tier"] == block(1, "named_records")  # only b's reference thermo stays out

    expected = {world.refs[k] for k in ("thermo_b", "transport_b")} | named
    assert set(manifest["licenses"]) == expected
    assert manifest["licenses"][world.refs["thermo_a_ref"]] == NC_LICENSE
    assert ORCA_NOTICE_KEY in manifest["license_notices"]


def _comment_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.lstrip().startswith("!")]


def test_chemkin_marks_each_named_reference_record_on_a_comment_line(client, world):
    files = package(post(client, "chemkin", named_body(world), include_reference="true"))
    plain = package(post(client, "chemkin", {"seed": world.r1_seed(), **LOW}))
    marker = f"tier=reference literature={world.literature_ref}"

    therm = [line for line in files["therm.dat"].splitlines() if "tier=reference" in line]
    assert len(therm) == 1 and therm[0].startswith("!") and f"ref={world.a.species.public_ref}" in therm[0]
    assert marker in therm[0]
    chem = files["chem.inp"]
    assert f"! {world.refs['kinetics_ref']}" in chem
    assert any(marker in line for line in chem.splitlines() if line.startswith(f"! {world.refs['kinetics_ref']}"))
    species_lines = chem.split("SPECIES", 1)[1].split("END", 1)[0].splitlines()
    assert [("tier=reference" in line) for line in species_lines if "ref=" in line].count(True) == 1
    tran = [line for line in files["tran.dat"].splitlines() if "tier=reference" in line]
    assert len(tran) == 1 and f"ref={world.a.species.public_ref}" in tran[0]
    # One header line per file that holds a reference record, and the markers only ever sit on comments.
    for name in ("therm.dat", "chem.inp", "tran.dat"):
        text = files[name]
        assert any(line.startswith("!") and "reference-tier" in line for line in text.splitlines()), name
        assert all("tier=" not in line.split("!")[0] for line in text.splitlines()), name
    # The cards of the unmarked export are byte for byte the cards of the marked one.
    assert [ln for ln in files["therm.dat"].splitlines() if not ln.startswith("!")] == [
        ln for ln in plain["therm.dat"].splitlines() if not ln.startswith("!")
    ]
    assert "tier=reference" not in "".join(plain.values())


def test_cantera_marks_each_named_reference_record_in_its_note(client, world):
    files = package(post(client, "cantera", named_body(world), include_reference="true"))
    document = yaml.safe_load(files["mechanism.yaml"])
    marker = f"tier=reference literature={world.literature_ref}"

    def species_of(entry):
        return next(s for s in document["species"] if f"ref={entry.species.public_ref}" in s["note"])

    a, b = species_of(world.a), species_of(world.b)
    assert marker in a["note"] and "tier=reference" not in b["note"]
    (reaction,) = document["reactions"]
    assert marker in reaction["note"] and f"kinetics={world.refs['kinetics_ref']}" in reaction["note"]
    assert marker in a["transport"]["note"] and "tier=reference" not in b["transport"]["note"]

    plain = yaml.safe_load(package(post(client, "cantera", {"seed": world.r1_seed(), **LOW}))["mechanism.yaml"])
    assert "tier=reference" not in json.dumps(plain)


@FORMATS
def test_the_switch_does_not_bypass_the_review_floor(client, world, fmt):
    body = named_body(world, min_review_status="approved")

    response = post(client, fmt, body, include_reference="true")

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_ref_unmatched"
    assert payload["context"]["min_review_status"] == "approved"
    assert "min_review_status" in payload["detail"]
    assert re.search(r"reference", payload["detail"])


@FORMATS
def test_a_named_reference_record_outside_the_seed_does_not_blame_the_floor(client, world, fmt):
    body = {"seed": world.r1_seed(), **LOW, "thermo_refs": [world.refs["thermo_c_ref"]]}

    response = post(client, fmt, body, include_reference="true")

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_ref_unmatched"
    assert "min_review_status" not in payload["context"]
    assert "min_review_status" not in payload["detail"]


@FORMATS
def test_no_species_refusal_counts_reference_only_species_under_the_default_floor(client, world, fmt):
    response = post(client, fmt, {"seed": world.r2_seed()})

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_no_species_entry"
    assert payload["context"]["species_with_only_reference_thermo"] == 2
    assert "include_reference=true" in payload["detail"]


def test_chemkin_header_counts_a_marked_species_line_when_only_a_thermo_is_named(client, world):
    body = {"seed": world.r1_seed(), **LOW, "thermo_refs": [world.refs["thermo_a_ref"]]}

    chem = package(post(client, "chemkin", body, include_reference="true"))["chem.inp"]

    assert sum("tier=reference" in line for line in chem.splitlines() if "ref=" in line) == 1
    assert "! This file holds 1 reference-tier record " in chem


@FORMATS
@pytest.mark.parametrize("status", [RecordReviewStatus.rejected, RecordReviewStatus.deprecated])
def test_no_species_refusal_does_not_count_a_rejected_or_deprecated_reference_record(
    client, db_session, world, fmt, status
):
    thermo_id = next(r.id for r in _thermos(db_session, world.refs["thermo_c_ref"]))
    set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo_id, status=status)

    response = post(client, fmt, {"seed": world.r2_seed()})

    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_no_species_entry"
    assert payload["context"]["species_with_only_reference_thermo"] == 1


def _thermos(session, public_ref):
    return session.scalars(select(Thermo).where(Thermo.public_ref == public_ref)).all()

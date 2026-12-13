"""API tests for GET/POST /api/v1/scientific/species-calculations/search."""

from __future__ import annotations

from app.db.models.common import CalculationType
from tests.services.scientific_read._factories import (
    attach_sp_result,
    make_calculation,
    make_lot,
    make_species,
    make_species_entry,
    next_inchi_key,
)


def _seed(db_session, *, smiles: str = "CC"):
    species = make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("ASC"))
    entry = make_species_entry(db_session, species)
    return species, entry


def test_get_returns_200_with_envelope(client, db_session):
    species, entry = _seed(db_session, smiles="[CH2]C")
    calc = make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )

    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=C[CH2]"
    )

    assert resp.status_code == 200
    body = resp.json()
    assert "request" in body and "review_summary" in body and "records" in body
    assert "pagination" in body
    assert len(body["records"]) == 1
    rec = body["records"][0]
    # Identify records by public ref in default responses.
    assert rec["species"]["species_ref"] == species.public_ref
    assert rec["species"]["species_entry_ref"] == entry.public_ref
    assert rec["calculation"]["calculation_ref"] == calc.public_ref


def test_post_accepts_json_body(client, db_session):
    _, entry = _seed(db_session, smiles="OCO")
    make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )

    resp = client.post(
        "/api/v1/scientific/species-calculations/search",
        json={"smiles": "OCO", "calculation_type": "sp"},
    )
    assert resp.status_code == 200
    assert len(resp.json()["records"]) == 1


def test_post_rejects_query_string_filters(client, db_session):
    _, entry = _seed(db_session, smiles="QQ")
    make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )

    resp = client.post(
        "/api/v1/scientific/species-calculations/search?smiles=QQ",
        json={"smiles": "QQ"},
    )
    assert resp.status_code == 422
    assert "post_search_fields_must_be_in_body" in resp.text


def test_lowest_energy_with_sp_returns_lowest_first(client, db_session):
    # ranking=lowest_energy requires exact species_entry_ref AND
    # level_of_theory_ref so the compared energies are physically comparable
    # (same species entry, same level of theory).
    _, entry = _seed(db_session, smiles="LE")
    lot = make_lot(db_session)
    high = make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id
    )
    attach_sp_result(db_session, calculation=high, electronic_energy_hartree=-100.0)
    low = make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id
    )
    attach_sp_result(db_session, calculation=low, electronic_energy_hartree=-200.0)

    resp = client.get(
        "/api/v1/scientific/species-calculations/search"
        f"?species_entry_ref={entry.public_ref}"
        f"&level_of_theory_ref={lot.public_ref}"
        "&calculation_type=sp&ranking=lowest_energy"
    )
    assert resp.status_code == 200
    body = resp.json()
    # Every candidate is listed, the lowest energy first; the response says the request chose that order.
    assert len(body["records"]) == 2
    assert body["records"][0]["calculation"]["calculation_ref"] == low.public_ref
    assert body["pagination"]["total"] == 2
    assert body["request"]["sort"]["requested_by"] == "ranking=lowest_energy"


def test_lowest_energy_all_null_candidates_returns_coded_error(client, db_session):
    _, entry = _seed(db_session, smiles="NOENERGY")
    lot = make_lot(db_session)
    make_calculation(
        db_session,
        type=CalculationType.sp,
        species_entry_id=entry.id,
        lot_id=lot.id,
    )

    resp = client.get(
        "/api/v1/scientific/species-calculations/search"
        f"?species_entry_ref={entry.public_ref}"
        f"&level_of_theory_ref={lot.public_ref}"
        "&calculation_type=sp&ranking=lowest_energy"
    )

    assert resp.status_code == 422
    assert resp.json() == {
        "code": "lowest_energy_unavailable",
        "detail": (
            "lowest_energy_unavailable: No lowest energy is available because "
            "none of the matching calculations has a recorded "
            "electronic_energy_hartree value."
        ),
        "context": {
            "candidate_count": 1,
            "calculation_type": "sp",
            "energy_field": "electronic_energy_hartree",
            "species_entry_ref": entry.public_ref,
            "level_of_theory_ref": lot.public_ref,
        },
    }


def test_lowest_energy_with_freq_returns_422(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search"
        "?smiles=X&calculation_type=freq&ranking=lowest_energy"
    )
    assert resp.status_code == 422
    assert "unsupported_ranking_for_calculation_type" in resp.text


def test_404_on_unknown_species_entry_id(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?species_entry_id=999999"
    )
    assert resp.status_code == 404


def test_empty_records_on_unknown_smiles(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=DOES_NOT_EXIST"
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["records"] == []
    assert body["pagination"]["total"] == 0


def test_unknown_include_token_returns_422(client, db_session):
    _, entry = _seed(db_session, smiles="II")
    make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=II&include=banana"
    )
    assert resp.status_code == 422


def test_known_but_illegal_include_token_returns_422(client, db_session):
    """include=kinetics is legal at /scientific/reactions/search but not here."""
    _, entry = _seed(db_session, smiles="IK")
    make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=IK&include=kinetics"
    )
    assert resp.status_code == 422


def test_client_supplied_sort_returns_422(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=X&sort=anything"
    )
    assert resp.status_code == 422
    assert "client_sort_not_supported" in resp.text


def test_invalid_calculation_type_returns_422(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=X&calculation_type=banana"
    )
    assert resp.status_code == 422


def test_openapi_exposes_endpoint_with_get_and_post(client):
    resp = client.get("/openapi.json")
    paths = resp.json()["paths"]
    assert "/api/v1/scientific/species-calculations/search" in paths
    methods = paths["/api/v1/scientific/species-calculations/search"]
    assert "get" in methods
    assert "post" in methods
    for op in methods.values():
        assert "scientific" in op.get("tags", [])


def test_method_basis_filter_via_calculation_lot(client, db_session):
    _, entry = _seed(db_session, smiles="MB")
    lot = make_lot(db_session, method="wb97xd", basis="def2tzvp")
    in_lot = make_calculation(
        db_session,
        type=CalculationType.sp,
        species_entry_id=entry.id,
        lot_id=lot.id,
    )
    make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )

    resp = client.get(
        "/api/v1/scientific/species-calculations/search"
        "?smiles=MB&method=wb97xd&basis=def2tzvp"
    )
    body = resp.json()
    assert {
        r["calculation"]["calculation_ref"] for r in body["records"]
    } == {in_lot.public_ref}


# ---------------------------------------------------------------------------
# Auth-gated submission_ref (provenance block)
# ---------------------------------------------------------------------------
#
# ``record.provenance.submission_ref`` carries the same "which upload
# produced this" fact as the calculation-detail and geometry-detail
# endpoints, gated the same way: omitted entirely for an anonymous
# caller rather than served as ``null``. See
# ``app.services.scientific_read.auth_visibility``. (The service does
# not populate this field's *value* yet on this endpoint -- it is
# always ``None`` for an authenticated caller too, today -- but the
# key-visibility gate applies regardless, so a future fix that starts
# populating it inherits the gate rather than needing a second PR.)


def test_get_submission_ref_omitted_for_anonymous_caller(client, db_session):
    species, entry = _seed(db_session, smiles="[CH2]CO")
    make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)

    resp = client.get(
        "/api/v1/scientific/species-calculations/search?smiles=[CH2]CO"
    )
    assert resp.status_code == 200
    rec = resp.json()["records"][0]
    assert "submission_ref" not in rec["provenance"]


def test_post_submission_ref_omitted_for_anonymous_caller(client, db_session):
    species, entry = _seed(db_session, smiles="[CH2]CN")
    make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)

    resp = client.post(
        "/api/v1/scientific/species-calculations/search",
        json={"smiles": "[CH2]CN"},
    )
    assert resp.status_code == 200
    rec = resp.json()["records"][0]
    assert "submission_ref" not in rec["provenance"]


def test_get_by_a_reordered_formula_finds_the_calculations_and_states_what_was_searched(client, db_session):
    _, entry = _seed(db_session, smiles="[OH]")
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)

    resp = client.get("/api/v1/scientific/species-calculations/search?formula=OH")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert calc.public_ref in {r["calculation"]["calculation_ref"] for r in body["records"]}
    assert body["request"]["filter"]["formula"] == "OH"
    assert body["request"]["filter"]["formula_searched"] == "HO"


def test_get_by_a_formula_that_does_not_parse_is_a_coded_422(client, db_session):
    resp = client.get("/api/v1/scientific/species-calculations/search?formula=C(H")

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_formula"


def test_a_formula_that_does_not_parse_is_refused_even_with_a_species_ref(client, db_session):
    species, _ = _seed(db_session, smiles="CC")

    resp = client.get(
        f"/api/v1/scientific/species-calculations/search?species_ref={species.public_ref}&formula=C(H"
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_formula"


def test_a_formula_that_does_not_parse_is_refused_before_a_missing_handle_is_looked_up(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species-calculations/search?species_entry_id=999999&formula=C(H"
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "invalid_formula"

"""API tests for GET /api/v1/scientific/species/browse."""

from __future__ import annotations

import pytest

from app.api.config import settings
from app.db.models.common import StationaryPointKind
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    next_inchi_key,
    unique_smiles,
)

BROWSE = "/api/v1/scientific/species/browse"


@pytest.fixture
def client(client):
    """A client whose browse reads also list entries with no data: these tests are about filters, shape and paging."""
    get = client.get

    def get_with_bare_entries(url, **kwargs):
        if url.startswith(BROWSE) and "include_without_data" not in url:
            url += ("&" if "?" in url else "?") + "include_without_data=true"
        return get(url, **kwargs)

    client.get = get_with_bare_entries
    return client


def test_get_with_no_query_params_returns_200_not_422(client, db_session):
    """The defect this endpoint exists to fix: no identifier is required.

    ``/species/search`` with an empty query string 422s
    (``missing_identifier``); this sibling route must not.
    """
    species = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBR")
    )
    make_species_entry(db_session, species)

    resp = client.get("/api/v1/scientific/species/browse")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "request" in body and "review_summary" in body and "records" in body
    assert "pagination" in body
    matching = [r for r in body["records"] if r["species_ref"] == species.public_ref]
    assert len(matching) == 1


def test_get_refuses_identifier_query_params_it_does_not_declare(client, db_session):
    """``smiles=`` is not a declared parameter here, so it is refused rather than dropped."""
    species = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRIGN")
    )
    make_species_entry(db_session, species)

    resp = client.get(
        "/api/v1/scientific/species/browse?smiles=THIS_SMILES_MATCHES_NOTHING"
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "unknown_query_parameter"
    assert "smiles" in resp.json()["detail"]


def test_species_ref_and_entry_ref_on_the_wire_are_bound_to_their_own_row(
    client, db_session
):
    """Regression: hard-coding every ``species_entry_ref`` (or
    ``species_ref``) in the record builder to one constant must not pass
    this endpoint's whole suite. Two distinguishable species on the wire,
    each checked against its own public ref, is what catches that.

    ``species_id`` / ``species_entry_id`` are stripped from this response
    by default (see ``test_record_envelope_matches_search_shape``), so
    records are matched by ``species_ref`` -- the only handle a browse
    caller actually has.
    """
    species_a = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRBINDA")
    )
    entry_a = make_species_entry(db_session, species_a)
    species_b = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRBINDB")
    )
    entry_b = make_species_entry(db_session, species_b)

    resp = client.get("/api/v1/scientific/species/browse")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    record_a = next(
        r for r in body["records"] if r["species_ref"] == species_a.public_ref
    )
    record_b = next(
        r for r in body["records"] if r["species_ref"] == species_b.public_ref
    )
    assert record_a["species_ref"] != record_b["species_ref"]

    # Each species has exactly one entry here, so the sole entry under
    # each record is unambiguously that species' own entry.
    assert len(record_a["entries"]) == 1
    assert len(record_b["entries"]) == 1
    entry_record_a = record_a["entries"][0]
    entry_record_b = record_b["entries"][0]
    assert entry_record_a["species_entry_ref"] == entry_a.public_ref
    assert entry_record_b["species_entry_ref"] == entry_b.public_ref
    assert (
        entry_record_a["species_entry_ref"] != entry_record_b["species_entry_ref"]
    )


def test_get_parses_offset_limit(client, db_session):
    a = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRCO1")
    )
    make_species_entry(db_session, a)
    b = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRCO2")
    )
    make_species_entry(db_session, b)

    resp = client.get(
        "/api/v1/scientific/species/browse?offset=0&limit=1"
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["pagination"]["limit"] == 1
    assert len(body["records"]) <= 1


def test_get_rejects_client_supplied_sort(client, db_session):
    resp = client.get("/api/v1/scientific/species/browse?sort=anything")
    assert resp.status_code == 422
    assert "client_sort_not_supported" in resp.text


def test_get_rejects_unknown_include_token(client, db_session):
    resp = client.get("/api/v1/scientific/species/browse?include=banana")
    assert resp.status_code == 422
    assert "unknown_include_token" in resp.text


def test_get_rejects_section_id_tokens(client, db_session):
    """``thermo`` is legal on ``/species/search`` and refused here.

    Its payload is a bare integer-id array; on an identifier-free,
    unauthenticated, whole-corpus listing that is a primary-key-harvest
    route, so browse never accepts the token at all rather than serving
    it and stripping the ids after the fact.
    """
    for token in ("thermo", "statmech", "transport", "conformers"):
        resp = client.get(f"/api/v1/scientific/species/browse?include={token}")
        assert resp.status_code == 422, (token, resp.text)
        assert resp.json()["code"] == "unknown_include_token"


def test_get_limit_above_the_framework_bound_is_rejected_by_the_framework(
    client, db_session
):
    resp = client.get("/api/v1/scientific/species/browse?limit=999")
    assert resp.status_code == 422
    assert resp.json()["code"] == "request_validation_error"


def test_get_limit_above_the_service_cap_is_rejected_by_the_service(
    client, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "public_max_limit", 10)
    resp = client.get("/api/v1/scientific/species/browse?limit=50")
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "limit_too_large"


def test_get_offset_beyond_the_shipped_deep_paging_cap_is_rejected(client, db_session):
    base = "/api/v1/scientific/species/browse?offset="

    allowed = client.get(f"{base}{settings.public_max_offset}")
    assert allowed.status_code == 200, allowed.text

    resp = client.get(f"{base}{settings.public_max_offset + 1}")
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "offset_too_large"


def test_get_by_formula_narrows_and_serves_that_formula_on_the_wire(client, db_session):
    methyl = make_species(
        db_session,
        smiles="[CH3]",
        multiplicity=2,
        inchi_key=next_inchi_key("APIBRFORMCH3"),
    )
    make_species_entry(db_session, methyl)

    resp = client.get("/api/v1/scientific/species/browse?formula=CH3")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    matching = [r for r in body["records"] if r["species_ref"] == methyl.public_ref]
    assert len(matching) == 1, resp.text
    assert all(r["formula"] == "CH3" for r in body["records"])


def test_get_by_formula_in_another_element_order_finds_the_species_and_states_what_was_searched(
    client, db_session
):
    hydrazine = make_species(db_session, smiles="NN", inchi_key=next_inchi_key("APIBRN2H4"))
    make_species_entry(db_session, hydrazine)

    resp = client.get(f"{BROWSE}?formula=N2H4&species_entry_kind=minimum")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [r["species_ref"] for r in body["records"] if r["species_ref"] == hydrazine.public_ref]
    assert all(r["formula"] == "H4N2" for r in body["records"])
    assert body["request"]["filter"]["formula"] == "N2H4"
    assert body["request"]["filter"]["formula_searched"] == "H4N2"


def test_get_by_a_condensed_formula_finds_the_species(client, db_session):
    methanol = make_species(db_session, smiles="CO", inchi_key=next_inchi_key("APIBRCH3OH"))
    make_species_entry(db_session, methanol)

    resp = client.get(f"{BROWSE}?formula=CH3OH&species_entry_kind=minimum")

    assert resp.status_code == 200, resp.text
    assert methanol.public_ref in {r["species_ref"] for r in resp.json()["records"]}
    assert resp.json()["request"]["filter"]["formula_searched"] == "CH4O"


def test_get_by_formula_separates_cobalt_from_carbon_monoxide(client, db_session):
    cobalt = make_species(db_session, smiles="[Co]", multiplicity=4, inchi_key=next_inchi_key("APIBRCO1"))
    make_species_entry(db_session, cobalt)
    monoxide = make_species(db_session, smiles="[C-]#[O+]", inchi_key=next_inchi_key("APIBRCO2"))
    make_species_entry(db_session, monoxide)

    cobalt_refs = {r["species_ref"] for r in client.get(f"{BROWSE}?formula=Co").json()["records"]}
    monoxide_refs = {r["species_ref"] for r in client.get(f"{BROWSE}?formula=CO").json()["records"]}

    assert cobalt.public_ref in cobalt_refs and monoxide.public_ref not in cobalt_refs
    assert monoxide.public_ref in monoxide_refs and cobalt.public_ref not in monoxide_refs


def test_get_by_formula_finds_a_van_der_waals_complex_written_in_another_order(client, db_session):
    complex_ = make_species(db_session, smiles="C.O", inchi_key=next_inchi_key("APIBRVDW"))
    make_species_entry(db_session, complex_, kind=StationaryPointKind.vdw_complex)

    resp = client.get(f"{BROWSE}?formula=H6CO&species_entry_kind=vdw_complex")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert complex_.public_ref in {r["species_ref"] for r in body["records"]}
    assert body["request"]["filter"]["formula_searched"] == "CH6O"


def test_get_by_a_formula_that_does_not_parse_is_a_coded_422_that_does_not_echo_it(client, db_session):
    resp = client.get(f"{BROWSE}?formula=ch4SENTINEL")

    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "invalid_formula"
    assert body["context"]["reason"] == "lowercase_symbol"
    assert "SENTINEL" not in resp.text


def test_get_by_elements_narrows_and_elem_mode_all_is_the_default(client, db_session):
    acetonitrile = make_species(
        db_session, smiles="CC#N", inchi_key=next_inchi_key("APIBRELACN")
    )
    make_species_entry(db_session, acetonitrile)
    ethane = make_species(db_session, smiles="CC", inchi_key=next_inchi_key("APIBRELETH"))
    make_species_entry(db_session, ethane)

    resp = client.get("/api/v1/scientific/species/browse?elements=C,N")

    assert resp.status_code == 200, resp.text
    refs = {r["species_ref"] for r in resp.json()["records"]}
    assert acetonitrile.public_ref in refs
    assert ethane.public_ref not in refs


def test_get_by_elements_any_mode_widens_the_match(client, db_session):
    ethane = make_species(
        db_session, smiles="CC", inchi_key=next_inchi_key("APIBRELANYETH")
    )
    make_species_entry(db_session, ethane)

    resp = client.get("/api/v1/scientific/species/browse?elements=C,N&elem_mode=any")

    assert resp.status_code == 200, resp.text
    refs = {r["species_ref"] for r in resp.json()["records"]}
    assert ethane.public_ref in refs


def test_get_by_max_heavy_atoms_boundary(client, db_session):
    benzene = make_species(
        db_session, smiles="c1ccccc1", inchi_key=next_inchi_key("APIBRHA6")
    )
    make_species_entry(db_session, benzene)
    toluene = make_species(
        db_session, smiles="Cc1ccccc1", inchi_key=next_inchi_key("APIBRHA7")
    )
    make_species_entry(db_session, toluene)

    resp = client.get("/api/v1/scientific/species/browse?max_heavy_atoms=6")

    assert resp.status_code == 200, resp.text
    refs = {r["species_ref"] for r in resp.json()["records"]}
    assert benzene.public_ref in refs
    assert toluene.public_ref not in refs


def test_get_unknown_element_symbol_is_422_not_an_empty_page(client, db_session):
    resp = client.get("/api/v1/scientific/species/browse?elements=Xx")

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "unknown_element_symbol"


def test_get_dummy_atom_wildcard_is_422_not_an_empty_page(client, db_session):
    """``*`` is RDKit's dummy-atom wildcard: ``GetAtomicNumber("*")``
    returns 0 rather than raising, so a naive check would accept it and
    silently match nothing (no formula ever contains ``*``).
    """
    resp = client.get("/api/v1/scientific/species/browse?elements=*")

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "unknown_element_symbol"


def test_get_too_many_element_symbols_is_422(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species/browse"
        "?elements=C,H,N,O,S,Cl,Br,F,P,I,Na"
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "too_many_element_symbols"


def test_profile_curated_drops_species_with_no_approved_entries(client, db_session):
    """``profile=curated``
    narrows visibility to ``approved`` with **no request field set at
    all** -- a field-keyed classification
    could not see this, and would reproduce the bug verbatim:
    ``?profile=curated`` reported the full unfiltered species count as
    ``pagination.total`` while every record on the page carried
    ``entries: []``. Three species, every entry ``not_reviewed`` --
    mirrors a realistic archive shape (59
    species, zero approved).
    """
    refs = set()
    for i in range(3):
        species = make_species(
            db_session,
            smiles=unique_smiles(),
            inchi_key=next_inchi_key(f"APIBRPROFCUR{i}"),
        )
        make_species_entry(db_session, species)  # not_reviewed; never approved
        refs.add(species.public_ref)

    curated = client.get(
        "/api/v1/scientific/species/browse?profile=curated"
    ).json()
    by_status = client.get(
        "/api/v1/scientific/species/browse?min_review_status=approved"
    ).json()

    curated_refs = {r["species_ref"] for r in curated["records"]}
    by_status_refs = {r["species_ref"] for r in by_status["records"]}

    # None of the three not_reviewed-only species survive either path --
    # identical effective visibility must give identical (empty, for
    # this fixture) answers, not "list all 3" under one spelling and
    # "list none" under the other.
    assert refs.isdisjoint(curated_refs)
    assert refs.isdisjoint(by_status_refs)
    assert curated["pagination"]["total"] == by_status["pagination"]["total"]

def test_get_pagination_total_reflects_full_corpus_not_the_page(client, db_session):
    ids = set()
    for _ in range(4):
        s = make_species(
            db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRTOT")
        )
        make_species_entry(db_session, s)
        ids.add(s.id)

    resp = client.get("/api/v1/scientific/species/browse?limit=2")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["records"]) == 2
    assert body["pagination"]["returned"] == 2
    assert body["pagination"]["total"] >= 4
    assert body["pagination"]["total"] != body["pagination"]["returned"]


def test_record_envelope_matches_search_shape(client, db_session):
    """Same four top-level keys as ``/species/search``, so a client can
    reuse one parser across both surfaces.

    ``species_id`` / ``species_entry_id`` are absent, not merely
    unasserted: the internal-ID policy
    (``app/services/scientific_read/internal_ids.py``) strips every
    ``*_id`` key from a public response by default, and this route runs
    through the exact same boundary helper
    (``apply_internal_ids_visibility``) as ``/species/search``.
    """
    species = make_species(
        db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APIBRSHAPE")
    )
    make_species_entry(db_session, species)

    resp = client.get("/api/v1/scientific/species/browse")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) >= {"request", "review_summary", "records", "pagination"}
    record = next(r for r in body["records"] if r["species_ref"] == species.public_ref)
    assert set(record.keys()) == {
        "species_ref",
        "canonical_smiles",
        "inchi_key",
        "formula",
        "charge",
        "multiplicity",
        "stereo_kind",
        "entries",
    }
    # Exact, not absence-only: an absence-only check ("species_entry_id
    # not in entry_record") cannot see a field added anywhere else in the
    # dict -- only an exact key-set match does. This mirrors the
    # service-level assertion in
    # test_browse_species.py::test_record_shape_is_metadata_only, which
    # is what actually caught the M5 mutation when this API-level version
    # did not.
    entry_record = record["entries"][0]
    assert set(entry_record.keys()) == {
        "species_entry_ref",
        "species_entry_kind",
        "electronic_state_kind",
        "stereo_label",
        "stereo_descriptor",
        "stereo_resolution",
        "stereo_smiles",
        "stereo_not_represented",
        "stereo_elements",
        "electronic_state_label",
        "term_symbol",
        "isotope_key",
        "species_entry_label",
        "review",
        "availability",
    }
    assert set(entry_record["availability"].keys()) == {
        "has_thermo",
        "has_statmech",
        "has_transport",
        "has_conformers",
        "calculation_count",
        "thermo_count",
        "statmech_count",
        "energy_levels",
        "energy_levels_more",
    }
    assert set(entry_record["review"].keys()) == {
        "status",
        "reviewed_at",
        "reviewer_kind",
        # The curator's stated reason, public alongside the status it
        # explains (`RecordReviewBadge`). An exact key-set match is the
        # point of this test, so a new field belongs here rather than
        # being excluded to keep the assertion passing.
        "note",
        "evidence_gaps",
        "rests_on",
    }
    # thermo/statmech/transport/conformers summaries are permanently
    # illegal on browse (species.py::_BROWSE_LEGAL_INCLUDE_TOKENS), so
    # they are structurally absent -- already implied by the exact
    # key-set match above, and asserted again here by name for a reader
    # who does not want to diff two sets to see it.
    for gated in (
        "thermo_summary",
        "statmech_summary",
        "transport_summary",
        "conformers_summary",
    ):
        assert gated not in entry_record


# ---------------------------------------------------------------------------
# Structure filter (query_smiles / query_smarts / mode / similarity_threshold)
# ---------------------------------------------------------------------------


def _real_inchi_key(smiles: str) -> str:
    from rdkit import Chem
    from rdkit.Chem import inchi as _inchi

    mol = Chem.MolFromSmiles(smiles)
    assert mol is not None, f"RDKit could not parse fixture SMILES {smiles!r}"
    return _inchi.MolToInchiKey(mol)


def _make_real_species(db_session, smiles: str):
    species = make_species(db_session, smiles=smiles, inchi_key=_real_inchi_key(smiles))
    entry = make_species_entry(db_session, species)
    return species, entry


def test_get_structure_filter_reaches_each_mode(client, db_session):
    """Each of the three modes narrows the browse listing the way its own
    standalone /structure-search endpoint would -- one assertion per
    mode, since a dispatch bug (e.g. similarity silently running as
    substructure) would only show up on the mode it mis-routed."""
    ethanol, ethanol_entry = _make_real_species(db_session, "CCO")
    methane, _ = _make_real_species(db_session, "C")

    substructure_resp = client.get(
        "/api/v1/scientific/species/browse?query_smiles=CCO&mode=substructure"
    )
    assert substructure_resp.status_code == 200, substructure_resp.text
    refs = [r["species_ref"] for r in substructure_resp.json()["records"]]
    assert ethanol.public_ref in refs
    assert methane.public_ref not in refs

    exact_resp = client.get(
        "/api/v1/scientific/species/browse?query_smiles=CCO&mode=exact"
    )
    assert exact_resp.status_code == 200, exact_resp.text
    refs = [r["species_ref"] for r in exact_resp.json()["records"]]
    assert ethanol.public_ref in refs
    assert methane.public_ref not in refs

    similarity_resp = client.get(
        "/api/v1/scientific/species/browse"
        "?query_smiles=CCO&mode=similarity&similarity_threshold=0.95"
    )
    assert similarity_resp.status_code == 200, similarity_resp.text
    refs = [r["species_ref"] for r in similarity_resp.json()["records"]]
    assert ethanol.public_ref in refs
    assert methane.public_ref not in refs


def test_get_structure_filter_composes_with_charge(client, db_session):
    both = make_species(
        db_session, smiles="CCO", inchi_key=_real_inchi_key("CCO"), charge=1
    )
    make_species_entry(db_session, both)
    structure_only = make_species(
        db_session, smiles="CCCO", inchi_key=_real_inchi_key("CCCO"), charge=0
    )
    make_species_entry(db_session, structure_only)
    charge_only = make_species(
        db_session, smiles="CCN", inchi_key=_real_inchi_key("CCN"), charge=1
    )
    make_species_entry(db_session, charge_only)

    resp = client.get(
        "/api/v1/scientific/species/browse"
        "?charge=1&query_smiles=CCO&mode=substructure"
    )

    assert resp.status_code == 200, resp.text
    refs = [r["species_ref"] for r in resp.json()["records"]]
    assert both.public_ref in refs
    assert structure_only.public_ref not in refs
    assert charge_only.public_ref not in refs


def test_get_unparseable_structure_query_reports_invalid_not_empty(client, db_session):
    """An unparseable SMARTS must 422 as invalid_structure_query -- never
    silently resolve to a zero-record listing, which would read as "the
    archive holds none of this" rather than "the query itself is bad"."""
    resp = client.get(
        "/api/v1/scientific/species/browse"
        "?query_smarts=not+a+smarts(((&mode=substructure"
    )
    assert resp.status_code == 422, resp.text
    assert "invalid_structure_query" in resp.text


def test_get_both_structure_query_fields_returns_422(client, db_session):
    resp = client.get(
        "/api/v1/scientific/species/browse?query_smiles=CCO&query_smarts=%5B%236%5DO"
    )
    assert resp.status_code == 422, resp.text
    assert "multiple_structure_queries" in resp.text


def test_get_structure_filter_absent_by_default(client, db_session):
    species, _ = _make_real_species(db_session, "CCO")

    resp = client.get("/api/v1/scientific/species/browse")

    assert resp.status_code == 200, resp.text
    refs = [r["species_ref"] for r in resp.json()["records"]]
    assert species.public_ref in refs
    assert "query_smiles" not in resp.json()["request"]["filter"]
    assert "query_smarts" not in resp.json()["request"]["filter"]


def test_an_entry_row_carries_its_record_counts_and_energy_levels(client, db_session):
    """The wire shape: each entry's availability counts its thermo and statmech and lists the levels they stand at."""
    from app.db.models.common import CalculationType, StatmechCalculationRole, ThermoCalculationRole
    from app.db.models.common import SubmissionRecordType as R
    from tests.services.scientific_read._factories import (
        attach_statmech_source_calculation,
        attach_thermo_source_calculation,
        make_calculation,
        make_lot,
        make_statmech,
        make_thermo_scalar,
        stamp_not_reviewed,
    )

    species = make_species(db_session, smiles=unique_smiles(), inchi_key=next_inchi_key("APICNT"))
    entry = make_species_entry(db_session, species)
    lot = make_lot(db_session, method="wire-method", basis="wire-basis")
    thermo = make_thermo_scalar(db_session, species_entry=entry, backed=False)
    sp = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id)
    attach_thermo_source_calculation(db_session, thermo=thermo, calculation=sp, role=ThermoCalculationRole.sp)
    statmech = make_statmech(db_session, species_entry=entry, backed=False)
    opt = make_calculation(db_session, type=CalculationType.opt, species_entry_id=entry.id, lot_id=lot.id)
    attach_statmech_source_calculation(db_session, statmech=statmech, calculation=opt, role=StatmechCalculationRole.opt)
    sm_sp = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id)
    attach_statmech_source_calculation(db_session, statmech=statmech, calculation=sm_sp, role=StatmechCalculationRole.sp)
    # The listing counts only records with calculations behind them; backing adds nothing where the links are already there.
    stamp_not_reviewed(db_session, R.thermo, thermo.id)
    stamp_not_reviewed(db_session, R.statmech, statmech.id)

    resp = client.get(BROWSE, params={"limit": 200})

    assert resp.status_code == 200, resp.text
    (record,) = [r for r in resp.json()["records"] if r["species_ref"] == species.public_ref]
    availability = record["entries"][0]["availability"]
    assert (availability["thermo_count"], availability["statmech_count"]) == (1, 1)
    assert availability["energy_levels_more"] == 0
    (level,) = availability["energy_levels"]
    assert (level["method"], level["basis"], level["level_of_theory_ref"]) == ("wire-method", "wire-basis", lot.public_ref)

"""Tests for the chemistry-first lookup API.

Tests validate the consistent response envelope (query, match, results)
and the machine-readable detail_codes across all lookup endpoints.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures("backed_deposits")


def _h2_conformer_payload() -> dict:
    """H2 conformer at wb97xd/def2tzvp."""
    return {
        "species_entry": {
            "smiles": "[H][H]",
            "charge": 0,
            "multiplicity": 1,
        },
        "geometry": {
            "xyz_text": "2\nH2\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74",
        },
        "calculation": {
            "type": "opt",
            "software_release": {"name": "gaussian", "version": "09"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "opt_result": {
                "converged": True,
                "n_steps": 3,
                "final_energy_hartree": -1.17264,
            },
        },
        "additional_calculations": [
            {
                "type": "freq",
                "software_release": {"name": "gaussian", "version": "09"},
                "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
                "freq_result": {"n_imag": 0, "zpe_hartree": 0.00987},
            },
        ],
    }


def _thermo_payload() -> dict:
    return {"enthalpy_reference_kind": "formation_298k",
        "species_entry": {"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        "h298_kj_mol": 0.0,
        "s298_j_mol_k": 130.68,
        "tmin_k": 200.0,
        "tmax_k": 6000.0,
        "thermodynamic_target": {"kind": "equilibrium_ensemble"},
    }


# ---------------------------------------------------------------------------
# Response envelope structure
# ---------------------------------------------------------------------------


class TestResponseEnvelope:
    """Every lookup endpoint returns query + match + results + detail_codes."""

    def test_envelope_keys(self, client):
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[He]", "charge": 0, "multiplicity": 1},
        )
        data = resp.json()
        assert "query" in data
        assert "match" in data
        assert "results" in data
        assert "detail_codes" in data["match"]
        assert "details" in data["match"]
        assert "status" in data["match"]

    def test_detail_codes_are_machine_readable(self, client):
        """detail_codes use underscored tokens, not prose."""
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        codes = resp.json()["match"]["detail_codes"]
        assert len(codes) > 0
        for code in codes:
            assert " " not in code, f"detail_code should not contain spaces: {code!r}"

    def test_results_have_links(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        results = resp.json()["results"]
        # The loop below checks nothing unless the lookup returned the species.
        assert sorted(item["resource_type"] for item in results) == ["species", "species_entry"]
        for item in results:
            assert "id" in item
            assert "links" in item
            assert "self" in item["links"]
            assert "summary" in item


# ---------------------------------------------------------------------------
# /lookup/species — identity resolution
# ---------------------------------------------------------------------------


class TestSpeciesLookup:
    def test_no_match_codes(self, client):
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        data = resp.json()
        assert data["match"]["status"] == "none"
        assert "species_identity_none" in data["match"]["detail_codes"]

    def test_exact_match_codes(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        data = resp.json()
        assert data["match"]["status"] == "exact"
        assert "species_identity_exact" in data["match"]["detail_codes"]

        types = [r["resource_type"] for r in data["results"]]
        assert "species" in types
        assert "species_entry" in types

    def test_species_summary(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        species_item = next(
            r for r in resp.json()["results"] if r["resource_type"] == "species"
        )
        assert species_item["summary"]["charge"] == 0
        assert species_item["summary"]["multiplicity"] == 1
        assert species_item["links"]["self"].startswith("/api/v1/species/")

    def test_entry_summary_counts(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        entry_items = [
            r for r in resp.json()["results"] if r["resource_type"] == "species_entry"
        ]
        assert entry_items[0]["summary"]["calculation_count"] >= 1

    def test_invalid_smiles(self, client):
        resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "NOTVALID", "charge": 0, "multiplicity": 1},
        )
        assert resp.json()["match"]["status"] == "none"
        assert "species_identity_none" in resp.json()["match"]["detail_codes"]


# ---------------------------------------------------------------------------
# /lookup/calculations — result lookup
# ---------------------------------------------------------------------------


class TestSpeciesLookupIdentityKey:
    """Lookup keys on the same identity as an upload: identity key, charge, multiplicity."""

    @staticmethod
    def _make(db_session, smiles, multiplicity):
        from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
        from app.services.species_resolution import resolve_species

        species = resolve_species(
            db_session, SpeciesEntryIdentityPayload(smiles=smiles, charge=0, multiplicity=multiplicity)
        )
        db_session.commit()
        return species

    def test_wrong_multiplicity_is_not_exact(self, client, db_session):
        self._make(db_session, "[CH2]C(C)=O", 2)
        data = client.get(
            "/api/v1/lookup/species", params={"smiles": "C=C(C)[O]", "charge": 0, "multiplicity": 4}
        ).json()
        assert data["match"]["status"] == "none"
        assert "species_identity_exact" not in data["match"]["detail_codes"]

    def test_either_resonance_form_finds_the_one_species(self, client, db_session):
        sp = self._make(db_session, "C=C(C)[O]", 2)
        ids = set()
        for smiles in ("C=C(C)[O]", "[CH2]C(C)=O"):
            data = client.get(
                "/api/v1/lookup/species", params={"smiles": smiles, "charge": 0, "multiplicity": 2}
            ).json()
            assert data["match"]["status"] == "exact"
            ids |= {r["id"] for r in data["results"] if r["resource_type"] == "species"}
        assert ids == {sp.id}

    def test_either_i_c4h5_drawing_finds_the_one_species(self, client, db_session):
        sp = self._make(db_session, "[CH2]C=C=C", 2)
        for smiles in ("C=[C]C=C", "[CH2]C=C=C"):
            data = client.get(
                "/api/v1/lookup/species", params={"smiles": smiles, "charge": 0, "multiplicity": 2}
            ).json()
            assert data["match"]["status"] == "exact"
            assert {r["id"] for r in data["results"] if r["resource_type"] == "species"} == {sp.id}

    def test_either_protonated_acetone_drawing_finds_the_one_species(self, client, db_session):
        from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
        from app.services.species_resolution import resolve_species

        sp = resolve_species(db_session, SpeciesEntryIdentityPayload(smiles="C[C+](C)O", charge=1, multiplicity=1))
        db_session.commit()
        assert sp.smiles == "CC(C)=[OH+]"
        for smiles in ("C[C+](C)O", "CC(C)=[OH+]"):
            data = client.get("/api/v1/lookup/species", params={"smiles": smiles, "charge": 1, "multiplicity": 1}).json()
            assert data["match"]["status"] == "exact"
            assert {r["id"] for r in data["results"] if r["resource_type"] == "species"} == {sp.id}

    def test_either_diradical_drawing_finds_the_one_species(self, client, db_session):
        sp = self._make(db_session, "C=C", 1)
        for smiles in ("C=C", "[CH2][CH2]"):
            data = client.get("/api/v1/lookup/species", params={"smiles": smiles, "charge": 0, "multiplicity": 1}).json()
            assert data["match"]["status"] == "exact"
            assert {r["id"] for r in data["results"] if r["resource_type"] == "species"} == {sp.id}

    def test_species_list_filter_matches_the_other_drawing(self, client, db_session):
        sp = self._make(db_session, "[CH2]C(C)=O", 2)
        data = client.get("/api/v1/species", params={"smiles": "C=C(C)[O]"}).json()
        assert [row["id"] for row in data["items"]] == [sp.id]

    def test_an_inchikey_only_hit_is_none(self, client, db_session):
        self._make(db_session, "Oc1ccccn1", 1)
        data = client.get(
            "/api/v1/lookup/species", params={"smiles": "O=c1cccc[nH]1", "charge": 0, "multiplicity": 1}
        ).json()
        assert data["match"]["status"] == "none"
        assert "species_identity_exact" not in data["match"]["detail_codes"]

    def test_species_calculation_lookup_respects_multiplicity(self, client, db_session):
        self._make(db_session, "[CH2]C(C)=O", 2)
        data = client.get(
            "/api/v1/lookup/species-calculation",
            params={"smiles": "C=C(C)[O]", "charge": 0, "multiplicity": 4, "type": "opt", "method": "x"},
        ).json()
        assert "species_identity_exact" not in data["match"]["detail_codes"]
        assert "species_identity_none" in data["match"]["detail_codes"]

    def test_reaction_lookup_resolves_participants_on_the_identity_key(self, client):
        payload = {
            "reactants": [
                {"species_entry": {"smiles": "CC#C", "charge": 0, "multiplicity": 1}},
                {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
            ],
            "products": [{"species_entry": {"smiles": "[CH2]C(C)=O", "charge": 0, "multiplicity": 2}}],
        }
        assert client.post("/api/v1/uploads/reactions", json=payload).status_code in (200, 201)
        params = {
            "reactants": ["CC#C", "[OH]"],
            "reactant_multiplicities": [1, 2],
            "products": "C=C(C)[O]",
            "product_multiplicities": 2,
        }
        data = client.get("/api/v1/lookup/reaction", params=params).json()
        assert data["match"]["status"] == "exact"
        assert "reaction_identity_exact" in data["match"]["detail_codes"]
        wrong = client.get("/api/v1/lookup/reaction", params={**params, "product_multiplicities": 1}).json()
        assert wrong["match"]["status"] == "none"

    def test_several_rows_sharing_an_inchikey_are_never_picked(self, client, db_session):
        from sqlalchemy import text

        for smiles, mult in (("[CH2]", 1), ("[CH2]", 3)):
            self._make(db_session, smiles, mult)
        for mult in (1, 3):
            data = client.get(
                "/api/v1/lookup/species", params={"smiles": "[CH2]", "charge": 0, "multiplicity": mult}
            ).json()
            species = [r for r in data["results"] if r["resource_type"] == "species"]
            assert len(species) == 1
            assert species[0]["summary"]["multiplicity"] == mult
        assert db_session.execute(text("select count(*) from species where smiles = '[CH2]'")).scalar() == 2


class TestCalculationsLookup:
    def _upload_and_get_entry_id(self, client) -> int:
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        sp_resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        entries = [
            r for r in sp_resp.json()["results"]
            if r["resource_type"] == "species_entry"
        ]
        return entries[0]["id"]

    def test_find_opt_with_lot_codes(self, client):
        entry_id = self._upload_and_get_entry_id(client)
        resp = client.get(
            "/api/v1/lookup/calculations",
            params={
                "species_entry_id": entry_id,
                "type": "opt",
                "method": "wb97xd",
                "basis": "def2tzvp",
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "exact"
        assert "calculation_exists" in data["match"]["detail_codes"]
        assert "lot_method_exact" in data["match"]["detail_codes"]
        assert "lot_basis_exact" in data["match"]["detail_codes"]

        calcs = [r for r in data["results"] if r["resource_type"] == "calculation"]
        assert calcs[0]["summary"]["converged"] is True
        assert calcs[0]["summary"]["energy_hartree"] == -1.17264

    def test_no_match_codes(self, client):
        entry_id = self._upload_and_get_entry_id(client)
        resp = client.get(
            "/api/v1/lookup/calculations",
            params={
                "species_entry_id": entry_id,
                "type": "opt",
                "method": "ccsd(t)",
                "basis": "cc-pvtz",
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "none"
        assert "calculation_none" in data["match"]["detail_codes"]

    def test_entry_not_found(self, client):
        resp = client.get(
            "/api/v1/lookup/calculations",
            params={"species_entry_id": 999999, "type": "opt"},
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# /lookup/thermo — result lookup
# ---------------------------------------------------------------------------


class TestThermoLookup:
    def test_no_thermo_codes(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        sp_resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        entry_id = next(
            r for r in sp_resp.json()["results"]
            if r["resource_type"] == "species_entry"
        )["id"]

        resp = client.get("/api/v1/lookup/thermo", params={"species_entry_id": entry_id})
        assert resp.json()["match"]["status"] == "none"
        assert "thermo_none" in resp.json()["match"]["detail_codes"]

    def test_has_thermo_codes(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        client.post("/api/v1/uploads/thermo", json=_thermo_payload())

        sp_resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        entry_id = next(
            r for r in sp_resp.json()["results"]
            if r["resource_type"] == "species_entry"
        )["id"]

        resp = client.get("/api/v1/lookup/thermo", params={"species_entry_id": entry_id})
        data = resp.json()
        assert data["match"]["status"] == "exact"
        assert "thermo_exists" in data["match"]["detail_codes"]
        thermo_items = [r for r in data["results"] if r["resource_type"] == "thermo"]
        assert thermo_items[0]["summary"]["h298_kj_mol"] == 0.0
        assert thermo_items[0]["summary"]["enthalpy_reference_kind"] == "formation_298k"
        assert thermo_items[0]["summary"]["thermodynamic_target_kind"] == "equilibrium_ensemble"

    def test_undeclared_thermo_reports_null_reference_next_to_h298(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        payload = _thermo_payload()
        del payload["enthalpy_reference_kind"], payload["thermodynamic_target"]
        assert client.post("/api/v1/uploads/thermo", json=payload).status_code == 201

        sp_resp = client.get(
            "/api/v1/lookup/species",
            params={"smiles": "[H][H]", "charge": 0, "multiplicity": 1},
        )
        entry_id = next(
            r for r in sp_resp.json()["results"]
            if r["resource_type"] == "species_entry"
        )["id"]

        resp = client.get("/api/v1/lookup/thermo", params={"species_entry_id": entry_id})
        (item,) = [r for r in resp.json()["results"] if r["resource_type"] == "thermo"]
        summary = item["summary"]
        assert summary["h298_kj_mol"] == 0.0
        assert "enthalpy_reference_kind" in summary
        assert "thermodynamic_target_kind" in summary
        assert summary["enthalpy_reference_kind"] is None
        assert summary["thermodynamic_target_kind"] is None


# ---------------------------------------------------------------------------
# /lookup/species-calculation — composed lookup
# ---------------------------------------------------------------------------


class TestSpeciesCalculationLookup:
    def test_full_hit_codes(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
            },
        )
        data = resp.json()
        codes = data["match"]["detail_codes"]
        assert data["match"]["status"] == "exact"
        assert "species_identity_exact" in codes
        assert "species_entry_exists" in codes
        assert "calculation_exists" in codes
        assert "lot_method_exact" in codes
        assert "lot_basis_exact" in codes

        types = [r["resource_type"] for r in data["results"]]
        assert "species" in types
        assert "species_entry" in types
        assert "calculation" in types

    def test_include_geometry(self, client):
        """include=geometry expands xyz_text inline with provenance."""
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "include": "geometry",
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "exact"
        calc = next(r for r in data["results"] if r["resource_type"] == "calculation")
        geom = calc["summary"]["geometry"]
        assert geom is not None
        assert "H" in geom["xyz_text"]
        assert geom["natoms"] == 2
        assert geom["role"] == "final"
        assert "source_calculation_id" in geom
        assert "geometry_id" in geom

    def test_include_geometry_on_freq_returns_not_applicable(self, client):
        """Freq calcs do not auto-claim an output geometry under the
        narrowed fallback (only opt qualifies). Without an explicit
        producer-declared output geometry, freq returns
        ``geometry: null`` with status ``not_applicable``."""
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "freq", "method": "wb97xd", "basis": "def2tzvp",
                "include": "geometry",
            },
        )
        data = resp.json()
        calc = next(r for r in data["results"] if r["resource_type"] == "calculation")
        assert calc["summary"]["geometry"] is None
        assert calc["summary"]["geometry_status"] == "not_applicable"

    def test_no_include_omits_geometry(self, client):
        """Without include=geometry, geometry key is absent entirely."""
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
            },
        )
        calc = next(r for r in resp.json()["results"] if r["resource_type"] == "calculation")
        assert "geometry" not in calc["summary"]

    def test_no_species_codes(self, client):
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[He]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "none"
        assert "species_identity_none" in data["match"]["detail_codes"]

    def test_species_exists_wrong_lot_codes(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "b3lyp", "basis": "6-31g",
            },
        )
        data = resp.json()
        codes = data["match"]["detail_codes"]
        assert data["match"]["status"] == "partial"
        assert "species_identity_exact" in codes
        assert "species_entry_exists" in codes
        assert "calculation_none" in codes


# ---------------------------------------------------------------------------
# Selection modes
# ---------------------------------------------------------------------------


def _h2_conformer_high_energy() -> dict:
    """H2 conformer at same LOT but different geometry/energy."""
    return {
        "species_entry": {
            "smiles": "[H][H]",
            "charge": 0,
            "multiplicity": 1,
        },
        "geometry": {
            "xyz_text": "2\nH2 stretched\nH 0.0 0.0 0.0\nH 0.0 0.0 1.50",
        },
        "calculation": {
            "type": "opt",
            "software_release": {"name": "gaussian", "version": "09"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "opt_result": {
                "converged": True,
                "n_steps": 5,
                "final_energy_hartree": -1.10000,
            },
        },
    }


class TestSelectionModes:
    def test_selection_all_returns_multiple(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_high_energy())

        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "selection": "all",
            },
        )
        calcs = [r for r in resp.json()["results"] if r["resource_type"] == "calculation"]
        assert len(calcs) >= 2

    def test_selection_lowest_energy(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_high_energy())

        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "selection": "lowest_energy",
            },
        )
        data = resp.json()
        calcs = [r for r in data["results"] if r["resource_type"] == "calculation"]
        assert len(calcs) == 1
        # -1.17264 < -1.10000, so the lower energy one wins
        assert calcs[0]["summary"]["energy_hartree"] == -1.17264
        assert "selection_applied" in data["match"]["detail_codes"]

    def test_selection_latest(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_high_energy())

        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "selection": "latest",
            },
        )
        data = resp.json()
        calcs = [r for r in data["results"] if r["resource_type"] == "calculation"]
        # Both uploads ran in one transaction, so they share a deposition time: an exact tie. Both are returned and
        # the response says so; neither is picked by id.
        assert len(calcs) == 2
        assert data["selected_by"]["mode"] == "latest"
        assert data["selected_by"]["groups"][0]["tied"] is True
        assert "selection_applied" in data["match"]["detail_codes"]

    def test_selection_earliest(self, client):
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_high_energy())

        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "selection": "earliest",
            },
        )
        data = resp.json()
        calcs = [r for r in data["results"] if r["resource_type"] == "calculation"]
        # Both uploads ran in one transaction, so they share a deposition time: an exact tie. Both are returned and
        # the response says so; neither is picked by id.
        assert len(calcs) == 2
        assert data["selected_by"]["mode"] == "earliest"
        assert data["selected_by"]["groups"][0]["tied"] is True
        assert "selection_applied" in data["match"]["detail_codes"]

    def test_selection_on_single_result_is_noop(self, client):
        """Selection on a single match returns that match without selection_applied."""
        client.post("/api/v1/uploads/conformers", json=_h2_conformer_payload())

        resp = client.get(
            "/api/v1/lookup/species-calculation",
            params={
                "smiles": "[H][H]", "charge": 0, "multiplicity": 1,
                "type": "opt", "method": "wb97xd", "basis": "def2tzvp",
                "selection": "lowest_energy",
            },
        )
        data = resp.json()
        calcs = [r for r in data["results"] if r["resource_type"] == "calculation"]
        assert len(calcs) == 1
        # No selection_applied code because only one candidate
        assert "selection_applied" not in data["match"]["detail_codes"]


# ---------------------------------------------------------------------------
# /lookup/reaction — identity resolution
# ---------------------------------------------------------------------------


def _reaction_payload() -> dict:
    return {
        "reaction_family": "intra_H_migration",
        "reactants": [
            {"species_entry": {"smiles": "CC=O", "charge": 0, "multiplicity": 1}},
        ],
        "products": [
            {"species_entry": {"smiles": "C=CO", "charge": 0, "multiplicity": 1}},
        ],
    }


class TestReactionLookup:
    def test_no_match(self, client):
        resp = client.get(
            "/api/v1/lookup/reaction",
            params={"reactants": "CC=O", "products": "C=CO"},
        )
        data = resp.json()
        assert data["match"]["status"] == "none"
        assert data["query"]["kind"] == "reaction"

    def test_exact_match(self, client):
        # Upload a reaction so the species + reaction exist
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())

        resp = client.get(
            "/api/v1/lookup/reaction",
            params={
                "reactants": "CC=O",
                "products": "C=CO",
                "reactant_multiplicities": 1,
                "product_multiplicities": 1,
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "exact"
        assert "reaction_identity_exact" in data["match"]["detail_codes"]
        assert "reactant_resolved" in data["match"]["detail_codes"]
        assert "product_resolved" in data["match"]["detail_codes"]

        types = [r["resource_type"] for r in data["results"]]
        assert "reaction" in types
        assert "reaction_entry" in types

    def test_reaction_summary(self, client):
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())
        resp = client.get(
            "/api/v1/lookup/reaction",
            params={
                "reactants": "CC=O",
                "products": "C=CO",
                "reactant_multiplicities": 1,
                "product_multiplicities": 1,
            },
        )
        rxn = next(r for r in resp.json()["results"] if r["resource_type"] == "reaction")
        # A reaction states neither reversibility nor a family: its kinetics records and its entries do.
        assert rxn["summary"] == {}
        assert rxn["links"]["self"].startswith("/api/v1/reactions/")
        (entry,) = [r for r in resp.json()["results"] if r["resource_type"] == "reaction_entry"]
        # The identifier is what a client filters on; the display name is
        # derived at read time and is never stored.
        assert entry["summary"]["reaction_family"] == "intra_H_migration"
        assert entry["summary"]["reaction_family_display"] == "Intramolecular hydrogen migration"

    def test_the_reaction_is_found_whichever_way_round_it_is_asked_for(self, client):
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())

        def entries(reactants: str, products: str) -> list[tuple[int, str]]:
            resp = client.get(
                "/api/v1/lookup/reaction",
                params={
                    "reactants": reactants,
                    "products": products,
                    "reactant_multiplicities": 1,
                    "product_multiplicities": 1,
                },
            )
            assert resp.json()["match"]["status"] == "exact"
            return [
                (r["summary"]["reaction_entry_id"], r["summary"]["orientation_vs_query"])
                for r in resp.json()["results"]
                if r["resource_type"] == "reaction_entry"
            ]

        ((written_id, written),) = entries("CC=O", "C=CO")
        ((swapped_id, swapped),) = entries("C=CO", "CC=O")
        assert written_id == swapped_id
        assert (written, swapped) == ("as_queried", "opposite")

    def test_entry_includes_participant_structure(self, client):
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())
        resp = client.get(
            "/api/v1/lookup/reaction",
            params={
                "reactants": "CC=O",
                "products": "C=CO",
                "reactant_multiplicities": 1,
                "product_multiplicities": 1,
            },
        )
        entry_items = [
            r for r in resp.json()["results"]
            if r["resource_type"] == "reaction_entry"
        ]
        assert len(entry_items) >= 1
        entry = entry_items[0]
        # Explicit IDs for client logic (no link parsing needed)
        assert "reaction_id" in entry["summary"]
        assert "reaction_entry_id" in entry["summary"]

        # Resolved participant structure
        assert "participants" in entry["summary"]
        participants = entry["summary"]["participants"]
        assert len(participants) >= 1
        assert [(p["role"], p["index"], p["smiles"]) for p in participants] == [
            ("reactant", 1, "CC=O"),
            ("product", 1, "C=CO"),
        ]
        p = participants[0]
        assert "side" not in p
        assert "species_entry_id" in p
        assert "species_id" in p
        assert "smiles" in p
        assert "links" in p
        assert "species_entry" in p["links"]

    def test_unknown_reactant(self, client):
        resp = client.get(
            "/api/v1/lookup/reaction",
            params={"reactants": "[He]", "products": "[He]"},
        )
        assert resp.json()["match"]["status"] == "none"
        assert any(
            "reactant_not_found" in c or "product_not_found" in c
            for c in resp.json()["match"]["detail_codes"]
        )


# ---------------------------------------------------------------------------
# /lookup/kinetics — result lookup
# ---------------------------------------------------------------------------


class TestKineticsLookup:
    def test_entry_not_found(self, client):
        resp = client.get(
            "/api/v1/lookup/kinetics",
            params={"reaction_entry_id": 999999},
        )
        assert resp.status_code == 404

    def test_no_kinetics(self, client):
        # Create a reaction entry (no kinetics)
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())
        # Find the entry
        rxn_resp = client.get(
            "/api/v1/lookup/reaction",
            params={
                "reactants": "CC=O",
                "products": "C=CO",
                "reactant_multiplicities": 1,
                "product_multiplicities": 1,
            },
        )
        entry_items = [
            r for r in rxn_resp.json()["results"]
            if r["resource_type"] == "reaction_entry"
        ]
        entry_id = entry_items[0]["id"]

        resp = client.get(
            "/api/v1/lookup/kinetics",
            params={"reaction_entry_id": entry_id},
        )
        assert resp.json()["match"]["status"] == "none"
        assert "kinetics_none" in resp.json()["match"]["detail_codes"]


# ---------------------------------------------------------------------------
# /lookup/reaction-kinetics — composed lookup
# ---------------------------------------------------------------------------


class TestReactionKineticsLookup:
    def test_no_reaction(self, client):
        resp = client.get(
            "/api/v1/lookup/reaction-kinetics",
            params={"reactants": "[He]", "products": "[Ne]"},
        )
        assert resp.json()["match"]["status"] == "none"

    def test_reaction_exists_no_kinetics(self, client):
        client.post("/api/v1/uploads/reactions", json=_reaction_payload())
        resp = client.get(
            "/api/v1/lookup/reaction-kinetics",
            params={
                "reactants": "CC=O",
                "products": "C=CO",
                "reactant_multiplicities": 1,
                "product_multiplicities": 1,
            },
        )
        data = resp.json()
        assert data["match"]["status"] == "partial"
        codes = data["match"]["detail_codes"]
        assert "reaction_identity_exact" in codes
        assert "kinetics_none" in codes

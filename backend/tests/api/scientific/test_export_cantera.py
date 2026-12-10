"""``POST /scientific/export/cantera``: the CHEMKIN export's request, refusals, manifest and headers, in Cantera YAML."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
import yaml

from app.db.models.common import RecordReviewStatus, SubmissionRecordType, ThermoTargetKind
from tests.api.scientific.test_export_endpoints import _seed_reaction
from tests.api.scientific.test_export_never_picks import _reaction, _two_transports
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
)

EXPORT = "/api/v1/scientific/export"


def _post(client, fmt: str, body: dict, **kw):
    return client.post(f"{EXPORT}/{fmt}", json=body, **kw)


def _package(response) -> tuple[zipfile.ZipFile, dict]:
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    return archive, json.loads(archive.read("manifest.json"))


def test_cantera_requires_curator(client, db_session):
    assert _post(client, "cantera", {"seed": {"reaction_refs": ["x"]}}).status_code == 403


def test_cantera_export_returns_the_mechanism_and_the_manifest(client, db_session, login_as, _api_curator_user):
    entry = _seed_reaction(db_session)
    login_as(_api_curator_user)

    response = _post(client, "cantera", {"seed": {"reaction_refs": [entry.public_ref]}})

    archive, manifest = _package(response)
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == "attachment; filename=tckdb_cantera_export.zip"
    assert set(archive.namelist()) == {"mechanism.yaml", "manifest.json"}
    assert response.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert response.headers["X-TCKDB-Direction-Gaps"] == "0"
    assert manifest["records"] == "named"
    # The seeded rate does not state whether it is reversible: it is written ``<=>`` and reported.
    assert manifest["counts"] == {
        "species": 2,
        "reactions": 1,
        "gaps": 1,
        "gaps_by_kind": {"kinetics_reversible": 1},
        "reaction_lines": 1,
    }
    assert manifest["gaps"] == [
        {"kind": "kinetics_reversible", "ref": entry.public_ref, "detail": "reversible not stated: written <=> (assumed)"}
    ]
    assert manifest["transport"] == {
        "written": False,
        "phase_model": None,
        "reason_code": "no_exported_species_has_transport",
        "reason": "no transport entry was written because no exported species had transport data",
    }
    assert "transport_file" not in manifest

    document = yaml.safe_load(archive.read("mechanism.yaml"))
    assert [sp["name"] for sp in document["species"]] == ["C1H4", "C1H4O1"]
    assert [sp["composition"] for sp in document["species"]] == [{"C": 1, "H": 4}, {"C": 1, "H": 4, "O": 1}]
    (reaction,) = document["reactions"]
    assert reaction["equation"] == "C1H4 <=> C1H4O1"
    assert reaction["type"] == "elementary"
    assert reaction["note"].startswith(f"ref={entry.public_ref} kinetics=kin_")


def test_cantera_and_chemkin_report_the_same_selection_for_one_request(client, db_session, login_as, _api_curator_user):
    entry = _seed_reaction(db_session, with_transport=True)
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [entry.public_ref]}}

    cantera_response, chemkin_response = _post(client, "cantera", body), _post(client, "chemkin", body)
    _, cantera_manifest = _package(cantera_response)
    _, chemkin_manifest = _package(chemkin_response)

    for header in ("X-TCKDB-Reaction-Lines", "X-TCKDB-Direction-Gaps"):
        assert cantera_response.headers[header] == chemkin_response.headers[header]
    # The licence counts follow what each format writes: only Cantera wrote methane's transport record.
    format_specific = {"generated_at", "transport", "transport_file", "license_counts", "licenses"}
    assert {k: v for k, v in cantera_manifest.items() if k not in format_specific} == {
        k: v for k, v in chemkin_manifest.items() if k not in format_specific
    }
    assert cantera_manifest["license_counts"] == {"CC-BY-4.0": 4} and chemkin_manifest["license_counts"] == {"CC-BY-4.0": 3}
    # One transport gap for methane's assumed linearity, one for methanol, which has no transport record.
    assert cantera_manifest["counts"]["gaps_by_kind"] == {"kinetics_reversible": 1, "transport": 2}
    # Methane has transport and methanol none: no tran.dat is written; the species entry is written and the phase
    # names no model.
    assert chemkin_manifest["transport_file"]["written"] is False
    assert chemkin_manifest["transport_file"]["reason_code"] == "not_every_species_has_transport"
    assert cantera_manifest["transport"]["written"] is True
    assert cantera_manifest["transport"]["phase_model"] is None
    assert cantera_manifest["transport"]["reason_code"] == "not_every_species_has_transport"


def test_cantera_refuses_to_pick_exactly_as_chemkin_does(client, db_session, login_as, _api_curator_user):
    reaction_entry, entries, thermos, extra = _reaction(db_session)
    _two_transports(db_session, entries["c"])
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [reaction_entry.public_ref]}, "kinetics_refs": ["kin_nosuchrecord"]}

    cantera_response, chemkin_response = _post(client, "cantera", body), _post(client, "chemkin", body)

    assert cantera_response.status_code == 422, cantera_response.text
    refused = cantera_response.json()
    assert refused["code"] == "export_selection_ambiguous"
    assert {(a["subject_ref"], a["record_kind"]) for a in refused["context"]["ambiguous"]} == {
        (entries["a"].public_ref, "thermo"),
        (entries["c"].public_ref, "transport"),
    }
    assert refused["context"]["unmatched"] == [{"record_kind": "kinetics", "ref": "kin_nosuchrecord"}]
    assert refused == chemkin_response.json()
    assert cantera_response.headers["content-type"].startswith("application/json")


def test_cantera_writes_the_named_record_and_refuses_a_ref_that_is_nobodys_candidate(
    client, db_session, login_as, _api_curator_user
):
    reaction_entry, entries, thermos, extra = _reaction(db_session)
    login_as(_api_curator_user)
    seed = {"seed": {"reaction_refs": [reaction_entry.public_ref]}}

    archive, manifest = _package(_post(client, "cantera", {**seed, "thermo_refs": [extra.public_ref]}))
    assert manifest["records"] == "named"
    assert len(yaml.safe_load(archive.read("mechanism.yaml"))["species"]) == 2

    unmatched = _post(client, "cantera", {**seed, "thermo_refs": [extra.public_ref, "thm_nosuchrecord"]})
    assert unmatched.status_code == 422, unmatched.text
    assert unmatched.json()["code"] == "export_ref_unmatched"
    assert unmatched.json()["context"]["unmatched"] == [{"record_kind": "thermo", "ref": "thm_nosuchrecord"}]


def test_cantera_without_transport_does_not_refuse_on_transport_candidates(
    client, db_session, login_as, _api_curator_user
):
    reaction_entry, entries, thermos, extra = _reaction(db_session)
    _two_transports(db_session, entries["c"])
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [reaction_entry.public_ref]}, "thermo_refs": [extra.public_ref]}

    refused = _post(client, "cantera", {**body, "include_transport": True})
    assert refused.status_code == 422, refused.text
    assert refused.json()["context"]["ambiguous"][0]["record_kind"] == "transport"

    archive, manifest = _package(_post(client, "cantera", {**body, "include_transport": False}))
    assert manifest["transport"]["reason_code"] == "not_requested"
    assert all("transport" not in sp for sp in yaml.safe_load(archive.read("mechanism.yaml"))["species"])


@pytest.mark.parametrize("extra", [{"collapse": "first"}, {"selection_policy": "latest"}])
def test_cantera_refuses_the_picking_parameters(client, db_session, login_as, _api_curator_user, extra):
    reaction_entry, *_ = _reaction(db_session)
    login_as(_api_curator_user)
    response = _post(client, "cantera", {"seed": {"reaction_refs": [reaction_entry.public_ref]}, **extra})
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "browse_parameter_removed"


def _undirected(db_session, entry, direction):
    """A second reaction entry of the same species whose rate states no one-way direction."""
    (reactant,) = [p.species_entry for p in entry.structure_participants if p.role.value == "reactant"]
    (product,) = [p.species_entry for p in entry.structure_participants if p.role.value == "product"]
    turned = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[product.species], products=[reactant.species]),
        reactant_entries=[product],
        product_entries=[reactant],
    )
    kinetics = make_kinetics(db_session, reaction_entry=turned, direction=direction)
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id, status=RecordReviewStatus.approved
    )
    return turned


def test_a_rate_with_no_direction_is_a_gap_and_alone_it_is_refused(client, db_session, login_as, _api_curator_user):
    entry = _seed_reaction(db_session)
    undirected = _undirected(db_session, entry, None)
    login_as(_api_curator_user)

    response = _post(client, "cantera", {"seed": {"reaction_refs": [entry.public_ref, undirected.public_ref]}})
    archive, manifest = _package(response)
    assert len(yaml.safe_load(archive.read("mechanism.yaml"))["reactions"]) == 1
    assert manifest["gaps"] == [
        {"kind": "kinetics_reversible", "ref": entry.public_ref, "detail": "reversible not stated: written <=> (assumed)"},
        {"kind": "kinetics_direction", "ref": undirected.public_ref, "detail": "direction not recorded: no line written"},
    ]
    assert manifest["counts"]["reactions"] == 2
    assert manifest["counts"]["reaction_lines"] == 1
    assert manifest["counts"]["gaps_by_kind"] == {"kinetics_direction": 1, "kinetics_reversible": 1}
    assert response.headers["X-TCKDB-Reaction-Lines"] == "1"
    assert response.headers["X-TCKDB-Direction-Gaps"] == "1"

    refused = _post(client, "cantera", {"seed": {"reaction_refs": [undirected.public_ref]}})
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "export_no_reaction_direction"
    assert refused.json()["context"] == {"reactions": 1, "without_direction": 1}
    assert refused.json()["detail"].endswith("A Cantera reaction entry is a rate in one direction.")
    chemkin = _post(client, "chemkin", {"seed": {"reaction_refs": [undirected.public_ref]}})
    assert chemkin.json()["code"] == "export_no_reaction_direction"
    assert chemkin.json()["detail"].endswith("A CHEMKIN line is a rate in one direction.")


def test_a_species_only_cantera_export_is_not_refused(client, db_session, login_as, _api_curator_user):
    entry = _seed_reaction(db_session)
    (reactant,) = [p.species_entry for p in entry.structure_participants if p.role.value == "reactant"]
    login_as(_api_curator_user)

    response = _post(client, "cantera", {"seed": {"species_refs": [reactant.public_ref]}})

    archive, manifest = _package(response)
    assert response.headers["X-TCKDB-Reaction-Lines"] == "0"
    assert response.headers["X-TCKDB-Direction-Gaps"] == "0"
    document = yaml.safe_load(archive.read("mechanism.yaml"))
    assert "reactions" not in document
    assert "kinetics" not in document["phases"][0]


def _bare_species(db_session, smiles: str):
    """A species entry with no thermo record."""
    return make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("CZ")))


def _reaction_between(db_session, reactant, product, direction="forward"):
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant.species], products=[product.species]),
        reactant_entries=[reactant],
        product_entries=[product],
    )
    kinetics = make_kinetics(db_session, reaction_entry=entry, direction=direction)
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id, status=RecordReviewStatus.approved
    )
    return entry


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_a_file_with_no_species_is_refused(client, db_session, login_as, _api_curator_user, fmt):
    entry = _reaction_between(db_session, _bare_species(db_session, "CC"), _bare_species(db_session, "CCO"))
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [entry.public_ref]}}

    refused = _post(client, fmt, body)

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "export_no_species_entry"
    assert refused.json()["context"] == {"species": 2, "species_entries": 0}
    assert refused.json()["detail"] == (
        "This export would hold no species: none of its 2 species has a thermo record a species entry can be "
        "written from, and a mechanism file with no species does not load."
    )
    assert "_" not in "".join(str(v) for v in refused.json()["context"].values())


def test_a_withheld_reaction_is_not_blamed_on_direction_and_both_formats_answer_alike(
    client, db_session, login_as, _api_curator_user
):
    """One reaction names a species with no thermo, the other states no direction."""
    entry = _seed_reaction(db_session)
    (reactant,) = [p.species_entry for p in entry.structure_participants if p.role.value == "reactant"]
    nameless = _reaction_between(db_session, reactant, _bare_species(db_session, "CCO"))
    undirected = _reaction_between(db_session, reactant, _bare_species(db_session, "CCC"), direction=None)
    login_as(_api_curator_user)
    body = {"seed": {"reaction_refs": [nameless.public_ref, undirected.public_ref]}}

    chemkin = _post(client, "chemkin", body)
    cantera_response = _post(client, "cantera", body)

    chemkin_archive, chemkin_manifest = _package(chemkin)
    archive, manifest = _package(cantera_response)
    assert chemkin.headers["X-TCKDB-Reaction-Lines"] == cantera_response.headers["X-TCKDB-Reaction-Lines"] == "0"
    assert chemkin.headers["X-TCKDB-Direction-Gaps"] == cantera_response.headers["X-TCKDB-Direction-Gaps"] == "1"
    assert "reactions" not in yaml.safe_load(archive.read("mechanism.yaml"))
    assert chemkin_archive.read("chem.inp").decode().endswith("REACTIONS CAL/MOLE MOLES\nEND\n")
    assert chemkin_manifest["counts"] == manifest["counts"]
    assert chemkin_manifest["gaps"] == manifest["gaps"]
    assert {"kinetics": 1, "kinetics_direction": 1}.items() <= manifest["counts"]["gaps_by_kind"].items()
    assert {
        "kind": "kinetics",
        "ref": nameless.public_ref,
        "detail": "a participant has no species entry in the file (see its composition or thermo gap)",
    } in manifest["gaps"]

    alone = {"seed": {"reaction_refs": [undirected.public_ref]}}
    assert _post(client, "chemkin", alone).json()["code"] == "export_no_reaction_direction"
    assert _post(client, "cantera", alone).json()["code"] == "export_no_reaction_direction"


@pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
def test_the_direction_header_counts_direction_gaps_and_no_other_gap(
    client, db_session, login_as, _api_curator_user, fmt
):
    entry = _seed_reaction(db_session, with_transport=True)
    undirected = _undirected(db_session, entry, None)
    login_as(_api_curator_user)

    response = _post(client, fmt, {"seed": {"reaction_refs": [entry.public_ref, undirected.public_ref]}})

    _, manifest = _package(response)
    assert manifest["counts"]["gaps_by_kind"]["kinetics_direction"] == 1
    assert manifest["counts"]["gaps"] > 1
    assert response.headers["X-TCKDB-Direction-Gaps"] == "1"
    assert response.headers["X-TCKDB-Reaction-Lines"] == "1"


_UNREVIEWED = {"min_review_status": "not_reviewed"}


def _named_with_the_switch(db_session, entry) -> dict:
    """The body that names the deposited kinetics. A deposit cites no calculation, so it is reference tier."""
    from sqlalchemy import select

    from app.db.models.kinetics import Kinetics

    ref = db_session.scalar(select(Kinetics.public_ref).where(Kinetics.reaction_entry_id == entry.id))
    return _UNREVIEWED | {"seed": {"reaction_refs": [entry.public_ref]}, "kinetics_refs": [ref]}


def _upload_h_recombination(client, db_session, falloff: dict):
    """Deposit ``H + H -> H2`` as a Troe rate through ``POST /uploads/kinetics`` and give its species thermo."""
    from sqlalchemy import select

    from app.db.models.kinetics import Kinetics
    from app.db.models.reaction import ReactionEntry
    from tests.api.test_api_bundle_kinetics_evidence_parity import _KINETICS, _REACTION

    response = client.post(
        _KINETICS,
        json={
            "reaction": _REACTION,
            "scientific_origin": "computed",
            "model_kind": "troe",
            "direction": "forward",
            "reversible": False,
            "a": 1.0e-11,
            "a_units": "cm3_molecule_s",
            "falloff": {"low_a": 1.0e-30, "troe_alpha": 0.6, "troe_t3": 100.0, "troe_t1": 1000.0, **falloff},
        },
    )
    assert response.status_code == 201, response.text
    kinetics = db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc())).first()
    entry = db_session.get(ReactionEntry, kinetics.reaction_entry_id)
    for species_entry in {p.species_entry for p in entry.structure_participants}:
        thermo = make_thermo_scalar(db_session, species_entry=species_entry)
        thermo.phase = "gas"
        thermo.reference_pressure_bar = 1.01325
        thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
        attach_thermo_nasa(db_session, thermo=thermo)
        set_review(
            db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=RecordReviewStatus.approved
        )
    return entry


def test_an_uploaded_falloff_rate_with_no_low_pressure_unit_is_withheld_from_the_cantera_file(
    client, db_session, login_as, _api_curator_user
):
    entry = _upload_h_recombination(client, db_session, {})
    login_as(_api_curator_user)

    response = _post(
        client, "cantera", _named_with_the_switch(db_session, entry), params={"include_reference": "true"}
    )

    archive, manifest = _package(response)
    assert "reactions" not in yaml.safe_load(archive.read("mechanism.yaml"))
    assert manifest["gaps"] == [
        {
            "kind": "kinetics",
            "ref": entry.public_ref,
            "detail": (
                "low-pressure A units not recorded: its unit is of another order than the high-pressure A's and is "
                "not taken from it"
            ),
        }
    ]
    assert response.headers["X-TCKDB-Reaction-Lines"] == "0"


def test_an_uploaded_falloff_rate_is_written_with_each_limit_in_its_own_unit(
    client, db_session, login_as, _api_curator_user
):
    entry = _upload_h_recombination(client, db_session, {"low_a_units": "cm6_molecule2_s"})
    login_as(_api_curator_user)

    archive, manifest = _package(
        _post(client, "cantera", _named_with_the_switch(db_session, entry), params={"include_reference": "true"})
    )

    assert manifest["gaps"] == []
    (reaction,) = yaml.safe_load(archive.read("mechanism.yaml"))["reactions"]
    assert reaction["equation"] == "H1 + H1 (+M) => H2 (+M)"
    # 1e-11 cm3/molecule/s times Avogadro's number; 1e-30 cm6/molecule2/s times its square.
    assert reaction["high-P-rate-constant"] == {"A": 6022140759999.999, "b": 0.0, "Ea": 0.0}
    assert reaction["low-P-rate-constant"] == {"A": 3.626617933325338e17, "b": 0.0, "Ea": 0.0}


def _balanced_reaction(db_session):
    """Vinyl alcohol to acetaldehyde, each with thermo and transport: a reaction Cantera's balance check accepts."""
    entries = []
    for smiles in ("C=CO", "CC=O"):
        species = make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("CY"))
        entry = make_species_entry(db_session, species)
        thermo = make_thermo_scalar(db_session, species_entry=entry)
        thermo.phase = "gas"
        thermo.reference_pressure_bar = 1.01325
        thermo.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
        attach_thermo_nasa(db_session, thermo=thermo)
        transport = make_transport(db_session, species_entry=entry, dipole_debye=1.5)
        for record_type, row in ((SubmissionRecordType.thermo, thermo), (SubmissionRecordType.transport, transport)):
            set_review(db_session, record_type=record_type, record_id=row.id, status=RecordReviewStatus.approved)
        entries.append(entry)
    reactant, product = entries
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[reactant.species], products=[product.species]),
        reactant_entries=[reactant],
        product_entries=[product],
    )
    kinetics = make_kinetics(db_session, reaction_entry=entry, direction="forward")
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id, status=RecordReviewStatus.approved
    )
    return entry


def test_the_exported_package_loads_in_cantera_with_its_transport_model(
    client, db_session, login_as, _api_curator_user
):
    import os
    import tempfile

    from tests.services.scientific_read._cantera_support import cantera

    ct = cantera()
    entry = _balanced_reaction(db_session)
    login_as(_api_curator_user)

    archive, manifest = _package(_post(client, "cantera", {"seed": {"reaction_refs": [entry.public_ref]}}))

    assert manifest["transport"]["phase_model"] == "mixture-averaged"
    with tempfile.TemporaryDirectory() as tmp:
        archive.extract("mechanism.yaml", tmp)
        gas = ct.Solution(os.path.join(tmp, "mechanism.yaml"))
    assert (gas.n_species, gas.n_reactions) == (2, 1)
    assert gas.species_names == ["C2H4O1", "C2H4O1-2"]
    assert gas.reaction(0).equation == "C2H4O1 <=> C2H4O1-2"
    assert gas.transport_model == "mixture-averaged"
    assert gas.species("C2H4O1").transport.dipole == pytest.approx(1.5 * 3.33564e-30, rel=1e-5)

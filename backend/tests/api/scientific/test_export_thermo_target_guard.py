"""Both mechanism routes leave out thermo that does not describe the equilibrium ensemble with a stated reference.

A mechanism file's NASA polynomials are the thermo of the species' equilibrium ensemble, with an enthalpy of
formation from the elements. A record that is one conformer, or that states neither its target nor its enthalpy
reference, is left out before the one-record-per-species choice and listed as a ``thermo`` gap with a ``reason_code``.
"""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest
import yaml

from app.db.models.common import ArrheniusAUnits, RecordReviewStatus, SubmissionRecordType, ThermoTargetKind
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    make_chem_reaction,
    make_conformer_group,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)

EXPORT = "/api/v1/scientific/export"
FORMATS = pytest.mark.parametrize("fmt", ["chemkin", "cantera"])

SINGLE = "thermo_single_conformer_not_exported"
NO_TARGET = "thermo_target_not_stated"
NO_REFERENCE = "thermo_enthalpy_reference_not_stated"

APPROVED = RecordReviewStatus.approved
ENSEMBLE = ThermoTargetKind.equilibrium_ensemble
CONFORMER = ThermoTargetKind.single_conformer


@pytest.fixture
def curator(login_as, _api_curator_user):
    login_as(_api_curator_user)


def _messages() -> dict[str, str]:
    from app.services.scientific_read.mechanism_plan import THERMO_OMISSION_MESSAGES

    return THERMO_OMISSION_MESSAGES


def _entry(db_session, smiles: str):
    return make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("TG")))


def _thermo(
    db_session, entry, *, target=ENSEMBLE, reference: bool = True, status: RecordReviewStatus | None = APPROVED
):
    """A gas, 1 atm thermo record with a NASA-7 block, approved unless ``status`` says otherwise.

    ``target`` is the declared target (``None`` states none); ``reference=False`` is a record that states no
    enthalpy and no enthalpy reference; ``status=None`` leaves the record with no review row, below the floor.
    """
    row = make_thermo_scalar(db_session, species_entry=entry)
    group = make_conformer_group(db_session, entry, label="c") if target is CONFORMER else None
    row.phase, row.reference_pressure_bar = "gas", 1.01325
    row.thermodynamic_target_kind = target
    row.target_conformer_group_id = group.id if group is not None else None
    if not reference:
        row.h298_kj_mol = None
        row.enthalpy_reference_kind = None
    db_session.flush()
    attach_thermo_nasa(db_session, thermo=row)
    if status is not None:
        set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=row.id, status=status)
    return row


def _base_world(db_session):
    """``CC -> C=C`` with an approved ensemble thermo on both, so the file always has a reaction line."""
    a, b = _entry(db_session, "CC"), _entry(db_session, "C=C")
    for entry in (a, b):
        _thermo(db_session, entry)
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[a.species], products=[b.species]),
        reactant_entries=[a],
        product_entries=[b],
    )
    row = make_kinetics(
        db_session, reaction_entry=reaction, direction="forward", a=1.0e12, a_units=ArrheniusAUnits.per_s
    )
    row.reversible = True
    db_session.flush()
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=row.id, status=RecordReviewStatus.approved
    )
    return reaction


def _post(client, fmt: str, reaction, subject, **body):
    seed = {"reaction_refs": [reaction.public_ref], "species_refs": [subject.public_ref]}
    return client.post(f"{EXPORT}/{fmt}", json={"seed": seed, **body})


def _package(response) -> tuple[dict[str, str], dict]:
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    files = {name: archive.read(name).decode() for name in archive.namelist() if name != "manifest.json"}
    return files, json.loads(archive.read("manifest.json"))


def _written(fmt: str, files: dict[str, str]) -> list[str]:
    """The species names the file writes a thermo entry for."""
    if fmt == "cantera":
        return sorted(sp["name"] for sp in yaml.safe_load(files["mechanism.yaml"])["species"])
    lines = files["chem.inp"].splitlines()
    start = lines.index("SPECIES")
    body = (line.split("!")[0] for line in lines[start + 1 : lines.index("END", start)])
    return sorted(token for line in body for token in line.split())


def _thermo_gaps(manifest: dict) -> list[dict]:
    return [g for g in manifest["gaps"] if g["kind"] == "thermo" and "reason_code" in g]


@FORMATS
def test_single_conformer_only_species_is_left_out_with_its_code(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    thermo = _thermo(db_session, subject, target=CONFORMER)

    files, manifest = _package(_post(client, fmt, reaction, subject))

    assert _written(fmt, files) == ["C2H4", "C2H6"]
    assert _thermo_gaps(manifest) == [
        {
            "kind": "thermo",
            "ref": subject.public_ref,
            "thermo_ref": thermo.public_ref,
            "reason_code": SINGLE,
            "detail": _messages()[SINGLE],
        }
    ]
    assert (subject.public_ref, "no thermo record") in [
        (g["ref"], g["detail"]) for g in manifest["gaps"] if g["kind"] == "thermo_nasa"
    ]


@FORMATS
@pytest.mark.parametrize("single_first", [True, False])
def test_ensemble_record_is_exported_when_a_single_conformer_record_ranks_first(
    client, db_session, curator, fmt, single_first
):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    # The later record is the newer; both are approved.
    order = [CONFORMER, ENSEMBLE] if not single_first else [ENSEMBLE, CONFORMER]
    rows = {target: _thermo(db_session, subject, target=target) for target in order}

    files, manifest = _package(_post(client, fmt, reaction, subject))

    assert _written(fmt, files) == ["C2H4", "C2H6", "C2H6O1"]
    assert [g["thermo_ref"] for g in _thermo_gaps(manifest)] == [rows[CONFORMER].public_ref]
    assert _thermo_gaps(manifest)[0]["reason_code"] == SINGLE
    assert not [g for g in manifest["gaps"] if g["kind"] == "thermo_nasa"]


@FORMATS
def test_named_single_conformer_ref_is_not_unmatched(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    single = _thermo(db_session, subject, target=CONFORMER)
    _thermo(db_session, subject, target=ENSEMBLE)

    files, manifest = _package(_post(client, fmt, reaction, subject, thermo_refs=[single.public_ref]))

    assert _written(fmt, files) == ["C2H4", "C2H6", "C2H6O1"]
    assert [g["thermo_ref"] for g in _thermo_gaps(manifest)] == [single.public_ref]


@FORMATS
def test_two_eligible_records_are_still_ambiguous_and_name_only_the_eligible(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    first, second = (_thermo(db_session, subject, target=ENSEMBLE) for _ in range(2))
    single = _thermo(db_session, subject, target=CONFORMER)

    response = _post(client, fmt, reaction, subject)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "export_selection_ambiguous"
    (ambiguous,) = response.json()["context"]["ambiguous"]
    assert sorted(ambiguous["candidate_refs"]) == sorted([first.public_ref, second.public_ref])
    assert single.public_ref not in ambiguous["candidate_refs"]


@FORMATS
def test_target_not_stated_is_left_out_with_its_code(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    thermo = _thermo(db_session, subject, target=None)

    files, manifest = _package(_post(client, fmt, reaction, subject))

    assert _written(fmt, files) == ["C2H4", "C2H6"]
    assert [(g["thermo_ref"], g["reason_code"], g["detail"]) for g in _thermo_gaps(manifest)] == [
        (thermo.public_ref, NO_TARGET, _messages()[NO_TARGET])
    ]


@FORMATS
def test_enthalpy_reference_not_stated_is_left_out_with_its_code(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    thermo = _thermo(db_session, subject, target=ENSEMBLE, reference=False)

    files, manifest = _package(_post(client, fmt, reaction, subject))

    assert _written(fmt, files) == ["C2H4", "C2H6"]
    assert [(g["thermo_ref"], g["reason_code"], g["detail"]) for g in _thermo_gaps(manifest)] == [
        (thermo.public_ref, NO_REFERENCE, _messages()[NO_REFERENCE])
    ]


@FORMATS
def test_both_missing_reports_target_code_first(client, db_session, curator, fmt):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    thermo = _thermo(db_session, subject, target=None, reference=False)

    _, manifest = _package(_post(client, fmt, reaction, subject))

    (gap,) = _thermo_gaps(manifest)
    assert gap["thermo_ref"] == thermo.public_ref
    assert gap["reason_code"] == NO_TARGET
    assert gap["detail"] == f"{_messages()[NO_TARGET]}; {_messages()[NO_REFERENCE]}"


def _refusal_world(db_session, first: list[dict], second: list[dict]):
    """``CC -> C=C`` with the thermo records each side's dicts describe (``_thermo`` keywords), and no other species."""
    a, b = _entry(db_session, "CC"), _entry(db_session, "C=C")
    for entry, records in ((a, first), (b, second)):
        for record in records:
            _thermo(db_session, entry, **record)
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[a.species], products=[b.species]),
        reactant_entries=[a],
        product_entries=[b],
    )
    row = make_kinetics(
        db_session, reaction_entry=reaction, direction="forward", a=1.0e12, a_units=ArrheniusAUnits.per_s
    )
    db_session.flush()
    set_review(
        db_session, record_type=SubmissionRecordType.kinetics, record_id=row.id, status=RecordReviewStatus.approved
    )
    return reaction


def _refusal(client, fmt: str, reaction) -> dict:
    response = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [reaction.public_ref]}})
    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "export_no_species_entry"
    return payload


@FORMATS
def test_all_species_left_out_refuses_without_naming_the_review_floor(client, db_session, curator, fmt):
    reaction = _refusal_world(db_session, [{"target": CONFORMER}], [{"target": CONFORMER}])

    payload = _refusal(client, fmt, reaction)

    assert "review floor" not in payload["detail"]
    assert "species_with_thermo_below_floor" not in payload["context"]
    assert payload["context"]["species_with_thermo_not_exportable"] == 2


@FORMATS
def test_below_floor_left_out_record_does_not_ask_for_a_lower_floor(client, db_session, curator, fmt):
    """Lowering the floor would add a record the guard drops, so the refusal must not suggest it."""
    below = {"target": CONFORMER, "status": None}
    reaction = _refusal_world(db_session, [below], [below])

    payload = _refusal(client, fmt, reaction)

    assert "review floor" not in payload["detail"]
    assert "min_review_status" not in payload["detail"]
    assert "species_with_thermo_below_floor" not in payload["context"]
    assert "species_with_thermo_not_exportable" not in payload["context"]


@FORMATS
def test_floor_and_left_out_species_are_both_named(client, db_session, curator, fmt):
    """One species is emptied by the guard, the other has an ensemble record only below the floor."""
    reaction = _refusal_world(db_session, [{"target": CONFORMER}], [{"target": ENSEMBLE, "status": None}])

    payload = _refusal(client, fmt, reaction)

    assert "review floor" in payload["detail"]
    assert payload["context"]["species_with_thermo_below_floor"] == 1
    assert payload["context"]["species_with_thermo_not_exportable"] == 1


@FORMATS
def test_left_out_species_with_an_ensemble_record_below_the_floor_asks_for_a_lower_floor(
    client, db_session, curator, fmt
):
    """A guarded record above the floor and an eligible one below it: lowering the floor fixes the export."""
    both = [{"target": CONFORMER}, {"target": ENSEMBLE, "status": None}]
    reaction = _refusal_world(db_session, both, both)

    payload = _refusal(client, fmt, reaction)

    assert "Set min_review_status lower" in payload["detail"]
    assert payload["context"]["species_with_thermo_below_floor"] == 2
    assert "species_with_thermo_not_exportable" not in payload["context"]

    lowered = client.post(
        f"{EXPORT}/{fmt}",
        json={"seed": {"reaction_refs": [reaction.public_ref]}, "min_review_status": "not_reviewed"},
    )
    assert lowered.status_code == 200, lowered.text


def test_formats_report_identical_thermo_gaps(client, db_session, curator):
    reaction = _base_world(db_session)
    subject = _entry(db_session, "CCO")
    _thermo(db_session, subject, target=CONFORMER)
    _thermo(db_session, subject, target=ENSEMBLE)
    other = _entry(db_session, "CCC")
    _thermo(db_session, other, target=None)

    seed = {"reaction_refs": [reaction.public_ref], "species_refs": [subject.public_ref, other.public_ref]}
    gaps = {}
    for fmt in ("chemkin", "cantera"):
        _, manifest = _package(client.post(f"{EXPORT}/{fmt}", json={"seed": seed}))
        gaps[fmt] = sorted((g["ref"], g["thermo_ref"], g["reason_code"], g["detail"]) for g in _thermo_gaps(manifest))

    assert gaps["chemkin"] == gaps["cantera"]
    assert {code for _, _, code, _ in gaps["chemkin"]} == {SINGLE, NO_TARGET}


_THERM_DAT = (
    "! TCKDB data license of the records in this file: CC-BY-4.0 (2 records).\n"
    "THERMO ALL\n   300.000  1000.000  5000.000\n"
    "! C2H6  SMILES=CC  MULT=1  ref=spc_REF\n"
    "C2H6                    C   2H   6          G   200.000  6000.000 1000.00      1\n"
    " 3.20000000E+00 0.00000000E+00 0.00000000E+00 0.00000000E+00 0.00000000E+00    2\n"
    "-9.50000000E+02 5.00000000E+00 3.50000000E+00 0.00000000E+00 0.00000000E+00    3\n"
    " 0.00000000E+00 0.00000000E+00-1.00000000E+03 4.00000000E+00                   4\n"
    "! C2H4  SMILES=C=C  MULT=1  ref=spc_REF\n"
    "C2H4                    C   2H   4          G   200.000  6000.000 1000.00      1\n"
    " 3.20000000E+00 0.00000000E+00 0.00000000E+00 0.00000000E+00 0.00000000E+00    2\n"
    "-9.50000000E+02 5.00000000E+00 3.50000000E+00 0.00000000E+00 0.00000000E+00    3\n"
    " 0.00000000E+00 0.00000000E+00-1.00000000E+03 4.00000000E+00                   4\n"
    "END\n"
)
_CHEM_INP = (
    "! TCKDB data license of the records in this file: CC-BY-4.0 (1 record).\n"
    "ELEMENTS\nC H\nEND\n\nSPECIES\n"
    "C2H6   ! SMILES=CC  MULT=1 ref=spc_REF\n"
    "C2H4   ! SMILES=C=C  MULT=1 ref=spc_REF\n"
    "END\n\nREACTIONS CAL/MOLE MOLES\n"
    "C2H6 <=> C2H4   1.00000000E+12 2.10000000E+00 3.68068834E+03\n"
    "END\n"
)
_MECHANISM_YAML = (
    "generator: TCKDB\n"
    "units: {length: cm, time: s, quantity: mol, activation-energy: cal/mol}\n"
    "description: |\n  TCKDB data license of the records in this file: CC-BY-4.0 (3 records).\n\n"
    "phases:\n- name: gas\n  thermo: ideal-gas\n  elements: [C, H]\n"
    '  species: ["C2H6", "C2H4"]\n  kinetics: gas\n  reactions: all\n'
    "  state: {T: 300.0, P: 1.0 atm}\n\n"
    "species:\n"
    '- name: "C2H6"\n  composition: {C: 2, H: 6}\n  thermo:\n    model: NASA7\n'
    "    temperature-ranges: [200.0, 1000.0, 6000.0]\n    data:\n"
    "    - [3.5, 0.0, 0.0, 0.0, 0.0, -1000.0, 4.0]\n    - [3.2, 0.0, 0.0, 0.0, 0.0, -950.0, 5.0]\n"
    '  note: "SMILES=CC  MULT=1 ref=spc_REF"\n'
    '- name: "C2H4"\n  composition: {C: 2, H: 4}\n  thermo:\n    model: NASA7\n'
    "    temperature-ranges: [200.0, 1000.0, 6000.0]\n    data:\n"
    "    - [3.5, 0.0, 0.0, 0.0, 0.0, -1000.0, 4.0]\n    - [3.2, 0.0, 0.0, 0.0, 0.0, -950.0, 5.0]\n"
    '  note: "SMILES=C=C  MULT=1 ref=spc_REF"\n\n'
    "reactions:\n"
    '- equation: "C2H6 <=> C2H4"\n  type: elementary\n'
    "  rate-constant: {A: 1000000000000.0, b: 2.1, Ea: 3680.6883365200765}\n"
    '  note: "ref=rxe_REF kinetics=kin_REF tmin_k=300.0 tmax_k=2000.0"\n'
)


def _normalised(text: str) -> str:
    return re.sub(r"\b(spc|rxe|kin)_[a-z0-9]+", r"\1_REF", text)


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("chemkin", {"therm.dat": _THERM_DAT, "chem.inp": _CHEM_INP}),
        ("cantera", {"mechanism.yaml": _MECHANISM_YAML}),
    ],
)
def test_ensemble_record_bytes_match_base(client, db_session, curator, fmt, expected):
    reaction = _base_world(db_session)

    files, manifest = _package(client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [reaction.public_ref]}}))

    assert {name: _normalised(text) for name, text in files.items()} == expected
    assert manifest["gaps"] == []

"""Both mechanism routes on the records a mechanism file cannot hold as stored: what each writes, withholds and lists."""

from __future__ import annotations

import io
import json
import math
import re
import zipfile
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import text

from app.chemistry.network_kinetics_eval import evaluate_chebyshev
from app.db.models.common import (
    ArrheniusAUnits,
    KineticsModelKind,
    RecordReviewStatus,
    SubmissionRecordType,
    ThermoTargetKind,
)
from app.services.scientific_read.cantera_serialize import validate_cantera_mechanism
from app.services.scientific_read.chemkin_serialize import validate_chemkin_mechanism
from tests.services.scientific_read._cantera_support import load_chemkin, load_yaml
from tests.services.scientific_read._factories import (
    attach_kinetics_chebyshev,
    attach_kinetics_falloff,
    attach_kinetics_third_body_efficiency,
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
FORMATS = pytest.mark.parametrize("fmt", ["chemkin", "cantera"])
AVOGADRO = 6.02214076e23


def _approve(db_session, record_type, row):
    set_review(db_session, record_type=record_type, record_id=row.id, status=RecordReviewStatus.approved)


def _species(db_session, smiles: str, *, charge: int = 0, thermo: bool = True, transport: bool = False):
    """A species entry, by default with an approved NASA-7 thermo record of the gas at 1 atm."""
    entry = make_species_entry(
        db_session, make_species(db_session, smiles=smiles, charge=charge, inchi_key=next_inchi_key("MF"))
    )
    if thermo:
        row = make_thermo_scalar(db_session, species_entry=entry)
        row.phase, row.reference_pressure_bar = "gas", 1.01325
        row.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
        attach_thermo_nasa(db_session, thermo=row)
        _approve(db_session, SubmissionRecordType.thermo, row)
    if transport:
        _approve(db_session, SubmissionRecordType.transport, make_transport(db_session, species_entry=entry))
    return entry


def _rate(db_session, reactants, products, *, attach=None, **kinetics):
    """A reaction entry with one approved forward rate; A is in cm3/mol/s unless stated.

    ``attach`` adds the rate's child rows; it runs before the approval, after which the record cannot change.
    """
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(
            db_session, reactants=[e.species for e in reactants], products=[e.species for e in products]
        ),
        reactant_entries=list(reactants),
        product_entries=list(products),
    )
    kinetics.setdefault("a", 1.0e12)
    kinetics.setdefault("a_units", ArrheniusAUnits.cm3_mol_s)
    kinetics.setdefault("n", 0.5)
    kinetics.setdefault("ea_kj_mol", 10.0)
    row = make_kinetics(db_session, reaction_entry=entry, direction="forward", **kinetics)
    row.reversible = True  # stated, so the manifest holds no ``kinetics_reversible`` gap
    db_session.flush()
    if attach is not None:
        attach(row)
        db_session.flush()
    _approve(db_session, SubmissionRecordType.kinetics, row)
    return entry, row


def _post(client, fmt: str, reactions=(), species=(), **body):
    seed = {"reaction_refs": [r.public_ref for r in reactions], "species_refs": [s.public_ref for s in species]}
    return client.post(f"{EXPORT}/{fmt}", json={"seed": {k: v for k, v in seed.items() if v}, **body})


def _package(response) -> tuple[dict[str, str], dict]:
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    files = {name: archive.read(name).decode() for name in archive.namelist() if name != "manifest.json"}
    # Every package a route returns loads.
    if "chem.inp" in files:
        validate_chemkin_mechanism(files)
    else:
        validate_cantera_mechanism(files)
    return files, json.loads(archive.read("manifest.json"))


def _reaction_section(files: dict[str, str]) -> list[str]:
    lines = files["chem.inp"].splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("REACTIONS"))
    return lines[start:]


def _declared_species(files: dict[str, str]) -> list[str]:
    lines = files["chem.inp"].splitlines()
    start, end = lines.index("SPECIES"), lines.index("END", lines.index("SPECIES"))
    return [line.split()[0] for line in lines[start + 1 : end]]


_AUXILIARY = {"LOW", "TROE", "SRI", "PLOG", "TCHEB", "PCHEB", "CHEB"}


def _names_before_a_slash(files: dict[str, str]) -> set[str]:
    """Every token written as ``<name>/<value>/`` in the reactions: the colliders of the efficiency lines."""
    names = set()
    for line in _reaction_section(files)[1:]:
        if line.split() and line.split()[0] in _AUXILIARY:
            continue
        names.update(re.findall(r"(\S+)/[^/\s]+/", line))
    return names


def _gaps(manifest: dict, kind: str) -> list[tuple[str, str]]:
    return [(g["ref"], g["detail"]) for g in manifest["gaps"] if g["kind"] == kind]


@pytest.fixture
def curator(login_as, _api_curator_user):
    login_as(_api_curator_user)


def _recombination(db_session, *, efficiencies=(), falloff=None, **kinetics):
    """``H + O2 -> HO2`` over H, O2, HO2 and N2; returns the four entries, the reaction and its rate.

    ``efficiencies`` are ``(index into the four entries, efficiency)``; ``falloff`` is the low-pressure block.
    """
    species = tuple(_species(db_session, s) for s in ("[H]", "[O][O]", "[O]O", "N#N"))

    def attach(row):
        if falloff is not None:
            attach_kinetics_falloff(db_session, kinetics=row, **falloff)
        for index, efficiency in efficiencies:
            attach_kinetics_third_body_efficiency(
                db_session, kinetics=row, collider_species=species[index].species, efficiency=efficiency
            )

    entry, row = _rate(db_session, species[:2], species[2:3], attach=attach, **kinetics)
    return species, entry, row


def _troe(db_session, *, efficiencies=(), model_kind=KineticsModelKind.troe, **falloff):
    falloff = {"low_a": 1.0e16, "troe_alpha": 0.6, "troe_t3": 100.0, "troe_t1": 1000.0, **falloff}
    return _recombination(db_session, efficiencies=efficiencies, falloff=falloff, model_kind=model_kind)


# ---------------------------------------------------------------------------
# Colliders
# ---------------------------------------------------------------------------


def test_chemkin_names_a_collider_as_the_species_block_names_it(client, db_session, curator):
    species, entry, _ = _troe(db_session, efficiencies=[(3, 2.5)])

    files, manifest = _package(_post(client, "chemkin", [entry], species))

    assert manifest["gaps"] == []
    assert "    N2/2.50000000E+00/" in _reaction_section(files)
    assert _names_before_a_slash(files) == {"N2"}
    validate_chemkin_mechanism(files)
    gas = load_chemkin(SimpleNamespace(files=files))
    assert gas.reaction(0).third_body.efficiencies == {"N2": 2.5}


@pytest.fixture
def nine_digit_ids(db_session):
    """Ids of nine digits, each table its own, so that an id in a file cannot be mistaken for a number of the science.

    A sequence is not rolled back with the test's transaction, so each is put back where it was.
    """
    tables = ("species", "species_entry", "kinetics", "reaction_entry", "chem_reaction")
    before = {t: db_session.execute(text(f"SELECT last_value, is_called FROM {t}_id_seq")).one() for t in tables}
    for offset, table in enumerate(tables):
        db_session.execute(text(f"SELECT setval('{table}_id_seq', {918273640 + 1000 * offset})"))
    yield
    for table, (last_value, is_called) in before.items():
        db_session.execute(text(f"SELECT setval('{table}_id_seq', {last_value}, {str(is_called).lower()})"))


@FORMATS
def test_no_database_id_is_written_to_a_mechanism_file(client, db_session, curator, nine_digit_ids, fmt):
    species, entry, row = _troe(db_session, efficiencies=[(3, 2.5), (1, 0.4)])
    plain, _ = _rate(db_session, [species[2]], [species[0], species[1]])

    files, manifest = _package(_post(client, fmt, [entry, plain], species))

    ids = {e.species.id for e in species} | {e.id for e in species} | {row.id, entry.id, entry.reaction_id}
    assert len(ids) == 11 and min(ids) > 918273640
    assert manifest["counts"]["reaction_lines"] == 2
    for content in files.values():
        assert [i for i in ids if str(i) in content] == []
    if fmt == "chemkin":
        assert _names_before_a_slash(files) <= set(_declared_species(files))


@FORMATS
def test_a_collider_with_no_species_in_the_file_withholds_the_rate(client, db_session, curator, fmt):
    species, entry, _ = _troe(db_session, efficiencies=[(3, 2.5)])

    files, manifest = _package(_post(client, fmt, [entry]))

    assert _gaps(manifest, "kinetics") == [(entry.public_ref, "a third-body collider has no species entry in the file")]
    assert manifest["counts"]["reaction_lines"] == 0
    assert "N2" not in "".join(files.values())


# ---------------------------------------------------------------------------
# Energy units
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "header", "unit", "ea"),
    [
        ("cal/mol", "CAL/MOLE", "cal/mol", 10000.0 / 4.184),
        ("cal/mole", "CAL/MOLE", "cal/mol", 10000.0 / 4.184),
        ("KCAL/MOL", "KCAL/MOLE", "kcal/mol", 10.0 / 4.184),
        ("kcal/mole", "KCAL/MOLE", "kcal/mol", 10.0 / 4.184),
        ("j/mol", "JOULES/MOLE", "J/mol", 10000.0),
        ("joules/mole", "JOULES/MOLE", "J/mol", 10000.0),
        ("kj/mol", "KJOULES/MOLE", "kJ/mol", 10.0),
        ("kjoules/mole", "KJOULES/MOLE", "kJ/mol", 10.0),
        ("k", "KELVINS", "K", 10000.0 / 8.314462618),
        ("Kelvins", "KELVINS", "K", 10000.0 / 8.314462618),
    ],
)
def test_the_energy_unit_named_in_the_file_is_the_unit_of_its_values(client, db_session, curator, token, header, unit, ea):
    species, entry, _ = _recombination(db_session)

    chemkin, _ = _package(_post(client, "chemkin", [entry], species, energy_units=token))
    cantera, _ = _package(_post(client, "cantera", [entry], species, energy_units=token))

    section = _reaction_section(chemkin)
    assert section[0] == f"REACTIONS {header} MOLES"
    assert float(section[1].split()[-1]) == pytest.approx(ea, rel=1e-8)
    document = yaml.safe_load(cantera["mechanism.yaml"])
    assert document["units"]["activation-energy"] == unit
    assert document["reactions"][0]["rate-constant"]["Ea"] == pytest.approx(ea, rel=1e-14)
    # The rate each file states is the stored one, whatever the unit it is stated in.
    stored = 1.0e12 * 1000.0**0.5 * math.exp(-10.0e3 / (8.314462618 * 1000.0)) * 1.0e-3
    for gas in (load_chemkin(SimpleNamespace(files=chemkin)), load_yaml(SimpleNamespace(files=cantera))):
        gas.TP = 1000.0, 101325.0
        assert gas.forward_rate_constants[0] == pytest.approx(stored, rel=1e-8)


@FORMATS
@pytest.mark.parametrize("token", ["ev", "kcal", "", "cal/mol "])
def test_an_energy_unit_the_export_does_not_know_is_refused(client, db_session, curator, fmt, token):
    species, entry, _ = _recombination(db_session)

    response = _post(client, fmt, [entry], species, energy_units=token)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "export_energy_unit_unknown"
    assert response.json()["context"] == {
        "accepted": [
            "cal/mol",
            "cal/mole",
            "j/mol",
            "joules/mole",
            "k",
            "kcal/mol",
            "kcal/mole",
            "kelvins",
            "kj/mol",
            "kjoules/mole",
        ]
    }


# ---------------------------------------------------------------------------
# Rates neither format holds as stored
# ---------------------------------------------------------------------------


@FORMATS
@pytest.mark.parametrize(
    ("falloff", "kind", "detail"),
    [
        ({"troe_t3": None}, KineticsModelKind.troe, "Troe record lacks alpha, T3 or T1"),
        ({"troe_alpha": None, "troe_t3": None, "troe_t1": None, "sri_a": 0.5}, KineticsModelKind.sri, "SRI record lacks a, b or c"),
    ],
    ids=["troe", "sri"],
)
def test_an_incomplete_broadening_block_withholds_the_rate(client, db_session, curator, fmt, falloff, kind, detail):
    species, entry, _ = _troe(db_session, model_kind=kind, **falloff)

    files, manifest = _package(_post(client, fmt, [entry], species))

    assert _gaps(manifest, "kinetics") == [(entry.public_ref, detail)]
    assert manifest["counts"]["reaction_lines"] == 0
    assert "TROE" not in "".join(files.values()) and "Troe" not in "".join(files.values())


@FORMATS
def test_efficiencies_on_a_rate_with_no_third_body_withhold_it(client, db_session, curator, fmt):
    species, entry, _ = _recombination(db_session, efficiencies=[(3, 2.5)])

    _, manifest = _package(_post(client, fmt, [entry], species))

    assert _gaps(manifest, "kinetics") == [
        (entry.public_ref, "collider efficiencies on a rate with no third body cannot be written to a mechanism file")
    ]
    assert manifest["counts"]["reaction_lines"] == 0


def _chebyshev(db_session, a_units):
    h, n2 = _species(db_session, "[H]"), _species(db_session, "N#N")
    h2, n = _species(db_session, "[H][H]"), _species(db_session, "[N]")
    nh = _species(db_session, "[NH]")
    coefficients = [[8.0, 0.5], [-1.0, 0.1], [0.2, -0.05]]

    def attach(row):
        attach_kinetics_chebyshev(
            db_session,
            kinetics=row,
            n_temperature=3,
            n_pressure=2,
            coefficients=coefficients,
            tmin_k=300.0,
            tmax_k=2000.0,
            pmin_bar=0.01,
            pmax_bar=100.0,
        )

    entry, _ = _rate(
        db_session,
        [h, nh],
        [h2, n],
        attach=attach,
        model_kind=KineticsModelKind.chebyshev,
        a=None,
        n=None,
        ea_kj_mol=None,
        a_units=a_units,
    )
    return [h, nh, h2, n, n2], entry, coefficients


@FORMATS
def test_chebyshev_coefficients_in_molecule_units_are_converted(client, db_session, curator, fmt):
    species, entry, coefficients = _chebyshev(db_session, ArrheniusAUnits.cm3_molecule_s)

    files, manifest = _package(_post(client, fmt, [entry], species))

    assert manifest["gaps"] == []
    export = SimpleNamespace(files=files)
    gas = load_chemkin(export) if fmt == "chemkin" else load_yaml(export)
    shifted = coefficients[0][0] + math.log10(AVOGADRO)
    if fmt == "cantera":
        assert yaml.safe_load(files["mechanism.yaml"])["reactions"][0]["data"][0] == [shifted, 0.5]
    else:
        assert f"CHEB / 3 2 {shifted:.16E} 5.0000000000000000E-01" in files["chem.inp"]
    for temperature, pressure_bar in ((400.0, 0.05), (900.0, 1.0), (1800.0, 50.0)):
        gas.TP = temperature, pressure_bar * 1.0e5
        stored = evaluate_chebyshev(
            temperature,
            pressure_bar,
            coefficients=coefficients,
            tmin_k=300.0,
            tmax_k=2000.0,
            pmin_bar=0.01,
            pmax_bar=100.0,
        ).k
        # cm3/molecule/s to cm3/mol/s, then to Cantera's m3/kmol/s.
        assert gas.forward_rate_constants[0] == pytest.approx(stored * AVOGADRO * 1.0e-3, rel=1e-7)


def test_a_value_with_no_stored_unit_is_listed_by_both_formats(client, db_session, curator):
    species, entry, _ = _chebyshev(db_session, None)
    plain, _ = _rate(db_session, [species[2], species[3]], [species[0], species[1]], a_units=None)

    _, chemkin = _package(_post(client, "chemkin", [entry, plain], species))
    _, cantera = _package(_post(client, "cantera", [entry, plain], species))

    assumed = [
        (entry.public_ref, "Chebyshev coefficient units not recorded: written as mol, cm, s values"),
        (plain.public_ref, "A units not recorded: written as the mol, cm, s value"),
    ]
    assert sorted(_gaps(chemkin, "kinetics_units_assumed")) == sorted(assumed)
    assert sorted(_gaps(cantera, "kinetics_units_assumed")) == sorted(assumed)
    assert chemkin["counts"]["gaps"] == cantera["counts"]["gaps"] == 2
    assert chemkin["counts"]["gaps_by_kind"] == cantera["counts"]["gaps_by_kind"] == {"kinetics_units_assumed": 2}
    assert chemkin["counts"]["reaction_lines"] == cantera["counts"]["reaction_lines"] == 2


# ---------------------------------------------------------------------------
# Species
# ---------------------------------------------------------------------------


@FORMATS
def test_a_species_with_no_thermo_is_left_out_with_its_reactions_and_its_transport(client, db_session, curator, fmt):
    h, o2, ho2 = (_species(db_session, s, transport=True) for s in ("[H]", "[O][O]", "[O]O"))
    bare = _species(db_session, "OO", thermo=False, transport=True)
    kept, _ = _rate(db_session, [h, o2], [ho2])
    dropped, _ = _rate(db_session, [ho2, ho2], [bare, o2])

    files, manifest = _package(_post(client, fmt, [kept, dropped]))

    assert _gaps(manifest, "thermo") + _gaps(manifest, "thermo_nasa") == [
        (bare.public_ref, "no qualifying thermo record at or above min_review_status"),
        (bare.public_ref, "no thermo record"),
    ]
    assert _gaps(manifest, "kinetics") == [
        (dropped.public_ref, "a participant has no species entry in the file (see its composition or thermo gap)")
    ]
    assert (
        bare.public_ref,
        "no species entry to carry the transport record (see its composition or thermo gap)",
    ) in _gaps(manifest, "transport")
    assert manifest["counts"]["reaction_lines"] == 1
    assert "H2O2" not in "".join(files.values())
    if fmt == "chemkin":
        assert _declared_species(files) == ["H1", "O2", "H1O2"]
        validate_chemkin_mechanism(files)
    else:
        validate_cantera_mechanism(files)


def test_chemkin_refuses_the_public_ref_naming_policy_and_cantera_takes_it(client, db_session, curator):
    species, entry, _ = _recombination(db_session)

    refused = _post(client, "chemkin", [entry], species, naming_policy="public_ref")
    files, manifest = _package(_post(client, "cantera", [entry], species, naming_policy="public_ref"))

    assert refused.status_code == 422, refused.text
    assert refused.json() == {
        "code": "export_chemkin_naming_policy_unsupported",
        "detail": (
            "A CHEMKIN species name is limited to 18 characters and a public ref is longer. Use another "
            "naming_policy, or the Cantera YAML export."
        ),
        "context": {"limit": 18, "naming_policy": "public_ref"},
    }
    assert manifest["gaps"] == []
    assert yaml.safe_load(files["mechanism.yaml"])["phases"][0]["species"] == [s.species.public_ref for s in species]


#: Formula names of 18 and of 19 characters.
NAME_OF_18 = ("OC(F)(Cl)C(N)(Br)S", "C2H4N1O1S1F1Cl1Br1")
NAME_OF_19 = ("Nc1c(O)c(S)c(F)c2c(Cl)c(Br)ccc12", "C10H6N1O1S1F1Cl1Br1")


def test_a_chemkin_species_name_of_18_characters_is_written_and_loads(client, db_session, curator):
    species, entry, _ = _recombination(db_session)
    long = _species(db_session, NAME_OF_18[0])

    files, manifest = _package(_post(client, "chemkin", [entry], [*species, long]))

    assert len(NAME_OF_18[1]) == 18
    assert manifest["gaps"] == []
    assert _declared_species(files)[-1] == NAME_OF_18[1]
    assert load_chemkin(SimpleNamespace(files=files)).species_names[-1] == NAME_OF_18[1]


def test_a_chemkin_species_name_of_19_characters_is_refused_and_cantera_writes_it(client, db_session, curator):
    species, entry, _ = _recombination(db_session)
    long = _species(db_session, NAME_OF_19[0])

    refused = _post(client, "chemkin", [entry], [*species, long])
    files, manifest = _package(_post(client, "cantera", [entry], [*species, long]))

    assert len(NAME_OF_19[1]) == 19
    assert refused.status_code == 422, refused.text
    assert refused.json() == {
        "code": "export_chemkin_species_name_too_long",
        "detail": (
            "A CHEMKIN species name is limited to 18 characters, and the name of 1 species of this export is "
            f"longer: {long.public_ref}. Leave the species out, or use the Cantera YAML export."
        ),
        "context": {"limit": 18, "species": [long.public_ref]},
    }
    assert manifest["gaps"] == []
    assert load_yaml(SimpleNamespace(files=files)).species_names[-1] == NAME_OF_19[1]


def test_a_tran_dat_is_written_only_with_a_line_for_every_species(client, db_session, curator):
    h, o2 = (_species(db_session, s, transport=True) for s in ("[H]", "[O][O]"))
    ho2 = _species(db_session, "[O]O")
    entry, _ = _rate(db_session, [h, o2], [ho2])

    files, manifest = _package(_post(client, "chemkin", [entry]))
    native_files, native = _package(_post(client, "cantera", [entry]))

    assert sorted(files) == ["chem.inp", "therm.dat"]
    assert manifest["transport_file"] == {
        "written": False,
        "reason_code": "not_every_species_has_transport",
        "reason": (
            "no tran.dat was written because a transport line could be written for 2 of 3 species, and a reader "
            "needs one for every species of the mechanism (see the transport gaps)"
        ),
    }
    missing = [(ho2.public_ref, "no transport record, and other species of the file have one")]
    assert _gaps(manifest, "transport") == _gaps(native, "transport") == missing
    assert manifest["counts"] == native["counts"]
    assert native["transport"]["written"] is True
    assert native["transport"]["reason_code"] == "not_every_species_has_transport"
    assert native_files["mechanism.yaml"].count("  transport:") == 2


@FORMATS
def test_a_file_with_no_species_is_refused(client, db_session, curator, fmt):
    a, b = _species(db_session, "CC", thermo=False), _species(db_session, "CCO", thermo=False)
    entry, _ = _rate(db_session, [a], [b])

    response = _post(client, fmt, [entry])

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "export_no_species_entry"
    assert response.json()["context"] == {"species": 2, "species_entries": 0}


@FORMATS
def test_an_ion_is_written_with_its_charge(client, db_session, curator, fmt):
    proton = _species(db_session, "[H+]", charge=1)
    hydroxide = _species(db_session, "[OH-]", charge=-1)
    water = _species(db_session, "O")
    entry, _ = _rate(db_session, [proton, hydroxide], [water])

    files, manifest = _package(_post(client, fmt, [entry]))

    assert manifest["gaps"] == []
    export = SimpleNamespace(files=files)
    gas = load_chemkin(export) if fmt == "chemkin" else load_yaml(export)
    assert {sp.name: sp.charge for sp in gas.species()} == {"H1": 1.0, "H1O1": -1.0, "H2O1": 0.0}
    assert gas.species("H1").composition == {"H": 1.0, "E": -1.0}
    assert gas.species("H1O1").composition == {"H": 1.0, "O": 1.0, "E": 1.0}
    if fmt == "chemkin":
        lines = files["chem.inp"].splitlines()
        assert lines[lines.index("ELEMENTS") + 1] == "H O E"
        cards = files["therm.dat"].splitlines()
        assert next(line for line in cards if line.startswith("H1 "))[24:44] == "H   1E  -1          "
        assert next(line for line in cards if line.startswith("H1O1 "))[24:44] == "O   1H   1E   1     "


# ---------------------------------------------------------------------------
# Records below the review floor
# ---------------------------------------------------------------------------


def _unapproved_world(db_session):
    """``CC -> CCO`` in the H_Abstraction family; its two thermo records and its rate are not approved."""
    entries = []
    for smiles in ("CC", "CCO"):
        entry = make_species_entry(db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key("RF")))
        row = make_thermo_scalar(db_session, species_entry=entry)
        row.phase, row.reference_pressure_bar = "gas", 1.01325
        row.thermodynamic_target_kind = ThermoTargetKind.equilibrium_ensemble
        attach_thermo_nasa(db_session, thermo=row)
        entries.append(entry)
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(
            db_session, reactants=[entries[0].species], products=[entries[1].species]
        ),
        reactant_entries=entries[:1],
        product_entries=entries[1:],
    )
    reaction.reaction_family_id = db_session.scalar(
        text("SELECT id FROM reaction_family WHERE name = 'H_Abstraction'")
    )
    make_kinetics(db_session, reaction_entry=reaction, direction="forward", a=1.0e12, a_units=ArrheniusAUnits.per_s)
    db_session.flush()
    return entries, reaction


_SEEDS = {
    "reaction_refs": lambda entries, reaction: {"reaction_refs": [reaction.public_ref]},
    "species_refs": lambda entries, reaction: {"species_refs": [entry.public_ref for entry in entries]},
    "reaction_family": lambda entries, reaction: {"reaction_family": "H_Abstraction"},
    "all_reactions": lambda entries, reaction: {"all_reactions": True},
}


@FORMATS
@pytest.mark.parametrize("seed", sorted(_SEEDS))
def test_an_export_emptied_by_the_review_floor_says_so_and_names_the_parameter(client, db_session, curator, fmt, seed):
    entries, reaction = _unapproved_world(db_session)
    body = {"seed": _SEEDS[seed](entries, reaction)}

    refused = client.post(f"{EXPORT}/{fmt}", json=body)

    assert refused.status_code == 422, refused.text
    payload = refused.json()
    assert payload["code"] == "export_no_species_entry"
    assert payload["detail"] == (
        "This export would hold no species: 2 of its 2 species have a thermo record, but none at or above the "
        "review floor 'approved'. Set min_review_status lower to include records below it."
    )
    assert payload["context"] == {
        "species": 2,
        "species_entries": 0,
        "min_review_status": "approved",
        "species_with_thermo_below_floor": 2,
    }

    lowered = client.post(f"{EXPORT}/{fmt}", json={**body, "min_review_status": "not_reviewed"})
    assert lowered.status_code == 200, lowered.text


@FORMATS
def test_an_export_with_no_thermo_at_any_floor_does_not_blame_the_floor(client, db_session, curator, fmt):
    entry, _ = _rate(
        db_session, [_species(db_session, "CC", thermo=False)], [_species(db_session, "CCO", thermo=False)]
    )

    refused = client.post(f"{EXPORT}/{fmt}", json={"seed": {"reaction_refs": [entry.public_ref]}})

    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "export_no_species_entry"
    assert "min_review_status" not in refused.json()["detail"]
    assert refused.json()["context"] == {"species": 2, "species_entries": 0}

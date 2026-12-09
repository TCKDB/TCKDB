"""Every bulk export states the licence of each record it writes, and carries the notice an ORCA-derived record needs.

One mechanism is built twice: once with ORCA behind one species' thermo and transport and behind the reaction's
kinetics, once with every record in another program. The first must read non-commercial on every surface and carry
the notice text; the second must read the default and carry no notice, so a surface that labels everything passes
neither half.
"""

from __future__ import annotations

import json

import pytest
import yaml
from sqlalchemy import select

from app.db.models.common import CalculationType, KineticsCalculationRole, SubmissionRecordType
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.thermo import Thermo
from app.services.data_license import DEFAULT_DATA_LICENSE, NC_LICENSE, ORCA_NOTICE_KEY, ORCA_NOTICE_TEXT
from app.services.scientific_read.cantera_serialize import CANTERA_FILE, serialize_cantera, validate_cantera_mechanism
from app.services.scientific_read.chemkin_serialize import (
    ChemkinOptions,
    serialize_chemkin,
    validate_chemkin_mechanism,
)
from app.services.scientific_read.export import SeedSelection, build_export_record_set, iter_export_ndjson
from tests.services._orca_world import release_of
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_transport,
)
from tests.services.scientific_read.test_export import _approve, _build_one_reaction

ORCA_BLOCK = {"identifier": NC_LICENSE, "notice_key": ORCA_NOTICE_KEY, "derived_from_programs": ["ORCA"]}
PLAIN_BLOCK = {"identifier": DEFAULT_DATA_LICENSE, "notice_key": None, "derived_from_programs": []}


def _flat(text: str) -> str:
    return " ".join(text.split())


def _mechanism(session, program: str):
    """A + B <=> C. Species A's thermo and transport and the reaction's kinetics ran in ``program``; the rest in Gaussian."""
    entry, (e_a, e_b, e_c), kin = _build_one_reaction(session)
    chosen, other = release_of(session, program), release_of(session, "Gaussian")

    def calc(species_entry, release):
        return make_calculation(
            session, type=CalculationType.sp, species_entry_id=species_entry.id, software_release_id=release.id
        )

    thermo_a = session.scalar(select(Thermo).where(Thermo.species_entry_id == e_a.id))
    attach_thermo_source_calculation(session, thermo=thermo_a, calculation=calc(e_a, chosen))
    for species_entry in (e_a, e_b, e_c):
        transport = make_transport(session, species_entry=species_entry)
        _approve(session, SubmissionRecordType.transport, transport.id)
        attach_transport_source_calculation(
            session, transport=transport, calculation=calc(species_entry, chosen if species_entry is e_a else other)
        )
    session.add(
        KineticsSourceCalculation(kinetics_id=kin.id, calculation_id=calc(e_a, chosen).id, role=KineticsCalculationRole.freq)
    )
    session.flush()
    return entry, e_a


def _blocks(record: dict) -> list[dict]:
    return [r["license"] for r in (*record.get("thermos", []), *record.get("transports", []), *record.get("kinetics", []))]


# ---------------------------------------------------------------------------
# NDJSON export
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("program", ["ORCA", "Gaussian"])
def test_ndjson_stream_labels_every_record(db_session, program):
    entry, e_a = _mechanism(db_session, program)
    parsed = [json.loads(line) for line in iter_export_ndjson(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))]
    header, summary = parsed[0], parsed[-1]
    species = {p["species_entry_ref"]: p for p in parsed if p["record_type"] == "species"}
    (reaction,) = [p for p in parsed if p["record_type"] == "reaction"]
    expected = ORCA_BLOCK if program == "ORCA" else PLAIN_BLOCK
    (a_thermo,) = species[e_a.public_ref]["thermos"]
    (a_transport,) = species[e_a.public_ref]["transports"]
    assert a_thermo["license"] == a_transport["license"] == reaction["kinetics"][0]["license"] == expected
    others = [r for ref, s in species.items() if ref != e_a.public_ref for r in (*s["thermos"], *s["transports"])]
    assert len(others) == 4 and all(r["license"] == PLAIN_BLOCK for r in others)
    notices = {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT} if program == "ORCA" else {}
    assert header["license_notices"] == notices
    assert summary["license_notices"] == notices
    counts = {DEFAULT_DATA_LICENSE: 4, NC_LICENSE: 3} if program == "ORCA" else {DEFAULT_DATA_LICENSE: 7}
    assert summary["license_counts"] == counts


def test_the_record_set_manifest_states_the_licences_of_what_it_holds(db_session):
    entry, _ = _mechanism(db_session, "ORCA")
    manifest = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])).manifest()
    assert manifest["license_notices"] == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    assert manifest["license_counts"] == {DEFAULT_DATA_LICENSE: 4, NC_LICENSE: 3}


def test_the_stream_costs_two_licence_statements_at_most(db_session):
    """One pass over the seed answers every record; the stream does not ask per record."""
    from sqlalchemy import event

    entry, _ = _mechanism(db_session, "ORCA")
    seen: list[str] = []
    bind = db_session.get_bind()
    listener = lambda conn, cursor, statement, *_: seen.append(statement)  # noqa: E731
    event.listen(bind, "before_cursor_execute", listener)
    try:
        list(iter_export_ndjson(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref])))
    finally:
        event.remove(bind, "before_cursor_execute", listener)
    assert sum("WITH RECURSIVE roots" in s for s in seen) == 1


# ---------------------------------------------------------------------------
# CHEMKIN
# ---------------------------------------------------------------------------


def _comment_block(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if not line.startswith("!"):
            break
        lines.append(line[1:].strip())
    return _flat(" ".join(lines))


@pytest.mark.parametrize("name", ["chem.inp", "therm.dat", "tran.dat"])
def test_chemkin_files_open_with_the_notice(db_session, name):
    entry, _ = _mechanism(db_session, "ORCA")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    text = serialize_chemkin(rs, options=ChemkinOptions()).files[name]
    block = _comment_block(text)
    assert _flat(ORCA_NOTICE_TEXT) in block
    assert NC_LICENSE in block and DEFAULT_DATA_LICENSE in block
    assert all(len(line) <= 80 for line in text.splitlines() if line.startswith("!") and "ref=" not in line)


def test_chemkin_marks_each_orca_derived_record_and_no_other(db_session):
    entry, e_a = _mechanism(db_session, "ORCA")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    files = serialize_chemkin(rs, options=ChemkinOptions()).files
    for name in ("therm.dat", "tran.dat"):
        marked = [line for line in files[name].splitlines() if f"license={NC_LICENSE}" in line]
        assert len(marked) == 1 and e_a.species.public_ref in marked[0], name
    assert sum(f"license={NC_LICENSE}" in line for line in files["chem.inp"].splitlines()) == 1


def test_chemkin_without_orca_carries_no_notice_and_names_the_default(db_session):
    entry, _ = _mechanism(db_session, "Gaussian")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    for name, text in serialize_chemkin(rs, options=ChemkinOptions()).files.items():
        assert "ORCA" not in text and NC_LICENSE not in text, name
        assert DEFAULT_DATA_LICENSE in _comment_block(text), name


def test_a_chemkin_mechanism_with_the_notice_still_loads(db_session):
    entry, _ = _mechanism(db_session, "ORCA")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    validate_chemkin_mechanism(serialize_chemkin(rs, options=ChemkinOptions()).files)


def test_the_chemkin_result_reports_the_licences_it_wrote(db_session):
    entry, _ = _mechanism(db_session, "ORCA")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    result = serialize_chemkin(rs, options=ChemkinOptions())
    assert result.license_notices == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    assert result.license_counts == {DEFAULT_DATA_LICENSE: 4, NC_LICENSE: 3}


# ---------------------------------------------------------------------------
# Cantera
# ---------------------------------------------------------------------------


def test_cantera_yaml_describes_the_licences_and_carries_the_notice(db_session):
    entry, _ = _mechanism(db_session, "ORCA")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    result = serialize_cantera(rs)
    document = yaml.safe_load(result.files[CANTERA_FILE])
    assert _flat(ORCA_NOTICE_TEXT) in _flat(document["description"])
    assert NC_LICENSE in document["description"]
    assert result.license_notices == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}
    validate_cantera_mechanism(result.files)


def test_cantera_yaml_without_orca_has_no_notice(db_session):
    entry, _ = _mechanism(db_session, "Gaussian")
    rs = build_export_record_set(db_session, seed=SeedSelection(reaction_refs=[entry.public_ref]))
    text = serialize_cantera(rs).files[CANTERA_FILE]
    assert "ORCA" not in text and NC_LICENSE not in text
    assert DEFAULT_DATA_LICENSE in yaml.safe_load(text)["description"]

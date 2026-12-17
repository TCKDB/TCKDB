"""The reference_enthalpy tool: one operator-supplied reference value, compared in Python with a species' thermo records.

The table is a synthetic CSV the test writes, with made-up values. No row of any real reference table is used here.
"""

from __future__ import annotations

import json
import os

import pytest

from app.db.models.common import (
    EnthalpyReferenceKind,
    PhaseKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.services.machine_review.agent import reference_table
from app.services.machine_review.agent.reference_enthalpy import reference_enthalpy_payload, reference_enthalpy_targets
from app.services.machine_review.agent.reference_table import HEADER, load_reference_table
from app.services.machine_review.agent.tools import REFERENCE_PREFETCH_LIMIT, TOOL_RESULT_MAX_BYTES, ToolRegistry
from tests._ci_dependency import require_module
from tests.services.scientific_read._factories import (
    attach_thermo_nasa,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    set_review,
)

SOURCE = "TEST-TABLE ver. 0.0"

# (name, formula, smiles, dfh_298k, uncertainty). Every value is made up for this test.
ROWS = [
    ("cyclopropane test", "C3H6 (g)", "C1CC1", "10.5", "2.0"),
    ("cyclopropane test", "C3H6 (cr)", "C1CC1", "-999.5", "1.0"),
    ("cyclopropyl test", "C3H5 (g)", "[CH]1CC1", "20.25", "0.5"),
    ("hydrogen test", "H2 (g)", "[H][H]", "0.0", "exact"),
    ("deuterium test", "D2 (g)", "[2H][2H]", "1.75", "0.1"),
    ("dioxygen test", "O2 (g, triplet)", "O=O", "11.25", "0.3"),
    ("dioxygen test", "O2 (g, singlet)", "O=O", "22.5", "0.4"),
    ("dioxygen test", "O2 (g)", "O=O", "33.75", "0.5"),
    ("twin test", "C2H6 (g)", "CC", "111.5", "1.0"),
    ("twin test", "C2H6 (g, gauche)", "CC", "222.5", "1.0"),
    ("hydrogen test", "H2 (g, ortho)", "[H][H]", "3.5", "0.1"),
    ("hydrogen test", "H2 (g, para)", "[H][H]", "4.5", "0.1"),
    ("cis test", "C4H8 (g, cis)", "C/C=C\\C", "77.5", "1.0"),
    ("ion test", "OH- (g)", "[OH-]", "-140.5", "0.2"),
    ("carbon atom test", "C (g)", "[C]", "716.5", "0.1"),
    ("ortho xylene test", "C8H10 (g, ortho)", "Cc1ccccc1C", "88.5", "0.1"),
    ("para xylene test", "C8H10 (g, para)", "Cc1ccc(C)cc1", "99.5", "0.1"),
    ("nuclear spin test", "CH4 (g)", "C", "5.5", "0.1"),
    ("nuclear spin test", "CH4 (g, ortho)", "C", "6.5", "0.1"),
    ("nuclear spin test", "CH4 (g, para)", "C", "7.5", "0.1"),
    ("only spin forms test", "C2H2 (g, ortho)", "C#C", "8.5", "0.1"),
    ("only spin forms test", "C2H2 (g, para)", "C#C", "9.5", "0.1"),
    ("ring ether test", "C4H8O (g)", "C1CCOC1", "12.5", "1.0"),
    ("ring ether test", "C4H8O (g, TS)", "C1CCOC1", "133.5", "1.0"),
    ("ring ether test", "C4H8O (g, VdW complex)", "C1CCOC1", "144.5", "1.0"),
    ("complex only test", "C2H6O (g, vdW)", "CCO", "155.5", "1.0"),
    ("bare marks test", "C2H2F2 (g)", "F/C=C/F", "66.5", "1.0"),
    ("repeat test", "C4H10 (g)", "CCCC", "31.5", "1.0"),
    ("repeat test", "C4H10 (g)", "CCCC", "32.5", "1.0"),
    ("bad smiles test", "X (g)", "not_a_smiles((", "444.5", "1.0"),
    ("no smiles test", "Y (g)", "", "555.5", "1.0"),
    ("cyclopropane", "H2O (g)", "O", "666.5", "1.0"),
    ("zero uncertainty test", "C4H8 (g)", "C1CCC1", "7.5", "0.0"),
    ("bad value test", "C5H10 (g)", "C1CCCC1", "n/a", "1.0"),
    ("bad uncertainty test", "C6H12 (g)", "C1CCCCC1", "5.5", "unknown"),
    ("wrong units test", "C7H14 (g)", "C1CCCCCC1", "5.5", "1.0"),
]
UNIT_OVERRIDES = {"wrong units test": "kcal/mol"}


def write_table(path, rows=ROWS, header=HEADER):
    lines = [",".join(header)]
    for i, (name, formula, smiles, value, unc) in enumerate(rows):
        units = UNIT_OVERRIDES.get(name, "kJ/mol")
        quoted = f'"{formula}"' if "," in formula else formula
        lines.append(f"TEST-{i},{name},{quoted},{smiles},{value},{value},{unc},{units},1.0")
    path.write_text("\n".join(lines) + "\n")
    return path


@pytest.fixture
def table(tmp_path):
    loaded, reason = load_reference_table(str(write_table(tmp_path / "reference.csv")))
    assert reason is None, reason
    return loaded


def entry_for(session, smiles, multiplicity=None, **kw):
    return make_species_entry(session, make_species(session, smiles=smiles, multiplicity=multiplicity), **kw)


def thermo_for(
    session,
    entry,
    h298,
    *,
    phase=PhaseKind.gas,
    kind=EnthalpyReferenceKind.formation_298k,
    uncertainty=None,
    backed=True,
):
    thermo = make_thermo_scalar(session, species_entry=entry, h298_kj_mol=h298, backed=backed)
    thermo.phase = phase
    thermo.enthalpy_reference_kind = kind
    thermo.h298_uncertainty_kj_mol = uncertainty
    session.flush()
    return thermo


def run(session, record, table, *, record_type="thermo", offered=None):
    offered = frozenset() if offered is None else offered
    return reference_enthalpy_payload(
        session,
        record_type=record_type,
        record_id=record.id,
        offered=offered,
        table=table,
        source_label=SOURCE,
    )


def by_ref(payload):
    return {record["public_ref"]: record for record in payload["records"]}


# --- the table loader ----------------------------------------------------------------------------------------------


def test_an_unset_path_a_missing_file_and_a_wrong_header_are_each_unavailable_with_a_reason(tmp_path):
    assert load_reference_table(None) == (None, "reference_table_not_configured")
    assert load_reference_table(str(tmp_path / "absent.csv")) == (None, "reference_table_unreadable")
    wrong = tmp_path / "wrong.csv"
    wrong.write_text("a,b,c\n1,2,3\n")
    assert load_reference_table(str(wrong)) == (None, "reference_table_header_mismatch")
    assert load_reference_table(str(tmp_path)) == (None, "reference_table_unreadable")


def test_a_table_is_cached_until_the_file_changes(tmp_path):
    path = write_table(tmp_path / "cached.csv")
    first, _ = load_reference_table(str(path))
    second, _ = load_reference_table(str(path))
    assert first is second
    write_table(path, rows=ROWS[:2])
    os.utime(path, ns=(1, 2**40))
    third, _ = load_reference_table(str(path))
    assert third is not first


def test_only_gas_rows_in_kj_per_mol_with_a_readable_number_are_indexed(table):
    assert table.row_count == 25
    assert reference_table.GAS_MARKER.search("O2 (g, triplet)")
    assert not reference_table.GAS_MARKER.search("C3H6 (cr)")


# --- the tool through the registry ---------------------------------------------------------------------------------


def _registry(provider, offered=frozenset({("thermo", "1")})):
    """A registry that offers the tool: more targets than TCKDB looks up itself leaves it to the model."""
    fillers = frozenset(("thermo", str(900 + i)) for i in range(REFERENCE_PREFETCH_LIMIT + 1))
    targets = tuple(sorted(offered | fillers))
    return ToolRegistry(
        offered=offered | fillers, summaries={}, reference_enthalpy=provider, reference_enthalpy_targets=targets
    )


def test_the_tool_is_registered_and_described_only_when_a_provider_is_given_and_targets_exceed_the_prefetch():
    plain = ToolRegistry(offered=frozenset(), summaries={})
    assert [t["function"]["name"] for t in plain.schemas()] == ["get_record"]
    assert plain.known_name("reference_enthalpy") is None
    many = tuple(("thermo", str(i)) for i in range(1, 12))
    registry = ToolRegistry(
        offered=frozenset(many),
        summaries={},
        reference_enthalpy=lambda record_type, record_ref: ("ok", {}),
        reference_enthalpy_targets=many,
    )
    tool = registry.schemas()[-1]["function"]
    assert tool["name"] == "reference_enthalpy"
    assert tool["description"].isascii()
    assert registry.known_name("reference_enthalpy") == "reference_enthalpy"
    assert tool["parameters"]["required"] == ["record_type", "record_ref"]


def test_an_unconfigured_table_is_not_available_and_get_record_still_works(db_session):
    outcome = _registry(lambda t, r: ("not_available", {"error": "not_available", "reason": "reference_table_not_configured"}))
    result = outcome.execute("reference_enthalpy", json.dumps({"record_type": "thermo", "record_ref": "1"}))
    assert result.status_code == "not_available"
    assert json.loads(result.content) == {"error": "not_available", "reason": "reference_table_not_configured"}
    assert outcome.execute("get_record", json.dumps({"record_type": "thermo", "record_ref": "1"})).status_code == (
        "not_available"
    )


# --- identity ------------------------------------------------------------------------------------------------------


def test_a_closed_shell_species_matches_its_gas_row_and_not_its_crystal_row_or_a_row_named_for_it(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    thermo = thermo_for(db_session, entry, 13.5)
    status, payload = run(db_session, thermo, table)
    assert status == "ok"
    assert payload["source"] == SOURCE
    assert payload["reference"]["dfh_298k_kj_mol"] == 10.5
    assert payload["reference"]["uncertainty_kj_mol"] == 2.0
    assert payload["reference"]["temperature_k"] == 298.15
    text = json.dumps(payload)
    for other in ("-999.5", "666.5", "20.25"):
        assert other not in text


def test_a_radical_matches_its_own_row_by_multiplicity(db_session, table):
    entry = entry_for(db_session, "[CH]1CC1", multiplicity=2)
    status, payload = run(db_session, thermo_for(db_session, entry, 21.0), table)
    assert status == "ok"
    assert payload["reference"]["dfh_298k_kj_mol"] == 20.25
    # The same drawing at the wrong multiplicity is a different species and has no row.
    quartet = entry_for(db_session, "[CH]1CC1", multiplicity=4)
    status, payload = run(db_session, thermo_for(db_session, quartet, 21.0), table)
    assert (status, payload["reason"]) == ("not_available", "no_reference_row")


def test_a_spin_word_in_the_row_sets_its_multiplicity_and_an_unqualified_row_beside_it_is_never_used(db_session, table):
    triplet = entry_for(db_session, "O=O", multiplicity=3)
    status, payload = run(db_session, thermo_for(db_session, triplet, 12.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 11.25)
    singlet = entry_for(db_session, "O=O", multiplicity=1)
    status, payload = run(db_session, thermo_for(db_session, singlet, 23.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 22.5)
    assert "33.75" not in json.dumps(payload)


def test_an_isotopologue_row_is_not_used_for_the_natural_species_and_the_reverse(db_session, table):
    natural = entry_for(db_session, "[H][H]")
    status, payload = run(db_session, thermo_for(db_session, natural, 0.5), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 0.0)
    heavy = make_species_entry(
        db_session, make_species(db_session, smiles="[H][H]"), isotope_key="[2H][2H]"
    )
    status, payload = run(db_session, thermo_for(db_session, heavy, 2.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 1.75)


def test_two_plain_rows_for_one_species_are_not_available_and_show_no_value(db_session, table):
    entry = entry_for(db_session, "CCCC")
    status, payload = run(db_session, thermo_for(db_session, entry, 100.0), table)
    assert status == "not_available"
    assert payload["reason"] == "ambiguous_reference_rows"
    assert payload["row_count"] == 2
    text = json.dumps(payload)
    assert "31.5" not in text and "32.5" not in text


def test_a_qualified_row_beside_a_plain_row_is_never_the_one_compared(db_session, table):
    entry = entry_for(db_session, "CC")
    status, payload = run(db_session, thermo_for(db_session, entry, 100.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 111.5)
    assert "222.5" not in json.dumps(payload)


def test_ortho_and_para_rows_beside_the_plain_row_do_not_make_hydrogen_ambiguous(db_session, table):
    entry = entry_for(db_session, "[H][H]")
    status, payload = run(db_session, thermo_for(db_session, entry, 0.5), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 0.0)
    text = json.dumps(payload)
    assert "3.5" not in text and "4.5" not in text


def test_an_ortho_or_para_row_with_no_sibling_is_a_positional_isomer_and_is_compared(db_session, table):
    # o- and p- forms are distinct molecules with distinct drawings: the word names the isomer, not a spin state.
    ortho = entry_for(db_session, "Cc1ccccc1C")
    status, payload = run(db_session, thermo_for(db_session, ortho, 90.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 88.5)
    assert payload["reference"]["row_qualifier"] == "ortho"
    assert "99.5" not in json.dumps(payload)
    para = entry_for(db_session, "Cc1ccc(C)cc1")
    status, payload = run(db_session, thermo_for(db_session, para, 100.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 99.5)


def test_the_unqualified_row_is_the_value_when_ortho_and_para_rows_share_its_key(db_session, table):
    entry = entry_for(db_session, "C")
    status, payload = run(db_session, thermo_for(db_session, entry, 6.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 5.5)
    text = json.dumps(payload)
    assert "6.5" not in text and "7.5" not in text


def test_ortho_and_para_rows_with_no_unqualified_row_are_not_compared(db_session, table):
    entry = entry_for(db_session, "C#C")
    status, payload = run(db_session, thermo_for(db_session, entry, 9.0), table)
    assert (status, payload["reason"]) == ("not_available", "nuclear_spin_row_not_compared")
    text = json.dumps(payload)
    assert "8.5" not in text and "9.5" not in text


def test_transition_structure_and_van_der_waals_rows_are_never_rows_of_the_species(db_session, table):
    # The plain row would be ambiguous with a kept TS row; a species with only a complex row has no row at all.
    ether = entry_for(db_session, "C1CCOC1")
    status, payload = run(db_session, thermo_for(db_session, ether, 13.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 12.5)
    text = json.dumps(payload)
    assert "133.5" not in text and "144.5" not in text
    alone = entry_for(db_session, "CCO")
    status, payload = run(db_session, thermo_for(db_session, alone, 1.0), table)
    assert (status, payload["reason"]) == ("not_available", "no_reference_row")


def test_a_stereo_row_is_not_compared_with_any_entry_of_its_species(db_session, table):
    # The identity key does not tell cis from trans, so the one cis row must not serve a trans, a cis or an unstated entry.
    for label in ("E", "Z", None):
        entry = entry_for(db_session, "C/C=C\\C") if label is None else make_species_entry(
            db_session, make_species(db_session, smiles="C/C=C\\C"), stereo_label=label
        )
        status, payload = run(db_session, thermo_for(db_session, entry, 80.0), table)
        assert (status, payload["reason"]) == ("not_available", "stereo_not_compared"), label
        assert "77.5" not in json.dumps(payload)


def test_stereo_marks_in_the_drawing_alone_exclude_a_row(db_session, table):
    # The row's qualifier says nothing about stereo; only its SMILES carries the double-bond marks.
    entry = entry_for(db_session, "F/C=C/F")
    status, payload = run(db_session, thermo_for(db_session, entry, 70.0), table)
    assert (status, payload["reason"]) == ("not_available", "stereo_not_compared")
    assert "66.5" not in json.dumps(payload)


def test_an_entry_that_states_a_configuration_is_not_compared_with_a_plain_row(db_session, table):
    stated = make_species_entry(db_session, make_species(db_session, smiles="CC"), stereo_label="E")
    status, payload = run(db_session, thermo_for(db_session, stated, 100.0), table)
    assert (status, payload["reason"]) == ("not_available", "stereo_not_compared")
    unknown = make_species_entry(db_session, make_species(db_session, smiles="CC"), stereo_label="?")
    status, payload = run(db_session, thermo_for(db_session, unknown, 100.0), table)
    assert (status, payload["reference"]["dfh_298k_kj_mol"]) == ("ok", 111.5)


def test_a_charged_species_is_not_compared_because_no_electron_convention_is_stated(db_session, table):
    entry = make_species_entry(db_session, make_species(db_session, smiles="[OH-]", charge=-1))
    status, payload = run(db_session, thermo_for(db_session, entry, -141.0), table)
    assert (status, payload["reason"]) == ("not_available", "charged_species_convention_not_stated")
    assert "-140.5" not in json.dumps(payload)


def test_a_drawing_that_reads_above_a_triplet_gives_no_row_without_a_spin_word(db_session, table):
    for multiplicity in (3, 5):
        entry = entry_for(db_session, "[C]", multiplicity=multiplicity)
        status, payload = run(db_session, thermo_for(db_session, entry, 717.0), table)
        assert (status, payload["reason"]) == ("not_available", "no_reference_row"), multiplicity


def test_the_reference_says_whether_a_spin_word_or_the_drawing_set_the_multiplicity(db_session, table):
    triplet = entry_for(db_session, "O=O", multiplicity=3)
    _, payload = run(db_session, thermo_for(db_session, triplet, 12.0), table)
    assert payload["reference"]["row_multiplicity_source"] == "qualifier"
    radical = entry_for(db_session, "[CH]1CC1", multiplicity=2)
    _, payload = run(db_session, thermo_for(db_session, radical, 21.0), table)
    assert payload["reference"]["row_multiplicity_source"] == "drawing"


def test_rows_that_cannot_be_read_are_skipped(db_session, table):
    for smiles in ("C1CCCC1", "C1CCCCC1", "C1CCCCCC1"):
        status, payload = run(db_session, thermo_for(db_session, entry_for(db_session, smiles), 1.0), table)
        assert (status, payload["reason"]) == ("not_available", "no_reference_row")


def test_only_the_one_matching_value_is_returned(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    _, payload = run(db_session, thermo_for(db_session, entry, 13.5), table)
    text = json.dumps(payload)
    for sentinel in ("22.5", "33.75", "11.25", "555.5", "444.5", "1.75"):
        assert sentinel not in text
    assert set(payload) <= {"source", "reference", "records", "truncated", "records_omitted"}


def test_an_excited_state_entry_and_a_non_molecule_are_not_compared(db_session, table):
    from app.db.models.common import MoleculeKind, SpeciesEntryStateKind

    excited = entry_for(
        db_session,
        "C1CC1",
        electronic_state_kind=SpeciesEntryStateKind.excited,
        electronic_state_label="a1",
    )
    status, payload = run(db_session, thermo_for(db_session, excited, 13.5), table)
    assert (status, payload["reason"]) == ("not_available", "excited_state_not_compared")
    pseudo = make_species_entry(db_session, make_species(db_session, smiles="LUMPED-TEST", kind=MoleculeKind.pseudo))
    status, payload = run(db_session, thermo_for(db_session, pseudo, 13.5), table)
    assert (status, payload["reason"]) == ("not_available", "species_not_comparable")


# --- the arithmetic ------------------------------------------------------------------------------------------------


def test_the_difference_is_in_kj_per_mol_and_in_units_of_the_reference_uncertainty(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    high = thermo_for(db_session, entry, 13.5)
    low = thermo_for(db_session, entry, 9.5)
    _, payload = run(db_session, high, table)
    records = by_ref(payload)
    assert records[high.public_ref]["difference_kj_mol"] == pytest.approx(3.0)
    assert records[high.public_ref]["difference_in_u"] == pytest.approx(1.5)
    assert records[low.public_ref]["difference_kj_mol"] == pytest.approx(-1.0)
    assert records[low.public_ref]["difference_in_u"] == pytest.approx(-0.5)
    assert records[high.public_ref]["h298_kj_mol"] == 13.5
    assert records[high.public_ref]["representation"] == "h298"


def test_the_reference_names_the_kind_of_its_uncertainty_only_when_the_operator_set_it(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    thermo = thermo_for(db_session, entry, 13.5)
    _, plain = run(db_session, thermo, table)
    assert "uncertainty_kind" not in plain["reference"]
    _, named = reference_enthalpy_payload(
        db_session,
        record_type="thermo",
        record_id=thermo.id,
        offered=frozenset(),
        table=table,
        source_label=SOURCE,
        uncertainty_kind="95% confidence limit",
    )
    assert named["reference"]["uncertainty_kind"] == "95% confidence limit"
    assert named["reference"]["uncertainty_kj_mol"] == 2.0


def test_the_tool_description_says_u_is_the_sources_interval_and_not_a_standard_deviation():
    registry = _registry(lambda record_type, record_ref: ("ok", {}))
    description = registry.schemas()[-1]["function"]["description"]
    assert "95% confidence limit" in description
    assert "not a number of standard deviations" in description
    assert "z-score" not in description


def test_an_exact_reference_has_no_difference_in_u_and_says_why(db_session, table):
    entry = entry_for(db_session, "[H][H]")
    thermo = thermo_for(db_session, entry, 0.5)
    _, payload = run(db_session, thermo, table)
    assert payload["reference"]["uncertainty_exact"] is True
    assert payload["reference"]["uncertainty_kj_mol"] is None
    record = by_ref(payload)[thermo.public_ref]
    assert record["difference_kj_mol"] == pytest.approx(0.5)
    assert record["difference_in_u"] is None
    assert record["u_reason"] == "reference_uncertainty_exact"


def test_a_zero_reference_uncertainty_is_treated_like_exact(db_session, table):
    entry = entry_for(db_session, "C1CCC1")
    thermo = thermo_for(db_session, entry, 9.0)
    _, payload = run(db_session, thermo, table)
    record = by_ref(payload)[thermo.public_ref]
    assert record["difference_kj_mol"] == pytest.approx(1.5)
    assert record["difference_in_u"] is None


# --- sibling records -----------------------------------------------------------------------------------------------


def test_siblings_are_listed_and_those_that_cannot_be_compared_say_why(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    reviewed = thermo_for(db_session, entry, 13.5)
    no_kind = thermo_for(db_session, entry, 12.0, kind=None)
    liquid = thermo_for(db_session, entry, 12.0, phase=PhaseKind.liquid)
    unphased = thermo_for(db_session, entry, 12.0, phase=None)
    empty = thermo_for(db_session, entry, 12.0)
    empty.h298_kj_mol = None
    db_session.flush()
    _, payload = run(db_session, reviewed, table)
    records = by_ref(payload)
    assert payload["records"][0]["public_ref"] == reviewed.public_ref
    assert records[reviewed.public_ref]["comparable"] is True
    for thermo, reason in (
        (no_kind, "enthalpy_reference_not_stated"),
        (liquid, "non_gas_phase_unsupported"),
        (unphased, "phase_not_recorded"),
        (empty, "no_h298_representation"),
    ):
        assert records[thermo.public_ref]["comparable"] is False, reason
        assert records[thermo.public_ref]["reason"] == reason
        assert "difference_kj_mol" not in records[thermo.public_ref]


def test_a_record_with_only_a_nasa_fit_is_compared_at_298_15_k(db_session, table):
    require_module("cantera", install="conda install -c conda-forge cantera=3.2.0")
    entry = entry_for(db_session, "C1CC1")
    thermo = thermo_for(db_session, entry, 0.0)
    thermo.h298_kj_mol = None
    attach_thermo_nasa(db_session, thermo=thermo)
    db_session.refresh(thermo)
    _, payload = run(db_session, thermo, table)
    record = by_ref(payload)[thermo.public_ref]
    assert record["comparable"] is True
    assert record["representation"] == "nasa7"
    assert record["difference_kj_mol"] == pytest.approx(record["h298_kj_mol"] - 10.5)


def test_hidden_siblings_never_appear_and_are_not_counted(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    reviewed = thermo_for(db_session, entry, 13.5)
    shown = thermo_for(db_session, entry, 11.0)
    hidden = []
    for status in (RecordReviewStatus.rejected, RecordReviewStatus.deprecated):
        thermo = thermo_for(db_session, entry, 99.0)
        set_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=status)
        hidden.append(thermo)
    # A record with no calculation behind it is reference tier, which a scientific read never lists.
    hidden.append(thermo_for(db_session, entry, 98.0, backed=False))
    status, payload = run(db_session, reviewed, table)
    refs = {record["public_ref"] for record in payload["records"]}
    assert {reviewed.public_ref, shown.public_ref} <= refs
    text = json.dumps(payload)
    for thermo in hidden:
        assert thermo.public_ref not in refs and thermo.public_ref not in text
    assert "records_omitted" not in payload and "truncated" not in payload


def test_siblings_withdrawn_under_the_profile_are_left_out_and_not_counted(db_session, table, monkeypatch):
    # The predicate itself is covered with the scientific read; here the withdrawn ids it returns must be dropped.
    from app.services.machine_review.agent import reference_enthalpy

    entry = entry_for(db_session, "C1CC1")
    reviewed = thermo_for(db_session, entry, 13.5)
    shown = thermo_for(db_session, entry, 11.0)
    withdrawn = thermo_for(db_session, entry, 99.0)
    seen = []

    def stub(session, record_type, ids, **_kw):
        seen.append((record_type, sorted(ids)))
        return {withdrawn.id}

    monkeypatch.setattr(reference_enthalpy, "withdrawn_under_profile", stub)
    _, payload = run(db_session, reviewed, table)
    refs = {record["public_ref"] for record in payload["records"]}
    assert seen and withdrawn.id in seen[0][1]
    assert {reviewed.public_ref, shown.public_ref} <= refs
    assert withdrawn.public_ref not in refs and withdrawn.public_ref not in json.dumps(payload)
    assert "records_omitted" not in payload and "truncated" not in payload


def test_siblings_of_another_species_entry_are_not_listed(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    other = make_species_entry(db_session, make_species(db_session, smiles="C1CC1"), isotope_key="[2H]C1CC1")
    reviewed = thermo_for(db_session, entry, 13.5)
    stranger = thermo_for(db_session, other, 14.5)
    _, payload = run(db_session, reviewed, table)
    assert stranger.public_ref not in by_ref(payload)


def test_a_species_entry_pair_lists_its_thermo_records_and_a_thermo_pair_marks_offered_ones(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    first = thermo_for(db_session, entry, 13.5)
    second = thermo_for(db_session, entry, 11.0)
    _, payload = run(
        db_session, entry, table, record_type="species_entry", offered=frozenset({("thermo", str(first.id))})
    )
    records = by_ref(payload)
    assert set(records) >= {first.public_ref, second.public_ref}
    assert records[first.public_ref]["record_type"] == "thermo"
    assert records[first.public_ref]["record_ref"] == str(first.id)
    assert "record_ref" not in records[second.public_ref] and "record_type" not in records[second.public_ref]
    assert f'"{second.id}"' not in json.dumps(records[second.public_ref])


def test_a_record_the_species_entry_lookup_cannot_find_is_not_available(db_session, table):
    class Missing:
        id = 987654321

    for record_type in ("thermo", "species_entry"):
        status, payload = run(db_session, Missing, table, record_type=record_type)
        assert (status, payload["reason"]) == ("not_available", "record_not_found")


# --- bounds --------------------------------------------------------------------------------------------------------


def test_a_result_over_the_cap_is_truncated_keeps_the_reviewed_record_first_and_says_how_many_were_cut(db_session, table):
    entry = entry_for(db_session, "C1CC1")
    reviewed = thermo_for(db_session, entry, 13.5)
    for i in range(40):
        thermo_for(db_session, entry, 14.0 + i / 10)
    status, payload = run(db_session, reviewed, table)
    registry = _registry(lambda record_type, record_ref: (status, payload), offered=frozenset({("thermo", "1")}))
    outcome = registry.execute("reference_enthalpy", json.dumps({"record_type": "thermo", "record_ref": "1"}))
    assert outcome.status_code == "truncated"
    assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    cut = json.loads(outcome.content)
    assert cut["truncated"] is True
    assert cut["records"][0]["public_ref"] == reviewed.public_ref
    assert cut["records_omitted"] == 41 - len(cut["records"])
    assert payload["records_omitted"] == 41 - len(payload["records"]) > 0
    assert cut["records_omitted"] > payload["records_omitted"]
    assert cut["reference"]["dfh_298k_kj_mol"] == 10.5 and cut["source"] == SOURCE


@pytest.mark.parametrize(
    ("path", "source", "expected"),
    [
        (None, None, False),
        ("", "", False),
        ("   ", "ATcT", False),
        ("/x/table.csv", None, False),
        ("/x/table.csv", "  ", False),
        (None, "ATcT", False),
        ("/x/table.csv", "ATcT", True),
    ],
)
def test_the_tool_is_configured_only_when_the_path_and_the_source_are_both_set(path, source, expected):
    from types import SimpleNamespace

    from app.services.machine_review.agent.reference_enthalpy import reference_enthalpy_configured

    settings_obj = SimpleNamespace(reference_enthalpy_table_path=path, reference_enthalpy_table_source=source)
    assert reference_enthalpy_configured(settings_obj) is expected


# --- the targets TCKDB looks up itself ----------------------------------------------------------------------------


def test_one_target_is_named_per_species_entry_and_a_bare_species_entry_only_when_no_thermo_of_it_is_offered(db_session):
    entry_a = entry_for(db_session, "C1CC1")
    a1, a2 = thermo_for(db_session, entry_a, 13.5), thermo_for(db_session, entry_a, 14.5)
    entry_b = entry_for(db_session, "CC")
    b1 = thermo_for(db_session, entry_b, 1.0)
    entry_c = entry_for(db_session, "O")
    entry_d = entry_for(db_session, "C")
    thermo_for(db_session, entry_d, 2.0)  # not offered
    offered = frozenset(
        {
            ("thermo", str(a2.id)),
            ("thermo", str(a1.id)),
            ("thermo", str(b1.id)),
            ("species_entry", str(entry_a.id)),
            ("species_entry", str(entry_c.id)),
            ("calculation", "1"),
            ("thermo", "not-a-number"),
            ("species_entry", "nope"),
            ("thermo", "999999999"),
        }
    )
    assert reference_enthalpy_targets(db_session, offered) == (
        ("thermo", str(min(a1.id, a2.id))),
        ("thermo", str(b1.id)),
        ("species_entry", str(entry_c.id)),
    )


def test_no_targets_without_offered_thermo_or_species_entry(db_session):
    assert reference_enthalpy_targets(db_session, frozenset()) == ()
    assert reference_enthalpy_targets(db_session, frozenset({("calculation", "1")})) == ()

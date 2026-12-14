"""The thermo, statmech and transport checklists read a returned record's calculations by the evidence rule.

Same rule as kinetics and transition states (``test_curated_trust_evidence_rule.py``): under ``curated`` the calculations a
record rests on are linked evidence, so an unreviewed one is read and a rejected or deprecated one is withheld. A
withheld one must not feed the checklist, whether it is a source link, the optimisation a source ran on, or (statmech) a
torsion scan. Under any other profile nothing is withheld.

A rejected source in a role an approval waits for takes the whole record out of curated reads, so the withheld
calculations here sit in roles that do not gate (``imported``, ``supporting_geometry``), as parents of a source, or as
torsion scans.

Every curated test also reads the same record under ``exploratory`` as a control, so a test cannot pass without
checking anything. Each test names the mutation it kills.
"""

from __future__ import annotations

import pytest

from app.db.models.calculation import CalculationDependency, CalculationGeometryValidation
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoCalculationRole,
    TransportCalculationRole,
    ValidationStatus,
)
from tests.services.scientific_read._backing import withhold_added_if_product
from tests.services.scientific_read._factories import (
    attach_statmech_source_calculation,
    attach_statmech_torsion,
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    break_custody,
    make_calculation,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
    unbacked,
)

make_statmech = unbacked(make_statmech)
make_thermo_scalar = unbacked(make_thermo_scalar)
make_transport = unbacked(make_transport)

BASE = "/api/v1/scientific"
APPROVED = RecordReviewStatus.approved
CALC = SubmissionRecordType.calculation
WITHHELD = pytest.mark.parametrize("status", [RecordReviewStatus.rejected, RecordReviewStatus.deprecated])
UNREVIEWED = pytest.mark.parametrize("status", [None, RecordReviewStatus.not_reviewed, RecordReviewStatus.under_review])
SOURCES = "source_calculations_present"
GEOMETRY = "geometry_validation_present_for_source_calculations"
SCAN = "scan_source_present_if_torsions_present"
SUPPORTING = "supporting_geometry_source_present"


def _review(db, calc, status):
    if status is not None:
        set_review(db, record_type=CALC, record_id=calc.id, status=status)


def _approve_record(db, kind, row, entry):
    set_review(db, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=APPROVED)
    set_review(db, record_type=kind, record_id=row.id, status=APPROVED)
    withhold_added_if_product(db, kind, row.id)


def _on_an_opt(db, source, *, opt_status, validated, role):
    """An optimisation that ``source`` ran on (``role`` edge), carrying a passed geometry validation unless not ``validated``."""
    opt = make_calculation(
        db, type=CalculationType.opt, species_entry_id=source.species_entry_id, lot_id=source.lot_id
    )
    db.add(CalculationDependency(parent_calculation_id=opt.id, child_calculation_id=source.id, dependency_role=role))
    if validated:
        db.add(
            CalculationGeometryValidation(
                calculation_id=opt.id, species_smiles="C", is_isomorphic=True, validation_status=ValidationStatus.passed
            )
        )
    db.flush()
    _review(db, opt, opt_status)
    return opt


# --- worlds: each returns a ``read(client, profile)`` that gives the record's trust fragment -----------------------


def _thermo_reader(entry, thermo):
    def read(client, profile=None):
        params = {"include": "trust", **({"profile": profile} if profile else {})}
        r = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo", params=params)
        assert r.status_code == 200, r.text
        [record] = [x for x in r.json()["records"] if x["thermo_ref"] == thermo.public_ref]
        return record["trust"]

    read.entry_ref = entry.public_ref
    return read


def _detail_reader(kind, row, entry):
    def read(client, profile=None):
        params = {"include": "trust", **({"profile": profile} if profile else {})}
        r = client.get(f"{BASE}/{kind}/{row.public_ref}", params=params)
        assert r.status_code == 200, r.text
        return r.json()["record"]["trust"]

    read.entry_ref = entry.public_ref
    return read


def thermo_with_source(db, *, status):
    """An approved thermo whose only own source calculation is linked as ``imported`` and has ``status``."""
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRH")))
    thermo = make_thermo_scalar(db, species_entry=entry)
    calc = make_calculation(db, type=CalculationType.sp, species_entry_id=entry.id)
    attach_thermo_source_calculation(db, thermo=thermo, calculation=calc, role=ThermoCalculationRole.imported)
    _review(db, calc, status)
    _approve_record(db, SubmissionRecordType.thermo, thermo, entry)
    return _thermo_reader(entry, thermo)


def thermo_on_opt(db, *, opt_status, validated=True):
    """An approved thermo whose single point ran on an optimisation with ``opt_status``."""
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRH")))
    thermo = make_thermo_scalar(db, species_entry=entry)
    sp = make_calculation(db, type=CalculationType.sp, species_entry_id=entry.id)
    attach_thermo_source_calculation(db, thermo=thermo, calculation=sp, role=ThermoCalculationRole.sp)
    _on_an_opt(db, sp, opt_status=opt_status, validated=validated, role=CalculationDependencyRole.single_point_on)
    _approve_record(db, SubmissionRecordType.thermo, thermo, entry)
    return _thermo_reader(entry, thermo)


def statmech_with_source(db, *, status):
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRS")))
    sm = make_statmech(db, species_entry=entry)
    calc = make_calculation(db, type=CalculationType.freq, species_entry_id=entry.id)
    attach_statmech_source_calculation(db, statmech=sm, calculation=calc, role=StatmechCalculationRole.imported)
    _review(db, calc, status)
    _approve_record(db, SubmissionRecordType.statmech, sm, entry)
    return _detail_reader("statmech", sm, entry)


def statmech_on_opt(db, *, opt_status, validated=True):
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRS")))
    sm = make_statmech(db, species_entry=entry)
    freq = make_calculation(db, type=CalculationType.freq, species_entry_id=entry.id)
    attach_statmech_source_calculation(db, statmech=sm, calculation=freq, role=StatmechCalculationRole.freq)
    _on_an_opt(db, freq, opt_status=opt_status, validated=validated, role=CalculationDependencyRole.freq_on)
    _approve_record(db, SubmissionRecordType.statmech, sm, entry)
    return _detail_reader("statmech", sm, entry)


def statmech_with_scan(db, *, status, broken_custody=False):
    """An approved statmech with one torsion whose scan calculation (its only scan evidence) has ``status``."""
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRS")))
    sm = make_statmech(db, species_entry=entry)
    scan = make_calculation(db, type=CalculationType.scan, species_entry_id=entry.id)
    attach_statmech_torsion(db, statmech=sm, source_scan_calculation=scan)
    if broken_custody:
        break_custody(db, scan)
    _review(db, scan, status)
    _approve_record(db, SubmissionRecordType.statmech, sm, entry)
    return _detail_reader("statmech", sm, entry)


def transport_with_source(db, *, status):
    """An approved transport whose only own source calculation is a ``supporting_geometry`` link with ``status``."""
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRT")))
    tr = make_transport(db, species_entry=entry)
    calc = make_calculation(db, type=CalculationType.opt, species_entry_id=entry.id)
    attach_transport_source_calculation(
        db, transport=tr, calculation=calc, role=TransportCalculationRole.supporting_geometry
    )
    _review(db, calc, status)
    _approve_record(db, SubmissionRecordType.transport, tr, entry)
    return _detail_reader("transport", tr, entry)


def transport_on_opt(db, *, opt_status, validated=True):
    entry = make_species_entry(db, make_species(db, inchi_key=next_inchi_key("TRT")))
    tr = make_transport(db, species_entry=entry)
    sp = make_calculation(db, type=CalculationType.sp, species_entry_id=entry.id)
    attach_transport_source_calculation(db, transport=tr, calculation=sp, role=TransportCalculationRole.full_transport)
    _on_an_opt(db, sp, opt_status=opt_status, validated=validated, role=CalculationDependencyRole.single_point_on)
    _approve_record(db, SubmissionRecordType.transport, tr, entry)
    return _detail_reader("transport", tr, entry)


def _checks(trust):
    return trust["evidence"]["checks"]


# (world, the check the withheld calculation feeds) per record type, for a withheld source link and a withheld parent opt.
LINK_WORLDS = [
    pytest.param(thermo_with_source, SOURCES, id="thermo"),
    pytest.param(statmech_with_source, SOURCES, id="statmech"),
    pytest.param(transport_with_source, SOURCES, id="transport"),
]
OPT_WORLDS = [
    pytest.param(thermo_on_opt, id="thermo"),
    pytest.param(statmech_on_opt, id="statmech"),
    pytest.param(transport_on_opt, id="transport"),
]


# --- a withheld source link ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(("world", "check"), LINK_WORLDS)
@WITHHELD
def test_a_checklist_leaves_out_a_withheld_source_link_under_curated(client, db_session, world, check, status):
    """Kills: the checklist counting a rejected or deprecated source calculation (the evidence rule not applied)."""
    read = world(db_session, status=status)
    assert _checks(read(client, "exploratory"))[check] == "passed"  # non-vacuous: exploratory withholds nothing
    assert _checks(read(client, "curated"))[check] == "missing"


@pytest.mark.parametrize(("world", "check"), LINK_WORLDS)
@UNREVIEWED
def test_a_checklist_reads_an_unreviewed_source_link_under_curated(client, db_session, world, check, status):
    """Kills: applying the record floor to a source link (an unreviewed calculation read as absent)."""
    read = world(db_session, status=status)
    assert _checks(read(client, "exploratory"))[check] == "passed"
    assert _checks(read(client, "curated"))[check] == "passed"


def test_transport_supporting_geometry_check_leaves_out_a_withheld_link(client, db_session):
    """Kills: the role-specific check reading a withheld link while the generic one does not."""
    read = transport_with_source(db_session, status=RecordReviewStatus.rejected)
    assert _checks(read(client, "exploratory"))[SUPPORTING] == "passed"
    assert _checks(read(client, "curated"))[SUPPORTING] == "missing"


# --- a withheld parent optimisation ---------------------------------------------------------------------------------


@pytest.mark.parametrize("world", OPT_WORLDS)
@UNREVIEWED
def test_a_source_on_an_unreviewed_opt_is_judged_on_that_opt_under_curated(client, db_session, world, status):
    """Kills: the geometry check dropping a parent optimisation the profile does not withhold."""
    read = world(db_session, opt_status=status)
    assert _checks(read(client, "exploratory"))[GEOMETRY] == "passed"
    assert _checks(read(client, "curated"))[GEOMETRY] == "passed"


@pytest.mark.parametrize("world", OPT_WORLDS)
@WITHHELD
def test_a_source_on_a_withheld_opt_is_not_judged_on_it_under_curated(client, db_session, world, status):
    """Kills: the geometry check reading the validation of a rejected or deprecated parent optimisation."""
    read = world(db_session, opt_status=status)
    assert _checks(read(client, "exploratory"))[GEOMETRY] == "passed"  # non-vacuous: exploratory withholds nothing
    assert _checks(read(client, "curated"))[GEOMETRY] == "missing"


@pytest.mark.parametrize("world", OPT_WORLDS)
@WITHHELD
def test_withholding_an_unvalidated_opt_does_not_raise_the_geometry_check(client, db_session, world, status):
    """Kills: a hidden parent turning a missing geometry check into not_applicable."""
    read = world(db_session, opt_status=status, validated=False)
    assert _checks(read(client, "exploratory"))[GEOMETRY] == "missing"
    assert _checks(read(client, "curated"))[GEOMETRY] == "missing"


# --- statmech: a withheld torsion scan ------------------------------------------------------------------------------


@WITHHELD
def test_a_statmech_checklist_leaves_out_a_withheld_torsion_scan_under_curated(client, db_session, status):
    """Kills: the scan check reading the scan calculation of a torsion the profile withholds."""
    read = statmech_with_scan(db_session, status=status)
    assert _checks(read(client, "exploratory"))[SCAN] == "passed"  # non-vacuous: the torsion cites a scan
    assert _checks(read(client, "curated"))[SCAN] == "missing"


@UNREVIEWED
def test_a_statmech_checklist_reads_an_unreviewed_torsion_scan_under_curated(client, db_session, status):
    """Kills: applying the record floor to a torsion scan."""
    read = statmech_with_scan(db_session, status=status)
    assert _checks(read(client, "exploratory"))[SCAN] == "passed"
    assert _checks(read(client, "curated"))[SCAN] == "passed"


def test_a_withheld_torsion_scan_with_broken_custody_does_not_hard_fail_the_curated_statmech(client, db_session):
    """Kills: the hard-fail detector reading a withheld scan (the curated label drawn from a calculation not shown)."""
    read = statmech_with_scan(db_session, status=RecordReviewStatus.rejected, broken_custody=True)
    exploratory = read(client, "exploratory")["evidence"]
    assert exploratory["label"] == "hard_failed"  # non-vacuous: the scan is hard-failed where nothing is withheld
    assert read(client, "curated")["evidence"]["label"] != "hard_failed"


# --- nothing changes outside curated --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("world", "check"),
    [
        pytest.param(lambda db: thermo_with_source(db, status=RecordReviewStatus.rejected), SOURCES, id="thermo-link"),
        pytest.param(lambda db: thermo_on_opt(db, opt_status=RecordReviewStatus.rejected), GEOMETRY, id="thermo-opt"),
        pytest.param(lambda db: statmech_with_source(db, status=RecordReviewStatus.rejected), SOURCES, id="statmech-link"),
        pytest.param(lambda db: statmech_on_opt(db, opt_status=RecordReviewStatus.rejected), GEOMETRY, id="statmech-opt"),
        pytest.param(lambda db: statmech_with_scan(db, status=RecordReviewStatus.rejected), SCAN, id="statmech-scan"),
        pytest.param(lambda db: transport_with_source(db, status=RecordReviewStatus.rejected), SOURCES, id="transport-link"),
        pytest.param(lambda db: transport_on_opt(db, opt_status=RecordReviewStatus.rejected), GEOMETRY, id="transport-opt"),
    ],
)
def test_an_uncurated_read_still_counts_the_withheld_calculation(client, db_session, world, check):
    """Kills: withholding regardless of profile. The default read is the exploratory one, byte for byte."""
    read = world(db_session)
    exploratory = read(client, "exploratory")
    assert _checks(exploratory)[check] == "passed"
    assert read(client) == exploratory


# --- the search surfaces read the same shown graph, and the two readouts agree ----------------------------------------


def _search_record(client, path, wrapper, entry_ref, profile):
    r = client.post(
        f"{BASE}/{path}/search",
        params={"profile": profile} if profile else {},
        json={"species_entry_ref": entry_ref, "include": ["trust", "assessments"]},
    )
    assert r.status_code == 200, r.text
    [record] = r.json()["records"]
    return record if wrapper is None else record[wrapper]


@pytest.mark.parametrize(
    ("world", "path", "wrapper"),
    [
        pytest.param(thermo_with_source, "thermo", "thermo", id="thermo"),
        pytest.param(statmech_with_source, "statmech", None, id="statmech"),
        pytest.param(transport_with_source, "transport", None, id="transport"),
    ],
)
def test_an_uncurated_search_page_grades_the_withheld_calculation_like_the_exploratory_one(
    client, db_session, world, path, wrapper
):
    """Kills: the page attacher withholding regardless of profile in ``assessments.deterministic_trust``."""
    read = world(db_session, status=RecordReviewStatus.rejected)
    default = _search_record(client, path, wrapper, read.entry_ref, None)
    exploratory = _search_record(client, path, wrapper, read.entry_ref, "exploratory")
    assert _checks(exploratory["trust"])[SOURCES] == "passed"  # non-vacuous: nothing is withheld here
    assert (
        default["assessments"]["deterministic_trust"]["grade"]
        == exploratory["assessments"]["deterministic_trust"]["grade"]
    )


@pytest.mark.parametrize(
    ("world", "path", "wrapper"),
    [
        pytest.param(thermo_with_source, "thermo", "thermo", id="thermo"),
        pytest.param(statmech_with_source, "statmech", None, id="statmech"),
        pytest.param(transport_with_source, "transport", None, id="transport"),
    ],
)
def test_a_search_page_withholds_the_calculation_and_both_readouts_agree(client, db_session, world, path, wrapper):
    """Kills: the page attacher grading the unfiltered graph (trust and deterministic_trust drawn from different graphs)."""
    read = world(db_session, status=RecordReviewStatus.rejected)
    exploratory = _search_record(client, path, wrapper, read.entry_ref, "exploratory")
    curated = _search_record(client, path, wrapper, read.entry_ref, "curated")
    assert _checks(exploratory["trust"])[SOURCES] == "passed"  # non-vacuous: exploratory withholds nothing
    assert _checks(curated["trust"])[SOURCES] == "missing"
    for record in (exploratory, curated):
        assert record["trust"]["trust_status"] == record["assessments"]["deterministic_trust"]["grade"]

"""Reported grid and SCF values: stored beside the requested rows, ranked on read, and checked against presets.

Every "silent" case has a twin that fires or changes, so a rung that does nothing cannot pass.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.calculation import CalculationArtifact, CalculationParameter
from app.db.models.common import (
    ArtifactKind,
    CalculationType,
    OutputLogAbsence,
    ParameterSource,
    ParameterStatementKind,
)
from app.schemas.fragments.calculation import (
    CalculationParameterObservation,
    CalculationWithResultsPayload,
    OptResultPayload,
    SPResultPayload,
)
from app.schemas.reads.scientific_calculation import EffectiveSettingState
from app.services.artifact_masking import mask_for_storage
from app.services.calculation_parameter_extraction import (
    extract_and_store_calculation_parameters,
    refresh_output_log_rows,
    remember_artifact_bytes,
)
from app.services.calculation_resolution import (
    persist_calculation_parameters,
    resolve_and_persist_calculation_with_results,
)
from app.services.scientific_read.effective_settings import build_effective_settings
from tests.services.test_calculation_parameter_extraction import _create_species_entry, _next_inchi_key

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_ORCA_LOG = (FIXTURES / "orca" / "opt_orca.out").read_text(errors="replace")  # ORCA 6.1.0, defgrid2, TightSCF
_ORCA_DECK = "!B3LYP DEF2-TZVP D3BJ\n!OPT FREQ TightOPT TightSCF defgrid2\n* xyz 0 1\nH 0 0 0\n*\n"
_G09_LOG = (FIXTURES / "gaussian" / "freq_g09.log").read_text(errors="replace")  # integral=(grid=ultrafine


def _arc_gaussian_default_grid_log() -> str:
    return (FIXTURES / "gaussian" / "opt_default_grid_g09.log").read_text(errors="replace")


def _calc(
    session: Session,
    *,
    software: str = "orca",
    version: str | None = "6.0.0",
    method: str = "B3LYP",
    basis: str = "def2-TZVP",
    calc_type: CalculationType = CalculationType.opt,
    ctype: CalculationType | None = None,
):
    entry_id = _create_species_entry(session, inchi_key=_next_inchi_key("RPTD"))
    release = {"name": software}
    if version is not None:
        release["version"] = version
    calc_type = ctype or calc_type
    base = CalculationType.sp if calc_type is CalculationType.sp else CalculationType.opt
    results = (
        {"sp_result": SPResultPayload(electronic_energy_hartree=-76.3)}
        if base is CalculationType.sp
        else {"opt_result": OptResultPayload(converged=True)}
    )
    upload = CalculationWithResultsPayload(
        type=base,
        software_release=release,
        level_of_theory={"method": method, "basis": basis},
        **results,
    )
    if calc_type not in (CalculationType.opt, CalculationType.sp):  # no opt_result; composite needs its own block
        from tckdb_schemas.fragments.calculation import CompositeResultPayload

        update = {"type": calc_type, "opt_result": None}
        if calc_type is CalculationType.composite:
            update["composite_result"] = CompositeResultPayload(assembly="program_run")
        upload = upload.model_copy(update=update)
    return resolve_and_persist_calculation_with_results(session, upload, species_entry_id=entry_id)


def _read(session, calc, text, kind=ArtifactKind.output_log):
    warnings: list = []
    extract_and_store_calculation_parameters(session, calc, text, warnings=warnings, artifact_kind=kind)
    return warnings


def _attach_log_artifact(session, calc, text: str = "log") -> None:
    content = text.encode()
    sha = hashlib.sha256(content).hexdigest()
    session.add(
        CalculationArtifact(
            calculation_id=calc.id, kind=ArtifactKind.output_log, uri=f"s3://t/{sha}", sha256=sha, bytes=len(content), filename="job.log"
        )
    )
    session.flush()


def _typed(session, calc, key, value):
    persist_calculation_parameters(
        session, calc, [CalculationParameterObservation(raw_key="typed", raw_value=value, canonical_key=key, canonical_value=value)]
    )


def _rows(session, calc):
    return session.scalars(select(CalculationParameter).where(CalculationParameter.calculation_id == calc.id)).all()


def _by_setting(session, calc):
    return {s.setting: s for s in build_effective_settings(session, calc)}


def _stored(session, calc):
    return {
        (r.canonical_key or r.raw_key, r.canonical_value or r.raw_value, r.artifact_kind, r.statement_kind)
        for r in _rows(session, calc)
        if r.source is ParameterSource.parser
    }


# ---------------------------------------------------------------------------
# storage
# ---------------------------------------------------------------------------


def test_a_log_stores_its_echo_as_requested_and_its_numbers_as_reported(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _read(session, calc, _ORCA_LOG)
        by_key = {(r.canonical_key, r.statement_kind): r for r in _rows(session, calc) if r.canonical_key}
        assert by_key[("grid.quality", ParameterStatementKind.requested)].canonical_value == "defgrid2"
        assert by_key[("scf.convergence", ParameterStatementKind.requested)].canonical_value == "tight"
        assert by_key[("grid.angular_max", ParameterStatementKind.reported)].canonical_value == "302"
        # A report never becomes a requested row, and no report writes grid.quality or scf.convergence.
        assert ("grid.quality", ParameterStatementKind.reported) not in by_key
        assert ("scf.convergence", ParameterStatementKind.reported) not in by_key
        assert all(
            r.artifact_kind is ArtifactKind.output_log
            for r in _rows(session, calc)
            if r.statement_kind is ParameterStatementKind.reported
        )


def test_a_deck_row_is_requested_and_a_typed_row_has_no_statement_kind(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _typed(session, calc, "grid.quality", "defgrid3")
        _read(session, calc, _ORCA_DECK, kind=ArtifactKind.input)
        rows = _rows(session, calc)
        assert {r.statement_kind for r in rows if r.source is ParameterSource.parser} == {ParameterStatementKind.requested}
        assert {r.statement_kind for r in rows if r.source is ParameterSource.upload} == {None}


def test_the_gaussian_grid_is_stored_as_the_raw_code_with_no_canonical_value(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="09")
        _read(session, calc, _G09_LOG)
        [row] = [r for r in _rows(session, calc) if r.raw_key == "IRadAn"]
        assert (row.raw_value, row.canonical_key, row.canonical_value) == ("5", None, None)
        assert row.statement_kind is ParameterStatementKind.reported


@pytest.mark.parametrize("deck_first", [True, False])
def test_deck_and_log_end_in_the_same_rows_whichever_arrives_first_including_reported(db_conn, deck_first):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        steps = [(_ORCA_DECK, ArtifactKind.input), (_ORCA_LOG, ArtifactKind.output_log)]
        for text, kind in steps if deck_first else steps[::-1]:
            _read(session, calc, text, kind=kind)
        stored = _stored(session, calc)
        # The log's echo outranks the deck: the deck adds no grid or SCF row; the report is kept beside the echo.
        assert ("grid.quality", "defgrid2", ArtifactKind.output_log, ParameterStatementKind.requested) in stored
        assert not [r for r in stored if r[2] is ArtifactKind.input and r[0] in ("grid.quality", "scf.convergence")]
        assert ("grid.angular_max", "302", ArtifactKind.output_log, ParameterStatementKind.reported) in stored
        keys = [(r[0], r[3]) for r in stored if r[0] in ("grid.quality", "scf.convergence", "grid.angular_max")]
        assert len(keys) == len(set(keys))


def test_both_orders_store_identical_rows(db_conn):
    results = []
    for deck_first in (True, False):
        with Session(db_conn) as session, session.begin():
            calc = _calc(session)
            steps = [(_ORCA_DECK, ArtifactKind.input), (_ORCA_LOG, ArtifactKind.output_log)]
            for text, kind in steps if deck_first else steps[::-1]:
                _read(session, calc, text, kind=kind)
            results.append(_stored(session, calc))
    assert results[0] == results[1]


def test_a_second_log_never_replaces_the_first_logs_reported_value(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _read(session, calc, _ORCA_LOG)
        other = _ORCA_LOG.replace("AngularGrid ... 4 (Lebedev-302)", "AngularGrid ... 6 (Lebedev-590)")
        warnings = _read(session, calc, other)
        assert "output_log_disagrees_with_earlier_output_log" in [w.code for w in warnings]
        reported = [r for r in _rows(session, calc) if r.canonical_key == "grid.angular_max"]
        assert [r.canonical_value for r in reported] == ["302"]


# ---------------------------------------------------------------------------
# the warning
# ---------------------------------------------------------------------------


def _with_echo(log: str, old: str, new: str) -> str:
    """Change the input the log echoes (the `|  2> !OPT ...` line), leaving every printed report as it was."""
    lines = log.split("\n")
    for i, line in enumerate(lines):
        if re.match(r"\|\s+\d+> ", line) and old in line:
            lines[i] = line.replace(old, new)
            break
    else:
        raise AssertionError(old)
    return "\n".join(lines)


def test_requested_defgrid3_against_reported_defgrid2_numbers_warns(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        warnings = _read(session, calc, _with_echo(_ORCA_LOG, "defgrid2", "defgrid3"))
        [warning] = [w for w in warnings if w.code == "reported_setting_differs_from_requested"]
        assert warning.context["canonical_key"] == "grid.angular_max"
        assert warning.context["depositor_supplied"] == {"requested_value": "defgrid3", "reported_value": "302"}
        assert "defgrid" not in warning.message.lower() and "302" not in warning.message
        # Both rows stay.
        stored = _stored(session, calc)
        assert ("grid.quality", "defgrid3", ArtifactKind.output_log, ParameterStatementKind.requested) in stored
        assert ("grid.angular_max", "302", ArtifactKind.output_log, ParameterStatementKind.reported) in stored


def test_requested_verytight_against_reported_tight_thresholds_warns(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        warnings = _read(session, calc, _with_echo(_ORCA_LOG, "TightSCF", "VeryTightSCF"))
        keys = {w.context["canonical_key"] for w in warnings if w.code == "reported_setting_differs_from_requested"}
        assert "scf.tol_energy_eh" in keys


def test_agreement_is_silent(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        assert "reported_setting_differs_from_requested" not in [w.code for w in _read(session, calc, _ORCA_LOG)]


def test_the_warning_fires_when_the_deck_arrives_after_the_log_too(db_conn):
    """Log first (echoes defgrid2, reports 302), then a deck requesting nothing the log echoes: silent; and a log whose
    echo is silent on the grid, with a deck that requests defgrid3, warns once the deck is read."""
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        silent_echo = _with_echo(_ORCA_LOG, "defgrid2", "")
        assert "reported_setting_differs_from_requested" not in [w.code for w in _read(session, calc, silent_echo)]
        deck = _ORCA_DECK.replace("defgrid2", "defgrid3")
        warnings = _read(session, calc, deck, kind=ArtifactKind.input)
        assert "reported_setting_differs_from_requested" in [w.code for w in warnings]


def test_gaussian_never_gets_the_warning(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="09")
        _typed(session, calc, "grid.quality", "superfine")
        assert "reported_setting_differs_from_requested" not in [w.code for w in _read(session, calc, _G09_LOG)]


# ---------------------------------------------------------------------------
# effective settings: reported > echo > deck > typed > assumed
# ---------------------------------------------------------------------------


def test_rung_1_a_reported_value_beats_a_requested_one(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _typed(session, calc, "grid.quality", "defgrid1")
        _read(session, calc, _ORCA_LOG)
        grid = _by_setting(session, calc)["grid"]
        assert grid.state is EffectiveSettingState.reported
        assert {(r.key, r.value) for r in grid.reported} == {("grid.integration_accuracy", "4.388"), ("grid.angular_max", "302")}
        assert (grid.requested_value, grid.requested_from) == ("defgrid2", "output_log")
        assert _by_setting(session, calc)["scf_convergence"].state is EffectiveSettingState.reported


def test_rung_2_the_logs_echo_beats_the_deck_which_beats_the_depositor(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _typed(session, calc, "grid.quality", "defgrid1")
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.requested_value, grid.requested_from) == (EffectiveSettingState.requested, "defgrid1", "typed")
        _read(session, calc, _ORCA_DECK.replace("defgrid2", "defgrid3"), kind=ArtifactKind.input)
        grid = _by_setting(session, calc)["grid"]
        assert (grid.requested_value, grid.requested_from) == ("defgrid3", "input")
        _read(session, calc, _with_echo(_ORCA_LOG, "TightOPT", "TightOPT").replace("Lebedev-302", "Lebedev-590"))
        grid = _by_setting(session, calc)["grid"]
        assert (grid.requested_value, grid.requested_from) == ("defgrid2", "output_log")


def test_rung_2_without_a_report_the_requested_value_decides(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        _read(session, calc, _ORCA_DECK, kind=ArtifactKind.input)
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.requested_value, grid.requested_from, grid.assumed_value) == (
            EffectiveSettingState.requested, "defgrid2", "input", None,
        )


def test_rung_3_with_nothing_stated_the_assumed_default_is_labelled_and_never_stored(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="orca", version="6.0.0")
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.assumed_value) == (EffectiveSettingState.assumed_default_no_output_log, "defgrid2")
        _attach_log_artifact(session, calc)  # a log exists, but says nothing about the grid
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.assumed_value) == (EffectiveSettingState.assumed_default, "defgrid2")
        assert not _rows(session, calc)  # read-time only: nothing was written


def test_the_assumed_default_says_the_program_wrote_no_log_only_when_the_calculation_states_it(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="orca", version="6.0.0")
        silent = _by_setting(session, calc)["grid"]
        assert (silent.state, silent.assumed_value) == (EffectiveSettingState.assumed_default_no_output_log, "defgrid2")

        calc.output_log_absence = OutputLogAbsence.not_produced
        session.flush()
        stated = _by_setting(session, calc)["grid"]
        assert (stated.state, stated.assumed_value) == (EffectiveSettingState.assumed_default_output_log_not_produced, "defgrid2")
        # Only the label differs: the value assumed, and what was requested or reported, are the same.
        assert (stated.requested_value, stated.requested_from, stated.reported) == (
            silent.requested_value,
            silent.requested_from,
            silent.reported,
        )
        assert not _rows(session, calc)  # read-time only: nothing was written


def test_the_statement_names_nothing_where_no_default_is_assumed_and_gives_way_to_a_log_on_file(db_conn):
    with Session(db_conn) as session, session.begin():
        # No assumable default (a program with no documented one): still "not stated", whatever the calculation says.
        calc = _calc(session, software="gaussian", version=None, method="HF", ctype=CalculationType.sp)
        calc.output_log_absence = OutputLogAbsence.not_produced
        session.flush()
        assert _by_setting(session, calc)["scf_convergence"].state is EffectiveSettingState.not_stated

        # A log that exists is not "no log", so the wording that says there is none does not apply.
        other = _calc(session, software="orca", version="6.0.0")
        other.output_log_absence = OutputLogAbsence.not_produced
        _attach_log_artifact(session, other)
        assert _by_setting(session, other)["grid"].state is EffectiveSettingState.assumed_default


def test_a_requested_value_outranks_the_statement(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="orca", version="6.0.0")
        calc.output_log_absence = OutputLogAbsence.not_produced
        _typed(session, calc, "grid.quality", "defgrid1")
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.requested_value) == (EffectiveSettingState.requested, "defgrid1")


@pytest.mark.parametrize(
    ("software", "version", "expected"),
    [("gaussian", "09", "fine"), ("gaussian", "16", "ultrafine"), ("orca", "5.0.4", "defgrid2")],
)
def test_the_assumed_default_follows_program_and_version(db_conn, software, version, expected):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software=software, version=version)
        assert _by_setting(session, calc)["grid"].assumed_value == expected


@pytest.mark.parametrize(
    ("software", "version", "method", "ctype", "expected"),
    [
        # Gaussian 09: Tight for every calculation type and every SCF-based method (manual chunks 11007, 10284).
        ("gaussian", "09", "HF", CalculationType.sp, "tight"),
        ("gaussian", "09", "B3LYP", CalculationType.opt, "tight"),
        ("gaussian", "09", "MP2", CalculationType.freq, "tight"),
        ("gaussian", "16", "B3LYP", CalculationType.sp, "tight"),
        # ORCA 5 and 6: TightSCF is the documented default for a geometry optimisation (chunks 13503, 16764).
        ("orca", "6.0.0", "MP2", CalculationType.opt, "tight"),
        ("orca", "6.0.0", "DLPNO-CCSD(T)", CalculationType.opt, "tight"),
        ("orca", "5.0.4", "HF", CalculationType.opt, "tight"),
        # Gaussian 16: tight (G09 keyword + an observed default run); composite methods run standard SCF steps.
        ("gaussian", "16", "CBS-QB3", CalculationType.composite, "tight"),
        ("gaussian", "09", "G4", CalculationType.composite, "tight"),
        # No default: non-SCF or unrecognised methods, other ORCA job types, an undeclared version.
        ("gaussian", "16", "UFF", CalculationType.opt, None),
        ("gaussian", "09", "MNDO", CalculationType.sp, None),
        ("orca", "6.0.0", "GFN2-xTB", CalculationType.opt, None),
        ("orca", "6.0.0", "CASSCF", CalculationType.opt, None),
        ("orca", "6.0.0", "HF", CalculationType.sp, None),
        ("orca", "6.0.0", "B3LYP", CalculationType.freq, None),
        ("gaussian", None, "HF", CalculationType.sp, None),
        ("orca", None, "HF", CalculationType.opt, None),
    ],
)
def test_the_assumed_scf_default_follows_program_version_and_job_type(db_conn, software, version, method, ctype, expected):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software=software, version=version, method=method, ctype=ctype)
        scf = _by_setting(session, calc)["scf_convergence"]
        assert scf.assumed_value == expected
        assert scf.state is (
            EffectiveSettingState.assumed_default_no_output_log if expected else EffectiveSettingState.not_stated
        )
        assert not _rows(session, calc)  # read-time only


def test_an_assumed_scf_default_gives_way_to_a_stated_value_and_to_a_log(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="09", method="HF", ctype=CalculationType.sp)
        _attach_log_artifact(session, calc)
        assert _by_setting(session, calc)["scf_convergence"].state is EffectiveSettingState.assumed_default
        _typed(session, calc, "scf.convergence", "loose")
        scf = _by_setting(session, calc)["scf_convergence"]
        assert (scf.state, scf.requested_value, scf.assumed_value) == (EffectiveSettingState.requested, "loose", None)
        reported = _calc(session, software="orca", version="6.0.0")
        _read(session, reported, _ORCA_LOG)
        scf = _by_setting(session, reported)["scf_convergence"]
        assert (scf.state, scf.assumed_value) == (EffectiveSettingState.reported, None)


def test_rung_4_without_a_declared_version_nothing_is_guessed(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version=None)
        settings = _by_setting(session, calc)
        assert settings["grid"].state is EffectiveSettingState.not_stated and settings["grid"].assumed_value is None
        assert settings["scf_convergence"].state is EffectiveSettingState.not_stated  # a program without a declared version has no default


def test_a_gaussian_grid_report_is_listed_but_does_not_decide_the_state(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="09")
        _read(session, calc, _arc_gaussian_default_grid_log())
        grid = _by_setting(session, calc)["grid"]
        assert [(r.key, r.value) for r in grid.reported] == [("IRadAn", "0")]
        assert grid.state is EffectiveSettingState.assumed_default and grid.assumed_value == "fine"
        # The SCF thresholds of the same log are numbers, and do decide.
        assert _by_setting(session, calc)["scf_convergence"].state is EffectiveSettingState.reported
        # A route that names the grid is the requested value, ranked above the assumed default.
        other = _calc(session, software="gaussian", version="09")
        _read(session, other, _G09_LOG)
        assert _by_setting(session, other)["grid"].state is EffectiveSettingState.requested


def test_the_read_ranks_an_echo_above_a_deck_even_when_both_rows_are_stored(db_conn):
    """Storage never keeps both for one setting, but the read must not depend on that: rows put there directly."""
    from app.db.models.calculation import CalculationParameterVocab

    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        if session.get(CalculationParameterVocab, "grid.quality") is None:
            session.add(CalculationParameterVocab(canonical_key="grid.quality"))
            session.flush()
        for kind, value in ((ArtifactKind.input, "defgrid1"), (ArtifactKind.output_log, "defgrid3")):
            session.add(
                CalculationParameter(
                    calculation_id=calc.id, raw_key="g", raw_value=value, canonical_key="grid.quality",
                    canonical_value=value, source=ParameterSource.parser, artifact_kind=kind,
                    statement_kind=ParameterStatementKind.requested,
                )
            )
        session.flush()
        grid = _by_setting(session, calc)["grid"]
        assert (grid.requested_value, grid.requested_from) == ("defgrid3", "output_log")


@pytest.mark.parametrize("method", ["HF", "MP2", "DLPNO-CCSD(T)", "CCSD(T)-F12"])
def test_no_assumed_grid_for_a_method_without_a_dft_grid(db_conn, method):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="orca", version="5.0.4", method=method)
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.assumed_value) == (EffectiveSettingState.not_stated, None)
    # ...and the same program and version with a DFT method does show it, so the omission is not vacuous.
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="orca", version="5.0.4", method="B3LYP")
        assert _by_setting(session, calc)["grid"].assumed_value == "defgrid2"


def test_a_version_with_the_program_name_in_front_still_parses(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="Gaussian 16")
        assert _by_setting(session, calc)["grid"].assumed_value == "ultrafine"


# ---------------------------------------------------------------------------
# review fixes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("deck_first", [True, False])
def test_the_warning_is_given_once_whatever_the_upload_order_and_not_again_later(db_conn, deck_first):
    deck = _ORCA_DECK.replace("defgrid2", "defgrid3")
    log = _with_echo(_ORCA_LOG, "defgrid2", "defgrid3")
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        collected = []
        for text, kind in [(deck, ArtifactKind.input), (log, ArtifactKind.output_log)][:: 1 if deck_first else -1]:
            collected += _read(session, calc, text, kind=kind)
        mismatches = [w for w in collected if w.code == "reported_setting_differs_from_requested"]
        assert [w.context["canonical_key"] for w in mismatches] == ["grid.angular_max"]
        # An unrelated later upload (a second copy of the deck) repeats nothing.
        again = _read(session, calc, deck, kind=ArtifactKind.input)
        assert "reported_setting_differs_from_requested" not in [w.code for w in again]


def test_explicit_tolerance_beats_the_keyword_preset_and_raises_no_false_warning(db_conn):
    explicit = _ORCA_LOG.replace("|  4>     MaxIter 2000", "|  4>     TolE 1e-6\n|  4>     MaxIter 2000", 1)
    assert "TolE 1e-6" in explicit
    # The log still reports TolE 1e-8 (TightSCF) against an explicit 1e-6: a real contradiction, so it warns...
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        keys = {w.context["canonical_key"] for w in _read(session, calc, explicit) if w.code == "reported_setting_differs_from_requested"}
        assert keys == {"scf.tol_energy_eh"}
    # ...and when the log reports the explicit value, TightSCF's 1e-8 preset is not held against it.
    honoured = explicit.replace("TolE            ....  1.000e-08 Eh", "TolE            ....  1.000e-06 Eh")
    assert honoured != explicit
    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        assert "reported_setting_differs_from_requested" not in [w.code for w in _read(session, calc, honoured)]


def test_crlf_logs_are_read_like_lf_logs():
    from app.services.reported_settings_parser import parse_orca_reported

    assert parse_orca_reported(_ORCA_LOG.replace("\n", "\r\n")) == parse_orca_reported(_ORCA_LOG)
    assert parse_orca_reported(_ORCA_LOG)


def test_an_orca_file_with_new_job_in_its_echoed_input_reports_nothing():
    """Synthetic: a `$new_job` section spliced into a real fixture's echoed input (the fixture itself has one job)."""
    from app.services.reported_settings_parser import parse_orca_reported

    spliced = _ORCA_LOG.replace("|  2> !OPT FREQ", "|  2> $new_job\n|  2> !OPT FREQ", 1)
    assert spliced != _ORCA_LOG
    assert parse_orca_reported(_ORCA_LOG) and parse_orca_reported(spliced) == []
    assert parse_orca_reported(_ORCA_LOG.replace("|  2> !OPT FREQ", "|  2> %compound", 1).replace("%compound", "%Compound")) == []


def test_two_logs_with_different_gaussian_grid_codes_disagree(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="09")
        _read(session, calc, _G09_LOG)
        other = _G09_LOG.replace("IRadAn=           5 IRanWt", "IRadAn=           0 IRanWt")
        assert other != _G09_LOG
        codes = [w.code for w in _read(session, calc, other)]
        assert "output_log_disagrees_with_earlier_output_log" in codes
        [warning] = [w for w in _read(session, calc, other.replace("IRadAn=           0", "IRadAn=           4")) if w.code == "output_log_disagrees_with_earlier_output_log"]
        assert warning.context["raw_key"] == "IRadAn" and "canonical_key" not in warning.context
        assert [r.raw_value for r in _rows(session, calc) if r.raw_key == "IRadAn"] == ["5"]


def test_a_rung_with_conflicting_values_is_marked_and_does_not_fall_through(db_conn):
    from app.db.models.calculation import CalculationParameterVocab

    with Session(db_conn) as session, session.begin():
        calc = _calc(session)
        if session.get(CalculationParameterVocab, "grid.quality") is None:
            session.add(CalculationParameterVocab(canonical_key="grid.quality"))
            session.flush()
        for kind, value in ((ArtifactKind.output_log, "defgrid1"), (ArtifactKind.output_log, "defgrid3"), (ArtifactKind.input, "defgrid2")):
            session.add(
                CalculationParameter(
                    calculation_id=calc.id, raw_key="g", raw_value=value, canonical_key="grid.quality", canonical_value=value,
                    source=ParameterSource.parser, artifact_kind=kind, statement_kind=ParameterStatementKind.requested,
                )
            )
        session.flush()
        grid = _by_setting(session, calc)["grid"]
        assert (grid.state, grid.requested_from, grid.requested_value, grid.conflicting) == (
            EffectiveSettingState.requested, "output_log", None, True,
        )
        # Without the conflict the same rung gives a value, so the marker is not vacuous.
        session.query(CalculationParameter).filter(CalculationParameter.canonical_value == "defgrid1").delete()
        session.expire_all()
        grid = _by_setting(session, calc)["grid"]
        assert (grid.requested_value, grid.conflicting) == ("defgrid3", False)


def test_refresh_rebuilds_deck_rows_from_the_deck_the_caller_chose(db_conn, monkeypatch):
    from app.services import calculation_parameter_extraction as cpe

    store: dict[str, bytes] = {}
    monkeypatch.setattr(cpe, "load_artifact_bytes", lambda digest, **_: store[digest])

    def add_deck(session, calc, text, name):
        content = text.encode()
        sha = hashlib.sha256(content).hexdigest()
        store[sha] = content
        artifact = CalculationArtifact(
            calculation_id=calc.id, kind=ArtifactKind.input, uri=f"s3://t/{sha}", sha256=sha, bytes=len(content), filename=name
        )
        session.add(artifact)
        session.flush()
        return artifact

    def scf(session, calc):
        return {r.canonical_value for r in _rows(session, calc) if r.canonical_key == "scf.convergence"}

    with Session(db_conn) as session, session.begin():
        calc = _calc(session, software="gaussian", version="16")
        deck_a = add_deck(session, calc, "#P b3lyp/6-31g(d) opt scf=tight\n", "a.gjf")
        deck_b = add_deck(session, calc, "#P b3lyp/6-31g(d) opt scf=verytight\n", "b.gjf")
        _read(session, calc, deck_a.sha256 and store[deck_a.sha256].decode(), kind=ArtifactKind.input)
        _read(session, calc, store[deck_b.sha256].decode(), kind=ArtifactKind.input)
        assert scf(session, calc) == {"very_tight"}
        cpe.refresh_output_log_rows(session, calc, deck_artifact=deck_a)  # the operator chose deck A
        assert scf(session, calc) == {"tight"}
        cpe.refresh_output_log_rows(session, calc, deck_artifact=deck_b)
        assert scf(session, calc) == {"very_tight"}
        cpe.refresh_output_log_rows(session, calc)  # default: the deck an upload leaves standing, the latest
        assert scf(session, calc) == {"very_tight"}


def test_a_reported_grid_attaches_only_to_a_calculation_whose_own_method_has_a_dft_grid(db_conn):
    """A log can hold another job's grid. Synthetic: a grid line from a DFT fixture spliced into a coupled-cluster log."""
    line = " IXCGrd= 4 IRadAn=           5 IRanWt=          -1 IRanGd=           0 AccXCQ= 0.00D+00.\n"
    assert line.split()[2] in _G09_LOG  # the spliced line is verbatim from the DFT fixture
    cc_log = (FIXTURES / "gaussian_composite" / "g3_ethylene_g03.log").read_text(errors="replace") + "\n" + line
    from app.services.reported_settings_parser import parse_gaussian_reported

    assert {r["raw_key"] for r in parse_gaussian_reported(cc_log)} >= {"IRadAn"}  # the parser sees it...

    def stored_keys(method, text):
        with Session(db_conn) as session, session.begin():
            calc = _calc(session, software="gaussian", version="09", method=method)
            _read(session, calc, text)
            return {r.raw_key for r in _rows(session, calc) if r.statement_kind is ParameterStatementKind.reported}

    cc = stored_keys("CCSD(T)", cc_log)
    assert "IRadAn" not in cc and "rms_density" in cc  # ...the CC calculation gets no grid row, and keeps its SCF rows
    assert "IRadAn" in stored_keys("B3LYP", _G09_LOG)  # a DFT calculation keeps it
    assert "IRadAn" in stored_keys("wB97X-D", _G09_LOG)
    composite = (FIXTURES / "gaussian_composite" / "g4_methanol_g16.out").read_text(errors="replace")
    assert "IRadAn" in stored_keys("G4", composite)  # a composite keeps it (its steps already had to agree)
    assert "IRadAn" not in stored_keys("MP2", _G09_LOG)


# ---------------------------------------------------------------------------
# a Gaussian --Link1-- log binds to the job that is the calculation
# ---------------------------------------------------------------------------

# A G16 water run made for these tests: three linked jobs, no second `Entering Gaussian System` banner.
_LINK1_LOG = (FIXTURES / "gaussian" / "water_link1_g16.log").read_text(errors="replace")
_JOB2_DECK = "%mem=2GB\n# sp wb97xd/def2svp geom=allcheck guess=read int=finegrid scf=verytight\n\nwater\n\n0 1\n"
_JOB3_DECK = "%mem=2GB\n# sp wb97xd/def2svp geom=allcheck guess=read\n\nwater\n\n0 1\n"
_SCF = {"scf.tol_rms_density", "scf.tol_max_density", "scf.tol_energy_eh"}


def _upload(session, calc, text, kind=ArtifactKind.output_log):
    """What an upload does: store the artifact row and its bytes, then read it (so a deck can be found again)."""
    content = text.encode()
    stored = mask_for_storage(content)[0]
    sha = hashlib.sha256(stored).hexdigest()
    session.add(
        CalculationArtifact(
            calculation_id=calc.id, kind=kind, uri=f"s3://t/{sha}", sha256=sha, bytes=len(stored), filename="a.txt"
        )
    )
    session.flush()
    remember_artifact_bytes(session, content)
    return _read(session, calc, text, kind)


def _g16_calc(session, calc_type=CalculationType.sp, method="wB97XD", basis="def2-SVP"):
    return _calc(session, software="gaussian", version="16", method=method, basis=basis, calc_type=calc_type)


def _log_rows(session, calc):
    """``{(canonical key or raw key, value): statement kind}`` of the rows the log wrote."""
    return {
        (r.canonical_key or r.raw_key, r.canonical_value or r.raw_value): r.statement_kind
        for r in _rows(session, calc)
        if r.source is ParameterSource.parser and r.artifact_kind is ArtifactKind.output_log
    }


def _scf_keys(rows):
    return {k for k, _ in rows if k.startswith("scf.tol_")}


def test_link1_job_1_binds_to_the_opt_calculation_by_type_method_and_basis(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session, CalculationType.opt, method="B3LYP")
        _read(session, calc, _LINK1_LOG)
        rows = _log_rows(session, calc)
        # Its own echo and its own report; nothing of the two single points (finegrid, verytight).
        assert rows[("grid.quality", "ultrafine")] is ParameterStatementKind.requested
        assert rows[("scf.convergence", "tight")] is ParameterStatementKind.requested
        assert _scf_keys(rows) == _SCF
        assert not {v for _, v in rows} & {"fine", "very_tight"}
        assert not any(k == "IRadAn" for k, _ in rows)  # the Harris guess line is not the SCF grid


def test_link1_jobs_2_and_3_are_told_apart_by_the_settings_their_deck_requests(db_conn):
    with Session(db_conn) as session, session.begin():
        two = _g16_calc(session)
        _upload(session, two, _JOB2_DECK, ArtifactKind.input)
        _upload(session, two, _LINK1_LOG)
        rows = _log_rows(session, two)
        assert ("grid.quality", "fine") in rows and ("scf.convergence", "very_tight") in rows
        assert ("grid.quality", "ultrafine") not in rows and ("scf.convergence", "tight") not in rows
        assert _scf_keys(rows) == _SCF

        three = _g16_calc(session)
        _upload(session, three, _JOB3_DECK, ArtifactKind.input)
        _upload(session, three, _LINK1_LOG)
        rows = _log_rows(session, three)
        assert _scf_keys(rows) == _SCF  # its own report...
        # ...and no grid or SCF keyword of job 1 or job 2 stands in for the ones job 3 never wrote.
        assert not {k for k, _ in rows} & {"grid.quality", "scf.convergence"}
        assert not any(k == "IRadAn" for k, _ in rows)
        assert ("guess.strategy", "read") in rows


def test_link1_jobs_at_one_level_with_nothing_known_about_the_request_bind_to_nothing(db_conn):
    """Jobs 2 and 3 are both `sp wb97xd/def2svp`; with no deck or typed row the calculation cannot be told from either."""
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _read(session, calc, _LINK1_LOG)
        assert _log_rows(session, calc) == {}
        assert calc.parameters_json is None  # no snapshot is taken from a job that may not be this calculation


@pytest.mark.parametrize(
    ("calc_type", "method", "basis"),
    [
        (CalculationType.freq, "B3LYP", "def2-SVP"),  # the right level, but no job has a freq keyword
        (CalculationType.opt, "B3LYP", "6-31G(d)"),  # the right type and method, another basis
        (CalculationType.sp, "B3LYP", "def2-SVP"),  # a single point at job 1's level, but job 1 is an opt
        (CalculationType.opt, "MP2", "def2-SVP"),
    ],
)
def test_a_calculation_no_link1_job_matches_gets_nothing_from_the_log(db_conn, calc_type, method, basis):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session, calc_type, method=method, basis=basis)
        _read(session, calc, _LINK1_LOG)
        assert _log_rows(session, calc) == {}


def test_a_single_job_g16_log_binds_without_any_tie_break(db_conn):
    default = (FIXTURES / "gaussian" / "water_default_g16.log").read_text(errors="replace")
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session, method="B3LYP")
        _read(session, calc, default)
        rows = _log_rows(session, calc)
        assert _scf_keys(rows) == _SCF
        assert not any(k == "IRadAn" for k, _ in rows)


def test_refresh_keeps_the_rows_of_a_correctly_bound_link1_log(db_conn):
    """deck then log, then a refresh: the refresh must bind the same job from the stored deck, not from rows.

    The log outranks the deck, so once the log has been read the deck's rows are gone; the tie between jobs 2 and 3
    must still be broken, from the deck artifact. Also fails if the refresh reads the whole log instead of the job.
    """
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _upload(session, calc, _JOB2_DECK, ArtifactKind.input)
        _upload(session, calc, _LINK1_LOG)
        before = _log_rows(session, calc)
        assert ("grid.quality", "fine") in before and ("scf.convergence", "very_tight") in before
        refresh_output_log_rows(session, calc)
        assert _log_rows(session, calc) == before
        assert ("grid.quality", "ultrafine") not in _log_rows(session, calc)  # job 1's echo never read


def test_a_log_that_arrived_before_its_deck_is_bound_by_the_refresh_and_stays_put(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _upload(session, calc, _LINK1_LOG)
        assert _log_rows(session, calc) == {}  # no deck yet: jobs 2 and 3 cannot be told apart
        _upload(session, calc, _JOB3_DECK, ArtifactKind.input)
        refresh_output_log_rows(session, calc)
        first = _log_rows(session, calc)
        assert _scf_keys(first) == _SCF and ("guess.strategy", "read") in first
        assert not {k for k, _ in first} & {"grid.quality", "scf.convergence"}
        refresh_output_log_rows(session, calc)
        assert _log_rows(session, calc) == first


def test_typed_rows_do_not_break_the_tie(db_conn):
    """A partial typed set can match a sibling's shorter route and bind the wrong job: typed rows are not used."""
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _typed(session, calc, "guess.strategy", "read")  # job 3's whole route, and a part of job 2's
        _upload(session, calc, _LINK1_LOG)
        assert _log_rows(session, calc) == {}


def test_a_deck_holding_two_routes_does_not_break_the_tie(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _upload(session, calc, _JOB2_DECK + "\n--Link1--\n" + _JOB3_DECK, ArtifactKind.input)
        _upload(session, calc, _LINK1_LOG)
        assert _log_rows(session, calc) == {}


def test_a_dispersion_stated_apart_still_binds_the_job(db_conn):
    """The declared `B3LYP-D3BJ` and a route `b3lyp ... empiricaldispersion=gd3bj` are the same level."""
    log = _LINK1_LOG.replace("# opt b3lyp/def2svp int=ultrafine scf=tight", "# opt b3lyp/def2svp int=ultrafine scf=tight empiricaldispersion=gd3bj", 1)
    assert log != _LINK1_LOG
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session, CalculationType.opt, method="B3LYP-D3BJ")
        _upload(session, calc, log)
        assert ("grid.quality", "ultrafine") in _log_rows(session, calc)


@pytest.mark.parametrize(
    ("route", "calc_type", "expected"),
    [
        ("# sp b3lyp/def2svp frequency", CalculationType.freq, True),  # `frequency` is `freq`
        ("# sp b3lyp/def2svp frequency", CalculationType.sp, False),
        ("#opt b3lyp/def2svp", CalculationType.opt, True),  # `#opt`, no space
        ("#p opt=(calcfc) freq b3lyp/def2svp", CalculationType.opt, True),
        ("# b3lyp/def2svp scan", CalculationType.sp, False),
        ("# b3lyp/def2svp polar", CalculationType.sp, False),
        ("# b3lyp/def2svp stable=opt", CalculationType.sp, False),
        ("# b3lyp/def2svp force", CalculationType.sp, False),
        ("# b3lyp/def2svp", CalculationType.sp, True),
        ("# b3lyp/def2svp opt", CalculationType.sp, False),
        ("# b3lyp/def2svp irc=(calcfc)", CalculationType.irc, True),
    ],
)
def test_job_type_is_read_through_the_route_tokeniser(route, calc_type, expected):
    from app.services.parameter_reconciliation import _job_type_matches

    assert _job_type_matches(calc_type.value, route) is expected


def _must_not_read_the_deck():
    raise AssertionError("the deck was read though one job matched")


def _binding(calc_type, deck=lambda: None, *, method="wB97XD", basis="def2-SVP", text=_LINK1_LOG):
    from types import SimpleNamespace

    from app.services import parameter_reconciliation

    calc = SimpleNamespace(type=SimpleNamespace(value=calc_type), lot=SimpleNamespace(method=method, basis=basis))
    return parameter_reconciliation.gaussian_job_binding(calc, text, deck)


def test_a_unique_link1_job_binds_without_reading_the_deck():
    binding = _binding("opt", _must_not_read_the_deck, method="B3LYP")
    assert binding.reason is None and "opt b3lyp/def2svp" in binding.job


def test_a_link1_irc_job_binds_without_a_deck():
    log = _LINK1_LOG.replace("# sp wb97xd/def2svp geom=allcheck guess=read int=finegrid", "# irc=(calcfc) wb97xd/def2svp geom=allcheck guess=read int=finegrid", 1)
    assert log != _LINK1_LOG  # an in-memory edit: job 2 becomes the log's only irc job
    binding = _binding("irc", _must_not_read_the_deck, text=log)
    assert binding.reason is None and "int=finegrid" in binding.job


@pytest.mark.parametrize(
    ("calc_type", "kwargs", "deck", "bound", "reason"),
    [
        ("sp", {}, lambda: None, False, "several_jobs_of_type"),
        ("sp", {}, lambda: _JOB2_DECK, True, None),
        ("sp", {}, lambda: _JOB2_DECK + "\n--Link1--\n" + _JOB3_DECK, False, "deck_does_not_tell_jobs_apart"),
        ("freq", {"method": "B3LYP"}, lambda: None, False, "no_job_of_type"),
        ("opt", {"method": "MP2"}, lambda: None, False, "level_mismatch"),
        ("sp", {"method": "B3LYP"}, lambda: None, False, "level_mismatch"),
    ],
)
def test_gaussian_binding_names_the_cause(calc_type, kwargs, deck, bound, reason):
    binding = _binding(calc_type, deck, **kwargs)
    assert (binding.job is not None) is bound and binding.reason == reason
    if bound:
        assert "int=finegrid" in binding.job  # job 2, not job 3


def test_a_link1_job_of_the_type_whose_route_names_no_level_is_a_level_mismatch():
    log = _LINK1_LOG.replace("# sp wb97xd/def2svp geom=allcheck guess=read int=finegrid", "# irc=(calcfc) geom=allcheck guess=read int=finegrid", 1)
    assert log != _LINK1_LOG
    assert _binding("irc", text=log).reason == "level_mismatch"


def test_an_unbound_link1_warning_carries_the_cause_and_the_calculation_type(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        [warning] = [w for w in _upload(session, calc, _LINK1_LOG) if w.code == _NOT_BOUND]
        assert warning.context["reason"] == "several_jobs_of_type"
        assert warning.context["calculation_type"] == "sp" and warning.context["software"] == "gaussian"
        assert "input deck" in warning.message

        two_routes = _g16_calc(session)
        _upload(session, two_routes, _JOB2_DECK + "\n--Link1--\n" + _JOB3_DECK, ArtifactKind.input)
        [warning] = [w for w in _upload(session, two_routes, _LINK1_LOG) if w.code == _NOT_BOUND]
        assert warning.context["reason"] == "deck_does_not_tell_jobs_apart"
        assert "same request as the log" not in warning.message


# ---------------------------------------------------------------------------
# Gaussian: a stricter SCF request than `tight` must not report the `tight` threshold (the ordering rule)
# ---------------------------------------------------------------------------

_DEFAULT_LOG = (FIXTURES / "gaussian" / "water_default_g16.log").read_text(errors="replace")
_DIFFERS = "reported_setting_differs_from_requested"


def _differs(warnings):
    return [w for w in warnings if w.code == _DIFFERS]


def test_link1_job_2_requests_verytight_and_reports_the_tight_threshold_so_it_warns(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _upload(session, calc, _JOB2_DECK, ArtifactKind.input)
        [warning] = _differs(_upload(session, calc, _LINK1_LOG))
        assert warning.context["canonical_key"] == "scf.tol_rms_density" and warning.context["software"] == "gaussian"
        assert warning.context["depositor_supplied"] == {"requested_value": "very_tight", "reported_value": "1e-08"}
        assert "VeryTight" not in warning.message and "very_tight" not in warning.message  # text from code only


def test_link1_job_1_tight_and_job_3_default_and_the_default_log_are_silent(db_conn):
    with Session(db_conn) as session, session.begin():
        one = _g16_calc(session, CalculationType.opt, method="B3LYP")
        assert _differs(_upload(session, one, _LINK1_LOG)) == []
        three = _g16_calc(session)
        _upload(session, three, _JOB3_DECK, ArtifactKind.input)
        assert _differs(_upload(session, three, _LINK1_LOG)) == []
        default = _g16_calc(session, method="B3LYP")
        assert _differs(_upload(session, default, _DEFAULT_LOG)) == []


def _store(session, calc, warnings):
    """What the artifact route does with the warnings an upload earned: store them against the calculation."""
    from app.db.models.common import SubmissionRecordType
    from app.services.deposit_warnings import store_deposit_warnings
    from app.services.record_review import RecordRef

    store_deposit_warnings(
        session, None, warnings, targets=[RecordRef(SubmissionRecordType.calculation, calc.id)], mark_checked=False
    )
    session.flush()


def _states(session, calc):
    return {s.setting: s.state for s in build_effective_settings(session, calc)}


_NOT_BOUND = "output_log_job_not_bound"


def test_an_unbound_link1_log_warns_and_shows_not_stated_not_an_assumed_default(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)  # job 2 or job 3: both are sp wb97xd/def2svp, and no deck is there to tell them apart
        warnings = _upload(session, calc, _LINK1_LOG)
        [warning] = [w for w in warnings if w.code == _NOT_BOUND]
        assert warning.context["software"] == "gaussian"
        assert "no single job could be matched" in warning.message and "same request as the log" in warning.message
        assert "job type" not in warning.message  # jobs 2 and 3 both match by type and level: that was untrue
        assert _states(session, calc) == {  # before the warning is stored the log reads as silent: the misleading case
            "grid": EffectiveSettingState.assumed_default,
            "scf_convergence": EffectiveSettingState.assumed_default,
        }
        _store(session, calc, warnings)
        assert _states(session, calc) == {
            "grid": EffectiveSettingState.not_stated,
            "scf_convergence": EffectiveSettingState.not_stated,
        }


def test_unbound_warnings_are_one_per_log_within_a_request(db_conn):
    other = _LINK1_LOG + " \n"  # a different artifact (different bytes), equally unbound
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        shared: list = []
        for text in (_LINK1_LOG, _LINK1_LOG, other):
            extract_and_store_calculation_parameters(session, calc, text, warnings=shared, artifact_kind=ArtifactKind.output_log)
        assert len([w for w in shared if w.code == _NOT_BOUND]) == 2  # the repeated log once, the other log once


def test_a_bound_link1_log_has_no_not_bound_warning_and_its_rows_decide(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _upload(session, calc, _JOB2_DECK, ArtifactKind.input)
        warnings = _upload(session, calc, _LINK1_LOG)
        assert not [w for w in warnings if w.code == _NOT_BOUND]
        _store(session, calc, warnings)
        states = _states(session, calc)
        assert states["scf_convergence"] is EffectiveSettingState.reported


def test_a_refresh_after_the_deck_arrives_shows_the_rows_though_the_old_warning_stands(db_conn):
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session)
        _store(session, calc, _upload(session, calc, _LINK1_LOG))
        assert _states(session, calc)["scf_convergence"] is EffectiveSettingState.not_stated
        _upload(session, calc, _JOB3_DECK, ArtifactKind.input)
        refresh_output_log_rows(session, calc)
        assert _states(session, calc)["scf_convergence"] is EffectiveSettingState.reported  # rows always win


def test_the_gaussian_scf_rule_is_for_gaussian_09_and_16_only(db_conn):
    log = _DEFAULT_LOG.replace("# sp b3lyp/def2svp", "# sp b3lyp/def2svp scf=verytight", 1)
    assert log != _DEFAULT_LOG
    with Session(db_conn) as session, session.begin():
        for version, warns in (("16", True), ("09", True), ("03", False)):
            calc = _calc(session, software="gaussian", version=version, method="B3LYP", basis="def2-SVP", calc_type=CalculationType.sp)
            assert bool(_differs(_upload(session, calc, log))) is warns, version


@pytest.mark.parametrize(("reported", "warns"), [("1.00D-10", False), ("1.00D-08", True)])
def test_an_explicit_conver_must_be_reported_as_ten_to_the_minus_n(db_conn, reported, warns):
    log = _DEFAULT_LOG.replace("# sp b3lyp/def2svp", "# sp b3lyp/def2svp scf=conver=10", 1)
    log = log.replace("Requested convergence on RMS density matrix=1.00D-08", f"Requested convergence on RMS density matrix={reported}", 1)
    assert log != _DEFAULT_LOG
    with Session(db_conn) as session, session.begin():
        calc = _g16_calc(session, method="B3LYP")
        found = _differs(_upload(session, calc, log))
        assert bool(found) is warns
        if warns:
            assert found[0].context["depositor_supplied"]["requested_value"] == "conver=10"


@pytest.mark.parametrize(
    ("requested", "conver", "reported", "expected"),
    [
        ("very_tight", None, "1e-08", 1),
        ("very_tight", None, "1e-06", 1),  # looser than tight: contradicts too
        ("very_tight", None, "1e-09", 0),  # tighter than tight: consistent with a stricter request
        ("very_tight", None, "1e-10", 0),
        ("extreme", None, "1e-08", 1),
        ("tight", None, "1e-08", 0),
        ("tight", None, "1e-05", 0),  # tight's threshold is not judged below the ordering rule
        ("loose", None, "1e-08", 0),
        (None, None, "1e-08", 0),
        ("very_tight", None, None, 0),  # nothing reported, nothing to compare
        (None, "10", "1e-10", 0),
        (None, "10", "1e-08", 1),
        ("tight", "6", "1e-06", 0),  # Conver=N wins over the keyword
        ("very_tight", "10", "1e-10", 0),
        (None, "ten", "1e-10", 0),
    ],
)
def test_the_gaussian_scf_ordering_rule(requested, conver, reported, expected):
    from app.services.parameter_reconciliation import gaussian_scf_disagreements

    assert len(gaussian_scf_disagreements(requested, conver, reported)) == expected

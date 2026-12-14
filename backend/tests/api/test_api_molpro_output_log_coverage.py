"""A Molpro output log is read for every part a Gaussian or ORCA log is, and a part a file does not yield is named.

The ``uccsd_t_optg``, ``mrci_f12_nh2`` and ``ccsd_t_n2h4`` fixtures are real logs trimmed to the sections read.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db.models.calculation import CalculationInputGeometry, CalculationParameter, CalculationSPResult
from app.db.models.common import ArtifactKind, CalculationInputGeometrySource, ParameterStatementKind
from app.db.models.geometry import GeometryAtom
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import (  # noqa: F401  (stub_store_artifact is a fixture)
    CH4_ENERGY,
    CH4_LOG,
    XYZ_CH4,
    stub_store_artifact,
)

COVERAGE = "output_log_not_fully_read"
DISAGREES = "level_of_theory_disagrees_with_artifact"
MISMATCH = "sp_energy_payload_log_mismatch"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "molpro"
OPTG_LOG = (FIXTURES / "uccsd_t_optg" / "input.out").read_bytes()
MRCI_F12_LOG = (FIXTURES / "mrci_f12_nh2" / "input.out").read_bytes()
MRCI_LOG = (FIXTURES / "mrci" / "nh2_radical" / "input.out").read_bytes()
CCSD_T_LOG = (FIXTURES / "ccsd_t_n2h4" / "input.out").read_bytes()
CCSD_T_ENERGY = -111.740673932190


def _xyz(elements: str) -> str:
    rows = "\n".join(f"{el} {i * 5.0:.4f} 0.0 0.0" for i, el in enumerate(elements))
    return f"{len(elements)}\nplaceholder\n{rows}"


def _create(
    client,
    calc_type: str,
    *,
    method: str,
    basis: str,
    smiles: str = "C",
    multiplicity: int = 1,
    xyz: str = XYZ_CH4,
    sp_energy: float | None = None,
    core_treatment: str | None = None,
    spin_treatment: str | None = None,
) -> int:
    level: dict = {"method": method, "basis": basis}
    if core_treatment is not None:
        level["core_treatment"] = core_treatment
    if spin_treatment is not None:
        level["spin_treatment"] = spin_treatment
    calc: dict = {"type": calc_type, "software_release": {"name": "Molpro", "version": "2022.2"}, "level_of_theory": level}
    if calc_type == "sp" and sp_energy is not None:
        calc["sp_result"] = {"electronic_energy_hartree": sp_energy}
    if calc_type == "opt":
        calc["opt_result"] = {"converged": True}
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
            "geometry": {"xyz_text": xyz},
            "calculation": calc,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, log: bytes) -> list[dict]:
    artifact = {"kind": "output_log", "filename": "job.out", "content_base64": base64.b64encode(log).decode("ascii")}
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [artifact]})
    assert resp.status_code == 201, resp.text
    return resp.json()["warnings"]


def _of(warnings: list[dict], code: str) -> list[dict]:
    return [w for w in warnings if w["code"] == code]


def _ch4(client, method: str, basis: str = "cc-pVTZ-F12", **kwargs) -> list[dict]:
    calc_id = _create(client, "sp", method=method, basis=basis, sp_energy=CH4_ENERGY, **kwargs)
    return _attach(client, calc_id, CH4_LOG)


# ---------------------------------------------------------------------------
# level of theory
# ---------------------------------------------------------------------------


CH4_F12B_ENERGY = -40.454357142403


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("method", "energy"),
    [
        ("CCSD(T)-F12", CH4_ENERGY),
        ("CCSD(T)-F12a", CH4_ENERGY),
        ("CCSD(T)-F12b", CH4_F12B_ENERGY),
        ("ccsd(t)-f12a", CH4_ENERGY),
        ("UCCSD(T)-F12a", CH4_ENERGY),
    ],
)
def test_declared_f12_level_agrees_with_a_ccsd_t_f12_job_and_its_energy(client, method, energy) -> None:
    calc_id = _create(client, "sp", method=method, basis="cc-pVTZ-F12", sp_energy=energy)
    warnings = _attach(client, calc_id, CH4_LOG)
    assert [w["code"] for w in warnings if w["code"] in (DISAGREES, COVERAGE, MISMATCH)] == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(("method", "energy"), [("CCSD(T)-F12b", CH4_ENERGY), ("CCSD(T)-F12a", CH4_F12B_ENERGY)])
def test_energy_of_the_other_f12_convention_is_a_mismatch(client, method, energy) -> None:
    calc_id = _create(client, "sp", method=method, basis="cc-pVTZ-F12", sp_energy=energy)
    warnings = _attach(client, calc_id, CH4_LOG)
    assert MISMATCH in [w["code"] for w in warnings]
    assert _of(warnings, DISAGREES) == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("alias", "declared", "component"),
    [
        (b"vtz-f12", "cc-pVTZ-F12", None),
        (b"vtz-f12", "cc-pVQZ-F12", "basis"),
        (b"VTZ-F12", "cc-pVTZ-F12", None),
    ],
)
def test_a_short_basis_name_is_the_set_it_stands_for(client, alias, declared, component) -> None:
    log = CH4_LOG.replace(b" basis=cc-pvtz-f12\n", b" basis=" + alias + b"\n", 1).replace(
        b"SETTING BASIS          =    CC-PVTZ-F12", b"SETTING BASIS          =    VTZ-F12", 1
    )
    assert b"basis=" + alias in log and b"=    VTZ-F12" in log
    calc_id = _create(client, "sp", method="CCSD(T)-F12a", basis=declared, sp_energy=CH4_ENERGY)
    warnings = _attach(client, calc_id, log)
    assert [w["context"]["component"] for w in _of(warnings, DISAGREES)] == ([component] if component else [])
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_short_basis_name_outside_the_table_is_not_checked_and_is_named(client) -> None:
    log = CH4_LOG.replace(b" basis=cc-pvtz-f12\n", b" basis=avtz-f12\n", 1).replace(
        b"SETTING BASIS          =    CC-PVTZ-F12", b"SETTING BASIS          =    AVTZ-F12", 1
    )
    assert b"basis=avtz-f12" in log
    calc_id = _create(client, "sp", method="CCSD(T)-F12a", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    warnings = _attach(client, calc_id, log)
    assert _of(warnings, DISAGREES) == []
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["level_of_theory_check"]}


def _n2h3_sp_log(command: bytes) -> bytes:
    """The open-shell CCSD(T) log as a single point run with ``command``."""
    assert OPTG_LOG.count(b" uccsd(t);\n") == 1 and OPTG_LOG.count(b" optg;\n") == 1
    return OPTG_LOG.replace(b" uccsd(t);\n", b" " + command + b";\n").replace(b" optg;\n", b"\n")


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("command", "declared", "disagrees"),
    [
        (b"uccsd(t)", "UCCSD(T)", False),
        (b"uccsd(t)", "RCCSD(T)", True),
        (b"rccsd(t)", "RCCSD(T)", False),
        (b"rccsd(t)", "UCCSD(T)", True),
        (b"uccsd(t)", "CCSD(T)", False),
        (b"rccsd(t)", "CCSD(T)", False),
        (b"uccsd(t)", "ROCCSD(T)", False),
    ],
)
def test_open_shell_variant_disagrees_only_when_the_declaration_states_the_other_one(
    client, command, declared, disagrees
) -> None:
    calc_id = _create(
        client, "sp", method=declared, basis="aug-cc-pVTZ", smiles="N[NH]", multiplicity=2, xyz=_xyz("NNHHH")
    )
    found = _of(_attach(client, calc_id, _n2h3_sp_log(command)), DISAGREES)
    if not disagrees:
        assert found == []
        return
    (warning,) = found
    assert warning["context"]["component"] == "method"
    assert warning["context"]["depositor_supplied"] == {"declared_value": declared, "observed_value": command.decode()}


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("command", "declared", "spin_treatment", "observed"),
    [
        (b"uccsd(t)", "CCSD(T)", "restricted_open", None),
        (b"uccsd(t)", "UCCSD(T)", "restricted_open", None),
        (b"rccsd(t)", "CCSD(T)", "restricted_open", None),
        (b"rccsd(t)", "RCCSD(T)", "restricted_open", None),
        (b"uccsd(t)", "CCSD(T)", "unknown", None),
        (b"uccsd(t)", "CCSD(T)", None, None),
        (b"uccsd(t)", "CCSD(T)", "restricted", "restricted_open"),
        (b"uccsd(t)", "CCSD(T)", "unrestricted", "restricted_open"),
        (b"uccsd(t)", "UCCSD(T)", "unrestricted", "restricted_open"),
        (b"rccsd(t)", "CCSD(T)", "unrestricted", "restricted_open"),
    ],
)
def test_doublet_spin_treatment_is_compared_with_the_scf_reference_of_the_deck(
    client, command, declared, spin_treatment, observed
) -> None:
    calc_id = _create(
        client, "sp", method=declared, basis="aug-cc-pVTZ", smiles="N[NH]", multiplicity=2, xyz=_xyz("NNHHH"),
        spin_treatment=spin_treatment,
    )
    found = _of(_attach(client, calc_id, _n2h3_sp_log(command)), DISAGREES)
    if observed is None:
        assert found == []
        return
    (warning,) = found
    assert warning["context"] == {
        "component": "spin_treatment",
        "software": "molpro",
        "observed_in": "output_log",
        "depositor_supplied": {"declared_value": spin_treatment, "observed_value": observed},
    }


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("spin_treatment", "observed"),
    [("restricted", None), ("unknown", None), (None, None), ("restricted_open", "restricted"), ("unrestricted", "restricted")],
)
def test_singlet_molpro_cc_deck_spin_treatment_is_compared_with_the_restricted_reference(
    client, spin_treatment, observed
) -> None:
    found = _of(_ch4(client, "CCSD(T)-F12a", spin_treatment=spin_treatment), DISAGREES)
    if observed is None:
        assert found == []
        return
    (warning,) = found
    assert warning["context"]["component"] == "spin_treatment"
    assert warning["context"]["depositor_supplied"] == {"declared_value": spin_treatment, "observed_value": observed}


@pytest.mark.usefixtures("stub_store_artifact")
def test_multireference_deck_states_no_reference(client) -> None:
    calc_id = _create(
        client, "sp", method="MRCI", basis="cc-pVTZ", smiles="[NH2]", multiplicity=2, xyz=_xyz("NHH"),
        spin_treatment="unrestricted",
    )
    assert _of(_attach(client, calc_id, MRCI_LOG), DISAGREES) == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize("declared", ["UCCSD(T)-F12a", "RCCSD(T)-F12a"])
def test_closed_shell_command_states_no_open_shell_variant(client, declared) -> None:
    assert _of(_ch4(client, declared), DISAGREES) == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("log", "declared", "basis", "observed"),
    [
        ("ccsd_t", "HF", "aug-cc-pVQZ", "ccsd(t)"),
        ("mrci", "CASSCF", "cc-pVTZ", "mrci"),
        ("mrci", "RHF", "cc-pVTZ", "mrci"),
    ],
)
def test_an_earlier_step_of_the_deck_does_not_agree_with_the_declaration(client, log, declared, basis, observed) -> None:
    if log == "ccsd_t":
        calc_id = _create(client, "sp", method=declared, basis=basis, smiles="NN", xyz=_xyz("NNHHHH"))
        warnings = _attach(client, calc_id, CCSD_T_LOG)
    else:
        calc_id = _create(client, "sp", method=declared, basis=basis, smiles="[NH2]", multiplicity=2, xyz=_xyz("NHH"))
        warnings = _attach(client, calc_id, MRCI_LOG)
    (warning,) = _of(warnings, DISAGREES)
    assert warning["context"]["depositor_supplied"] == {"declared_value": declared, "observed_value": observed}


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_different_method_is_reported_as_it_is_for_gaussian(client) -> None:
    warnings = _ch4(client, "MP2")
    (warning,) = _of(warnings, DISAGREES)
    assert warning["field"] == "level_of_theory"
    assert warning["context"] == {
        "component": "method",
        "software": "molpro",
        "observed_in": "output_log",
        "depositor_supplied": {"declared_value": "MP2", "observed_value": "ccsd(t)-f12"},
    }
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_different_basis_is_reported_as_it_is_for_gaussian(client) -> None:
    warnings = _ch4(client, "CCSD(T)-F12a", basis="cc-pVQZ-F12")
    (warning,) = _of(warnings, DISAGREES)
    assert warning["context"]["component"] == "basis"
    assert warning["context"]["depositor_supplied"] == {"declared_value": "cc-pVQZ-F12", "observed_value": "cc-pvtz-f12"}
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_deck_with_a_command_outside_the_table_is_not_checked_and_is_named(client) -> None:
    log = CH4_LOG.replace(b" ccsd(t)-f12;\n", b" ccsd(t)-f12;\n expec,qm;\n", 1)
    assert log != CH4_LOG
    calc_id = _create(client, "sp", method="MP2", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    warnings = _attach(client, calc_id, log)
    assert _of(warnings, DISAGREES) == []
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["level_of_theory_check"]}


@pytest.mark.usefixtures("stub_store_artifact")
def test_declared_core_treatment_is_compared_with_the_core_the_log_reports(client) -> None:
    assert _of(_ch4(client, "CCSD(T)-F12a", core_treatment="frozen_core"), DISAGREES) == []
    (warning,) = _of(_ch4(client, "CCSD(T)-F12b", core_treatment="all_electron"), DISAGREES)
    assert warning["context"]["component"] == "core_treatment"
    assert warning["context"]["depositor_supplied"] == {"declared_value": "all_electron", "observed_value": "frozen_core"}


@pytest.mark.usefixtures("stub_store_artifact")
def test_core_treatment_is_not_compared_when_the_level_is_not_determinable(client) -> None:
    log = CH4_LOG.replace(b" ccsd(t)-f12;\n", b" ccsd(t)-f12;\n expec,qm;\n", 1)
    assert log != CH4_LOG
    calc_id = _create(
        client, "sp", method="CCSD(T)-F12a", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY, core_treatment="all_electron"
    )
    assert _of(_attach(client, calc_id, log), DISAGREES) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_frozen_core_is_stored_as_a_reported_setting(client) -> None:
    calc_id = _create(client, "sp", method="CCSD(T)-F12a", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    _attach(client, calc_id, CH4_LOG)
    (row,) = client._db_session.scalars(
        select(CalculationParameter).where(
            CalculationParameter.calculation_id == calc_id, CalculationParameter.canonical_key == "core.frozen"
        )
    ).all()
    assert (row.canonical_value, row.statement_kind) == ("frozen_core", ParameterStatementKind.reported)


@pytest.mark.usefixtures("stub_store_artifact")
def test_level_shift_and_print_option_are_stored_from_a_molpro_log(client) -> None:
    calc_id = _create(client, "sp", method="CCSD(T)-F12a", basis="cc-pVTZ-F12", sp_energy=CH4_ENERGY)
    warnings = _attach(client, calc_id, CH4_LOG)
    rows = client._db_session.scalars(
        select(CalculationParameter).where(
            CalculationParameter.calculation_id == calc_id,
            CalculationParameter.canonical_key.in_(("scf.level_shift", "output.verbosity")),
        )
    ).all()
    assert [r.canonical_key for r in rows] == ["scf.level_shift"]
    (shift,) = rows
    assert (shift.canonical_value, shift.statement_kind, shift.artifact_kind) == (
        "closed=0.0,open=0.0,gap_min=0.3",
        ParameterStatementKind.reported,
        ArtifactKind.output_log,
    )
    (gprint,) = client._db_session.scalars(
        select(CalculationParameter).where(
            CalculationParameter.calculation_id == calc_id, CalculationParameter.raw_key == "gprint"
        )
    ).all()
    assert (gprint.raw_value, gprint.canonical_key, gprint.section, gprint.statement_kind, gprint.artifact_kind) == (
        "orbitals",
        None,
        "output",
        ParameterStatementKind.requested,
        ArtifactKind.output_log,
    )
    assert {w["code"] for w in warnings} & {
        "parameter_disagrees_with_artifact",
        "input_deck_disagrees_with_output_log",
        DISAGREES,
    } == set()


# ---------------------------------------------------------------------------
# starting geometry of an optimisation
# ---------------------------------------------------------------------------


def _create_n2h3_opt(client) -> int:
    return _create(
        client, "opt", method="CCSD(T)", basis="aug-cc-pVTZ", smiles="N[NH]", multiplicity=2, xyz=_xyz("NNHHH")
    )


@pytest.mark.usefixtures("stub_store_artifact")
def test_optimisation_log_gives_the_starting_geometry_and_earns_no_warning(client) -> None:
    calc_id = _create_n2h3_opt(client)
    warnings = _attach(client, calc_id, OPTG_LOG)
    assert _of(warnings, COVERAGE) == []
    assert _of(warnings, DISAGREES) == []

    (link,) = client._db_session.scalars(
        select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
    ).all()
    assert link.source is CalculationInputGeometrySource.extracted_from_artifact
    atoms = client._db_session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == link.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [a.element.strip() for a in atoms] == ["N", "N", "H", "H", "H"]
    assert (atoms[2].x, atoms[2].y, atoms[2].z) == pytest.approx((0.34120000, -0.19564900, -0.27706100), abs=1e-7)


@pytest.mark.usefixtures("stub_store_artifact")
def test_optimisation_log_whose_echoed_geometry_is_not_the_one_run_names_the_starting_geometry(client) -> None:
    log = OPTG_LOG.replace(b" N      -1.38277000", b" N      -1.48277000", 1)
    assert log != OPTG_LOG
    calc_id = _create_n2h3_opt(client)
    (coverage,) = _of(_attach(client, calc_id, log), COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["input_geometry"]}
    assert client._db_session.scalars(
        select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
    ).all() == []


# ---------------------------------------------------------------------------
# single-point energy
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stub_store_artifact")
def test_plain_ccsd_t_single_point_is_read_in_full(client) -> None:
    calc_id = _create(
        client, "sp", method="CCSD(T)", basis="aug-cc-pVQZ", smiles="NN", xyz=_xyz("NNHHHH"), sp_energy=CCSD_T_ENERGY
    )
    warnings = _attach(client, calc_id, CCSD_T_LOG)
    assert _of(warnings, COVERAGE) == []
    assert MISMATCH not in [w["code"] for w in warnings]


@pytest.mark.usefixtures("stub_store_artifact")
def test_plain_ccsd_t_energy_that_differs_from_the_log_is_warned(client) -> None:
    calc_id = _create(
        client, "sp", method="CCSD(T)", basis="aug-cc-pVQZ", smiles="NN", xyz=_xyz("NNHHHH"), sp_energy=CCSD_T_ENERGY + 0.01
    )
    assert MISMATCH in [w["code"] for w in _attach(client, calc_id, CCSD_T_LOG)]


def _nh2(client, log: bytes, method: str, basis: str, energy: float | None) -> tuple[int, list[dict]]:
    calc_id = _create(
        client, "sp", method=method, basis=basis, smiles="[NH2]", multiplicity=2, xyz=_xyz("NHH"), sp_energy=energy
    )
    return calc_id, _attach(client, calc_id, log)


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("log", "method", "basis", "energy"),
    [
        ("mrci", "MRCI", "cc-pVTZ", -55.786531070962),
        ("mrci", "MRCI+Q", "cc-pVTZ", -55.79346542),
        ("mrci_f12", "MRCI-F12", "aug-cc-pVTZ-F12", -55.809235529505),
        ("mrci_f12", "MRCI-F12+Q", "aug-cc-pVTZ-F12", -55.81675073),
    ],
)
def test_multireference_energy_is_compared_with_the_line_the_declared_method_names(
    client, log, method, basis, energy
) -> None:
    text = MRCI_LOG if log == "mrci" else MRCI_F12_LOG
    _, warnings = _nh2(client, text, method, basis, energy)
    assert [w["code"] for w in warnings if w["code"] in (DISAGREES, COVERAGE, MISMATCH)] == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("log", "method", "basis", "energy", "log_energy"),
    [
        ("mrci", "MRCI", "cc-pVTZ", -55.79346542, -55.786531070962),
        ("mrci", "MRCI+Q", "cc-pVTZ", -55.786531070962, -55.79346542),
        ("mrci_f12", "MRCI-F12", "aug-cc-pVTZ-F12", -55.81675073, -55.809235529505),
        ("mrci_f12", "MRCI-F12+Q", "aug-cc-pVTZ-F12", -55.809235529505, -55.81675073),
        ("mrci_f12", "MRCI-F12", "aug-cc-pVTZ-F12", -55.808671728793, -55.809235529505),
    ],
)
def test_multireference_energy_of_the_other_declared_form_is_a_mismatch(
    client, log, method, basis, energy, log_energy
) -> None:
    text = MRCI_LOG if log == "mrci" else MRCI_F12_LOG
    _, warnings = _nh2(client, text, method, basis, energy)
    (mismatch,) = _of(warnings, MISMATCH)
    assert mismatch["context"]["log_hartree"] == pytest.approx(log_energy, abs=1e-12)
    assert _of(warnings, DISAGREES) == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("method", "energy"), [("MRCI-F12", -55.809235529505), ("MRCI-F12+Q", -55.81675073)]
)
def test_multireference_energy_is_filled_from_the_line_the_declared_method_names(client, method, energy) -> None:
    calc_id, warnings = _nh2(client, MRCI_F12_LOG, method, "aug-cc-pVTZ-F12", None)
    assert _of(warnings, COVERAGE) == []
    row = client._db_session.get(CalculationSPResult, calc_id)
    assert row.electronic_energy_hartree == pytest.approx(energy, abs=1e-12)


@pytest.mark.usefixtures("stub_store_artifact")
def test_multireference_energy_printed_for_two_states_is_named_as_not_read(client) -> None:
    log = MRCI_LOG + b" Cluster corrected energies           -55.70000000 (Davidson, relaxed reference)\n"
    _, warnings = _nh2(client, log, "MRCI+Q", "cc-pVTZ", -55.79346542)
    assert MISMATCH not in [w["code"] for w in warnings]
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["single_point_energy"]}


# ---------------------------------------------------------------------------
# declared spellings
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize("suffix", ["+Q", "+davidson", "(Q)", "+Q(Davidson)", " + Q"])
@pytest.mark.parametrize(
    ("log", "base", "basis", "energy"),
    [
        ("mrci", "MRCI", "cc-pVTZ", -55.79346542),
        ("mrci", "MRCISD", "cc-pVTZ", -55.79346542),
        ("mrci_f12", "MRCI-F12", "aug-cc-pVTZ-F12", -55.81675073),
    ],
)
def test_every_davidson_spelling_agrees_and_is_compared_with_the_davidson_energy(
    client, log, base, basis, energy, suffix
) -> None:
    text = MRCI_LOG if log == "mrci" else MRCI_F12_LOG
    _, warnings = _nh2(client, text, base + suffix, basis, energy)
    assert [w["code"] for w in warnings if w["code"] in (DISAGREES, COVERAGE, MISMATCH)] == []
    calc_id, warnings = _nh2(client, text, base + suffix, basis, None)
    assert _of(warnings, COVERAGE) == []
    row = client._db_session.get(CalculationSPResult, calc_id)
    assert row.electronic_energy_hartree == pytest.approx(energy, abs=1e-12)


@pytest.mark.usefixtures("stub_store_artifact")
def test_mrcisd_is_mrci(client) -> None:
    _, warnings = _nh2(client, MRCI_LOG, "MRCISD", "cc-pVTZ", -55.786531070962)
    assert [w["code"] for w in warnings if w["code"] in (DISAGREES, COVERAGE, MISMATCH)] == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize("method", ["MRCI-F12+Pople", "MRCI-F12+ACPF", "MRCI+Q"])
def test_any_other_multireference_spelling_disagrees_and_its_energy_is_not_read(client, method) -> None:
    _, warnings = _nh2(client, MRCI_F12_LOG, method, "aug-cc-pVTZ-F12", -55.81675073)
    (warning,) = _of(warnings, DISAGREES)
    assert warning["context"]["component"] == "method"
    assert MISMATCH not in [w["code"] for w in warnings]
    (coverage,) = _of(warnings, COVERAGE)
    assert coverage["context"] == {"program": "molpro", "not_read": ["single_point_energy"]}


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("deck", "declared", "disagrees"),
    [
        (b"avtz", "AVTZ", False),
        (b"avtz", "aug-cc-pVTZ", False),
        (b"aug-cc-pvtz", "AVTZ", False),
        (b"aug-cc-pvtz", "avtz", False),
        (b"avtz", "AVQZ", True),
        (b"aug-cc-pvtz", "VTZ", True),
    ],
)
def test_a_declared_short_basis_name_is_the_set_it_stands_for(client, deck, declared, disagrees) -> None:
    log = _n2h3_sp_log(b"uccsd(t)")
    assert log.count(b" basis=aug-cc-pvtz\n") == 1 and log.count(b"=    AUG-CC-PVTZ\n") == 1
    log = log.replace(b" basis=aug-cc-pvtz\n", b" basis=" + deck + b"\n").replace(
        b"=    AUG-CC-PVTZ\n", b"=    " + deck.upper() + b"\n"
    )
    calc_id = _create(
        client, "sp", method="UCCSD(T)", basis=declared, smiles="N[NH]", multiplicity=2, xyz=_xyz("NNHHH")
    )
    warnings = _attach(client, calc_id, log)
    assert [w["context"]["component"] for w in _of(warnings, DISAGREES)] == (["basis"] if disagrees else [])
    assert _of(warnings, COVERAGE) == []


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("method", "energy", "mismatch"),
    [
        ("CCSD(T)-F12b/RI", CH4_F12B_ENERGY, False),
        ("CCSD(T)-F12b/RI", CH4_ENERGY, True),
        ("CCSD(T)-F12a/RI", CH4_ENERGY, False),
    ],
)
def test_f12_energy_follows_the_declared_method_as_the_level_check_reads_it(client, method, energy, mismatch) -> None:
    calc_id = _create(client, "sp", method=method, basis="cc-pVTZ-F12", sp_energy=energy)
    warnings = _attach(client, calc_id, CH4_LOG)
    assert _of(warnings, DISAGREES) == []
    assert (MISMATCH in [w["code"] for w in warnings]) is mismatch


@pytest.mark.usefixtures("stub_store_artifact")
def test_multireference_energy_is_not_read_from_a_job_that_optimises(client) -> None:
    assert MRCI_LOG.count(b" {mrci;\n") == 1
    log = MRCI_LOG.replace(b" {mrci;\n", b" optg;\n {mrci;\n")
    _, warnings = _nh2(client, log, "MRCI+Q", "cc-pVTZ", -55.79346542)
    assert MISMATCH not in [w["code"] for w in warnings]
    (coverage,) = _of(warnings, COVERAGE)
    assert "single_point_energy" in coverage["context"]["not_read"]

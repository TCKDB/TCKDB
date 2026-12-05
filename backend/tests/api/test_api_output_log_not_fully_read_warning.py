"""``output_log_not_fully_read``: an output log TCKDB stores but does not read in full earns one warning per
calculation, naming the program and what was not read, returned with the upload and stored on the calculation."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import (  # noqa: F401  (stub_store_artifact is a fixture)
    CH4_ENERGY,
    CH4_LOG,
    XYZ_CH4,
    stub_store_artifact,
)

CODE = "output_log_not_fully_read"
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
QCHEM_LOG = (
    b"                  Welcome to Q-Chem\n"
    b"     A Quantum Leap Into The Future Of Chemistry\n"
    b" Total energy in the final basis set =      -40.5183892000\n"
)
MOLPRO_MRCI_F12_LOG = (
    b" ***  PROGRAM SYSTEM MOLPRO  ***\n"
    b" Variables initialized (1), CPU time= 0.00 sec\n"
    b" ***,dummy\n"
    b" memory,752,m;\n"
    b" basis=aug-cc-pvtz-f12\n"
    b" {rhf; wf,10,1,0}\n"
    b" {mrci-f12; wf,10,1,0}\n"
    b" Commands initialized (1), CPU time= 0.00 sec\n"
    b" Cluster corrected energies  -40.11111111 (Davidson, relaxed reference)\n"
)
PSI4_LOG = (FIXTURES / "psi4" / "opt_freq_singlet.out").read_bytes()
XTB_LOG = (FIXTURES / "xtb" / "opt_freq_gfn2_ethanol.out").read_bytes()
EVERYTHING = ["charge_multiplicity", "level_of_theory_check", "program_version", "settings"]


def _log(content: bytes, filename: str = "job.out") -> dict:
    return {"kind": "output_log", "filename": filename, "content_base64": base64.b64encode(content).decode("ascii")}


def _calculation(calc_type: str, software: str, *, sp_energy: float | None = -40.5) -> dict:
    calc: dict = {
        "type": calc_type,
        "software_release": {"name": software, "version": "1.0"},
        "level_of_theory": {"method": "CCSD(T)-F12", "basis": "cc-pVTZ-F12"},
    }
    if calc_type == "sp" and sp_energy is not None:
        calc["sp_result"] = {"electronic_energy_hartree": sp_energy}
    if calc_type == "opt":
        calc["opt_result"] = {"converged": True}
    if calc_type == "freq":
        calc["freq_result"] = {"n_imag": 0}
    return calc


def _create(client, calc_type: str, software: str, *, sp_energy: float | None = -40.5) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": XYZ_CH4},
            "calculation": _calculation(calc_type, software, sp_energy=sp_energy),
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, *logs: bytes) -> list[dict]:
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [_log(content, f"job{i}.out") for i, content in enumerate(logs)]},
    )
    assert resp.status_code == 201, resp.text
    return [w for w in resp.json()["warnings"] if w["code"] == CODE]


def _stored(client, calc_id: int) -> list[DepositWarning]:
    return list(
        client._db_session.scalars(
            select(DepositWarning).where(
                DepositWarning.code == CODE,
                DepositWarning.record_type == SubmissionRecordType.calculation,
                DepositWarning.record_id == calc_id,
            )
        ).all()
    )


@pytest.mark.usefixtures("stub_store_artifact")
def test_qchem_log_is_stored_and_the_depositor_is_told_nothing_was_read(client) -> None:
    calc_id = _create(client, "sp", "Q-Chem")
    (warning,) = _attach(client, calc_id, QCHEM_LOG)

    assert warning["field"] == "artifacts"
    assert warning["context"] == {"program": "qchem", "not_read": sorted([*EVERYTHING, "single_point_energy"])}
    assert warning["message"] == render_message(CODE, warning["context"])
    assert "Q-Chem" in warning["message"] and "the single-point energy" in warning["message"]

    (stored,) = _stored(client, calc_id)
    assert stored.message == warning["message"]
    assert stored.context == warning["context"]

    ref = client._db_session.get(Calculation, calc_id).public_ref
    read = client.get(f"/api/v1/scientific/calculations/{ref}")
    assert read.status_code == 200, read.text[:500]
    (record_warnings,) = [r for r in read.json()["record_warnings"] if r["record_ref"] == ref]
    assert CODE in [item["code"] for item in record_warnings["items"]]


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("calc_type", "sp_energy", "extra"),
    [
        ("sp", -40.5, ["single_point_energy"]),
        ("sp", None, []),
        ("opt", None, ["input_geometry"]),
        ("freq", None, ["hessian"]),
    ],
)
def test_only_what_applies_to_the_calculation_type_is_named(client, calc_type, sp_energy, extra) -> None:
    calc_id = _create(client, calc_type, "Q-Chem", sp_energy=sp_energy)
    (warning,) = _attach(client, calc_id, QCHEM_LOG)
    assert warning["context"]["not_read"] == sorted([*EVERYTHING, *extra])


@pytest.mark.usefixtures("stub_store_artifact")
def test_two_logs_of_one_calculation_earn_one_warning(client) -> None:
    calc_id = _create(client, "opt", "Q-Chem")
    (warning,) = _attach(client, calc_id, QCHEM_LOG, QCHEM_LOG + b"second\n")
    assert warning["context"]["program"] == "qchem"
    assert len(_stored(client, calc_id)) == 1


@pytest.mark.usefixtures("stub_store_artifact")
def test_psi4_log_gives_charge_and_multiplicity_only(client) -> None:
    calc_id = _create(client, "opt", "Psi4")
    (warning,) = _attach(client, calc_id, PSI4_LOG)
    assert warning["context"] == {
        "program": "psi4",
        "not_read": ["input_geometry", "level_of_theory_check", "program_version", "settings"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_xtb_log_gives_the_program_version_only(client) -> None:
    calc_id = _create(client, "freq", "xtb")
    (warning,) = _attach(client, calc_id, XTB_LOG)
    assert warning["context"] == {
        "program": "xtb",
        "not_read": ["charge_multiplicity", "hessian", "level_of_theory_check", "settings"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_molpro_ccsd_t_f12_single_point_is_read_in_full(client) -> None:
    calc_id = _create(client, "sp", "Molpro", sp_energy=CH4_ENERGY)
    assert _attach(client, calc_id, CH4_LOG) == []
    assert _stored(client, calc_id) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_molpro_mrci_f12_single_point_energy_is_named_as_not_read(client) -> None:
    calc_id = _create(client, "sp", "Molpro")
    (warning,) = _attach(client, calc_id, MOLPRO_MRCI_F12_LOG)
    # The synthetic log has no version line either.
    assert warning["context"] == {"program": "molpro", "not_read": ["program_version", "single_point_energy"]}


@pytest.mark.usefixtures("stub_store_artifact")
@pytest.mark.parametrize(
    ("software", "fixture", "calc_type"),
    [
        ("Gaussian", "gaussian/sp_ub3lyp_g16.log", "sp"),
        ("ORCA", "orca/sp_dlpno_ccsdt_orca.out", "sp"),
    ],
)
def test_fully_read_programs_earn_no_warning(client, software, fixture, calc_type) -> None:
    calc_id = _create(client, calc_type, software)
    assert _attach(client, calc_id, (FIXTURES / fixture).read_bytes()) == []
    assert _stored(client, calc_id) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_input_deck_alone_earns_no_warning(client) -> None:
    calc_id = _create(client, "opt", "Q-Chem")
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [{**_log(b"$molecule\n0 1\nC 0 0 0\n$end\n", "job.in"), "kind": "input"}]},
    )
    assert resp.status_code == 201, resp.text
    assert CODE not in [w["code"] for w in resp.json()["warnings"]]


def _bundle(software: str, log: bytes) -> dict:
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": XYZ_CH4},
                "primary_calculation": {"key": "opt0", **_calculation("opt", software)},
                "additional_calculations": [
                    {"key": "sp0", **_calculation("sp", software), "artifacts": [_log(log, "sp0.out")]}
                ],
            }
        ],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_inline_log_in_a_computed_species_upload_is_warned_on_its_calculation(client) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle("Q-Chem", QCHEM_LOG))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    (warning,) = [w for w in body["warnings"] if w["code"] == CODE]
    assert warning["field"] == "calculations['sp0'].artifacts"
    assert warning["context"] == {"program": "qchem", "not_read": sorted([*EVERYTHING, "single_point_energy"])}
    sp_id = body["conformers"][0]["additional_calculations"][0]["calculation_id"]
    (stored,) = _stored(client, sp_id)
    assert stored.message == warning["message"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_inline_log_in_a_computed_reaction_upload_is_warned_on_its_calculation(client) -> None:
    from tests.api.test_api_scheme_frequency_level import _payload_with_aec_carriers

    payload = _payload_with_aec_carriers()
    species = payload["species"][0]
    species["calculations"].append(
        {
            "key": "nwchem-freq",
            "type": "freq",
            "geometry_key": species["calculations"][0].get("geometry_key"),
            "software_release": {"name": "NWChem", "version": "7.2"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "artifacts": [_log(b" Northwest Computational Chemistry Package (NWChem) 7.2.0\n", "freq.out")],
        }
    )
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == CODE]
    assert warning["field"] == "calculations['nwchem-freq'].artifacts"
    assert warning["context"] == {"program": "nwchem", "not_read": sorted([*EVERYTHING, "hessian"])}
    (stored,) = client._db_session.scalars(select(DepositWarning).where(DepositWarning.code == CODE)).all()
    assert stored.record_type is SubmissionRecordType.calculation
    assert client._db_session.get(Calculation, stored.record_id).type.value == "freq"


# ---------------------------------------------------------------------------
# Judged by what was read for this calculation, over all of its output logs
# ---------------------------------------------------------------------------

N2C3H7_XYZ = "12\nplaceholder\n" + "\n".join(
    f"{el} {i * 5.0:.4f} 0.0 0.0" for i, el in enumerate(["N", "N", "C", "C", "C", "H", "H", "H", "H", "H", "H", "H"])
)
GAUSSIAN_OPT_LOG = (FIXTURES / "gaussian" / "opt_g09.log").read_bytes()
OPT_NOTHING_READ = ["charge_multiplicity", "input_geometry", "level_of_theory_check", "program_version", "settings"]
ORCA_OPT_LOG = (FIXTURES / "orca" / "opt_orca.out").read_bytes()


def _create_opt(
    client,
    software: str,
    *,
    smiles: str = "[N]=NCCC",
    xyz: str = N2C3H7_XYZ,
    multiplicity: int = 2,
    method: str = "wb97xd",
) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
            "geometry": {"xyz_text": xyz},
            "calculation": {
                "type": "opt",
                "software_release": {"name": software, "version": "09"},
                "level_of_theory": {"method": method, "basis": "def2tzvp"},
                "opt_result": {"converged": True},
            },
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _current(client, calc_id: int) -> list[DepositWarning]:
    from app.services.deposit_warnings import current_warnings

    return list(
        client._db_session.scalars(
            current_warnings(
                select(DepositWarning).where(
                    DepositWarning.code == CODE,
                    DepositWarning.record_type == SubmissionRecordType.calculation,
                    DepositWarning.record_id == calc_id,
                )
            )
        ).all()
    )


@pytest.mark.usefixtures("stub_store_artifact")
def test_complete_gaussian_optimisation_log_earns_no_warning(client) -> None:
    calc_id = _create_opt(client, "Gaussian")
    assert _attach(client, calc_id, GAUSSIAN_OPT_LOG) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_log_that_yields_nothing_after_a_fully_read_one_earns_no_warning(client) -> None:
    calc_id = _create_opt(client, "Gaussian")
    assert _attach(client, calc_id, GAUSSIAN_OPT_LOG) == []
    assert _attach(client, calc_id, QCHEM_LOG) == []
    assert _current(client, calc_id) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_gaussian_log_cut_short_names_what_could_not_be_read(client) -> None:
    calc_id = _create_opt(client, "Gaussian")
    (warning,) = _attach(client, calc_id, GAUSSIAN_OPT_LOG[:600])
    assert warning["context"] == {"program": "gaussian", "not_read": OPT_NOTHING_READ}


@pytest.mark.usefixtures("stub_store_artifact")
def test_orca_log_cut_short_names_what_could_not_be_read(client) -> None:
    calc_id = _create_opt(client, "ORCA")
    (warning,) = _attach(client, calc_id, ORCA_OPT_LOG[:3000])
    assert warning["context"] == {"program": "orca", "not_read": OPT_NOTHING_READ}


@pytest.mark.usefixtures("stub_store_artifact")
def test_psi4_log_without_a_readable_charge_names_the_charge_and_multiplicity(client) -> None:
    calc_id = _create(client, "opt", "Psi4")
    (warning,) = _attach(client, calc_id, (FIXTURES / "psi4" / "io_error_truncated.out").read_bytes())
    assert warning["context"] == {"program": "psi4", "not_read": OPT_NOTHING_READ}


@pytest.mark.usefixtures("stub_store_artifact")
def test_xtb_log_without_a_readable_version_names_the_program_version(client) -> None:
    calc_id = _create(client, "freq", "xtb")
    (warning,) = _attach(client, calc_id, (FIXTURES / "xtb" / "g98_gfn2_ethanol.out").read_bytes())
    assert warning["context"] == {
        "program": "xtb",
        "not_read": ["charge_multiplicity", "hessian", "level_of_theory_check", "program_version", "settings"],
    }


@pytest.mark.usefixtures("stub_store_artifact")
def test_orca_hessian_is_named_until_a_hessian_is_stored(client) -> None:
    from tests.api.test_api_artifact_hessian_hook import ORCA_HESS, _multiplicity_for, _orca_frame_xyz, _smiles_for

    xyz = _orca_frame_xyz()
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": _smiles_for(xyz), "charge": 0, "multiplicity": _multiplicity_for(xyz)},
            "geometry": {"xyz_text": xyz},
            "calculation": {
                "type": "freq",
                "software_release": {"name": "ORCA", "version": "5.0"},
                "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            },
        },
    )
    assert resp.status_code == 201, resp.text
    calc_id = resp.json()["primary_calculation"]["calculation_id"]
    log = (FIXTURES / "orca" / "sp_dlpno_ccsdt_orca.out").read_bytes()

    (warning,) = _attach(client, calc_id, log)
    assert "hessian" in warning["context"]["not_read"]

    resp = client.post(
        artifacts_url(client, calc_id),
        json={
            "artifacts": [
                {"kind": "hessian", "filename": "ts.hess", "content_base64": base64.b64encode(ORCA_HESS).decode()},
                _log(log, "again.out"),
            ]
        },
    )
    assert resp.status_code == 201, resp.text
    assert all("hessian" not in w["context"]["not_read"] for w in resp.json()["warnings"] if w["code"] == CODE)
    assert all("hessian" not in row.context["not_read"] for row in _current(client, calc_id))


@pytest.mark.usefixtures("stub_store_artifact")
def test_later_logs_replace_the_warning_and_a_fully_read_log_retires_it(client) -> None:
    calc_id = _create_opt(client, "Gaussian")

    (first,) = _attach(client, calc_id, QCHEM_LOG)
    assert first["context"]["program"] == "qchem"
    (current,) = _current(client, calc_id)
    assert current.context == first["context"]

    (second,) = _attach(client, calc_id, PSI4_LOG)
    assert second["context"]["program"] == "psi4+qchem"
    assert set(second["context"]["not_read"]) == set(first["context"]["not_read"]) - {"charge_multiplicity"}
    (current,) = _current(client, calc_id)
    assert current.context == second["context"]

    assert _attach(client, calc_id, GAUSSIAN_OPT_LOG) == []
    assert _current(client, calc_id) == []
    assert len(_stored(client, calc_id)) == 2


@pytest.mark.usefixtures("stub_store_artifact")
def test_the_same_logs_in_one_request_give_the_same_result(client) -> None:
    calc_id = _create_opt(client, "Gaussian")
    assert _attach(client, calc_id, QCHEM_LOG, PSI4_LOG, GAUSSIAN_OPT_LOG) == []
    assert _current(client, calc_id) == []

    other = _create_opt(client, "Gaussian", smiles="C", xyz=XYZ_CH4, multiplicity=1)
    (together,) = _attach(client, other, QCHEM_LOG, PSI4_LOG)
    apart = _create_opt(client, "Gaussian", smiles="CC", xyz=_ETHANE, multiplicity=1)
    _attach(client, apart, QCHEM_LOG)
    (after,) = _attach(client, apart, PSI4_LOG)
    assert together["context"] == after["context"]


_ETHANE = "8\nethane\n" + "\n".join(f"{el} {i * 5.0:.4f} 0.0 0.0" for i, el in enumerate("CCHHHHHH"))


@pytest.mark.usefixtures("stub_store_artifact")
def test_complete_molpro_log_after_a_cut_one_retires_the_warning(client) -> None:
    calc_id = _create(client, "sp", "Molpro", sp_energy=CH4_ENERGY)
    cut = CH4_LOG[: CH4_LOG.index(b"!CCSD(T)-F12")]
    (first,) = _attach(client, calc_id, cut)
    assert "single_point_energy" in first["context"]["not_read"]

    assert _attach(client, calc_id, CH4_LOG) == []
    assert _current(client, calc_id) == []


@pytest.mark.usefixtures("stub_store_artifact")
def test_settings_read_through_the_declared_program_are_not_named(client) -> None:
    from app.services.ess_software_detection import detect_software_from_text

    log = b" MOLPRO\n" + b"\n" * 8100 + CH4_LOG
    assert detect_software_from_text(log.decode()) is None
    calc_id = _create(client, "sp", "Molpro", sp_energy=CH4_ENERGY)
    (warning,) = _attach(client, calc_id, log)
    assert warning["context"]["program"] == "molpro"
    assert "settings" not in warning["context"]["not_read"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_two_programs_on_one_calculation_name_only_what_neither_gave(client) -> None:
    calc_id = _create(client, "opt", "xtb")
    (warning,) = _attach(client, calc_id, PSI4_LOG, XTB_LOG)
    assert warning["context"] == {
        "program": "psi4+xtb",
        "not_read": ["input_geometry", "level_of_theory_check", "settings"],
    }
    assert "The Psi4 and xtb output files were stored" in warning["message"]
    assert warning["message"].endswith("from any of them, so what was deposited for these was not checked against "
                                       "the files and nothing was filled in from them.")


@pytest.mark.usefixtures("stub_store_artifact")
def test_level_of_theory_is_checked_for_gaussian_and_molpro_and_not_for_psi4(client) -> None:
    gaussian = _create_opt(client, "Gaussian", method="b3lyp")
    resp = client.post(artifacts_url(client, gaussian), json={"artifacts": [_log(GAUSSIAN_OPT_LOG)]})
    assert "level_of_theory_disagrees_with_artifact" in [w["code"] for w in resp.json()["warnings"]]

    molpro = _create_opt(client, "Molpro", smiles="C", xyz=XYZ_CH4, multiplicity=1)
    resp = client.post(artifacts_url(client, molpro), json={"artifacts": [_log(CH4_LOG)]})
    assert "level_of_theory_disagrees_with_artifact" in [w["code"] for w in resp.json()["warnings"]]
    assert CODE not in [w["code"] for w in resp.json()["warnings"]]

    psi4 = _create(client, "opt", "Psi4")
    resp = client.post(artifacts_url(client, psi4), json={"artifacts": [_log(PSI4_LOG)]})
    codes = [w["code"] for w in resp.json()["warnings"]]
    assert "level_of_theory_disagrees_with_artifact" not in codes
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == CODE]
    assert "level_of_theory_check" in warning["context"]["not_read"]


def _post_logs(client, calc_id: int, *logs: bytes) -> list[dict]:
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [_log(content, f"job{i}.out") for i, content in enumerate(logs)]},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["warnings"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_log_stored_without_being_read_does_not_vouch_for_a_later_one(client) -> None:
    import hashlib

    from app.db.models.calculation import CalculationArtifact
    from app.db.models.common import ArtifactKind

    calc_id = _create(client, "sp", "Q-Chem")
    client._db_session.add(
        CalculationArtifact(
            calculation_id=calc_id,
            kind=ArtifactKind.output_log,
            uri="s3://test-bucket/earlier",
            sha256=hashlib.sha256(QCHEM_LOG).hexdigest(),
            bytes=len(QCHEM_LOG),
            filename="network.out",
        )
    )
    client._db_session.flush()
    assert _current(client, calc_id) == []

    (warning,) = _attach(client, calc_id, QCHEM_LOG + b"\n")
    assert warning["context"] == {"program": "qchem", "not_read": sorted([*EVERYTHING, "single_point_energy"])}
    (row,) = _current(client, calc_id)
    assert row.context == warning["context"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_hessian_read_and_refused_with_its_own_warning_is_not_also_named(client) -> None:
    from tests.api.test_api_artifact_hessian_hook import GAUSSIAN_LOG, MOLPRO_NATOMS, _create_calc

    calc_id = _create_calc(client, natoms=MOLPRO_NATOMS)
    warnings = _post_logs(client, calc_id, GAUSSIAN_LOG)
    assert "hessian_not_stored_geometry_mismatch" in {w["code"] for w in warnings}
    for warning in warnings:
        if warning["code"] == CODE:
            assert "hessian" not in warning["context"]["not_read"]


@pytest.mark.usefixtures("stub_store_artifact")
def test_a_log_whose_job_could_not_be_bound_does_not_also_name_the_settings(client) -> None:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": "3\nwater\nO 0.0 0.0 0.117\nH 0.0 0.757 -0.469\nH 0.0 -0.757 -0.469"},
            "calculation": {
                "type": "sp",
                "software_release": {"name": "Gaussian", "version": "16"},
                "level_of_theory": {"method": "wB97XD", "basis": "def2-SVP"},
            },
        },
    )
    assert resp.status_code == 201, resp.text
    calc_id = resp.json()["primary_calculation"]["calculation_id"]
    warnings = _post_logs(client, calc_id, (FIXTURES / "gaussian" / "water_link1_g16.log").read_bytes())
    assert "output_log_job_not_bound" in {w["code"] for w in warnings}
    for warning in warnings:
        if warning["code"] == CODE:
            assert "settings" not in warning["context"]["not_read"]

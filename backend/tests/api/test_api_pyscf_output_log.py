"""A PySCF output log, end to end through the upload routes: stored on its banner and read for what its lines state."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import func, select
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationInputGeometry,
    CalculationParameter,
    CalculationSPResult,
)
from app.db.models.common import ArtifactKind, ParameterSource, ParameterStatementKind, SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.db.models.geometry import GeometryAtom
from app.db.models.species import SpeciesEntry
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (a fixture)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "pyscf"
BANNERED = [
    "success_closed_shell_opt.pyscf.log",
    "success_open_shell_freq.pyscf.log",
    "failed_opt_not_converged.pyscf.log",
    "failed_scf_not_converged.pyscf.log",
]
TRACEBACK = "failed_exception.pyscf.log"
CODE = "output_log_not_fully_read"
REFUSAL = "output_log_signature_unrecognized"

pytestmark = pytest.mark.usefixtures("stub_store_artifact")

WATER_XYZ = "3\nwater\nO 0.0 0.0 0.13\nH 0.0 0.77 -0.47\nH 0.0 -0.77 -0.47"
OH_XYZ = "2\nOH\nO 0.0 0.0 0.0\nH 0.0 0.0 0.9738"
LEVEL = {"method": "B3LYP", "basis": "STO-3G"}
RELEASE = {"name": "PySCF", "version": "2.13.1"}


def _artifact(name: str, *, kind: str = "output_log", filename: str | None = None) -> dict:
    data = (FIXTURES / name).read_bytes()
    return {"kind": kind, "filename": filename or name, "content_base64": base64.b64encode(data).decode("ascii")}


def _create(client) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1},
            "geometry": {"xyz_text": WATER_XYZ},
            "calculation": {"type": "opt", "software_release": RELEASE, "level_of_theory": LEVEL, "opt_result": {"converged": True}},
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _count(client, model) -> int:
    return client._db_session.scalar(select(func.count()).select_from(model))


@pytest.mark.parametrize("name", BANNERED)
def test_a_bannered_log_is_accepted_through_the_standalone_route(client, name) -> None:
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    (row,) = client._db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.calculation_id == calc_id))
    assert row.kind.value == "output_log"


def test_a_traceback_is_refused_as_an_output_log_and_nothing_is_stored(client, stub_store_artifact) -> None:  # noqa: F811
    calc_id = _create(client)
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(TRACEBACK)]})
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == REFUSAL
    assert "pyscf" in body["context"]["supported"] and body["context"]["window_bytes"] == 4096
    assert _count(client, CalculationArtifact) == 0
    assert stub_store_artifact == []


def test_the_same_traceback_is_accepted_as_ancillary_under_a_txt_name(client) -> None:
    calc_id = _create(client)
    resp = client.post(
        artifacts_url(client, calc_id),
        json={"artifacts": [_artifact(TRACEBACK, kind="ancillary", filename="failed_exception.txt")]},
    )
    assert resp.status_code == 201, resp.text
    assert _count(client, CalculationArtifact) == 1


def _bundle(log: dict) -> dict:
    return {
        "species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": OH_XYZ},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": RELEASE,
                    "level_of_theory": LEVEL,
                    "opt_result": {"converged": True},
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": RELEASE,
                        "level_of_theory": LEVEL,
                        "freq_result": {"n_imag": 0},
                        "artifacts": [log],
                    }
                ],
            }
        ],
    }


def test_a_bundle_with_an_inline_pyscf_freq_log_is_accepted_and_names_only_the_hessian_as_unread(client) -> None:
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(_artifact("success_open_shell_freq.pyscf.log")))
    assert resp.status_code == 201, resp.text
    calc_id = resp.json()["conformers"][0]["additional_calculations"][0]["calculation_id"]
    (row,) = client._db_session.scalars(select(CalculationArtifact).where(CalculationArtifact.calculation_id == calc_id))
    assert row.kind.value == "output_log"
    (stored,) = client._db_session.scalars(
        select(DepositWarning).where(
            DepositWarning.code == CODE,
            DepositWarning.record_type == SubmissionRecordType.calculation,
            DepositWarning.record_id == calc_id,
        )
    )
    assert stored.context["program"] == "pyscf"
    assert stored.context["not_read"] == ["hessian"]
    assert "PySCF" in stored.message


def test_a_bundle_with_an_inline_traceback_log_is_refused_whole(client, stub_store_artifact) -> None:  # noqa: F811
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(_artifact(TRACEBACK)))
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == REFUSAL
    assert "pyscf" in resp.json()["context"]["supported"]
    assert _count(client, CalculationArtifact) == 0
    assert _count(client, Calculation) == 0
    assert _count(client, SpeciesEntry) == 0
    assert stub_store_artifact == []


# ---------------------------------------------------------------------------
# What is read from each log
# ---------------------------------------------------------------------------

LEVEL_CODE = "level_of_theory_disagrees_with_artifact"
UNSTATED_RELEASE = {"name": "PySCF"}
OH_ENERGY = -74.6589066218241
#: The geometry the optimisation ended on: not the one it started from, so the starting one is linked.
OPTIMISED_WATER_XYZ = "3\nwater\nO 0.0 0.0 0.11\nH 0.0 0.75 -0.46\nH 0.0 -0.75 -0.46"


def _make(
    client,
    *,
    calc_type: str = "opt",
    xyz: str = WATER_XYZ,
    smiles: str = "O",
    multiplicity: int = 1,
    release: dict | None = None,
    level: dict | None = None,
    extra: dict | None = None,
) -> int:
    calculation = {
        "type": calc_type,
        "software_release": release or UNSTATED_RELEASE,
        "level_of_theory": level or LEVEL,
        **({"opt_result": {"converged": True}} if calc_type == "opt" else {}),
        **(extra or {}),
    }
    resp = client.post(
        "/api/v1/uploads/conformers",
        json={
            "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
            "geometry": {"xyz_text": xyz},
            "calculation": calculation,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, name: str):
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [_artifact(name)]})
    assert resp.status_code == 201, resp.text
    return resp


def _codes(resp) -> list[str]:
    return [w["code"] for w in resp.json()["warnings"]]


def _warning(resp, code: str) -> dict:
    (found,) = [w for w in resp.json()["warnings"] if w["code"] == code]
    return found


def _rows(client, calc_id: int) -> dict[str, CalculationParameter]:
    client._db_session.expire_all()
    return {
        row.raw_key: row
        for row in client._db_session.scalars(
            select(CalculationParameter).where(
                CalculationParameter.calculation_id == calc_id, CalculationParameter.source == ParameterSource.parser
            )
        )
    }


def _links(client, calc_id: int) -> list[CalculationInputGeometry]:
    client._db_session.expire_all()
    return list(
        client._db_session.scalars(
            select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
        )
    )


def _energy(client, calc_id: int) -> float | None:
    client._db_session.expire_all()
    row = client._db_session.get(CalculationSPResult, calc_id)
    return None if row is None else row.electronic_energy_hartree


@pytest.mark.parametrize(
    "name", ["success_closed_shell_opt.pyscf.log", "failed_opt_not_converged.pyscf.log", "failed_scf_not_converged.pyscf.log"]
)
def test_a_water_log_read_in_full_earns_no_coverage_or_level_warning(client, name) -> None:
    calc_id = _make(client)
    resp = _attach(client, calc_id, name)
    codes = _codes(resp)
    assert CODE not in codes
    assert not {LEVEL_CODE, "charge_mismatch", "multiplicity_mismatch"} & set(codes)
    assert not client._db_session.scalars(
        select(DepositWarning).where(DepositWarning.code == CODE, DepositWarning.record_id == calc_id)
    ).all()


def test_the_closed_shell_opt_log_gives_its_version_settings_and_starting_geometry(client) -> None:
    calc_id = _make(client, xyz=OPTIMISED_WATER_XYZ)
    resp = _attach(client, calc_id, "success_closed_shell_opt.pyscf.log")
    session = client._db_session
    session.expire_all()
    assert session.get(Calculation, calc_id).software_release.version == "2.13.1"
    assert "software_release_version_filled_from_artifact" in _codes(resp)

    rows = _rows(client, calc_id)
    tol, cycles, guess, symmetry = rows["SCF conv_tol"], rows["SCF max_cycles"], rows["initial guess"], rows["symmetry"]
    assert (tol.canonical_key, tol.canonical_value, tol.unit) == ("scf.tol_energy_eh", "1e-09", "Eh")
    assert (cycles.canonical_key, cycles.canonical_value) == ("scf.max_cycles", "50")
    assert (guess.canonical_key, guess.canonical_value) == ("guess.strategy", "minao")
    assert (symmetry.canonical_key, symmetry.canonical_value) == ("symmetry.disabled", "true")
    assert all(row.statement_kind is ParameterStatementKind.reported for row in rows.values())
    assert all(row.artifact_kind is ArtifactKind.output_log for row in rows.values())
    assert rows["damping factor"].canonical_key is None
    stored = " ".join(row.raw_value for row in rows.values())
    assert "0x" not in stored and "<tmp>" not in stored

    (link,) = _links(client, calc_id)
    atoms = session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == link.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [(a.element.strip(), a.x, a.y, a.z) for a in atoms] == [
        ("O", 0.0, 0.0, 0.13),
        ("H", 0.0, 0.77, -0.47),
        ("H", 0.0, -0.77, -0.47),
    ]


def test_the_scf_that_did_not_converge_reports_its_one_cycle_limit(client) -> None:
    calc_id = _make(client)
    _attach(client, calc_id, "failed_scf_not_converged.pyscf.log")
    assert _rows(client, calc_id)["SCF max_cycles"].canonical_value == "1"


# ---- single-point energy ---------------------------------------------------


def _sp_of_oh(client, energy: float | None) -> int:
    extra = {} if energy is None else {"sp_result": {"electronic_energy_hartree": energy}}
    return _make(client, calc_type="sp", xyz=OH_XYZ, smiles="[OH]", multiplicity=2, extra=extra)


def test_the_energy_of_a_one_scf_log_fills_a_single_point_that_has_none(client) -> None:
    calc_id = _sp_of_oh(client, None)
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    assert _energy(client, calc_id) == OH_ENERGY
    assert "sp_energy_filled_from_log" in _codes(resp)
    assert CODE not in _codes(resp)


def test_a_deposited_energy_the_log_confirms_earns_no_energy_warning(client) -> None:
    calc_id = _sp_of_oh(client, OH_ENERGY)
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    assert not [c for c in _codes(resp) if c.startswith("sp_energy")]
    assert CODE not in _codes(resp)


def test_a_deposited_energy_the_log_contradicts_is_warned(client) -> None:
    calc_id = _sp_of_oh(client, -74.0)
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    assert "sp_energy_payload_log_mismatch" in _codes(resp)


def test_an_scf_that_did_not_converge_fills_and_confirms_nothing(client) -> None:
    calc_id = _make(client, calc_type="sp", extra={"sp_result": {"electronic_energy_hartree": -75.0}})
    resp = _attach(client, calc_id, "failed_scf_not_converged.pyscf.log")
    assert not [c for c in _codes(resp) if c.startswith("sp_energy")]
    assert _energy(client, calc_id) == -75.0
    assert _warning(resp, CODE)["context"]["not_read"] == ["single_point_energy"]


def test_the_energy_of_an_optimisation_log_is_not_read(client) -> None:
    calc_id = _make(client, calc_type="sp", extra={"sp_result": {"electronic_energy_hartree": -75.0}})
    resp = _attach(client, calc_id, "success_closed_shell_opt.pyscf.log")
    assert not [c for c in _codes(resp) if c.startswith("sp_energy")]
    assert _energy(client, calc_id) == -75.0
    assert _warning(resp, CODE)["context"]["not_read"] == ["single_point_energy"]


# ---- charge, multiplicity and level of theory ------------------------------


def test_a_log_whose_spin_the_calculation_contradicts_is_warned_naming_pyscf(client) -> None:
    calc_id = _make(client, calc_type="sp")
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    warning = _warning(resp, "multiplicity_mismatch")
    assert warning["context"]["software"] == "pyscf"
    assert warning["message"] == render_message("multiplicity_mismatch", warning["context"])
    assert "charge_mismatch" not in _codes(resp)


def test_the_printed_spin_is_not_taken_for_the_multiplicity(client) -> None:
    # OH prints ``spin = 1``; a doublet is declared. Reading 1 as the multiplicity would contradict it.
    calc_id = _make(client, calc_type="sp", xyz=OH_XYZ, smiles="[OH]", multiplicity=2)
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    assert "multiplicity_mismatch" not in _codes(resp)


@pytest.mark.parametrize(("declared", "expected"), [("restricted", True), ("unrestricted", False)])
def test_the_scf_reference_is_compared_with_the_declared_spin_treatment(client, declared, expected) -> None:
    calc_id = _make(
        client,
        calc_type="sp",
        xyz=OH_XYZ,
        smiles="[OH]",
        multiplicity=2,
        level={**LEVEL, "spin_treatment": declared},
    )
    resp = _attach(client, calc_id, "success_open_shell_freq.pyscf.log")
    found = [w for w in resp.json()["warnings"] if w["code"] == LEVEL_CODE]
    assert bool(found) is expected
    if expected:
        assert found[0]["context"]["component"] == "spin_treatment"


def test_a_declared_basis_the_log_contradicts_is_warned(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "6-31G*"})
    resp = _attach(client, calc_id, "success_closed_shell_opt.pyscf.log")
    assert "basis" in {w["context"]["component"] for w in resp.json()["warnings"] if w["code"] == LEVEL_CODE}


def test_a_declared_method_the_log_contradicts_is_warned(client) -> None:
    calc_id = _make(client, level={"method": "PBE0", "basis": "STO-3G"})
    resp = _attach(client, calc_id, "success_closed_shell_opt.pyscf.log")
    assert "method" in {w["context"]["component"] for w in resp.json()["warnings"] if w["code"] == LEVEL_CODE}


def _attach_edited(client, calc_id: int, name: str, *edits: tuple[str, str]):
    """Attach a fixture log with every occurrence of each ``old`` line replaced by ``new``."""
    text = (FIXTURES / name).read_text()
    for old, new in edits:
        assert old in text, old
        text = text.replace(old, new)
    artifact = {
        "kind": "output_log",
        "filename": name,
        "content_base64": base64.b64encode(text.encode()).decode("ascii"),
    }
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": [artifact]})
    assert resp.status_code == 201, resp.text
    return resp


def _level_components(resp) -> set[str]:
    return {w["context"]["component"] for w in resp.json()["warnings"] if w["code"] == LEVEL_CODE}


OPT_LOG = "success_closed_shell_opt.pyscf.log"
FUNCTIONAL_LINE = "XC functionals = b3lyp"
BASIS_LINE = "basis = sto-3g"


def test_a_dispersion_suffixed_method_against_a_log_that_shows_no_dispersion_is_a_method_disagreement(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP-D3BJ", "basis": "STO-3G"})
    resp = _attach(client, calc_id, OPT_LOG)
    assert "method" in _level_components(resp)


DISPERSION_LOGS = {
    "d3bj": "disp_d3bj.pyscf.log",
    "d4": "disp_d4.pyscf.log",
    "none": "no_disp.pyscf.log",
    "suffix": "xc_suffix_d3bj.pyscf.log",
}


def _dispersion_components(client, declared: str, log: str, *edits: tuple[str, str]) -> set[str]:
    calc_id = _make(client, release=RELEASE, level={"method": declared, "basis": "def2-SVP"})
    resp = _attach_edited(client, calc_id, DISPERSION_LOGS[log], *edits)
    return _level_components(resp)


@pytest.mark.parametrize(
    ("declared", "log", "disagrees"),
    [
        ("B3LYP-D3BJ", "d3bj", False),
        ("B3LYP-D3BJ", "none", True),
        ("B3LYP-D4", "d4", False),
        ("B3LYP-D3BJ", "d4", True),
        ("B3LYP-D4", "d3bj", True),
        # A dispersion the log ran but the method name does not carry is not a disagreement, as for the other programs.
        ("B3LYP", "d3bj", False),
        ("B3LYP", "d4", False),
        ("B3LYP", "none", False),
        ("B3LYP-D3BJ", "suffix", False),
        ("B3LYP", "suffix", False),
        ("B3LYP-D4", "suffix", True),
    ],
)
def test_a_declared_dispersion_is_compared_with_the_one_the_log_prints(client, declared, log, disagrees) -> None:
    assert ("method" in _dispersion_components(client, declared, log)) is disagrees


def test_a_log_written_below_the_level_that_prints_the_dispersion_is_not_compared(client) -> None:
    components = _dispersion_components(client, "B3LYP-D3BJ", "none", ("[INPUT] verbose = 4", "[INPUT] verbose = 3"))
    assert "method" not in components


def test_a_log_with_no_completed_energy_evaluation_is_not_compared(client) -> None:
    components = _dispersion_components(client, "B3LYP-D3BJ", "none", ("converged SCF energy", "SCF energy"))
    assert "method" not in components


def test_a_dispersion_the_log_prints_is_compared_whatever_its_verbosity_line_says(client) -> None:
    components = _dispersion_components(client, "B3LYP-D4", "d3bj", ("[INPUT] verbose = 4", "[INPUT] verbose = 3"))
    assert "method" in components


def test_a_declared_functional_the_log_does_not_name_still_warns_when_a_dispersion_is_declared(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP-D3BJ", "basis": "STO-3G"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (FUNCTIONAL_LINE, "XC functionals = pbe0"))
    assert "method" in _level_components(resp)


def test_a_declared_method_the_pbe0_log_contradicts_is_warned(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "STO-3G"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (FUNCTIONAL_LINE, "XC functionals = pbe0"))
    assert "method" in _level_components(resp)


@pytest.mark.parametrize(
    ("printed_basis", "declared_basis"),
    [("ccpvdz", "cc-pVDZ"), ("631g*", "6-31G*"), ("631g*", "6-31G(d)"), ("6311g*", "6-311G*"), ("def2svp", "def2-SVP")],
)
def test_a_basis_spelled_the_way_pyscf_does_agrees_with_the_declared_one(client, printed_basis, declared_basis) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": declared_basis})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, f"basis = {printed_basis}"))
    assert LEVEL_CODE not in _codes(resp)


@pytest.mark.parametrize(
    ("printed", "declared"), [("wb97x_d", "wB97X-D"), ("wb97m_v", "wB97M-V"), ("camb3lyp", "CAM-B3LYP"), ("camb3lyp", "CAMB3LYP")]
)
def test_a_functional_spelled_the_way_libxc_does_agrees_with_the_declared_one(client, printed, declared) -> None:
    calc_id = _make(client, level={"method": declared, "basis": "STO-3G"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (FUNCTIONAL_LINE, f"XC functionals = {printed}"))
    assert LEVEL_CODE not in _codes(resp)


def test_a_clearly_different_known_basis_still_warns(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "cc-pVTZ"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, "basis = ccpvdz"))
    assert "basis" in _level_components(resp)


def test_a_basis_outside_the_known_spellings_that_differs_is_a_disagreement(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "cc-pVTZ"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, "basis = mybasis"))
    assert "basis" in _level_components(resp)


def _basis_warning(resp) -> dict:
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == LEVEL_CODE and w["context"]["component"] == "basis"]
    return warning["context"]["depositor_supplied"]


def test_an_uncatalogued_basis_the_declared_one_contradicts_is_warned(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "def2-SVP"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, "basis = lanl2dz"))
    context = _basis_warning(resp)
    assert context["declared_value"] == "def2-SVP" and context["observed_value"] == "lanl2dz"


def test_an_uncatalogued_basis_that_agrees_counts_as_a_level_check(client) -> None:
    calc_id = _make(
        client, calc_type="sp", xyz=OH_XYZ, smiles="[OH]", multiplicity=2, level={"method": "B3LYP", "basis": "LANL2DZ"}
    )
    resp = _attach_edited(
        client,
        calc_id,
        "success_open_shell_freq.pyscf.log",
        ("XC functionals = b3lyp", "XC functionals = notafunctional"),
        (BASIS_LINE, "basis = lanl2dz"),
    )
    assert LEVEL_CODE not in _codes(resp)
    unread = next((w["context"]["not_read"] for w in resp.json()["warnings"] if w["code"] == CODE), [])
    assert "level_of_theory_check" not in unread


def test_a_declared_uncatalogued_basis_against_a_known_one_warns(client) -> None:
    calc_id = _make(client, release=RELEASE, level={"method": "B3LYP", "basis": "lanl2dz"})
    resp = _attach(client, calc_id, "no_disp.pyscf.log")
    assert "basis" in _level_components(resp)


@pytest.mark.parametrize(
    ("printed", "declared"), [("pcseg1", "pcseg-1"), ("madef2svp", "ma-def2-SVP"), ("ccpvdzf12", "cc-pVDZ-F12")]
)
def test_an_uncatalogued_basis_pyscf_spells_without_hyphens_agrees(client, printed, declared) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": declared})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, f"basis = {printed}"))
    assert LEVEL_CODE not in _codes(resp)


def test_a_per_element_basis_is_still_not_compared(client) -> None:
    calc_id = _make(client, level={"method": "B3LYP", "basis": "cc-pVTZ"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (BASIS_LINE, "basis = {'O': 'sto-3g', 'H': '6-31g'}"))
    assert LEVEL_CODE not in _codes(resp)


def test_a_functional_that_is_not_a_known_method_is_not_a_disagreement(client) -> None:
    calc_id = _make(client, level={"method": "PBE0", "basis": "STO-3G"})
    resp = _attach_edited(client, calc_id, OPT_LOG, (FUNCTIONAL_LINE, "XC functionals = notafunctional"))
    assert "method" not in _level_components(resp)


# ---- the read side ----------------------------------------------------------

QCHEM_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "qchem"


def _qchem_echoed_xyz(name: str) -> list[list[str]]:
    import re

    from app.services import qchem_parameter_parser as q

    text = (QCHEM_FIXTURES / name).read_text()
    block = re.search(r"\$molecule\n\s*\d+\s+\d+\n(.*?)\$end", q.qchem_jobs(text)[0], re.S)
    return [line.split() for line in block.group(1).splitlines() if line.strip()]


def _qchem_calculation(client, name: str, *, calc_type: str, smiles: str, level: dict, release: dict) -> int:
    rows = _qchem_echoed_xyz(name)
    rows[0][3] = str(float(rows[0][3]) + 0.01)
    xyz = "\n".join([str(len(rows)), "q-chem", *(" ".join(row) for row in rows)])
    return _make(client, calc_type=calc_type, xyz=xyz, smiles=smiles, release=release, level=level)


def _attach_qchem(client, calc_id: int, name: str) -> None:
    resp = client.post(
        artifacts_url(client, calc_id),
        json={
            "artifacts": [
                {
                    "kind": "output_log",
                    "filename": name,
                    "content_base64": base64.b64encode((QCHEM_FIXTURES / name).read_bytes()).decode("ascii"),
                }
            ]
        },
    )
    assert resp.status_code == 201, resp.text


def _qchem_opt(client) -> int:
    return _qchem_calculation(
        client,
        "H2_opt.out",
        calc_type="opt",
        smiles="[H][H]",
        release={"name": "Q-Chem", "version": "5.1"},
        level={"method": "B3LYP", "basis": "6-31G*"},
    )


def _shape_of_keys(value):
    if isinstance(value, dict):
        return {key: _shape_of_keys(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape_of_keys(value[0])] if value else []
    return None


def test_a_pyscf_log_reads_back_in_the_shape_a_qchem_log_does(client) -> None:
    qchem_id = _qchem_opt(client)
    _attach_qchem(client, qchem_id, "H2_opt.out")
    pyscf_id = _make(client, xyz=OPTIMISED_WATER_XYZ)
    _attach(client, pyscf_id, "success_closed_shell_opt.pyscf.log")

    for path in ("parameters", "input-geometries"):
        left = client.get(f"/api/v1/calculations/{qchem_id}/{path}")
        right = client.get(f"/api/v1/calculations/{pyscf_id}/{path}")
        assert left.status_code == right.status_code == 200, (left.text, right.text)
        assert left.json() and right.json(), path
        assert _shape_of_keys(left.json()) == _shape_of_keys(right.json()), path
        assert {tuple(sorted(row)) for row in left.json()} == {tuple(sorted(row)) for row in right.json()}, path

    rows = client.get(f"/api/v1/calculations/{pyscf_id}/parameters").json()
    assert {row["source"] for row in rows} == {"parser"}

    left = client.get(f"/api/v1/scientific/calculations/{qchem_id}?include=parameters")
    right = client.get(f"/api/v1/scientific/calculations/{pyscf_id}?include=parameters")
    assert left.status_code == right.status_code == 200, (left.text, right.text)
    assert set(left.json()) == set(right.json())
    assert set(left.json()["record"]) == set(right.json()["record"])
    left_rows, right_rows = left.json()["record"]["parameters"], right.json()["record"]["parameters"]
    assert left_rows and right_rows
    assert {tuple(sorted(row)) for row in left_rows} == {tuple(sorted(row)) for row in right_rows}
    assert {row["statement_kind"] for row in right_rows} == {"reported"}
    assert {row["artifact_kind"] for row in right_rows} == {"output_log"}


def test_a_pyscf_single_point_reads_back_like_a_qchem_one(client) -> None:
    qchem_id = _qchem_calculation(
        client,
        "CH4_sp.out",
        calc_type="sp",
        smiles="C",
        release={"name": "Q-Chem", "version": "5.1"},
        level={"method": "wB97X-D3", "basis": "6-31+G(d,p)"},
    )
    _attach_qchem(client, qchem_id, "CH4_sp.out")
    pyscf_id = _sp_of_oh(client, None)
    _attach(client, pyscf_id, "success_open_shell_freq.pyscf.log")
    left = client.get(f"/api/v1/calculations/{qchem_id}/sp-result")
    right = client.get(f"/api/v1/calculations/{pyscf_id}/sp-result")
    assert left.status_code == right.status_code == 200, (left.text, right.text)
    assert set(left.json()) == set(right.json())
    assert right.json()["electronic_energy_hartree"] == OH_ENERGY

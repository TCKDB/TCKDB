"""A Q-Chem output log attached to a calculation, end to end through the upload routes.

Every case uses a real Q-Chem file (``tests/fixtures/qchem/README.md``); the geometry a calculation is created with is
taken from the file's own echoed input or standard orientation, so the log and the record describe one molecule.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationHessian,
    CalculationInputGeometry,
    CalculationParameter,
    CalculationSPResult,
)
from app.db.models.common import (
    ArtifactKind,
    CalculationInputGeometrySource,
    HessianSource,
    ParameterSource,
    ParameterStatementKind,
)
from app.db.models.geometry import GeometryAtom
from app.services import qchem_parameter_parser as q
from app.services.hessian_reanalysis import HessianPrintFormat, reanalyse_calculation
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_hessian_hook import _multiplicity_for, _smiles_for
from tests.api.test_api_artifact_sp_energy_hook import stub_store_artifact  # noqa: F401  (a fixture)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "qchem"
NOT_FULLY_READ = "output_log_not_fully_read"


def _bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _artifact(name: str, *, kind: str = "output_log", content: bytes | None = None) -> dict:
    data = _bytes(name) if content is None else content
    return {"kind": kind, "filename": name, "content_base64": base64.b64encode(data).decode("ascii")}


def _echoed_xyz(name: str, job: int = 1) -> str:
    """The Cartesian block a job echoes in its ``$molecule``, as XYZ text."""
    text = (FIXTURES / name).read_text()
    block = re.search(r"\$molecule\n\s*\d+\s+\d+\n(.*?)\$end", q.qchem_jobs(text)[job - 1], re.S)
    rows = [line.split() for line in block.group(1).splitlines() if line.strip()]
    return "\n".join([str(len(rows)), "q-chem", *(" ".join(row) for row in rows)])


def _frame_xyz(name: str) -> str:
    atoms = q.parse_hessian_reference_atoms((FIXTURES / name).read_text())
    return "\n".join([str(len(atoms)), "frame", *(f"{e} {x:.10f} {y:.10f} {z:.10f}" for e, x, y, z in atoms)])


def _conformer(
    *,
    xyz: str,
    smiles: str,
    multiplicity: int,
    calc_type: str,
    method: str,
    basis: str,
    software: dict | None = None,
    extra: dict | None = None,
) -> dict:
    calc = {
        "type": calc_type,
        "software_release": software or {"name": "Q-Chem", "version": "4.4"},
        "level_of_theory": {"method": method, "basis": basis},
        **(extra or {}),
    }
    return {
        "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
        "geometry": {"xyz_text": xyz},
        "calculation": calc,
        "label": "qchem-log",
    }


def _create(client, **kwargs) -> int:
    resp = client.post("/api/v1/uploads/conformers", json=_conformer(**kwargs))
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _attach(client, calc_id: int, *artifacts: dict):
    resp = client.post(artifacts_url(client, calc_id), json={"artifacts": list(artifacts)})
    assert resp.status_code == 201, resp.text
    return resp


def _codes(resp) -> list[str]:
    return [w["code"] for w in resp.json()["warnings"]]


def _rows(client, calc_id: int, kind: ArtifactKind | None = None) -> dict[str, CalculationParameter]:
    session = client._db_session
    session.expire_all()
    query = select(CalculationParameter).where(
        CalculationParameter.calculation_id == calc_id, CalculationParameter.source == ParameterSource.parser
    )
    if kind is not None:
        query = query.where(CalculationParameter.artifact_kind == kind)
    return {row.raw_key: row for row in session.scalars(query)}


def _hessian(client, calc_id: int) -> CalculationHessian | None:
    client._db_session.expire_all()
    return client._db_session.get(CalculationHessian, calc_id)


pytestmark = pytest.mark.usefixtures("stub_store_artifact")

ETHANE = {"smiles": "CC", "multiplicity": 1}
C2H6_LEVEL = {"method": "wB97X-D3", "basis": "6-311+G(d,p)"}


# ---------------------------------------------------------------------------
# An optimisation and a frequency job in one file, end to end
# ---------------------------------------------------------------------------


def _co_bundle() -> dict:
    level = {"method": "M08-SO", "basis": "def2-TZVP"}
    release = {"name": "Q-Chem"}
    log = _artifact("co.out")
    return {
        "species_entry": {"smiles": "[C-]#[O+]", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": _frame_xyz("co.out")},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": release,
                    "level_of_theory": level,
                    "opt_result": {"converged": True},
                    "artifacts": [log],
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": release,
                        "level_of_theory": level,
                        "freq_result": {
                            "n_imag": 0,
                            "modes": [{"mode_index": 1, "frequency_cm1": 2253.16, "is_imaginary": False}],
                        },
                        "artifacts": [log],
                    }
                ],
            }
        ],
    }


def test_an_opt_and_freq_log_round_trips_through_an_upload(client):
    resp = client.post("/api/v1/uploads/computed-species", json=_co_bundle())
    assert resp.status_code == 201, resp.text
    body = resp.json()
    conformer = body["conformers"][0]
    opt_id = conformer["primary_calculation"]["calculation_id"]
    freq_id = conformer["additional_calculations"][0]["calculation_id"]
    session = client._db_session
    session.expire_all()

    # The Hessian is the frequency job's, in hartree/bohr^2, bound to the geometry of its own standard orientation.
    hessian = session.get(CalculationHessian, freq_id)
    assert hessian is not None and hessian.source is HessianSource.parsed_log
    assert hessian.natoms == 2 and hessian.lower_triangle_hartree_bohr2[5] == 1.3172185
    atoms = session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == hessian.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [(a.element.strip(), a.z) for a in atoms] == [
        ("C", pytest.approx(-0.6422154002)),
        ("O", pytest.approx(0.4816615502)),
    ]

    # Its spectrum reproduces the frequency the log printed, to the precision the matrix was printed in.
    reanalysis = reanalyse_calculation(session, session.get(Calculation, freq_id))
    assert reanalysis.hessian_print_format == HessianPrintFormat.qchem_log.value
    assert reanalysis.within_tolerance is True and reanalysis.matched_count == 1

    # The optimisation's starting geometry is the frame the job was given, not its standard orientation.
    (link,) = session.scalars(select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == opt_id))
    start = session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == link.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert (start[0].element.strip(), start[0].x, start[1].x) == ("C", 1.05115, 2.17928)

    # Each calculation reads its own job's settings; the version, level and charge/multiplicity are read too.
    assert "XC_GRID" in _rows(client, opt_id, ArtifactKind.output_log)
    assert "SCF_GUESS" in _rows(client, freq_id, ArtifactKind.output_log)
    assert "SCF_GUESS" not in _rows(client, opt_id, ArtifactKind.output_log)
    assert session.get(Calculation, freq_id).software_release.version == "4.2.0"
    assert "software_release_version_filled_from_artifact" in _codes(resp)
    codes = _codes(resp)
    assert NOT_FULLY_READ not in codes
    assert not {"level_of_theory_disagrees_with_artifact", "charge_multiplicity_mismatch"} & set(codes)


# ---------------------------------------------------------------------------
# Frequency log of a single molecule
# ---------------------------------------------------------------------------


def test_a_44_frequency_log_stores_its_hessian_and_reads_its_settings(client):
    calc_id = _create(
        client,
        xyz=_echoed_xyz("C2H6_freq_QChem.out"),
        calc_type="freq",
        **ETHANE,
        **C2H6_LEVEL,
    )
    resp = _attach(client, calc_id, _artifact("C2H6_freq_QChem.out"))

    hessian = _hessian(client, calc_id)
    assert hessian is not None and hessian.natoms == 8 and hessian.lower_triangle_hartree_bohr2[0] == 0.5730729
    assert (hessian.parser_name, hessian.parser_version) == ("hessian", "1")

    reported = {
        row.raw_key: row
        for row in _rows(client, calc_id).values()
        if row.statement_kind is ParameterStatementKind.reported
    }
    assert (reported["quadrature grid"].canonical_key, reported["quadrature grid"].canonical_value) == (
        "grid.quality",
        "sg1",
    )
    assert reported["hessian_method"].canonical_value == "analytic"
    assert reported["DIIS error"].artifact_kind is ArtifactKind.output_log
    codes = _codes(resp)
    assert NOT_FULLY_READ not in codes and "level_of_theory_disagrees_with_artifact" not in codes
    assert not [c for c in codes if c.startswith("hessian_not_stored")]


LOG61 = "CH2OH_freq_QChem61.out"
CH2OH = {"smiles": "[CH2]O", "multiplicity": 2}
CH2OH_LEVEL = {"method": "wB97X-D3", "basis": "def2-TZVP"}


def test_a_61_log_stores_the_hessian_rebuilt_from_its_mass_weighted_block(client):
    calc_id = _create(
        client,
        xyz=_frame_xyz(LOG61),
        calc_type="freq",
        software={"name": "Q-Chem", "version": "6.1"},
        **CH2OH,
        **CH2OH_LEVEL,
    )
    resp = _attach(client, calc_id, _artifact(LOG61))

    hessian = _hessian(client, calc_id)
    assert hessian is not None and hessian.natoms == 5
    assert hessian.source is HessianSource.parsed_log
    assert (hessian.parser_name, hessian.parser_version) == ("qchem_mass_weighted_hessian", "1")
    codes = _codes(resp)
    assert not [c for c in codes if c.startswith("hessian_not_stored")]
    for warning in resp.json()["warnings"]:
        if warning["code"] == NOT_FULLY_READ:
            assert "hessian" not in warning["context"]["not_read"]


def test_qchem_spellings_and_prefixed_versions_land_on_one_software_release(client):
    refs = []
    for software in ({"name": "qchem", "version": "Q-Chem 6.1"}, {"name": "Q-Chem", "version": "6.1"}):
        calc_id = _create(client, xyz=_frame_xyz(LOG61), calc_type="freq", software=software, **CH2OH, **CH2OH_LEVEL)
        resp = _attach(client, calc_id, _artifact(LOG61))
        client._db_session.expire_all()
        calc = client._db_session.get(Calculation, calc_id)
        release = calc.software_release
        assert (release.software.name, release.version) == ("Q-Chem", "6.1")
        assert calc.software_reconciliation_status.value == "matched"
        assert "software_release_name_looks_wrong" not in _codes(resp)
        refs.append(release.public_ref)
    assert refs[0] == refs[1]


def test_a_61_hessian_is_reanalysed_against_its_own_print_format(client):
    from app.db.models.calculation import CalculationFreqMode

    calc_id = _create(
        client,
        xyz=_frame_xyz(LOG61),
        calc_type="freq",
        software={"name": "Q-Chem", "version": "6.1"},
        **CH2OH,
        **CH2OH_LEVEL,
    )
    _attach(client, calc_id, _artifact(LOG61))
    session = client._db_session
    frequencies = [
        float(v) for line in (FIXTURES / LOG61).read_text().splitlines() if line.startswith(" Frequency:") for v in line.split()[1:]
    ]
    for index, value in enumerate(frequencies, start=1):
        session.add(CalculationFreqMode(
                calculation_id=calc_id, mode_index=index, frequency_cm1=value, is_imaginary=value < 0.0
            ))
    session.flush()
    session.expire_all()

    reanalysis = reanalyse_calculation(session, session.get(Calculation, calc_id))
    assert reanalysis.hessian_print_format == HessianPrintFormat.qchem_mass_weighted_log.value
    assert reanalysis.analysed and reanalysis.within_tolerance
    assert reanalysis.stored_count == 9


@pytest.mark.parametrize(("axis", "degrees"), [((1.0, 0.3, 0.2), 0.65), ((0.2, 1.0, 0.5), 90.0)])
def test_a_61_hessian_in_a_rotated_frame_is_stored_and_reanalysed(client, axis, degrees):
    from app.db.models.calculation import CalculationFreqMode

    calc_id = _create(
        client,
        xyz=_rotated_xyz(_frame_xyz(LOG61), axis, degrees),
        calc_type="freq",
        software={"name": "Q-Chem", "version": "6.1"},
        **CH2OH,
        **CH2OH_LEVEL,
    )
    resp = _attach(client, calc_id, _artifact(LOG61))
    row = _hessian(client, calc_id)
    assert row is not None
    assert row.parser_name == "qchem_mass_weighted_hessian"
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "hessian_frame_aligned_to_input_geometry"]
    assert warning["context"]["rotation_angle_deg"] == pytest.approx(degrees, abs=0.01)
    assert warning["context"]["max_deviation_angstrom"] < 1e-6

    session = client._db_session
    frequencies = [
        float(v) for line in (FIXTURES / LOG61).read_text().splitlines() if line.startswith(" Frequency:") for v in line.split()[1:]
    ]
    for index, value in enumerate(frequencies, start=1):
        session.add(CalculationFreqMode(
                calculation_id=calc_id, mode_index=index, frequency_cm1=value, is_imaginary=value < 0.0
            ))
    session.flush()
    session.expire_all()

    reanalysis = reanalyse_calculation(session, session.get(Calculation, calc_id))
    assert reanalysis.analysed and reanalysis.within_tolerance


def test_a_61_log_without_its_blocks_is_stored_and_says_why_no_hessian(client):
    text = (FIXTURES / LOG61).read_text()
    cut = text.replace("Mass-Weighted Hessian Matrix:", "Something Else:")
    assert cut != text
    calc_id = _create(
        client,
        xyz=_frame_xyz(LOG61),
        calc_type="freq",
        software={"name": "Q-Chem", "version": "6.1"},
        **CH2OH,
        **CH2OH_LEVEL,
    )
    resp = _attach(client, calc_id, _artifact("no_blocks.out", content=cut.encode()))
    assert _hessian(client, calc_id) is None
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "hessian_not_stored_unparseable"]
    assert warning["context"]["reason"] == "log_prints_no_hessian"
    assert warning["context"]["depositor_supplied"] == {"artifact_filename": "no_blocks.out"}
    assert "A Hessian was found" not in warning["message"]
    (coverage,) = [w for w in resp.json()["warnings"] if w["code"] == NOT_FULLY_READ] or [None]
    assert coverage is None or "hessian" not in coverage["context"]["not_read"]


def test_a_declared_level_the_log_contradicts_is_warned(client):
    calc_id = _create(
        client, xyz=_echoed_xyz("C2H6_freq_QChem.out"), calc_type="freq", **ETHANE, method="B3LYP", basis="6-311+G(d,p)"
    )
    resp = _attach(client, calc_id, _artifact("C2H6_freq_QChem.out"))
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "level_of_theory_disagrees_with_artifact"]
    assert warning["context"]["component"] == "method"


def _rotated_xyz(xyz: str, axis: tuple[float, float, float], degrees: float, *, nudge: tuple[int, float] | None = None) -> str:
    """``xyz`` turned about ``axis`` (and, optionally, one atom's x moved), so its frame is not the log's."""
    import math

    import numpy as np

    lines = xyz.splitlines()
    atoms = [(row.split()[0], [float(v) for v in row.split()[1:4]]) for row in lines[2:]]
    unit = np.asarray(axis, dtype=float) / np.linalg.norm(axis)
    skew = np.array([[0, -unit[2], unit[1]], [unit[2], 0, -unit[0]], [-unit[1], unit[0], 0]])
    theta = math.radians(degrees)
    rotation = np.eye(3) + math.sin(theta) * skew + (1.0 - math.cos(theta)) * (skew @ skew)
    coords = np.array([xyz_ for _, xyz_ in atoms]) @ rotation.T
    if nudge is not None:
        coords[nudge[0], 0] += nudge[1]
    rows = [f"{e} {x:.10f} {y:.10f} {z:.10f}" for (e, _), (x, y, z) in zip(atoms, coords, strict=True)]
    return "\n".join([lines[0], "rotated", *rows])


def test_a_geometry_in_another_frame_than_the_matrix_is_stored_rotated(client):
    rotated = _rotated_xyz(_echoed_xyz("C2H6_freq_QChem.out"), (0.0, 0.0, 1.0), 90.0)
    calc_id = _create(client, xyz=rotated, calc_type="freq", **ETHANE, **C2H6_LEVEL)
    resp = _attach(client, calc_id, _artifact("C2H6_freq_QChem.out"))
    assert _hessian(client, calc_id) is not None
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "hessian_frame_aligned_to_input_geometry"]
    assert warning["context"]["rotation_angle_deg"] == pytest.approx(90.0, abs=0.01)
    assert not [w for w in resp.json()["warnings"] if w["code"] == "hessian_not_stored_geometry_mismatch"]


def test_a_geometry_that_differs_beyond_a_rotation_is_not_bound(client):
    moved = _rotated_xyz(_echoed_xyz("C2H6_freq_QChem.out"), (0.0, 0.0, 1.0), 90.0, nudge=(3, 0.02))
    calc_id = _create(client, xyz=moved, calc_type="freq", **ETHANE, **C2H6_LEVEL)
    resp = _attach(client, calc_id, _artifact("C2H6_freq_QChem.out"))
    assert _hessian(client, calc_id) is None
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "hessian_not_stored_geometry_mismatch"]
    assert warning["context"]["reason"] == "frame"
    assert 0.005 < warning["context"]["aligned_max_deviation_angstrom"] < 0.03
    assert warning["context"]["reflection"] is False


def test_a_log_whose_block_is_cut_off_is_stored_and_says_why_no_hessian(client):
    text = (FIXTURES / "C2H6_freq_QChem.out").read_text()
    cut = text[: text.index("Hessian of the SCF Energy") + 400]
    calc_id = _create(client, xyz=_echoed_xyz("C2H6_freq_QChem.out"), calc_type="freq", **ETHANE, **C2H6_LEVEL)
    resp = _attach(client, calc_id, _artifact("cut.out", content=cut.encode()))
    assert _hessian(client, calc_id) is None
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "hessian_not_stored_unparseable"]
    assert warning["context"]["reason"] == "log_block_unreadable"


# ---------------------------------------------------------------------------
# The log that stops cclib
# ---------------------------------------------------------------------------


def test_the_nitrate_log_is_stored_and_its_hessian_binds(client):
    calc_id = _create(
        client,
        xyz=_frame_xyz("NO3_freq_QChem_fails_on_cclib.out"),
        smiles="[O-][N+](=O)[O]",
        multiplicity=2,
        calc_type="freq",
        method="wB97X-D3",
        basis="6-311+G(d,p)",
    )
    resp = _attach(client, calc_id, _artifact("NO3_freq_QChem_fails_on_cclib.out"))
    hessian = _hessian(client, calc_id)
    assert hessian is not None and hessian.natoms == 4
    assert "charge_multiplicity_mismatch" not in _codes(resp)


def test_the_nitrate_frequencies_are_refused_as_a_minimum_not_a_server_error(client):
    modes = [-390.08, -389.96, 822.75, 1113.23, 1115.24, 1195.35]
    release = {"name": "Q-Chem", "version": "4.4"}
    level = {"method": "wB97X-D3", "basis": "6-311+G(d,p)"}
    bundle = {
        "species_entry": {"smiles": "[O-][N+](=O)[O]", "charge": 0, "multiplicity": 2},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": _frame_xyz("NO3_freq_QChem_fails_on_cclib.out")},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": release,
                    "level_of_theory": level,
                    "opt_result": {"converged": True},
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": release,
                        "level_of_theory": level,
                        "freq_result": {
                            "n_imag": 2,
                            "modes": [
                                {"mode_index": i, "frequency_cm1": f, "is_imaginary": f < 0}
                                for i, f in enumerate(modes, start=1)
                            ],
                        },
                        "artifacts": [_artifact("NO3_freq_QChem_fails_on_cclib.out")],
                    }
                ],
            }
        ],
    }
    session = client._db_session
    before = session.scalar(select(func.count()).select_from(CalculationArtifact))
    resp = client.post("/api/v1/uploads/computed-species", json=bundle)
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "n_imag_contradicts_minimum"
    # The log the cclib-failing reader cannot parse is refused with the record, not stored beside a 500.
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(CalculationArtifact)) == before


# ---------------------------------------------------------------------------
# Single-point energy
# ---------------------------------------------------------------------------


def _sp(client, energy):
    extra = {} if energy is None else {"sp_result": {"electronic_energy_hartree": energy}}
    return _create(
        client,
        xyz=_echoed_xyz("CH4_sp.out"),
        smiles="C",
        multiplicity=1,
        calc_type="sp",
        method="wB97X-D3",
        basis="6-31+G(d,p)",
        extra=extra,
    )


def test_an_energy_the_log_prints_fills_a_calculation_that_has_none(client):
    calc_id = _sp(client, None)
    resp = _attach(client, calc_id, _artifact("CH4_sp.out"))
    client._db_session.expire_all()
    assert client._db_session.get(CalculationSPResult, calc_id).electronic_energy_hartree == -40.5091377925
    assert "sp_energy_filled_from_log" in _codes(resp)
    assert NOT_FULLY_READ not in _codes(resp)


def test_a_deposited_energy_the_log_confirms_earns_no_warning(client):
    calc_id = _sp(client, -40.5091377925)
    resp = _attach(client, calc_id, _artifact("CH4_sp.out"))
    assert not [c for c in _codes(resp) if c.startswith("sp_energy")]


def test_a_deposited_energy_the_log_contradicts_is_warned(client):
    calc_id = _sp(client, -40.4)
    resp = _attach(client, calc_id, _artifact("CH4_sp.out"))
    assert "sp_energy_payload_log_mismatch" in _codes(resp)


# ---------------------------------------------------------------------------
# What the log says outranks the deck, which outranks what was typed
# ---------------------------------------------------------------------------

N3H3_LEVEL = {"method": "wB97X-D3", "basis": "6-311++G(3df,3pd)"}


def _freq_of_qchem_output(client, parameters=None) -> int:
    xyz = _frame_xyz("qchem_output.out")
    extra = {} if parameters is None else {"parameters": parameters}
    return _create(
        client,
        xyz=xyz,
        smiles=_smiles_for(xyz),
        multiplicity=_multiplicity_for(xyz),
        calc_type="freq",
        extra=extra,
        **N3H3_LEVEL,
    )


def test_a_deck_attached_before_the_log_it_produced_leaves_the_log_rows_standing(client):
    calc_id = _freq_of_qchem_output(client)
    deck = _attach(client, calc_id, _artifact("qchem.in", kind="input"))
    assert "SCF_GUESS" in _rows(client, calc_id, ArtifactKind.input)
    assert "input_deck_disagrees_with_output_log" not in _codes(deck)

    resp = _attach(client, calc_id, _artifact("qchem_output.out"))
    assert "input_deck_disagrees_with_output_log" not in _codes(resp)
    assert "SCF_GUESS" in _rows(client, calc_id, ArtifactKind.output_log)
    assert "SCF_GUESS" not in _rows(client, calc_id, ArtifactKind.input)


def test_a_deck_edited_after_the_run_is_contradicted_by_the_log(client):
    calc_id = _freq_of_qchem_output(client)
    edited = _bytes("qchem.in").replace(b"SCF_GUESS     read    Read the MOs from disk", b"SCF_GUESS     core")
    _attach(client, calc_id, _artifact("qchem.in", kind="input", content=edited))
    resp = _attach(client, calc_id, _artifact("qchem_output.out"))
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "input_deck_disagrees_with_output_log"]
    assert warning["context"]["canonical_key"] == "guess.strategy"


def test_a_typed_parameter_the_log_contradicts_is_warned(client):
    typed = [
        {
            "raw_key": "SCF_GUESS",
            "raw_value": "core",
            "canonical_key": "guess.strategy",
            "canonical_value": "core",
            "section": "scf",
        }
    ]
    calc_id = _freq_of_qchem_output(client, parameters=typed)
    resp = _attach(client, calc_id, _artifact("qchem_output.out"))
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "parameter_disagrees_with_artifact"]
    assert warning["context"]["canonical_key"] == "guess.strategy"


def test_a_log_that_holds_two_jobs_of_the_calculations_kind_is_not_bound_and_reads_nothing_of_its_own(client):
    text = (FIXTURES / "ts004630.log").read_text()
    xyz = _echoed_xyz("ts004630.log")
    calc_id = _create(
        client,
        xyz=xyz,
        smiles=_smiles_for(xyz),
        multiplicity=_multiplicity_for(xyz),
        calc_type="freq",
        method="wB97X-D3",
        basis="def2-TZVP",
        software={"name": "Q-Chem", "version": "5.1"},
    )
    resp = _attach(client, calc_id, _artifact("ts004630.log", content=text.encode()))
    assert "output_log_job_not_bound" in _codes(resp)
    assert _rows(client, calc_id, ArtifactKind.output_log) == {}
    (warning,) = [w for w in resp.json()["warnings"] if w["code"] == "output_log_job_not_bound"]
    assert warning["context"]["reason"] == "several_jobs_of_type"
    assert warning["context"]["calculation_type"] == "freq" and warning["context"]["software"] == "qchem"
    assert "input deck" not in warning["message"]  # a Q-Chem deck cannot tell the two jobs apart either


def _irc_calculation(client, name: str = "ch3oh_h_ts_freq_rpath.out") -> int:
    xyz = _echoed_xyz(name)
    return _create(
        client,
        xyz=xyz,
        smiles=_smiles_for(xyz),
        multiplicity=_multiplicity_for(xyz),
        calc_type="irc",
        method="wB97X-D3",
        basis="def2-TZVP",
        software={"name": "Q-Chem", "version": "6.1"},
    )


def test_an_irc_calculation_on_a_freq_rpath_log_is_bound_and_reads_the_rpath_echo(client):
    calc_id = _irc_calculation(client)
    resp = _attach(client, calc_id, _artifact("ch3oh_h_ts_freq_rpath.out"))
    assert "output_log_job_not_bound" not in _codes(resp)
    rows = _rows(client, calc_id, ArtifactKind.output_log)
    assert "RPATH_DIRECTION" in rows and rows["RPATH_DIRECTION"].raw_value == "-1"
    assert "RPATH_MAX_CYCLES" in rows


# ---------------------------------------------------------------------------
# A starting geometry the log cannot give
# ---------------------------------------------------------------------------


def _links(client, calc_id: int) -> list[CalculationInputGeometry]:
    client._db_session.expire_all()
    return list(
        client._db_session.scalars(
            select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
        )
    )


def _ts_opt_of_qchem_output(client) -> int:
    """An optimisation whose recorded geometry is the TS job's converged structure, not its starting guess."""
    job = q.qchem_jobs((FIXTURES / "qchem_output.out").read_text())[0]
    atoms = q.standard_orientations(job)[-1]
    xyz = "\n".join([str(len(atoms)), "converged", *(f"{e} {x:.8f} {y:.8f} {z:.8f}" for e, x, y, z in atoms)])
    return _create(
        client,
        xyz=xyz,
        smiles=_smiles_for(xyz),
        multiplicity=_multiplicity_for(xyz),
        calc_type="opt",
        method="wB97X-D3",
        basis="6-311++G(3df,3pd)",
        extra={"opt_result": {"converged": True}},
    )


def test_the_deck_of_an_optimisation_gives_its_starting_geometry(client):
    # A deck carries no banner: the declared program ("Q-Chem") is what picks the reader.
    calc_id = _ts_opt_of_qchem_output(client)
    assert _links(client, calc_id) == []
    _attach(client, calc_id, _artifact("qchem.in", kind="input"))
    (link,) = _links(client, calc_id)
    assert link.source is CalculationInputGeometrySource.extracted_from_artifact
    start = client._db_session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == link.geometry_id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [(a.element.strip(), a.x, a.y) for a in start][:2] == [("N", -0.6951872, 0.8467023), ("H", -0.76386542, 1.84533561)]


def test_the_log_and_the_deck_of_one_job_link_the_same_starting_geometry(client):
    from_deck = _ts_opt_of_qchem_output(client)
    _attach(client, from_deck, _artifact("qchem.in", kind="input"))
    from_log = _ts_opt_of_qchem_output(client)
    _attach(client, from_log, _artifact("qchem_output.out"))
    (deck_link,) = _links(client, from_deck)
    (log_link,) = _links(client, from_log)
    assert deck_link.geometry_id == log_link.geometry_id


def test_a_frequency_calculation_takes_no_starting_geometry_from_a_deck(client):
    xyz = _frame_xyz("C2H6_freq_QChem.out")
    calc_id = _create(
        client, xyz=xyz, smiles="CC", multiplicity=1, calc_type="freq", method="wB97X-D3", basis="6-311+G(d,p)"
    )
    _attach(client, calc_id, _artifact("qchem.in", kind="input"))
    assert CalculationInputGeometrySource.extracted_from_artifact not in {link.source for link in _links(client, calc_id)}


def test_an_optimisation_that_reads_its_geometry_from_an_earlier_job_gets_none_from_that_log(client):
    xyz = _echoed_xyz("ts004630.log")
    calc_id = _create(
        client,
        xyz=xyz,
        smiles=_smiles_for(xyz),
        multiplicity=_multiplicity_for(xyz),
        calc_type="opt",
        method="wB97X-D3",
        basis="def2-TZVP",
        software={"name": "Q-Chem", "version": "5.1"},
        extra={"opt_result": {"converged": True}},
    )
    _attach(client, calc_id, _artifact("ts004630.log"))
    client._db_session.expire_all()
    assert not client._db_session.scalars(
        select(CalculationInputGeometry).where(CalculationInputGeometry.calculation_id == calc_id)
    ).all()


def test_a_small_optimisation_log_is_read_in_full(client):
    xyz = _echoed_xyz("H2_opt.out")
    calc_id = _create(
        client,
        xyz=xyz,
        smiles="[H][H]",
        multiplicity=1,
        calc_type="opt",
        method="B3LYP",
        basis="6-31G*",
        software={"name": "Q-Chem", "version": "5.1"},
        extra={"opt_result": {"converged": True}},
    )
    resp = _attach(client, calc_id, _artifact("H2_opt.out"))
    assert NOT_FULLY_READ not in _codes(resp)

"""Tests for the Cartesian Hessian extraction hook fired on artifact upload.

Hook contract (see :mod:`app.services.hessian_extraction`):

- Fires on ``kind='output_log'`` (Gaussian/Molpro, matrix in the log) and
  ``kind='hessian'`` (ORCA ``.hess``, dispatched by kind) artifacts of
  frequency-bearing (``type='freq'`` / ``type='opt'``) calculations.
- Fill-when-absent: stores ``calc_hessian`` only when the calc has none.
- The matrix is bound to the calc's single input geometry, in native
  hartree/bohr² units, with the correct ``source`` and ``parser_version``.
- Refuses to store when binding is ambiguous (natoms mismatch).
- Anything inside the hook failing must NEVER abort the artifact upload.

Mirrors ``test_api_artifact_sp_energy_hook.py``.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from rdkit import Chem
from sqlalchemy.orm import Session

from app.db.models.calculation import CalculationHessian
from app.db.models.common import HessianSource
from tests.api.artifact_urls import artifacts_url

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

# Real ESS Hessian fixtures and their known dimensions.
GAUSSIAN_LOG = (FIXTURES / "gaussian" / "freq_g09.log").read_bytes()  # 12 atoms
GAUSSIAN_NATOMS = 12
MOLPRO_LOG = (FIXTURES / "molpro" / "molpro_TS_freq.out").read_bytes()  # 5 atoms
MOLPRO_NATOMS = 5
ORCA_HESS = (FIXTURES / "orca" / "Orca_TS_test.hess").read_bytes()  # 6 atoms
ORCA_NATOMS = 6

# Raw first fixture values (hartree/bohr²) that must survive verbatim.
GAUSSIAN_HEAD = 0.410282e-1
MOLPRO_HEAD = 0.3700857
ORCA_HEAD = -6.9820446273e-2


@pytest.fixture
def stub_store_artifact(monkeypatch) -> list[tuple[str, str]]:
    written: list[tuple[str, str]] = []

    def _fake_store(content: bytes, sha256: str) -> str:
        uri = f"s3://test-bucket/{sha256[:2]}/{sha256}"
        written.append((uri, sha256))
        return uri

    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", _fake_store
    )
    return written


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode("ascii")


def _xyz(natoms: int, *, element: str = "C") -> str:
    """A minimal, valid N-atom XYZ; atoms are spaced far apart so no bonds
    are perceived — only the atom count matters for Hessian binding."""
    lines = [str(natoms), "generated"]
    for i in range(natoms):
        lines.append(f"{element} {i * 5.0:.4f} 0.0000 0.0000")
    return "\n".join(lines)


def _orca_frame_xyz() -> str:
    """Build a geometry XYZ in the exact frame of the ORCA ``.hess`` ``$atoms``.

    The ORCA orientation cross-check compares the matrix's own atomic frame
    against the bound geometry, so the happy-path geometry must be that frame
    (element + Angstrom coordinates). Correctness of the underlying coordinate
    parse is asserted separately in ``test_hessian_parsing``."""
    from app.services.hessian_parsing import parse_orca_hess_reference_atoms

    atoms = parse_orca_hess_reference_atoms(ORCA_HESS.decode())
    assert atoms is not None
    lines = [str(len(atoms)), "orca frame"]
    for element, x, y, z in atoms:
        lines.append(f"{element} {x:.10f} {y:.10f} {z:.10f}")
    return "\n".join(lines)


def _artifact(content: bytes, *, kind: str, filename: str) -> dict:
    return {"kind": kind, "filename": filename, "content_base64": _b64(content)}


def _smiles_for(xyz: str) -> str:
    """Name the collection of separated atoms that ``xyz`` actually is.

    These geometries are deliberately not molecules. ``_xyz`` spaces its atoms
    five Angstrom apart precisely so no bonds are perceived, and
    ``_orca_frame_xyz`` reproduces a saddle-point frame; only the atom count
    and the elements matter for binding a Hessian to a geometry.

    The species entry nevertheless declared ``C`` -- methane -- for every one
    of them, so a twelve-atom deposit claimed to be a five-atom molecule.
    ``assert_geometry_composition_matches_identity`` refuses that, and rightly:
    the identity has to be made of the atoms the structure has. A
    dot-separated set of bare atoms is the honest identity here, it is exactly
    what the coordinates describe, and it stays correct for any ``natoms`` a
    later test asks for rather than needing a hand-picked molecule per count.
    """

    elements = [line.split()[0] for line in xyz.strip().splitlines()[2:]]
    return ".".join(f"[{element}]" for element in elements)


def _multiplicity_for(xyz: str) -> int:
    """Lowest multiplicity whose parity fits the atoms' electron count."""

    elements = [line.split()[0] for line in xyz.strip().splitlines()[2:]]
    electrons = sum(Chem.GetPeriodicTable().GetAtomicNumber(element) for element in elements)
    return 2 if electrons % 2 else 1


def _conformer_payload(
    *,
    natoms: int,
    calc_type: str = "freq",
    xyz: str | None = None,
    input_geometries: list[str] | None = None,
) -> dict:
    # A freq (or sp) primary calc links the conformer geometry as its input
    # geometry via the standard fallback; opt does not (its real input is the
    # pre-opt xyz), so freq is the natural vehicle for a Hessian. An opt calc
    # can still declare an explicit input geometry via ``input_geometries``.
    calc: dict = {
        "type": calc_type,
        "software_release": {"name": "Gaussian", "version": "09"},
        "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
    }
    if calc_type == "opt":
        calc["opt_result"] = {"converged": True}
    if input_geometries is not None:
        calc["input_geometries"] = [{"xyz_text": g} for g in input_geometries]
    geometry_xyz = xyz if xyz is not None else _xyz(natoms)
    return {
        "species_entry": {
            "smiles": _smiles_for(geometry_xyz),
            "charge": 0,
            "multiplicity": _multiplicity_for(geometry_xyz),
        },
        "geometry": {"xyz_text": geometry_xyz},
        "calculation": calc,
        "label": "hessian-hook",
    }


def _create_calc(
    client,
    *,
    natoms: int = 0,
    calc_type: str = "freq",
    xyz: str | None = None,
    input_geometries: list[str] | None = None,
) -> int:
    resp = client.post(
        "/api/v1/uploads/conformers",
        json=_conformer_payload(
            natoms=natoms,
            calc_type=calc_type,
            xyz=xyz,
            input_geometries=input_geometries,
        ),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["primary_calculation"]["calculation_id"]


def _stored(db_session: Session, calc_id: int) -> CalculationHessian | None:
    db_session.expire_all()
    return db_session.get(CalculationHessian, calc_id)


class TestHessianHook:
    def test_gaussian_log_fills_hessian_bound_to_input_geometry(
        self, client, db_session, stub_store_artifact
    ):
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)
        assert _stored(db_session, calc_id) is None

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")]},
        )
        assert resp.status_code == 201, resp.text

        row = _stored(db_session, calc_id)
        assert row is not None
        assert row.source is HessianSource.parsed_log
        assert row.natoms == GAUSSIAN_NATOMS
        assert (row.parser_name, row.parser_version) == ("hessian", "1")
        n3 = 3 * GAUSSIAN_NATOMS
        assert len(row.lower_triangle_hartree_bohr2) == n3 * (n3 + 1) // 2
        # Native atomic units, verbatim — no J/m² conversion.
        assert row.lower_triangle_hartree_bohr2[0] == GAUSSIAN_HEAD
        # Bound to the calculation's (single) input geometry.
        assert row.geometry_id is not None
        assert row.geometry.natoms == GAUSSIAN_NATOMS

    def test_molpro_log_fills_hessian(
        self, client, db_session, stub_store_artifact
    ):
        calc_id = _create_calc(client, natoms=MOLPRO_NATOMS)

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(MOLPRO_LOG, kind="output_log", filename="freq.out")]},
        )
        assert resp.status_code == 201, resp.text

        row = _stored(db_session, calc_id)
        assert row is not None
        assert row.source is HessianSource.parsed_log
        assert row.natoms == MOLPRO_NATOMS
        assert row.lower_triangle_hartree_bohr2[0] == MOLPRO_HEAD

    def test_orca_hess_fills_hessian_dispatched_by_kind(
        self, client, db_session, stub_store_artifact
    ):
        # The geometry must be in the .hess's own frame — the ORCA orientation
        # cross-check compares atomic coordinates before binding.
        calc_id = _create_calc(client, xyz=_orca_frame_xyz())

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(ORCA_HESS, kind="hessian", filename="ts.hess")]},
        )
        assert resp.status_code == 201, resp.text

        row = _stored(db_session, calc_id)
        assert row is not None
        # A .hess has no banner -> the ORCA path is chosen by artifact kind.
        assert row.source is HessianSource.parsed_hess
        assert row.natoms == ORCA_NATOMS
        assert row.lower_triangle_hartree_bohr2[0] == ORCA_HEAD

    def test_orca_hess_wrong_frame_geometry_is_not_stored(
        self, client, db_session, stub_store_artifact
    ):
        # Right atom count (6), but a different molecule/frame (bare carbons).
        # The $atoms cross-check must refuse to bind.
        calc_id = _create_calc(client, natoms=ORCA_NATOMS)

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(ORCA_HESS, kind="hessian", filename="ts.hess")]},
        )
        assert resp.status_code == 201, resp.text
        assert _stored(db_session, calc_id) is None

    def test_natoms_mismatch_is_not_stored(
        self, client, db_session, stub_store_artifact
    ):
        # Calc geometry has the wrong atom count for the uploaded matrix.
        calc_id = _create_calc(client, natoms=MOLPRO_NATOMS)  # 5, not 12

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")]},
        )
        assert resp.status_code == 201, resp.text
        # Refused to bind a 12-atom Hessian to a 5-atom geometry.
        assert _stored(db_session, calc_id) is None

    def test_sp_calc_type_is_skipped(
        self, client, db_session, stub_store_artifact
    ):
        # A single-point calc never carries a Hessian; the type gate skips it.
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS, calc_type="sp")

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")]},
        )
        assert resp.status_code == 201, resp.text
        assert _stored(db_session, calc_id) is None

    def test_opt_calc_type_is_skipped_even_with_input_geometry(
        self, client, db_session, stub_store_artifact
    ):
        # An opt calc with an explicit, atom-count-matching input geometry would
        # otherwise pass the geometry gate — but its input geometry is the
        # PRE-opt guess, while the FC matrix in an opt+freq log is at the
        # CONVERGED geometry. The type gate (freq only) must skip it.
        calc_id = _create_calc(
            client,
            natoms=GAUSSIAN_NATOMS,
            calc_type="opt",
            input_geometries=[_xyz(GAUSSIAN_NATOMS)],
        )

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")]},
        )
        assert resp.status_code == 201, resp.text
        assert _stored(db_session, calc_id) is None

    def test_input_kind_gate_blocks_hessian_bearing_log(
        self, client, db_session, stub_store_artifact
    ):
        # The real matrix-bearing log, but tagged 'input'. Only the kind gate
        # stops it — 'input' is not a Hessian-bearing artifact kind.
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="input", filename="freq.in")]},
        )
        assert resp.status_code == 201, resp.text
        assert _stored(db_session, calc_id) is None

    def test_fill_when_absent_does_not_overwrite(
        self, client, db_session, stub_store_artifact
    ):
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)
        r1 = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="a.log")]},
        )
        assert r1.status_code == 201
        first = _stored(db_session, calc_id)
        assert first is not None
        first_geom = first.geometry_id

        # A second upload (even a different program's matrix) must not replace
        # the existing row.
        r2 = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="b.log")]},
        )
        assert r2.status_code == 201, r2.text
        row = _stored(db_session, calc_id)
        assert row is not None
        assert row.geometry_id == first_geom
        assert row.lower_triangle_hartree_bohr2[0] == GAUSSIAN_HEAD

    def test_non_hessian_log_does_not_raise_or_store(
        self, client, db_session, stub_store_artifact
    ):
        # A freq-type calc but the log carries no force-constant matrix -> no
        # row, and the upload still succeeds.
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)
        body = b"***  PROGRAM SYSTEM MOLPRO  ***\nno matrix here\n"

        resp = client.post(
            artifacts_url(client, calc_id),
            json={"artifacts": [_artifact(body, kind="output_log", filename="nohess.out")]},
        )
        assert resp.status_code == 201, resp.text
        assert _stored(db_session, calc_id) is None


def _computed_species_bundle(*, natoms: int) -> dict:
    """A bundle whose additional freq calc carries its freq log INLINE.

    The freq calc links the conformer geometry as its input geometry (via the
    freq/sp fallback), so the inline Hessian binds to it."""
    return {
        "species_entry": {
            "smiles": _smiles_for(_xyz(natoms)),
            "charge": 0,
            "multiplicity": 1,
        },
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": _xyz(natoms)},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": {"name": "Gaussian", "version": "09"},
                    "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
                    "opt_result": {"converged": True},
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": {"name": "Gaussian", "version": "09"},
                        "level_of_theory": {
                            "method": "wb97xd",
                            "basis": "def2tzvp",
                        },
                        "artifacts": [
                            _artifact(
                                GAUSSIAN_LOG, kind="output_log", filename="freq0.log"
                            )
                        ],
                    }
                ],
            }
        ],
    }


class TestHessianBundleHook:
    """The extraction must also fire on artifacts uploaded INLINE in a
    contribution bundle, bound to the inline geometry."""

    def test_bundle_inline_log_fills_hessian(
        self, client, db_session, stub_store_artifact
    ):
        resp = client.post(
            "/api/v1/uploads/computed-species",
            json=_computed_species_bundle(natoms=GAUSSIAN_NATOMS),
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        calc_id = body["conformers"][0]["additional_calculations"][0][
            "calculation_id"
        ]

        row = _stored(db_session, calc_id)
        assert row is not None
        assert row.source is HessianSource.parsed_log
        assert row.natoms == GAUSSIAN_NATOMS
        assert row.geometry.natoms == GAUSSIAN_NATOMS
        assert row.lower_triangle_hartree_bohr2[0] == GAUSSIAN_HEAD


def _not_stored_codes(warnings: list[dict]) -> list[str]:
    return [w["code"] for w in warnings if w["code"].startswith("hessian_not_stored")]


class TestHessianNotStoredWarnings:
    """A Hessian the hook found but did not store is reported; the
    upload still succeeds and the artifact is still stored."""

    def _post(self, client, calc_id: int, artifact: dict):
        resp = client.post(
            artifacts_url(client, calc_id), json={"artifacts": [artifact]}
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    def test_natoms_mismatch_warns(self, client, db_session, stub_store_artifact):
        calc_id = _create_calc(client, natoms=MOLPRO_NATOMS)
        body = self._post(
            client, calc_id, _artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")
        )
        assert _stored(db_session, calc_id) is None
        assert _not_stored_codes(body["warnings"]) == ["hessian_not_stored_geometry_mismatch"]
        (warning,) = [w for w in body["warnings"] if w["code"].startswith("hessian_not_stored")]
        assert warning["context"]["depositor_supplied"] == {"artifact_filename": "freq.log"}
        assert "freq.log" not in warning["message"]
        assert len(body["artifacts"]) == 1

    def test_wrong_frame_warns(self, client, db_session, stub_store_artifact):
        calc_id = _create_calc(client, natoms=ORCA_NATOMS)
        body = self._post(
            client, calc_id, _artifact(ORCA_HESS, kind="hessian", filename="ts.hess")
        )
        assert _stored(db_session, calc_id) is None
        assert _not_stored_codes(body["warnings"]) == ["hessian_not_stored_geometry_mismatch"]

    def test_unparseable_hess_file_warns(self, client, db_session, stub_store_artifact):
        calc_id = _create_calc(client, natoms=ORCA_NATOMS)
        body = self._post(
            client, calc_id, _artifact(b"$not_a_hessian\n1 2 3\n", kind="hessian", filename="bad.hess")
        )
        assert _stored(db_session, calc_id) is None
        assert _not_stored_codes(body["warnings"]) == ["hessian_not_stored_unparseable"]

    def test_stored_hessian_and_matrixless_log_say_nothing(
        self, client, db_session, stub_store_artifact
    ):
        stored_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)
        stored = self._post(
            client, stored_id, _artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")
        )
        assert _stored(db_session, stored_id) is not None
        assert _not_stored_codes(stored["warnings"]) == []

        bare_id = _create_calc(client, natoms=GAUSSIAN_NATOMS)
        bare = self._post(
            client,
            bare_id,
            _artifact(b"***  PROGRAM SYSTEM MOLPRO  ***\nno matrix here\n", kind="output_log", filename="n.out"),
        )
        assert _not_stored_codes(bare["warnings"]) == []

    def test_bundle_inline_two_input_geometries_warns_and_names_the_calculation(
        self, client, db_session, stub_store_artifact
    ):
        bundle = _computed_species_bundle(natoms=GAUSSIAN_NATOMS)
        # Two input geometries (same atoms, different coordinates): the matrix
        # cannot be bound to either unambiguously.
        freq = bundle["conformers"][0]["additional_calculations"][0]
        other = _xyz(GAUSSIAN_NATOMS).replace("5.0000", "5.5000")
        freq["input_geometries"] = [{"xyz_text": _xyz(GAUSSIAN_NATOMS)}, {"xyz_text": other}]
        resp = client.post("/api/v1/uploads/computed-species", json=bundle)
        assert resp.status_code == 201, resp.text
        assert _not_stored_codes(resp.json()["warnings"]) == ["hessian_not_stored_no_unique_input_geometry"]
        (warning,) = [w for w in resp.json()["warnings"] if w["code"].startswith("hessian_not_stored")]
        # Inside a bundle the field says which calculation's artifact it was, not just "artifacts".
        assert warning["field"] == "calculations['freq0'].artifacts"
        assert warning["context"]["reason"] == "input_geometry_count"
        assert warning["context"]["input_geometries"] == 2

    def test_a_hess_file_sent_to_an_opt_calculation_warns(self, client, db_session, stub_store_artifact):
        """The calculation-type gate returned before parsing, so this was silent."""
        calc_id = _create_calc(client, natoms=ORCA_NATOMS, calc_type="opt")
        body = self._post(client, calc_id, _artifact(ORCA_HESS, kind="hessian", filename="opt.hess"))
        assert _stored(db_session, calc_id) is None
        assert _not_stored_codes(body["warnings"]) == ["hessian_not_stored_not_frequency_calculation"]
        (warning,) = [w for w in body["warnings"] if w["code"].startswith("hessian_not_stored")]
        assert warning["context"]["depositor_supplied"] == {"artifact_filename": "opt.hess"}
        assert "opt.hess" not in warning["message"]
        assert warning["context"]["reason"] == "not_frequency_calculation"
        assert warning["context"]["calculation_type"] == "opt"
        assert "'opt' calculation" in warning["message"]
        assert len(body["artifacts"]) == 1

    def test_a_matrix_bearing_log_sent_to_an_opt_calculation_stays_silent(
        self, client, db_session, stub_store_artifact
    ):
        """One combined ``opt freq`` log is normally sent for both calculations; the freq copy stores it."""
        calc_id = _create_calc(client, natoms=GAUSSIAN_NATOMS, calc_type="opt")
        body = self._post(client, calc_id, _artifact(GAUSSIAN_LOG, kind="output_log", filename="optfreq.log"))
        assert _stored(db_session, calc_id) is None
        assert _not_stored_codes(body["warnings"]) == []


def test_computed_reaction_bundle_reports_a_hessian_it_did_not_store(client, stub_store_artifact):
    """The third caller of the hook (the computed-reaction workflow) merges the
    warning into the bundle's response too."""
    from tests.api.test_api_scheme_frequency_level import _payload_with_aec_carriers

    payload = _payload_with_aec_carriers()
    species = payload["species"][0]
    species["calculations"].append(
        {
            "key": "hess-freq",
            "type": "freq",
            "geometry_key": species["calculations"][0].get("geometry_key"),
            "software_release": {"name": "Gaussian", "version": "09"},
            "level_of_theory": {"method": "wb97xd", "basis": "def2tzvp"},
            "artifacts": [_artifact(GAUSSIAN_LOG, kind="output_log", filename="freq.log")],
        }
    )
    resp = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert resp.status_code == 201, resp.text
    assert _not_stored_codes(resp.json()["warnings"]) == ["hessian_not_stored_geometry_mismatch"]

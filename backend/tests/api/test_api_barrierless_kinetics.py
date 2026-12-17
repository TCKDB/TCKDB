"""A computed rate with no saddle point is backed by calculations, by method.

``CH3 + H -> CH4`` is deposited through the computed-reaction bundle with a ``barrierless`` block on its kinetics
entry. The separated fragments (CH3, H) and the adduct (CH4) each carry an energy calculation with an output log;
what else backs the rate depends on the method.
"""

from __future__ import annotations

import base64
import copy
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.db.models.common import EvidenceBasis, RecordReviewStatus, SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.db.models.record_review import RecordReview
from tests.services.scientific_read._backing import approve_required_sources

_BUNDLE = "/api/v1/uploads/computed-reaction"
_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
_LOG = (_FIXTURES / "gaussian" / "opt_g09.log").read_bytes()

_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LOT = {"method": "wb97xd", "basis": "def2tzvp"}
_SAMPLING_LOT = {"method": "caspt2", "basis": "cc-pvdz"}
_CORRECTION_LOT = {"method": "dlpno-ccsd(t)", "basis": "cc-pvtz"}

_MESS_INPUT = b"! MESS input\nTemperature(step[K],size)  100  20\nEnergyStepOverTemperature 0.2\n"
_FLUX = b"# E(cm-1) N(E)\n0.0 1.0\n100.0 3.5\n"

_XYZ = {
    "h": "1\nH atom\nH 0.0 0.0 0.0",
    "h2": "2\nH2\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74",
    "ch3": "4\nCH3\nC 0.0 0.0 0.0\nH 1.08 0.0 0.0\nH -0.54 0.935 0.0\nH -0.54 -0.935 0.0",
    "ch4": "5\nCH4\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\nH -0.629 0.629 -0.629\nH 0.629 -0.629 -0.629",
}
_SMILES = {"h": ("[H]", 2), "h2": ("[H][H]", 1), "ch3": ("[CH3]", 2), "ch4": ("C", 1)}

WITH_OUTPUTS = EvidenceBasis.calculations_with_outputs
PARTIAL = EvidenceBasis.partial_calculations


def _coordinate(ordinal: int) -> float:
    """The value of the path coordinate at point ``ordinal``, in angstrom."""
    return 1.2 + 0.4 * ordinal


def _stretched(key: str, distance: float) -> str:
    """``_XYZ[key]`` with its last atom moved along its bond to the first, to ``distance`` from it."""
    header, comment, *atoms = _XYZ[key].splitlines()
    symbol, *position = atoms[-1].split()
    x, y, z = (float(value) for value in position)
    scale = distance / (x * x + y * y + z * z) ** 0.5
    atoms[-1] = f"{symbol} {x * scale:.6f} {y * scale:.6f} {z * scale:.6f}"
    return "\n".join([header, comment, *atoms])


def _file(kind: str, filename: str, content: bytes, **extra) -> dict:
    return {
        "kind": kind,
        "filename": filename,
        "content_base64": base64.b64encode(content).decode("ascii"),
        **extra,
    }


def _flux(filename: str = "flux.dat", label: str = "B1") -> dict:
    return _file("vrc_flux", filename, _FLUX, mess_barrier_label=label)


def _log() -> dict:
    return {"kind": "output_log", "filename": "run.log", "content_base64": base64.b64encode(_LOG).decode("ascii")}


def _species(key: str, *, logged: bool = True, scan: bool | str = False, points: int = 0) -> dict:
    smiles, multiplicity = _SMILES[key]
    calculations = [
        {
            "key": f"{key}-sp",
            "type": "sp",
            "geometry_key": f"{key}-geom",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "sp_electronic_energy_hartree": -40.5,
            "artifacts": [_log()] if logged else [],
        }
    ]
    calculations += [
        {
            "key": f"{key}-pt{ordinal}",
            "type": "freq",
            "geometry_key": f"{key}-pt{ordinal}-geom",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "artifacts": [_log()] if logged else [],
        }
        for ordinal in range(1, points + 1)
    ]
    if scan:
        calculations.append(
            {
                "key": f"{key}-scan",
                "type": "scan",
                "geometry_key": f"{key}-geom",
                "software_release": _SOFTWARE,
                "level_of_theory": _LOT,
                "artifacts": [_log()],
                "scan_result": {
                    "dimension": 1,
                    "is_relaxed": True,
                    "coordinates": [
                        {
                            "coordinate_index": 1,
                            "coordinate_kind": scan if isinstance(scan, str) else "bond",
                            "atom1_index": 1,
                            "atom2_index": 2,
                            **({"atom3_index": 3, "atom4_index": 4} if scan == "dihedral" else {}),
                            "step_count": 3,
                            "step_size": 0.2,
                            "start_value": 1.0,
                            "end_value": 1.4,
                            "value_unit": "angstrom" if scan != "dihedral" else "degree",
                            **({"symmetry_number": 3, "resolution_degrees": 60.0} if scan == "dihedral" else {}),
                        }
                    ],
                    "points": [
                        {
                            "point_index": i + 1,
                            "electronic_energy_hartree": -40.5 - 1e-3 * i,
                            "relative_energy_kj_mol": float(i),
                            "coordinate_values": [
                                {
                                    "coordinate_index": 1,
                                    "coordinate_value": 1.0 + 0.2 * i,
                                    "value_unit": "angstrom" if scan != "dihedral" else "degree",
                                }
                            ],
                        }
                        for i in range(3)
                    ],
                },
            }
        )
    return {
        "key": key,
        "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
        "conformers": [
            {
                "key": f"{key}-conf",
                "geometry": {"key": f"{key}-geom", "xyz_text": _XYZ[key]},
                "calculation": {
                    "key": f"{key}-opt",
                    "type": "opt",
                    "software_release": _SOFTWARE,
                    "level_of_theory": _LOT,
                    "opt_converged": True,
                    "artifacts": [_log()] if logged else [],
                },
            },
            # Each point of the path runs on its own structure, stretched along the coordinate.
            *(
                {
                    "key": f"{key}-conf-pt{ordinal}",
                    "geometry": {"key": f"{key}-pt{ordinal}-geom", "xyz_text": _stretched(key, _coordinate(ordinal))},
                    "calculation": {
                        "key": f"{key}-opt-pt{ordinal}",
                        "type": "opt",
                        "software_release": _SOFTWARE,
                        "level_of_theory": _LOT,
                        "opt_converged": True,
                        "artifacts": [_log()] if logged else [],
                    },
                }
                for ordinal in range(1, points + 1)
            ),
        ],
        "calculations": calculations,
    }


def _vrc(**patch) -> dict:
    block = {
        "method": "vrc_tst",
        "sampling_level_of_theory": _SAMPLING_LOT,
        "correction_level": _CORRECTION_LOT,
        "dynamical_correction_factor": 0.85,
        "files": [_file("mess_input", "mess.inp", _MESS_INPUT), _flux()],
    }
    block.update(patch)
    return {key: value for key, value in block.items() if value is not None}


def _path(points_on: str = "ch4", count: int = 3, *, scan: bool = False) -> list[dict]:
    """The links of a variational rate: the energies, and ``count`` path points of ``points_on`` (and its scan)."""
    links = [
        {"calculation_key": "ch3-sp", "role": "reactant_energy"},
        {"calculation_key": "h-sp", "role": "reactant_energy"},
        {"calculation_key": "ch4-sp", "role": "product_energy"},
    ]
    links += [
        {
            "calculation_key": f"{points_on}-pt{ordinal}",
            "role": "reaction_path_point",
            "path_ordinal": ordinal,
            "path_coordinate_angstrom": _coordinate(ordinal),
        }
        for ordinal in range(1, count + 1)
    ]
    if scan:
        links.append({"calculation_key": f"{points_on}-scan", "role": "reaction_path_scan"})
    return links


def _payload(
    barrierless: dict | None,
    *,
    scan: bool | str = False,
    source_scan: bool = False,
    scan_on: str = "ch4",
    points: int = 0,
    points_on: str = "ch4",
    **kinetics,
) -> dict:
    entry = {
        "scientific_origin": "computed",
        "model_kind": "modified_arrhenius",
        "a": 1.0e13,
        "a_units": "cm3_mol_s",
        "n": 0.0,
        "reactant_keys": ["ch3", "h"],
        "product_keys": ["ch4"],
        "pressure_context": "high_p_limit",
    }
    if barrierless is not None:
        entry["barrierless"] = barrierless
    if source_scan or points:
        entry["source_calculations"] = _path(points_on, points)
        if source_scan:
            entry["source_calculations"].append({"calculation_key": f"{scan_on}-scan", "role": "reaction_path_scan"})
    entry.update(kinetics)
    return {
        "species": [
            _species("ch3", scan=scan if scan_on == "ch3" else False, points=points if points_on == "ch3" else 0),
            _species("h"),
            _species("ch4", scan=scan if scan_on == "ch4" else False, points=points if points_on == "ch4" else 0),
        ],
        "reactant_keys": ["ch3", "h"],
        "product_keys": ["ch4"],
        "kinetics": [entry],
    }


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    stored: list[str] = []

    def fake(content: bytes, sha256: str, **_kwargs) -> str:
        stored.append(sha256)
        return f"s3://test-bucket/{sha256[:2]}/{sha256}"

    monkeypatch.setattr("app.services.artifact_persistence.store_artifact", fake)
    return stored


def _post(client, payload: dict) -> dict:
    response = client.post(_BUNDLE, json=payload)
    assert response.status_code == 201, response.text[:2000]
    return response.json()


def _stamp(db_session, kinetics_id: int) -> tuple[EvidenceBasis, list[str]]:
    db_session.expire_all()
    review = db_session.scalars(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.kinetics, RecordReview.record_id == kinetics_id
        )
    ).one()
    return review.evidence_basis, list(review.evidence_gaps)


def _codes(body: dict) -> set[str]:
    return {warning["code"] for warning in body.get("warnings", [])}


def _invalid(client, payload: dict, code: str = "request_validation_error") -> None:
    """A field-level refusal: 422 with the envelope's own code."""
    _refused(client, payload, code)


def _refused(client, payload: dict, code: str, status: int = 422) -> None:
    response = client.post(_BUNDLE, json=payload)
    assert response.status_code == status, response.text[:1500]
    assert response.json()["code"] == code, response.text[:1500]


@pytest.fixture
def approve(client, db_session, login_as, _api_curator_user):
    """Approve a kinetics record as a curator other than its depositor, after its sources (unless left)."""

    def approve_record(kinetics_id: int, *, sources_first: bool = True, skip: frozenset = frozenset()):
        login_as(_api_curator_user)
        if sources_first:
            approve_required_sources(db_session, SubmissionRecordType.kinetics, kinetics_id, skip=skip)
        return client.patch(f"/api/v1/record-reviews/kinetics/{kinetics_id}", json={"status": "approved"})

    return approve_record


def test_vrc_tst_complete_is_scientific(client, db_session) -> None:
    body = _post(client, _payload(_vrc()))
    kinetics_id = body["kinetics_ids"][0]
    assert _stamp(db_session, kinetics_id) == (WITH_OUTPUTS, [])
    assert not {code for code in _codes(body) if code.startswith("kinetics_barrierless")}
    read = client.get(f"/api/v1/kinetics/{kinetics_id}")
    assert read.status_code == 200, read.text[:500]
    treatment = db_session.execute(
        text("SELECT method::text, dynamical_correction_factor FROM kinetics_barrierless_treatment")
    ).one()
    assert tuple(treatment) == ("vrc_tst", 0.85)
    kinds = db_session.execute(text("SELECT kind::text FROM kinetics_artifact ORDER BY kind")).scalars().all()
    assert kinds == ["mess_input", "vrc_flux"]


def test_vrc_tst_missing_mess_input_warns_and_gaps(client, db_session, approve) -> None:
    block = _vrc()
    block["files"] = [f for f in block["files"] if f["kind"] != "mess_input"]
    body = _post(client, _payload(block))
    kinetics_id = body["kinetics_ids"][0]
    assert "kinetics_barrierless_mess_input_missing" in _codes(body)
    assert _stamp(db_session, kinetics_id) == (PARTIAL, ["kinetics_barrierless_mess_input_missing"])
    read = client.get(f"/api/v1/kinetics/{kinetics_id}")
    assert read.status_code == 404
    assert read.json()["code"] == "record_is_reference_tier"
    refused = approve(kinetics_id)
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] in {"reference_record_not_approvable", "evidence_gaps_open"}


def test_vrc_tst_missing_flux_and_levels_name_each_gap(client, db_session) -> None:
    block = _vrc(sampling_level_of_theory=None, dynamical_correction_factor=None, correction_level=None)
    block["files"] = [f for f in block["files"] if f["kind"] != "vrc_flux"]
    body = _post(client, _payload(block))
    basis, gaps = _stamp(db_session, body["kinetics_ids"][0])
    assert basis is PARTIAL
    assert set(gaps) == {
        "kinetics_barrierless_flux_file_missing",
        "kinetics_barrierless_sampling_level_not_stated",
        "kinetics_barrierless_correction_level_not_stated",
        "kinetics_barrierless_correction_factor_not_stated",
    }
    assert set(gaps) <= _codes(body)


def test_vrc_tst_with_no_correction_stated_as_none_is_complete(client, db_session) -> None:
    body = _post(client, _payload(_vrc(correction_level="none", dynamical_correction_factor=1.0)))
    kinetics_id = body["kinetics_ids"][0]
    assert _stamp(db_session, kinetics_id) == (WITH_OUTPUTS, [])
    row = db_session.execute(
        text(
            "SELECT correction_none, correction_level_of_theory_id, dynamical_correction_factor "
            "FROM kinetics_barrierless_treatment"
        )
    ).one()
    assert tuple(row) == (True, None, 1.0)


def test_vrc_tst_that_states_neither_a_correction_level_nor_none_has_the_gap(client, db_session) -> None:
    body = _post(client, _payload(_vrc(correction_level=None)))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_correction_level_not_stated"],
    )


def test_an_unstated_correction_factor_is_a_gap_and_one_means_none_applied(client, db_session) -> None:
    body = _post(client, _payload(_vrc(dynamical_correction_factor=None)))
    assert "kinetics_barrierless_correction_factor_not_stated" in _codes(body)
    assert _stamp(db_session, body["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_correction_factor_not_stated"],
    )


def test_a_correction_level_other_than_a_level_or_none_is_refused(client) -> None:
    _invalid(client, _payload(_vrc(correction_level="no")))


@pytest.mark.parametrize("with_transition_state", ["bundle", "ts_energy", "tunneling"])
def test_transition_state_with_barrierless_method_refused(client, with_transition_state) -> None:
    payload = _payload(_vrc())
    if with_transition_state == "bundle":
        payload["transition_state"] = {
            "charge": 0,
            "multiplicity": 2,
            "geometry": {"key": "ts-geom", "xyz_text": _XYZ["ch4"]},
            "calculation": {
                "key": "ts-opt",
                "type": "opt",
                "software_release": _SOFTWARE,
                "level_of_theory": _LOT,
                "opt_converged": True,
            },
        }
    elif with_transition_state == "ts_energy":
        payload["kinetics"][0]["source_calculations"] = [{"calculation_key": "ch3-sp", "role": "ts_energy"}]
    else:
        payload["kinetics"][0]["tunneling_model"] = "eckart"
    response = client.post(_BUNDLE, json=payload)
    assert response.status_code == 422, response.text[:1500]
    assert response.json()["code"] == "kinetics_barrierless_with_transition_state"


@pytest.mark.parametrize("factor", [0, -0.1, 1.2])
def test_correction_factor_out_of_range_refused(client, factor) -> None:
    _refused(client, _payload(_vrc(dynamical_correction_factor=factor)), "kinetics_barrierless_correction_factor_out_of_range")


@pytest.mark.parametrize("factor", [1.0, 0.85])
def test_correction_factor_bounds_accepted(client, factor) -> None:
    _post(client, _payload(_vrc(dynamical_correction_factor=factor)))


def test_correction_factor_database_check(db_session, client) -> None:
    _post(client, _payload(_vrc()))
    for bad in (0, -0.1, 1.2):
        with pytest.raises(Exception, match="correction_factor_in_range"):
            with db_session.begin_nested():
                db_session.execute(text("UPDATE kinetics_barrierless_treatment SET dynamical_correction_factor = :f"), {"f": bad})


@pytest.mark.parametrize(
    "mutate",
    [
        lambda block: block["files"].append(_flux("other.dat")) or block.update(method="phase_space_theory"),
        lambda block: block.update(potential_prefactor_au=1.0, potential_exponent=6),
        lambda block: block.update(high_pressure_kinetics_ref="kin-0123456789ab"),
        lambda block: block.update(path_coordinate={"atom_indices": [1, 5]}),
        lambda block: block["files"].append(_file("vrc_raw_flux", "raw.dat", _FLUX))
        or block.update(method="capture", capture_model="langevin"),
        lambda block: block.update(method="capture", fragment_symmetry_numbers=[1, 1]),
        lambda block: block.update(method="phase_space_theory", facets_sampled=1, facets_total=2),
    ],
    ids=[
        "flux-on-pst",
        "pst-fields-on-vrc",
        "hp-ref-on-vrc",
        "path-coordinate-on-vrc",
        "vrc-companion-on-capture",
        "symmetry-on-capture",
        "facets-on-pst",
    ],
)
def test_field_not_for_method_refused(client, mutate) -> None:
    block = _vrc()
    mutate(block)
    _refused(client, _payload(block), "kinetics_barrierless_field_not_for_method")


@pytest.mark.parametrize("method", ["rrkm", "variational_tst"])
def test_a_method_that_is_not_barrierless_is_refused(client, method) -> None:
    block = _vrc()
    block.update(method=method)
    _refused(client, _payload(block), "kinetics_barrierless_method_not_barrierless")


def test_a_protocol_of_a_saddle_point_contradicts_the_block(client) -> None:
    payload = _payload(_vrc(), protocol={"version": 1, "method_kind": "saddle_point_tst"})
    _refused(client, payload, "kinetics_barrierless_protocol_contradiction")


@pytest.mark.parametrize("method_kind", ["barrierless_capture", "variational_tst"])
def test_a_protocol_of_a_barrierless_method_is_accepted(client, method_kind) -> None:
    _post(client, _payload(_vrc(), protocol={"version": 1, "method_kind": method_kind}))


def test_barrierless_with_a_non_computed_origin_is_refused(client) -> None:
    _refused(client, _payload(_vrc(), scientific_origin="experimental"), "kinetics_barrierless_not_computed")


def _vtst(**patch) -> dict:
    block = {"method": "variational_tst_scan", "path_coordinate": {"atom_indices": [1, 5]}}
    block.update(patch)
    return block


def test_path_point_backed_vtst(client, db_session) -> None:
    body = _post(client, _payload(_vtst(), points=3))
    kinetics_id = body["kinetics_ids"][0]
    assert _stamp(db_session, kinetics_id) == (WITH_OUTPUTS, [])
    rows = db_session.execute(
        text(
            "SELECT path_ordinal, path_coordinate_angstrom FROM kinetics_source_calculation "
            "WHERE role::text = 'reaction_path_point' ORDER BY path_ordinal"
        )
    ).all()
    assert [(r.path_ordinal, round(r.path_coordinate_angstrom, 3)) for r in rows] == [(1, 1.6), (2, 2.0), (3, 2.4)]
    atoms = db_session.execute(
        text("SELECT path_coordinate_atom_1, path_coordinate_atom_2 FROM kinetics_barrierless_treatment")
    ).one()
    assert tuple(atoms) == (1, 5)


def test_a_relaxed_scan_is_an_optional_extra_that_does_not_back_the_rate(client, db_session) -> None:
    with_scan = _post(client, _payload(_vtst(), points=2, scan=True, source_scan=True))
    assert _stamp(db_session, with_scan["kinetics_ids"][0]) == (WITH_OUTPUTS, [])
    scan_only = _post(client, _payload(_vtst(), scan=True, source_scan=True))
    assert _stamp(db_session, scan_only["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_path_points_not_linked"],
    )


def test_vtst_without_points_warns_and_gaps(client, db_session) -> None:
    body = _post(client, _payload(_vtst()))
    assert "kinetics_barrierless_path_points_not_linked" in _codes(body)
    assert _stamp(db_session, body["kinetics_ids"][0]) == (PARTIAL, ["kinetics_barrierless_path_points_not_linked"])


def test_one_point_is_not_a_path(client, db_session) -> None:
    body = _post(client, _payload(_vtst(), points=1))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (PARTIAL, ["kinetics_barrierless_path_points_not_linked"])


def test_vtst_without_its_coordinate_warns_and_gaps(client, db_session) -> None:
    body = _post(client, _payload({"method": "variational_tst_scan"}, points=3))
    assert "kinetics_barrierless_path_coordinate_not_stated" in _codes(body)
    assert _stamp(db_session, body["kinetics_ids"][0]) == (PARTIAL, ["kinetics_barrierless_path_coordinate_not_stated"])


def test_points_of_a_separated_fragment_are_not_points_of_the_path(client, db_session) -> None:
    body = _post(client, _payload(_vtst(), points=3, points_on="ch3"))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (PARTIAL, ["kinetics_barrierless_path_points_not_linked"])


@pytest.mark.parametrize(
    ("points", "points_on", "met", "gaps"),
    [
        (3, "ch4", "passed", []),
        (1, "ch4", "missing", ["kinetics_barrierless_path_points_not_linked"]),
        (3, "ch3", "missing", ["kinetics_barrierless_path_points_not_linked"]),
    ],
    ids=["adduct-points", "one-point", "fragment-points"],
)
def test_the_path_rule_of_the_trust_check_is_the_one_of_the_evidence_basis(
    client, db_session, points, points_on, met, gaps
) -> None:
    from app.services.trust import evaluate_computed_kinetics

    body = _post(client, _payload(_vtst(), points=points, points_on=points_on))
    kinetics_id = body["kinetics_ids"][0]
    assert _stamp(db_session, kinetics_id)[1] == gaps
    outcome = evaluate_computed_kinetics(db_session, kinetics_id)
    assert outcome.checks["barrierless_method_requirements_met"].value == met


def test_a_trust_check_without_a_coordinate_is_not_met(client, db_session) -> None:
    from app.services.trust import evaluate_computed_kinetics

    body = _post(client, _payload({"method": "variational_tst_scan"}, points=3))
    outcome = evaluate_computed_kinetics(db_session, body["kinetics_ids"][0])
    assert outcome.checks["barrierless_method_requirements_met"].value == "missing"


def test_a_scan_or_point_role_without_a_barrierless_block_is_refused(client) -> None:
    _refused(client, _payload(None, scan=True, source_scan=True), "kinetics_reaction_path_scan_needs_barrierless")
    _refused(client, _payload(None, points=2), "kinetics_reaction_path_scan_needs_barrierless")


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda link: link.pop("path_ordinal"), "kinetics_reaction_path_point_invalid"),
        (lambda link: link.pop("path_coordinate_angstrom"), "kinetics_reaction_path_point_invalid"),
        (lambda link: link.update(role="reactant_energy"), "kinetics_reaction_path_point_invalid"),
        (lambda link: link.update(path_ordinal=0), "request_validation_error"),
        (lambda link: link.update(path_ordinal=40000), "request_validation_error"),
        (lambda link: link.update(path_coordinate_angstrom=0), "request_validation_error"),
    ],
    ids=["no-ordinal", "no-value", "ordinal-on-another-role", "ordinal-zero", "ordinal-too-large", "value-zero"],
)
def test_a_path_point_states_its_ordinal_and_value_and_no_other_link_does(client, mutate, code) -> None:
    payload = _payload(_vtst(), points=2)
    link = next(
        item for item in payload["kinetics"][0]["source_calculations"] if item["role"] == "reaction_path_point"
    )
    mutate(link)
    _refused(client, payload, code)


def test_two_points_cannot_share_an_ordinal(client) -> None:
    payload = _payload(_vtst(), points=2)
    for link in payload["kinetics"][0]["source_calculations"]:
        if link["role"] == "reaction_path_point":
            link["path_ordinal"] = 1
    _refused(client, payload, "kinetics_reaction_path_point_invalid")


def test_a_path_point_is_a_frequency_calculation_of_a_species(client) -> None:
    payload = _payload(_vtst(), points=2)
    for link in payload["kinetics"][0]["source_calculations"]:
        if link["role"] == "reaction_path_point":
            link["calculation_key"] = "ch4-sp"
            break
    _refused(client, payload, "validation_error")


def test_the_path_coordinate_names_atoms_of_the_adduct(client) -> None:
    _post(client, _payload(_vtst(path_coordinate={"atom_indices": [1, 5]}), points=2))
    _refused(
        client,
        _payload(_vtst(path_coordinate={"atom_indices": [1, 6]}), points=2),
        "kinetics_barrierless_path_coordinate_invalid",
    )


@pytest.mark.parametrize("atoms", [[1, 40000], [0, 2], [3, 3]], ids=["too-large", "zero", "one-atom-twice"])
def test_the_path_coordinate_atoms_are_two_valid_atom_numbers(client, atoms) -> None:
    _invalid(client, _payload(_vtst(path_coordinate={"atom_indices": atoms}), points=2))


def _pst(**patch) -> dict:
    block = {"method": "phase_space_theory", "potential_prefactor_au": 12.5, "potential_exponent": 6}
    block.update(patch)
    return block


def test_pst_is_scientific_with_a_model_potential_label_and_approvable(client, db_session, approve) -> None:
    body = _post(client, _payload(_pst()))
    kinetics_id = body["kinetics_ids"][0]
    assert _stamp(db_session, kinetics_id) == (WITH_OUTPUTS, [])
    read = client.get(f"/api/v1/kinetics/{kinetics_id}")
    assert read.status_code == 200
    from app.services.trust import evaluate_computed_kinetics

    outcome = evaluate_computed_kinetics(db_session, kinetics_id)
    assert outcome.checks["barrierless_rate_rests_on_sampled_potential"].value == "warning"
    assert approve(kinetics_id).status_code == 200


def test_pst_without_parameters_gaps(client, db_session) -> None:
    body = _post(client, _payload({"method": "phase_space_theory"}))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_model_parameters_not_stated"],
    )


def test_vrc_does_not_carry_the_model_potential_warning(client, db_session, approve) -> None:
    body = _post(client, _payload(_vrc()))
    from app.services.trust import evaluate_computed_kinetics

    outcome = evaluate_computed_kinetics(db_session, body["kinetics_ids"][0])
    # A warning-kind check is recorded only when it fires.
    assert "barrierless_rate_rests_on_sampled_potential" not in outcome.checks
    assert outcome.checks["barrierless_method_requirements_met"].value == "passed"
    assert approve(body["kinetics_ids"][0]).status_code == 200


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        ({"method": "capture", "capture_model": "langevin", "polarizability_angstrom3": 2.6}, (WITH_OUTPUTS, [])),
        (
            {"method": "capture", "capture_model": "langevin"},
            (PARTIAL, ["kinetics_barrierless_model_parameters_not_stated"]),
        ),
        (
            {"method": "capture", "capture_model": "su_chesnavich", "polarizability_angstrom3": 2.6},
            (PARTIAL, ["kinetics_barrierless_model_parameters_not_stated"]),
        ),
        (
            {
                "method": "capture",
                "capture_model": "su_chesnavich",
                "polarizability_angstrom3": 2.6,
                "dipole_debye": 1.9,
            },
            (WITH_OUTPUTS, []),
        ),
    ],
)
def test_capture_needs_the_properties_of_its_model(client, db_session, block, expected) -> None:
    body = _post(client, _payload(block))
    assert _stamp(db_session, body["kinetics_ids"][0]) == expected


def _ilt(ref: str | None) -> dict:
    block = {"method": "inverse_laplace_transform"}
    if ref is not None:
        block["high_pressure_kinetics_ref"] = ref
    return block


def _ref(db_session, kinetics_id: int) -> str:
    return db_session.scalar(select(Kinetics.public_ref).where(Kinetics.id == kinetics_id))


def test_ilt_is_backed_iff_its_high_pressure_rate_is(client, db_session) -> None:
    backed = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    unbacked_block = _vrc()
    unbacked_block["files"] = []
    unbacked = _post(client, _payload(unbacked_block))["kinetics_ids"][0]
    assert _stamp(db_session, unbacked)[0] is PARTIAL

    good = _post(client, _payload(_ilt(_ref(db_session, backed))))["kinetics_ids"][0]
    assert _stamp(db_session, good) == (WITH_OUTPUTS, [])
    bad = _post(client, _payload(_ilt(_ref(db_session, unbacked))))["kinetics_ids"][0]
    assert _stamp(db_session, bad) == (PARTIAL, ["kinetics_barrierless_high_pressure_rate_not_backed"])


def test_an_inverse_laplace_transform_carries_no_model_potential_label(client, db_session) -> None:
    from app.services.trust import evaluate_computed_kinetics

    cited = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    dependent = _post(client, _payload(_ilt(_ref(db_session, cited))))["kinetics_ids"][0]
    outcome = evaluate_computed_kinetics(db_session, dependent)
    assert outcome.checks["barrierless_rate_rests_on_sampled_potential"].value == "not_applicable"
    assert outcome.checks["barrierless_method_requirements_met"].value == "passed"


def test_capture_of_neutral_species_is_accepted_and_flagged(client, db_session) -> None:
    block = {"method": "capture", "capture_model": "langevin", "polarizability_angstrom3": 2.6}
    body = _post(client, _payload(block))
    assert "kinetics_barrierless_capture_without_charged_fragment" in _codes(body)
    assert _stamp(db_session, body["kinetics_ids"][0]) == (WITH_OUTPUTS, [])


def test_capture_of_a_charged_species_is_not_flagged(client, db_session) -> None:
    from app.services.kinetics_barrierless import _capture_without_charged_fragment

    block = {"method": "capture", "capture_model": "langevin", "polarizability_angstrom3": 2.6}
    kinetics_id = _post(client, _payload(block))["kinetics_ids"][0]
    assert _capture_without_charged_fragment(db_session, kinetics_id) is True
    # The reaction balances only with every species neutral, so the charge is set on the stored species.
    db_session.execute(
        text(
            "UPDATE species SET charge = 1 WHERE id = (SELECT se.species_id FROM kinetics k "
            "JOIN reaction_entry_structure_participant p ON p.reaction_entry_id = k.reaction_entry_id "
            "JOIN species_entry se ON se.id = p.species_entry_id WHERE k.id = :k LIMIT 1)"
        ),
        {"k": kinetics_id},
    )
    db_session.expire_all()
    assert _capture_without_charged_fragment(db_session, kinetics_id) is False


def test_a_method_that_is_not_capture_is_never_flagged_for_charge(client) -> None:
    assert "kinetics_barrierless_capture_without_charged_fragment" not in _codes(_post(client, _payload(_pst())))


def test_ilt_without_a_cited_rate_warns_and_gaps(client, db_session) -> None:
    body = _post(client, _payload(_ilt(None)))
    assert "kinetics_barrierless_high_pressure_rate_not_cited" in _codes(body)
    assert _stamp(db_session, body["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_high_pressure_rate_not_cited"],
    )


def test_ilt_rechecks_when_its_cited_rate_gains_backing(client, db_session) -> None:
    from tests.api.artifact_urls import artifacts_url

    unlogged = _payload(_vrc())
    for species in unlogged["species"]:
        for calculation in species["calculations"]:
            calculation["artifacts"] = []
    cited = _post(client, unlogged)["kinetics_ids"][0]
    assert _stamp(db_session, cited)[0] is not WITH_OUTPUTS
    dependent = _post(client, _payload(_ilt(_ref(db_session, cited))))["kinetics_ids"][0]
    assert _stamp(db_session, dependent)[0] is PARTIAL

    calculation_ids = (
        db_session.execute(
            text("SELECT calculation_id FROM kinetics_source_calculation WHERE kinetics_id = :k"), {"k": cited}
        )
        .scalars()
        .all()
    )
    assert calculation_ids
    for calculation_id in calculation_ids:
        response = client.post(artifacts_url(client, calculation_id), json={"artifacts": [_log()]})
        assert response.status_code in (200, 201), response.text[:500]
    assert _stamp(db_session, cited)[0] is WITH_OUTPUTS
    assert _stamp(db_session, dependent) == (WITH_OUTPUTS, [])


def test_ilt_citation_contradictions_refused(client, db_session) -> None:
    ilt = _post(client, _payload(_ilt(None)))["kinetics_ids"][0]
    backed = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    _refused(client, _payload(_ilt(_ref(db_session, ilt))), "kinetics_barrierless_ilt_cites_ilt")
    _refused(client, _payload(_ilt("kin-doesnotexist")), "unknown_kinetics_ref", 404)
    not_high_p = _post(client, _payload(_vrc(), pressure_context=None))["kinetics_ids"][0]
    _refused(client, _payload(_ilt(_ref(db_session, not_high_p))), "kinetics_barrierless_ilt_rate_not_high_pressure_limit")
    other = _payload(_ilt(_ref(db_session, backed)))
    other["species"] = [_species("h"), _species("h2")]
    other["reactant_keys"] = ["h", "h"]
    other["product_keys"] = ["h2"]
    other["kinetics"][0]["reactant_keys"] = ["h", "h"]
    other["kinetics"][0]["product_keys"] = ["h2"]
    _refused(client, other, "kinetics_barrierless_ilt_rate_of_other_reaction")


def test_a_withdrawn_cited_rate_is_refused(client, db_session) -> None:
    from tests.services.scientific_read._factories import set_review

    cited = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    ref = _ref(db_session, cited)
    set_review(db_session, record_type=SubmissionRecordType.kinetics, record_id=cited, status=RecordReviewStatus.rejected)
    db_session.flush()
    _refused(client, _payload(_ilt(ref)), "kinetics_barrierless_ilt_rate_not_citable")


def test_ilt_approval_waits_for_the_cited_rate(client, db_session, approve) -> None:
    cited = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    dependent = _post(client, _payload(_ilt(_ref(db_session, cited))))["kinetics_ids"][0]
    first = approve(dependent, skip=frozenset({(SubmissionRecordType.kinetics, cited)}))
    assert first.status_code == 409, first.text
    assert first.json()["code"] == "required_sources_not_approved"
    assert first.json()["context"]["required_sources"] == [
        {
            "record_type": "kinetics",
            "record_ref": _ref(db_session, cited),
            "role": "high_pressure_kinetics",
            "review_status": "not_reviewed",
        }
    ]
    assert approve(cited).status_code == 200
    assert approve(dependent).status_code == 200


def test_files_are_stored_listed_and_downloadable_by_digest(client, db_session, monkeypatch) -> None:
    import hashlib

    from app.api.deps import get_current_user

    body = _post(client, _payload(_vrc()))
    rows = db_session.execute(text("SELECT kind::text, filename, sha256, bytes FROM kinetics_artifact ORDER BY kind")).all()
    assert [(r.kind, r.filename, r.sha256, r.bytes) for r in rows] == [
        ("mess_input", "mess.inp", hashlib.sha256(_MESS_INPUT).hexdigest(), len(_MESS_INPUT)),
        ("vrc_flux", "flux.dat", hashlib.sha256(_FLUX).hexdigest(), len(_FLUX)),
    ]
    stored = {hashlib.sha256(_MESS_INPUT).hexdigest(): _MESS_INPUT, hashlib.sha256(_FLUX).hexdigest(): _FLUX}
    monkeypatch.setattr(
        "app.api.routes.scientific.artifacts.load_artifact_bytes",
        lambda digest, **kwargs: stored[digest],
    )
    for digest, content in stored.items():
        response = client.get(f"/api/v1/scientific/artifacts/{digest}/download")
        assert response.status_code == 200, response.text
        assert response.content == content
        assert response.headers["X-TCKDB-Masking"] == "none"
    signed_in = client.app.dependency_overrides.pop(get_current_user)
    try:
        assert client.get(f"/api/v1/scientific/artifacts/{hashlib.sha256(_FLUX).hexdigest()}/download").status_code == 401
    finally:
        client.app.dependency_overrides[get_current_user] = signed_in
    assert body["kinetics_ids"]


def _records(client, entry_id: int, query: str = "") -> list[dict]:
    response = client.get(f"/api/v1/scientific/reaction-entries/{entry_id}/kinetics{query}")
    assert response.status_code == 200, response.text[:800]
    return response.json()["records"]


def test_a_complete_barrierless_entry_is_read_with_its_treatment_and_files(client, db_session) -> None:
    body = _post(client, _payload(_vrc()))
    records = _records(client, body["reaction_entry_id"])
    assert len(records) == 1
    block = records[0]["barrierless"]
    assert block["method"] == "vrc_tst"
    assert block["potential_basis"] == "sampled_surface"
    assert block["dynamical_correction_factor"] == 0.85
    assert block["correction_none"] is None
    assert block["sampling_level_of_theory"]["method"] == "caspt2"
    assert block["correction_level_of_theory"]["method"] == "dlpno-ccsd(t)"
    assert [(f["kind"], f["filename"], f["mess_barrier_label"]) for f in block["files"]] == [
        ("mess_input", "mess.inp", None),
        ("vrc_flux", "flux.dat", "B1"),
    ]
    assert block["potential_prefactor_au"] is None
    assert block["high_pressure_kinetics_ref"] is None


def test_an_incomplete_barrierless_record_is_left_out_of_a_default_read(client, db_session) -> None:
    block = _vrc()
    block["files"] = [f for f in block["files"] if f["kind"] != "vrc_flux"]
    body = _post(client, _payload(block))
    assert _records(client, body["reaction_entry_id"]) == []
    listed = _records(client, body["reaction_entry_id"], "?include_reference=true")
    assert listed == []
    reference = client.get(f"/api/v1/scientific/reaction-entries/{body['reaction_entry_id']}/kinetics?include_reference=true").json()
    assert [row["barrierless"]["method"] for row in reference["reference_records"]] == ["vrc_tst"]


@pytest.mark.parametrize(
    ("block", "basis"),
    [
        (_pst(), "model_potential"),
        (_vrc(), "sampled_surface"),
    ],
    ids=["phase-space-theory", "vrc-tst"],
)
def test_the_potential_basis_follows_the_method(client, db_session, block, basis) -> None:
    body = _post(client, _payload(block))
    assert _records(client, body["reaction_entry_id"])[0]["barrierless"]["potential_basis"] == basis


def test_an_inverse_laplace_transform_reads_its_cited_rate_and_inherits_the_basis(client, db_session) -> None:
    cited = _post(client, _payload(_vrc()))["kinetics_ids"][0]
    body = _post(client, _payload(_ilt(_ref(db_session, cited))))
    records = _records(client, body["reaction_entry_id"])
    block = next(r["barrierless"] for r in records if r["barrierless"]["method"] == "inverse_laplace_transform")
    assert block["potential_basis"] == "inherited"
    assert block["high_pressure_kinetics_ref"] == _ref(db_session, cited)


def test_a_barrierless_record_with_no_block_is_unchanged(client, db_session) -> None:
    body = _post(client, _payload(None))
    assert _stamp(db_session, body["kinetics_ids"][0])[0] is PARTIAL
    assert not {code for code in _codes(body) if code.startswith("kinetics_barrierless")}


def test_a_status_never_moves_on_deposit(client, db_session) -> None:
    body = _post(client, _payload(_vrc()))
    review = db_session.scalars(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.kinetics, RecordReview.record_id == body["kinetics_ids"][0]
        )
    ).one()
    assert review.status is not RecordReviewStatus.approved
    assert copy.deepcopy(review.status) is review.status


def test_a_variational_record_reads_its_points_and_coordinate(client, db_session) -> None:
    body = _post(client, _payload(_vtst(), points=3))
    block = _records(client, body["reaction_entry_id"])[0]["barrierless"]
    assert block["potential_basis"] == "scanned_path"
    assert block["path_coordinate_atom_indices"] == [1, 5]
    assert [(p["ordinal"], round(p["coordinate_angstrom"], 3)) for p in block["path_points"]] == [
        (1, 1.6),
        (2, 2.0),
        (3, 2.4),
    ]


def test_path_points_are_read_with_their_calculation(client, db_session) -> None:
    body = _post(client, _payload(_vtst(), points=3))
    block = _records(client, body["reaction_entry_id"])[0]["barrierless"]
    refs = [point["calculation_ref"] for point in block["path_points"]]
    assert [point["ordinal"] for point in block["path_points"]] == [1, 2, 3]
    assert len(set(refs)) == 3 and all(refs)
    for ref in refs:
        read = client.get(f"/api/v1/scientific/calculations/{ref}")
        assert read.status_code == 200, read.text[:500]


_TRANSITION_STATE_KEYS = {
    "has_transition_state_entry",
    "has_ts_opt_evidence",
    "has_ts_freq_evidence",
    "has_ts_sp_evidence",
    "has_path_search_or_irc_evidence",
    "has_geometry_validation",
    "has_scf_stability",
}


def _checklist(client, body: dict) -> tuple[dict, dict]:
    response = client.get(
        f"/api/v1/scientific/reaction-entries/{body['reaction_entry_id']}/kinetics?include_reference=true"
    )
    assert response.status_code == 200, response.text[:800]
    read = response.json()
    evidence = (read["records"] + (read.get("reference_records") or []))[0]["evidence_completeness"]
    return evidence, evidence["checklist"]


@pytest.mark.parametrize(
    ("block", "points"),
    [(_vrc(), 0), (_pst(), 0), (_vtst(), 3)],
    ids=["vrc-tst", "phase-space-theory", "variational-tst-scan"],
)
def test_a_barrierless_checklist_has_no_transition_state_predicates(client, db_session, block, points) -> None:
    evidence, checklist = _checklist(client, _post(client, _payload(block, points=points)))
    assert not _TRANSITION_STATE_KEYS & set(checklist)
    assert {"has_source_calculations", "has_uncertainty"} <= set(checklist)
    assert evidence["max"] == len(checklist)
    assert evidence["score"] == sum(checklist.values())


def test_a_scanned_rate_counts_its_path_points(client, db_session) -> None:
    _, three = _checklist(client, _post(client, _payload(_vtst(), points=3)))
    assert three["has_reaction_path_points"] is True
    _, one = _checklist(client, _post(client, _payload(_vtst(), points=1)))
    assert one["has_reaction_path_points"] is False
    for block in (_vrc(), _pst()):
        _, other = _checklist(client, _post(client, _payload(block)))
        assert "has_reaction_path_points" not in other


def test_a_rate_through_a_transition_state_keeps_the_nine_predicates(client, db_session) -> None:
    payload = _payload(None)
    payload["transition_state"] = {
        "charge": 0,
        "multiplicity": 1,
        "geometry": {"key": "ts-geom", "xyz_text": _XYZ["ch4"]},
        "calculation": {
            "key": "ts-opt",
            "type": "opt",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "opt_converged": True,
        },
    }
    body = _post(client, payload)
    response = client.get(
        f"/api/v1/scientific/reaction-entries/{body['reaction_entry_id']}/kinetics?include_reference=true"
    )
    assert response.status_code == 200, response.text[:800]
    payload = response.json()
    record = (payload["records"] + (payload.get("reference_records") or []))[0]
    assert record["barrierless"] is None
    evidence = record["evidence_completeness"]
    assert set(evidence["checklist"]) == {"has_source_calculations", "has_uncertainty"} | _TRANSITION_STATE_KEYS
    assert evidence["max"] == 9


# -- optional files, labels, uncertainty --------------------------------------------------------------------------

_OPTIONAL_KINDS = (
    ("vrc_sampling_template", "run.tml"),
    ("vrc_tst_input", "tst.inp"),
    ("vrc_dividing_surfaces", "divsur.inp"),
    ("vrc_structure_input", "structure.inp"),
    ("vrc_raw_flux", "mc_flux.out"),
    ("mess_output", "mess_rotd.out"),
)


def test_optional_files_are_stored_and_never_change_what_backs_the_rate(client, db_session) -> None:
    block = _vrc()
    block["files"] += [_file(kind, name, b"text\n") for kind, name in _OPTIONAL_KINDS]
    body = _post(client, _payload(block))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (WITH_OUTPUTS, [])
    kinds = db_session.execute(text("SELECT kind::text FROM kinetics_artifact")).scalars().all()
    assert sorted(kinds) == sorted(["mess_input", "vrc_flux", *(kind for kind, _ in _OPTIONAL_KINDS)])


def test_optional_files_cannot_stand_in_for_the_required_ones(client, db_session) -> None:
    block = _vrc()
    block["files"] = [_file(kind, name, b"text\n") for kind, name in _OPTIONAL_KINDS]
    body = _post(client, _payload(block))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (
        PARTIAL,
        ["kinetics_barrierless_mess_input_missing", "kinetics_barrierless_flux_file_missing"],
    )


def test_mess_output_goes_with_any_method(client, db_session) -> None:
    block = _pst(files=[_file("mess_output", "mess_pst.out", b"rates\n")])
    body = _post(client, _payload(block))
    assert _stamp(db_session, body["kinetics_ids"][0]) == (WITH_OUTPUTS, [])


def test_a_flux_file_states_its_barrier_label_and_no_other_file_does(client) -> None:
    unlabelled = _vrc()
    unlabelled["files"] = [_file("mess_input", "mess.inp", _MESS_INPUT), _file("vrc_flux", "flux.dat", _FLUX)]
    _refused(client, _payload(unlabelled), "kinetics_barrierless_file_label_invalid")
    stray = _vrc()
    stray["files"][0]["mess_barrier_label"] = "B1"
    _refused(client, _payload(stray), "kinetics_barrierless_file_label_invalid")


def test_the_barrier_label_is_stored_and_checked_in_the_database(db_session, client) -> None:
    _post(client, _payload(_vrc(files=[_file("mess_input", "mess.inp", _MESS_INPUT), _flux(label="B7")])))
    rows = db_session.execute(
        text("SELECT kind::text, mess_barrier_label FROM kinetics_artifact ORDER BY kind")
    ).all()
    assert [tuple(r) for r in rows] == [("mess_input", None), ("vrc_flux", "B7")]
    with pytest.raises(Exception, match="label_only_for_vrc_flux"):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE kinetics_artifact SET mess_barrier_label = NULL WHERE kind::text = 'vrc_flux'"))


def test_the_sampling_relative_error_is_stored_and_must_be_positive(client, db_session) -> None:
    _post(client, _payload(_vrc(sampling_relative_error=0.03)))
    assert db_session.scalar(text("SELECT sampling_relative_error FROM kinetics_barrierless_treatment")) == 0.03
    for bad in (0, -0.1):
        _invalid(client, _payload(_vrc(sampling_relative_error=bad)))


# -- phase space theory ------------------------------------------------------------------------------------------


def test_pst_states_its_level_and_where_the_prefactor_came_from(client, db_session) -> None:
    body = _post(client, _payload(_pst(tst_level="j0", prefactor_source="estimated")))
    row = db_session.execute(
        text(
            "SELECT pst_potential_prefactor_au, pst_potential_exponent, pst_tst_level::text, pst_prefactor_source::text "
            "FROM kinetics_barrierless_treatment"
        )
    ).one()
    assert tuple(row) == (12.5, 6, "j0", "estimated")
    block = _records(client, body["reaction_entry_id"])[0]["barrierless"]
    assert (block["tst_level"], block["prefactor_source"]) == ("j0", "estimated")
    from app.services.trust import evaluate_computed_kinetics

    outcome = evaluate_computed_kinetics(db_session, body["kinetics_ids"][0])
    assert outcome.checks["barrierless_rate_rests_on_sampled_potential"].value == "warning"


@pytest.mark.parametrize("exponent", [2, 1, 0])
def test_a_pst_exponent_must_exceed_two(client, exponent) -> None:
    _invalid(client, _payload(_pst(potential_exponent=exponent)))


@pytest.mark.parametrize("field", ["tst_level", "prefactor_source"])
def test_a_pst_level_or_source_outside_the_vocabulary_is_refused(client, field) -> None:
    _invalid(client, _payload(_pst(**{field: "guess"})))


# -- symmetry ---------------------------------------------------------------------------------------------------


def _symmetry(**patch) -> dict:
    parts = {
        "fragment_symmetry_numbers": [6, 1],
        "identical_fragments": False,
        "facets_sampled": 1,
        "facets_total": 2,
        "master_equation_symmetry_factor": 3.0,
    }
    parts.update(patch)
    return parts


def test_a_vrc_symmetry_factor_that_matches_its_parts_is_stored_without_a_warning(client, db_session) -> None:
    body = _post(client, _payload(_vrc(**_symmetry())))
    assert "kinetics_barrierless_symmetry_factor_mismatch" not in _codes(body)
    row = db_session.execute(
        text(
            "SELECT fragment_symmetry_number_a, fragment_symmetry_number_b, identical_fragments, facets_sampled, "
            "facets_total, master_equation_symmetry_factor FROM kinetics_barrierless_treatment"
        )
    ).one()
    assert tuple(row) == (6, 1, False, 1, 2, 3.0)


def test_a_folded_symmetry_factor_is_accepted(client) -> None:
    body = _post(client, _payload(_vrc(**_symmetry(master_equation_symmetry_factor=3 / 0.85))))
    assert "kinetics_barrierless_symmetry_factor_mismatch" not in _codes(body)


def test_a_vrc_symmetry_factor_that_disagrees_warns_with_its_context_and_is_not_held_back(client, db_session) -> None:
    body = _post(client, _payload(_vrc(**_symmetry(master_equation_symmetry_factor=6.0, dynamical_correction_factor=1.0))))
    (warning,) = [w for w in body["warnings"] if w["code"] == "kinetics_barrierless_symmetry_factor_mismatch"]
    assert warning["field"].endswith("barrierless.master_equation_symmetry_factor")
    assert warning["context"] == {
        "method": "vrc_tst",
        "stated": 6.0,
        "product": 3.0,
        "product_over_kappa": 3.0,
        "tolerance": 0.001,
    }
    assert "6" in warning["message"] and "3" in warning["message"]
    assert _stamp(db_session, body["kinetics_ids"][0]) == (WITH_OUTPUTS, [])


def test_a_pst_symmetry_factor_is_judged_without_a_facet_term(client) -> None:
    parts = {"fragment_symmetry_numbers": [6, 1], "identical_fragments": False}
    ok = _post(client, _payload(_pst(**parts, master_equation_symmetry_factor=6.0)))
    assert "kinetics_barrierless_symmetry_factor_mismatch" not in _codes(ok)
    bad = _post(client, _payload(_pst(**parts, master_equation_symmetry_factor=3.0)))
    assert "kinetics_barrierless_symmetry_factor_mismatch" in _codes(bad)


def test_the_server_and_the_shared_function_agree(client, db_session) -> None:
    from tckdb_schemas.barrierless_symmetry import barrierless_symmetry_warnings

    for stated in (3.0, 6.0, 72.0):
        body = _post(client, _payload(_vrc(**_symmetry(master_equation_symmetry_factor=stated, dynamical_correction_factor=None))))
        expected = barrierless_symmetry_warnings(
            method="vrc_tst",
            fragment_symmetry_numbers=[6, 1],
            identical_fragments=False,
            facets_sampled=1,
            facets_total=2,
            master_equation_symmetry_factor=stated,
        )
        assert ("kinetics_barrierless_symmetry_factor_mismatch" in _codes(body)) is bool(expected)


@pytest.mark.parametrize(
    "block",
    [
        _vrc(master_equation_symmetry_factor=3.0),
        _vrc(master_equation_symmetry_factor=3.0, fragment_symmetry_numbers=[6, 1], identical_fragments=False),
        _vrc(facets_sampled=1),
        _vrc(facets_total=2),
    ],
    ids=["factor-alone", "factor-without-facets", "sampled-alone", "total-alone"],
)
def test_a_symmetry_factor_is_not_stated_alone(client, block) -> None:
    _refused(client, _payload(block), "kinetics_barrierless_symmetry_incomplete")


def test_a_pst_symmetry_factor_needs_no_facets_but_needs_its_numbers(client) -> None:
    _post(client, _payload(_pst(fragment_symmetry_numbers=[6, 1], identical_fragments=False, master_equation_symmetry_factor=6.0)))
    _refused(client, _payload(_pst(master_equation_symmetry_factor=6.0)), "kinetics_barrierless_symmetry_incomplete")


def test_the_symmetry_check_refuses_nothing_the_fields_allow(client) -> None:
    _post(client, _payload(_vrc(fragment_symmetry_numbers=[6, 1], identical_fragments=False, facets_sampled=1, facets_total=2)))


# -- what the missing MESS input means --------------------------------------------------------------------------


def test_a_flux_without_a_master_equation_input_is_said_not_to_be_a_rate(client) -> None:
    block = _vrc()
    block["files"] = [_flux()]
    body = _post(client, _payload(block))
    (warning,) = [w for w in body["warnings"] if w["code"] == "kinetics_barrierless_mess_input_missing"]
    assert "not a rate" in warning["message"]


# -- an estimated prefactor -------------------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["computed", "literature", None])
def test_a_prefactor_that_is_not_estimated_carries_no_estimate_label(client, db_session, source) -> None:
    from app.services.trust import evaluate_computed_kinetics

    block = _pst(prefactor_source=source) if source else _pst()
    body = _post(client, _payload(block))
    assert "kinetics_barrierless_prefactor_estimated" not in _codes(body)
    outcome = evaluate_computed_kinetics(db_session, body["kinetics_ids"][0])
    # A warning-kind check is recorded only when it fires.
    assert "barrierless_rate_rests_on_estimated_potential" not in outcome.checks


def test_an_estimated_prefactor_is_visible_and_never_blocks(client, db_session, approve) -> None:
    from app.services.trust import evaluate_computed_kinetics

    body = _post(client, _payload(_pst(prefactor_source="estimated")))
    kinetics_id = body["kinetics_ids"][0]
    (warning,) = [w for w in body["warnings"] if w["code"] == "kinetics_barrierless_prefactor_estimated"]
    assert warning["field"].endswith("barrierless.prefactor_source")
    assert "estimated" in warning["message"] and "not held back" in warning["message"]
    assert _stamp(db_session, kinetics_id) == (WITH_OUTPUTS, [])
    outcome = evaluate_computed_kinetics(db_session, kinetics_id)
    assert outcome.checks["barrierless_rate_rests_on_estimated_potential"].value == "warning"
    assert approve(kinetics_id).status_code == 200


def test_the_estimate_label_belongs_to_phase_space_theory_only(client, db_session) -> None:
    from app.services.trust import evaluate_computed_kinetics

    body = _post(client, _payload(_vrc()))
    outcome = evaluate_computed_kinetics(db_session, body["kinetics_ids"][0])
    assert outcome.checks["barrierless_rate_rests_on_estimated_potential"].value == "not_applicable"


# -- out-of-range numbers are refused, not stored ---------------------------------------------------------------


@pytest.mark.parametrize(
    "patch",
    [
        {"fragment_symmetry_numbers": [40000, 1], "identical_fragments": False},
        {"fragment_symmetry_numbers": [0, 1], "identical_fragments": False},
        {"facets_sampled": 1, "facets_total": 3_000_000_000},
        {"facets_sampled": 3_000_000_000, "facets_total": 3_000_000_001},
        {"facets_sampled": 0, "facets_total": 2},
    ],
    ids=["number-above-smallint", "number-zero", "total-above-integer", "sampled-above-integer", "sampled-zero"],
)
def test_a_symmetry_number_or_facet_count_out_of_range_is_refused(client, patch) -> None:
    _invalid(client, _payload(_vrc(**patch)))


# -- contradictions among the parts of the symmetry factor -------------------------------------------------------


def test_more_facets_sampled_than_the_surface_has_is_refused(client) -> None:
    response = client.post(_BUNDLE, json=_payload(_vrc(**_symmetry(facets_sampled=3, facets_total=2))))
    assert response.status_code == 422, response.text[:800]
    body = response.json()
    assert body["code"] == "kinetics_barrierless_symmetry_contradiction"
    assert body["context"]["fields"] == ["facets_sampled", "facets_total"]
    _post(client, _payload(_vrc(**_symmetry(facets_sampled=2, facets_total=2, master_equation_symmetry_factor=6.0))))


def test_identical_fragments_have_equal_symmetry_numbers(client) -> None:
    unequal = _symmetry(fragment_symmetry_numbers=[6, 3], identical_fragments=True, master_equation_symmetry_factor=18)
    response = client.post(_BUNDLE, json=_payload(_vrc(**unequal)))
    assert response.status_code == 422, response.text[:800]
    body = response.json()
    assert body["code"] == "kinetics_barrierless_symmetry_contradiction"
    assert body["context"]["fields"] == ["fragment_symmetry_numbers", "identical_fragments"]
    equal = _symmetry(fragment_symmetry_numbers=[6, 6], identical_fragments=True, master_equation_symmetry_factor=36)
    _post(client, _payload(_vrc(**equal)))
    _post(client, _payload(_vrc(**_symmetry(fragment_symmetry_numbers=[6, 3], identical_fragments=False))))


# -- one record is one barrierless channel ------------------------------------------------------------------------


def test_the_flux_files_of_one_rate_name_one_barrier(client) -> None:
    block = _vrc()
    block["files"] = [_file("mess_input", "mess.inp", _MESS_INPUT), _flux("a.dat", "B1"), _flux("b.dat", "B2")]
    _refused(client, _payload(block), "kinetics_barrierless_file_label_invalid")
    same = _vrc()
    same["files"] = [_file("mess_input", "mess.inp", _MESS_INPUT), _flux("a.dat", "B1"), _flux("b.dat", "B1")]
    _post(client, _payload(same))

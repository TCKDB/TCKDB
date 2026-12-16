"""A conformer whose primary optimisation states constraints is not a stationary point.

Shaped like the variational-TST bundle of ``test_api_barrierless_kinetics``: ``CH3 + H -> CH4`` with the adduct
carrying one real minimum and a path point per stretch of the forming bond, each path point a frequency on a
conformer of its own whose optimisation froze that bond. Two consequences are held here:

* such an observation defines no basin, joins none and represents none (the minimum stays the representative of its
  group, no path point shares a group with it, and no wide-basin warning is raised);
* a frequency on such a conformer is not held to the species-minimum rule (an imaginary mode above tau is accepted and
  stored as provenance), while the same mode on an unconstrained optimisation is refused as before.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import text

from tests.api.test_api_barrierless_kinetics import _BUNDLE, _codes, _payload, _post, _vrc

_POINTS = 7
_IMAGINARY_MODE_CM1 = -500.0
_BOND = {"constraint_index": 1, "constraint_kind": "bond", "atom1_index": 1, "atom2_index": 5}


@pytest.fixture(autouse=True)
def _store(monkeypatch):
    def fake(content: bytes, sha256: str, **_kwargs) -> str:
        return f"s3://test-bucket/{sha256[:2]}/{sha256}"

    monkeypatch.setattr("app.services.artifact_persistence.store_artifact", fake)


def _path_bundle(*, constrained: bool = True, imaginary_on: tuple[int, ...] = tuple(range(1, _POINTS + 1))) -> dict:
    """The CH3 + H -> CH4 bundle: ``_POINTS`` path points on CH4, each frozen along the forming C-H bond."""
    payload = copy.deepcopy(_payload(_vrc(), points=_POINTS, points_on="ch4"))
    adduct = next(sp for sp in payload["species"] if sp["key"] == "ch4")
    for ordinal in range(1, _POINTS + 1):
        conformer = next(c for c in adduct["conformers"] if c["key"] == f"ch4-conf-pt{ordinal}")
        if constrained:
            # a frozen coordinate is not a converged geometry: the depositor does not say it converged
            conformer["calculation"].pop("opt_converged")
            conformer["calculation"]["constraints"] = [dict(_BOND)]
        if ordinal in imaginary_on:
            freq = next(c for c in adduct["calculations"] if c["key"] == f"ch4-pt{ordinal}")
            freq["freq_n_imag"] = 1
            freq["freq_imag_freq_cm1"] = _IMAGINARY_MODE_CM1
    return payload


def _ch4_groups(db_session) -> list[dict]:
    """Each conformer group of the CH4 entry: id, representative observation, clique flag and its observations."""
    db_session.expire_all()
    rows = db_session.execute(
        text(
            "SELECT g.id, g.representative_observation_id AS rep, g.basin_is_clique AS clique, "
            "array_agg(o.id ORDER BY o.id) AS members "
            "FROM conformer_group g JOIN species_entry e ON e.id = g.species_entry_id "
            "JOIN species s ON s.id = e.species_id JOIN conformer_observation o ON o.conformer_group_id = g.id "
            "WHERE s.smiles = 'C' GROUP BY g.id ORDER BY g.id"
        )
    ).all()
    return [{"id": r.id, "rep": r.rep, "clique": r.clique, "members": list(r.members)} for r in rows]


def _constrained_observations(db_session) -> set[int]:
    return set(
        db_session.execute(
            text(
                "SELECT DISTINCT c.conformer_observation_id FROM calculation c "
                "JOIN calculation_constraint k ON k.calculation_id = c.id WHERE c.type = 'opt'"
            )
        ).scalars()
    )


def _wide_basin_rows(db_session) -> int:
    return db_session.execute(
        text("SELECT count(*) FROM deposit_warning WHERE code = 'conformer_basin_wide'")
    ).scalar_one()


def test_path_points_join_no_basin_and_the_minimum_stays_the_representative(client, db_session) -> None:
    body = _post(client, _path_bundle())

    assert "conformer_basin_wide" not in _codes(body)
    assert _wide_basin_rows(db_session) == 0

    groups = _ch4_groups(db_session)
    path_points = _constrained_observations(db_session)
    assert len(path_points) == _POINTS
    minimum_groups = [g for g in groups if not set(g["members"]) & path_points]
    assert len(minimum_groups) == 1, groups
    minimum = minimum_groups[0]
    assert len(minimum["members"]) == 1 and minimum["rep"] == minimum["members"][0]
    assert minimum["clique"] is True
    # each path point sits alone, in a group no other structure shares
    path_groups = [g for g in groups if set(g["members"]) & path_points]
    assert len(path_groups) == _POINTS
    assert all(len(g["members"]) == 1 for g in path_groups), path_groups


def test_a_path_point_frequency_with_an_imaginary_mode_is_accepted_and_stored(client, db_session) -> None:
    body = _post(client, _path_bundle())

    assert "n_imag_contradicts_minimum" not in _codes(body)
    assert "minimum_imaginary_modes_below_tau" not in _codes(body)
    rows = db_session.execute(
        text(
            "SELECT r.n_imag, r.imag_freq_cm1, r.imaginary_mode_structural_flag AS flag "
            "FROM calc_freq_result r JOIN calculation c ON c.id = r.calculation_id "
            "JOIN species_entry e ON e.id = c.species_entry_id JOIN species s ON s.id = e.species_id "
            "WHERE s.smiles = 'C' AND r.n_imag = 1"
        )
    ).all()
    assert len(rows) == _POINTS
    assert {r.imag_freq_cm1 for r in rows} == {_IMAGINARY_MODE_CM1}
    assert {r.flag for r in rows} == {None}


def test_the_same_imaginary_mode_on_an_unconstrained_optimisation_is_still_refused(client) -> None:
    payload = _path_bundle(constrained=False, imaginary_on=(1,))
    response = client.post(_BUNDLE, json=payload)
    assert response.status_code == 422, response.text[:1500]
    assert response.json()["code"] == "n_imag_contradicts_minimum"


def test_one_unconstrained_point_among_constrained_ones_is_still_refused(client) -> None:
    payload = _path_bundle()
    adduct = next(sp for sp in payload["species"] if sp["key"] == "ch4")
    conformer = next(c for c in adduct["conformers"] if c["key"] == "ch4-conf-pt3")
    conformer["calculation"].pop("constraints")
    response = client.post(_BUNDLE, json=payload)
    assert response.status_code == 422, response.text[:1500]
    assert response.json()["code"] == "n_imag_contradicts_minimum"


def _conformer_upload(*, constrained: bool, imag_freq_cm1: float = _IMAGINARY_MODE_CM1) -> dict:
    calculation: dict = {
        "type": "opt",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
    }
    if constrained:
        calculation["constraints"] = [dict(_BOND)]
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "geometry": {
            "xyz_text": "5\nCH4 stretched\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\n"
            "H -0.629 0.629 -0.629\nH 1.4 1.4 1.4"
        },
        "calculation": calculation,
        "additional_calculations": [
            {
                "type": "freq",
                "software_release": {"name": "Gaussian", "version": "16"},
                "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
                "freq_result": {"n_imag": 1, "imag_freq_cm1": imag_freq_cm1},
            }
        ],
    }


def test_conformer_upload_with_a_constrained_primary_accepts_an_imaginary_mode(client, db_session) -> None:
    response = client.post("/api/v1/uploads/conformers", json=_conformer_upload(constrained=True))
    assert response.status_code == 201, response.text[:1500]
    codes = {w["code"] for w in response.json()["warnings"]}
    assert not codes & {"n_imag_contradicts_minimum", "minimum_imaginary_modes_below_tau"}
    stored = db_session.execute(
        text(
            "SELECT n_imag, imag_freq_cm1, imaginary_mode_structural_flag AS flag FROM calc_freq_result"
        )
    ).one()
    assert (stored.n_imag, stored.imag_freq_cm1, stored.flag) == (1, _IMAGINARY_MODE_CM1, None)


def test_conformer_upload_with_an_unconstrained_primary_still_refuses_it(client) -> None:
    response = client.post("/api/v1/uploads/conformers", json=_conformer_upload(constrained=False))
    assert response.status_code == 422, response.text[:1500]
    assert response.json()["code"] == "n_imag_contradicts_minimum"


def test_a_soft_mode_on_a_constrained_conformer_earns_no_minimum_warning_and_no_structural_flag(client, db_session) -> None:
    """A mode below tau on a minimum is accepted with a warning and a stored "judged, not flagged"; here it is neither."""
    response = client.post("/api/v1/uploads/conformers", json=_conformer_upload(constrained=True, imag_freq_cm1=-20.0))
    assert response.status_code == 201, response.text[:1500]
    assert "minimum_imaginary_modes_below_tau" not in {w["code"] for w in response.json()["warnings"]}
    stored = db_session.execute(
        text("SELECT n_imag, imag_freq_cm1, imaginary_mode_structural_flag AS flag FROM calc_freq_result")
    ).one()
    assert (stored.n_imag, stored.imag_freq_cm1, stored.flag) == (1, -20.0, None)


def test_a_soft_mode_on_an_unconstrained_conformer_keeps_its_minimum_warning_and_flag(client, db_session) -> None:
    response = client.post("/api/v1/uploads/conformers", json=_conformer_upload(constrained=False, imag_freq_cm1=-20.0))
    assert response.status_code == 201, response.text[:1500]
    assert "minimum_imaginary_modes_below_tau" in {w["code"] for w in response.json()["warnings"]}
    flag = db_session.execute(text("SELECT imaginary_mode_structural_flag FROM calc_freq_result")).scalar_one()
    assert flag is False

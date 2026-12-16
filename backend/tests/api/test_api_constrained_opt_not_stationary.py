"""A conformer whose primary optimisation states constraints is not a stationary point.

Shaped like the variational-TST bundle of ``test_api_barrierless_kinetics``: ``CH3 + H -> CH4`` with the adduct
carrying one real minimum and a path point per stretch of the forming bond, each path point a frequency on a
conformer of its own whose optimisation froze that bond. Two consequences are held here:

* such an observation defines no basin, joins none, and is the representative of a group of its own alone (the minimum stays
  the representative of its group, no path point shares a group with it, and no wide-basin warning is raised);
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


def _path_bundle(
    *,
    constrained: bool = True,
    imaginary_on: tuple[int, ...] = tuple(range(1, _POINTS + 1)),
    imaginary_mode_cm1: float = _IMAGINARY_MODE_CM1,
    refined: tuple[int, ...] = (),
    refinement_constrained: bool = False,
    refinement_last: bool = False,
) -> dict:
    """The CH3 + H -> CH4 bundle: ``_POINTS`` path points on CH4, each frozen along the forming C-H bond.

    ``refined`` names the points a later optimisation of the same conformer starts from the frozen one: unconstrained
    unless ``refinement_constrained``, and listed before the frequencies unless ``refinement_last``.
    """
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
            freq["freq_imag_freq_cm1"] = imaginary_mode_cm1
    for ordinal in refined:
        refinement = {
            "key": f"ch4-refine-pt{ordinal}",
            "type": "opt",
            "conformer_key": f"ch4-conf-pt{ordinal}",
            "geometry_key": f"ch4-pt{ordinal}-geom",
            "software_release": adduct["conformers"][0]["calculation"]["software_release"],
            "level_of_theory": adduct["conformers"][0]["calculation"]["level_of_theory"],
            "depends_on": [{"parent_calculation_key": f"ch4-opt-pt{ordinal}", "role": "optimized_from"}],
        }
        if refinement_constrained:
            refinement["constraints"] = [dict(_BOND)]
        else:
            refinement["opt_converged"] = True
        if refinement_last:
            adduct["calculations"].append(refinement)
        else:
            adduct["calculations"].insert(0, refinement)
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
            "H -0.629 0.629 -0.629\nH 1.4 -1.4 -1.4"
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


def _flags(db_session) -> list:
    return list(
        db_session.execute(
            text(
                "SELECT r.imaginary_mode_structural_flag FROM calc_freq_result r "
                "JOIN calculation c ON c.id = r.calculation_id "
                "JOIN species_entry e ON e.id = c.species_entry_id JOIN species s ON s.id = e.species_id "
                "WHERE s.smiles = 'C' AND r.n_imag = 1 ORDER BY r.calculation_id"
            )
        ).scalars()
    )


def test_a_soft_mode_on_a_constrained_path_point_stores_no_structural_flag(client, db_session) -> None:
    """The bundle route hands the exemption to the persistence of the species-level frequency, not only to the schema."""
    body = _post(client, _path_bundle(imaginary_on=(1, 2), imaginary_mode_cm1=-20.0))
    assert "minimum_imaginary_modes_below_tau" not in _codes(body)
    assert _flags(db_session) == [None, None]


def test_a_soft_mode_on_an_unconstrained_path_point_keeps_its_flag(client, db_session) -> None:
    body = _post(client, _path_bundle(constrained=False, imaginary_on=(1, 2), imaginary_mode_cm1=-20.0))
    assert "minimum_imaginary_modes_below_tau" in _codes(body)
    assert _flags(db_session) == [False, False]


def _computed_species(*, constrained: bool, imag_freq_cm1: float) -> dict:
    software = {"name": "Gaussian", "version": "16"}
    level = {"method": "B3LYP", "basis": "6-31G(d)"}
    primary: dict = {"key": "opt0", "type": "opt", "software_release": software, "level_of_theory": level}
    primary["opt_result"] = {"converged": True}
    if constrained:
        primary.pop("opt_result")
        primary["constraints"] = [dict(_BOND)]
    return {
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "conformers": [
            {
                "key": "c0",
                "geometry": {
                    "xyz_text": "5\nCH4 stretched\nC 0.0 0.0 0.0\nH 0.629 0.629 0.629\nH -0.629 -0.629 0.629\n"
                    "H -0.629 0.629 -0.629\nH 1.4 -1.4 -1.4"
                },
                "primary_calculation": primary,
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": software,
                        "level_of_theory": level,
                        "freq_result": {"n_imag": 1, "imag_freq_cm1": imag_freq_cm1},
                    }
                ],
            }
        ],
    }


def test_computed_species_with_a_constrained_primary_stores_a_soft_mode_unjudged(client, db_session) -> None:
    response = client.post("/api/v1/uploads/computed-species", json=_computed_species(constrained=True, imag_freq_cm1=-20.0))
    assert response.status_code == 201, response.text[:1500]
    assert "minimum_imaginary_modes_below_tau" not in {w["code"] for w in response.json()["warnings"]}
    assert _flags(db_session) == [None]


def test_computed_species_with_an_unconstrained_primary_stores_the_same_soft_mode_as_judged(client, db_session) -> None:
    response = client.post("/api/v1/uploads/computed-species", json=_computed_species(constrained=False, imag_freq_cm1=-20.0))
    assert response.status_code == 201, response.text[:1500]
    assert "minimum_imaginary_modes_below_tau" in {w["code"] for w in response.json()["warnings"]}
    assert _flags(db_session) == [False]


def test_a_constrained_pre_optimisation_refined_by_a_full_one_is_judged_as_the_full_one(client) -> None:
    """The stored observation takes the refinement as its primary, so its frequency is held to the minimum rule."""
    response = client.post(_BUNDLE, json=_path_bundle(imaginary_on=(1,), refined=(1,)))
    assert response.status_code == 422, response.text[:1500]
    assert response.json()["code"] == "n_imag_contradicts_minimum"


def test_a_refined_point_is_not_isolated_and_the_recompute_after_the_deposit_changes_nothing(client, db_session) -> None:
    from app.services.conformer_reassignment import reassign_conformer_groups
    from tests.services.test_conformer_basin_linkage import _is_a_no_op

    _post(client, _path_bundle(imaginary_on=(), refined=(1,)))
    from app.services.conformer_basin_store import isolated_observation_ids

    assert len(_constrained_observations(db_session)) == _POINTS
    isolated = isolated_observation_ids(db_session, sorted(_constrained_observations(db_session)))
    assert len(isolated) == _POINTS - 1, "the refined point's primary is the later, unconstrained optimisation"
    entry_id = db_session.execute(
        text("SELECT e.id FROM species_entry e JOIN species s ON s.id = e.species_id WHERE s.smiles = 'C'")
    ).scalar_one()
    report = reassign_conformer_groups(db_session, repair_revision="test-refined", species_entry_ids=[entry_id])
    assert _is_a_no_op(report), report.summary()


def test_a_constrained_point_refined_by_a_constrained_one_is_isolated_live_and_on_recompute(client, db_session) -> None:
    """The refinement is last in the payload, after the frequency: the primary the recompute picks is still judged by
    the end of the ``optimized_from`` chain, so the upload and the recompute isolate the same observations."""
    from app.services.conformer_basin_store import isolated_observation_ids
    from app.services.conformer_reassignment import reassign_conformer_groups
    from tests.services.test_conformer_basin_linkage import _is_a_no_op

    _post(
        client,
        _path_bundle(imaginary_on=(), refined=(1,), refinement_constrained=True, refinement_last=True),
    )

    observations = sorted(_constrained_observations(db_session))
    assert len(observations) == _POINTS
    # the recompute's own reading of each observation
    assert isolated_observation_ids(db_session, observations) == set(observations)
    # the upload's reading: every path point sits alone in a group of its own, the minimum in another
    groups = _ch4_groups(db_session)
    assert len(groups) == _POINTS + 1, groups
    assert all(len(g["members"]) == 1 for g in groups), groups
    entry_id = db_session.execute(
        text("SELECT e.id FROM species_entry e JOIN species s ON s.id = e.species_id WHERE s.smiles = 'C'")
    ).scalar_one()
    report = reassign_conformer_groups(db_session, repair_revision="test-refined-constrained", species_entry_ids=[entry_id])
    assert _is_a_no_op(report), report.summary()
    assert _ch4_groups(db_session) == groups


def _record_persisted_calculations(monkeypatch, module: str) -> list[tuple[bool, bool, bool]]:
    """Wrap the calculation seam one workflow calls; each call is ``(as_primary, constrained, minimum_rule_applies)``."""
    import importlib

    workflow = importlib.import_module(module)
    original = workflow.resolve_and_persist_calculation_with_results
    calls: list[tuple[bool, bool, bool]] = []

    def spy(session, calc_upload, **kwargs):
        calls.append(
            (bool(kwargs.get("as_primary")), bool(calc_upload.constraints), kwargs.get("minimum_rule_applies", True))
        )
        return original(session, calc_upload, **kwargs)

    monkeypatch.setattr(workflow, "resolve_and_persist_calculation_with_results", spy)
    return calls


@pytest.mark.parametrize(
    ("module", "post", "constrained_primaries"),
    [
        (
            "app.workflows.conformer",
            lambda client, c: client.post(
                "/api/v1/uploads/conformers", json=_conformer_upload(constrained=c, imag_freq_cm1=-20.0)
            ),
            1,
        ),
        (
            "app.workflows.computed_species",
            lambda client, c: client.post(
                "/api/v1/uploads/computed-species", json=_computed_species(constrained=c, imag_freq_cm1=-20.0)
            ),
            1,
        ),
        (
            "app.workflows.computed_reaction",
            lambda client, c: client.post(_BUNDLE, json=_path_bundle(constrained=c, imaginary_on=())),
            _POINTS,
        ),
    ],
    ids=["conformer", "computed-species", "computed-reaction"],
)
@pytest.mark.parametrize("constrained", [True, False])
def test_every_route_persists_a_constrained_primary_outside_the_minimum_rule(
    client, monkeypatch, module, post, constrained_primaries, constrained
) -> None:
    """The conformer's own optimisation is handed the same exemption as the calculations anchored to it.

    A wire-valid optimisation carries no frequency result of its own, so the effect cannot be seen in a stored row;
    the wiring is what holds it.
    """
    calls = _record_persisted_calculations(monkeypatch, module)
    response = post(client, constrained)
    assert response.status_code in (200, 201), response.text[:1500]

    primaries = [call for call in calls if call[0]]
    assert sum(1 for _, has_constraints, _ in primaries if has_constraints) == (constrained_primaries if constrained else 0)
    for _, has_constraints, minimum_rule_applies in primaries:
        assert minimum_rule_applies is not has_constraints, primaries


def test_the_hessian_refinement_note_survives_the_exemption(client, db_session) -> None:
    """The exemption drops the verdict on the modes, not the note that explains the stored tau."""
    from tests.api.test_api_input_deck_tau import _recorded
    from tests.api.test_api_orca_cc_numfreq_refinement import _CC_NUMFREQ
    from tests.api.test_api_orca_cc_numfreq_refinement import _payload as orca_payload

    payload = orca_payload(_CC_NUMFREQ, 0.31, parameters=_recorded("finite_difference_gradient"), n_imag=1)
    payload["conformers"][0]["primary_calculation"]["constraints"] = [dict(_BOND)]
    response = client.post("/api/v1/uploads/computed-species", json=payload)
    assert response.status_code == 201, response.text[:1500]
    codes = [w["code"] for w in response.json()["warnings"]]
    assert "hessian_method_refined" in codes
    assert not set(codes) & {"n_imag_contradicts_minimum", "minimum_imaginary_modes_below_tau"}

"""A statmech's stated external symmetry number against the full point group in the output log it cites.

Every case goes through the real upload routes, because a collector that is called and a warning that is stored and
returned are different claims. Each test names the mutation it kills.
"""

from __future__ import annotations

import base64

import pytest
from sqlalchemy import select

from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionRecordType as RT
from app.db.models.deposit_warning import DepositWarning
from app.db.models.statmech import Statmech
from app.services import artifact_warning_recheck, statmech_resolution
from app.services.trust.evaluator import evaluate_computed_statmech
from tests.api.artifact_urls import artifacts_url

CODE = "statmech_external_symmetry_disagrees_with_output_log"

GAUSSIAN = " Entering Gaussian System, Link 0=g16\n"
MOLPRO = " ***  PROGRAM SYSTEM MOLPRO  ***\n"

#: Methane-shaped logs: a Gaussian log that prints the full group Td.
METHANE_TD = GAUSSIAN + " Full point group                 TD      NOp  24\n Largest Abelian subgroup         D2      NOp   4\n"
#: An ethane-shaped log: the full group D3d and its Abelian subgroup C2h.
ETHANE_D3D = (
    GAUSSIAN
    + " Full point group                 D3D     NOp  12\n"
    + " Largest Abelian subgroup         C2H     NOp   4\n"
    + " Largest concise Abelian subgroup C2H     NOp   4\n"
)
ABELIAN_ONLY = GAUSSIAN + " Largest Abelian subgroup         C2H     NOp   4\n Largest concise Abelian subgroup C2H     NOp   4\n"
MOLPRO_TD = MOLPRO + " Point group  Td\n"
ATOM_OH = GAUSSIAN + " Full point group                 OH      NOp  48\n"
C1 = GAUSSIAN + " Full point group                 C1      NOp   1\n"

XYZ_CH4 = (
    "5\nmethane\n"
    "C  0.000  0.000  0.000\n"
    "H  0.629  0.629  0.629\n"
    "H -0.629 -0.629  0.629\n"
    "H -0.629  0.629 -0.629\n"
    "H  0.629 -0.629 -0.629"
)
XYZ_C2H6 = (
    "8\nethane\n"
    "C  0.000  0.000  0.763\n"
    "C  0.000  0.000 -0.763\n"
    "H  1.019  0.000  1.157\n"
    "H -0.510  0.882  1.157\n"
    "H -0.510 -0.882  1.157\n"
    "H -1.019  0.000 -1.157\n"
    "H  0.510 -0.882 -1.157\n"
    "H  0.510  0.882 -1.157"
)
XYZ_CH3D = (
    "5\nmethane-d1\n"
    "C  0.000  0.000  0.000\n"
    "D  0.629  0.629  0.629\n"
    "H -0.629 -0.629  0.629\n"
    "H -0.629  0.629 -0.629\n"
    "H  0.629 -0.629 -0.629"
)
XYZ_O = "1\nO atom\nO 0.0 0.0 0.0"

_LOT = {"method": "B3LYP", "basis": "6-31G(d)"}
_SOFTWARE = {"name": "Gaussian", "version": "16"}


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}"
    )


def _log(text: str | None, name: str = "x.log") -> list[dict]:
    if text is None:
        return []
    return [{"kind": "output_log", "filename": name, "content_base64": base64.b64encode(text.encode()).decode("ascii")}]


def _bundle(
    *,
    smiles: str = "C",
    multiplicity: int = 1,
    xyz: str = XYZ_CH4,
    sigma: int | None = 1,
    freq_log: str | None = None,
    opt_log: str | None = None,
    cite: tuple[str, ...] = ("freq",),
    software: dict | None = None,
) -> dict:
    software = software or _SOFTWARE
    statmech: dict = {
        "scientific_origin": "computed",
        "statmech_treatment": "rrho",
        "source_calculations": [{"calculation_key": f"{role}0", "role": role} for role in cite],
    }
    if sigma is not None:
        statmech["external_symmetry"] = sigma
    return {
        "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": multiplicity},
        "conformers": [
            {
                "key": "c0",
                "geometry": {"xyz_text": xyz},
                "primary_calculation": {
                    "key": "opt0",
                    "type": "opt",
                    "software_release": software,
                    "level_of_theory": _LOT,
                    "opt_result": {"converged": True},
                    "artifacts": _log(opt_log, "opt.log"),
                },
                "additional_calculations": [
                    {
                        "key": "freq0",
                        "type": "freq",
                        "software_release": software,
                        "level_of_theory": _LOT,
                        "freq_result": {"n_imag": 0},
                        "artifacts": _log(freq_log, "freq.log"),
                    }
                ],
            }
        ],
        "statmech": statmech,
    }


def _deposit(client, **kwargs):
    resp = client.post("/api/v1/uploads/computed-species", json=_bundle(**kwargs))
    assert resp.status_code == 201, resp.text[:1500]
    return resp


def _statmech(db_session) -> Statmech:
    db_session.expire_all()
    return db_session.scalars(select(Statmech).order_by(Statmech.id.desc())).first()


def _rows(db_session, record_type: RT | None = None) -> list[DepositWarning]:
    db_session.expire_all()
    query = select(DepositWarning).where(DepositWarning.code == CODE).order_by(DepositWarning.id)
    if record_type is not None:
        query = query.where(DepositWarning.record_type == record_type)
    return list(db_session.scalars(query))


def _warnings(resp) -> list[dict]:
    return [w for w in resp.json()["warnings"] if w["code"] == CODE]


# ---------------------------------------------------------------------------
# a bundle that carries the log
# ---------------------------------------------------------------------------


def test_methane_stated_one_against_a_logged_td_warns_with_both_values(client, db_session):
    """Kills: a collector that is never called by the bundle, a comparison that never fires."""
    resp = _deposit(client, freq_log=METHANE_TD)

    (warning,) = _warnings(resp)
    assert warning["field"] == "external_symmetry"
    context = warning["context"]
    assert (context["stated"], context["point_group"], context["implied"]) == (1, "Td", 12)
    assert (context["program"], context["source_role"]) == ("gaussian", "freq")
    # It names the frequency calculation, by its public ref.
    freq_calculation = db_session.get(Calculation, resp.json()["conformers"][0]["additional_calculations"][0]["calculation_id"])
    assert context["calculation_ref"] == freq_calculation.public_ref
    # The sentence names both numbers, the group and the program.
    for phrase in ("states an external symmetry number of 1", "Td", "implies 12", "Gaussian"):
        assert phrase in warning["message"]

    # It is stored on the statmech record, and on no other record.
    (row,) = _rows(db_session)
    assert (row.record_type, row.record_id) == (RT.statmech, _statmech(db_session).id)
    assert _rows(db_session, RT.calculation) == []


def test_ethane_whose_stated_number_agrees_with_the_full_group_is_silent(client, db_session):
    """The program printed the Abelian subgroup C2h as well. Kills: reading the ``Largest Abelian subgroup`` line."""
    resp = _deposit(client, smiles="CC", xyz=XYZ_C2H6, sigma=6, freq_log=ETHANE_D3D)
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_ethane_stated_wrongly_warns_against_the_full_group_not_the_subgroup(client, db_session):
    resp = _deposit(client, smiles="CC", xyz=XYZ_C2H6, sigma=3, freq_log=ETHANE_D3D)
    (warning,) = _warnings(resp)
    assert (warning["context"]["point_group"], warning["context"]["implied"]) == ("D3d", 6)


def test_a_log_that_prints_only_an_abelian_subgroup_is_silent(client, db_session):
    resp = _deposit(client, sigma=1, freq_log=ABELIAN_ONLY)
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_a_molpro_log_is_silent(client, db_session):
    """Molpro prints Abelian groups only. Kills: a Molpro branch reading ``Point group``."""
    resp = _deposit(client, sigma=1, freq_log=MOLPRO_TD, software={"name": "Molpro", "version": "2022.1"})
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_a_single_atom_is_silent_whatever_label_the_program_prints(client, db_session):
    """Kills: no atom check (Gaussian prints ``OH`` for an atom, which implies 24)."""
    resp = _deposit(client, smiles="[O]", multiplicity=3, xyz=XYZ_O, sigma=1, opt_log=ATOM_OH, cite=("opt",))
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_an_isotopologue_is_not_compared_with_a_point_group_found_at_default_masses(client, db_session):
    """CH3D is 3 and the program, at default masses, prints Td (12). Kills: comparing a substituted geometry."""
    resp = _deposit(client, smiles="[2H]C", xyz=XYZ_CH3D, sigma=3, freq_log=METHANE_TD)
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_a_statmech_that_states_no_symmetry_number_is_silent(client, db_session):
    resp = _deposit(client, sigma=None, freq_log=METHANE_TD)
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_a_log_of_a_calculation_cited_only_as_an_sp_is_not_read(client, db_session):
    """Only the freq role (and the opt role as its fallback) is read."""
    payload = _bundle(sigma=1, cite=("opt",))
    payload["conformers"][0]["additional_calculations"] = [
        {
            "key": "sp0",
            "type": "sp",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "sp_result": {"electronic_energy_hartree": -40.45},
            "artifacts": _log(METHANE_TD, "sp.log"),
        }
    ]
    payload["statmech"]["source_calculations"].append({"calculation_key": "sp0", "role": "sp"})
    resp = client.post("/api/v1/uploads/computed-species", json=payload)
    assert resp.status_code == 201, resp.text[:800]
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_an_opt_log_is_used_only_when_the_record_cites_no_freq_calculation(client, db_session):
    resp = _deposit(client, sigma=1, opt_log=METHANE_TD, cite=("opt",))
    (warning,) = _warnings(resp)
    assert warning["context"]["source_role"] == "opt"
    assert "optimisation calculation" in warning["message"]


def test_the_freq_calculation_decides_when_the_record_cites_both(client, db_session):
    """The opt log would warn (C1 implies 1 against 12); the freq log agrees. Kills: using the opt log first."""
    resp = _deposit(client, sigma=12, opt_log=C1, freq_log=METHANE_TD, cite=("opt", "freq"))
    assert _warnings(resp) == []
    assert _rows(db_session) == []


def test_a_collector_that_fails_leaves_the_deposit_stored(client, db_session, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("collector failed")

    monkeypatch.setattr(statmech_resolution, "evaluate_statmech_external_symmetry", _boom)
    resp = _deposit(client, freq_log=METHANE_TD)
    assert _warnings(resp) == []
    assert _statmech(db_session) is not None


# ---------------------------------------------------------------------------
# a log attached later
# ---------------------------------------------------------------------------


def _freq_calculation_id(resp) -> int:
    return resp.json()["conformers"][0]["additional_calculations"][0]["calculation_id"]


def test_a_log_attached_later_rechecks_the_statmech_that_cites_the_calculation(client, db_session):
    """Kills: no re-check on the artifacts route, and the warning stored on the calculation instead of the record."""
    resp = _deposit(client, sigma=1, freq_log=None)
    assert _rows(db_session) == []
    freq_id = _freq_calculation_id(resp)

    attached = client.post(artifacts_url(client, freq_id), json={"artifacts": _log(METHANE_TD)})
    assert attached.status_code == 201, attached.text
    (warning,) = _warnings(attached)
    assert (warning["context"]["stated"], warning["context"]["point_group"], warning["context"]["implied"]) == (1, "Td", 12)

    (row,) = _rows(db_session)
    assert (row.record_type, row.record_id) == (RT.statmech, _statmech(db_session).id)
    assert _rows(db_session, RT.calculation) == []


def test_a_second_attach_of_the_same_finding_adds_no_row(client, db_session):
    resp = _deposit(client, sigma=1, freq_log=None)
    freq_id = _freq_calculation_id(resp)
    for name in ("one.log", "two.log"):
        attached = client.post(artifacts_url(client, freq_id), json={"artifacts": _log(METHANE_TD, name)})
        assert attached.status_code == 201, attached.text
    assert len(_rows(db_session)) == 1


def test_a_warning_whose_row_failed_to_store_is_not_returned(client, db_session, monkeypatch):
    """Kills: the response reporting a warning that no row holds because the insert failed."""

    def _boom(*args, **kwargs):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(artifact_warning_recheck, "insert_record_warning", _boom)
    resp = _deposit(client, sigma=1, freq_log=None)
    freq_id = _freq_calculation_id(resp)
    attached = client.post(artifacts_url(client, freq_id), json={"artifacts": _log(METHANE_TD)})
    assert attached.status_code == 201, attached.text
    assert _warnings(attached) == []
    assert _rows(db_session) == []


def test_a_log_attached_later_that_agrees_adds_nothing(client, db_session):
    resp = _deposit(client, sigma=12, freq_log=None)
    freq_id = _freq_calculation_id(resp)
    attached = client.post(artifacts_url(client, freq_id), json={"artifacts": _log(METHANE_TD)})
    assert attached.status_code == 201, attached.text
    assert _warnings(attached) == []
    assert _rows(db_session) == []


def test_a_log_attached_to_a_calculation_no_statmech_cites_checks_nothing(client, db_session):
    resp = _deposit(client, sigma=1, freq_log=None)
    opt_id = resp.json()["conformers"][0]["primary_calculation"]["calculation_id"]
    attached = client.post(artifacts_url(client, opt_id), json={"artifacts": _log(METHANE_TD, "opt.log")})
    assert attached.status_code == 201, attached.text
    assert _warnings(attached) == []
    assert _rows(db_session) == []


# ---------------------------------------------------------------------------
# no effect on trust
# ---------------------------------------------------------------------------


def _without_ids(value):
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k != "id" and not k.endswith(("_id", "_ids", "_ref", "_refs"))}
    if isinstance(value, list):
        return [_without_ids(v) for v in value]
    return value


def test_the_warning_changes_no_trust_or_reproducibility_outcome(client, db_session, monkeypatch):
    """The same deposit is made twice, once as it is and once with the check silenced, and the two records are judged.

    Kills: any read of the warning by a trust or reproducibility rule. The warned run must hold the warning, so the
    comparison cannot pass by comparing two records that never carried one.
    """
    from app.services.reproducibility_rubric import evaluate_reproducibility

    def judged(statmech_id: int):
        trust = evaluate_computed_statmech(db_session, statmech_id).model_dump(mode="json")
        repro = evaluate_reproducibility(db_session, record_type="statmech", record_id=statmech_id)
        return (
            _without_ids(trust),
            repro.grade,
            sorted(c["name"] for c in repro.passed),
            sorted(c["name"] for c in repro.missing),
        )

    warned = _deposit(client, sigma=1, freq_log=METHANE_TD)
    assert len(_warnings(warned)) == 1
    warned_statmech = _statmech(db_session)
    assert [r.record_id for r in _rows(db_session, RT.statmech)] == [warned_statmech.id]

    monkeypatch.setattr(statmech_resolution, "evaluate_statmech_external_symmetry", lambda session, ids: {})
    silent = _deposit(client, sigma=1, freq_log=METHANE_TD)
    assert _warnings(silent) == []
    silent_statmech = _statmech(db_session)
    assert silent_statmech.id != warned_statmech.id
    assert [r.record_id for r in _rows(db_session, RT.statmech)] == [warned_statmech.id]

    assert judged(warned_statmech.id) == judged(silent_statmech.id)

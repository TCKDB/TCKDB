"""A transition state's multiplicity must have the parity its electron count allows, on every TS route.

The count is the reactant atoms' atomic numbers minus the transition state's charge, so it is known
whether or not a TS SMILES is sent.
"""

from __future__ import annotations

import pytest

CODE = "transition_state_multiplicity_parity_mismatch"
_BUNDLE = "/api/v1/uploads/computed-reaction"
_STANDALONE = "/api/v1/uploads/transition-states"

_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LOT = {"method": "wb97xd", "basis": "def2tzvp"}

_XYZ_CH4 = (
    "5\nmethane\n"
    "C  0.000  0.000  0.000\n"
    "H  0.629  0.629  0.629\n"
    "H -0.629 -0.629  0.629\n"
    "H -0.629  0.629 -0.629\n"
    "H  0.629 -0.629 -0.629"
)
_XYZ_OH = "2\nhydroxyl\nO 0.000 0.000 0.000\nH 0.000 0.000 0.970"
_XYZ_CH3 = (
    "4\nmethyl\n"
    "C  0.000  0.000  0.000\n"
    "H  1.080  0.000  0.000\n"
    "H -0.540  0.935  0.000\n"
    "H -0.540 -0.935  0.000"
)
_XYZ_H2O = "3\nwater\nO 0.000 0.000 0.000\nH 0.757 0.586 0.000\nH -0.757 0.586 0.000"
#: H3C...H...OH, 19 electrons.
_XYZ_TS_CH4_OH = (
    "7\nTS for CH4 + OH -> CH3 + H2O\n"
    "C  0.000  0.000  0.000\n"
    "H  1.030  0.000 -0.360\n"
    "H -0.515  0.892 -0.360\n"
    "H -0.515 -0.892 -0.360\n"
    "H  0.000  0.000  1.250\n"
    "O  0.000  0.000  2.550\n"
    "H  0.920  0.000  2.850"
)
#: HCN <-> HNC, 14 electrons.
_XYZ_HCN = "3\nHCN\nH 0.000 0.000 -1.066\nC 0.000 0.000 0.000\nN 0.000 0.000 1.156"
_XYZ_HNC = "3\nHNC\nH 0.000 0.000 -0.995\nN 0.000 0.000 0.000\nC 0.000 0.000 1.170"
_XYZ_TS_HCN = "3\nTS for HCN -> HNC\nC 0.000 0.000 0.000\nN 1.180 0.000 0.000\nH 0.600 1.100 0.000"
#: HO- ... CH3 ... Cl, charge -1, 36 electrons.
_XYZ_TS_SN2 = (
    "7\nTS for OH- + CH3Cl -> CH3OH + Cl-\n"
    "C  0.000  0.000  0.000\n"
    "H  1.070  0.000  0.000\n"
    "H -0.535  0.927  0.000\n"
    "H -0.535 -0.927  0.000\n"
    "O  0.000  0.000 -2.000\n"
    "H  0.900  0.000 -2.300\n"
    "Cl 0.000  0.000  2.300"
)
#: H3C...CH3, 18 electrons.
_XYZ_TS_ETHANE = (
    "8\nTS for CH3 + CH3 -> C2H6\n"
    "C  0.000  0.000  0.000\n"
    "H  1.030  0.000 -0.360\n"
    "H -0.515  0.892 -0.360\n"
    "H -0.515 -0.892 -0.360\n"
    "C  0.000  0.000  2.500\n"
    "H  1.030  0.000  2.860\n"
    "H -0.515  0.892  2.860\n"
    "H -0.515 -0.892  2.860"
)
#: H2O + e- -> OH- + H, charge -1, 11 electrons.
_XYZ_TS_DEA = "3\nTS for H2O + e- -> OH- + H\nO 0.000 0.000 0.000\nH 0.960 0.000 0.000\nH -0.400 1.300 0.000"

_CH4 = {"smiles": "C", "charge": 0, "multiplicity": 1}
_OH = {"smiles": "[OH]", "charge": 0, "multiplicity": 2}
_CH3 = {"smiles": "[CH3]", "charge": 0, "multiplicity": 2}
_H2O = {"smiles": "O", "charge": 0, "multiplicity": 1}
_ELECTRON = {"molecule_kind": "electron", "smiles": "[e-]", "charge": -1, "multiplicity": 2}


def _species(key: str, entry: dict, xyz: str) -> dict:
    return {
        "key": key,
        "species_entry": entry,
        "conformers": [
            {
                "key": f"{key}-conf",
                "geometry": {"key": f"{key}-geom", "xyz_text": xyz},
                "calculation": {
                    "key": f"{key}-opt",
                    "type": "opt",
                    "software_release": _SOFTWARE,
                    "level_of_theory": _LOT,
                    "opt_converged": True,
                },
            }
        ],
        "calculations": [],
    }


def _bundle(species: list[dict], reactant_keys: list[str], product_keys: list[str], ts_xyz: str, multiplicity: int) -> dict:
    return {
        "species": species,
        "reversible": True,
        "reactant_keys": reactant_keys,
        "product_keys": product_keys,
        "transition_state": {
            "charge": 0,
            "multiplicity": multiplicity,
            "geometry": {"key": "ts-geom", "xyz_text": ts_xyz},
            "calculation": {
                "key": "ts-opt",
                "type": "opt",
                "software_release": _SOFTWARE,
                "level_of_theory": _LOT,
                "opt_converged": True,
            },
            "label": "parity-ts",
        },
    }


def _ch4_oh_bundle(multiplicity: int) -> dict:
    return _bundle(
        [
            _species("ch4", _CH4, _XYZ_CH4),
            _species("oh", _OH, _XYZ_OH),
            _species("ch3", _CH3, _XYZ_CH3),
            _species("h2o", _H2O, _XYZ_H2O),
        ],
        ["ch4", "oh"],
        ["ch3", "h2o"],
        _XYZ_TS_CH4_OH,
        multiplicity,
    )


def _hcn_bundle(multiplicity: int) -> dict:
    return _bundle(
        [
            _species("hcn", {"smiles": "C#N", "charge": 0, "multiplicity": 1}, _XYZ_HCN),
            _species("hnc", {"smiles": "[C-]#[NH+]", "charge": 0, "multiplicity": 1}, _XYZ_HNC),
        ],
        ["hcn"],
        ["hnc"],
        _XYZ_TS_HCN,
        multiplicity,
    )


def _standalone(
    reactants: list[dict], products: list[dict], ts_xyz: str, multiplicity: int, *, charge: int = 0
) -> dict:
    return {
        "reaction": {
            "reversible": True,
            "reactants": [{"species_entry": entry} for entry in reactants],
            "products": [{"species_entry": entry} for entry in products],
        },
        "charge": charge,
        "multiplicity": multiplicity,
        "geometry": {"xyz_text": ts_xyz},
        "primary_opt": {
            "type": "opt",
            "software_release": _SOFTWARE,
            "level_of_theory": _LOT,
            "opt_result": {"converged": True},
        },
        "label": "parity-ts",
    }


def _assert_refused(response, electrons: int, multiplicity: int) -> None:
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == CODE, body
    assert body["context"] == {"electron_count": electrons, "multiplicity": multiplicity}
    assert "parity-ts" not in str(body["detail"])


# ---------------------------------------------------------------------------
# CH4 + OH -> CH3 + H2O: 19 electrons, so the saddle point must be a doublet (or quartet)
# ---------------------------------------------------------------------------


def test_bundle_ch4_oh_doublet_is_accepted(client) -> None:
    response = client.post(_BUNDLE, json=_ch4_oh_bundle(2))
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("multiplicity", [1, 3])
def test_bundle_ch4_oh_odd_multiplicity_is_refused(client, multiplicity) -> None:
    _assert_refused(client.post(_BUNDLE, json=_ch4_oh_bundle(multiplicity)), 19, multiplicity)


def _ch4_oh_standalone(multiplicity: int) -> dict:
    return _standalone([_CH4, _OH], [_CH3, _H2O], _XYZ_TS_CH4_OH, multiplicity)


def test_standalone_ch4_oh_doublet_is_accepted(client) -> None:
    response = client.post(_STANDALONE, json=_ch4_oh_standalone(2))
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("multiplicity", [1, 3])
def test_standalone_ch4_oh_odd_multiplicity_is_refused(client, multiplicity) -> None:
    _assert_refused(client.post(_STANDALONE, json=_ch4_oh_standalone(multiplicity)), 19, multiplicity)


# ---------------------------------------------------------------------------
# A closed-shell isomerisation: HCN -> HNC, 14 electrons
# ---------------------------------------------------------------------------


def test_closed_shell_isomerisation_singlet_is_accepted(client) -> None:
    response = client.post(_BUNDLE, json=_hcn_bundle(1))
    assert response.status_code == 201, response.text


def test_closed_shell_isomerisation_doublet_is_refused(client) -> None:
    _assert_refused(client.post(_BUNDLE, json=_hcn_bundle(2)), 14, 2)


# ---------------------------------------------------------------------------
# The charge, the participant rows, an electron and a pseudo reactant
# ---------------------------------------------------------------------------


def _sn2(multiplicity: int) -> dict:
    return _standalone(
        [{"smiles": "[OH-]", "charge": -1, "multiplicity": 1}, {"smiles": "CCl", "charge": 0, "multiplicity": 1}],
        [{"smiles": "CO", "charge": 0, "multiplicity": 1}, {"smiles": "[Cl-]", "charge": -1, "multiplicity": 1}],
        _XYZ_TS_SN2,
        multiplicity,
        charge=-1,
    )


def test_a_charged_saddle_point_counts_its_charge(client) -> None:
    """Atomic numbers total 35; the -1 charge makes 36 electrons, so a singlet is allowed and a doublet is not."""

    assert client.post(_STANDALONE, json=_sn2(1)).status_code == 201
    _assert_refused(client.post(_STANDALONE, json=_sn2(2)), 36, 2)


def _recombination(multiplicity: int) -> dict:
    return _standalone([_CH3, _CH3], [{"smiles": "CC", "charge": 0, "multiplicity": 1}], _XYZ_TS_ETHANE, multiplicity)


def test_a_reactant_appearing_twice_counts_twice(client) -> None:
    assert client.post(_STANDALONE, json=_recombination(1)).status_code == 201
    _assert_refused(client.post(_STANDALONE, json=_recombination(2)), 18, 2)


def _attachment(multiplicity: int) -> dict:
    return _standalone(
        [_H2O, _ELECTRON],
        [{"smiles": "[OH-]", "charge": -1, "multiplicity": 1}, {"smiles": "[H]", "charge": 0, "multiplicity": 2}],
        _XYZ_TS_DEA,
        multiplicity,
        charge=-1,
    )


def test_an_electron_reactant_is_counted_through_the_charge(client) -> None:
    assert client.post(_STANDALONE, json=_attachment(2)).status_code == 201
    _assert_refused(client.post(_STANDALONE, json=_attachment(1)), 11, 1)


def test_a_pseudo_reactant_exempts_the_check(client) -> None:
    lump = {"molecule_kind": "pseudo", "smiles": "LUMP", "charge": 0, "multiplicity": 1}
    payload = _standalone([lump, _OH], [_CH3, _H2O], _XYZ_TS_CH4_OH, 1)
    assert client.post(_STANDALONE, json=payload).status_code == 201

"""A reaction family is stated by the reaction entry: each deposit's entry keeps the family it states."""

from __future__ import annotations

_BODY = {
    "reactants": [
        {"species_entry": {"smiles": "CC", "charge": 0, "multiplicity": 1}},
        {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
    ],
    "products": [
        {"species_entry": {"smiles": "C[CH2]", "charge": 0, "multiplicity": 2}},
        {"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}},
    ],
}

_SEEDED = ("H_Abstraction", "Disproportionation")


def _post(client, family):
    body = {**_BODY, "reaction_family": family}
    if family is not None and family not in _SEEDED:
        body["reaction_family_source_note"] = "depositor note"  # required for a non-seeded family
    return client.post("/api/v1/uploads/reactions", json=body)


def _stored(client, response) -> dict:
    """The family columns of the entry a deposit created, with the family's name."""
    assert response.status_code == 201, response.text[:400]
    entry = client.get(f"/api/v1/reaction-entries/{response.json()['id']}").json()
    return {
        "reaction_id": entry["reaction_id"],
        "seeded": entry["reaction_family_id"] is not None,
        "raw": entry["reaction_family_raw"],
        "note": entry["reaction_family_source_note"],
    }


def _family_of(db_session, response) -> str | None:
    from app.db.models.reaction import ReactionEntry

    entry = db_session.get(ReactionEntry, response.json()["id"])
    return entry.reaction_family.name if entry.reaction_family else None


def test_one_reaction_deposited_under_four_families_keeps_one_per_entry(client, db_session):
    deposits = [_post(client, family) for family in ("H_Abstraction", "Disproportionation", "my own family", None)]
    stored = [_stored(client, response) for response in deposits]

    assert len({row["reaction_id"] for row in stored}) == 1
    assert len({response.json()["id"] for response in deposits}) == 4
    assert [_family_of(db_session, response) for response in deposits] == ["H_Abstraction", "Disproportionation", None, None]
    assert [(row["seeded"], row["raw"], row["note"]) for row in stored] == [
        (True, None, None),
        (True, None, None),
        (False, "my own family", "depositor note"),
        (False, None, None),
    ]
    reaction = client.get(f"/api/v1/reactions/{stored[0]['reaction_id']}").json()
    assert not {"reaction_family_id", "reaction_family_raw", "reaction_family_source_note"} & set(reaction)


def _post_mirror(client, family):
    """The same reaction written with its sides the other way round."""
    return client.post(
        "/api/v1/uploads/reactions",
        json={"reactants": _BODY["products"], "products": _BODY["reactants"], "reaction_family": family},
    )


def test_the_reaction_written_the_other_way_under_another_family_keeps_both_families(client, db_session):
    first = _post(client, "H_Abstraction")
    mirror = _post_mirror(client, "Disproportionation")
    assert first.status_code == 201 and mirror.status_code == 201, mirror.text[:400]
    assert first.json()["reaction_id"] == mirror.json()["reaction_id"]
    assert first.json()["id"] != mirror.json()["id"]
    assert _family_of(db_session, first) == "H_Abstraction"
    assert _family_of(db_session, mirror) == "Disproportionation"

    def searched(family):
        response = client.post(
            "/api/v1/scientific/reactions/search",
            json={"reactants": ["CC", "[OH]"], "products": ["C[CH2]", "O"], "orientation": "any", "family": family},
        )
        assert response.status_code == 200, response.text[:400]
        return [(record["reaction_entry_ref"], record["family"]) for record in response.json()["records"]]

    from app.db.models.reaction import ReactionEntry

    first_ref, mirror_ref = (db_session.get(ReactionEntry, r.json()["id"]).public_ref for r in (first, mirror))
    assert searched("H_Abstraction") == [(first_ref, "H_Abstraction")]
    assert searched("Disproportionation") == [(mirror_ref, "Disproportionation")]


# ---------------------------------------------------------------------------
# A bundle's family belongs to the bundle's own reaction only
# ---------------------------------------------------------------------------

_SOFTWARE = {"name": "Gaussian", "version": "16"}
_LOT = {"method": "wb97xd", "basis": "def2tzvp"}
_XYZ = {
    "h": ("[H]", 2, "1\nH atom\nH 0.0 0.0 0.0"),
    "h2": ("[H][H]", 1, "2\nH2\nH 0.0 0.0 0.0\nH 0.0 0.0 0.74"),
    "oh": ("[OH]", 2, "2\nOH\nO 0.0 0.0 0.0\nH 0.0 0.0 0.97"),
    "h2o": ("O", 1, "3\nH2O\nO 0.0 0.0 0.0\nH 0.0 0.76 0.59\nH 0.0 -0.76 0.59"),
}


def _bundle_species(key):
    smiles, mult, xyz = _XYZ[key]
    return {
        "key": key,
        "species_entry": {"smiles": smiles, "charge": 0, "multiplicity": mult},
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


def _bundle(family):
    return {
        "species": [_bundle_species(k) for k in ("h", "h2", "oh", "h2o")],
        "reactant_keys": ["h", "h"],
        "product_keys": ["h2"],
        "reaction_family": family,
        "kinetics": [
            {
                "scientific_origin": "computed",
                "model_kind": "arrhenius",
                "a": 1.0e13,
                "a_units": "cm3_mol_s",
                "n": 0.0,
                "reported_ea": 10.0,
                "reported_ea_units": "kj_mol",
                "tmin_k": 300.0,
                "tmax_k": 2000.0,
                # a fit for a different reaction than the bundle's own
                "reactant_keys": ["h2", "oh"],
                "product_keys": ["h2o", "h"],
            }
        ],
    }


def test_bundle_family_is_not_applied_to_a_kinetics_fit_of_another_reaction(client, db_session):
    other = {
        "reactants": [
            {"species_entry": {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}},
            {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
        ],
        "products": [
            {"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}},
            {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
        ],
        "reaction_family": "H_Abstraction",
    }
    standalone = client.post("/api/v1/uploads/reactions", json=other)
    assert standalone.status_code == 201
    resp = client.post("/api/v1/uploads/computed-reaction", json=_bundle("Disproportionation"))
    assert resp.status_code == 201, resp.text[:600]

    from sqlalchemy import select

    from app.db.models.reaction import ReactionEntry, ReactionFamily

    stated = db_session.execute(
        select(ReactionEntry.reaction_id, ReactionFamily.name)
        .outerjoin(ReactionFamily, ReactionFamily.id == ReactionEntry.reaction_family_id)
        .order_by(ReactionEntry.id)
    ).all()
    other_reaction = standalone.json()["reaction_id"]
    # The standalone entry, the bundle's own entry, and the entry of the fit for the other reaction.
    assert [(reaction == other_reaction, family) for reaction, family in stated] == [
        (True, "H_Abstraction"),
        (False, "Disproportionation"),
        (True, None),
    ]

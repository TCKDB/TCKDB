"""No read schema carries a kinetics record without its ``rate_orientation`` block."""

from __future__ import annotations

import json

#: Schemas that name a kinetics record or state a kinetics direction without being one.
NOT_A_KINETICS_RECORD = {
    # Upload payloads.
    "BundleKineticsIn": "upload payload",
    "KineticsUploadRequest": "upload payload",
    # A reference to a record served elsewhere.
    "ConformerUsageKinetics": "reference to a kinetics record",
    "KineticsCitedEnergies": "reference to a kinetics record",
    "KineticsSelectionExcluded": "reference to a kinetics record, with the reason it was excluded",
    # The identity several fits share; each fit carries the block.
    "KineticsDeterminationBlock": "determination identity, not a rate",
}


def _is_kinetics_shaped(properties: dict) -> bool:
    states_direction = "KineticsDirection" in json.dumps(properties.get("direction", {}))
    return states_direction or "kinetics_ref" in properties


def test_every_kinetics_read_schema_carries_rate_orientation(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    shaped = {name for name, body in schemas.items() if _is_kinetics_shaped(body.get("properties", {}))}
    carrying = {name for name in shaped if "rate_orientation" in schemas[name]["properties"]}

    assert {"KineticsRead", "KineticsRecord", "KineticsAnalyticsRecord", "KineticsSelectionCandidate"} <= carrying
    assert shaped - carrying == set(NOT_A_KINETICS_RECORD), sorted(shaped - carrying ^ set(NOT_A_KINETICS_RECORD))
    for name in carrying:
        assert "rate_orientation" in schemas[name]["required"], name


def test_the_block_names_species_by_public_ref_and_never_by_database_id(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert set(schemas["RateOrientation"]["properties"]) == {"consumes", "produces", "basis", "reaction_entry_ref"}
    assert set(schemas["RateOrientationSpecies"]["properties"]) == {"species_entry_ref", "stoichiometry"}
    assert schemas["RateOrientationBasis"]["enum"] == [
        "entry_as_written",
        "entry_reversed",
        "symmetric",
        "net_of_entry",
        "not_recorded",
    ]

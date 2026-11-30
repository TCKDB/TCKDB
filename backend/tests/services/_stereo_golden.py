"""Stereo resolution of every identity-fixture input and every pre-resonance corpus row, for the frozen golden."""

from __future__ import annotations

import json
from pathlib import Path

from app.api.error_contract import CodedValueError
from app.chemistry.species import canonical_species_identity
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import resolve_entry_stereo

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "identity"
GOLDEN = FIXTURES / "stereo_descriptors_golden.json"


def _inputs() -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for path in sorted(FIXTURES.glob("*.json")):
        if path.name in ("pre_resonance_keys.json", GOLDEN.name, "stereo_descriptors_changes.json"):
            continue
        for case in json.loads(path.read_text()):
            labels = case.get("stereo_labels") or [None] * len(case["inputs"])
            for n, (item, label) in enumerate(zip(case["inputs"], labels, strict=True)):
                rows.append((f"{case['id']}#{n}", {**item, "stereo_label": label}))
    for n, (smiles, charge, multiplicity, _species, _key) in enumerate(
        json.loads((FIXTURES / "pre_resonance_keys.json").read_text())
    ):
        rows.append((f"corpus#{n}:{smiles}", {"smiles": smiles, "charge": charge, "multiplicity": multiplicity}))
    return rows


def resolve_row(item: dict) -> dict:
    """Descriptor, resolution and stereo SMILES, or the refusal code."""

    try:
        payload = SpeciesEntryIdentityPayload(
            smiles=item["smiles"],
            charge=item["charge"],
            multiplicity=item["multiplicity"],
            stereo_label=item.get("stereo_label"),
        )
        geometries = []
        if item.get("geometry"):
            geometries = [GeometryPayload(**item["geometry"])]
        resolved = resolve_entry_stereo(payload, geometries, display_smiles=canonical_species_identity(payload)[0])
    except CodedValueError as exc:
        return {"error": exc.code}
    except Exception as exc:
        return {"error": type(exc).__name__}
    return {
        "descriptor": resolved.descriptor,
        "resolution": None if resolved.resolution is None else resolved.resolution.value,
        "stereo_smiles": resolved.stereo_smiles,
    }


def compute() -> dict[str, dict]:
    return {key: resolve_row(item) for key, item in _inputs()}

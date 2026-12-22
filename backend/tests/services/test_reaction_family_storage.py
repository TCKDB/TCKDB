"""The families derived for a reaction entry are kept when it is deposited, and replaced when its inputs change."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import func, select

from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES, METHOD_VERSION
from app.chemistry.reaction_families.reaction import ParticipantInput
from app.chemistry.reaction_families.rmg_groups import manifest
from app.db.models.common import DerivedFamilyRoute, ReactionFamilyDerivationState, ReactionRole
from app.db.models.reaction import ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from app.schemas.reads.scientific_reaction_family import StoredCopyState
from app.services.reaction_family_derivation import _digest, inputs_digests
from app.services.reaction_family_storage import store_family_derivations, stored_copies

ARC_RUNS = Path(__file__).resolve().parents[1] / "fixtures" / "arc_runs"
MAPPED = ARC_RUNS / "reaction_1/tckdb_payloads/computed_reaction/CHO-CH4-CH2O-CH3.payload.json"
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])


def _side(*specs: tuple[str, int]) -> list[dict]:
    return [{"species_entry": {"smiles": s, "charge": 0, "multiplicity": m}} for s, m in specs]


def _deposit(client, reactants, products, **family) -> int:
    response = client.post(
        "/api/v1/uploads/reactions", json={"reactants": _side(*reactants), "products": _side(*products), **family}
    )
    assert response.status_code == 201, response.text[:400]
    return response.json()["id"]


def _header(session, entry_id: int) -> ReactionEntryFamilyDerivation | None:
    return session.get(ReactionEntryFamilyDerivation, entry_id)


def _rows(session, entry_id: int) -> list[tuple[str, str, str, int | None]]:
    return [
        (name, route.value, direction.value, ts)
        for name, route, direction, ts in session.execute(
            select(
                ReactionFamily.name,
                ReactionEntryDerivedFamily.route,
                ReactionEntryDerivedFamily.direction,
                ReactionEntryDerivedFamily.transition_state_entry_id,
            )
            .join(ReactionFamily, ReactionFamily.id == ReactionEntryDerivedFamily.reaction_family_id)
            .where(ReactionEntryDerivedFamily.reaction_entry_id == entry_id)
            .order_by(ReactionFamily.name)
        )
    ]


def test_a_deposit_keeps_the_derived_families_with_the_version_they_were_computed_under(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)

    header = _header(db_session, entry_id)
    assert header is not None
    assert header.status is ReactionFamilyDerivationState.derived and header.reason is None
    assert header.method_version == METHOD_VERSION
    assert header.family_data_commit == manifest()["release_commit"]
    assert header.family_data_release == manifest()["release_tag"]
    assert header.inputs_digest == inputs_digests(db_session, [entry_id])[entry_id]
    assert header.checked_families == list(IMPLEMENTED_FAMILIES) and header.inconclusive_families == []
    assert _rows(db_session, entry_id) == [("H_Abstraction", "product_match", "as_written", None)]
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.current


def test_a_reaction_no_family_fits_is_kept_with_no_matches(client, db_session) -> None:
    entry_id = _deposit(client, [("[CH2]", 3), ("C", 1)], [("CC", 1)])
    header = _header(db_session, entry_id)
    assert header is not None and header.status is ReactionFamilyDerivationState.derived
    assert _rows(db_session, entry_id) == []


def test_unreadable_structures_are_kept_as_a_status_with_their_reason(client, db_session) -> None:
    entry_id = _deposit(client, [("O=O", 3), ("[CH3]", 2)], [("CO[O]", 2)])
    header = _header(db_session, entry_id)
    assert header is not None
    assert (header.status, header.reason) == (
        ReactionFamilyDerivationState.structures_unreadable,
        "multiplicity_disagrees_with_drawn_radicals",
    )
    assert _rows(db_session, entry_id) == []


def test_storing_again_replaces_the_rows_instead_of_adding_to_them(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    before = _rows(db_session, entry_id)
    assert store_family_derivations(db_session, [entry_id]) == 1
    assert store_family_derivations(db_session, [entry_id]) == 1
    assert _rows(db_session, entry_id) == before
    assert db_session.scalar(
        select(func.count()).select_from(ReactionEntryFamilyDerivation).where(
            ReactionEntryFamilyDerivation.reaction_entry_id == entry_id
        )
    ) == 1


def test_what_is_stored_in_a_rolled_back_transaction_is_not_kept(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    db_session.query(ReactionEntryDerivedFamily).filter_by(reaction_entry_id=entry_id).delete()
    db_session.query(ReactionEntryFamilyDerivation).filter_by(reaction_entry_id=entry_id).delete()
    db_session.flush()

    savepoint = db_session.begin_nested()
    store_family_derivations(db_session, [entry_id])
    assert _header(db_session, entry_id) is not None
    savepoint.rollback()

    assert _header(db_session, entry_id) is None and _rows(db_session, entry_id) == []


def test_a_mapped_deposit_keeps_the_match_of_each_route_and_names_the_map_of_the_one_it_found(client, db_session) -> None:
    payload = json.loads(MAPPED.read_text(encoding="utf-8"))
    response = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert response.status_code == 201, response.text[:400]
    entry_id = response.json()["reaction_entry_id"]

    rows = _rows(db_session, entry_id)
    assert {(name, route) for name, route, _, _ in rows} >= {
        ("H_Abstraction", "product_match"),
        ("H_Abstraction", "atom_map"),
    }
    mapped = [ts for _, route, _, ts in rows if route == "atom_map"]
    unmapped = [ts for _, route, _, ts in rows if route == DerivedFamilyRoute.product_match.value]
    assert mapped and all(ts is not None for ts in mapped) and all(ts is None for ts in unmapped)
    assert db_session.scalar(
        select(func.count()).select_from(ReactionEntryFamilyDerivation).where(
            ReactionEntryFamilyDerivation.reaction_entry_id == entry_id
        )
    ) == 1
    assert _header(db_session, entry_id).inputs_digest == inputs_digests(db_session, [entry_id])[entry_id]


def test_an_atom_map_changes_the_digest_of_the_inputs(client, db_session) -> None:
    payload = json.loads(MAPPED.read_text(encoding="utf-8"))
    entries = {s["key"]: s["species_entry"] for s in payload["species"]}
    reactants = [(entries[k]["smiles"], entries[k]["multiplicity"]) for k in payload["reactant_keys"]]
    products = [(entries[k]["smiles"], entries[k]["multiplicity"]) for k in payload["product_keys"]]
    mapped_id = client.post("/api/v1/uploads/computed-reaction", json=payload).json()["reaction_entry_id"]
    plain_id = _deposit(client, reactants, products)

    digests = inputs_digests(db_session, [mapped_id, plain_id])
    assert digests[mapped_id] != digests[plain_id]


def test_a_changed_input_or_version_makes_the_stored_copy_stale_and_a_removed_one_missing(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)

    header = _header(db_session, entry_id)
    header.method_version = "another-version"
    db_session.flush()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.stale

    header.method_version = METHOD_VERSION
    header.family_data_commit = "0" * 40
    db_session.flush()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.stale

    header.family_data_commit = str(manifest()["release_commit"])
    header.inputs_digest = "f" * 64
    db_session.flush()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.stale

    db_session.delete(header)
    db_session.flush()
    db_session.expire_all()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.missing


def test_an_electron_and_a_participant_without_a_structure_digest_differently(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    plain = ParticipantInput("[e-]", -1, 2, False)
    flagged = ParticipantInput("[e-]", -1, 2, False, is_electron=True)
    methane = ParticipantInput("C", 0, 1, True)

    def stored(extra: ParticipantInput) -> str:
        sides = {entry_id: {ReactionRole.reactant: [methane, extra], ReactionRole.product: [methane]}}
        return inputs_digests(db_session, [entry_id], sides)[entry_id]

    assert stored(plain) != stored(flagged)
    assert _digest([plain], [methane], [], False) != _digest([flagged], [methane], [], False)

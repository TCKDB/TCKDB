"""Network surface key.

Adds ``network.surface_key`` (``<Hill formula>.q<charge>`` of the network's states, see
``app.services.network_surface``) with a non-unique index and a format check, and an index on
``network_state_participant.species_entry_id``.

Each network that has states is given its key from the stored species of its state participants. ``upgrade`` stops
before any change, listing network public refs, when the states of a network give different keys or hold different
labelled isotopes, a state holds a pseudo species or no atoms, a well is not one species with coefficient 1, or a
stored SMILES cannot be read. A network with no states keeps a NULL key.

``downgrade`` drops the column, the check and both indexes.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "e5a1c7d3b9f4"
down_revision: Union[str, Sequence[str], None] = "c1f5e9a3d7b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FORMAT = r"surface_key IS NULL OR surface_key ~ '^([A-Z][a-z]?([2-9]|[1-9][0-9]+)?)+\.q(0|-?[1-9][0-9]*)$'"

_STATES = sa.text(
    "SELECT n.id, n.public_ref, st.id, st.kind::text, sp.kind::text, sp.smiles, sp.charge, p.stoichiometry, "
    "se.isotope_key "
    "FROM network n "
    "JOIN network_state st ON st.network_id = n.id "
    "LEFT JOIN network_state_participant p ON p.state_id = st.id "
    "LEFT JOIN species_entry se ON se.id = p.species_entry_id "
    "LEFT JOIN species sp ON sp.id = se.species_id "
    "ORDER BY n.id, st.id, p.species_entry_id"
)

_REASON = (
    "Network surface key ({revision}). Fills surface_key from the stored species of each network's state "
    "participants; no measured, computed or declared scientific value changes."
)


def _plan(bind) -> tuple[dict[int, str], list[str]]:
    """``({network id: key}, problems)``; a problem names a network by public ref and says why it has no key."""
    from app.services.network_surface import SurfaceUndetermined, state_surface

    networks: dict[tuple[int, str], dict[int, tuple[str, list[tuple[str, str, int, int, str | None]]]]] = {}
    for network_id, public_ref, state_id, state_kind, kind, smiles, charge, stoichiometry, isotope_key in bind.execute(
        _STATES
    ):
        _, rows = networks.setdefault((network_id, public_ref), {}).setdefault(state_id, (state_kind, []))
        if kind is not None:
            rows.append((kind, smiles, charge, stoichiometry, isotope_key))

    keys: dict[int, str] = {}
    problems: list[str] = []
    for (network_id, public_ref), states in networks.items():
        if any(kind == "well" and [row[3] for row in rows] != [1] for kind, rows in states.values()):
            problems.append(f"{public_ref}: a well is not one species with coefficient 1")
            continue
        try:
            surfaces = {state_surface(rows) for _, rows in states.values()}
        except SurfaceUndetermined as undetermined:
            why = "holds a pseudo species" if undetermined.reason == "pseudo" else "has no atoms"
            problems.append(f"{public_ref}: a state {why}")
            continue
        except ValueError:
            problems.append(f"{public_ref}: a stored SMILES cannot be read")
            continue
        if len(surfaces) > 1:
            problems.append(f"{public_ref}: states disagree ({', '.join(sorted(s.isotopic_key for s in surfaces))})")
            continue
        keys[network_id] = next(iter(surfaces)).key
    return keys, problems


def upgrade() -> None:
    bind = op.get_bind()
    keys, problems = _plan(bind)
    if problems:
        raise RuntimeError(
            f"{revision} stops: {len(problems)} network(s) have no single surface key; "
            "correct or re-deposit them before upgrading:\n  " + "\n  ".join(problems)
        )

    op.add_column("network", sa.Column("surface_key", sa.Text(), nullable=True))
    if keys:
        # An accepted network refuses UPDATE unless the repair is declared in this transaction.
        bind.execute(
            sa.text(
                "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
                "VALUES ('network', CAST('{surface_key}' AS text[]), :rev, :reason)"
            ),
            {"rev": revision, "reason": _REASON.format(revision=revision)},
        )
        bind.execute(
            sa.text("UPDATE network SET surface_key = :key WHERE id = :id"),
            [{"id": network_id, "key": key} for network_id, key in keys.items()],
        )
    op.create_check_constraint("surface_key_format", "network", _FORMAT)
    op.create_index("ix_network_surface_key", "network", ["surface_key"])
    op.create_index(
        "ix_network_state_participant_species_entry_id", "network_state_participant", ["species_entry_id"]
    )
    print(f"[{revision}] network surface key: {len(keys)} network(s) keyed")


def downgrade() -> None:
    op.drop_index("ix_network_state_participant_species_entry_id", table_name="network_state_participant")
    op.drop_index("ix_network_surface_key", table_name="network")
    op.drop_constraint("surface_key_format", "network", type_="check")
    op.drop_column("network", "surface_key")

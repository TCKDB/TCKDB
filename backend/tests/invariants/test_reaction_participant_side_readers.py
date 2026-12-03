"""Only three places touch ``reaction_participant.side``: resolution, the key migration and the graph display.

The side number of a graph reaction has no meaning. Which side a rate consumes is read from the reaction entry's own
participants, so a module that reads the graph side to answer a question about a rate is wrong. This test lists every
module under ``app/`` that reads or writes it and fails when the list changes.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = BACKEND_ROOT / "app"

#: Module -> why it touches the side of a graph participant.
ALLOWED: dict[str, str] = {
    "app/services/reaction_resolution.py": "resolution: writes the two sides of a new reaction",
    "app/services/reaction_identity_migration.py": "migration: computes the key from the stored sides",
    "app/services/machine_review/agent/context_pack.py": "graph display: lists the two sides of a reaction",
}


_SQL_OVER_PARTICIPANTS = re.compile(r"\b(FROM|JOIN|INTO|UPDATE)\s+reaction_participant\b")
_SIDE_WORD = re.compile(r"\bside\b")


def _reaches_graph_participants(tree: ast.AST) -> bool:
    """The ``ReactionParticipant`` model by name, or ``.participants`` of something called a reaction."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "ReactionParticipant":
            return True
        if isinstance(node, ast.Attribute) and node.attr == "participants":
            owner = node.value
            name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
            if name.endswith("reaction"):
                return True
    return False


def reads_graph_side(source: str) -> bool:
    """Whether a module touches the side of a graph participant.

    True when it reaches graph participants and takes ``.side`` of something or passes ``side=`` to a call, or when it
    holds SQL over ``reaction_participant`` that names ``side``.
    """
    tree = ast.parse(source)
    takes_side = any(isinstance(node, ast.Attribute) and node.attr == "side" for node in ast.walk(tree))
    passes_side = any(
        isinstance(node, ast.Call) and any(keyword.arg == "side" for keyword in node.keywords) for node in ast.walk(tree)
    )
    if (takes_side or passes_side) and _reaches_graph_participants(tree):
        return True
    return any(
        _SQL_OVER_PARTICIPANTS.search(node.value) and _SIDE_WORD.search(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _readers() -> set[str]:
    found = set()
    for path in sorted(APP_ROOT.rglob("*.py")):
        if reads_graph_side(path.read_text()):
            found.add(path.relative_to(BACKEND_ROOT).as_posix())
    return found


def test_the_scan_sees_a_reader_in_each_shape_it_claims_to() -> None:
    assert reads_graph_side("def f(reaction):\n    return [p.side for p in reaction.participants]\n")
    assert reads_graph_side("from m import ReactionParticipant\nx = ReactionParticipant.side\n")
    assert reads_graph_side('Q = "SELECT side FROM reaction_participant"\n')
    assert not reads_graph_side("def f(entry):\n    return [p.role for p in entry.structure_participants]\n")
    assert not reads_graph_side("def f(pair):\n    return pair.side\n")
    assert reads_graph_side("def f(entry):\n    return [p.side for p in entry.reaction.participants]\n")
    assert reads_graph_side("from m import ReactionParticipant\nrow = ReactionParticipant(side=1)\n")
    assert not reads_graph_side("def f(atom_map):\n    return [m.side for m in atom_map.participants]\n")
    assert not reads_graph_side('"""Prose about reaction_participant and one side."""\n')


def test_only_resolution_the_migration_and_the_graph_display_read_the_side() -> None:
    assert _readers() == set(ALLOWED)

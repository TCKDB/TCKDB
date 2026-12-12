"""What ``review.rests_on`` means, said once on the tools whose records carry it.

The tools return the server's badge unchanged; this module only adds one sentence to their descriptions.
"""

from __future__ import annotations

from typing import Any

#: Tools over a route that attaches ``rests_on`` to the review badge of a product record.
RESTS_ON_TOOLS = frozenset(
    {
        "tckdb_get_species_entry_thermo",
        "tckdb_search_thermo",
        "tckdb_get_reaction_entry_kinetics",
        "tckdb_search_kinetics",
        "tckdb_statmech_search",
        "tckdb_statmech_detail",
        "tckdb_transport_search",
        "tckdb_transport_detail",
        "tckdb_network_solve_search",
        "tckdb_network_solve_detail",
    }
)

SENTENCE = (
    " Each product record's review.rests_on counts the sources its approval rests on by review status; "
    "sources_withdrawn is true when a required source is rejected (at any depth of the chain) or deprecated "
    "(direct sources only), and withdrawn_roots names those sources, each with direct true or false. "
    "A curator's stands on a record in the middle of a chain means no record above it is withdrawn by that source "
    "through it, while the source keeps the status it had when the task was resolved. "
    "Curated reads leave withdrawn records out, and a curated detail sends sources_withdrawn with no roots."
)


def extend_catalogue(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The catalogue with the ``rests_on`` sentence added to the description of each tool that returns it."""
    return [
        {**entry, "description": entry["description"] + SENTENCE} if entry["name"] in RESTS_ON_TOOLS else entry
        for entry in entries
    ]

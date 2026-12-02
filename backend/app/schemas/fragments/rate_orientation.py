"""The ``rate_orientation`` block carried by every read of a kinetics record."""

from __future__ import annotations

from pydantic import BaseModel

from app.db.models.common import RateOrientationBasis


class RateOrientationSpecies(BaseModel):
    """One species entry on a side and how many of it."""

    species_entry_ref: str
    stoichiometry: int


class RateOrientation(BaseModel):
    """What a rate consumes and produces, and what that statement rests on.

    ``consumes`` and ``produces`` are ``null`` when the record states no one-way direction (``not_recorded``,
    ``net_of_entry``); otherwise each lists its species entries in the order the entry writes them.
    """

    consumes: list[RateOrientationSpecies] | None = None
    produces: list[RateOrientationSpecies] | None = None
    basis: RateOrientationBasis
    reaction_entry_ref: str

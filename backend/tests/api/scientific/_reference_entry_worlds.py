"""Species worlds for the reference-only entry wall: named species and entries of a chosen kind."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SpeciesNameKind, SpeciesNameSourceKind, SubmissionRecordType
from app.db.models.species_name import SpeciesName
from app.services.species_name_normalisation import normalise_name
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)

#: A different term symbol per entry of one species, as ``build_entry_world`` does for its mixed species.
TERMS = [None, "2A", "3A", "4A", "5A", "6A", "7A", "8A"]


def make_entries(db_session, species, kinds: str, *, profile: str = "exploratory") -> dict[str, object]:
    """One entry per letter of ``kinds``: ``s`` scientific thermo, ``r`` reference-only thermo, ``e`` no product record.

    A curated read lists approved entries only, so under it every entry is approved.
    """
    out: dict[str, object] = {}
    for i, kind in enumerate(kinds):
        entry = make_species_entry(db_session, species, term_symbol=TERMS[i])
        if kind == "s":
            make_thermo_scalar(db_session, species_entry=entry, backed=True)
        elif kind == "r":
            make_thermo_scalar(db_session, species_entry=entry, backed=False)
        if profile == "curated":
            set_review(
                db_session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=RecordReviewStatus.approved
            )
        out.setdefault(kind, entry)
    return out


def add_name(db_session, species, name):
    """Attach a curated common name to ``species``."""
    row = SpeciesName(
        species_id=species.id,
        name=name,
        name_key=normalise_name(name),
        kind=SpeciesNameKind.common,
        source_kind=SpeciesNameSourceKind.curated,
    )
    db_session.add(row)
    db_session.flush()
    return row


def make_named_species(db_session, name, kinds, *, profile="exploratory", tag="NW"):
    species = make_species(db_session, inchi_key=next_inchi_key(tag))
    add_name(db_session, species, name)
    make_entries(db_session, species, kinds, profile=profile)
    return species


__all__ = ["TERMS", "add_name", "make_entries", "make_named_species"]

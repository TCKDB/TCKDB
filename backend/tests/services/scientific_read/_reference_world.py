"""A world with one scientific and one reference-tier record of every product type.

Scientific means calculation-backed with output logs (the factories' default); reference means the record is stored
as deposited with no calculations behind it (``backed=False``). Both sit on the same species entry (or reaction entry,
or network) so a list under one parent has one of each.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.db.models.common import (
    ArrheniusAUnits,
    NetworkChannelKind,
    NetworkKineticsModelKind,
    NetworkSpeciesRole,
    NetworkStateKind,
)
from tests.services.scientific_read._factories import (
    attach_network_kinetics_chebyshev,
    attach_network_species,
    attach_network_state_participant,
    make_chem_reaction,
    make_network,
    make_network_channel,
    make_network_kinetics,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
)
from tests.services.scientific_read._factories import make_kinetics as _make_kinetics

#: The record types a world holds, as the keys' prefixes: ``<kind>_s`` scientific, ``<kind>_r`` reference.
KINDS = ("thm", "kin", "sm", "trn", "nsolve", "nkin")


@dataclass
class ReferenceWorld:
    records: dict[str, object] = field(default_factory=dict)
    extra: dict[str, object] = field(default_factory=dict)

    def ref(self, key: str) -> str:
        return self.records[key].public_ref

    @property
    def reference_refs(self) -> dict[str, str]:
        return {k: v.public_ref for k, v in self.records.items() if k.endswith("_r")}

    @property
    def scientific_refs(self) -> dict[str, str]:
        return {k: v.public_ref for k, v in self.records.items() if k.endswith("_s")}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def build_reference_world(session: Session) -> ReferenceWorld:
    w = ReferenceWorld()
    species = make_species(session, inchi_key=next_inchi_key("RTW"))
    entry = make_species_entry(session, species)
    other = make_species_entry(session, make_species(session, inchi_key=next_inchi_key("RTX")))
    w.extra.update(species=species, species_entry=entry, other_entry=other)
    for suffix, backed in (("s", True), ("r", False)):
        w.records[f"thm_{suffix}"] = make_thermo_scalar(session, species_entry=entry, backed=backed)
        w.records[f"sm_{suffix}"] = make_statmech(session, species_entry=entry, backed=backed)
        w.records[f"trn_{suffix}"] = make_transport(session, species_entry=entry, backed=backed)

    chem = make_chem_reaction(session, reactants=[species], products=[other.species])
    reaction_entry = make_reaction_entry(session, reaction=chem, reactant_entries=[entry], product_entries=[other])
    w.extra["reaction_entry"] = reaction_entry
    for suffix, backed in (("s", True), ("r", False)):
        w.records[f"kin_{suffix}"] = _make_kinetics(session, reaction_entry=reaction_entry, backed=backed)

    network = make_network(session, name=f"net-{next_inchi_key('RTN')}")
    attach_network_species(session, network=network, species_entry=entry, role=NetworkSpeciesRole.well)
    attach_network_species(session, network=network, species_entry=other, role=NetworkSpeciesRole.well)
    state_a = make_network_state(
        session, network=network, kind=NetworkStateKind.well, composition_hash=_hash(f"a-{network.id}"), label="A"
    )
    state_b = make_network_state(
        session, network=network, kind=NetworkStateKind.well, composition_hash=_hash(f"b-{network.id}"), label="B"
    )
    attach_network_state_participant(session, state=state_a, species_entry=entry, stoichiometry=1)
    attach_network_state_participant(session, state=state_b, species_entry=other, stoichiometry=1)
    channel = make_network_channel(
        session, network=network, source_state=state_a, sink_state=state_b, kind=NetworkChannelKind.isomerization
    )
    w.extra.update(network=network, channel=channel)
    for suffix, backed in (("s", True), ("r", False)):
        solve = make_network_solve(session, network=network, backed=backed)
        w.records[f"nsolve_{suffix}"] = solve
        kin = make_network_kinetics(
            session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.chebyshev,
            rate_units=ArrheniusAUnits.per_s,
        )
        attach_network_kinetics_chebyshev(session, kinetics=kin, n_temperature=6, n_pressure=4)
        w.records[f"nkin_{suffix}"] = kin
    session.flush()
    return w


@dataclass
class EntryWorld:
    """Species and reaction entries that differ in what stands behind their product records."""

    species: dict[str, object] = field(default_factory=dict)
    entries: dict[str, object] = field(default_factory=dict)
    reactions: dict[str, object] = field(default_factory=dict)
    chem_reactions: dict[str, object] = field(default_factory=dict)
    records: dict[str, object] = field(default_factory=dict)

    def entry_ref(self, key: str) -> str:
        return self.entries[key].public_ref

    def reaction_ref(self, key: str) -> str:
        return self.reactions[key].public_ref

    def species_ref(self, key: str) -> str:
        return self.species[key].public_ref


def build_entry_world(session: Session, *, extra: int = 0) -> EntryWorld:
    """Entries of every standing.

    Species entries: ``sci`` (a calculation-backed thermo), ``ref`` (only an unbacked thermo), ``empty`` (no product
    record), ``calc`` (an unbacked thermo and a calculation of its own), and ``mix_sci`` / ``mix_ref`` (two entries of
    one species, one of each kind). Reaction entries: ``sci``, ``ref`` (only an unbacked kinetics), ``empty`` and
    ``ts`` (an unbacked kinetics and a transition state). ``extra`` adds that many ``x<i>_sci`` and ``x<i>_ref``
    species and reaction entries, for paging.
    """
    from app.db.models.common import CalculationType
    from tests.services.scientific_read._factories import make_calculation, make_transition_state

    w = EntryWorld()

    def add_species(key: str, **kwargs) -> object:
        species = make_species(session, inchi_key=next_inchi_key("RE"))
        w.species[key] = species
        entry = make_species_entry(session, species, **kwargs)
        w.entries[key] = entry
        return entry

    def add_reaction(key: str, *, backed: bool | None, with_ts: bool = False) -> None:
        reactant = make_species_entry(session, make_species(session, inchi_key=next_inchi_key("RR")))
        product = make_species_entry(session, make_species(session, inchi_key=next_inchi_key("RP")))
        chem = make_chem_reaction(session, reactants=[reactant.species], products=[product.species])
        entry = make_reaction_entry(session, reaction=chem, reactant_entries=[reactant], product_entries=[product])
        w.reactions[key] = entry
        w.chem_reactions[key] = chem
        if backed is not None:
            w.records[f"kin_{key}"] = _make_kinetics(session, reaction_entry=entry, backed=backed)
        if with_ts:
            make_transition_state(session, reaction_entry=entry)

    w.records["thm_sci"] = make_thermo_scalar(session, species_entry=add_species("sci"), backed=True)
    w.records["thm_ref"] = make_thermo_scalar(session, species_entry=add_species("ref"), backed=False)
    add_species("empty")
    calc_entry = add_species("calc")
    w.records["thm_calc"] = make_thermo_scalar(session, species_entry=calc_entry, backed=False)
    make_calculation(session, type=CalculationType.opt, species_entry_id=calc_entry.id)

    mixed = make_species(session, inchi_key=next_inchi_key("RM"))
    w.species["mix"] = mixed
    w.entries["mix_sci"] = make_species_entry(session, mixed)
    w.entries["mix_ref"] = make_species_entry(session, mixed, term_symbol="2A")
    w.records["thm_mix_sci"] = make_thermo_scalar(session, species_entry=w.entries["mix_sci"], backed=True)
    w.records["thm_mix_ref"] = make_thermo_scalar(session, species_entry=w.entries["mix_ref"], backed=False)

    add_reaction("sci", backed=True)
    add_reaction("ref", backed=False)
    add_reaction("empty", backed=None)
    add_reaction("ts", backed=False, with_ts=True)
    for i in range(extra):
        w.records[f"thm_x{i}_sci"] = make_thermo_scalar(session, species_entry=add_species(f"x{i}_sci"), backed=True)
        w.records[f"thm_x{i}_ref"] = make_thermo_scalar(session, species_entry=add_species(f"x{i}_ref"), backed=False)
        add_reaction(f"x{i}_sci", backed=True)
        add_reaction(f"x{i}_ref", backed=False)
    session.flush()
    return w

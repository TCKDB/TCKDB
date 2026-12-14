"""D3 skips a kinetics record that is one term of a summed rate."""
import json

import pytest

from app.db.models.common import KineticsRepresentationRole
from app.services.consistency.kinetics import compare_kinetics
from tests.services.test_advisory_numerical import _reaction

REASON = "additive_component_not_total_rate"


def _rows(result):
    rows = [json.loads(f.message) for f in result.findings]
    return [row for row in rows if "rate_units" in row]


@pytest.mark.parametrize("side", ["forward", "reverse"])
def test_an_additive_component_is_not_compared(side):
    forward, reverse, mapping = _reaction()
    {"forward": forward, "reverse": reverse}[side].representation_role = KineticsRepresentationRole.additive_component
    rows = _rows(compare_kinetics(forward, reverse, mapping, temperature_grid=[500]))
    assert len(rows) == 1
    assert rows[0]["reason"] == REASON
    assert "k_forward" not in rows[0]


@pytest.mark.parametrize("role", [None, KineticsRepresentationRole.complete])
def test_a_complete_or_undeclared_role_is_still_compared(role):
    forward, reverse, mapping = _reaction()
    forward.representation_role = reverse.representation_role = role
    rows = _rows(compare_kinetics(forward, reverse, mapping, temperature_grid=[500]))
    assert len(rows) == 1
    assert rows[0]["reason"] is None
    assert "k_forward" in rows[0]


@pytest.mark.parametrize("component", ["forward", "reverse"])
def test_service_compare_skips_a_deposited_additive_component(db_session, component):
    from app.db.models.common import (
        ArrheniusAUnits,
        KineticsDegeneracyConvention,
        KineticsDirection,
        PhaseKind,
        PressureContext,
    )
    from app.services.consistency.service import compare
    from tests.services.scientific_read._factories import (
        attach_thermo_nasa,
        make_additive_component,
        make_chem_reaction,
        make_kinetics,
        make_reaction_entry,
        make_species,
        make_species_entry,
        make_thermo_scalar,
    )

    species = [make_species(db_session, smiles="[H][H]"), make_species(db_session, smiles="[H]", multiplicity=2)]
    entries = [make_species_entry(db_session, species=s) for s in species]
    reaction = make_chem_reaction(db_session, reactants=[species[0]], products=[species[1], species[1]])
    reaction_entry = make_reaction_entry(db_session, reaction=reaction,
                                        reactant_entries=[entries[0]], product_entries=[entries[1], entries[1]])
    thermos = []
    for entry in entries:
        thermo = make_thermo_scalar(db_session, species_entry=entry)
        thermo.phase, thermo.reference_pressure_bar = PhaseKind.gas, 1.0
        attach_thermo_nasa(db_session, thermo=thermo)
        thermos.append(thermo)
    made = {}
    for direction, units in ((KineticsDirection.forward, ArrheniusAUnits.per_s),
                             (KineticsDirection.reverse, ArrheniusAUnits.m3_mol_s)):
        make = make_additive_component if direction.value == component else make_kinetics
        made[direction.value] = make(db_session, reaction_entry=reaction_entry, direction=direction,
                                     a_units=units, pressure_context=PressureContext.high_p_limit)
        made[direction.value].degeneracy_convention = KineticsDegeneracyConvention.already_applied
    db_session.flush()
    assert made[component].representation_role == KineticsRepresentationRole.additive_component
    result = compare(
        db_session, check="thermo-kinetics", target_ref=made["forward"].public_ref,
        reverse_kinetics_ref=made["reverse"].public_ref,
        thermo_mapping={e.public_ref: t.public_ref for e, t in zip(entries, thermos, strict=True)},
        temperature_grid=[500],
    )
    assert not [f for f in result.findings if "k_forward" in f.message]
    assert [json.loads(f.message)["reason"] for f in result.findings if "rate_units" in f.message] == [REASON]

"""D3 byte-identity across the foundation extraction.

The extraction moved D3's participant counting, composition and element/charge
balance out of ``consistency/kinetics.py`` into the neutral
``consistency/stoichiometry.py`` helper. D3 keeps its own reason tokens by
mapping at its call site. This module pins, for every D3 fixture scenario
the existing suites exercise plus the composition-ordering cases they do
not, two things captured from the code before the extraction:

* the context hash (``AdvisoryResult.digest.context_hash``), which is what a
  stored review's currency is judged against -- a changed hash would restale
  every recorded D3 review; and
* the ordered reason sequence of every finding, which is what a curator
  reads.

The expected values are literals, not recomputed by production code, so
any change to D3's reasons, their order or its hashed inputs goes red here.

The context hash folds in the recipe version (``context_schema_version``) and the D3 rubric
version, so the 42 hashes change when either changes. The fixture thermo declares
``formation_298k``, which is a hashed input. The reason sequences are pinned as literals;
only the hash moves, and only for those stated causes.
"""
import json

import pytest

from app.db.models.kinetics import Kinetics
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.services.consistency.kinetics import compare_kinetics
from tests.services.test_advisory_numerical import AVOGADRO, R, _reaction, _thermo


def _set(record, **values):
    for key, value in values.items():
        setattr(record, key, value)


def _base(**kwargs):
    forward, reverse, mapping = _reaction(**kwargs)
    return forward, reverse, mapping


def _field(field, value):
    forward, reverse, mapping = _reaction()
    setattr(reverse, field, value)
    return forward, reverse, mapping, [500]


def _missing_mapping():
    forward, reverse, mapping = _reaction()
    return forward, reverse, {1: mapping[1]}, [500]


def _unbalanced():
    forward, reverse, mapping = _reaction()
    forward.reaction_entry.structure_participants.pop()
    return forward, reverse, mapping, [500]


def _degeneracy(value):
    forward, reverse, mapping = _reaction()
    _set(forward, degeneracy_convention="not_applied", degeneracy=value)
    return forward, reverse, mapping, [500]


def _charge():
    molecule = _thermo(1, cp_r=2, entropy_constant=0, smiles="[H]", charge=0)
    ion = _thermo(2, cp_r=2, entropy_constant=0, smiles="[H+]", charge=1)
    entry = ReactionEntry(id=1, public_ref="re_charge")
    entry.structure_participants = [
        ReactionEntryStructureParticipant(species_entry_id=1, species_entry=molecule.species_entry,
                                          role="reactant", participant_index=1),
        ReactionEntryStructureParticipant(species_entry_id=2, species_entry=ion.species_entry,
                                          role="product", participant_index=1),
    ]
    common = {
        "reaction_entry_id": 1, "reaction_entry": entry, "model_kind": "modified_arrhenius",
        "a": 1.0, "n": 0.0, "ea_kj_mol": 0.0, "a_units": "per_s", "is_third_body": False,
        "tmin_k": 200, "tmax_k": 3000, "pressure_context": "high_p_limit",
        "degeneracy_convention": "already_applied",
    }
    forward = Kinetics(id=1, public_ref="kin_charge_f", direction="forward", **common)
    reverse = Kinetics(id=2, public_ref="kin_charge_r", direction="reverse", **common)
    return forward, reverse, {1: molecule, 2: ion}, [500]


def _pressure(value):
    forward, reverse, mapping = _reaction()
    mapping[2].reference_pressure_bar = value
    return forward, reverse, mapping, [500]


def _reordered():
    forward, reverse, mapping = _reaction()
    forward.reaction_entry.structure_participants.reverse()
    return forward, reverse, dict(reversed(list(mapping.items()))), [700, 500, 500]


def _uncertainty():
    forward, reverse, mapping = _reaction()
    _set(reverse, a_uncertainty=0.2, a_uncertainty_kind="additive")
    return forward, reverse, mapping, [500, 700]


def _smiles(**by_key):
    forward, reverse, mapping = _reaction()
    for key, smiles in by_key.items():
        mapping[int(key[1:])].species_entry.species.smiles = smiles
    return forward, reverse, mapping, [500]


def _isotope_key(**by_key):
    """Entries stored the way ``resolve_species_entry`` stores an isotopologue.

    Bare species SMILES (labels stripped on upload), labelled ``isotope_key``.
    """
    forward, reverse, mapping = _reaction()
    for key, isotope_key in by_key.items():
        mapping[int(key[1:])].species_entry.isotope_key = isotope_key
    return forward, reverse, mapping, [500]


def _third_order(units, a):
    thermos = [_thermo(1, cp_r=1, entropy_constant=0, smiles="[H]"),
               _thermo(2, cp_r=1, entropy_constant=0, smiles="[O]"),
               _thermo(3, cp_r=3, entropy_constant=0, smiles="O")]
    reaction = ReactionEntry(id=1, public_ref="re_three")
    reaction.structure_participants = [
        ReactionEntryStructureParticipant(species_entry_id=t.species_entry_id, species_entry=t.species_entry,
                                          role=role, participant_index=i)
        for t, role, i in [(thermos[0], "reactant", 1), (thermos[0], "reactant", 2),
                           (thermos[1], "reactant", 3), (thermos[2], "product", 1)]
    ]
    common = {"reaction_entry_id": 1, "reaction_entry": reaction, "model_kind": "modified_arrhenius",
              "ea_kj_mol": 0.0, "is_third_body": False, "tmin_k": 200, "tmax_k": 2000,
              "pressure_context": "high_p_limit", "degeneracy_convention": "already_applied"}
    forward = Kinetics(id=1, public_ref="kin_three_f", direction="forward", a=a, a_units=units, n=0, **common)
    reverse = Kinetics(id=2, public_ref="kin_three_r", direction="reverse",
                       a=(100000 / R)**2, a_units="per_s", n=-2, **common)
    return forward, reverse, {t.species_entry_id: t for t in thermos}, [500, 900]


def _collider():
    forward, reverse, mapping = _reaction()
    entry = forward.reaction_entry
    for role, index in [("reactant", 2), ("product", 3)]:
        entry.structure_participants.append(ReactionEntryStructureParticipant(
            species_entry_id=2, species_entry=mapping[2].species_entry, role=role, participant_index=index))
    _set(forward, a_units="m3_mol_s")
    _set(reverse, a_units="m6_mol2_s")
    return forward, reverse, mapping, [500]


def _no_products():
    forward, reverse, mapping = _reaction()
    for participant in forward.reaction_entry.structure_participants:
        participant.role = "reactant"
    return forward, reverse, mapping, [500]


def _unknown_role():
    forward, reverse, mapping = _reaction()
    forward.reaction_entry.structure_participants[0].role = "spectator"
    return forward, reverse, mapping, [500]


SCENARIOS = {
    **{
        f"baseline_p{pressure}_{units}": (lambda pressure=pressure, units=units: (
            *_base(pressure=pressure, reverse_units=units), [300, 700, 1500]))
        for pressure in (1.0, 1.01325, 2.5)
        for units in ("m3_mol_s", "cm3_mol_s", "cm3_molecule_s")
    },
    "reverse_scaled": lambda: (*_base(reverse_scale=1.5), [700]),
    "field_direction": lambda: _field("direction", "forward"),
    "field_third_body": lambda: _field("is_third_body", True),
    "field_pressure_context": lambda: _field("pressure_context", "apparent_at_pressure"),
    "field_degeneracy_convention": lambda: _field("degeneracy_convention", "unknown"),
    "field_a_units": lambda: _field("a_units", "per_s"),
    "field_tmin": lambda: _field("tmin_k", None),
    "missing_mapping": _missing_mapping,
    "unbalanced_elements": _unbalanced,
    "degeneracy_1": lambda: _degeneracy(1.0),
    "degeneracy_2": lambda: _degeneracy(2.0),
    "degeneracy_6": lambda: _degeneracy(6.0),
    "degeneracy_missing": lambda: _degeneracy(None),
    "unbalanced_charge": _charge,
    "outside_rate_domain": lambda: (*_base(), [100]),
    "incompatible_pressure": lambda: _pressure(2),
    "unrecorded_pressure": lambda: _pressure(None),
    "reordered_sets": _reordered,
    "changed_uncertainty": _uncertainty,
    "isotope_product": lambda: _smiles(k2="[2H]"),
    "isotope_reactant": lambda: _smiles(k1="[2H][2H]"),
    "unparseable_product": lambda: _smiles(k2="C(("),
    "unparseable_reactant": lambda: _smiles(k1="C(("),
    # First-failing species in participant order wins: isotope on the
    # reactant (entry 1) is reported, not the unparseable product.
    "isotope_then_unparseable": lambda: _smiles(k1="[2H][2H]", k2="C(("),
    "unparseable_then_isotope": lambda: _smiles(k1="C((", k2="[2H]"),
    "third_order_m6": lambda: _third_order("m6_mol2_s", 1.0),
    "third_order_cm6": lambda: _third_order("cm6_mol2_s", 1e12),
    "third_order_molecule": lambda: _third_order("cm6_molecule2_s", 1e12 / AVOGADRO**2),
    "inferred_collider": _collider,
    "no_products": _no_products,
    "unknown_role": _unknown_role,
    # Added with the D3 isotope fix (after the extraction): the two scenarios
    # whose reasons deliberately changed. See ISOTOPE_KEY_BEFORE_FIX below.
    "isotope_key_product": lambda: _isotope_key(k2="[2H]"),
    "isotope_key_reactant": lambda: _isotope_key(k1="[2H][2H]"),
}


def fingerprint(result):
    reasons = []
    for f in result.findings:
        payload = json.loads(f.message)
        reasons.append(payload["reason"] if "reason" in payload else "-")
    return result.digest.context_hash, reasons


def _run(name):
    forward, reverse, mapping, grid = SCENARIOS[name]()
    return fingerprint(compare_kinetics(forward, reverse, mapping, temperature_grid=grid))


# Captured before the stoichiometry extraction; the two
# isotope_key_* entries pin the D3 isotope result.
EXPECTED = {
    "baseline_p1.01325_cm3_mol_s": (
        "9f0238472469501c8ab6f435553624c61d778f6ff282e2abe17cb6ec56069078",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.01325_cm3_molecule_s": (
        "e6dabdc53e49f7df71dd5caeaa33793db518b4b6fffa1b66bd299932b5e7a545",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.01325_m3_mol_s": (
        "59f2a2782cf2555f3b0ed9a0588c309e0045bf4acdad93e493358b5f40a3f0d5",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_cm3_mol_s": (
        "4b00071f23ad1a45a7c75f60bd4312800732864b06f40402376b1d443681c62b",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_cm3_molecule_s": (
        "9b4dc7010606a6f88b0f219359f5724ee5b699330ee49b806f8dc2fe8a4534e7",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_m3_mol_s": (
        "246768ff11c8fbfe925c288fef68cda83b7667ab570a56bdd0d21ab5618a79a2",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_cm3_mol_s": (
        "9e1b4d837110a4ecd7b972a184e9cad84fea879574646a5e7ab5b4e214b6481e",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_cm3_molecule_s": (
        "fa597b34a22627d86915ae006d842911f404351a42e73388af67b9c024cf0007",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_m3_mol_s": (
        "e67b66d1b2fa142c180501762e318ed8ce682db167bdbf700ced782bbd878d83",
        ["-", "-", "-", "-", None, None, None],
    ),
    "changed_uncertainty": (
        "47c3576c69659dc73edd1664fe31e453f045a405206c78c4a8668bff9be68969",
        ["-", "-", "-", "-", None, None],
    ),
    "degeneracy_1": (
        "b3127c6e0292138feab1dd8dbb069057be1d6931ae83d55f6fbcba25b0855792",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_2": (
        "fd9382d450538ab80bcd17ce099cd5cdf8caf8f49e1b2f31e9c82da61313f38d",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_6": (
        "941915ac7d2b99e3232ff3d7a906560f3917b40eb7c29836c4932afaaea84046",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_missing": (
        "ec91481b94b367a3193124a100802017bd21ccfce26dc0129cef8914c02616af",
        ["-", "-", "-", "-", "missing_or_invalid_degeneracy"],
    ),
    "field_a_units": (
        "da939d7f0ae6f00f390ea5e21d2f5339615ef219f5e02f1dc2c2c291a9a337b0",
        ["-", "-", "-", "-", "incompatible_or_missing_rate_units"],
    ),
    "field_degeneracy_convention": (
        "7211010684ff3826d43cd88bffddb6b706b518fc6336faa99438ba874527b715",
        ["-", "-", "-", "-", "ambiguous_degeneracy_convention"],
    ),
    "field_direction": (
        "d9c22001df1cd8706bf9e0b053593d39530ac12a2a5cc829f1f3cfca888ee120",
        ["-", "-", "-", "-", "not_opposite_directions"],
    ),
    "field_pressure_context": (
        "18c8106e6f54143f2963bc616576340ff590bca4e4601adcbdb5bfdf114aba36",
        ["-", "-", "-", "-", "non_elementary_or_ambiguous_effective_rate"],
    ),
    "field_third_body": (
        "04d52e29189762165f573d636a0022516a89f13a137c4f0bb2ad47177059a7b7",
        ["-", "-", "-", "-", "non_elementary_or_ambiguous_effective_rate"],
    ),
    "field_tmin": (
        "d6ed25c1c733eafa0423af3f19e87f5fd6acba36f5aaba7c196a4efef04f8ca6",
        ["-", "-", "-", "-", "missing_or_invalid_rate_domain"],
    ),
    "incompatible_pressure": (
        "078943da6ab11cd8f0728005cb9b31f0a4c811799433ba3921866062e3e283f1",
        ["-", "-", "-", "-", "incompatible_reference_pressures"],
    ),
    "inferred_collider": (
        "7c6c33fa795e2218e2d7be8bbde107e9ccce0026c6c3f2644617d6e4d0636e75",
        ["-", "-", "-", "-", "inferred_third_body_unsupported"],
    ),
    "isotope_product": (
        "a6d07820635c75648b80a5480e63f01e92bc59fcd8b50c65fa60a3b8aebf1866",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_reactant": (
        "5413df8695d44489fc63e511d1aadb7add0cf3b5ab89df473f99e1aeca3abe34",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_then_unparseable": (
        "16094d5f27e8116aa27ddec7e96d7950d3464a6650c5aa4abf62c3057fef2c7b",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "missing_mapping": (
        "6b41fdcab36a6b33463a7870c574e91c6b77cb1ee380cbbc1ad82bd9f4032896",
        ["-", "-", "-", "incomplete_or_incompatible_thermo_mapping"],
    ),
    "no_products": (
        "ac18f6e2ab433749f3837e57647f083e961dab7dade7ba8dd19ca6164e4ff1dc",
        ["-", "-", "-", "-", "missing_or_unsupported_participants"],
    ),
    "outside_rate_domain": (
        "4da98fd372f2ba8f0152874536e9771dd036bf8d4227aa610ed755a1066a7e16",
        ["-", "-", "-", "-", "temperature_outside_rate_domain"],
    ),
    "reordered_sets": (
        "2533f67f754392927af656a7d1da5ebe2b7b1e72c80c908fb9249f50361b3e8f",
        ["-", "-", "-", "-", None, None],
    ),
    "reverse_scaled": (
        "8d0635127b3c8fcdf3f633c2bf7e2a2efbc47a1e17e8f5c4bb300352639a58fc",
        ["-", "-", "-", "-", None],
    ),
    "third_order_cm6": (
        "18239dfa3a45e1b8347da597a2e026e1971db6e769be27e3f56ffc7e9550da6b",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "third_order_m6": (
        "10f9245a1040cd7cf8c4359b558c86b7fe94b669a57b76cdeeb8029a4c6bca9c",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "third_order_molecule": (
        "8e58d224d15f1678e289bbdae729b80bc396e61f7ab273e197a81b43f8d8e210",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "unbalanced_charge": (
        "4962874c74f885cf1665ecce1e1cd1b5a23672b0f973030b5039b3c21d54bd46",
        ["-", "-", "-", "-", "unbalanced_stoichiometry"],
    ),
    "unbalanced_elements": (
        "3939dbc274e1814d3bff57252b086d34474be69a66d1b3e6156ee0f9ccd68574",
        ["-", "-", "-", "-", "unbalanced_stoichiometry"],
    ),
    "unknown_role": (
        "1c980171deb9e09ca51925fdea17049c7f730a948e553243cffb2371b67e6ac9",
        ["-", "-", "-", "-", "missing_or_unsupported_participants"],
    ),
    "unparseable_product": (
        "04d38f9b997156987811209ca56d134c18da88a063da11cf515df0292de91e1e",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unparseable_reactant": (
        "3b58f517c1f7083e282debb5a9d13a0471706339d3dbc23d18d88d8c1f3f2505",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unparseable_then_isotope": (
        "a80c9f890b93b79e802af75a913b1539497b557c480db906eaf8957f76b42621",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unrecorded_pressure": (
        "cbea5b2d616eaf5679b051c252439112c0e6397a6ca5d83f0070e328267dbc77",
        ["-", "-", "-", "-", "missing_or_invalid_reference_pressure"],
    ),
    "isotope_key_product": (
        "cb993a366206a838c15a28630b8b781e9ca1ec76b42410385929090d3107080f",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_key_reactant": (
        "10854858418d9fec954ba66e9420bea5c331d7cbe7ef3931780b027afda2753c",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
}

#: The deliberate D3 behaviour change (isotope content read from the
#: species entry). Before it, these two scenarios were evaluated as if the
#: participants were the natural-abundance species. The context hash is the
#: same before and after (``isotope_key`` was already a hashed input); only
#: the reasons changed. The other 40 pins are unchanged by the fix.
ISOTOPE_KEY_BEFORE_FIX = {
    "isotope_key_product": (
        "cb993a366206a838c15a28630b8b781e9ca1ec76b42410385929090d3107080f",
        ["-", "-", "-", "-", None],
    ),
    "isotope_key_reactant": (
        "10854858418d9fec954ba66e9420bea5c331d7cbe7ef3931780b027afda2753c",
        ["-", "-", "-", "-", None],
    ),
}


def test_every_scenario_is_pinned():
    assert len(SCENARIOS) == 42
    assert set(EXPECTED) == set(SCENARIOS)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_d3_hash_and_reasons_are_byte_identical_to_pre_extraction(name):
    context_hash, reasons = _run(name)
    expected_hash, expected_reasons = EXPECTED[name]
    assert context_hash == expected_hash
    assert reasons == expected_reasons


def test_the_isotope_fix_changed_only_the_reasons_of_its_two_scenarios():
    assert len(ISOTOPE_KEY_BEFORE_FIX) == 2
    for name, (before_hash, before_reasons) in ISOTOPE_KEY_BEFORE_FIX.items():
        after_hash, after_reasons = EXPECTED[name]
        assert before_hash == after_hash
        assert [r for r in before_reasons if r != "-"] == [None]
        assert [r for r in after_reasons if r != "-"] == ["isotope_specific_equilibrium_unsupported"]

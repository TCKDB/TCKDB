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

The context hash folds in the recipe version (``context_schema_version``), so the 42
hashes change when that version changes. The reason sequences are pinned as literals;
only the hash moves, and only for that one stated cause.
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
        "fcfbd3b2c6eed6da618d86687cb1fddc10ac7f26b79bc1f34dfc9b962b18c299",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.01325_cm3_molecule_s": (
        "20c12f624903ad66772c885af1326a76bc2fb6d10f00c7c86629cdc2c2806e60",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.01325_m3_mol_s": (
        "81e7956a9a98ed44a6c63f29f3c3b8dbef9a01e5f598e27c4457df50ac5aeac5",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_cm3_mol_s": (
        "e74bc50bdc351da9ce77c5b725ffc40736a180393be3d186867561835f8a091d",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_cm3_molecule_s": (
        "f8484e7833601b49798a4fd8c16bdef08e9390400d7856798140dec78bd78d2f",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p1.0_m3_mol_s": (
        "b4687cb88691aba130fc67b5982f7893ad0fde1f6fbf7d1cb00740d249539b68",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_cm3_mol_s": (
        "6f60e3d3b5de92b643dc8c0cb8254ef73bf27a6c6ba3274e1de8ed2e5d7592e8",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_cm3_molecule_s": (
        "90e74ff82a8d4b63cd50e5284af250932c9e0e3a98dbf285f4164cd017d54f36",
        ["-", "-", "-", "-", None, None, None],
    ),
    "baseline_p2.5_m3_mol_s": (
        "7c666806f7fc6a568b9b3fbe62bb2a52d1b29ec5186ea772b3958bcc07b8ff69",
        ["-", "-", "-", "-", None, None, None],
    ),
    "changed_uncertainty": (
        "8968ea989ac9c0cd4554c7545bd89e7a514b48bc3137dca5a96e86b20530c51e",
        ["-", "-", "-", "-", None, None],
    ),
    "degeneracy_1": (
        "ab4dfc9a0b9574d40bd0486da704da9d12d7d3d6ba970f07115f3e9eb7ef9cb9",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_2": (
        "d0526693295b9f89a3d465b9e0462b380c72f6a0b34fe929581d2b900c3dc36e",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_6": (
        "1aa5bb5f53e591e162be2146f66f24c455368b05164473f67b5bfe05433a4fb6",
        ["-", "-", "-", "-", None],
    ),
    "degeneracy_missing": (
        "f1c28f4bfd732327e5efcdae9841517a7929e697eb1f919ffda1190499ab2977",
        ["-", "-", "-", "-", "missing_or_invalid_degeneracy"],
    ),
    "field_a_units": (
        "cc70bd748314836758fae652ca7964f5a744a3e3b7abf8b0dd9b4936213d1ec6",
        ["-", "-", "-", "-", "incompatible_or_missing_rate_units"],
    ),
    "field_degeneracy_convention": (
        "ac35584f57349a0e3accca5cbbd08932cb4c25f25d21e96428fdb16c003b3811",
        ["-", "-", "-", "-", "ambiguous_degeneracy_convention"],
    ),
    "field_direction": (
        "80ab83e293f69017635c8d0673cad0ede1cc2f8e90e2e15388ebc5b50ecb2c4d",
        ["-", "-", "-", "-", "not_opposite_directions"],
    ),
    "field_pressure_context": (
        "91e5fbe7f97f2476d8786414a62cf438eb626de77e8b37ead5ba3eb2b3ce0740",
        ["-", "-", "-", "-", "non_elementary_or_ambiguous_effective_rate"],
    ),
    "field_third_body": (
        "4c9c1b9313ac6e84b26a5af7be45082c91ab8c4e3e1773ece2c0bf273f3d8ce9",
        ["-", "-", "-", "-", "non_elementary_or_ambiguous_effective_rate"],
    ),
    "field_tmin": (
        "46cd42e2ad50c7df26c43c83a4da83e65efca287b97d9d6c1ca383bcac759d31",
        ["-", "-", "-", "-", "missing_or_invalid_rate_domain"],
    ),
    "incompatible_pressure": (
        "2d0d497a5ef40b65b51d04fb29fd89ac89789f026de61796d6e683d94c5272ce",
        ["-", "-", "-", "-", "incompatible_reference_pressures"],
    ),
    "inferred_collider": (
        "571cf599eb313e8805f1e30d91c6ceb1ff3795cbb2dc0a10ff724b9e967837ab",
        ["-", "-", "-", "-", "inferred_third_body_unsupported"],
    ),
    "isotope_product": (
        "008b75d3042c9647d33a475e1aae194bada13d3e412d3780067a60a88fee9fd2",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_reactant": (
        "25d2045db148d191228620150f056a38d162ef3992dd4c020b9f532d5de45ba6",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_then_unparseable": (
        "45ed6919b3a80a37be44ed3a8732e59ffa7a9190008c0275fa8d9f3e1d5edae0",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "missing_mapping": (
        "657d6244d878323e58d4ef484b5af262ad96182bb38f13511cba31dca8cecfc9",
        ["-", "-", "-", "incomplete_or_incompatible_thermo_mapping"],
    ),
    "no_products": (
        "eca904977315fd1a89cb792e3a36ebd5843616d5b0b03e09e1f65a97dca9772f",
        ["-", "-", "-", "-", "missing_or_unsupported_participants"],
    ),
    "outside_rate_domain": (
        "97a161bff1b93e9decb37e5fe9900fee306f6cb7e68b2e71906d7548a80c4e28",
        ["-", "-", "-", "-", "temperature_outside_rate_domain"],
    ),
    "reordered_sets": (
        "665b89f782752d56c65165f8740a28e6d1e5e67f68d398ad6385861d719c3673",
        ["-", "-", "-", "-", None, None],
    ),
    "reverse_scaled": (
        "436af410435821a3b4fc4d1118305f8c4d8ac807a651120c5c6830abc7546b4c",
        ["-", "-", "-", "-", None],
    ),
    "third_order_cm6": (
        "8db2557385b276585c2c8bc56bc02d28355a14cc427e6633ca9bd220beb1f56e",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "third_order_m6": (
        "7b9fd9664fe27d80453acaecdb5981beb5f5659c82a9fb27b761fef00abf367e",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "third_order_molecule": (
        "03bd8b2c296e2e936d57d6726da0eb33285408c884315cbb4a2795f99bf31c6c",
        ["-", "-", "-", "-", "-", None, None],
    ),
    "unbalanced_charge": (
        "30a902f8e7eeb8a9b4ced2b73c0f3d1dd82a8861a3d0a5664901243d68f5fa52",
        ["-", "-", "-", "-", "unbalanced_stoichiometry"],
    ),
    "unbalanced_elements": (
        "84933ad6ce1069e607b3334b1035e2f6c4518f48c527f2174bca3f948c8c1dd1",
        ["-", "-", "-", "-", "unbalanced_stoichiometry"],
    ),
    "unknown_role": (
        "bf4c58b95a81a4da3246dbd4b91e876416beef394a2e290458f328a8bf7a8d1b",
        ["-", "-", "-", "-", "missing_or_unsupported_participants"],
    ),
    "unparseable_product": (
        "d8aea01d20918b0c572b948772e6fd5bd9a139c2418c953ceef434c6a321a56a",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unparseable_reactant": (
        "533188efc18aa719d5b91590545eb6b23f358b3322170731d588f11564486666",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unparseable_then_isotope": (
        "828ed80bc3fb924327b66a8e9592250e8ed2df048a22e1e1554a9482abee13f3",
        ["-", "-", "-", "-", "unusable_species_composition"],
    ),
    "unrecorded_pressure": (
        "280577c3fae8e53dfa86438b8c63381425b2da03d26eefb81a746414542a9edf",
        ["-", "-", "-", "-", "missing_or_invalid_reference_pressure"],
    ),
    "isotope_key_product": (
        "d521fea7b8b2966cf457e9c3db4a086845097c7008c7a330db6888c042a299e7",
        ["-", "-", "-", "-", "isotope_specific_equilibrium_unsupported"],
    ),
    "isotope_key_reactant": (
        "f403e69592b5bf438421d54742b20e6eb8f67b77f345006e54481cd1f4ed814b",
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
        "d521fea7b8b2966cf457e9c3db4a086845097c7008c7a330db6888c042a299e7",
        ["-", "-", "-", "-", None],
    ),
    "isotope_key_reactant": (
        "f403e69592b5bf438421d54742b20e6eb8f67b77f345006e54481cd1f4ed814b",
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

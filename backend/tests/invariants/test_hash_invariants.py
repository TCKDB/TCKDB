"""Identity-hash determinism invariants.

Identity hashes (``geom_hash``, ``lot_hash``, ``stoichiometry_hash``)
underpin deduplication across the whole backend. A silent change to a
canonicalization step can either:

- over-normalize (two scientifically distinct records collapse into one), or
- under-normalize (equivalent records diverge into spurious duplicates).

Both failure modes are invisible to CRUD and schema tests, so they must
be pinned explicitly here.
"""

from __future__ import annotations

import hashlib

from app.chemistry.geometry import parse_xyz
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.refs import LevelOfTheoryRef
from app.services.calculation_resolution import _level_of_theory_hash
from app.services.geometry_resolution import geometry_create_from_payload
from app.services.reaction_resolution import reaction_stoichiometry_hash

# ---------------------------------------------------------------------------
# geom_hash
# ---------------------------------------------------------------------------


_WATER_XYZ = """3

O 0.0000 0.0000 0.0000
H 0.7572 0.5860 0.0000
H -0.7572 0.5860 0.0000
"""

_WATER_XYZ_WHITESPACE_VARIANT = """3

O    0.0      0.0      0.0
H    0.7572   0.5860   0.0
H   -0.7572   0.5860   0.0
"""

_WATER_XYZ_TRAILING_NEWLINES = _WATER_XYZ + "\n\n"


def _geom_hash(xyz_text: str) -> str:
    return geometry_create_from_payload(GeometryPayload(xyz_text=xyz_text)).geom_hash


def test_geom_hash_is_deterministic_for_identical_input() -> None:
    """Repeatedly hashing the same canonical XYZ must give the same hash.

    If this ever fails, canonicalization has acquired nondeterminism
    (e.g. iteration-order dependence) and deduplication becomes unsafe.
    """
    hashes = {_geom_hash(_WATER_XYZ) for _ in range(5)}
    assert len(hashes) == 1


def test_geom_hash_ignores_insignificant_whitespace() -> None:
    """Whitespace-only differences between semantically identical XYZ
    blocks must produce the same ``geom_hash`` because the canonicalizer
    reformats each coordinate to a fixed precision.

    Regression here means two uploads of the same geometry — e.g. from
    different ESS output formats — would be stored as distinct rows.
    """
    h1 = _geom_hash(_WATER_XYZ)
    h2 = _geom_hash(_WATER_XYZ_WHITESPACE_VARIANT)
    h3 = _geom_hash(_WATER_XYZ_TRAILING_NEWLINES)
    assert h1 == h2 == h3


def test_geom_hash_changes_when_an_atom_moves() -> None:
    """A genuinely different geometry must hash differently.

    Protects against over-normalization that would silently merge
    distinct geometries into a single ``Geometry`` row.
    """
    perturbed = _WATER_XYZ.replace("0.7572", "0.7600")
    assert _geom_hash(_WATER_XYZ) != _geom_hash(perturbed)


def test_geom_hash_changes_when_an_element_changes() -> None:
    """Swapping one atom's element for a different element must change
    the hash. This is a different channel of scientific meaning than
    coordinates and must be independently sensitive."""
    altered = _WATER_XYZ.replace("O 0.0000", "S 0.0000", 1)
    assert _geom_hash(_WATER_XYZ) != _geom_hash(altered)


# ---------------------------------------------------------------------------
# geom_hash vs. the canonical element column
# ---------------------------------------------------------------------------

#: Chloromethane the way an ESS that shouts halogens writes it.
_CH3CL_SHOUTED = (
    "5\nchloromethane, elements as an ESS wrote them\n"
    "c  0.000  0.000  0.000\n"
    "CL 1.781  0.000  0.000\n"
    "h -0.372  1.028  0.000\n"
    "h -0.372 -0.514  0.890\n"
    "h -0.372 -0.514 -0.890\n"
)


def _hash_of_canonical_text(atoms: list[tuple[str, float, float, float]]) -> str:
    """Rebuild the hashed text from first principles, without ``parse_xyz``.

    Deliberately duplicates the format string rather than importing it: a test
    that reads the hash input out of the code under test cannot notice the code
    changing it.
    """
    lines = [str(len(atoms)), ""]
    for element, x, y, z in atoms:
        lines.append(f"{element} {x:.12f} {y:.12f} {z:.12f}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def test_geom_hash_is_untouched_by_element_symbol_canonicalisation() -> None:
    """``geom_hash`` is what it was before ingestion canonicalised anything.

    ``parse_xyz`` stores ``Cl`` in ``geometry_atom.element`` for a file
    that wrote ``CL``, but the hashed text still carries ``CL``. It has to:
    ``geom_hash`` is the dedupe key *and* ``app.services.public_refs`` mints
    ``geometry:geom_hash=<hash>`` as a citable identifier, so moving it would
    dangle every published reference to a geometry whose XYZ shouted an
    element and stop a re-upload of the same file deduping onto its own row.

    The expected value is rebuilt here from the deposited symbols rather than
    read back from the parser, so this fails if the canonicalisation ever
    leaks into the hash input.
    """
    expected = _hash_of_canonical_text(
        [
            ("c", 0.0, 0.0, 0.0),
            ("CL", 1.781, 0.0, 0.0),
            ("h", -0.372, 1.028, 0.0),
            ("h", -0.372, -0.514, 0.890),
            ("h", -0.372, -0.514, -0.890),
        ]
    )
    assert _geom_hash(_CH3CL_SHOUTED) == expected


def test_the_deposited_spelling_survives_in_the_hashed_text() -> None:
    """``xyz_text`` is the evidence, and it reads back as deposited.

    This is the other half of the divergence: ``geometry_atom.element`` is
    canonical because it is compared, ``geometry.xyz_text`` is verbatim
    because it is cited.
    """
    created = geometry_create_from_payload(GeometryPayload(xyz_text=_CH3CL_SHOUTED))

    assert [line.split()[0] for line in created.xyz_text.splitlines()[2:]] == [
        "c",
        "CL",
        "h",
        "h",
        "h",
    ]
    assert [atom.element for atom in created.atoms] == ["C", "Cl", "H", "H", "H"]


def test_two_spellings_of_one_geometry_still_hash_apart() -> None:
    """Known, deliberate under-normalization, pinned so it cannot drift silently.

    The same molecule at the same coordinates, deposited by a program that
    shouts and one that does not, produces two ``geometry`` rows. Closing that
    would mean canonicalising the hashed text, which is exactly what re-keys
    published geometries -- so the duplicate is the cheaper of the two costs,
    and it is a duplicate rather than a contradiction: both rows carry the same
    canonical ``geometry_atom`` elements, so every comparison downstream reads
    them as the same chemistry.
    """
    whispered = _CH3CL_SHOUTED.replace("CL 1.781", "Cl 1.781")
    assert _geom_hash(_CH3CL_SHOUTED) != _geom_hash(whispered)

    shouted_atoms = geometry_create_from_payload(
        GeometryPayload(xyz_text=_CH3CL_SHOUTED)
    ).atoms
    whispered_atoms = geometry_create_from_payload(
        GeometryPayload(xyz_text=whispered)
    ).atoms
    assert [atom.element for atom in shouted_atoms] == [
        atom.element for atom in whispered_atoms
    ]


def test_a_d_or_t_spelling_is_stored_as_hydrogen_with_its_mass_number() -> None:
    """A ``D``/``T`` element token is an isotope declaration.

    This test pins that ``D`` and ``T`` stayed in
    ``geometry_atom.element`` and carried no isotope. They are now stored as the
    element ``H`` plus ``isotope_mass_number`` 2 or 3 (the element column must
    stay an element, because ``ck_reaction_atom_map_pair_element_matches``
    compares it), while ``xyz_text`` keeps what the depositor wrote.
    """
    heavy_water = "3\nheavy water\nO 0.0 0.0 0.117\nd 0.0 0.757 -0.469\nT 0.0 -0.757 -0.469"
    created = geometry_create_from_payload(GeometryPayload(xyz_text=heavy_water))
    assert [atom.element for atom in created.atoms] == ["O", "H", "H"]
    assert [atom.isotope_mass_number for atom in created.atoms] == [None, 2, 3]
    # The deposited spelling is evidence and is not rewritten.
    assert [line.split()[0] for line in created.xyz_text.splitlines()[2:]] == ["O", "d", "T"]


_D2O_XYZ = "3\nheavy water\nO 0.0 0.0 0.117\nD 0.0 0.757 -0.469\nD 0.0 -0.757 -0.469"
_H2O_XYZ = "3\nwater\nO 0.0 0.0 0.117\nH 0.0 0.757 -0.469\nH 0.0 -0.757 -0.469"

#: What ``_D2O_XYZ`` hashed to before D/T carried an isotope: the canonical text
#: with no suffix. A row stored under this hash exists wherever a D file was
#: deposited, and no row is rewritten, so the value must stay reachable.
_LEGACY_D2O_GEOM_HASH = "2ff993cea4e93f87e471d21e8e057ec44089c245ae734ec0edf8700192e75ac6"
#: What the same file hashes to now: canonical text plus ``ISOTOPES 2:2,3:2``.
_D2O_GEOM_HASH = "27886b72fde42b040b06e283676686b691ca9edd05ee36ff5f7219f1c156d07b"
#: Plain water has no isotope and no suffix; this value must never move.
_H2O_GEOM_HASH = "0719e27a8afe7cb5d32ee9bca3c43d4f256021ee3c111b8cd82d2ffad09f54e9"


def test_the_implied_isotope_is_in_the_hash_and_the_pins_hold() -> None:
    """Literal pins for the geometry hash of an unlabelled D file and of water.

    The implied isotope goes into ``hash_text`` exactly as an explicit
    ``geometry.isotopes`` entry would, so a new D file gets its own, correctly
    indexed row and never dedupes onto a legacy ``D``/NULL row. No stored hash
    changes: the plain-hydrogen pin proves unlabelled geometries still hash as
    they always did, and the legacy pin is what a pre-decision D file stored.
    """
    parsed = parse_xyz(GeometryPayload(xyz_text=_D2O_XYZ))
    assert parsed.hash_text.endswith("\nISOTOPES 2:2,3:2")
    assert _geom_hash(_D2O_XYZ) == _D2O_GEOM_HASH
    assert _geom_hash(_H2O_XYZ) == _H2O_GEOM_HASH
    # The legacy value is the hash of the text alone, i.e. what a D file got
    # before the suffix applied to it. A new deposit must not collide with it.
    assert hashlib.sha256(parsed.canonical_xyz_text.encode("utf-8")).hexdigest() == _LEGACY_D2O_GEOM_HASH
    assert _geom_hash(_D2O_XYZ) != _LEGACY_D2O_GEOM_HASH


def test_a_redundant_explicit_isotope_hashes_like_the_implied_one() -> None:
    """``D`` with ``{i: 2}`` is the same deposit as ``D`` alone."""
    implied = geometry_create_from_payload(GeometryPayload(xyz_text=_D2O_XYZ))
    explicit = geometry_create_from_payload(
        GeometryPayload(xyz_text=_D2O_XYZ, isotopes={2: 2, 3: 2})
    )
    assert explicit.geom_hash == implied.geom_hash == _D2O_GEOM_HASH
    assert [a.isotope_mass_number for a in explicit.atoms] == [a.isotope_mass_number for a in implied.atoms]
    # Partial restatement: one atom stated, one implied. Still one deposit.
    partial = geometry_create_from_payload(GeometryPayload(xyz_text=_D2O_XYZ, isotopes={3: 2}))
    assert partial.geom_hash == _D2O_GEOM_HASH


# ---------------------------------------------------------------------------
# lot_hash
# ---------------------------------------------------------------------------


def _lot(**kwargs) -> LevelOfTheoryRef:
    base: dict = {"method": "B3LYP", "basis": "6-31G(d)"}
    base.update(kwargs)
    return LevelOfTheoryRef(**base)


def test_lot_hash_is_deterministic() -> None:
    """Constructing the same level-of-theory twice must give the same hash."""
    h = {_level_of_theory_hash(_lot()) for _ in range(5)}
    assert len(h) == 1


def test_lot_hash_is_independent_of_field_construction_order() -> None:
    """Pydantic builds the ref from kwargs, so construction ordering must
    not affect the canonical JSON payload used by the hasher."""
    a = _level_of_theory_hash(_lot(basis="cc-pVTZ", method="CCSD(T)"))
    b = _level_of_theory_hash(_lot(method="CCSD(T)", basis="cc-pVTZ"))
    assert a == b


def test_lot_hash_treats_none_and_omitted_fields_as_equivalent() -> None:
    """An explicit ``None`` and an omitted optional field must produce
    the same hash. The backend relies on this for dedupe: refactors that
    accidentally start serializing omitted fields differently would split
    equivalent LoT rows into duplicates."""
    a = _level_of_theory_hash(_lot(dispersion=None))
    b = _level_of_theory_hash(_lot())
    assert a == b


def test_lot_hash_distinguishes_spin_treatment() -> None:
    """Restricted-open vs unrestricted of the same method/basis are
    genuinely different levels of theory and must not collapse."""
    ro = _level_of_theory_hash(_lot(method="CCSD(T)", spin_treatment="restricted_open"))
    u = _level_of_theory_hash(_lot(method="CCSD(T)", spin_treatment="unrestricted"))
    assert ro != u


def test_lot_hash_omitted_spin_equals_unknown() -> None:
    """Omitted spin_treatment folds to 'unknown' in the hash, so a producer
    that leaves it out matches one that says 'unknown' explicitly."""
    a = _level_of_theory_hash(_lot(method="CCSD(T)"))
    b = _level_of_theory_hash(_lot(method="CCSD(T)", spin_treatment="unknown"))
    assert a == b


def test_lot_hash_changes_for_scientifically_different_levels() -> None:
    """A genuinely different LoT (different method or different basis)
    must produce a different hash. Guards against over-normalization that
    would collapse distinct methods into one row."""
    base = _level_of_theory_hash(_lot())
    assert base != _level_of_theory_hash(_lot(method="wB97X-D"))
    assert base != _level_of_theory_hash(_lot(basis="cc-pVDZ"))
    assert base != _level_of_theory_hash(_lot(solvent="water", solvent_model="SMD"))


# ---------------------------------------------------------------------------
# stoichiometry_hash (reaction graph identity)
# ---------------------------------------------------------------------------


def _stoich_hash(**kwargs) -> str:
    base: dict = {
        "side_a": {1: 1, 2: 1},
        "side_b": {3: 1},
    }
    base.update(kwargs)
    return reaction_stoichiometry_hash(**base)


def test_stoichiometry_hash_is_deterministic() -> None:
    hashes = {_stoich_hash() for _ in range(5)}
    assert len(hashes) == 1


def test_stoichiometry_hash_is_the_digest_of_the_sorted_sides() -> None:
    # sha256 of {"sides":[[[1,1],[2,1]],[[3,1]]],"v":2}
    assert _stoich_hash() == "0f3a0297183a3d37794e893f2f53fe3d59a3478c32259dbf0a15a813326f3c7d"


def test_stoichiometry_hash_is_insensitive_to_participant_ordering() -> None:
    """Insertion order into the ``{species_id: count}`` maps does not affect the hash."""
    a = _stoich_hash(side_a={1: 1, 2: 1}, side_b={3: 1})
    b = _stoich_hash(side_a={2: 1, 1: 1}, side_b={3: 1})
    assert a == b


def test_stoichiometry_hash_is_the_same_with_the_sides_swapped() -> None:
    """A -> B and B -> A are one reaction."""
    assert _stoich_hash(side_a={3: 1}, side_b={1: 1, 2: 1}) == _stoich_hash()


def test_stoichiometry_hash_changes_when_participants_change() -> None:
    """A different species, a different count, or a species moved across is a different reaction."""
    base = _stoich_hash()
    assert base != _stoich_hash(side_a={1: 2, 2: 1})  # count changed
    assert base != _stoich_hash(side_a={1: 1, 4: 1})  # species changed
    assert base != _stoich_hash(side_a={1: 1}, side_b={2: 1, 3: 1})  # species moved to the other side
    assert _stoich_hash(side_a={1: 2}, side_b={2: 1}) != _stoich_hash(side_a={1: 1}, side_b={2: 2})


def _random_side(rng) -> dict[int, int]:
    return {rng.randrange(1, 12): rng.randrange(1, 4) for _ in range(rng.randrange(1, 4))}


def test_stoichiometry_hash_is_symmetric_over_random_sides() -> None:
    """Covers a species on both sides, two equal sides and coefficients above one."""
    import random

    rng = random.Random(20261)
    cases = [(_random_side(rng), _random_side(rng)) for _ in range(300)]
    cases += [({1: 1}, {1: 1}), ({1: 2}, {2: 1}), ({1: 2, 3: 1}, {1: 2, 3: 1}), ({1: 1, 2: 1}, {1: 1, 3: 1})]
    assert any(a == b for a, b in cases) and any(set(a) & set(b) and a != b for a, b in cases)
    for side_a, side_b in cases:
        assert reaction_stoichiometry_hash(side_a, side_b) == reaction_stoichiometry_hash(side_b, side_a)
    distinct = {frozenset([frozenset(a.items()), frozenset(b.items())]) for a, b in cases}
    assert len({reaction_stoichiometry_hash(a, b) for a, b in cases}) == len(distinct)


def test_stoichiometry_hash_tells_a_coefficient_from_a_side() -> None:
    assert reaction_stoichiometry_hash({1: 2}, {2: 1}) != reaction_stoichiometry_hash({1: 1}, {2: 2})
    assert reaction_stoichiometry_hash({1: 1, 2: 1}, {3: 1}) != reaction_stoichiometry_hash({1: 1}, {2: 1, 3: 1})

"""RDKit query parsing + mode/query-kind rules shared by every structure
filter in the read layer.

Extracted from :mod:`app.services.scientific_read.structure_search` (the
standalone ``/scientific/species/structure-search`` endpoint) so that
:mod:`app.services.scientific_read.species` (the ``/species/browse``
structure filter, added alongside the browse-page structure search UI)
does not fork a second copy of the same RDKit parsing/validation. Both
callers raise the identical ``"invalid_structure_query: ..."`` messages
this module defines, which is what keeps `` app.api.code_catalogue``'s
``invalid_structure_query`` entry honest about where the literal lives —
see that catalogue entry's note.

Nothing here talks to the database: these functions only parse a query
string via RDKit (raising a 422-shaped :class:`ValueError` on a bad
parse) or decide whether a ``(mode, query_kind)`` pair is a legal
combination. The actual cartridge SQL (``@>``, ``tanimoto_sml`` /
``morganbv_fp``) stays where each caller builds its own statement —
structure_search.py's raw parameterized SQL, species.py's SQLAlchemy
``EXISTS`` predicate — because the two shapes are not the same query
(one is a standalone paginated response, the other a composable filter
predicate), only the same underlying match.
"""

from __future__ import annotations

from rdkit import Chem
from rdkit.Chem import inchi as _inchi
from tckdb_schemas.species_smiles import check_species_smiles

from app.api.error_contract import CodedValueError
from app.chemistry.identity_key import identity_key_of_smiles
from app.chemistry.species import (
    W_SPECIES_SMILES_CHARGE_MISMATCH,
    drawn_identity_mol_from_smiles,
    formal_charge,
    strip_isotopes,
)
from app.chemistry.stereo import constitution_mol
from app.schemas.reads.scientific_structure_search import (
    StructureQueryKind,
    StructureSearchMode,
)

# Mode -> which query fields are accepted. Shared by every caller that
# validates a (mode, query_kind) pair -- the standalone endpoint's four
# query kinds and /species/browse's two-field (smiles/smarts) subset both
# check membership in the same table, so a mode's accepted kinds cannot
# drift between the two surfaces.
MODE_QUERY_KIND_RULES: dict[StructureSearchMode, set[StructureQueryKind]] = {
    StructureSearchMode.substructure: {
        StructureQueryKind.smiles,
        StructureQueryKind.smarts,
    },
    StructureSearchMode.similarity: {
        StructureQueryKind.smiles,
        StructureQueryKind.inchi,
    },
    StructureSearchMode.exact: {
        StructureQueryKind.smiles,
        StructureQueryKind.inchi,
        StructureQueryKind.inchi_key,
    },
}


def enforce_mode_query_compatibility(
    mode: StructureSearchMode, kind: StructureQueryKind
) -> None:
    """Reject mode/query-field combinations the cartridge does not
    support cleanly (e.g. similarity-by-InChIKey, exact-by-SMARTS)."""
    allowed = MODE_QUERY_KIND_RULES[mode]
    if kind not in allowed:
        raise ValueError(
            f"invalid_structure_query: mode={mode.value!r} does not "
            f"accept query_{kind.value}; supported query kinds for this "
            f"mode are {sorted(k.value for k in allowed)!r}."
        )


def parse_smiles_to_canonical(smiles: str) -> str:
    """Parse a SMILES via RDKit and return its canonical SMILES.

    Used to normalize callers' inputs before binding into SQL so the
    cartridge sees a parseable molecule we already validated client-side.
    """
    try:
        check_species_smiles(smiles, allow_wildcard=True)
    except ValueError:
        raise ValueError(
            "invalid_structure_query: the SMILES supplied as query_smiles "
            "has whitespace, a character outside the SMILES alphabet or an out-of-range number."
        ) from None
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError(
            "invalid_structure_query: RDKit could not parse the SMILES "
            "supplied as query_smiles."
        )
    canonical = Chem.MolToSmiles(mol, canonical=True)
    if not canonical:
        raise ValueError(
            "invalid_structure_query: RDKit produced an empty canonical "
            "SMILES from query_smiles."
        )
    return canonical


def _constitution_of(mol: Chem.Mol) -> Chem.Mol:
    """The stereo-blind, isotope-blind molecule a species key is made from."""
    return constitution_mol(strip_isotopes(mol))


def identity_key_of_query(smiles: str) -> str:
    """The species identity key a query SMILES names, to compare with ``species.identity_inchi_fixedh``.

    ``C/C=C/C`` and ``CC=CC`` are one species, and so are two resonance drawings. An unparseable query has the
    key of its own text, the key a species stored under a label rather than a structure holds, so it matches nothing
    else.
    """
    check_species_smiles(smiles, allow_label=True)
    return identity_key_of_smiles(smiles) or smiles


def exact_identity_of_query(smiles: str, *, field_name: str = "query_smiles") -> tuple[str, int]:
    """The ``(identity key, net formal charge)`` an exact SMILES query names.

    ``exact`` is the species identity key and the charge as drawn, at every multiplicity: a radical count does not
    name a spin state. ``field_name`` is the parameter a 422 names.
    """
    try:
        check_species_smiles(smiles)
    except ValueError:
        raise ValueError(
            f"invalid_structure_query: the SMILES supplied as {field_name} has whitespace, a wildcard atom, "
            "a character outside the SMILES alphabet or an out-of-range number."
        ) from None
    try:
        mol = drawn_identity_mol_from_smiles(smiles)
    except ValueError:
        raise ValueError(
            f"invalid_structure_query: RDKit could not parse the SMILES supplied as {field_name}."
        ) from None
    if mol.GetNumAtoms() == 0:
        raise ValueError(f"invalid_structure_query: the SMILES supplied as {field_name} names no atoms.")
    return identity_key_of_query(smiles), formal_charge(mol)


def query_identity_and_charge(smiles: str, *, charge: int | None = None) -> tuple[str, int | None]:
    """The ``(identity key, charge)`` a SMILES filter on a species read matches, ``charge`` being the explicit filter.

    The charge is the net formal charge the SMILES draws, at every multiplicity. A label or unparseable text draws
    none, so it matches at any charge unless ``charge`` is given. A ``charge`` that contradicts the drawing is refused.
    """
    key = identity_key_of_query(smiles)
    try:
        drawn: int | None = formal_charge(drawn_identity_mol_from_smiles(smiles))
    except ValueError:
        return key, charge
    if charge is not None and charge != drawn:
        raise CodedValueError(
            W_SPECIES_SMILES_CHARGE_MISMATCH,
            f"charge={charge} does not match the charge the SMILES draws ({drawn})",
            context={"declared_charge": charge, "smiles_charge": drawn},
            message_prefix=False,
        )
    return key, drawn


def entry_stereo_patterns_of_query(
    kind: StructureQueryKind,
    value: str,
    *,
    display_smiles: str,
    charge: int = 0,
    multiplicity: int | None = None,
) -> tuple[tuple[str, ...], ...] | None:
    """The entry stereo descriptors a SMILES query names on a species, as token patterns.

    Used by the entry-level isomeric search: on 2-butene ``C/C=C/C`` names ``E``. The marks are read on the species'
    own frame (its stored drawing ``display_smiles``, ``charge``, ``multiplicity``), the one its entries' descriptors
    are written on. A partial double bond the query's drawing has as a single bond cannot be marked there, so its
    position is :data:`~app.chemistry.stereo.WILDCARD`; an element the drawing could mark but leaves unmarked stays
    ``?``. One pattern per symmetry image (:func:`app.services.species_resolution.query_stereo_patterns`). ``None``
    when the query is not a SMILES, the species carries no stereo element, or the query cannot be read.
    """
    if kind is not StructureQueryKind.smiles:
        return None
    from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
    from app.services.species_resolution import query_stereo_patterns

    try:
        payload = SpeciesEntryIdentityPayload(smiles=value, charge=charge, multiplicity=multiplicity or 1)
        return query_stereo_patterns(payload, display_smiles=display_smiles)
    except (CodedValueError, ValueError):
        return None


def parse_smarts(smarts: str) -> Chem.Mol:
    mol = Chem.MolFromSmarts(smarts)
    if mol is None:
        raise ValueError(
            "invalid_structure_query: RDKit could not parse the SMARTS "
            "supplied as query_smarts."
        )
    return mol


def parse_inchi_to_canonical_smiles(inchi_str: str) -> str:
    mol = Chem.MolFromInchi(inchi_str)
    if mol is None:
        raise ValueError(
            "invalid_structure_query: RDKit could not parse the InChI "
            "supplied as query_inchi."
        )
    return Chem.MolToSmiles(mol, canonical=True)


def standard_inchi_key_of_query(kind: StructureQueryKind, value: str) -> str:
    """The standard InChIKey an InChI or InChIKey exact query names, to compare with ``species.inchi_key``.

    A SMILES query is matched on the identity key instead (:func:`exact_identity_of_query`); a standard InChIKey
    cannot be turned into one.
    """
    if kind is StructureQueryKind.inchi_key:
        return value
    if kind is StructureQueryKind.inchi:
        mol = Chem.MolFromInchi(value)
        if mol is None:
            raise ValueError(
                "invalid_structure_query: RDKit could not parse the InChI supplied as query_inchi."
            )
        return _inchi.MolToInchiKey(_constitution_of(mol))
    raise ValueError("invalid_structure_query: this query kind has no standard InChIKey.")


__all__ = [
    "MODE_QUERY_KIND_RULES",
    "enforce_mode_query_compatibility",
    "entry_stereo_patterns_of_query",
    "exact_identity_of_query",
    "identity_key_of_query",
    "parse_inchi_to_canonical_smiles",
    "parse_smarts",
    "parse_smiles_to_canonical",
    "query_identity_and_charge",
    "standard_inchi_key_of_query",
]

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
from app.chemistry.species import identity_mol_from_smiles, strip_isotopes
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


def inchi_key_from_query(
    kind: StructureQueryKind, value: str, *, field_name: str | None = None
) -> str:
    """Compute the canonical InChIKey for an exact-mode query.

    ``field_name`` names the query parameter in the 422 message -- it
    defaults to the field ``kind`` names on the standalone structure-search
    surface (``query_smiles`` / ``query_inchi``), which is what
    ``species.py`` and ``structure_search.py`` both actually call this
    with. A caller whose field is named something else (the TS
    findability filter's ``participant_smiles``, which is always
    ``StructureQueryKind.smiles`` but never named ``query_smiles`` on the
    wire) passes its own name explicitly, so the error a caller sees
    always matches the parameter they actually supplied.
    """
    if kind is StructureQueryKind.inchi_key:
        return value
    if kind is StructureQueryKind.smiles:
        name = field_name or "query_smiles"
        try:
            # The display form, which is what ``species.inchi_key`` is the key of.
            mol = identity_mol_from_smiles(value)
        except ValueError:
            raise ValueError(
                "invalid_structure_query: RDKit could not parse the "
                f"SMILES supplied as {name}."
            ) from None
        return _inchi.MolToInchiKey(_constitution_of(mol))
    if kind is StructureQueryKind.inchi:
        name = field_name or "query_inchi"
        mol = Chem.MolFromInchi(value)
        if mol is None:
            raise ValueError(
                "invalid_structure_query: RDKit could not parse the "
                f"InChI supplied as {name}."
            )
        return _inchi.MolToInchiKey(_constitution_of(mol))
    raise ValueError(
        "invalid_structure_query: exact mode does not accept this "
        "query kind."
    )


__all__ = [
    "MODE_QUERY_KIND_RULES",
    "enforce_mode_query_compatibility",
    "entry_stereo_patterns_of_query",
    "identity_key_of_query",
    "inchi_key_from_query",
    "parse_inchi_to_canonical_smiles",
    "parse_smarts",
    "parse_smiles_to_canonical",
]

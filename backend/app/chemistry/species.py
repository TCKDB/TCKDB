from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Mapping, Sequence

from rdkit import Chem
from rdkit.Chem import inchi
from tckdb_schemas.fragments.identity import ELECTRON_SMILES
from tckdb_schemas.species_smiles import check_no_wildcard_atom, check_species_smiles

from app.api.error_contract import CodedValueError
from app.chemistry import stereo
from app.chemistry.geometry import resolve_element_symbol
from app.chemistry.identity_key import ELECTRON_IDENTITY_KEY, species_identity_key
from app.chemistry.isotopes import normalize_isotope, validate_isotope
from app.chemistry.resonance import resonance_representative
from app.chemistry.smiles_reading import is_n_oxide_dative, mol_from_smiles
from app.db.models.common import MoleculeKind, StereoKind
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.scientific_checks import (
    CheckTier,
    CodeChannel,
    PythonCheck,
    ScientificCheck,
)

logger = logging.getLogger(__name__)

#: Raised when a species entry's declared charge is not the formal charge of
#: its own SMILES.
W_SPECIES_SMILES_CHARGE_MISMATCH = "species_smiles_charge_mismatch"

#: Raised when a species' multiplicity has the same parity as its electron count (an even count needs an odd
#: multiplicity and an odd count an even one).
W_SPECIES_MULTIPLICITY_PARITY_MISMATCH = "species_multiplicity_parity_mismatch"

#: The value stored in ``species.inchi_key`` for the free electron.
#:
#: ``species.inchi_key`` is ``CHAR(27) NOT NULL`` and an electron has no
#: InChI, so the row needs *something*. This is deliberately **not** a
#: plausible InChIKey: a real one is ``[A-Z]{14}-[A-Z]{10}-[A-Z]``, and this
#: fails that shape in its first block, so it can never collide with a real
#: key, can never be returned by an InChIKey lookup, and cannot be mistaken
#: for a chemical identifier by a reader. Exactly 27 characters, because the
#: column is ``CHAR`` and would otherwise pad.
#:
#: The alternative — relaxing ``inchi_key`` to nullable — is the more honest
#: schema and was rejected for reach: half a dozen read schemas type it
#: ``str``, and widening all of them to admit one row that no structure search
#: can return is a larger, more disruptive change than a sentinel that is
#: self-describing at every point it can be read.
ELECTRON_INCHI_KEY = "ELECTRON-NO-INCHIKEY-EXISTS"

#: The ``species.inchi_key`` of a pseudo-species, which has no structure to key. Exactly 27 characters, like
#: :data:`ELECTRON_INCHI_KEY`, and equally not an InChIKey.
PSEUDO_INCHI_KEY = "PSEUDO-SPECIES-HAS-NO-INCHI"


def is_electron(payload: SpeciesEntryIdentityPayload) -> bool:
    """Return whether an identity payload declares a free electron.

    One predicate for every caller that has to branch, so no two of them can
    disagree about what an electron looks like. The payload schema has already
    pinned ``smiles``, ``charge`` and ``multiplicity`` to each other by the
    time this is asked (``SpeciesIdentityPayload.check_electron_identity``), so
    the kind alone is sufficient and authoritative.
    """

    return payload.molecule_kind == MoleculeKind.electron


def has_structure(payload: SpeciesEntryIdentityPayload) -> bool:
    """Return whether the payload's ``smiles`` is a structure to parse.

    Only a molecule's is. An electron's is a sentinel and a pseudo-species' is a label, so neither is read as SMILES.
    """

    return payload.molecule_kind == MoleculeKind.molecule


def structure_smiles(payload: SpeciesEntryIdentityPayload) -> str | None:
    """The payload's SMILES when it is a structure, else ``None`` (a label or the electron sentinel is not one)."""

    return payload.smiles if has_structure(payload) else None


def formal_charge(mol: Chem.Mol) -> int:
    """Return the total formal charge of an RDKit molecule.

    :param mol: RDKit molecule to inspect.
    :returns: Sum of per-atom formal charges.
    """

    return sum(atom.GetFormalCharge() for atom in mol.GetAtoms())


def electron_count_from_smiles(smiles: str, charge: int) -> int | None:
    """The number of electrons of a species: the atomic numbers of its atoms, implicit hydrogens included, minus its net charge.

    Isotopes count as their element (D and T have one electron). ``None`` when RDKit cannot read the SMILES.

    :param smiles: The species' stored SMILES.
    :param charge: The species' stored net charge.
    """

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    return electron_count(mol, charge)


def electron_count(mol: Chem.Mol, charge: int) -> int:
    """The electrons of *mol*: its atomic numbers, implicit hydrogens included, minus the net *charge*."""

    return sum(atom.GetAtomicNum() + atom.GetTotalNumHs() for atom in mol.GetAtoms()) - charge


def multiplicity_parity_allowed(electrons: int, multiplicity: int) -> bool:
    """Whether *multiplicity* fits *electrons*: an even count needs an odd multiplicity, an odd count an even one."""

    return (electrons + multiplicity) % 2 == 1


def spin_multiplicity(mol: Chem.Mol) -> int:
    """Estimate spin multiplicity from radical electrons.

    :param mol: RDKit molecule to inspect.
    :returns: ``total_radical_electrons + 1``.
    """

    total_radicals = sum(atom.GetNumRadicalElectrons() for atom in mol.GetAtoms())
    return total_radicals + 1


def _dative_n_oxides_as_charges(mol: Chem.Mol) -> Chem.Mol:
    """Rewrite each dative N->O bond as a single bond with N+ and O-, the charge-separated N-oxide."""
    dative = [
        b.GetIdx()
        for b in mol.GetBonds()
        if is_n_oxide_dative(b)
    ]
    if not dative:
        return mol
    rw = Chem.RWMol(mol)
    for idx in dative:
        bond = rw.GetBondWithIdx(idx)
        bond.SetBondType(Chem.BondType.SINGLE)
        donor, acceptor = bond.GetBeginAtom(), bond.GetEndAtom()
        donor.SetFormalCharge(donor.GetFormalCharge() + 1)
        acceptor.SetFormalCharge(acceptor.GetFormalCharge() - 1)
        acceptor.SetNumRadicalElectrons(0)
        acceptor.SetNoImplicit(True)
    out = rw.GetMol()
    Chem.SanitizeMol(out)
    return out


def drawn_identity_mol_from_smiles(smiles: str, *, stored: bool = False) -> Chem.Mol:
    """The identity molecule exactly as drawn: :func:`identity_mol_from_smiles` before the display step.

    ``stored`` marks text TCKDB wrote or kept, which is read without the depositor-only checks (see
    :func:`app.chemistry.smiles_reading.mol_from_smiles`)."""

    check_species_smiles(smiles)
    mol = mol_from_smiles(smiles, stored=stored)
    if mol is None:
        raise ValueError("RDKit failed to parse species_entry.smiles")
    check_no_wildcard_atom(mol)

    ident = _dative_n_oxides_as_charges(Chem.Mol(mol))
    for atom in ident.GetAtoms():
        atom.SetAtomMapNum(0)
        mass_number = atom.GetIsotope()
        if not mass_number:
            continue
        symbol = atom.GetSymbol()
        validate_isotope(symbol, mass_number, context="species_entry.smiles")
        if normalize_isotope(symbol, mass_number) is None:
            atom.SetIsotope(0)
    ident = Chem.RemoveHs(ident)
    Chem.SanitizeMol(ident)
    # Sanitisation drops the marks of a cumulene (and an allene's chirality mark); keep the text so the stereo
    # layer can read them again (app.chemistry.stereo).
    ident.SetProp(stereo.SMILES_PROP, smiles)
    return ident


def identity_mol_from_smiles(smiles: str, *, stored: bool = False) -> Chem.Mol:
    """Build a canonicalized identity molecule from SMILES.

    Isotope labels written in the SMILES (``[2H]``, ``[13C]``, ``[18O]``)
    are **retained**: they are the atom-resolved isotope content of the
    deposit, and ``Chem.RemoveHs`` deliberately keeps isotope-labelled
    hydrogens explicit so a deuterium never silently collapses into an
    implicit-H count. A mass number that names the element's most abundant
    isotope (``[1H]``, ``[12C]``) carries no information and is normalized
    away, so ``[1H]C([1H])([1H])[1H]`` and ``C`` are the same molecule.

    :param smiles: Input SMILES string for the uploaded species identity.
    :param stored: ``True`` for text TCKDB wrote or kept rather than a depositor's.
    :returns: Sanitized RDKit molecule with atom maps removed, standard-isotope
        labels normalized away, non-isotopic hydrogens stripped, and drawn as its
        display form (:func:`app.chemistry.resonance.resonance_representative`).
    :raises ValueError: If RDKit cannot parse the SMILES string or the SMILES
        names an isotope that does not exist for its element.
    """

    return resonance_representative(drawn_identity_mol_from_smiles(smiles, stored=stored))


def strip_isotopes(mol: Chem.Mol) -> Chem.Mol:
    """Return a copy of ``mol`` with every isotope label cleared.

    Isotopologues are the *same* chemical species — one molecular graph, one
    potential energy surface — differing only in nuclear masses. Species-level
    identity is therefore isotope-blind, and isotopic resolution lives one
    level down on ``species_entry``. This helper produces the isotope-blind
    graph used for ``species.smiles`` and ``species.inchi_key``.

    :param mol: Identity molecule, possibly carrying isotope labels.
    :returns: A sanitized copy with no isotope labels and no leftover explicit
        hydrogens (a deuterium becomes an ordinary implicit H).
    """

    bare = Chem.Mol(mol)
    for atom in bare.GetAtoms():
        atom.SetIsotope(0)
    bare = Chem.RemoveHs(bare)
    Chem.SanitizeMol(bare)
    return bare


def canonical_isotope_key(smiles: str) -> str | None:
    """Derive the canonical, atom-resolved isotope key for a species entry.

    The key is the canonical SMILES of the isotope-labelled identity molecule.
    Because RDKit's canonical ranking accounts for isotope labels, the key is
    independent of the uploaded atom order and distinguishes *isotopomers*,
    not merely isotopologues: ``[2H]CO`` (CH2D-OH) and ``[2H]OC`` (CH3-OD)
    are the same isotopologue but produce different keys, as they must —
    they have different frequencies, rotational constants and ZPE.

    ``None`` is returned when every atom sits at its most abundant isotope.
    That is the *stable* all-standard key: it does not depend on RDKit's
    canonical-SMILES output at all, so every pre-existing species entry keeps
    exactly the identity it already had.

    :param smiles: Input SMILES string for the uploaded species identity.
    :returns: Canonical isotopic SMILES, or ``None`` for an all-standard species.
    :raises ValueError: If RDKit cannot parse the SMILES string.
    """

    ident = identity_mol_from_smiles(smiles)
    if not any(atom.GetIsotope() for atom in ident.GetAtoms()):
        return None
    return Chem.MolToSmiles(ident, canonical=True)


def isotope_substitutions(smiles: str) -> dict[tuple[str, int], int]:
    """Count the non-standard isotope substitutions declared by a SMILES.

    :param smiles: Input SMILES string for the uploaded species identity.
    :returns: Mapping of ``(element_symbol, mass_number)`` to substituted-atom
        count. Empty for an all-standard species.
    :raises ValueError: If RDKit cannot parse the SMILES string.
    """

    counts: dict[tuple[str, int], int] = {}
    for atom in identity_mol_from_smiles(smiles).GetAtoms():
        mass_number = atom.GetIsotope()
        if mass_number:
            key = (atom.GetSymbol(), mass_number)
            counts[key] = counts.get(key, 0) + 1
    return counts


def element_counts_from_smiles(smiles: str) -> Counter[str]:
    """Count the elements a SMILES declares, the way a geometry counts them.

    Three normalisations make the result comparable against
    ``geometry_atom.element`` and against another SMILES:

    * **Hydrogens are made explicit.** A SMILES carries most of its hydrogens
      implicitly (``C`` is methane, one atom in the graph and five in the
      molecule), while an XYZ lists every nucleus. Without
      :func:`rdkit.Chem.AddHs` every organic species would appear to be
      missing its hydrogens.
    * **Isotopes collapse to their element.** ``[2H]`` counts as ``H``. The
      canonical form stores the element, not the nuclide, and isotopic
      substitution changes masses rather than composition — counting
      isotope-resolved would refuse every isotopologue whose geometry, quite
      correctly, lists the same elements as the ordinary compound. Isotope
      agreement is a separate check with its own multiset comparison
      (:func:`app.services.species_resolution.assert_geometry_isotopes_match_identity`).
    * **Symbols are resolved to elements** through
      :func:`~app.chemistry.geometry.resolve_element_symbol`, because the other
      side of every comparison is an XYZ element column that depositors fill in
      their own spelling: they disagree about capitalisation (``CL``, ``cl``)
      and a hand-written file may write hydrogen's isotopes as elements
      (``D``, ``T``). Ingestion canonicalises the case on the way in,
      which makes the first of those rare rather than impossible.
      ``parse_xyz`` stores a ``D``/``T`` as
      ``H`` plus a mass number, so only older rows still hold
      the ``D``/``T`` symbol — which cannot be rewritten, so this call stays. RDKit's
      ``GetSymbol()`` produces neither spelling, so this call is a no-op on
      this side — it is here so that both sides of every comparison are counted
      by one rule rather than two that must be remembered to agree.

    :param smiles: SMILES string to count.
    :returns: Mapping of element symbol to atom count.
    :raises ValueError: If RDKit cannot parse the SMILES string.
    """

    mol = mol_from_smiles(smiles)
    if mol is None:
        raise ValueError(f"RDKit failed to parse SMILES: {smiles}")
    mol = Chem.AddHs(mol)
    counts: Counter[str] = Counter()
    for atom in mol.GetAtoms():
        counts[resolve_element_symbol(atom.GetSymbol())] += 1
    return counts


def species_smiles_has_any_bonds(smiles: str) -> bool:
    """Whether *smiles* names a species with at least one bond.

    Hydrogens are made explicit first, for the same reason
    :func:`element_counts_from_smiles` makes them explicit: a bare
    ``Chem.MolFromSmiles`` graph never carries a bond for an implicit
    hydrogen, so ``"C"`` (methane) reports zero bonds until
    :func:`rdkit.Chem.AddHs` adds the four C-H bonds the molecule
    actually has. Left un-added, every organic species with only
    implicit hydrogens would misreport as bondless.

    A single free atom -- ``"[H]"``, ``"[O]"`` -- has no bond to add
    either way; this is the monatomic case a bond-additivity correction's
    componentless zero is honest for.

    :param smiles: SMILES string to inspect.
    :returns: ``True`` if the molecule has at least one bond (to any atom,
        explicit or implicit), ``False`` for a single free atom.
    :raises ValueError: If RDKit cannot parse the SMILES string.
    """

    mol = mol_from_smiles(smiles)
    if mol is None:
        raise ValueError(f"RDKit failed to parse SMILES: {smiles}")
    mol = Chem.AddHs(mol)
    return mol.GetNumBonds() > 0


def format_element_counts(counts: Mapping[str, int]) -> str:
    """Render an element count as a formula, for an error a human can read.

    **Hill notation**, which is what a chemist reads: carbon first, hydrogen
    second, then every other element alphabetically — and, when there is no
    carbon, everything alphabetically including hydrogen. Plain alphabetical
    ordering renders chloromethane as ``CClH3``, a string nobody recognises as
    the molecule they deposited, in an error message whose whole job is to be
    recognised.

    :param counts: Element symbol to atom count. Elements counted zero times
        are omitted rather than rendered with no subscript.
    :returns: The molecular formula, e.g. ``CH3Cl`` or ``H2O``.
    """

    present = {element: count for element, count in counts.items() if count}
    ordered: list[str] = []
    if "C" in present:
        ordered.append("C")
        if "H" in present:
            ordered.append("H")
    ordered.extend(sorted(element for element in present if element not in ordered))

    return "".join(
        f"{element}{present[element] if present[element] > 1 else ''}"
        for element in ordered
    )


def derive_unmapped_smiles(smiles: str) -> str:
    """Strip atom-mapping numbers from SMILES and return canonical form.

    :param smiles: Input SMILES, possibly with atom-mapping (e.g. ``[CH3:1]``).
    :returns: Canonical SMILES with all ``:N`` atom maps removed.
    :raises ValueError: If RDKit cannot parse the SMILES.
    """

    mol = mol_from_smiles(smiles)
    if mol is None:
        raise ValueError(f"RDKit failed to parse SMILES: {smiles}")
    for atom in mol.GetAtoms():
        atom.SetAtomMapNum(0)
    return Chem.MolToSmiles(mol, canonical=True)


def classify_stereo_kind(
    mol: Chem.Mol,
    kinds: Sequence[str] | None = None,
) -> tuple[StereoKind, str | None]:
    """Classify stereochemistry kind from molecular graph topology.

    The elements are the ones the entry descriptor is built from
    (:func:`app.chemistry.stereo.frame_from_mol`, perceived with every hydrogen
    explicit), so a chiral radical such as ``C[CH]C(C)O`` is classified like its
    closed-shell relatives and a stereogenic allene counts as an axial element.
    This feeds the species' content ref (``stereo_kind``), not its key.
    Returns the kind and, for single-chiral-center molecules, the R/S label if
    the SMILES specifies it.

    :param mol: Sanitized RDKit molecule.
    :param kinds: The kinds of the species' stereo elements when they are not ``mol``'s own
        (:func:`species_stereo_kinds`).
    :returns: ``(stereo_kind, stereo_label)`` tuple.
    """

    if kinds is None:
        kinds = [element.kind for element in stereo.frame_from_mol(mol).elements]
    chiral = sum(1 for kind in kinds if kind in ("tetrahedral", "axial"))
    bonds = len(kinds) - chiral

    if not kinds:
        return StereoKind.achiral, None

    # Both chiral elements and E/Z bonds, or several chiral elements → diastereomer
    if chiral and bonds:
        return StereoKind.diastereomer, None

    if chiral:
        if chiral >= 2:
            return StereoKind.diastereomer, None
        # Single chiral element → enantiomer pair
        chiral_centres = Chem.FindMolChiralCenters(mol, includeUnassigned=True)
        label = chiral_centres[0][1] if chiral_centres else None
        if label == "?":
            label = None
        return StereoKind.enantiomer, label

    # E/Z only
    return StereoKind.ez_isomer, None


def species_stereo_kinds(display_smiles: str, multiplicity: int) -> tuple[str, ...]:
    """The kinds of the stereo elements of a species stored as ``display_smiles``: those of its entry frame
    (:mod:`app.chemistry.stereo_union`), with the partial double bonds of its resonance set and without an element a
    resonance symmetry turns over alone."""

    from app.chemistry import stereo_union

    display = drawn_identity_mol_from_smiles(display_smiles, stored=True)
    return tuple(e.kind for e in stereo_union.entry_frame(display, display, multiplicity).elements)


def derive_stereo_label_from_3d(smiles: str, xyz_text: str) -> str | None:
    """Read the stereo descriptor a geometry alone supports.

    Only *configurational* stereochemistry is read -- tetrahedral centres and
    stereogenic double bonds -- so torsional conformers of one configuration give
    the same result. The tokens are ordered by canonical rank of the
    stereo-stripped constitution (see :mod:`app.chemistry.stereo`), independent of
    the uploaded atom order. An element the coordinates leave undefined is ``?``
    (a collinear sigma-vinyl, a flat centre); nothing is guessed.

    Open-shell species are perceived like closed-shell ones, including sigma-vinyl
    radicals whose E/Z exists only in the geometry.

    :param smiles: SMILES supplying the bond-order template (marks are ignored).
    :param xyz_text: XYZ coordinate text (with or without header lines).
    :returns: The descriptor (e.g. ``"R"``, ``"E"``, ``"E,?"``), or ``None``
        when the molecule has no stereo element or the geometry resolves none.
    """

    frame = stereo.frame_from_mol(drawn_identity_mol_from_smiles(smiles))
    if not frame.is_stereo_capable:
        return None
    tokens = stereo.geometry_tokens(frame, xyz_text)
    if tokens is None or all(token == stereo.UNKNOWN for token in tokens):
        return None
    return stereo.finish(frame, stereo.refine(frame, tokens), with_smiles=False).descriptor


# Totally symmetric irreducible representation for common point groups.
# Used to derive ground-state term symbols for closed-shell species.
_TOTALLY_SYMMETRIC_IRREP: dict[str, str] = {
    "C1": "A",
    "Cs": "A'",
    "Ci": "Ag",
    "C2": "A",
    "C2v": "A1",
    "C2h": "Ag",
    "C3v": "A1",
    "C4v": "A1",
    "C5v": "A1",
    "C6v": "A1",
    "D2": "A",
    "D2h": "Ag",
    "D3": "A1",
    "D3h": "A1'",
    "D3d": "A1g",
    "D4h": "A1g",
    "D5h": "A1'",
    "D6h": "A1g",
    "Cinfv": "Sigma",
    "Dinfh": "Sigma_g+",
    "Td": "A1",
    "Oh": "A1g",
    "Ih": "Ag",
    "Kh": "S",
}


def derive_term_symbol(
    multiplicity: int,
    *,
    point_group: str | None = None,
    is_linear: bool | None = None,
    is_closed_shell: bool | None = None,
) -> str | None:
    """Derive a closed-shell ground-state term symbol when symmetry is known.

    A spin multiplicity and molecular point group do not determine the spatial
    electronic state of an open-shell species.  In particular, substituting the
    totally symmetric irreducible representation can turn distinct states into
    the same species-entry identity.  We therefore derive a symbol only for a
    closed-shell singlet with a recognized point group.

    ``is_linear`` is retained for API compatibility, but linearity alone is not
    sufficient: it cannot determine reflection parity or, for homonuclear
    species, gerade/ungerade symmetry.  ``None`` also means "not reported" to
    existing callers and must not be interpreted as "monoatomic". Multiplicity
    one does not prove a closed shell, so callers must state that separately.

    :param multiplicity: Spin multiplicity (2S+1).
    :param point_group: Point group label (e.g. ``"C2v"``, ``"Cinfv"``).
    :param is_linear: Molecular linearity, retained for caller compatibility.
    :param is_closed_shell: Whether a trusted source establishes a closed shell.
    :returns: A defensible closed-shell term symbol, or ``None``.
    """

    del is_linear

    if multiplicity != 1 or is_closed_shell is not True:
        return None

    if point_group is not None:
        irrep = _TOTALLY_SYMMETRIC_IRREP.get(point_group)
        if irrep is not None:
            return f"1{irrep}"

    return None


def species_identity_key_of(payload: SpeciesEntryIdentityPayload) -> str:
    """The species identity key of ``payload``: the FixedH InChI of its bond-free skeleton (:mod:`app.chemistry.identity_key`).

    The key ignores isotopes, stereo and where bonds and charges are drawn; the free electron has a reserved key.
    A species is its key, charge and multiplicity. A pseudo-species is keyed on its label, unparsed.

    :raises ValueError: If RDKit cannot read a molecule's SMILES.
    """

    if payload.molecule_kind == MoleculeKind.electron:
        return ELECTRON_IDENTITY_KEY
    if payload.molecule_kind == MoleculeKind.pseudo:
        return payload.smiles
    return species_identity_key(stereo.constitution_mol(strip_isotopes(drawn_identity_mol_from_smiles(payload.smiles))))


def display_identity(smiles: str, *, stored: bool = False) -> tuple[str, str]:
    """``(display_smiles, inchi_key)`` of a drawing: its stereo-free, isotope-free display form and that form's InChIKey."""

    constitution = stereo.constitution_mol(strip_isotopes(identity_mol_from_smiles(smiles, stored=stored)))
    return Chem.MolToSmiles(constitution, canonical=True), inchi.MolToInchiKey(constitution)


def canonical_species_identity(
    payload: SpeciesEntryIdentityPayload,
) -> tuple[str, str]:
    """The stored display form of a species and its standard InChIKey.

    A species is identified by :func:`species_identity_key_of`, its charge and its multiplicity; this returns what
    is stored beside that key: ``species.smiles`` (the stereo-blind, isotope-free display drawing) and
    ``species.inchi_key`` (the standard InChIKey of that drawing). ``C/C=C/C`` and ``CC=CC`` are one species;
    which stereoisomer a deposit is lives on the species entry (:mod:`app.chemistry.stereo`).

    :param payload: Upload-facing species-entry identity payload.
    :returns: ``(display_smiles, inchi_key)``.
    :raises ValueError:
        If the stated charge disagrees with the parsed SMILES identity of a molecule, or the stated multiplicity
        has the parity of its electron count (``species_multiplicity_parity_mismatch``).

    A free electron short-circuits every step below: it has no molecular
    graph and no InChI, so it resolves to the reserved pair (see :data:`ELECTRON_INCHI_KEY`). Its charge is pinned by
    the payload schema rather than reconciled against a structure. A pseudo-species is stored as its label with
    :data:`PSEUDO_INCHI_KEY`, and its charge is as stated.

    Only the parity of the multiplicity is checked against the structure: standard SMILES does
    not encode spin state, so the radical count RDKit infers is only a
    hint. The uploaded ``multiplicity`` is authoritative beyond that — this is what
    lets singlet CH₂ (SMILES ``[CH2]`` implies a triplet) and the singlet/
    triplet O₂ states be represented.

    Isotope labels are stripped first. Isotopologues share one molecular graph and one potential energy
    surface, so they share a ``species`` row; the isotopic resolution is carried by the species entry's
    ``isotope_key`` (see :func:`canonical_isotope_key`). This also keeps ``inchi_key`` isotope-blind, so an
    InChIKey lookup finds every isotopologue of a compound rather than only the ordinary one.
    """

    if payload.molecule_kind == MoleculeKind.electron:
        return ELECTRON_SMILES, ELECTRON_INCHI_KEY

    if payload.molecule_kind == MoleculeKind.pseudo:
        return payload.smiles, PSEUDO_INCHI_KEY

    mol = identity_mol_from_smiles(payload.smiles)
    charge = formal_charge(mol)

    if charge != payload.charge:
        raise CodedValueError(
            W_SPECIES_SMILES_CHARGE_MISMATCH,
            f"species_entry.charge={payload.charge} does not match SMILES charge {charge}",
            context={
                "declared_charge": payload.charge,
                "smiles_charge": charge,
            },
            message_prefix=False,
        )

    electrons = electron_count(mol, charge)
    if not multiplicity_parity_allowed(electrons, payload.multiplicity):
        raise CodedValueError(
            W_SPECIES_MULTIPLICITY_PARITY_MISMATCH,
            f"A species with {electrons} electrons cannot have spin multiplicity {payload.multiplicity}: an even "
            "electron count needs an odd multiplicity and an odd count an even one.",
            context={"electron_count": electrons, "multiplicity": payload.multiplicity},
            message_prefix=False,
        )

    return display_identity(payload.smiles)


CHECK_SMILES_CHARGE_MATCHES_DECLARED = ScientificCheck(
    group="A structure against its own label",
    sort_key=4,
    code=(W_SPECIES_SMILES_CHARGE_MISMATCH, W_SPECIES_MULTIPLICITY_PARITY_MISMATCH),
    asserts=(
        "A species entry's declared charge equals the summed formal charge of its own SMILES, and its "
        "multiplicity has the parity that the electron count of that structure and charge allows."
    ),
    tier=CheckTier.block,
    channel=CodeChannel.error_envelope,
    enforced_by=(
        PythonCheck(canonical_species_identity),
    ),
    escape_hatch="A free electron or a pseudo-species is exempt from both comparisons.",
)

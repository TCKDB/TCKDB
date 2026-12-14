"""The species identity key and the SMILES reading that precedes it; needs RDKit.

The key is the FixedH InChI of a molecule's bond-free skeleton. Once charge and multiplicity are declared, where
bonds are drawn is not identity. The skeleton keeps the atoms, the single-bond connectivity and the hydrogen layer,
and drops bond orders, radicals and the formal charge of every atom that can take part in resonance, so resonance
drawings share a key while tautomers (a hydrogen on another atom) do not. An onium atom (an ammonium N, an oxonium
O: more connections than its neutral valence) keeps its charge, so the proton site stays in the key. Metals stay
bonded, so linkage isomers (``[Li]C#N``, ``[Li]N#C``) differ. Charge and multiplicity are separate columns of the
identity. Isotopes and stereo never enter the key.
"""

from __future__ import annotations

from rdkit import Chem, rdBase

from tckdb_schemas.chemistry.constitution import constitution_mol
from tckdb_schemas.chemistry.isotopes import normalize_isotope, validate_isotope
from tckdb_schemas.chemistry.smiles_reading import is_n_oxide_dative, mol_from_smiles
from tckdb_schemas.species_smiles import check_no_wildcard_atom, check_species_smiles

__all__ = [
    "ELECTRON_IDENTITY_KEY",
    "SMILES_PROP",
    "drawn_identity_mol_from_smiles",
    "identity_constitution",
    "identity_key_of_smiles",
    "skeleton_identity_key",
    "strip_isotopes",
]

#: Key of the free electron, which has no structure. Not a possible InChI.
ELECTRON_IDENTITY_KEY = "electron"

#: Molecule property that holds the SMILES text a drawn identity molecule was read from.
SMILES_PROP = "_tckdb_smiles"

# /RecMet keeps a metal bonded: without it InChI disconnects it and merges M-CN with M-NC.
_OPTIONS = "/FixedH /SNon /RecMet"


def _is_onium(atom: Chem.Atom, table: Chem.PeriodicTable) -> bool:
    """An atom holding more bonds and hydrogens than its neutral valence: its charge is a proton site, not resonance."""

    allowed = [v for v in table.GetValenceList(atom.GetAtomicNum()) if v >= 0]
    return bool(allowed) and atom.GetFormalCharge() != 0 and atom.GetDegree() + atom.GetTotalNumHs() > max(allowed)


def _dative_n_oxides_as_charges(mol: Chem.Mol) -> Chem.Mol:
    """Rewrite each dative N->O bond as a single bond with N+ and O-, the charge-separated N-oxide."""
    dative = [b.GetIdx() for b in mol.GetBonds() if is_n_oxide_dative(b)]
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


def drawn_identity_mol_from_smiles(smiles: str) -> Chem.Mol:
    """The identity molecule exactly as drawn: atom maps cleared, standard isotopes folded to none, hydrogens stripped.

    The SMILES text is kept on the molecule (:data:`SMILES_PROP`), because sanitisation drops the marks of a cumulene
    and an allene's chirality mark, and a stereo reader needs the text to read them again.

    :raises ValueError: when RDKit cannot parse the text, or it names an isotope that does not exist for its element.
    :raises tckdb_schemas.coded_error.CodedValidationError: when the text cannot name a species
        (``species_smiles_invalid``), or RDKit's reading would lose a hydrogen's charge, bond or atom, or a dative
        bond's donor is a hydrogen (see :mod:`tckdb_schemas.chemistry.smiles_reading`).
    """

    check_species_smiles(smiles)
    mol = mol_from_smiles(smiles)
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
    ident.SetProp(SMILES_PROP, smiles)
    return ident


def strip_isotopes(mol: Chem.Mol) -> Chem.Mol:
    """A sanitized copy of *mol* with every isotope label cleared and no leftover explicit hydrogens.

    Isotopologues are one species: species-level identity is isotope-blind, and isotopic resolution lives on the
    species entry.
    """

    bare = Chem.Mol(mol)
    for atom in bare.GetAtoms():
        atom.SetIsotope(0)
    bare = Chem.RemoveHs(bare)
    Chem.SanitizeMol(bare)
    return bare


def identity_constitution(smiles: str) -> Chem.Mol:
    """The isotope-free, stereo-free molecule a SMILES resolves to, the input of :func:`skeleton_identity_key`.

    :raises ValueError: as :func:`drawn_identity_mol_from_smiles`.
    """

    return constitution_mol(strip_isotopes(drawn_identity_mol_from_smiles(smiles)))


def skeleton_identity_key(constitution: Chem.Mol) -> str | None:
    """The identity key of an isotope-free, stereo-free molecule, or ``None`` when InChI cannot encode it."""

    skeleton = Chem.RWMol(constitution)
    table = Chem.GetPeriodicTable()
    for atom in skeleton.GetAtoms():
        atom.SetNumExplicitHs(atom.GetTotalNumHs())
        atom.SetNoImplicit(True)
        atom.SetIsAromatic(False)
        if not _is_onium(atom, table):
            atom.SetFormalCharge(0)
    for bond in skeleton.GetBonds():
        bond.SetBondType(Chem.BondType.SINGLE)
        bond.SetIsAromatic(False)
    # Radicals fill the valence the single bonds leave open, so InChI adds no hydrogen of its own.
    for atom in skeleton.GetAtoms():
        used = atom.GetDegree() + atom.GetNumExplicitHs()
        allowed = [v for v in table.GetValenceList(atom.GetAtomicNum()) if v >= 0]
        atom.SetNumRadicalElectrons(next((v for v in allowed if v >= used), used) - used)
    with rdBase.BlockLogs():
        return Chem.MolToInchi(skeleton.GetMol(), options=_OPTIONS) or None


def identity_key_of_smiles(smiles: str) -> str | None:
    """The identity key a SMILES resolves to, or ``None`` when it cannot be read or InChI cannot encode it."""

    try:
        return skeleton_identity_key(identity_constitution(smiles))
    except ValueError:
        return None

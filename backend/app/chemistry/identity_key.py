"""The species identity key: the FixedH InChI of a molecule's bond-free skeleton.

Once charge and multiplicity are declared, where bonds are drawn is not identity. The skeleton keeps the atoms, the
single-bond connectivity and the hydrogen layer, and drops bond orders, radicals and the formal charge of every atom
that can take part in resonance, so resonance drawings share a key while tautomers (a hydrogen on another atom) do
not. An onium atom (an ammonium N, an oxonium O: more connections than its neutral valence) keeps its charge, so the
proton site stays in the key. Metals stay bonded, so linkage
isomers (``[Li]C#N``, ``[Li]N#C``) differ. Charge and multiplicity are
separate columns of the identity.
"""

from __future__ import annotations

from rdkit import Chem, rdBase

from app.chemistry import stereo

#: Key of the free electron, which has no structure. Not a possible InChI.
ELECTRON_IDENTITY_KEY = "electron"

# /RecMet keeps a metal bonded: without it InChI disconnects it and merges M-CN with M-NC.
_OPTIONS = "/FixedH /SNon /RecMet"


def _is_onium(atom: Chem.Atom, table: Chem.PeriodicTable) -> bool:
    """An atom holding more bonds and hydrogens than its neutral valence: its charge is a proton site, not resonance."""

    allowed = [v for v in table.GetValenceList(atom.GetAtomicNum()) if v >= 0]
    return bool(allowed) and atom.GetFormalCharge() != 0 and atom.GetDegree() + atom.GetTotalNumHs() > max(allowed)


def species_identity_key(constitution: Chem.Mol) -> str:
    """The identity key of an isotope-free, stereo-free molecule.

    A structure InChI cannot encode is keyed on the canonical SMILES of its display form's constitution, prefixed
    ``smiles:``, so two drawings with one display form share the key.
    """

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
        key = Chem.MolToInchi(skeleton.GetMol(), options=_OPTIONS)
    if not key:
        # InChI cannot encode every structure: the display form is the key, never "".
        from app.chemistry.resonance import resonance_representative

        return "smiles:" + Chem.MolToSmiles(stereo.constitution_mol(resonance_representative(constitution)))
    return key


def identity_key_of_smiles(smiles: str, *, stored: bool = False) -> str:
    """The identity key a SMILES resolves to, or ``""`` when it cannot be read: a query that matches nothing.

    ``stored`` marks text TCKDB wrote or kept rather than a depositor's."""

    from app.chemistry.species import drawn_identity_mol_from_smiles, strip_isotopes

    try:
        drawn = drawn_identity_mol_from_smiles(smiles, stored=stored)
        return species_identity_key(stereo.constitution_mol(strip_isotopes(drawn)))
    except ValueError:
        return ""


def stored_identity_key(kind: str, smiles: str) -> str:
    """The key of a stored species row: its structure's key, the electron's, or the stored label for anything else."""

    if kind == "electron":
        return ELECTRON_IDENTITY_KEY
    if kind != "molecule":
        return smiles
    return identity_key_of_smiles(smiles, stored=True) or smiles

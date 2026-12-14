"""The one place a depositor's SMILES text becomes a molecule; needs RDKit.

RDKit's default reading removes hydrogens before it checks the text, so a charge, a dative or a double bond
written on a hydrogen can vanish: ``C[H+]`` reads as methane. :func:`mol_from_smiles` reads the text the default
way and refuses it when a second reading that keeps its hydrogens shows the default one lost something. It also
refuses a dative bond donated by a hydrogen with no lone pair, and an isotopically labelled hydrogen whose
isotope-free form (the one a species row stores) would be read with something lost.
:func:`refuse_dative_acceptor_hydrogen_change` is for a depositor's text only: RDKit writes stored text in the form it
refuses.
"""

from __future__ import annotations

import functools
from collections import Counter
from typing import Any

from rdkit import Chem, rdBase

from tckdb_schemas.coded_error import CodedValidationError

#: Raised when the default RDKit reading of a SMILES drops a stated hydrogen charge, bond or atom.
W_SMILES_HYDROGEN_FOLDED = "species_smiles_hydrogen_folded"

#: Raised when a dative bond's donor is a hydrogen atom with no lone pair (formal charge 0 or above).
W_SMILES_HYDROGEN_DATIVE_DONOR = "species_smiles_hydrogen_dative_donor"

#: Raised when an unbracketed dative acceptor has a different hydrogen count than it has without the dative bond.
W_SMILES_DATIVE_ACCEPTOR_HYDROGENS = "species_smiles_dative_acceptor_hydrogens"

__all__ = [
    "W_SMILES_DATIVE_ACCEPTOR_HYDROGENS",
    "W_SMILES_HYDROGEN_DATIVE_DONOR",
    "W_SMILES_HYDROGEN_FOLDED",
    "acceptor_hydrogen_loss",
    "hydrogen_donor_charges",
    "is_n_oxide_dative",
    "mol_from_smiles",
    "refuse_dative_acceptor_hydrogen_change",
]

_CACHE_SIZE = 4096

_AtomKey = tuple[str, int, int]
_BondKey = tuple[str, tuple[str, str]]


def _read(smiles: str, *, remove_hs: bool, sanitize: bool = True) -> Chem.Mol | None:
    params = Chem.SmilesParserParams()
    params.removeHs = remove_hs
    params.sanitize = sanitize
    with rdBase.BlockLogs():
        return Chem.MolFromSmiles(smiles, params)


def _atom_keys(mol: Chem.Mol) -> Counter[_AtomKey]:
    return Counter((a.GetSymbol(), a.GetFormalCharge(), a.GetIsotope()) for a in mol.GetAtoms())


def _hydrogen_bond_keys(mol: Chem.Mol) -> Counter[_BondKey]:
    keys: Counter[_BondKey] = Counter()
    for bond in mol.GetBonds():
        ends = (bond.GetBeginAtom().GetSymbol(), bond.GetEndAtom().GetSymbol())
        if "H" in ends:
            keys[(bond.GetBondType().name.lower(), (min(ends), max(ends)))] += 1
    return keys


def _hydrogen_charges(atoms: Counter[_AtomKey]) -> list[int]:
    return sorted(charge for (symbol, charge, _), n in atoms.items() if symbol == "H" and charge for _ in range(n))


def _hydrogen_count(atoms: Counter[_AtomKey]) -> int:
    return sum(n for (symbol, _, _), n in atoms.items() if symbol == "H")


def _removable_hydrogens(mol: Chem.Mol) -> list[Chem.Atom]:
    """Hydrogens the default reading removes: unlabelled, with a single neighbour that is not a hydrogen."""

    return [
        a
        for a in mol.GetAtoms()
        if a.GetSymbol() == "H" and not a.GetIsotope() and a.GetDegree() == 1 and a.GetNeighbors()[0].GetSymbol() != "H"
    ]


def _non_single(bonds: Counter[_BondKey]) -> list[str]:
    return sorted({kind for (kind, _), n in bonds.items() if n and kind != "single"})


@functools.lru_cache(maxsize=_CACHE_SIZE)
def _fold_report(smiles: str) -> dict[str, Any] | None:
    """What the default reading of *smiles* drops, or ``None`` when it drops nothing or the text is unreadable."""

    folded = _read(smiles, remove_hs=True)
    if folded is None:
        return None
    kept = _read(smiles, remove_hs=False)
    if kept is None:
        stated = _read(smiles, remove_hs=False, sanitize=False)
        if stated is None:
            return {
                "readable_with_hydrogens": False,
                "hydrogen_charges": [],
                "hydrogen_bonds": [],
                "hydrogen_atoms_dropped": 0,
            }
        removable = _removable_hydrogens(stated)
        return {
            "readable_with_hydrogens": False,
            "hydrogen_charges": sorted(a.GetFormalCharge() for a in removable if a.GetFormalCharge()),
            "hydrogen_bonds": sorted(
                {
                    bond.GetBondType().name.lower()
                    for a in removable
                    for bond in a.GetBonds()
                    if bond.GetBondType() != Chem.BondType.SINGLE
                }
            ),
            "hydrogen_atoms_dropped": 0,
        }
    return _difference(kept, folded)


def _difference(kept: Chem.Mol, folded: Chem.Mol) -> dict[str, Any] | None:
    """What the *folded* reading drops from the *kept* one, or ``None`` when both hold the same atoms and bonds."""

    kept, folded = Chem.AddHs(kept), Chem.AddHs(folded)
    kept_atoms, folded_atoms = _atom_keys(kept), _atom_keys(folded)
    kept_bonds, folded_bonds = _hydrogen_bond_keys(kept), _hydrogen_bond_keys(folded)
    if kept_atoms == folded_atoms and kept_bonds == folded_bonds:
        return None
    return {
        "readable_with_hydrogens": True,
        "hydrogen_charges": _hydrogen_charges(kept_atoms - folded_atoms),
        "hydrogen_bonds": _non_single(kept_bonds - folded_bonds),
        "hydrogen_atoms_dropped": max(0, _hydrogen_count(kept_atoms) - _hydrogen_count(folded_atoms)),
    }


@functools.lru_cache(maxsize=_CACHE_SIZE)
def _isotope_blind_report(smiles: str) -> dict[str, Any] | None:
    """What reading *smiles* without its hydrogen isotope labels drops, as :func:`_fold_report` reports it."""

    kept = _read(smiles, remove_hs=False)
    if kept is None:
        return None
    for atom in kept.GetAtoms():
        if atom.GetAtomicNum() == 1:
            atom.SetIsotope(0)
    return _difference(kept, Chem.RemoveHs(kept))


def hydrogen_donor_charges(mol: Chem.Mol) -> list[int]:
    """Ascending formal charges of the hydrogens that donate a dative bond while holding charge 0 or above."""

    return sorted(
        bond.GetBeginAtom().GetFormalCharge()
        for bond in mol.GetBonds()
        if bond.GetBondType() == Chem.BondType.DATIVE
        and bond.GetBeginAtom().GetAtomicNum() == 1
        and bond.GetBeginAtom().GetFormalCharge() >= 0
    )


def is_n_oxide_dative(bond: Chem.Bond) -> bool:
    """Whether *bond* is a dative bond from a nitrogen to an oxygen, the N-oxide spelling read as ``[N+][O-]``."""

    return (
        bond.GetBondType() == Chem.BondType.DATIVE
        and bond.GetBeginAtom().GetAtomicNum() == 7
        and bond.GetEndAtom().GetAtomicNum() == 8
    )


def acceptor_hydrogen_loss(mol: Chem.Mol) -> tuple[str, int, int] | None:
    """The first unbracketed dative acceptor whose hydrogens depend on the bond, as ``(element, with, without)``.

    RDKit counts a dative bond toward the acceptor's valence, so an acceptor written without brackets gets a different
    number of implicit hydrogens than it has without the bond. Only the acceptor's own hydrogens count: a hydride
    donor is not one of them. An N-oxide's oxygen is exempt: it is stored as ``[N+][O-]``.
    """

    dative = [bond for bond in mol.GetBonds() if bond.GetBondType() == Chem.BondType.DATIVE]
    acceptors = sorted(
        {
            bond.GetEndAtomIdx()
            for bond in dative
            if not is_n_oxide_dative(bond) and not bond.GetEndAtom().GetNoImplicit()
        }
    )
    if not acceptors:
        return None
    bare = Chem.RWMol(mol)
    for bond in sorted(dative, key=lambda b: b.GetIdx(), reverse=True):
        bare.RemoveBond(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx())
    for atom in bare.GetAtoms():
        atom.UpdatePropertyCache(strict=False)
    for idx in acceptors:
        acceptor = mol.GetAtomWithIdx(idx)
        have = acceptor.GetTotalNumHs()
        without = bare.GetAtomWithIdx(idx).GetTotalNumHs()
        if have != without:
            return acceptor.GetSymbol(), have, without
    return None


_BOND_PHRASES = {"aromatic": "an aromatic", "dative": "a dative", "double": "a double", "triple": "a triple"}


def _bond_phrase(kind: str) -> str:
    return _BOND_PHRASES.get(kind, f"a {kind}")


def _lost(report: dict[str, Any]) -> str:
    parts: list[str] = []
    if report["hydrogen_charges"]:
        parts.append("a formal charge on a hydrogen atom")
    if report["hydrogen_bonds"]:
        parts.append(" or ".join(_bond_phrase(kind) for kind in report["hydrogen_bonds"]) + " bond to a hydrogen atom")
    if report["hydrogen_atoms_dropped"]:
        parts.append("a hydrogen atom")
    return " and ".join(parts) if parts else "a hydrogen written explicitly"


def _folded_error(report: dict[str, Any], *, isotope_blind: bool) -> CodedValidationError:
    reading = (
        "RDKit's reading of the SMILES with its isotope labels removed, as the species is stored,"
        if isotope_blind
        else "RDKit's default reading of the SMILES"
    )
    return CodedValidationError(
        W_SMILES_HYDROGEN_FOLDED,
        f"{reading} drops {_lost(report)} that the text states, so the structure stored would not be the one "
        "written. State the charge on the heavy atom or as the species charge, and write bonds to hydrogen as "
        "single bonds.",
        context={
            **{key: list(value) if isinstance(value, list) else value for key, value in report.items()},
            "isotope_blind": isotope_blind,
        },
        message_prefix=False,
    )


def mol_from_smiles(smiles: str) -> Chem.Mol | None:
    """RDKit's default reading of *smiles*, or ``None`` when RDKit cannot read it.

    :raises tckdb_schemas.coded_error.CodedValidationError: ``species_smiles_hydrogen_folded`` when a reading that keeps explicit hydrogens shows
        the default one dropped a charge, a non-single bond or an atom on a hydrogen, or, with ``isotope_blind``
        true, when removing the hydrogen isotope labels does. The context holds ``readable_with_hydrogens``,
        ``hydrogen_charges``, ``hydrogen_bonds``, ``hydrogen_atoms_dropped`` and ``isotope_blind``.
        ``species_smiles_hydrogen_dative_donor`` when a hydrogen with charge 0 or above donates a dative bond; the
        context holds ``hydrogen_donor_charges``. The text is never echoed.
    """

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    report = _fold_report(smiles)
    if report is not None:
        raise _folded_error(report, isotope_blind=False)
    donors = hydrogen_donor_charges(mol)
    if donors:
        raise CodedValidationError(
            W_SMILES_HYDROGEN_DATIVE_DONOR,
            "A dative bond in the SMILES is donated by a hydrogen atom with charge 0 or above, which has no lone "
            "pair to donate. Leave that hydrogen's contact with the acceptor out of the SMILES and let the geometry "
            "record it; where that contact is the only link, the SMILES has two parts joined by a dot.",
            context={"hydrogen_donor_charges": donors},
            message_prefix=False,
        )
    if any(atom.GetAtomicNum() == 1 and atom.GetIsotope() for atom in mol.GetAtoms()):
        blind = _isotope_blind_report(smiles)
        if blind is not None:
            raise _folded_error(blind, isotope_blind=True)
    return mol


def refuse_dative_acceptor_hydrogen_change(smiles: str) -> None:
    """Refuse a depositor's SMILES whose unbracketed dative acceptor reads with a different hydrogen count.

    ``N->B`` reads as H3N-BH2, not ammonia borane. An N-oxide's oxygen is exempt. Never call it on stored text:
    RDKit writes a bracketed acceptor such as ``N->[BH2]`` as ``B<-N``.

    :raises tckdb_schemas.coded_error.CodedValidationError: ``species_smiles_dative_acceptor_hydrogens``; the context holds ``acceptor_element``,
        ``acceptor_hydrogens`` and ``acceptor_hydrogens_without_dative``. The text is never echoed.
    """

    mol = Chem.MolFromSmiles(smiles)
    loss = None if mol is None else acceptor_hydrogen_loss(mol)
    if loss is not None:
        element, have, without = loss
        raise CodedValidationError(
            W_SMILES_DATIVE_ACCEPTOR_HYDROGENS,
            f"The acceptor of a dative bond, an unbracketed {element} atom, reads with {have} "
            f"{'hydrogen' if have == 1 else 'hydrogens'}, not the {without} it has without that bond: RDKit counts "
            "a dative bond toward the acceptor's valence. Write the bond as a single bond with the charges stated, "
            "as in [NH3+][BH3-] for ammonia borane, or, if the acceptor really has the count shown, write it in "
            "brackets with that count.",
            context={
                "acceptor_element": element,
                "acceptor_hydrogens": have,
                "acceptor_hydrogens_without_dative": without,
            },
            message_prefix=False,
        )

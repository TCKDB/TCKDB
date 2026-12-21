"""Display names for reaction-family identifiers.

``reaction_family`` stores 134 RMG identifiers verbatim, for example
``H_Abstraction``, ``R_Addition_MultipleBond`` and
``Surface_Adsorption_Bidentate``, and 3 identifiers of families TCKDB defines,
marked by the ``TCKDB_`` prefix. RMG publishes no full names, so
:data:`REACTION_FAMILY_NAMES` holds a curated name for each identifier. Each
name was checked against the family's recipe (bonds broken and formed, radicals
gained and lost) and its templates in ``backend/data/rmg_kinetics_families`` or
``backend/data/tckdb_reaction_families``, and describes what the rule does.

Naming convention:

* Sentence case: the first letter is capital; later words are lower case
  except chemical formulas (``HO2``, ``NH3``, ``C-C``) and proper nouns
  (Diels-Alder, Baeyer-Villiger, Eley-Rideal, Korcek, Criegee, Russell).
* ASCII only. Formulas use plain digits (``CO2``, not a subscript form), and
  every hyphen is the ASCII hyphen-minus, including those joining surnames.
* Greek letters are spelled out (``beta``); pericyclic counts use brackets
  (``[2+2]``, ``[3,3]``); electrocyclic ring closures give the electron
  count in brackets (``(6-pi)``).
* Spelling follows IUPAC (``isomerization``, ``catalysed``, ``centre``).

A family listed in :data:`UNRESOLVED_FAMILIES`, or any identifier that is not
in the table, is shown as its raw identifier, unchanged. The identifier is
never replaced in storage or in the API: readers that show a display name
carry the identifier beside it.

Nothing here is stored. The display name is worked out at read time.
"""

from __future__ import annotations

#: Curated display name for each canonical family identifier.
REACTION_FAMILY_NAMES: dict[str, str] = {
    "1+2_Cycloaddition": "[1+2] Cycloaddition of a singlet carbene or atom to a multiple bond",
    "1,2-Birad_to_alkene": "1,2-Biradical to alkene",
    "1,2_Elimination_LiR": "1,2-Elimination of a lithium compound",
    "1,2_Insertion_CO": "1,2-Insertion of carbon monoxide or carbon monosulfide into a single bond",
    "1,2_Insertion_carbene": "1,2-Insertion of a singlet carbene into a single bond",
    "1,2_Intra_Elimination_LiR": "1,2-Elimination of a lithium compound with ring opening",
    "1,2_NH3_elimination": "1,1-Elimination of NH3 from a hydrazine-type N-N bond",
    "1,2_XY_interchange": "1,2-Interchange of halogen or oxygen substituents",
    "1,2_shiftC": "1,2-Shift of a carbon group to a carbon radical centre",
    "1,2_shiftS": "1,2-Shift of a carbon group from sulfur to a radical centre",
    "1,3_Insertion_CO2": "1,3-Insertion of CO2 into a single bond",
    "1,3_Insertion_ROR": "1,3-Insertion of a double bond into a single bond to oxygen",
    "1,3_Insertion_RSR": "1,3-Insertion of a double bond into a single bond to sulfur",
    "1,3_NH3_elimination": "1,2-Elimination of NH3 forming a multiple bond",
    "1,3_sigmatropic_rearrangement": "[1,3]-Sigmatropic rearrangement",
    "1,4_Cyclic_birad_scission": "Ring-opening scission of a cyclic 1,4-biradical",
    "1,4_Linear_birad_scission": "Scission of a linear 1,4-biradical into two unsaturated molecules",
    "2+2_cycloaddition": "[2+2] Cycloaddition",
    "6_membered_central_C-C_shift": "[3,3]-Sigmatropic shift of a central C-C bond",
    "Baeyer-Villiger_step1_cat": "Baeyer-Villiger step 1: acid-catalysed Criegee intermediate formation",
    "Baeyer-Villiger_step2": "Baeyer-Villiger step 2: Criegee intermediate to ester",
    "Baeyer-Villiger_step2_cat": "Baeyer-Villiger step 2: acid-catalysed Criegee intermediate to ester",
    "Bimolec_Hydroperoxide_Decomposition": "Bimolecular hydroperoxide decomposition",
    "Birad_R_Recombination": "Biradical-radical recombination",
    "Birad_recombination": "Intramolecular biradical recombination (ring closure)",
    "Br_Abstraction": "Bromine abstraction",
    "CO_Disproportionation": "Disproportionation of a formyl or thioformyl radical to CO or CS",
    "Cation_Addition_MultipleBond": "Lithium cation addition to a multiple bond",
    "Cation_Addition_MultipleBond_Disprop": "Lithium cation addition to a multiple bond with concerted beta-scission",
    "Cation_Li_Abstraction": "Halogen or hydrogen abstraction by a lithium cation",
    "Cation_NO_Ring_Opening": "Ring opening at oxygen or nitrogen by a lithium cation",
    "Cation_NO_Substitution": "Substitution at oxygen or nitrogen by a lithium cation",
    "Cation_R_Recombination": "Lithium cation-radical recombination",
    "Cl_Abstraction": "Chlorine abstraction",
    "Concerted_Intra_Diels_alder_monocyclic_1,2_shiftH": "Electrocyclic ring closure with a concerted 1,2-hydrogen shift (6-pi)",
    "Cyclic_Ether_Formation": "Cyclic ether formation",
    "Cyclic_Thioether_Formation": "Cyclic thioether formation",
    "Cyclopentadiene_scission": "Cyclopentadiene ring scission to a singlet carbene",
    "Diels_alder_addition": "Diels-Alder cycloaddition",
    "Diels_alder_addition_Aromatic": "Diels-Alder cycloaddition of an alkyne to an aromatic ring",
    "Disproportionation": "Radical disproportionation",
    "Disproportionation-Y": "Radical disproportionation by halogen transfer",
    "F_Abstraction": "Fluorine abstraction",
    "H2_Loss": "H2 elimination from a 1,4-cyclohexadiene",
    "HO2_Elimination_from_PeroxyRadical": "HO2 elimination from a peroxy radical",
    "H_Abstraction": "Hydrogen abstraction",
    "Intra_2+2_cycloaddition_Cd": "Electrocyclic ring closure of a 1,3-diene to a cyclobutene (4-pi)",
    "Intra_5_membered_conjugated_C=C_C=C_addition": "Five-membered ring closure of a vinylallene to a singlet carbene",
    "Intra_Diels_alder_monocyclic": "Electrocyclic ring closure to a six-membered ring (6-pi)",
    "Intra_Disproportionation": "Intramolecular radical disproportionation",
    "Intra_RH_Add_Endocyclic": "Intramolecular R-H addition across a double bond (endocyclic)",
    "Intra_RH_Add_Exocyclic": "Intramolecular R-H addition across a multiple bond (exocyclic)",
    "Intra_R_Add_Endocyclic": "Intramolecular radical addition (endocyclic)",
    "Intra_R_Add_ExoTetCyclic": "Intramolecular homolytic substitution (exo-tet ring closure)",
    "Intra_R_Add_Exo_scission": "Radical 1,2-aryl shift (neophyl rearrangement)",
    "Intra_R_Add_Exocyclic": "Intramolecular radical addition (exocyclic)",
    "Intra_Retro_Diels_alder_bicyclic": "Intramolecular retro-Diels-Alder ring opening of a bicycle",
    "Intra_ene_reaction": "Intramolecular ene reaction (1,5-hydrogen shift)",
    "Ketoenol": "Keto-enol tautomerism",
    "Korcek_step1": "Korcek decomposition step 1: cyclic peroxide formation",
    "Korcek_step1_cat": "Korcek decomposition step 1: acid-catalysed cyclic peroxide formation",
    "Korcek_step2": "Korcek decomposition step 2: cyclic peroxide to carbonyl and acid",
    "Li_Abstraction": "Fluorine or chlorine abstraction by a lithium atom",
    "Li_Addition_MultipleBond": "Lithium atom addition to a multiple bond",
    "Li_NO_Ring_Opening": "Ring opening at oxygen or nitrogen by a lithium atom",
    "Li_NO_Substitution": "Substitution at oxygen or nitrogen by a lithium atom",
    "Peroxyl_Disproportionation": "Peroxy radical disproportionation to two oxyl radicals and O2",
    "Peroxyl_Termination": "Peroxy radical termination (Russell mechanism)",
    "R_Addition_COm": "Radical addition to carbon monoxide",
    "R_Addition_CSm": "Radical addition to carbon monosulfide",
    "R_Addition_MultipleBond": "Radical addition to a multiple bond",
    "R_Addition_MultipleBond_Disprop": "Radical addition to a multiple bond with concerted beta-scission",
    "R_Recombination": "Radical recombination",
    "Retroene": "Retro-ene reaction",
    "Singlet_Carbene_Intra_Disproportionation": "1,2-Hydrogen shift in a singlet carbene",
    "Singlet_Val6_to_triplet": "Singlet-to-triplet relaxation of O2, S2 or SO",
    "SubstitutionS": "Homolytic substitution at sulfur",
    "TCKDB_1,1_H2_elimination": "1,1-Elimination of H2",
    "TCKDB_1,2_H2_elimination": "1,2-Elimination of H2",
    "TCKDB_1,2_H_shift": "1,2-Hydrogen shift (closed-shell)",
    "Substitution_O": "Homolytic substitution at oxygen",
    "Surface_Abstraction": "Surface abstraction by a multiply bound adsorbate",
    "Surface_Abstraction_Beta": "Surface abstraction at the beta position of an adsorbate",
    "Surface_Abstraction_Beta_double_vdW": "Surface abstraction at the beta position forming two van der Waals species",
    "Surface_Abstraction_Beta_vdW": "Surface abstraction at the beta position forming a van der Waals species",
    "Surface_Abstraction_Charge_Separation": "Surface abstraction of a charge-separated group",
    "Surface_Abstraction_Charge_Single": "Surface abstraction of an uncharged group from a charge-separated adsorbate",
    "Surface_Abstraction_Single_vdW": "Surface abstraction from a van der Waals species by a singly bound adsorbate",
    "Surface_Abstraction_vdW": "Surface abstraction from a van der Waals species by a multiply bound adsorbate",
    "Surface_Abstraction_vdWBidentate_Beta": "Surface abstraction at the beta position of a van der Waals bidentate",
    "Surface_Adsorption_Bidentate": "Bidentate adsorption",
    "Surface_Adsorption_Dissociative": "Dissociative adsorption",
    "Surface_Adsorption_Dissociative_Double": "Dissociative adsorption of a double-bonded species",
    "Surface_Adsorption_Double": "Adsorption of a triplet through a double bond",
    "Surface_Adsorption_Single": "Adsorption of a radical through a single bond",
    "Surface_Adsorption_vdW": "Physisorption (van der Waals adsorption)",
    "Surface_Bidentate_Dissociation": "Dissociation of a bidentate adsorbate",
    "Surface_Carbonate_2F_Decomposition": "Surface removal of two fluorine atoms from a cyclic carbonate",
    "Surface_Carbonate_CO_2F_Decomposition": "Surface decomposition of a difluorinated cyclic carbonate releasing CO",
    "Surface_Carbonate_CO_Decomposition": "Surface decomposition of a cyclic carbonate releasing CO",
    "Surface_Carbonate_Deposition": "Surface deposition of carbonate from a cyclic carbonate",
    "Surface_Carbonate_F_CO_Decomposition": "Surface decomposition of a fluorinated cyclic carbonate releasing CO",
    "Surface_Dissociation": "Surface dissociation of an adsorbate into two adsorbates",
    "Surface_Dissociation_Beta": "Surface dissociation at the beta position",
    "Surface_Dissociation_Beta_vdW": "Surface dissociation at the beta position of a van der Waals species",
    "Surface_Dissociation_Charge_Separation": "Surface dissociation of a charge-separated bond",
    "Surface_Dissociation_Charge_Single": "Surface dissociation of an uncharged bond in a charge-separated adsorbate",
    "Surface_Dissociation_Double": "Surface dissociation of a double bond",
    "Surface_Dissociation_Double_vdW": "Surface dissociation of a double bond in a van der Waals species",
    "Surface_Dissociation_to_Bidentate": "Surface hydrogen dissociation from a monodentate adsorbate forming a bidentate",
    "Surface_Dissociation_vdW": "Surface dissociation of a van der Waals species",
    "Surface_Dissociation_vdWBidentate": "Surface dissociation of a van der Waals bidentate",
    "Surface_Dissociation_vdWBidentate_Beta": "Surface dissociation at the beta position of a van der Waals bidentate",
    "Surface_Dissociation_vdW_to_vdWBidentate": "Surface dissociation of a van der Waals species to a van der Waals bidentate",
    "Surface_EleyRideal_Addition_Multiple_Bond": "Eley-Rideal addition to a gas-phase multiple bond",
    "Surface_Migration": "Surface migration of the binding site",
    "Surface_Monodentate_to_Bidentate": "Surface conversion of a monodentate adsorbate to a bidentate",
    "Surface_Monodentate_to_vdWBidentate": "Surface conversion of a monodentate adsorbate to a van der Waals bidentate",
    "Surface_Proton_Electron_Reduction_Alpha": "Proton-electron reduction at the surface-bound atom",
    "Surface_Proton_Electron_Reduction_Alpha_vdW": "Proton-electron reduction at the bound atom, forming a van der Waals species",
    "Surface_Proton_Electron_Reduction_Beta": "Proton-electron reduction at the beta atom",
    "Surface_Proton_Electron_Reduction_Beta_Dissociation": "Proton-electron reduction at the beta atom with dissociation",
    "Surface_Proton_Electron_Reduction_Beta_vdW": "Proton-electron reduction at the beta atom of a van der Waals species",
    "Surface_vdW_to_Bidentate": "Surface conversion of a van der Waals adsorbate to a bidentate",
    "XY_Addition_MultipleBond": "Addition of a hydrogen halide or dihalogen across a multiple bond",
    "XY_elimination_hydroxyl": "Decarboxylative elimination of H2, a hydrogen halide or a dihalogen",
    "halocarbene_recombination": "Radical addition to a halocarbene",
    "halocarbene_recombination_double": "Carbene-halocarbene recombination to an alkene",
    "intra_H_migration": "Intramolecular hydrogen migration",
    "intra_NO2_ONO_conversion": "Nitro-nitrite isomerization",
    "intra_OH_migration": "Intramolecular OH migration",
    "intra_halogen_migration": "Intramolecular halogen migration",
    "intra_substitutionCS_cyclization": "Intramolecular homolytic substitution of sulfur at carbon (cyclization)",
    "intra_substitutionCS_isomerization": "Intramolecular homolytic substitution of sulfur at carbon (isomerization)",
    "intra_substitutionS_cyclization": "Intramolecular homolytic substitution at sulfur (cyclization)",
    "intra_substitutionS_isomerization": "Intramolecular homolytic substitution at sulfur (isomerization)",
    "lone_electron_pair_bond": "Lone-pair donation from a trivalent nitrogen to a singlet oxygen atom",
}

#: Families whose recipe does not settle what they do. They are shown as their
#: raw identifier. Empty when every family has a curated name.
UNRESOLVED_FAMILIES: frozenset[str] = frozenset()


def is_unresolved_reaction_family(name: str) -> bool:
    """Whether ``name`` is shown as its raw identifier.

    True when the family is listed in :data:`UNRESOLVED_FAMILIES` or has no
    entry in :data:`REACTION_FAMILY_NAMES`.
    """
    identifier = name.strip()
    return identifier in UNRESOLVED_FAMILIES or identifier not in REACTION_FAMILY_NAMES


def reaction_family_display_name(name: str) -> str:
    """Return the display name for a reaction-family identifier.

    ``H_Abstraction`` -> "Hydrogen abstraction";
    ``Surface_Adsorption_Bidentate`` -> "Bidentate adsorption". An unresolved
    or unknown identifier is returned stripped and otherwise unchanged.

    :param name: the stored family identifier.
    :raises ValueError: if ``name`` is blank.
    """
    identifier = name.strip()
    if not identifier:
        raise ValueError("reaction family name must not be blank.")
    if is_unresolved_reaction_family(identifier):
        return identifier
    return REACTION_FAMILY_NAMES[identifier]

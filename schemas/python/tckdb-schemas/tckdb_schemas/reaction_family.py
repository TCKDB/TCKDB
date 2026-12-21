from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

from pydantic import ValidationError
from pydantic_core import InitErrorDetails

from tckdb_schemas.coded_error import CodedValidationError

#: The families TCKDB defines itself, for reactions no RMG family covers. Every other listed name is RMG's.
TCKDB_REACTION_FAMILIES = frozenset(
    {
        "TCKDB_1,1_H2_elimination",
        "TCKDB_1,2_H2_elimination",
        "TCKDB_1,2_H_shift",
    }
)

CANONICAL_REACTION_FAMILIES = TCKDB_REACTION_FAMILIES | frozenset(
    {
        "1+2_Cycloaddition",
        "1,2-Birad_to_alkene",
        "1,2_Elimination_LiR",
        "1,2_Insertion_CO",
        "1,2_Insertion_carbene",
        "1,2_Intra_Elimination_LiR",
        "1,2_NH3_elimination",
        "1,2_XY_interchange",
        "1,2_shiftC",
        "1,2_shiftS",
        "1,3_Insertion_CO2",
        "1,3_Insertion_ROR",
        "1,3_Insertion_RSR",
        "1,3_NH3_elimination",
        "1,3_sigmatropic_rearrangement",
        "1,4_Cyclic_birad_scission",
        "1,4_Linear_birad_scission",
        "2+2_cycloaddition",
        "6_membered_central_C-C_shift",
        "Baeyer-Villiger_step1_cat",
        "Baeyer-Villiger_step2",
        "Baeyer-Villiger_step2_cat",
        "Bimolec_Hydroperoxide_Decomposition",
        "Birad_R_Recombination",
        "Birad_recombination",
        "Br_Abstraction",
        "CO_Disproportionation",
        "Cation_Addition_MultipleBond",
        "Cation_Addition_MultipleBond_Disprop",
        "Cation_Li_Abstraction",
        "Cation_NO_Ring_Opening",
        "Cation_NO_Substitution",
        "Cation_R_Recombination",
        "Cl_Abstraction",
        "Concerted_Intra_Diels_alder_monocyclic_1,2_shiftH",
        "Cyclic_Ether_Formation",
        "Cyclic_Thioether_Formation",
        "Cyclopentadiene_scission",
        "Diels_alder_addition",
        "Diels_alder_addition_Aromatic",
        "Disproportionation",
        "Disproportionation-Y",
        "F_Abstraction",
        "H2_Loss",
        "HO2_Elimination_from_PeroxyRadical",
        "H_Abstraction",
        "Intra_2+2_cycloaddition_Cd",
        "Intra_5_membered_conjugated_C=C_C=C_addition",
        "Intra_Diels_alder_monocyclic",
        "Intra_Disproportionation",
        "Intra_RH_Add_Endocyclic",
        "Intra_RH_Add_Exocyclic",
        "Intra_R_Add_Endocyclic",
        "Intra_R_Add_ExoTetCyclic",
        "Intra_R_Add_Exo_scission",
        "Intra_R_Add_Exocyclic",
        "Intra_Retro_Diels_alder_bicyclic",
        "Intra_ene_reaction",
        "Ketoenol",
        "Korcek_step1",
        "Korcek_step1_cat",
        "Korcek_step2",
        "Li_Abstraction",
        "Li_Addition_MultipleBond",
        "Li_NO_Ring_Opening",
        "Li_NO_Substitution",
        "Peroxyl_Disproportionation",
        "Peroxyl_Termination",
        "R_Addition_COm",
        "R_Addition_CSm",
        "R_Addition_MultipleBond",
        "R_Addition_MultipleBond_Disprop",
        "R_Recombination",
        "Retroene",
        "Singlet_Carbene_Intra_Disproportionation",
        "Singlet_Val6_to_triplet",
        "SubstitutionS",
        "Substitution_O",
        "Surface_Abstraction",
        "Surface_Abstraction_Beta",
        "Surface_Abstraction_Beta_double_vdW",
        "Surface_Abstraction_Beta_vdW",
        "Surface_Abstraction_Charge_Separation",
        "Surface_Abstraction_Charge_Single",
        "Surface_Abstraction_Single_vdW",
        "Surface_Abstraction_vdW",
        "Surface_Abstraction_vdWBidentate_Beta",
        "Surface_Adsorption_Bidentate",
        "Surface_Adsorption_Dissociative",
        "Surface_Adsorption_Dissociative_Double",
        "Surface_Adsorption_Double",
        "Surface_Adsorption_Single",
        "Surface_Adsorption_vdW",
        "Surface_Bidentate_Dissociation",
        "Surface_Carbonate_2F_Decomposition",
        "Surface_Carbonate_CO_2F_Decomposition",
        "Surface_Carbonate_CO_Decomposition",
        "Surface_Carbonate_Deposition",
        "Surface_Carbonate_F_CO_Decomposition",
        "Surface_Dissociation",
        "Surface_Dissociation_Beta",
        "Surface_Dissociation_Beta_vdW",
        "Surface_Dissociation_Charge_Separation",
        "Surface_Dissociation_Charge_Single",
        "Surface_Dissociation_Double",
        "Surface_Dissociation_Double_vdW",
        "Surface_Dissociation_to_Bidentate",
        "Surface_Dissociation_vdW",
        "Surface_Dissociation_vdWBidentate",
        "Surface_Dissociation_vdWBidentate_Beta",
        "Surface_Dissociation_vdW_to_vdWBidentate",
        "Surface_EleyRideal_Addition_Multiple_Bond",
        "Surface_Migration",
        "Surface_Monodentate_to_Bidentate",
        "Surface_Monodentate_to_vdWBidentate",
        "Surface_Proton_Electron_Reduction_Alpha",
        "Surface_Proton_Electron_Reduction_Alpha_vdW",
        "Surface_Proton_Electron_Reduction_Beta",
        "Surface_Proton_Electron_Reduction_Beta_Dissociation",
        "Surface_Proton_Electron_Reduction_Beta_vdW",
        "Surface_vdW_to_Bidentate",
        "XY_Addition_MultipleBond",
        "XY_elimination_hydroxyl",
        "halocarbene_recombination",
        "halocarbene_recombination_double",
        "intra_H_migration",
        "intra_NO2_ONO_conversion",
        "intra_OH_migration",
        "intra_halogen_migration",
        "intra_substitutionCS_cyclization",
        "intra_substitutionCS_isomerization",
        "intra_substitutionS_cyclization",
        "intra_substitutionS_isomerization",
        "lone_electron_pair_bond",
    }
)


def _reaction_family_key(value: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", unicodedata.normalize("NFKC", value).lower())


def _reaction_family_tokens(value: str) -> frozenset[str]:
    """Lower-case words of a name: split at anything but a letter or digit, and at a lower-to-upper camelCase step."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", unicodedata.normalize("NFKC", value))
    return frozenset(re.sub(r"[^0-9a-z]+", " ", spaced.lower()).split())


_REACTION_FAMILY_BY_KEY = {
    _reaction_family_key(name): name for name in CANONICAL_REACTION_FAMILIES
}
_REACTION_FAMILY_BY_KEY.update(
    {
        _reaction_family_key(
            "Surface_Adsorption_Dissociation_Double"
        ): "Surface_Adsorption_Dissociative_Double",
        _reaction_family_key(
            "Surface_Proton_Reduction_Beta_Dissociation"
        ): "Surface_Proton_Electron_Reduction_Beta_Dissociation",
        _reaction_family_key(
            "Surface_Proton_Reduction_Beta"
        ): "Surface_Proton_Electron_Reduction_Beta",
        _reaction_family_key(
            "Surface_Proton_Reduction_Alpha"
        ): "Surface_Proton_Electron_Reduction_Alpha",
    }
)

_KEYS_BY_REACTION_FAMILY: dict[str, list[str]] = {}
for _key, _name in _REACTION_FAMILY_BY_KEY.items():
    _KEYS_BY_REACTION_FAMILY.setdefault(_name, []).append(_key)
# The abbreviations a family name spells out in words (the same expansions as its display name).
_REACTION_FAMILY_WORDS = {
    "h": "hydrogen",
    "r": "radical",
    "birad": "biradical",
    "f": "fluorine",
    "br": "bromine",
    "cl": "chlorine",
    "li": "lithium",
}
_TOKENS_BY_REACTION_FAMILY = {
    name: words | {_REACTION_FAMILY_WORDS[word] for word in words if word in _REACTION_FAMILY_WORDS}
    for name, words in ((name, _reaction_family_tokens(name)) for name in CANONICAL_REACTION_FAMILIES)
}


def find_canonical_reaction_family(value: str | None) -> str | None:
    """Return the listed family name for a user-provided label, if known."""

    if value is None:
        return None

    normalized = value.strip()
    if not normalized:
        return None

    return _REACTION_FAMILY_BY_KEY.get(_reaction_family_key(normalized))


def normalize_reaction_family(value: str | None) -> str | None:
    """Normalize loose user input to a listed reaction family name."""

    canonical = find_canonical_reaction_family(value)
    if canonical is None and value is not None and value.strip():
        raise ValueError(
            f"Unsupported reaction_family {value!r}. Use a name from TCKDB's list of reaction families."
        )
    return canonical


#: A name whose normalised form matches a listed one at least this closely, and is not listed, is a near match.
REACTION_FAMILY_NEAR_MATCH_RATIO = 0.76
MAX_REACTION_FAMILY_SUGGESTIONS = 3
REACTION_FAMILY_NEAR_MATCH_CODE = "reaction_family_near_match"


def suggest_reaction_families(value: str | None) -> list[str]:
    """Listed family names close to ``value``, best first, at most :data:`MAX_REACTION_FAMILY_SUGGESTIONS`.

    A name is close when :class:`difflib.SequenceMatcher`'s ratio between the normalised forms (the form
    :func:`find_canonical_reaction_family` matches on, so case, spaces, hyphens and underscores never count)
    reaches :data:`REACTION_FAMILY_NEAR_MATCH_RATIO`, for the listed spelling or for an alias of it. A name that
    is listed has no suggestions. Once a name is close to something, the suggestions put first every listed name
    whose words (abbreviations spelled out) include all of the words of ``value``, then order by ratio, then by name.
    """
    if value is None or find_canonical_reaction_family(value) is not None:
        return []
    key = _reaction_family_key(value)
    matcher = SequenceMatcher(None, autojunk=False)
    matcher.set_seq1(key)
    ratios: dict[str, float] = {}
    for candidate_key, name in _REACTION_FAMILY_BY_KEY.items():
        matcher.set_seq2(candidate_key)
        if (
            matcher.real_quick_ratio() < REACTION_FAMILY_NEAR_MATCH_RATIO
            or matcher.quick_ratio() < REACTION_FAMILY_NEAR_MATCH_RATIO
        ):
            continue
        ratio = matcher.ratio()
        if ratio >= REACTION_FAMILY_NEAR_MATCH_RATIO:
            ratios[name] = max(ratios.get(name, 0.0), ratio)
    if not ratios:
        return []
    words = _reaction_family_tokens(value)
    containing = {name for name, listed in _TOKENS_BY_REACTION_FAMILY.items() if words and words <= listed}
    for name in containing - ratios.keys():
        ratios[name] = 0.0
        for candidate_key in _KEYS_BY_REACTION_FAMILY[name]:
            matcher.set_seq2(candidate_key)
            ratios[name] = max(ratios[name], matcher.ratio())
    ranked = sorted(ratios, key=lambda name: (name not in containing, -ratios[name], name))
    return ranked[:MAX_REACTION_FAMILY_SUGGESTIONS]


def check_reaction_family_statement(family: str | None, note: str | None, not_listed: bool) -> None:
    """A family that is not listed needs ``reaction_family_source_note``. A name close to a listed one is refused
    with ``reaction_family_near_match`` unless ``reaction_family_not_listed`` is true. The note and the flag each
    need ``reaction_family``.

    A listed name (or one that normalises to it) is accepted whatever the other two fields say. Any other name is
    depositor text. The near-match refusal is raised as a validation error located at ``reaction_family``.

    :raises ValidationError: carrying :class:`CodedValidationError` ``reaction_family_near_match``.
    :raises ValueError: a note or declaration without a family, or depositor text without a note.
    """
    if family is None:
        if note is not None:
            raise ValueError("reaction_family_source_note requires reaction_family.")
        if not_listed:
            raise ValueError("reaction_family_not_listed requires reaction_family.")
        return
    if find_canonical_reaction_family(family) is not None:
        return
    if not not_listed:
        suggestions = suggest_reaction_families(family)
        if suggestions:
            refusal = CodedValidationError(
                REACTION_FAMILY_NEAR_MATCH_CODE,
                "The reaction family is not in TCKDB's list of reaction families "
                "(GET /api/v1/scientific/meta/reaction-families) but is close to: "
                f"{', '.join(suggestions)}. Use the listed name; if a different family is meant, "
                "set reaction_family_not_listed to true and give reaction_family_source_note.",
                context={"depositor_supplied": {"reaction_family": family}, "suggested_families": suggestions},
                message_prefix=False,
            )
            raise ValidationError.from_exception_data(
                "reaction_family",
                [InitErrorDetails(type="value_error", loc=("reaction_family",), input=None, ctx={"error": refusal})],
            )
    if note is None:
        raise ValueError(
            "reaction_family_source_note is required when reaction_family is not a supported canonical family."
        )

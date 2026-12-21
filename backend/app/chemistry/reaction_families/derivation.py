"""Which reaction families a reaction fits, found by applying each family to the reaction's reactant structures.

For each implemented family and each direction (as written; reversed for a reversible family), every way the family's
reactant templates match the reactant side is enumerated, the family recipe is applied at each, and the family is kept
when the products it builds are the molecules on the other side of the reaction. No atom map is needed. The matching
also assigns every reactant atom a product atom, which is returned as evidence for the match and never as a map.

A candidate is dropped when a forbidden group of the family applies to a reactant or to a product it builds, the way
RMG drops it: a forbidden group applies to a molecule only when its labels are exactly the labels the molecule's atoms
carry from the template.

A family and direction whose recipe could not give the other side (its number of molecules or of unpaired electrons)
is skipped before any matching.

Every enumeration is bounded by a count; a family cut short by a bound and with no match is reported as inconclusive,
never as a non-match.
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Final

from rdkit import Chem, rdBase

from app.chemistry.reaction_families.group_query import (
    CompiledGroup,
    UnsupportedGroup,
    compile_group,
    group_labels,
    matches_with_labels,
)
from app.chemistry.reaction_families.recipe import (
    FragmentKey,
    RecipeInvalid,
    RecipeRefused,
    WorkGraph,
    apply_recipe,
    carbene_radical,
    combine,
    formula_signature,
    fragment_key,
    fragment_mol,
    fragment_structure,
    fragments,
    graph_of,
    keys_match,
)
from app.chemistry.reaction_families.rmg_groups import (
    FamilyDataError,
    Group,
    RecipeAction,
    all_family_names,
    derivable_family_names,
    family_data_version,
    load_family,
    parse_adjacency_list,
    tckdb_family_names,
)
from app.chemistry.reaction_families.structures import Structure

__all__ = [
    "DEFAULT_LIMITS",
    "IMPLEMENTED_FAMILIES",
    "METHOD_VERSION",
    "RMG_IMPLEMENTED_FAMILIES",
    "FamilyOutcome",
    "Limits",
    "ProductMatchResult",
    "derive_by_product_match",
    "family_data_version",
]

#: The RMG families this derivation applies: every family of the RMG data set but those excluded by name
#: (:data:`~app.chemistry.reaction_families.rmg_groups.EXCLUDED_FAMILY_PREFIXES`), which are reported as not checked.
RMG_IMPLEMENTED_FAMILIES: Final[tuple[str, ...]] = derivable_family_names()
#: Every family this derivation applies: the RMG ones and those TCKDB defines.
IMPLEMENTED_FAMILIES: Final[tuple[str, ...]] = tuple(sorted(RMG_IMPLEMENTED_FAMILIES + tckdb_family_names()))

#: Changes whenever the matching or recipe application can give a different answer for the same inputs.
METHOD_VERSION: Final = "7"

ENUMERATION_LIMIT: Final = "enumeration_limit"
AS_WRITTEN: Final = "as_written"
REVERSE: Final = "reverse"


@dataclass(frozen=True)
class Limits:
    """Count bounds on the enumeration."""

    max_embeddings: int = 400  # skeleton matches per reactant and template group
    max_candidates: int = 4000  # recipe applications per family and direction


DEFAULT_LIMITS: Final = Limits()


@dataclass(frozen=True)
class FamilyOutcome:
    family: str
    direction: str
    evidence: str | None = None


@dataclass
class ProductMatchResult:
    matches: list[FamilyOutcome] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    #: family -> why no verdict: ``enumeration_limit`` or ``benzene_bond_change``
    inconclusive: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Variant:
    groups: tuple[Group, ...]
    compiled: tuple[CompiledGroup, ...]


@dataclass(frozen=True)
class _Prepared:
    name: str
    reactant_num: int
    product_num: int
    own_reverse: bool
    reversible: bool
    recipe: tuple[RecipeAction, ...]
    variants: tuple[_Variant, ...]
    forbidden: tuple[CompiledGroup, ...] = ()


#: Families that are their own reverse; RMG labels a product of one the way the reverse reaction's reactant is labelled,
#: so that it can be compared with the forbidden groups, which are written for reactants. Each entry lists the pairs of
#: labels RMG exchanges (``apply_recipe`` in ``rmgpy/data/kinetics/family.py``). intra_H_migration is relabelled too,
#: by a rule that depends on the length of its chain. A family's ``reverseMap`` changes no atom label in RMG and is not
#: applied here.
_PRODUCT_SWAPS: Final[Mapping[str, tuple[tuple[str, str], ...]]] = {
    "1,2_XY_interchange": (("*1", "*4"),),
    "1,2_shiftC": (("*2", "*3"),),
    "6_membered_central_C-C_shift": (("*1", "*3"), ("*4", "*6")),
    "Br_Abstraction": (("*1", "*3"),),
    "Cl_Abstraction": (("*1", "*3"),),
    "F_Abstraction": (("*1", "*3"),),
    "H_Abstraction": (("*1", "*3"),),
    "Intra_R_Add_Exo_scission": (("*1", "*3"),),
    "Intra_ene_reaction": (("*1", "*2"), ("*3", "*5")),
    "intra_halogen_migration": (),  # only a reverseMap: the labels stay
    "intra_substitutionS_isomerization": (("*2", "*3"),),
}


def product_labels(family: str, labels: Mapping[int, str]) -> dict[int, str]:
    """The labels a product of a family that is its own reverse carries, as RMG relabels them."""
    pairs = _PRODUCT_SWAPS.get(family, ())
    swap = {a: b for first, second in pairs for a, b in ((first, second), (second, first))}
    if family == "intra_H_migration":
        swap = {"*1": "*2", "*2": "*1"}
        highest = len(set(labels.values()))
        if highest > 4:
            swap |= {"*4": "*5", "*5": "*4"}
        if highest > 6:
            swap |= {f"*{i}": f"*{6 + highest - i}" for i in range(6, highest + 1)}
    return {atom: swap.get(label, label) for atom, label in labels.items()}


@cache
def _compiled(group: Group) -> CompiledGroup:
    return compile_group(group)


@cache
def prepare_family(name: str) -> _Prepared | str:
    """The family ready to match, or the reason it cannot be (a string)."""
    try:
        family = load_family(name)
    except FamilyDataError:
        return "family_data_unreadable"
    reactant_num = family.reactant_num or len(family.reactant_templates)
    product_num = family.product_num or len(family.product_templates)
    alternatives = family.reactant_alternatives()
    variants: list[_Variant] = []
    try:
        if len(alternatives) == reactant_num:
            for combination in itertools.product(*alternatives):
                variants.append(_Variant(combination, tuple(_compiled(g) for g in combination)))
        elif len(alternatives) == 1:
            for group in alternatives[0]:
                parts = group.components()
                if len(parts) != reactant_num:
                    return "template_shape_not_supported"
                variants.append(_Variant(parts, tuple(_compiled(p) for p in parts)))
        else:
            return "template_shape_not_supported"
    except UnsupportedGroup as error:
        return f"unsupported_group:{error}"
    forbidden: list[CompiledGroup] = []
    for label, text in family.forbidden:
        try:
            if text.startswith("OR{"):
                raise UnsupportedGroup("a union of groups")
            forbidden.append(_compiled(parse_adjacency_list(text)))
        except (FamilyDataError, UnsupportedGroup) as error:
            return f"unsupported_group:forbidden {label}: {error}"
    if forbidden and family.own_reverse and name not in _PRODUCT_SWAPS and name != "intra_H_migration":
        return "product_labels_not_defined"
    return _Prepared(
        name,
        reactant_num,
        product_num,
        family.own_reverse,
        family.reversible,
        family.recipe,
        tuple(variants),
        tuple(forbidden),
    )


def sort_structures(structures: Sequence[Structure]) -> list[Structure]:
    """Participants in a fixed order, so the result does not depend on how the depositor listed them."""
    return sorted(structures, key=lambda s: (_canonical_smiles(s), s.charge, s.multiplicity))


def _canonical_smiles(structure: Structure) -> str:
    with rdBase.BlockLogs():
        return Chem.MolToSmiles(Chem.RemoveHs(structure.mol))


_Accept = Callable[[WorkGraph, list[list[int]]], bool]
_EmbeddingCache = dict[tuple[int, int], tuple[list[dict[int, int]], bool]]


FORBIDDEN: Final = "forbidden"


def _forbids(
    prepared: _Prepared,
    structure: Structure,
    labels: Mapping[int, str],
    limits: Limits,
    cache: _EmbeddingCache | None,
) -> str | None:
    """``forbidden`` when a forbidden group applies to the labelled structure, the limit token when a bound hid a
    possible match, else ``None``. ``cache`` may only hold structures that outlive the call."""
    wanted = frozenset(labels.values())
    limited = False
    for compiled in prepared.forbidden:
        if group_labels(compiled.group) != wanted:
            continue
        key = (id(compiled), id(structure))
        if cache is not None and key in cache:
            embeddings, truncated = cache[key]
        else:
            embeddings, truncated = compiled.embeddings(structure, limits.max_embeddings)
            if cache is not None:
                cache[key] = (embeddings, truncated)
        if matches_with_labels(compiled.group, embeddings, labels):
            return FORBIDDEN
        limited = limited or truncated
    return ENUMERATION_LIMIT if limited else None


def _forbidden_verdict(
    prepared: _Prepared,
    source: Sequence[Structure],
    groups: Sequence[Group],
    chosen: Sequence[Mapping[int, int]],
    result: WorkGraph,
    parts: Sequence[Sequence[int]],
    limits: Limits,
    cache: _EmbeddingCache,
) -> str | None:
    """Whether a forbidden group of the family rules out the built reaction: ``forbidden``, a limit token, or ``None``."""
    if not prepared.forbidden:
        return None
    limited = False
    for structure, group, embedding in zip(source, groups, chosen, strict=True):
        labels = {embedding[atom.index]: atom.label for atom in group.atoms if atom.label}
        verdict = _forbids(prepared, structure, labels, limits, cache)
        if verdict == FORBIDDEN:
            return FORBIDDEN
        limited = limited or verdict is not None
    for part in parts:
        local = {atom: position for position, atom in enumerate(part)}
        labels = {local[atom]: label for label, atoms in result.labels.items() for atom in atoms if atom in local}
        built = fragment_structure(result, part)
        if built is None:
            # No forbidden group was matched: a product that cannot be built is not checked, never a non-match.
            limited = True
            continue
        if prepared.own_reverse:
            labels = product_labels(prepared.name, labels)
        verdict = _forbids(prepared, built, labels, limits, None)
        if verdict == FORBIDDEN:
            return FORBIDDEN
        limited = limited or verdict is not None
    return ENUMERATION_LIMIT if limited else None


def _radical_change(recipe: Sequence[RecipeAction], groups: Sequence[Group]) -> int:
    """The unpaired electrons the recipe adds: each radical action applies to every atom the templates give its label."""
    carriers = Counter(atom.label for group in groups for atom in group.atoms if atom.label)
    signs = {"GAIN_RADICAL": 1, "LOSE_RADICAL": -1}
    return sum(signs[a.kind] * a.amount * carriers[a.first] for a in recipe if a.kind in signs)


def _can_build(prepared: _Prepared, variant: _Variant, source: Sequence[Structure], target: Sequence[Structure]) -> bool:
    """Whether the recipe at this variant could give the target side at all.

    Both acceptance checks need one built molecule per target molecule, ``product_num`` of them, with the same unpaired
    electrons in total, so a variant that fails here has no match to lose. It is only spared the search, and cannot
    then be left inconclusive by it.
    """
    if len(target) != prepared.product_num:
        return False
    unpaired = sum(sum(s.radicals) for s in source) + _radical_change(prepared.recipe, variant.groups)
    return unpaired == sum(sum(s.radicals) for s in target)


def _try_family(
    prepared: _Prepared,
    source: Sequence[Structure],
    target: Sequence[Structure],
    accept: _Accept,
    limits: Limits,
    cache: _EmbeddingCache,
) -> tuple[WorkGraph, list[list[int]]] | str | None:
    """The first (graph, fragments) the family builds from *source* that ``accept`` takes.

    Atoms are numbered in the order of *source* whatever order the reactants are assigned to the templates in, so a
    caller that knows atoms by number (a mapped reaction) can use the result. Returns a limit token when a bound
    stopped the search with no match, and ``None`` when the family does not apply.
    """
    if len(source) != prepared.reactant_num:
        return None
    limit_hit: str | None = None
    candidates = 0
    count = len(source)
    for variant in prepared.variants:
        if not _can_build(prepared, variant, source, target):
            continue
        for order in itertools.permutations(range(count)):
            found: list[list[dict[int, int]]] = [[] for _ in range(count)]  # by source position
            for slot, position in enumerate(order):
                structure = source[position]
                compiled = variant.compiled[slot]
                cache_key = (id(compiled), id(structure))
                if cache_key not in cache:
                    cache[cache_key] = compiled.embeddings(structure, limits.max_embeddings)
                embeddings, truncated = cache[cache_key]
                if truncated:
                    limit_hit = ENUMERATION_LIMIT
                found[position] = embeddings
            if any(not e for e in found):
                continue
            groups = [variant.groups[order.index(position)] for position in range(count)]
            for chosen in itertools.product(*found):
                candidates += 1
                if candidates > limits.max_candidates:
                    return ENUMERATION_LIMIT
                graph = combine(source, groups, chosen)
                try:
                    result = apply_recipe(prepared.recipe, graph)
                except RecipeInvalid:
                    continue
                except RecipeRefused:
                    limit_hit = limit_hit or "benzene_bond_change"
                    continue
                parts = fragments(result)
                if any(carbene_radical(result, part) for part in parts):
                    continue  # refused as RMG's default maximumCarbeneRadicals = 0 refuses a carbene radical
                if len(parts) == prepared.product_num and accept(result, parts):
                    verdict = _forbidden_verdict(prepared, source, groups, chosen, result, parts, limits, cache)
                    if verdict is None:
                        return result, parts
                    if verdict == ENUMERATION_LIMIT:
                        limit_hit = ENUMERATION_LIMIT
    return limit_hit


def structure_graph_key(structure: Structure) -> FragmentKey | None:
    return fragment_key(graph_of(structure), range(structure.size))


def mapped_smiles(graph: WorkGraph, parts: Sequence[Sequence[int]]) -> str | None:
    pieces: list[str] = []
    for part in parts:
        mol = fragment_mol(graph, part, atom_maps=True)
        if mol is None:
            return None
        pieces.append(Chem.MolToSmiles(mol, canonical=True))
    return ".".join(pieces)


def _evidence(source: Sequence[Structure], result: WorkGraph, parts: list[list[int]], direction: str) -> str | None:
    """A mapped reaction SMILES: the applied side with map numbers, the generated side carrying the same numbers."""
    applied = combine(list(source), [Group((), ())] * len(source), [{}] * len(source))
    before = mapped_smiles(applied, fragments(applied))
    after = mapped_smiles(result, parts)
    if before is None or after is None:
        return None
    return f"{before}>>{after}" if direction == AS_WRITTEN else f"{after}>>{before}"


def _bond_pairs(graph: WorkGraph) -> frozenset[tuple[int, int]]:
    return frozenset(graph.bonds)


def derive_by_product_match(
    reactants: Sequence[Structure],
    products: Sequence[Structure],
    *,
    families: Sequence[str] = IMPLEMENTED_FAMILIES,
    limits: Limits = DEFAULT_LIMITS,
    with_evidence: bool = True,
) -> ProductMatchResult:
    """Every implemented family whose recipe turns one side of the reaction into the other."""
    left, right = sort_structures(reactants), sort_structures(products)
    sources = {AS_WRITTEN: (left, right), REVERSE: (right, left)}
    keys = {d: [structure_graph_key(s) for s in other] for d, (_, other) in sources.items()}
    if any(None in k for k in keys.values()):
        return ProductMatchResult(not_checked=sorted(set(all_family_names()) - set(families)))
    targets = {d: [k for k in keys[d] if k is not None] for d in sources}
    formulas = {d: sorted(formula_signature(graph_of(s), range(s.size)) for s in other) for d, (_, other) in sources.items()}

    def accepts(direction: str) -> _Accept:
        def check(graph: WorkGraph, parts: list[list[int]]) -> bool:
            if len(parts) != len(targets[direction]):
                return False
            if sorted(formula_signature(graph, p) for p in parts) != formulas[direction]:
                return False
            built = [fragment_key(graph, p) for p in parts]
            return None not in built and keys_match([k for k in built if k is not None], targets[direction])

        return check

    def record(result: ProductMatchResult, name: str, direction: str, shown: str, source: Sequence[Structure],
               found: tuple[WorkGraph, list[list[int]]]) -> None:
        if not any(m.family == name and m.direction == shown for m in result.matches):
            evidence = _evidence(source, found[0], found[1], direction) if with_evidence else None
            result.matches.append(FamilyOutcome(name, shown, evidence))

    return _run_families(families, sources, accepts, limits, record)


def _run_families(
    families: Sequence[str],
    sources: Mapping[str, tuple[Sequence[Structure], Sequence[Structure]]],
    accepts: Callable[[str], _Accept],
    limits: Limits,
    record: Callable[..., None],
) -> ProductMatchResult:
    result = ProductMatchResult(not_checked=sorted(set(all_family_names()) - set(families)))
    cache: _EmbeddingCache = {}
    for name in sorted(families):
        prepared = prepare_family(name)
        if isinstance(prepared, str):
            result.not_checked.append(name)
            continue
        result.checked.append(name)
        matched = False
        reasons: list[str] = []
        for direction in [AS_WRITTEN] + ([REVERSE] if prepared.reversible else []):
            source, target = sources[direction]
            outcome = _try_family(prepared, source, target, accepts(direction), limits, cache)
            if isinstance(outcome, tuple):
                shown = AS_WRITTEN if (direction == REVERSE and prepared.own_reverse) else direction
                record(result, name, direction, shown, source, outcome)
                matched = True
                if prepared.own_reverse:
                    break
            elif isinstance(outcome, str):
                reasons.append(outcome)
        if not matched and reasons:
            result.inconclusive[name] = sorted(reasons)[0]
    result.not_checked = sorted(set(result.not_checked))
    return result

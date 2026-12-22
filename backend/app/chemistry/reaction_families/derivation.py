"""Which reaction families a reaction fits, found by applying each family to the reaction's reactant structures.

For each implemented family and each direction (as written; reversed for a reversible family), every way the family's
reactant templates match the reactant side is enumerated, the family recipe is applied at each, and the family is kept
when the products it builds are the molecules on the other side of the reaction. The templates are matched on the
resonance forms of each reactant (:mod:`~app.chemistry.reaction_families.forms`). No atom map is needed. The matching
also assigns every reactant atom a product atom, which is returned as evidence for the match and never as a map.

A candidate is dropped when a forbidden group of the family applies to a reactant or to a product it builds, the way
RMG drops it: a forbidden group applies to a molecule only when its labels are exactly the labels the molecule's atoms
carry from the template.

A free electron is no molecule, so no template matches one. A family states how many the forward reaction consumes,
and it is applied in a direction only when the free electrons written on each side agree with that: a family that
consumes one needs exactly one on the side read as its reactants and none on the other, and a family that consumes
none needs none on either side.

A family and direction whose free electrons disagree, or whose recipe could not give the other side (its number of
molecules or of unpaired electrons), is skipped before any matching.

Every enumeration is bounded by a count; a family cut short by a bound and with no match is reported as inconclusive,
never as a non-match.
"""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from typing import Final

from rdkit import Chem, rdBase

from app.chemistry.reaction_families.atom_types import element_numbers
from app.chemistry.reaction_families.forms import Form, FormSet, aromatic_rings, form_key, resonance_readings
from app.chemistry.reaction_families.group_query import (
    CompiledGroup,
    UnsupportedGroup,
    compile_group,
    group_labels,
    matches_with_labels,
)
from app.chemistry.reaction_families.recipe import (
    RecipeInvalid,
    TargetKey,
    WorkGraph,
    apply_recipe,
    benzene_bonds_touched,
    carbene_radical,
    combine,
    fragment_key,
    fragment_mol,
    fragment_structure,
    fragments,
    graph_charge,
    graph_of,
    keys_match,
    skeleton_signature,
    structure_charge_pattern,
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
METHOD_VERSION: Final = "9"

ENUMERATION_LIMIT: Final = "enumeration_limit"
RESONANCE_FORM_LIMIT: Final = "resonance_form_limit"
BENZENE_BOND_CHANGE: Final = "benzene_bond_change"
#: Most Kekule structures tried for the benzene bonds of one template match.
_MAX_KEKULE_CHOICES: Final = 32
AS_WRITTEN: Final = "as_written"
REVERSE: Final = "reverse"


@dataclass(frozen=True)
class Limits:
    """Count bounds on the enumeration."""

    max_embeddings: int = 400  # skeleton matches per reactant and template group
    max_candidates: int = 4000  # recipe applications per family and direction
    max_forms: int = 128  # resonance forms per molecule
    max_total_candidates: int = 40000  # recipe applications per reaction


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
    #: family -> why no verdict: ``enumeration_limit``, ``resonance_form_limit`` or ``benzene_bond_change``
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
    electrons: int = 0  # free electrons the forward reaction releases (negative: consumes)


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
    signs = {"GAIN_CHARGE": 1, "LOSE_CHARGE": -1}
    # The charge the recipe adds to the molecules is that of the electrons it takes up.
    if sum(signs[a.kind] * a.amount for a in family.recipe if a.kind in signs) != family.electrons:
        return "charge_actions_disagree_with_electrons"
    return _Prepared(
        name,
        reactant_num,
        product_num,
        family.own_reverse,
        family.reversible,
        family.recipe,
        tuple(variants),
        tuple(forbidden),
        family.electrons,
    )


def sort_structures(structures: Sequence[Structure]) -> list[Structure]:
    """Participants in a fixed order, so the result does not depend on how the depositor listed them."""
    return sorted(structures, key=lambda s: (_canonical_smiles(s), s.charge, s.multiplicity))


def _canonical_smiles(structure: Structure) -> str:
    with rdBase.BlockLogs():
        return Chem.MolToSmiles(Chem.RemoveHs(structure.mol))


_Check = Callable[[WorkGraph, list[list[int]]], bool]


@dataclass(frozen=True)
class _Accept:
    """What a built graph must be to be the other side of the reaction."""

    connected: _Check  # reads only the bonded pairs, which the labelled atoms alone decide
    matches: _Check  # the whole test, for a graph that passed ``connected``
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
    # No resonance form changes an element, so a template atom whose element is absent matches no form.
    present = {element for s in source for element in s.elements}
    for group in variant.groups:
        for atom in group.atoms:
            elements = element_numbers(atom.atom_types)
            if elements is not None and not elements & present:
                return False
    unpaired = sum(sum(s.radicals) for s in source) + _radical_change(prepared.recipe, variant.groups)
    return unpaired == sum(sum(s.radicals) for s in target)


@dataclass
class _Work:
    """What one derivation remembers across families, and how much of its work bound it has spent."""

    embeddings: _EmbeddingCache = field(default_factory=dict)
    forms: dict[int, FormSet] = field(default_factory=dict)  # by the identity of the structure
    spent: int = 0  # recipe applications over every family and direction
    target_forms: dict[int, frozenset[str]] = field(default_factory=dict)

    def forms_of(self, structure: Structure) -> FormSet:
        key = id(structure)
        if key not in self.forms:
            self.forms[key] = resonance_readings(structure)
        return self.forms[key]


def _source_forms(
    structure: Structure, work: _Work, limits: Limits, merge: bool
) -> tuple[list[Form], bool]:
    """The forms of a reactant to match templates on, and whether a bound cut the list.

    With ``merge``, forms that differ only in atom numbering are listed once. The atom-map route cannot: which
    numbered atom reacts differs between them.
    """
    found = work.forms_of(structure)
    forms = list(found.forms)
    if merge:
        seen: set[str] = set()
        distinct: list[Form] = []
        for form in forms:
            if form.key not in seen:
                seen.add(form.key)
                distinct.append(form)
        forms = distinct
    return forms[: limits.max_forms], found.capped or len(forms) > limits.max_forms


def _combinations(forms: Sequence[Sequence[Form]], reversible: bool) -> Iterator[tuple[Form, ...]]:
    """Every choice of one form per reactant: all reactive first, then, for a reversible family, the others."""
    reactive = [[f for f in mine if f.reactive] for mine in forms]
    yield from itertools.product(*reactive)
    if reversible:
        yield from (c for c in itertools.product(*forms) if not all(f.reactive for f in c))


def _kekule_graphs(
    prepared: _Prepared, chosen_forms: Sequence[Form], groups: Sequence[Group], chosen: Sequence[Mapping[int, int]]
) -> tuple[list[WorkGraph], bool, bool]:
    """The reactant graph, or where the recipe names a benzene bond, one per Kekule structure its ring can be drawn with.

    The flags say that a benzene bond is named, and that not every Kekule structure is listed.
    """
    graph = combine([f.structure for f in chosen_forms], groups, chosen)
    touched = benzene_bonds_touched(prepared.recipe, graph)
    if not touched:
        return [graph], False, False
    offsets = graph.offsets
    options = []
    for offset, form in zip(offsets, chosen_forms, strict=True):
        mine = any(offset <= a < offset + form.structure.size for pair in touched for a in pair)
        options.append(
            [replace(form.structure, bonds=bonds) for bonds in form.kekule] if mine else [form.structure]
        )
    choices = list(itertools.islice(itertools.product(*options), _MAX_KEKULE_CHOICES + 1))
    graphs = [combine(list(choice), groups, chosen) for choice in choices[:_MAX_KEKULE_CHOICES]]
    return graphs, True, len(choices) > _MAX_KEKULE_CHOICES


def _bonds_named_without_benzene(
    before: WorkGraph, groups: Sequence[Group], chosen: Sequence[Mapping[int, int]]
) -> set[tuple[int, int]]:
    """The bonds of the reactant graph that a template names and does not let be a benzene bond."""
    named: set[tuple[int, int]] = set()
    for offset, group, embedding in zip(before.offsets, groups, chosen, strict=True):
        for bond in group.bonds:
            if "B" not in bond.orders:
                first, second = offset + embedding[bond.first], offset + embedding[bond.second]
                named.add((min(first, second), max(first, second)))
    return named & set(before.bonds)


def _reads_a_benzene_ring_as_drawn(
    before: WorkGraph, result: WorkGraph, forms: Sequence[Form], named: set[tuple[int, int]]
) -> bool:
    """Whether a match on a form the aromaticity filter removed depends on the drawing of a benzene ring.

    It does where a template names a bond of such a ring, the recipe leaves that bond as it is, and the template does
    not let it be a benzene bond: RMG-Py reads the ring with benzene bonds, on which the template does not match.
    """
    kept = {pair for pair in named if result.bonds.get(pair) == before.bonds[pair]}
    return bool(kept) and any(
        kept & {(low + offset, high + offset) for low, high in ring}
        for offset, form in zip(before.offsets, forms, strict=True)
        for ring in aromatic_rings(form.structure)
    )


def _drawn_as_target(
    before: WorkGraph, result: WorkGraph, parts: Sequence[Sequence[int]], target: Sequence[Structure], work: _Work
) -> bool:
    """Whether every product, drawn as the recipe left it, is a form RMG reacts of a molecule on the other side.

    This stands in for RMG matching its reverse template on that molecule. Benzene rings are read only where the
    recipe changed no bond.
    """
    wanted: set[str] = set()
    for structure in target:
        if id(structure) not in work.target_forms:
            work.target_forms[id(structure)] = frozenset(f.key for f in work.forms_of(structure).forms if f.reactive)
        wanted |= work.target_forms[id(structure)]
    changed = {pair for pair, order in result.bonds.items() if before.bonds.get(pair) != order}
    for part in parts:
        built = fragment_structure(result, part)
        if built is None:
            return False
        local = {atom: position for position, atom in enumerate(part)}
        edited = {(local[a], local[b]) for a, b in changed if a in local}
        aromatic = built.benzene.union(*(ring for ring in aromatic_rings(built) if not ring & edited))
        if not any(
            form_key(built.elements, built.bonds, benzene, built.radicals, built.lone_pairs) in wanted
            for benzene in (aromatic, built.benzene)
        ):
            return False
    return True


def _try_family(
    prepared: _Prepared,
    source: Sequence[Structure],
    target: Sequence[Structure],
    accept: _Accept,
    limits: Limits,
    work: _Work,
    merge: bool,
) -> tuple[WorkGraph, list[list[int]], list[Structure]] | str | None:
    """The first (graph, fragments, reactant forms) the family builds from *source* that ``accept`` takes.

    Templates are matched on every resonance form of each reactant. Atoms are numbered in the order of *source*
    whatever order the reactants are assigned to the templates in, so a caller that knows atoms by number (a mapped
    reaction) can use the result. Returns a limit token when a bound stopped the search with no match, and ``None``
    when the family does not apply.
    """
    if len(source) != prepared.reactant_num:
        return None
    variants = [v for v in prepared.variants if _can_build(prepared, v, source, target)]
    if not variants:
        return None
    if work.spent >= limits.max_total_candidates:
        return RESONANCE_FORM_LIMIT
    limit_hit: str | None = None
    candidates = 0
    count = len(source)
    forms: list[list[Form]] = []
    capped = False
    for structure in source:
        mine, cut = _source_forms(structure, work, limits, merge)
        forms.append(mine)
        capped = capped or cut
    if capped:
        limit_hit = RESONANCE_FORM_LIMIT
    #: labelled atoms whose products are not bonded as the other side is, whatever form they are read on
    hopeless: set[tuple[tuple[str, tuple[int, ...]], ...]] = set()
    for combination in _combinations(forms, prepared.reversible):
        reactive = all(f.reactive for f in combination)
        for variant in variants:
            for order in itertools.permutations(range(count)):
                found: list[list[dict[int, int]]] = [[] for _ in range(count)]  # by source position
                for slot, position in enumerate(order):
                    structure = combination[position].structure
                    compiled = variant.compiled[slot]
                    cache_key = (id(compiled), id(structure))
                    if cache_key not in work.embeddings:
                        work.embeddings[cache_key] = compiled.embeddings(structure, limits.max_embeddings)
                    embeddings, truncated = work.embeddings[cache_key]
                    if truncated:
                        limit_hit = ENUMERATION_LIMIT
                    found[position] = embeddings
                    if not embeddings:
                        break
                if any(not e for e in found):
                    continue
                groups = [variant.groups[order.index(position)] for position in range(count)]
                for chosen in itertools.product(*found):
                    graphs, on_benzene, short = _kekule_graphs(prepared, combination, groups, chosen)
                    if short:
                        limit_hit = RESONANCE_FORM_LIMIT
                    applied = False
                    for graph in graphs:
                        candidates += 1
                        work.spent += 1
                        if candidates > limits.max_candidates:
                            return ENUMERATION_LIMIT
                        if work.spent > limits.max_total_candidates:
                            return RESONANCE_FORM_LIMIT
                        placed = tuple(sorted((label, tuple(atoms)) for label, atoms in graph.labels.items()))
                        if placed in hopeless:
                            continue
                        try:
                            result = apply_recipe(prepared.recipe, graph)
                        except RecipeInvalid:
                            continue
                        if on_benzene and any(result.bonds.get(p, 0) > 2 for p in graph.benzene):
                            continue  # a triple bond cannot take a benzene bond's place
                        applied = True
                        parts = fragments(result)
                        if len(parts) != prepared.product_num or not accept.connected(result, parts):
                            hopeless.add(placed)
                            continue
                        if any(carbene_radical(result, part) for part in parts):
                            continue  # refused as RMG's default maximumCarbeneRadicals = 0 refuses a carbene radical
                        if not accept.matches(result, parts):
                            continue
                        if prepared.electrons and graph_charge(result) != (
                            sum(s.charge for s in source) + prepared.electrons
                        ):
                            continue  # the charge balance, the electrons included, as RMG checks it
                        if not reactive and (
                            _reads_a_benzene_ring_as_drawn(
                                graph, result, combination, _bonds_named_without_benzene(graph, groups, chosen)
                            )
                            or not _drawn_as_target(graph, result, parts, target, work)
                        ):
                            continue
                        structures = [f.structure for f in combination]
                        verdict = _forbidden_verdict(
                            prepared, structures, groups, chosen, result, parts, limits, work.embeddings
                        )
                        if verdict is None:
                            return result, parts, structures
                        if verdict == ENUMERATION_LIMIT:
                            limit_hit = ENUMERATION_LIMIT
                    if on_benzene and not applied and capped:
                        limit_hit = BENZENE_BOND_CHANGE
    return limit_hit


def target_key(structure: Structure) -> TargetKey | None:
    """What a built fragment must equal to be ``structure``, whichever way it is drawn."""
    stored = fragment_key(graph_of(structure), range(structure.size))
    if stored is None:
        return None

    def reactive_patterns() -> Iterator[tuple[tuple[int, int], ...]]:
        for form in resonance_readings(structure).forms:
            if form.reactive:
                yield structure_charge_pattern(form.structure)

    return TargetKey(stored, reactive_patterns)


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
    electrons: tuple[int, int] = (0, 0),
) -> ProductMatchResult:
    """Every implemented family whose recipe turns one side of the reaction into the other.

    ``electrons`` counts the free electrons written on the reactant side and on the product side. The evidence leaves
    them out: they have no atoms.
    """
    left, right = sort_structures(reactants), sort_structures(products)
    sources = {AS_WRITTEN: (left, right), REVERSE: (right, left)}
    keys = {d: [target_key(s) for s in other] for d, (_, other) in sources.items()}
    if any(None in k for k in keys.values()):
        return ProductMatchResult(not_checked=sorted(set(all_family_names()) - set(families)))
    targets = {d: [k for k in keys[d] if k is not None] for d in sources}

    skeletons = {
        d: sorted(skeleton_signature(graph_of(s), range(s.size)) for s in other) for d, (_, other) in sources.items()
    }
    radicals = {d: sorted(sum(s.radicals) for s in other) for d, (_, other) in sources.items()}

    def accepts(direction: str) -> _Accept:
        #: whether a bonded graph has the skeletons of the other side; the same graph is built from many forms
        fits: dict[frozenset[tuple[int, int]], bool] = {}

        def connected(graph: WorkGraph, parts: list[list[int]]) -> bool:
            if len(parts) != len(targets[direction]):
                return False
            edges = frozenset(graph.bonds)
            if edges not in fits:
                fits[edges] = sorted(skeleton_signature(graph, p) for p in parts) == skeletons[direction]
            return fits[edges]

        def check(graph: WorkGraph, parts: list[list[int]]) -> bool:
            if sorted(sum(graph.radicals[a] for a in p) for p in parts) != radicals[direction]:
                return False
            built = [fragment_key(graph, p) for p in parts]
            return None not in built and keys_match([k for k in built if k is not None], targets[direction])

        return _Accept(connected, check)

    def record(result: ProductMatchResult, name: str, direction: str, shown: str, source: Sequence[Structure],
               found: tuple[WorkGraph, list[list[int]]]) -> None:
        if not any(m.family == name and m.direction == shown for m in result.matches):
            evidence = _evidence(source, found[0], found[1], direction) if with_evidence else None
            result.matches.append(FamilyOutcome(name, shown, evidence))

    return _run_families(families, sources, accepts, limits, record, merge=True, electrons=electrons)


def _run_families(
    families: Sequence[str],
    sources: Mapping[str, tuple[Sequence[Structure], Sequence[Structure]]],
    accepts: Callable[[str], _Accept],
    limits: Limits,
    record: Callable[..., None],
    *,
    merge: bool,
    electrons: tuple[int, int],
) -> ProductMatchResult:
    on_sides = {AS_WRITTEN: electrons, REVERSE: (electrons[1], electrons[0])}
    result = ProductMatchResult(not_checked=sorted(set(all_family_names()) - set(families)))
    work = _Work()
    for name in sorted(families):
        prepared = prepare_family(name)
        if isinstance(prepared, str):
            result.not_checked.append(name)
            continue
        result.checked.append(name)
        matched = False
        reasons: list[str] = []
        for direction in [AS_WRITTEN] + ([REVERSE] if prepared.reversible else []):
            if on_sides[direction] != (max(0, -prepared.electrons), max(0, prepared.electrons)):
                continue
            source, target = sources[direction]
            outcome = _try_family(prepared, source, target, accepts(direction), limits, work, merge)
            if isinstance(outcome, tuple):
                shown = AS_WRITTEN if (direction == REVERSE and prepared.own_reverse) else direction
                record(result, name, direction, shown, outcome[2], outcome[:2])
                matched = True
                if prepared.own_reverse:
                    break
            elif isinstance(outcome, str):
                reasons.append(outcome)
        if not matched and reasons:
            result.inconclusive[name] = sorted(reasons)[0]
    result.not_checked = sorted(set(result.not_checked))
    return result

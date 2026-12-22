"""Reader for the reaction-family ``groups.py`` files, kept as data.

A ``groups.py`` file is Python source, but it is never imported or run here. It is parsed with :mod:`ast`; only the
top-level ``template``, ``recipe``, ``entry`` and ``forbidden`` calls and the ``reversible``, ``reactantNum``,
``productNum``, ``electrons`` and ``allowChargedSpecies`` assignments are read, and only their literal arguments. An
argument that is not a literal raises :class:`FamilyDataError`.

What is read is the part that decides which reactants a family accepts and what it does to them: the reactant
templates (adjacency-list graphs, possibly ``OR{...}`` unions of other entries), the recipe (bond, radical, lone-pair
and charge changes of starred atoms), the number of free electrons the reaction consumes or releases, and the forbidden
groups, which rule out reactants and products the family
must not produce. The kinetics trees below the templates are not needed to decide membership.

The files come from two sources, each with its own folder and manifest: the RMG-database families, and the families
TCKDB defines itself in the same form (names prefixed ``TCKDB_``). A family's origin is the manifest that holds its
name; no name is in both.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Final

DATA_DIR = Path(__file__).resolve().parents[3] / "data" / "rmg_kinetics_families"
TCKDB_DATA_DIR = DATA_DIR.parent / "tckdb_reaction_families"

ORIGIN_RMG: Final = "rmg"
ORIGIN_TCKDB: Final = "tckdb"
TCKDB_PREFIX: Final = "TCKDB_"

#: Families of the data set the derivation does not apply, by name prefix, each with the reason. Every other family
#: of the manifest is derived.
EXCLUDED_FAMILY_PREFIXES: Final[Mapping[str, str]] = {
    "Surface_": "a species on a surface site cannot be stored",
}

BOND_ORDER_TOKENS = ("S", "D", "T", "Q", "B", "vdW")
BOND_ACTIONS = ("FORM_BOND", "BREAK_BOND", "CHANGE_BOND")
ATOM_ACTIONS = ("GAIN_RADICAL", "LOSE_RADICAL", "GAIN_PAIR", "LOSE_PAIR", "GAIN_CHARGE", "LOSE_CHARGE")


class FamilyDataError(ValueError):
    """A family file does not have the expected shape, or does not match the manifest."""


@dataclass(frozen=True)
class GroupAtom:
    index: int
    label: str
    atom_types: frozenset[str]
    radicals: frozenset[int] | None  # None: any number (``ux``)
    lone_pairs: frozenset[int] | None
    charges: frozenset[int] | None
    ring: frozenset[int] | None  # 0: not in a ring, 1: in a ring


@dataclass(frozen=True)
class GroupBond:
    first: int
    second: int
    orders: frozenset[str]


@dataclass(frozen=True)
class Group:
    atoms: tuple[GroupAtom, ...]
    bonds: tuple[GroupBond, ...]
    multiplicity: frozenset[int] | None = None

    def components(self) -> tuple[Group, ...]:
        """The connected pieces, in order of their lowest atom index."""
        neighbours: dict[int, set[int]] = {a.index: set() for a in self.atoms}
        for bond in self.bonds:
            neighbours[bond.first].add(bond.second)
            neighbours[bond.second].add(bond.first)
        seen: set[int] = set()
        pieces: list[Group] = []
        for atom in self.atoms:
            if atom.index in seen:
                continue
            stack, members = [atom.index], set()
            while stack:
                current = stack.pop()
                if current in members:
                    continue
                members.add(current)
                stack.extend(neighbours[current] - members)
            seen |= members
            pieces.append(
                Group(
                    atoms=tuple(a for a in self.atoms if a.index in members),
                    bonds=tuple(b for b in self.bonds if b.first in members),
                    multiplicity=self.multiplicity,
                )
            )
        return tuple(pieces)


@dataclass(frozen=True)
class RecipeAction:
    kind: str
    first: str
    second: str | None
    amount: int  # bond order for FORM/BREAK, change for CHANGE_BOND, count for atom actions


@dataclass(frozen=True)
class Entry:
    label: str
    group: Group | None  # None for an OR entry
    union: tuple[str, ...]  # member labels of an OR entry


@dataclass(frozen=True)
class FamilyDefinition:
    name: str
    reactant_templates: tuple[str, ...]
    product_templates: tuple[str, ...]
    own_reverse: bool
    reversible: bool
    reactant_num: int | None
    product_num: int | None
    recipe: tuple[RecipeAction, ...]
    entries: Mapping[str, Entry] = field(repr=False)
    #: ``(label, adjacency-list text)`` of each forbidden group, unparsed: a group the matcher cannot read must not
    #: stop the rest of the family from loading
    forbidden: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    #: free electrons the forward reaction releases (negative: consumes); none of them is a template reactant
    electrons: int = 0
    allow_charged_species: bool = False

    def reactant_alternatives(self) -> tuple[tuple[Group, ...], ...]:
        """For each reactant template, every plain group it can stand for (OR entries expanded, in file order)."""
        return tuple(self._leaves(label) for label in self.reactant_templates)

    def _leaves(self, label: str) -> tuple[Group, ...]:
        found: list[Group] = []
        seen: set[str] = set()

        def walk(name: str) -> None:
            if name in seen:
                return
            seen.add(name)
            entry = self.entries.get(name)
            if entry is None:
                raise FamilyDataError(f"{self.name}: template names an entry that is not defined: {name}")
            if entry.group is not None:
                found.append(entry.group)
            for member in entry.union:
                walk(member)

        walk(label)
        return tuple(found)


_ATOM_LINE = re.compile(r"^(\d+)\s+(?:(\*\d*)\s+)?(\[[^\]]*\]|[^\s\[\]{}]+)\s*(.*)$")
_BOND = re.compile(r"\{(\d+),\s*(\[[^\]]*\]|[A-Za-z]+)\}")
_SET_TOKEN = re.compile(r"(?<![^\s,])([upcr])(x|\[[^\]]*\]|[+-]?\d+)(?![^\s,])")


def _int_set(text: str) -> frozenset[int] | None:
    if text == "x":
        return None
    inner = text[1:-1] if text.startswith("[") else text
    return frozenset(int(part) for part in inner.split(",") if part.strip())


def _atom_types(text: str) -> frozenset[str]:
    inner = text[1:-1] if text.startswith("[") else text
    return frozenset(part.strip() for part in inner.split(",") if part.strip())


def parse_adjacency_list(text: str) -> Group:
    """An RMG group adjacency list as a :class:`Group`."""
    atoms: list[GroupAtom] = []
    bonds: list[GroupBond] = []
    multiplicity: frozenset[int] | None = None
    listed: set[tuple[int, int]] = set()
    for raw in text.strip().splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("multiplicity"):
            multiplicity = frozenset(int(p) for p in re.findall(r"-?\d+", line))
            continue
        match = _ATOM_LINE.match(line)
        if match is None:
            raise FamilyDataError(f"unreadable adjacency-list line: {line!r}")
        index, label, types, rest = int(match[1]), match[2] or "", match[3], match[4]
        head = _BOND.sub("", rest)
        fields: dict[str, frozenset[int] | None] = {"u": None, "p": None, "c": None, "r": None}
        for parsed in _SET_TOKEN.finditer(head):
            fields[parsed[1]] = _int_set(parsed[2])
        if _SET_TOKEN.sub("", head).replace(",", "").strip():
            raise FamilyDataError(f"unreadable atom properties in line: {line!r}")
        atoms.append(
            GroupAtom(
                index=index,
                label=label,
                atom_types=_atom_types(types),
                radicals=fields["u"],
                lone_pairs=fields["p"],
                charges=fields["c"],
                ring=fields["r"],
            )
        )
        for neighbour, orders in _BOND.findall(rest):
            order_set = frozenset(part.strip() for part in orders.strip("[]").split(","))
            unknown = order_set - set(BOND_ORDER_TOKENS)
            if unknown:
                raise FamilyDataError(f"unknown bond order {sorted(unknown)} in line: {line!r}")
            pair = (min(index, int(neighbour)), max(index, int(neighbour)))
            if pair not in listed:
                listed.add(pair)
                bonds.append(GroupBond(pair[0], pair[1], frozenset(order_set)))
    known = {a.index for a in atoms}
    for bond in bonds:
        if bond.second not in known:
            raise FamilyDataError("bond to an atom that is not in the group")
    return Group(atoms=tuple(atoms), bonds=tuple(bonds), multiplicity=multiplicity)


def _literal(node: ast.AST, what: str) -> object:
    try:
        return ast.literal_eval(node)
    except ValueError as error:
        raise FamilyDataError(f"{what} is not a literal") from error


def _call_kwargs(call: ast.Call) -> dict[str, ast.AST]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}


def _parse_action(raw: object) -> RecipeAction:
    if not isinstance(raw, list) or not raw or not isinstance(raw[0], str):
        raise FamilyDataError(f"recipe action is not a list: {raw!r}")
    kind = raw[0]
    if kind in BOND_ACTIONS and len(raw) == 4:
        return RecipeAction(kind, str(raw[1]), str(raw[3]), int(raw[2]))
    if kind in ATOM_ACTIONS and len(raw) == 3:
        return RecipeAction(kind, str(raw[1]), None, int(raw[2]))
    raise FamilyDataError(f"unknown recipe action: {raw!r}")


def parse_family(name: str, source: str) -> FamilyDefinition:
    """Read one ``groups.py`` text. The source is parsed, never executed."""
    try:
        with warnings.catch_warnings():
            # Some files carry backslashes in prose strings; they are read as text, never as escapes.
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(source)
    except SyntaxError as error:
        raise FamilyDataError(f"{name}: not parseable") from error
    template: dict[str, object] = {}
    scalars: dict[str, object] = {}
    recipe: list[RecipeAction] = []
    entries: dict[str, Entry] = {}
    forbidden: list[tuple[str, str]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in ("reversible", "reactantNum", "productNum", "electrons", "allowChargedSpecies"):
                scalars[key] = _literal(node.value, f"{name}: {key}")
            continue
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)):
            continue
        call, func = node.value, node.value.func.id
        kwargs = _call_kwargs(call)
        if func == "template":
            template = {key: _literal(value, f"{name}: template {key}") for key, value in kwargs.items()}
        elif func == "recipe":
            actions = _literal(kwargs["actions"], f"{name}: recipe")
            if not isinstance(actions, list):
                raise FamilyDataError(f"{name}: recipe actions are not a list")
            recipe = [_parse_action(action) for action in actions]
        elif func == "forbidden":
            forbidden_label = _literal(kwargs["label"], f"{name}: forbidden label")
            forbidden_text = _literal(kwargs["group"], f"{name}: forbidden {forbidden_label} group")
            if not isinstance(forbidden_label, str) or not isinstance(forbidden_text, str):
                raise FamilyDataError(f"{name}: forbidden label or group is not text")
            forbidden.append((forbidden_label, forbidden_text.strip()))
        elif func == "entry":
            label = _literal(kwargs["label"], f"{name}: entry label")
            group_text = _literal(kwargs["group"], f"{name}: entry {label} group")
            if not isinstance(label, str) or not isinstance(group_text, str):
                raise FamilyDataError(f"{name}: entry label or group is not text")
            stripped = group_text.strip()
            if stripped.startswith("OR{"):
                members = tuple(part.strip() for part in stripped[3:-1].split(",") if part.strip())
                entries[label] = Entry(label, None, members)
            else:
                entries[label] = Entry(label, parse_adjacency_list(stripped), ())
    reactants = template.get("reactants")
    products = template.get("products")
    if not isinstance(reactants, list) or not isinstance(products, list):
        raise FamilyDataError(f"{name}: no reactant/product template")
    reactant_num, product_num = scalars.get("reactantNum"), scalars.get("productNum")
    electrons = scalars.get("electrons", 0)
    if type(electrons) is not int:
        raise FamilyDataError(f"{name}: electrons is not an integer")
    return FamilyDefinition(
        name=name,
        reactant_templates=tuple(str(r) for r in reactants),
        product_templates=tuple(str(p) for p in products),
        own_reverse=bool(template.get("ownReverse", False)),
        reversible=bool(scalars.get("reversible", True)),
        reactant_num=int(reactant_num) if isinstance(reactant_num, int) else None,
        product_num=int(product_num) if isinstance(product_num, int) else None,
        recipe=tuple(recipe),
        entries=entries,
        forbidden=tuple(forbidden),
        electrons=electrons,
        allow_charged_species=bool(scalars.get("allowChargedSpecies", False)),
    )


@cache
def manifest() -> dict[str, Any]:
    return json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))


@cache
def tckdb_manifest() -> dict[str, Any]:
    data = json.loads((TCKDB_DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    bad = sorted(n for n in data["sha256"] if not n.startswith(TCKDB_PREFIX) or n in manifest()["sha256"])
    if bad:
        raise FamilyDataError(f"TCKDB family names must start with {TCKDB_PREFIX} and not be RMG names: {bad}")
    return data


def tckdb_family_names() -> tuple[str, ...]:
    return tuple(sorted(tckdb_manifest()["sha256"]))


def tckdb_family_digest() -> str:
    """One digest over the version and the file digests of the TCKDB definitions."""
    data = tckdb_manifest()
    payload = json.dumps([data["version"], sorted(data["sha256"].items())], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def family_origin(name: str) -> str | None:
    """:data:`ORIGIN_RMG` or :data:`ORIGIN_TCKDB`, or ``None`` for a name neither manifest holds."""
    if name in tckdb_manifest()["sha256"]:
        return ORIGIN_TCKDB
    return ORIGIN_RMG if name in manifest()["sha256"] else None


def family_data_version() -> str:
    """The source release and commit of the family files, as one string."""
    data = manifest()
    return f"{data['source']} {data['release_tag']} ({str(data['release_commit'])[:12]})"


def family_names() -> tuple[str, ...]:
    """The families of the RMG data set."""
    return tuple(sorted(manifest()["sha256"]))


def all_family_names() -> tuple[str, ...]:
    """The families of both sources."""
    return tuple(sorted(family_names() + tckdb_family_names()))


def derivable_family_names() -> tuple[str, ...]:
    """The families of the RMG data set the derivation applies: all but those of :data:`EXCLUDED_FAMILY_PREFIXES`."""
    return tuple(n for n in family_names() if not n.startswith(tuple(EXCLUDED_FAMILY_PREFIXES)))


@cache
def load_family(name: str) -> FamilyDefinition:
    """Read one family of either source, checking the file against that source's manifest first."""
    if family_origin(name) == ORIGIN_TCKDB:
        directory, expected = TCKDB_DATA_DIR, tckdb_manifest()["sha256"][name]
    else:
        directory, expected = DATA_DIR, manifest()["sha256"].get(name)
    if expected is None:
        raise FamilyDataError(f"{name}: not in the manifest")
    raw = (directory / "families" / name / "groups.py").read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise FamilyDataError(f"{name}: the file does not match the manifest")
    return parse_family(name, raw.decode("utf-8"))

"""Data step that re-reads the stereo of every live species entry on its species' union stereo frame.

An entry's stereo is read against its species' stored drawing and the partial double bonds of that drawing's connected
resonance set (:mod:`app.chemistry.stereo_union`), in the frame's canonical atom order. Every live entry is read again
from its stored marks and geometries, and a changed descriptor is written; a species whose derived stereo kind changes
gets the new kind. The plan is SELECT only; the step stops, with the public refs, on a contradiction between an entry's
geometries and marks, on a stated letter (compared element by element) the re-read does not keep, and on entries that
would then share a key.
"""

from __future__ import annotations

import dataclasses
from collections import defaultdict
from dataclasses import dataclass, field

from rdkit import Chem
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.chemistry import stereo, stereo_union
from app.chemistry.species import (
    classify_stereo_kind,
    drawn_identity_mol_from_smiles,
    identity_mol_from_smiles,
    species_stereo_kinds,
    strip_isotopes,
)
from app.services.identity_merge import BlockedMerge, MergeReport, _Catalogue, _entry_geometries, _Repairs

_REASON = (
    "Stereo of species entries is read again on their species' union stereo frame ({revision}). "
    "Rewrites {columns}; no measured, computed or declared scientific value changes."
)
_COLUMNS = ["stereo_descriptor", "stereo_resolution", "stereo_smiles", "stereo_label"]


@dataclass(frozen=True)
class EntryChange:
    id: int
    public_ref: str
    species_id: int
    old_descriptor: str | None
    descriptor: str | None
    resolution: str | None
    stereo_smiles: str | None
    label: str | None


@dataclass(frozen=True)
class KindChange:
    """A species whose derived stereo kind changes with its frame."""

    id: int
    public_ref: str
    old_kind: str
    kind: str


@dataclass
class UnionStereoPlan:
    examined: int = 0
    changes: list[EntryChange] = field(default_factory=list)
    kind_changes: list[KindChange] = field(default_factory=list)
    #: Why the step stops: one line per entry or group of entries.
    stops: list[str] = field(default_factory=list)


def _is_letter(token: str) -> bool:
    return token not in ("", stereo.UNKNOWN, stereo.NOT_STEREOGENIC)


def _lost_letters(
    deposit: Chem.Mol, drawing: str, old: str | None, entry: stereo_union.EntryFrame, new: str | None
) -> list[str]:
    """The stated letters of ``old``, read on ``drawing``, that ``new`` does not keep on the same element.

    The old elements are found on ``deposit`` redrawn as ``drawing`` and ordered as the previous reading ordered them;
    a letter is kept when the element with the same atoms has a letter in ``new``. Tied elements may have been stored in
    any order an automorphism gives, so the least lossy of those orders counts.
    """

    tokens = old.split(",") if old else []
    if not any(_is_letter(t) for t in tokens):
        return []
    anchor = drawn_identity_mol_from_smiles(drawing, stored=True)
    to_anchor, _capped = stereo_union._match_anchor(deposit, anchor)
    redrawn = None if to_anchor is None else stereo_union._apply_anchor(deposit, anchor, to_anchor)
    if redrawn is None:
        return [f"{old!r} (its drawing {drawing!r} does not fit the entry)"]
    frame = stereo.frame_from_mol(redrawn)
    elements = tuple(sorted(frame.elements, key=lambda e: (e.key, e.atoms)))
    if len(elements) != len(tokens):
        return [f"{old!r} (its drawing {drawing!r} has {len(elements)} elements)"]
    frame = dataclasses.replace(frame, elements=elements, cache={})
    new_tokens = new.split(",") if new else []
    # ``new`` is the orbit minimum, so its letters may sit on any symmetry image of the elements read.
    images = (
        [stereo.permute_tokens(new_tokens, s) for s in stereo.element_symmetries(entry.frame)] if new_tokens else [()]
    )
    sites = [frozenset(frame.marked_index[a] for a in e.atoms) for e in elements]
    best: list[str] | None = None
    for image in images:
        kept = {frozenset(entry.deposit_atoms(e)): _is_letter(t) for e, t in zip(entry.elements, image, strict=bool(image))}
        for perm in stereo.element_permutations(frame):
            lost = [
                f"{tokens[perm[i]]!r} on atoms {sorted(site)}"
                for i, site in enumerate(sites)
                if _is_letter(tokens[perm[i]]) and not kept.get(site, False)
            ]
            if best is None or len(lost) < len(best):
                best = lost
    return best or []


def plan_union_stereo(session: Session) -> UnionStereoPlan:
    """The entries whose stereo changes, the species whose kind changes, and what stops the step. SELECT only."""

    plan = UnionStereoPlan()
    has_frame = bool(
        session.execute(
            text(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
                "AND table_name = 'species_entry' AND column_name = 'stereo_frame_smiles'"
            )
        ).first()
    )
    frame_column = "e.stereo_frame_smiles" if has_frame else "NULL::text AS stereo_frame_smiles"
    species_rows = session.execute(
        text(
            "SELECT id, public_ref, smiles, multiplicity, stereo_kind::text AS stereo_kind FROM species WHERE kind::text = 'molecule' "
            "AND merged_into_species_id IS NULL ORDER BY id"
        )
    ).all()
    for species in species_rows:
        try:
            display = drawn_identity_mol_from_smiles(species.smiles, stored=True)
            ident = stereo.constitution_mol(strip_isotopes(identity_mol_from_smiles(species.smiles, stored=True)))
        except ValueError:
            continue
        # Only a derived kind follows the frame; a kind the depositor declared stays.
        before = classify_stereo_kind(ident)[0].value
        after = classify_stereo_kind(ident, species_stereo_kinds(species.smiles, species.multiplicity))[0].value
        if species.stereo_kind == before and after != before:
            plan.kind_changes.append(KindChange(species.id, species.public_ref, before, after))
        entries = session.execute(
            text(
                f"SELECT e.id, e.public_ref, e.stereo_descriptor, {frame_column}, e.kind::text AS kind, "
                "e.electronic_state_kind::text AS esk, e.electronic_state_label, e.term_symbol, e.isotope_key, "
                "mol_to_smiles(e.mol)::text AS mol_smiles FROM species_entry e "
                "WHERE e.species_id = :s AND e.merged_into_species_entry_id IS NULL AND e.mol IS NOT NULL ORDER BY e.id"
            ),
            {"s": species.id},
        ).all()
        plan.examined += len(entries)
        keyed: dict[tuple, list[str]] = defaultdict(list)
        check_keys = False
        for row in entries:
            descriptor = row.stereo_descriptor
            try:
                deposit = drawn_identity_mol_from_smiles(row.mol_smiles, stored=True)
                entry = stereo_union.entry_frame(deposit, display, species.multiplicity)
                stereo_union.refuse_stray_marks(entry)
                resolved = stereo.resolve_stereo(entry.frame, geometries=_entry_geometries(session, row.id))
            except (CodedValueError, ValueError) as exc:
                plan.stops.append(f"species_entry {row.public_ref}: its stereo cannot be read ({exc})")
                continue
            if resolved.descriptor != descriptor:
                drawing = row.stereo_frame_smiles or species.smiles
                lost = _lost_letters(deposit, drawing, descriptor, entry, resolved.descriptor)
                if lost:
                    plan.stops.append(
                        f"species_entry {row.public_ref}: the stored stereo {descriptor!r} cannot be read again from "
                        f"its marks and geometries (now {resolved.descriptor!r}; lost {', '.join(lost)})"
                    )
                    continue
                plan.changes.append(
                    EntryChange(
                        row.id,
                        row.public_ref,
                        species.id,
                        descriptor,
                        resolved.descriptor,
                        None if resolved.resolution is None else resolved.resolution.value,
                        resolved.stereo_smiles,
                        resolved.label,
                    )
                )
                descriptor = resolved.descriptor
                check_keys = True
            if row.stereo_frame_smiles is not None:
                check_keys = True  # the key loses its frame, so entries that differed only by it now collide
            keyed[(descriptor, row.esk, row.electronic_state_label, row.term_symbol, row.isotope_key)].append(
                row.public_ref
            )
        if check_keys:
            for refs in keyed.values():
                if len(refs) > 1:
                    plan.stops.append("species entries that would share a key: " + ", ".join(refs))
    return plan


def apply_union_stereo(session: Session, *, revision: str) -> UnionStereoPlan:
    """Plan, stop with the list when anything blocks, else write the new descriptors and kinds. The caller commits."""

    plan = plan_union_stereo(session)
    if plan.stops:
        raise BlockedMerge("; ".join(plan.stops) + "; a curator decides")
    if not plan.changes and not plan.kind_changes:
        return plan
    session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    repairs = _Repairs(session, revision, MergeReport(), _Catalogue(session), _REASON)
    repairs.plan("species_entry", _COLUMNS)
    repairs.plan("species", ["stereo_kind"])
    if plan.changes:
        repairs.ensure("species_entry")
    if plan.kind_changes:
        repairs.ensure("species")
    for change in plan.changes:
        session.execute(
            text(
                "UPDATE species_entry SET stereo_descriptor = :d, stereo_resolution = CAST(:r AS stereo_resolution), "
                "stereo_smiles = :ss, stereo_label = :l WHERE id = :id"
            ),
            {"d": change.descriptor, "r": change.resolution, "ss": change.stereo_smiles, "l": change.label, "id": change.id},
        )
    for kind in plan.kind_changes:
        session.execute(
            text("UPDATE species SET stereo_kind = CAST(:k AS stereo_kind) WHERE id = :id"), {"k": kind.kind, "id": kind.id}
        )
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return plan


def downgrade_blockers(session: Session) -> list[str]:
    """Why the frame column cannot come back faithfully: live entries with a descriptor or on a stereo species, and species
    whose derived stereo kind follows the union frame. The dropped frames and the rewritten values are not recorded."""

    # An entry without a descriptor on a stereo species may have held '?' before the re-read.
    blockers = [
        f"species_entry {ref}"
        for ref in session.scalars(
            text(
                "SELECT e.public_ref FROM species_entry e JOIN species s ON s.id = e.species_id "
                "WHERE e.merged_into_species_entry_id IS NULL AND (e.stereo_descriptor IS NOT NULL "
                "OR s.stereo_kind::text NOT IN ('achiral', 'unspecified')) ORDER BY e.id"
            )
        )
    ]
    species_rows = session.execute(
        text(
            "SELECT public_ref, smiles, multiplicity, stereo_kind::text AS stereo_kind FROM species "
            "WHERE kind::text = 'molecule' AND merged_into_species_id IS NULL ORDER BY id"
        )
    ).all()
    for species in species_rows:
        try:
            ident = stereo.constitution_mol(strip_isotopes(identity_mol_from_smiles(species.smiles, stored=True)))
        except ValueError:
            continue
        before = classify_stereo_kind(ident)[0].value
        after = classify_stereo_kind(ident, species_stereo_kinds(species.smiles, species.multiplicity))[0].value
        if species.stereo_kind == after != before:
            blockers.append(f"species {species.public_ref}")
    return blockers

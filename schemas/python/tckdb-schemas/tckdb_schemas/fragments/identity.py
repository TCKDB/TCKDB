"""Identity upload fragments and the identity-text validator mixin.

Combines:

* ``SpeciesEntryIdentityValidatorMixin`` (from the backend
  ``app.schemas.entities.species_entry`` module) — the shared
  identity-text normalizer also reused by the backend's read/write
  species-entry schemas.
* ``SpeciesIdentityPayload`` and ``SpeciesEntryIdentityPayload`` (from
  the backend ``app.schemas.fragments.identity`` module) — the
  upload-facing identity fragments embedded in every computed-species
  and computed-reaction bundle.

Backend-only read/CRUD species-entry schemas remain in the backend
package and continue to import the mixin from this module via the shim.
"""

import re
from collections.abc import Sequence
from typing import Self

from pydantic import Field, field_validator, model_validator

from tckdb_schemas.common import SchemaBase
from tckdb_schemas.electronic_state import (
    canonical_term_symbol,
    check_electronic_state_label,
    check_term_symbol,
    is_valid_term_symbol,
    TRIM_CHARS,
)
from tckdb_schemas.enums import (
    MoleculeKind,
    SpeciesEntryStateKind,
    StationaryPointKind,
    StereoKind,
)
from tckdb_schemas.species_smiles import check_species_smiles
from tckdb_schemas.utils import normalize_optional_text, normalize_required_text

#: The closed vocabulary of a stereo descriptor (and of ``stereo_label``).
STEREO_DESCRIPTOR_PATTERN = re.compile(r"(Ra|Sa|[RSrsEZez?-])(,(Ra|Sa|[RSrsEZez?-]))*")

_IDENTITY_TEXT_FIELDS = (
    "unmapped_smiles",
    "stereo_label",
    "electronic_state_label",
    "term_symbol_raw",
    "term_symbol",
)


class SpeciesEntryIdentityValidatorMixin:
    @model_validator(mode="after")
    def normalize_identity_text_fields(self) -> Self:
        """Normalize optional identity text fields without imposing stricter semantics yet."""

        for field_name in _IDENTITY_TEXT_FIELDS:
            setattr(
                self,
                field_name,
                normalize_optional_text(getattr(self, field_name, None)),
            )

        return self


class SpeciesEntryIdentityWriteValidatorMixin:
    """The state-label and term-symbol checks, for models that *accept* the fields.

    Deliberately separate from :class:`SpeciesEntryIdentityValidatorMixin`, which read schemas
    share: a read model must keep rendering a row stored before the grammar existed.

    Each accepted value is replaced by its one canonical spelling
    (:mod:`tckdb_schemas.electronic_state`), so every spelling of a state is one stored value and
    one species-entry identity. A term symbol the depositor wrote differently is kept as typed in
    ``term_symbol_raw`` unless they supplied a ``term_symbol_raw`` of their own; a state label has
    no raw field and is only canonicalised.
    """

    @model_validator(mode="before")
    @classmethod
    def keep_the_typed_term_symbol_as_raw(cls, data: object) -> object:
        """Copy a differently spelled ``term_symbol`` into ``term_symbol_raw`` before it is canonicalised."""

        if not isinstance(data, dict):
            return data
        typed = data.get("term_symbol")
        raw = data.get("term_symbol_raw")
        # A blank raw is "not given": it would be cleared to None, losing the typed spelling.
        if not isinstance(typed, str) or (isinstance(raw, str) and raw.strip()) or (raw is not None and not isinstance(raw, str)):
            return data
        typed = typed.strip(TRIM_CHARS)
        if typed and is_valid_term_symbol(typed) and canonical_term_symbol(typed) != typed:
            return {**data, "term_symbol_raw": typed}
        return data

    @field_validator("electronic_state_label", mode="before", check_fields=False)
    @classmethod
    def electronic_state_label_has_accepted_shape(cls, value: object) -> object:
        """Refuse a state label outside the strict grammar (``electronic_state_label_invalid``); store its canonical form.

        Runs before the length cap so a too-long or junk value gets the coded refusal.
        """

        return check_electronic_state_label(value)

    @field_validator("term_symbol", mode="before", check_fields=False)
    @classmethod
    def term_symbol_has_accepted_shape(cls, value: object) -> object:
        """Refuse a term symbol outside the strict grammar (``term_symbol_invalid``); store its canonical form.

        ``term_symbol_raw`` is deliberately not checked: it is the depositor's own wording, kept
        verbatim for provenance (the CCCBDB importer writes ``X 1A1g (planar, D6h)``), and is never
        joined into a displayed label.
        """

        return check_term_symbol(value)


#: The reserved token that declares a free electron as a reaction participant.
#:
#: An electron has no SMILES — RDKit does not parse ``[e-]`` and no
#: standard notation names one — so this string is a *sentinel*, never parsed
#: as chemistry. It is spelled the way plasma- and ion-chemistry mechanisms
#: write it so a depositor recognises it, and it is the only ``smiles`` value
#: ``MoleculeKind.electron`` accepts, so a payload can never claim to be an
#: electron while carrying a structure or claim a structure while marked an
#: electron.
ELECTRON_SMILES = "[e-]"

#: An electron's charge and spin multiplicity, which are not opinions. Stating
#: anything else is a contradiction in the payload, not an unusual deposit.
ELECTRON_CHARGE = -1
ELECTRON_MULTIPLICITY = 2

#: The participant kinds that are *known* to carry no atoms.
#:
#: ``pseudo`` is deliberately absent. A lumped construct's composition is
#: **unknown**, not empty, so an empty atom list on a pseudo participant would
#: not be the statement "this has no atoms" — it would be a real molecule's
#: atoms going unaccounted for, and the service-layer element check skips a
#: pseudo participant precisely because its composition is not an atom-resolved
#: fact. ``electron`` is the opposite case: exactly known to be nothing. That
#: is the same distinction ``MoleculeKind`` itself is written around, and the
#: same one ``_element_counts_for_species`` makes in the backend, where an
#: electron returns an empty count and a pseudo-species returns ``None``.
ATOMLESS_MOLECULE_KINDS = frozenset({MoleculeKind.electron})


def participant_has_no_atoms(molecule_kind: MoleculeKind) -> bool:
    """Say whether a participant of this kind has no atoms at all.

    The single place the rule is written, because two wire surfaces have to
    agree about it: an IRC participant mapping says which saddle-point atoms
    become which participant, and an atom map refines that partition into a
    bijection. Both must accept "none, because there are none" from a free
    electron and refuse it from anything else, and two surfaces enforcing
    different standards on one claim is not a defensible position for either.
    """

    return molecule_kind in ATOMLESS_MOLECULE_KINDS


def raise_for_atomless_structure(
    molecule_kind: MoleculeKind,
    *,
    subject: str,
    structure_locations: Sequence[str],
) -> None:
    """Refuse coordinates deposited against a participant known to have no atoms.

    A free electron has no geometry anywhere in the deposit — that is not a
    convention, it is what "no atoms" means, and the atom-map fragment next
    door already reads it as an invariant when it refuses a ``geometry_key``
    beside an empty ``atom_to_ts``. A record of an electron's coordinates
    cannot be what it says it is, so refusing it rejects no correct
    calculation — definitional, therefore blocking, rather
    than a warning.

    The check covers conformer geometries and calculation geometries
    (``geometry_key``, ``input_geometries``, ``output_geometries``), names the
    offending field path and answers on the wire, before any species is
    resolved. ``app.services.calculation_geometry_composition`` is the
    database-side counterpart for geometries linked to a calculation.

    ``pseudo`` is out of scope here for the same reason it is absent from
    :data:`ATOMLESS_MOLECULE_KINDS`: a lumped construct's composition is
    unknown, not empty, and a geometry deposited against one is an
    under-described molecule rather than a contradiction.

    :param molecule_kind: What the payload declares this participant to be.
    :param subject: How to name the offending participant in the message,
        already quoted for the reader (e.g. ``"Species 'e'"``).
    :param structure_locations: Field paths, relative to the participant, at
        which structure was actually supplied. Empty means nothing to refuse.
    """

    if not participant_has_no_atoms(molecule_kind):
        return
    locations = list(structure_locations)
    if not locations:
        return
    raise ValueError(
        f"{subject} declares molecule_kind="
        f"{molecule_kind.value!r}, which has no atoms, but carries structure "
        f"at {', '.join(locations)}. A participant with no atoms has no "
        f"geometry anywhere in the deposit; remove the structure, or declare "
        f"the participant as what it actually is."
    )


class SpeciesIdentityPayload(SchemaBase):
    """Reusable upload fragment for graph identity resolution.

    :param molecule_kind: What sort of participant this is — see
        :class:`~tckdb_schemas.enums.MoleculeKind`. Nearly every deposit is a
        ``molecule``.
    :param smiles: Input graph identity SMILES string. Isotopic substitution is
        expressed with standard SMILES isotope notation (``[2H]``, ``[13C]``,
        ``[18O]``) and is atom-resolved: ``[2H]CO`` and ``[2H]OC`` are
        different molecules. Isotope labels do **not** fork the species-level
        graph identity — they resolve a distinct ``species_entry`` under one
        shared ``species``. A molecule's SMILES is refused (``species_smiles_invalid``) when it holds
        inner whitespace, a character outside the SMILES alphabet, a wildcard atom (``*`` or ``[#0]``),
        or an isotope, hydrogen count or charge number out of range. For ``pseudo`` the field is a label: printable
        ASCII with no whitespace, ``~``, ``*`` or ``[#0]``, and no isotope, hydrogen count or charge number in
        brackets out of range (``species_smiles_invalid`` otherwise). It is stored as
        sent and never parsed, so ``LUMP`` and ``CH2(S)`` are fine; a label equal to a stored molecule's SMILES at
        the same charge and multiplicity is refused (``species_kind_conflict``).
    :param charge: Expected formal charge for the uploaded identity.
    :param multiplicity: Expected spin multiplicity for the uploaded identity.

    Declaring a free electron
    -------------------------
    Set ``molecule_kind`` to ``electron`` with ``smiles="[e-]"``,
    ``charge=-1``, ``multiplicity=2``::

        {"molecule_kind": "electron", "smiles": "[e-]",
         "charge": -1, "multiplicity": 2}

    That is the whole interface — no database id, and the electron's identity
    row is resolved server-side like any other participant's. It exists so
    that ``OH- + H -> H2O + e-`` (associative detachment) and its siblings —
    dissociative attachment, photoionization, photodetachment — can be
    deposited as balanced reactions rather than being refused for the electron
    they legitimately release. An electron is exactly known, so declaring one
    exempts a reaction from nothing: it adds no atoms to the elemental balance
    and -1 to the charge sum, and both conservation checks still have to pass.

    The three values are pinned rather than trusted. An electron carrying
    charge 0 would silently switch charge conservation off, which is the whole
    property this participant exists to preserve.
    """

    molecule_kind: MoleculeKind = MoleculeKind.molecule
    smiles: str = Field(min_length=1)
    charge: int
    multiplicity: int = Field(ge=1)

    @field_validator("smiles")
    @classmethod
    def normalize_smiles(cls, value: str) -> str:
        return normalize_required_text(value)

    @model_validator(mode="after")
    def smiles_names_a_species(self) -> Self:
        """Refuse a molecule SMILES that RDKit would truncate or wrap or that is a wildcard, and a pseudo label holding whitespace, ``~``, ``*``, ``[#0]``, non-ASCII or an out-of-range bracketed number."""

        if self.molecule_kind == MoleculeKind.molecule:
            check_species_smiles(self.smiles)
        elif self.molecule_kind == MoleculeKind.pseudo:
            check_species_smiles(self.smiles, allow_label=True)
        return self

    @model_validator(mode="after")
    def check_electron_identity(self) -> Self:
        """Bind ``electron`` and ``[e-]`` to each other, and to -1 / 2.

        Both directions matter. An ``electron`` carrying a real SMILES would
        make a structure invisible to elemental balance; a ``molecule``
        carrying ``[e-]`` would be handed to RDKit, which cannot parse it.
        """

        is_electron_kind = self.molecule_kind == MoleculeKind.electron
        is_electron_smiles = self.smiles == ELECTRON_SMILES

        if is_electron_kind != is_electron_smiles:
            raise ValueError(
                f"molecule_kind={MoleculeKind.electron.value!r} and "
                f"smiles={ELECTRON_SMILES!r} must be declared together: a free "
                "electron has no structure, and no structure is a free "
                "electron."
            )

        if not is_electron_kind:
            return self

        if self.charge != ELECTRON_CHARGE or self.multiplicity != ELECTRON_MULTIPLICITY:
            raise ValueError(
                "A free electron carries charge "
                f"{ELECTRON_CHARGE} and multiplicity {ELECTRON_MULTIPLICITY}; "
                f"got charge={self.charge}, multiplicity={self.multiplicity}. "
                "These are not deposit-specific values, and an electron "
                "declared neutral would switch off the charge conservation "
                "this participant exists to preserve."
            )

        return self


class SpeciesEntryIdentityPayload(
    SpeciesEntryIdentityWriteValidatorMixin,
    SpeciesEntryIdentityValidatorMixin,
    SpeciesIdentityPayload,
):
    """Reusable upload fragment for resolved species-entry identity.

    :param species_entry_kind: Stationary-point kind for the resolved entry.
    :param unmapped_smiles: Optional display/search SMILES for the resolved entry.
    :param stereo_kind: Stereo classification for the resolved entry.
    :param stereo_label: Optional stereo descriptor in the closed vocabulary
        ``R``/``S``/``r``/``s`` (lower case: a pseudo-asymmetric centre)/``E``/``Z``/``-`` (an
        element that is not stereogenic in this configuration)/``?``, one comma-separated
        token per potential stereo element in canonical order (``E``, ``R,S``, ``E,?``). Free text
        such as ``"trans"`` is refused. It fills only the elements the geometry
        and the SMILES marks leave unresolved and is cross-checked where they
        exist; the server decides whether it fits the molecule.
    :param electronic_state_kind: Electronic-state classification.
    :param electronic_state_label: Optional state label such as ``X``, ``A``, ``E`` or
        ``T1``; only the shapes in :mod:`tckdb_schemas.electronic_state` are accepted
        (``electronic_state_label_invalid`` otherwise) and the canonical spelling is stored.
    :param term_symbol_raw: Optional raw uploaded term symbol, kept verbatim and not checked.
    :param term_symbol: Optional canonicalized term symbol such as ``2Pi``, ``3P2`` or ``X 1A1``;
        only the shapes in :mod:`tckdb_schemas.electronic_state` are accepted
        (``term_symbol_invalid`` otherwise) and the canonical spelling (``²Π``) is stored, the
        typed spelling going to ``term_symbol_raw`` when that is not given.

    Isotopic resolution is *not* a field on this payload. It is derived
    server-side from the atom-resolved isotope labels in ``smiles`` (see
    ``SpeciesIdentityPayload.smiles``). There is no free-text
    ``isotopologue_label``: an arbitrary string could mint
    two species identities that no scientific content distinguished, and a
    derived key may never be accepted from an uploader.
    """

    species_entry_kind: StationaryPointKind = StationaryPointKind.minimum
    unmapped_smiles: str | None = None

    stereo_kind: StereoKind = StereoKind.unspecified
    stereo_label: str | None = Field(default=None, max_length=512)

    electronic_state_kind: SpeciesEntryStateKind = SpeciesEntryStateKind.ground
    electronic_state_label: str | None = Field(default=None, max_length=8)

    term_symbol_raw: str | None = Field(default=None, max_length=64)
    term_symbol: str | None = Field(default=None, max_length=64)

    @field_validator("stereo_label")
    @classmethod
    def stereo_label_uses_descriptor_vocabulary(cls, value: str | None) -> str | None:
        """Accept only descriptor tokens; a blank label is "not given"."""

        if value is None or not value.strip():
            return value
        if not STEREO_DESCRIPTOR_PATTERN.fullmatch(value.strip()):
            raise ValueError(
                "stereo_label must be stereo descriptor tokens R, S, r, s, E, Z, e, z, Ra, Sa "
                "(an allene axis), - (not stereogenic here) or ? (unknown), comma-separated, one per stereo "
                "element in canonical order (for example 'E' or 'R,S' or 'E,?'); free "
                "text such as 'trans' is not accepted"
            )
        return value

"""Columns a record's digest ignores while they hold the value rows had before.

Two digests are built from *every* mapped column of a scientific row: the
advisory-consistency input hash (``consistency.core.snapshot``) and the
reproducibility-assessment target snapshot
(``reproducibility_rubric._mapped_columns``). A stored review or assessment is
current only while that digest is unchanged, so adding a column to such a row
would make every stored review of every existing row stale, even when the new
column changes nothing about that row.

A column listed here is left out of those digests while it holds the value
every pre-existing row implicitly had. A row that departs from it (a rate
deposited at a reference temperature other than 1 K) includes the column, so
its digest is different, which is correct: the column then changes what the
row means.
"""

from __future__ import annotations

from typing import Any

#: ``(table, column) -> the value every row had before the column existed``.
UNCHANGED_DEFAULTS: dict[tuple[str, str], Any] = {
    # kinetics.t0_k: a rate stored before the column existed was A * T**n,
    # which is T0 = 1 K.
    ("kinetics", "t0_k"): 1.0,
    # level_of_theory.core_treatment: a level stored before the column existed
    # did not state it, which is NULL, and a NULL is not part of its hash
    # either. A level that states frozen_core or all_electron
    # includes the column, so its digest differs, as its identity does.
    ("level_of_theory", "core_treatment"): None,
    # level_of_theory.relativistic_hamiltonian / pno_truncation / ri_approximation: same shape
    # as core_treatment. A level that does not state one is NULL, and a NULL adds no key to
    # its hash either. A level that states one includes the column, so its digest differs.
    ("level_of_theory", "relativistic_hamiltonian"): None,
    ("level_of_theory", "pno_truncation"): None,
    ("level_of_theory", "ri_approximation"): None,
    # calculation_artifact.original_sha256 / masking_rule / masking_rule_version: a file stored before upload masking
    # recorded no original, which is NULL. A file that was masked includes the columns, as its changed sha256 does.
    ("calculation_artifact", "original_sha256"): None,
    ("calculation_artifact", "masking_rule"): None,
    ("calculation_artifact", "masking_rule_version"): None,
    # thermo.thermodynamic_target_kind / target_conformer_group_id /
    # protocol_declaration: a thermo row stored before the columns existed
    # declared no target and no protocol, which is NULL. A record that states
    # one includes the column, so its digest differs, as its meaning does: the
    # declaration is part of what the row claims. Adding the columns restales
    # no stored review of any existing row.
    ("thermo", "thermodynamic_target_kind"): None,
    ("thermo", "target_conformer_group_id"): None,
    ("thermo", "protocol_declaration"): None,
    # thermo.thermodynamic_target_declared_by: left out of a digest at its default.
    ("thermo", "thermodynamic_target_declared_by"): "depositor",
    # kinetics.determination_id / representation_role / applicability_declaration /
    # protocol_declaration: a kinetics row stored before the columns existed declared no
    # determination, no role, no applicability and no protocol, which is NULL. A record that
    # states one includes the column, so its digest differs, as its meaning does: unlike the
    # thermo declarations these are *not* kept out of the consistency hash, so a stored
    # advisory finding goes stale when a record's declared meaning changes. The linked
    # determination's own content is added to both snapshots only when a record has one
    # (``consistency.kinetics`` and ``reproducibility_rubric``), so a legacy record gains no
    # key. Adding the columns restales no stored review or assessment of any existing row.
    ("kinetics", "determination_id"): None,
    ("kinetics", "representation_role"): None,
    ("kinetics", "applicability_declaration"): None,
    ("kinetics", "protocol_declaration"): None,
    # kinetics.energy_level_of_theory_id: a kinetics row stored before the column existed
    # declared no energy level, which is NULL. A record that declares one includes the
    # column in the reproducibility snapshot (it is part of what the row claims); the
    # consistency hash leaves it out (``KINETICS_HASH_EXCLUDED_COLUMNS``). Adding the
    # column restales no stored review or assessment of any existing row.
    ("kinetics", "energy_level_of_theory_id"): None,
    # kinetics.reversible: NULL is "not stated". A record that states it includes the column in
    # the reproducibility snapshot; the consistency hash leaves it out (``KINETICS_HASH_EXCLUDED_COLUMNS``).
    ("kinetics", "reversible"): None,
    # kinetics_plog.term_index: an entry stored before the column existed belongs to the one table of a plain PLOG
    # record, which is term 0. An entry of a multi_plog term (1 or more) includes the column.
    ("kinetics_plog", "term_index"): 0,
    # network_solve_energy_transfer.scientific_origin / literature_id: a row stored before the columns existed
    # stated no origin, which is NULL. A row that states one includes the column, so its digest differs.
    ("network_solve_energy_transfer", "scientific_origin"): None,
    ("network_solve_energy_transfer", "literature_id"): None,
    # network_solve.target_declaration / protocol_declaration / validation_declaration and
    # network_kinetics.determination_id / representation_role / representation_declaration:
    # a solve or fit stored before the columns existed declared nothing, which is NULL. One that
    # states a declaration includes the column, so its digest differs, as its meaning does. The
    # solve's determinations (and which fits belong to them) are added to the reproducibility
    # snapshot only when it has some (``reproducibility_rubric``), so a legacy solve gains no key.
    ("network_solve", "target_declaration"): None,
    ("network_solve", "protocol_declaration"): None,
    ("network_solve", "validation_declaration"): None,
    ("network_kinetics", "determination_id"): None,
    ("network_kinetics", "representation_role"): None,
    ("network_kinetics", "representation_declaration"): None,
    # calculation.actual_protocol_declaration: a calculation stored before the column existed declared no
    # actual protocol, which is NULL. One that declares a protocol includes the column, so its digest differs,
    # as what it claims does. Adding the column restales no stored review or assessment of any existing row.
    ("calculation", "actual_protocol_declaration"): None,
    # calculation.output_log_absence: a calculation stored before the column existed stated nothing about its output
    # log, which is NULL. One that states its program wrote none includes the column, so its digest differs, as what
    # it claims does. Adding the column restales no stored review or assessment of any existing row.
    ("calculation", "output_log_absence"): None,
    # statmech_model_member.relative_energy_convention: a member stored before the column existed stated no energy
    # (the column is present if and only if the energy is), which is NULL. A member that states an energy includes the
    # column, so its digest differs, as its meaning does: the energy is read under that convention.
    ("statmech_model_member", "relative_energy_convention"): None,
}


#: Columns a digest NEVER includes, whatever they hold. They are not something a record
#: claims; they are derived from, or bookkeeping about, columns the digest already covers:
#:
#: * ``species_entry.stereo_descriptor`` / ``stereo_resolution`` / ``stereo_smiles`` are derived
#:   from the entry's own configuration, and ``stereo_label`` (already hashed) is their display
#:   text, so an entry whose stereo changes still changes its digest through the label, while an
#:   entry whose stereo did not change keeps the digest it had. Without this every stored review
#:   of every record naming a species entry would read as stale the day the columns appeared.
#: * ``species.identity_inchi_fixedh`` / ``identity_inchi_fixedh_md5`` are the identity key and its hash: both are
#:   derived from a column already hashed (the species' ``smiles``).
#: * ``calculation_parameter.artifact_kind`` says which uploaded artifact (the deck or the log it echoes) a
#:   parser row was read from. It is provenance of the reading, and the row's own columns (key, value,
#:   section) are already hashed, so a stored review does not restale the day the column appeared.
#: * ``calculation_parameter.statement_kind`` says whether a parser row is what the deck or echoed input requested or
#:   what the log reports as used. Same reasoning as ``artifact_kind``: the row's own columns are already hashed.
#: * ``network.surface_key`` is the summed composition and charge of the network's states, whose participants are
#:   already hashed.
#: * ``calculation_artifact.storage_encoding`` / ``stored_bytes`` say how the object behind the row is held; the row's
#:   ``sha256`` and ``bytes`` (already hashed) describe the content, which compression does not change.
#: * ``merged_into_*``: forwarding bookkeeping of a row that was merged into another, written only
#:   by a migration; the row's own review history stays on it and does not restale.
DERIVED_COLUMNS: frozenset[tuple[str, str]] = frozenset(
    {
        ("species_entry", "stereo_descriptor"),
        ("species_entry", "stereo_resolution"),
        ("species_entry", "stereo_smiles"),
        ("species_entry", "merged_into_species_entry_id"),
        ("species", "identity_inchi_fixedh"),
        ("species", "identity_inchi_fixedh_md5"),
        ("calculation_parameter", "artifact_kind"),
        ("calculation_parameter", "statement_kind"),
        ("species", "merged_into_species_id"),
        ("chem_reaction", "merged_into_chem_reaction_id"),
        ("network", "surface_key"),
        ("calculation_artifact", "storage_encoding"),
        ("calculation_artifact", "stored_bytes"),
    }
)


def is_unchanged_default(table: str, column: str, value: Any) -> bool:
    """True when a column is left out of a digest: a derived column, or a listed column holding its default.

    ``None`` counts as the default: a transient row that has not been flushed has no value
    yet, and is what a row without the column amounted to.
    """
    key = (table, column)
    if key in DERIVED_COLUMNS:
        return True
    if key not in UNCHANGED_DEFAULTS:
        return False
    return value is None or value == UNCHANGED_DEFAULTS[key]

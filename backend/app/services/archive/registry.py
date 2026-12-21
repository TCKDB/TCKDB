"""Fail-closed table and column registry for ``tckdb.archive``.

The archive is lossless for the declared scientific/provenance/curation
surface.  Authentication credentials and ephemeral request/worker state are
not part of that surface.  Every SQLAlchemy table must be classified here;
``validate_registry`` deliberately fails when a model is added without an
archive decision.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import MetaData, Table

from app.schemas.reaction_family import CANONICAL_REACTION_FAMILIES
from app.services.method_catalogue_seed import load_seed

INCLUDED_TABLES: frozenset[str] = frozenset(
    {
        "app_user",
        "applied_energy_correction",
        # Custody observations travel with the science, not with the
        # operational state. A restore that dropped them would resurrect
        # as sound every record the source database had labelled
        # ``artifact_integrity_failed`` — a silent trust regression
        # created by the archive itself.
        "artifact_integrity_event",
        "basis_set_catalogue",
        "basis_set_catalogue_key",
        "basis_set_catalogue_literature",
        "applied_energy_correction_component",
        "applied_group_additivity",
        "applied_group_additivity_component",
        "author",
        # Deposit-time warnings, stored beside the record they concern (raw record_type/record_id, no FK, like
        # ``submission_record_link``). A restore that dropped them would hand every record back reading ``not_recorded``.
        "deposit_warning",
        # Which deposit warnings were retired, and why.
        "deposit_warning_retirement",
        # An assembled composite's inputs: the slot each cited
        # calculation fills. Evidence: a restore that dropped them would hand back
        # a composite energy with no recipe slots behind it.
        "calc_composite_input",
        # What comparing a program-run composite with its output log concluded.
        # Evidence: a restore that dropped it would hand back
        # confirmed energies reading as unchecked.
        "calc_composite_log_check",
        "calc_composite_result",
        "calc_composite_term",
        "calc_freq_mode",
        "calc_freq_result",
        "calc_geometry_validation",
        "calc_hessian",
        "calc_irc_point",
        "calc_irc_result",
        "calc_opt_result",
        "calc_path_search_point",
        "calc_path_search_result",
        "calc_scan_coordinate",
        "calc_scan_point",
        "calc_scan_point_coordinate_value",
        "calc_scan_result",
        "calc_scf_stability",
        # Deposited parts of a single point's electronic energy.
        # Results, not state: a restore that dropped them would hand back a
        # single point whose SCF/correlation split a composite scheme cites.
        "calc_sp_energy_component",
        "calc_sp_result",
        "calc_spin_diagnostic",
        "calc_wavefunction_diagnostic",
        "calculation",
        "calculation_artifact",
        "calculation_constraint",
        "calculation_dependency",
        "calculation_input_geometry",
        "calculation_output_geometry",
        "calculation_parameter",
        "calculation_parameter_vocab",
        "chem_reaction",
        # Composite recipes and their level-of-theory binding.
        # Identity and its side table: a restore that dropped the binding
        # would hand back a CBS-QB3 level that no longer names its recipe.
        "composite_scheme",
        "composite_scheme_term",
        "composite_scheme_term_input",
        "conformer_assignment_scheme",
        "conformer_group",
        "conformer_group_merge_pending",
        "conformer_observation",
        "conformer_selection",
        # The maintainer-kept list of contributor groups and who belonged to each: attribution context a restore keeps.
        "contributor_group",
        "contributor_group_membership",
        "curation_policy",
        "dataset_release",
        "energy_correction_scheme",
        "energy_correction_scheme_atom_param",
        "energy_correction_scheme_bond_param",
        "energy_correction_scheme_component_param",
        "execution_environment_manifest",
        # Source custody: the database/collection a document
        # was fetched from, and the immutable per-document snapshot
        # metadata (digest, parser/mapping versions) an observation cites.
        # See app/db/models/external_source.py.
        "external_source",
        "external_source_record",
        "frequency_scale_factor",
        "geometry",
        "geometry_atom",
        "group_additivity_scheme",
        "kinetics",
        "kinetics_arrhenius_entry",
        "kinetics_artifact",
        "kinetics_barrierless_treatment",
        "kinetics_bath_gas",
        "kinetics_chebyshev",
        # A complete determination of a rate: identity. A restore that dropped it would hand
        # back records whose determination_id points at nothing.
        "kinetics_determination",
        "kinetics_falloff",
        "kinetics_interpretation_assignment",
        "kinetics_plog",
        "kinetics_source_calculation",
        "kinetics_third_body_efficiency",
        "kinetics_tunneling_application",
        "level_of_theory",
        # A merged level of theory resolves to the row named here.
        # Without it a restored archive would answer a merged ref with the
        # merged row itself.
        "level_of_theory_merge",
        "level_of_theory_composite",
        "literature",
        "literature_author",
        "machine_review_curator_task",
        # Curator-written notes with their verification state: curation content, not deployment state.
        "machine_review_lesson",
        # The method and basis-set catalogue: curated reference data the migration writes from the seed files,
        # with its links to literature. Preseeded (below), so a restore hands back the source's catalogue.
        "method_catalogue",
        "method_catalogue_key",
        "method_catalogue_literature",
        "molecular_property_observation",
        "network",
        "network_channel",
        "network_channel_microreaction",
        "network_kinetics",
        "network_kinetics_chebyshev",
        # Identity shared by a solve's fits: a restore that dropped it would hand back fits whose
        # determination_id points at nothing.
        "network_kinetics_determination",
        "network_kinetics_fit_error",
        "network_kinetics_plog",
        "network_kinetics_point",
        "network_reaction",
        "network_solve",
        "network_solve_bath_gas",
        "network_solve_channel_barrier",
        "network_solve_channel_treatment",
        "network_solve_energy_transfer",
        "network_solve_source_calculation",
        "network_solve_state_energy",
        "network_solve_state_energy_source",
        "network_solve_transport",
        "network_species",
        "network_state",
        "network_state_participant",
        "reaction_atom_map",
        "reaction_atom_map_pair",
        "reaction_entry",
        "reaction_entry_structure_participant",
        "reaction_family",
        "reaction_participant",
        # The permanent audit of admin deletions, with a JSON copy of every removed row. Restored through
        # ``tckdb.record_deletion_restoring``; its transaction id is not carried (see EXCLUDED_COLUMNS).
        "record_deletion",
        "record_machine_review",
        "record_reproducibility_assessment",
        "record_review",
        "record_review_event",
        # A curator's open or resolved task for an approved record whose required source was withdrawn. Curation
        # state beside the review rows: a restore that dropped it would lose which withdrawals a curator has handled.
        "record_source_task",
        "release_artifact",
        "release_manifest",
        "release_selection",
        "software",
        "software_release",
        # Who attested a software version, and the calculations it moved.
        # Provenance of the release a calculation cites: a
        # restore without it would keep the re-pointed release and lose the
        # only account of why.
        "software_version_attestation",
        "software_version_attestation_calculation",
        "scientific_record_supersession",
        # Stored selection orderings: curation configuration, append-only. The migration seeds the instance default
        # (``tckdb_default`` v1) and its pointer (preseeded and retained, below); a restore hands back the source's
        # user versions and which ordering is the default.
        "selection_ordering",
        "selection_ordering_default",
        "species",
        "species_entry",
        "species_entry_review",
        # Curated names of species: identity-side curation keyed to ``species``. A restore that dropped them would
        # leave every molecule findable only by structure.
        "species_name",
        "statmech",
        "statmech_electronic_level",
        "statmech_model_declaration",
        "statmech_model_member",
        "statmech_model_source",
        "statmech_source_calculation",
        "statmech_torsion",
        "statmech_torsion_definition",
        # A source-attributed claim about a geometry, basin or saddle, the calculations pinned to its roles, and
        # the append-only findings about it: identity and evidence a restore must hand back whole (a
        # calculation's actual_protocol_declaration is a column of ``calculation`` and travels with it).
        "structure_determination",
        "structure_determination_source",
        "structure_evidence_finding",
        "submission",
        # The rule and the records a submission approval required checked: history a restore keeps whole.
        "submission_approval_sample",
        "submission_approval_sample_record",
        "submission_audit_event",
        "submission_record_link",
        # Who agreed to license each deposit. Curation of provenance: a
        # restore that dropped it would leave every record unreleasable
        # until re-attested, and could not say who had attested before.
        "submission_rights_attestation",
        "thermo",
        "thermo_nasa",
        "thermo_nasa9_interval",
        "thermo_point",
        "thermo_source_calculation",
        "thermo_wilhoit",
        "transition_state",
        "transition_state_entry",
        "transition_state_selection",
        "transition_state_validation_energy",
        "transition_state_validation_evidence",
        "transport",
        "transport_source_calculation",
        "workflow_tool",
        "workflow_tool_release",
    }
)


# ``accepted_science_repair`` and its change record are the account of a
# declared repair to an accepted record. They are excluded not
# because that account is unimportant but because the row cannot be
# transplanted: its meaning is carried by ``xact_id``, a transaction id from
# *this* cluster's counter, and every check deciding whether a declaration is
# live compares it against ``pg_current_xact_id()``. Restored into a fresh
# cluster whose counter starts near zero, an archived declaration names a
# transaction larger than any the new database has issued -- inert by
# construction and misleading by shape. The repaired *value* travels with the
# science, which is what a restored database has to get right; the operational
# account of how it got there stays with the deployment that performed it and
# with that deployment's backup, which is separate from this
# projection.
EXCLUDED_TABLES: Mapping[str, str] = {
    "accepted_science_repair": "deployment-local repair record keyed on a cluster transaction id",
    "accepted_science_repair_change": "deployment-local repair record keyed on a cluster transaction id",
    "account_invite": "authentication credential state",
    "account_request": "applicant personal data, deployment-local",
    "api_key": "authentication credential state",
    "artifact_compression_queue": "deployment-local queue of objects awaiting compression",
    "artifact_storage_capacity_event": (
        "deployment-local account of one object store's capacity; restoring it "
        "would import a storage incident the restoring cluster never had"
    ),
    "idempotency_record": "ephemeral HTTP retry state",
    "machine_review_job": "deployment-local machine-review worker queue and progress log",
    "machine_review_job_event": "deployment-local machine-review worker queue and progress log",
    "machine_review_settings": "deployment-local operator switch",
    "reaction_entry_derived_family": (
        "derived from stored structures and atom maps; refilled by scripts/ops/derive_reaction_families.py"
    ),
    "reaction_entry_family_derivation": (
        "derived from stored structures and atom maps; refilled by scripts/ops/derive_reaction_families.py"
    ),
    "upload_job": "ephemeral worker queue state",
    "user_session": "authentication session state",
}


# These nullable deployment-local fields are intentionally absent from row
# payloads.  Their omission is recorded in the manifest and applied on restore.
EXCLUDED_COLUMNS: Mapping[str, Mapping[str, str]] = {
    "app_user": {
        "password_hash": "authentication credential state",
    },
    "calculation_artifact": {
        "storage_encoding": "how this deployment stores the object; a restore writes it uncompressed",
        "stored_bytes": "size of this deployment's stored object",
    },
    "submission": {
        "upload_job_id": "references excluded ephemeral worker queue state",
    },
    "machine_review_lesson": {
        "source_job_id": "references the excluded machine-review job queue",
    },
    "record_deletion": {
        "xact_id": "a transaction id of the source cluster; restored as NULL, which never permits a delete",
    },
}


# Tables a data repair writes *about itself*. A repair declares itself in
# ``accepted_science_repair`` before touching an accepted record, and it does so
# unconditionally -- the declaration is the repair's own audit trail. So a live
# database is *not* necessarily empty in these tables, and a restore that
# required them empty would refuse a restore target with ``Target contains rows
# in table 'accepted_science_repair'``. The in-process tests cannot see it because their
# "fresh target" helper deletes these rows along with everything else.
#
# Both tables are already excluded from the archive (the rows are keyed on a
# cluster transaction id and cannot be transplanted), so a restore neither
# reads nor writes them. Restore therefore tolerates rows here and only here;
# every other excluded table must still be empty, because rows in ``api_key``
# or ``upload_job`` mean the target is a live deployment, not a fresh one.
MIGRATION_WRITTEN_TABLES: frozenset[str] = frozenset(
    {
        "accepted_science_repair",
        "accepted_science_repair_change",
    }
)


def _catalogue_preseeds() -> dict[str, tuple[tuple[str, ...], frozenset[tuple[object, ...]]]]:
    """The rows the catalogue revision writes into a fresh database, by identity.

    A link row has no identity beyond the two ids it joins, which differ between databases, so a link table is
    checked by its ``(role, position)`` pairs (``author_order`` for literature authors); the catalogue keys, the
    literature DOIs and the author names pin the rest.
    """
    seed = load_seed()
    out: dict[str, tuple[tuple[str, ...], frozenset[tuple[object, ...]]]] = {
        "literature": (("doi",), frozenset((doi,) for doi in seed.references)),
        "author": (
            ("family_name", "full_name"),
            frozenset((name, name) for ref in seed.references.values() for name in ref.authors),
        ),
        "literature_author": (
            ("author_order",),
            frozenset((order,) for ref in seed.references.values() for order in range(1, len(ref.authors) + 1)),
        ),
    }
    for table, entries in (("method_catalogue", seed.methods), ("basis_set_catalogue", seed.basis_sets)):
        out[table] = (("key",), frozenset((e.key,) for e in entries))
        out[f"{table}_key"] = (("key",), frozenset((k,) for e in entries for k in e.keys))
        out[f"{table}_literature"] = (
            ("role", "position"),
            frozenset((c.role, i) for e in entries for i, c in enumerate(e.references, start=1)),
        )
    return out


# A freshly migrated database intentionally contains these identity rows.
# Restore accepts exactly this target-side set, removes it, and then restores
# the archived rows. Other included tables must be empty.
PRESEEDED_TABLES: Mapping[
    str,
    tuple[tuple[str, ...], frozenset[tuple[str, ...]]],
] = {
    "reaction_family": (
        ("name",),
        frozenset((name,) for name in CANONICAL_REACTION_FAMILIES),
    ),
    "calculation_parameter_vocab": (
        ("canonical_key",),
        frozenset(
            (key,)
            for key in (
                "basis.d_function_type",
                "basis.f_function_type",
                "core.frozen",
                "dispersion.correction",
                "f12.ansatz",
                "freq.hessian_method",
                "grid.angular_max",
                "grid.integration_accuracy",
                "grid.quality",
                "guess.strategy",
                "integral.accuracy",
                "internal_option.iop",
                "memory.maxcore_mb",
                "memory.raw",
                "opt.convergence",
                "opt.eigen_test",
                "opt.initial_hessian",
                "opt.max_cycles",
                "opt.max_step",
                "opt.saddle_order",
                "output.verbosity",
                "parallel.nproc",
                "parallel.nproc_shared",
                "pno.truncation",
                "relativistic.hamiltonian",
                "ri.approximation",
                "scf.convergence",
                "scf.convergence_failure_action",
                "scf.convergence_failure_ignored",
                "scf.direct",
                "scf.fallback",
                "scf.level_shift",
                "scf.max_cycles",
                "scf.stability_analysis",
                "scf.tol_diis_error",
                "scf.tol_energy_eh",
                "scf.tol_max_density",
                "scf.tol_orbital_gradient",
                "scf.tol_orbital_rotation",
                "scf.tol_rms_density",
                "solvation.model",
                "solvation.solvent",
                "symmetry.disabled",
            )
        ),
    ),
    "conformer_assignment_scheme": (
        ("name", "version"),
        frozenset({("torsion_basin", 1), ("torsion_basin", 2), ("torsion_basin", 3)}),
    ),
    "selection_ordering": (
        ("name", "version"),
        frozenset({("tckdb_default", 1)}),
    ),
    "selection_ordering_default": (
        ("scope",),
        frozenset({("instance",)}),
    ),
    **_catalogue_preseeds(),
}

# Append-only preseeded tables: a restore cannot delete the seed row (a trigger rejects it), so it keeps the target's
# seed row, ``created_at`` included, and skips the archived copy, which must be identical in every other column.
RETAINED_PRESEEDED_TABLES: frozenset[str] = frozenset({"selection_ordering"})


class ArchiveRegistryError(RuntimeError):
    """The ORM metadata and the archive registry disagree."""


def validate_registry(metadata: MetaData) -> None:
    """Require an explicit, non-overlapping decision for every ORM table."""

    actual = set(metadata.tables)
    included = set(INCLUDED_TABLES)
    excluded = set(EXCLUDED_TABLES)
    overlap = included & excluded
    missing = actual - included - excluded
    unknown = (included | excluded) - actual

    errors: list[str] = []
    if overlap:
        errors.append(f"both included and excluded: {sorted(overlap)}")
    if missing:
        errors.append(f"unclassified ORM tables: {sorted(missing)}")
    if unknown:
        errors.append(f"registry names absent from ORM metadata: {sorted(unknown)}")

    for table_name, columns in EXCLUDED_COLUMNS.items():
        table = metadata.tables.get(table_name)
        if table is None:
            errors.append(f"excluded-column table absent from metadata: {table_name}")
            continue
        unknown_columns = set(columns) - set(table.columns.keys())
        if unknown_columns:
            errors.append(f"excluded columns absent from {table_name}: {sorted(unknown_columns)}")

    not_excluded = MIGRATION_WRITTEN_TABLES - excluded
    if not_excluded:
        errors.append(
            f"migration-written tables must be excluded from the archive: {sorted(not_excluded)}"
        )

    not_preseeded = RETAINED_PRESEEDED_TABLES - set(PRESEEDED_TABLES)
    if not_preseeded:
        errors.append(f"retained tables must be preseeded: {sorted(not_preseeded)}")

    for table_name, (identity_columns, _identities) in PRESEEDED_TABLES.items():
        table = metadata.tables.get(table_name)
        if table is None or table_name not in included:
            errors.append(f"preseeded table absent from included metadata: {table_name}")
            continue
        unknown_columns = set(identity_columns) - set(table.columns.keys())
        if unknown_columns:
            errors.append(f"preseed identity columns absent from {table_name}: {sorted(unknown_columns)}")

    if errors:
        raise ArchiveRegistryError("; ".join(errors))


def included_tables_in_fk_order(metadata: MetaData) -> list[Table]:
    """Return tables in FK- and accepted-science-trigger-safe order."""

    validate_registry(metadata)
    deferred_curation = (
        "record_review",
        "record_review_event",
        "scientific_record_supersession",
    )
    tables = [table for table in metadata.sorted_tables if table.name in INCLUDED_TABLES]
    by_name = {table.name: table for table in tables}
    return [table for table in tables if table.name not in deferred_curation] + [
        by_name[name] for name in deferred_curation
    ]


def included_column_names(table: Table) -> list[str]:
    """Return stored columns for ``table`` after declared safe exclusions."""

    excluded = EXCLUDED_COLUMNS.get(table.name, {})
    return [column.name for column in table.columns if column.name not in excluded]


__all__ = [
    "EXCLUDED_COLUMNS",
    "EXCLUDED_TABLES",
    "INCLUDED_TABLES",
    "MIGRATION_WRITTEN_TABLES",
    "PRESEEDED_TABLES",
    "RETAINED_PRESEEDED_TABLES",
    "ArchiveRegistryError",
    "included_column_names",
    "included_tables_in_fk_order",
    "validate_registry",
]

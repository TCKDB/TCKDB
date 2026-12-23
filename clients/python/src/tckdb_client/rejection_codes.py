"""Machine-readable codes TCKDB reports when it refuses a deposit.

**Generated. Do not edit by hand.** Regenerate with
``conda run -n tckdb_env python backend/scripts/generate_client_rejection_codes.py``;
``backend/tests/api/test_client_rejection_codes_generated.py`` fails if
this file and the server's code catalogue disagree.

Every member is a refusal TCKDB can report with an HTTP 4xx: a deposit
that contradicts chemistry, a query that names a filter the endpoint does
not have, a calculation the depositor does not own, a handle of the wrong
type. They are not all scientific, and that is deliberate -- the subset
that *is* a position about chemistry is documented for humans at
``docs/guides/scientific_check_register.md``, which is where to look for
what such a code asserts, why it refuses rather than warns, and what the
escape hatch is for legitimate chemistry it would otherwise reject. A
code absent from that document is still a real refusal; it simply is not
a claim a referee could argue with.

Deliberately absent: warning codes, which arrive alongside an *accepted*
upload, and trust labels, which are applied at read time and refuse
nothing -- both would be misread as failures under this name. Also absent
are the ``http_<status>`` fallbacks and the generic ``validation_error``
family, which carry nothing the status line does not, and 5xx codes,
which refuse nothing the caller did.

:data:`NON_RETRYABLE_CODES` is the one place a 5xx code appears here, and
it is not an enum member. Those codes are not refusals -- the caller did
nothing wrong -- so there is no branch for a depositor to write. What
there is, is a retry layer that would otherwise replay them: 502 and 503
are transient statuses by default, and a handful of TCKDB's 5xx
conditions are deterministic, so replaying them is a backoff schedule
with no exit. :class:`tckdb_client.retry.RetryPolicy` consults this set
and stops after one attempt. A code it does not recognise is retried
exactly as before, which is the safe direction: giving up on a real blip
is worse than a few wasted attempts.

Using it::

    from tckdb_client import RejectionCode, rejection_code

    try:
        client.upload_reaction(payload)
    except TCKDBHTTPError as exc:
        match rejection_code(exc.code):
            case RejectionCode.REACTION_MASS_BALANCE_FAILED:
                raise                      # the deposit is wrong; do not retry
            case RejectionCode.SPECIES_GEOMETRY_COMPOSITION_MISMATCH:
                payload = repair(payload)  # recoverable
            case None:
                raise                      # a code this client does not know

Use :func:`rejection_code` rather than ``RejectionCode(exc.code)``. A
server is routinely newer than the client pinned against it, and a code
added since this file was generated must not turn a handled refusal into
an unhandled ``ValueError``.

:data:`REJECTION_STATUSES` gives the HTTP status each member arrives at,
which is the retry advice: 422 means nothing was written and a corrected
payload may be resent, 409 means the write reached the database, 404
means the record named is not there, 426 means upgrade this package, and
429 is the one status where retrying the same request unchanged is the
right thing to do.
"""

from __future__ import annotations

from enum import Enum

__all__ = [
    "CONFLICT_REJECTION_CODES",
    "NON_RETRYABLE_CODES",
    "REJECTION_STATUSES",
    "RejectionCode",
    "VALIDATION_REJECTION_CODES",
    "rejection_code",
]


class RejectionCode(str, Enum):
    """A code TCKDB reports in the ``code`` field of a refusal body.

    ``str`` subclass so a member compares equal to the wire string and
    can be used wherever the raw code was.
    """

    ACCOUNT_HAS_CREDENTIAL = "account_has_credential"
    ACCOUNT_INACTIVE = "account_inactive"
    ACCOUNT_REQUEST_GROUP_ACTION_INVALID = "account_request_group_action_invalid"
    ACCOUNT_REQUEST_GROUP_REQUIRED = "account_request_group_required"
    ACCOUNT_REQUEST_NOT_FOUND = "account_request_not_found"
    ACCOUNT_REQUEST_NOT_PENDING = "account_request_not_pending"
    ACCOUNT_REQUESTS_CLOSED = "account_requests_closed"
    ACCOUNT_ROLE_NOT_INVITABLE = "account_role_not_invitable"
    AMBIGUOUS_CONFORMER_SELECTION_LOCATOR = "ambiguous_conformer_selection_locator"
    ANONYMOUS_BODY_TOO_LARGE = "anonymous_body_too_large"
    APPLIED_ENERGY_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH = "applied_energy_correction_source_calculation_owner_mismatch"
    APPLIED_ENERGY_CORRECTION_SOURCE_KEY_UNDECLARED = "applied_energy_correction_source_key_undeclared"
    APPLIED_ENERGY_CORRECTION_VALUE_CONFLICT = "applied_energy_correction_value_conflict"
    APPROVED_RECORD_BASIS_LOST = "approved_record_basis_lost"
    ARRHENIUS_A_UNITS_MOLECULARITY_MISMATCH = "arrhenius_a_units_molecularity_mismatch"
    ARTIFACT_DECOMPRESSED_TOO_LARGE = "artifact_decompressed_too_large"
    ARTIFACT_DECOMPRESSION_FAILED = "artifact_decompression_failed"
    ARTIFACT_EMPTY = "artifact_empty"
    ARTIFACT_ENCODED_PAYLOAD_TOO_LARGE = "artifact_encoded_payload_too_large"
    ARTIFACT_INVALID_BASE64 = "artifact_invalid_base64"
    ARTIFACT_NOT_UTF8_TEXT = "artifact_not_utf8_text"
    ARTIFACT_SHA256_MISMATCH = "artifact_sha256_mismatch"
    ARTIFACT_SIZE_MISMATCH = "artifact_size_mismatch"
    ARTIFACT_TOO_LARGE = "artifact_too_large"
    ARTIFACT_TOTAL_ENCODED_PAYLOAD_TOO_LARGE = "artifact_total_encoded_payload_too_large"
    ARTIFACT_TOTAL_SIZE_TOO_LARGE = "artifact_total_size_too_large"
    ARTIFACT_ZSTD_DECLARATION_MISSING = "artifact_zstd_declaration_missing"
    ASSESSMENT_INPUT_CHECK_LIMIT = "assessment_input_check_limit"
    ATOM_MAP_ATOMS_UNACCOUNTED_FOR = "atom_map_atoms_unaccounted_for"
    ATOM_MAP_CONTRADICTS_IRC_MAPPING = "atom_map_contradicts_irc_mapping"
    ATOM_MAP_ELEMENT_NOT_CONSERVED = "atom_map_element_not_conserved"
    ATOM_MAP_GEOMETRY_UNPARSEABLE = "atom_map_geometry_unparseable"
    ATOM_MAP_INDICES_NOT_GEOMETRY_RELATIVE = "atom_map_indices_not_geometry_relative"
    ATOM_MAP_INFERRED_REQUIRES_NOTE = "atom_map_inferred_requires_note"
    ATOM_MAP_NOT_A_BIJECTION = "atom_map_not_a_bijection"
    ATOM_MAP_PARTICIPANT_NOT_DECLARED = "atom_map_participant_not_declared"
    ATOM_MAP_WITHOUT_TRANSITION_STATE = "atom_map_without_transition_state"
    BAC_TOTAL_REQUIRES_COMPONENTS = "bac_total_requires_components"
    BROWSE_PARAMETER_REMOVED = "browse_parameter_removed"
    BUNDLE_TOO_LARGE = "bundle_too_large"
    BUNDLE_TOO_MANY_RECORDS = "bundle_too_many_records"
    CALCULATION_DEPENDENCY_CYCLE = "calculation_dependency_cycle"
    CALCULATION_GEOMETRY_COMPOSITION_MISMATCH = "calculation_geometry_composition_mismatch"
    CALCULATION_GEOMETRY_CONFORMER_MISMATCH = "calculation_geometry_conformer_mismatch"
    CALCULATION_GEOMETRY_ISOTOPE_MISMATCH = "calculation_geometry_isotope_mismatch"
    CALCULATION_HANDLE_CONFLICT = "calculation_handle_conflict"
    CALCULATION_INPUT_GEOMETRY_MISMATCH = "calculation_input_geometry_mismatch"
    CALCULATION_KEY_UNDECLARED = "calculation_key_undeclared"
    CALCULATION_OUTPUT_LOG_CONTRADICTION = "calculation_output_log_contradiction"
    CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL = "calculation_software_is_workflow_tool"
    CALCULATION_SOFTWARE_RELEASE_REQUIRED = "calculation_software_release_required"
    CANDIDATE_RIGHTS_BASIS_INCOMPATIBLE = "candidate_rights_basis_incompatible"
    CANDIDATE_RIGHTS_BASIS_MISSING = "candidate_rights_basis_missing"
    CANONICAL_PARAMETER_VALUE_REQUIRES_KEY = "canonical_parameter_value_requires_key"
    CHECK_INPUTS_NEEDS_ASSESSMENTS = "check_inputs_needs_assessments"
    CHECK_INPUTS_NOT_SUPPORTED = "check_inputs_not_supported"
    CLIENT_SORT_NOT_SUPPORTED = "client_sort_not_supported"
    COMPOSED_SEARCH_CANDIDATE_LIMIT_EXCEEDED = "composed_search_candidate_limit_exceeded"
    COMPOSED_SEARCH_INVALID_PAGE = "composed_search_invalid_page"
    COMPOSED_SEARCH_PAGINATION_CHANGED = "composed_search_pagination_changed"
    COMPOSED_SEARCH_PAGINATION_STALLED = "composed_search_pagination_stalled"
    COMPOSITE_ASSEMBLED_CANNOT_BE_PRIMARY = "composite_assembled_cannot_be_primary"
    COMPOSITE_ASSEMBLED_NOT_ACCEPTED = "composite_assembled_not_accepted"
    COMPOSITE_E0_INCONSISTENT = "composite_e0_inconsistent"
    COMPOSITE_INPUT_DUPLICATE = "composite_input_duplicate"
    COMPOSITE_INPUT_EDGE_IS_DERIVED = "composite_input_edge_is_derived"
    COMPOSITE_INPUT_GEOMETRY_MISMATCH = "composite_input_geometry_mismatch"
    COMPOSITE_INPUT_LEVEL_MISMATCH = "composite_input_level_mismatch"
    COMPOSITE_INPUT_MISSING = "composite_input_missing"
    COMPOSITE_INPUT_OWNER_MISMATCH = "composite_input_owner_mismatch"
    COMPOSITE_INPUT_REFERENCE_INVALID = "composite_input_reference_invalid"
    COMPOSITE_INPUT_SLOT_UNKNOWN = "composite_input_slot_unknown"
    COMPOSITE_INPUT_TYPE_INVALID = "composite_input_type_invalid"
    COMPOSITE_INPUTS_REQUIRE_ASSEMBLED = "composite_inputs_require_assembled"
    COMPOSITE_LEVEL_NOT_SCHEME_BOUND = "composite_level_not_scheme_bound"
    COMPOSITE_PROGRAM_RUN_REQUIRES_SOFTWARE = "composite_program_run_requires_software"
    COMPOSITE_RESULT_REQUIRES_COMPOSITE_TYPE = "composite_result_requires_composite_type"
    COMPOSITE_SCHEME_MALFORMED = "composite_scheme_malformed"
    COMPOSITE_SCHEME_NAMED_METHOD_NOT_SENDABLE = "composite_scheme_named_method_not_sendable"
    COMPOSITE_SCHEME_NESTED = "composite_scheme_nested"
    COMPOSITE_TERM_POSITION_UNKNOWN = "composite_term_position_unknown"
    COMPOSITE_TERMS_DO_NOT_SUM = "composite_terms_do_not_sum"
    COMPOSITE_TOTAL_MISMATCH = "composite_total_mismatch"
    COMPOSITE_TOTAL_REQUIRED = "composite_total_required"
    COMPOSITE_TYPE_REQUIRES_COMPOSITE_RESULT = "composite_type_requires_composite_result"
    CONFORMER_KEY_UNDECLARED = "conformer_key_undeclared"
    CURATION_POLICY_VERSION_CONFLICT = "curation_policy_version_conflict"
    CURATOR_TASK_NOT_FOUND = "curator_task_not_found"
    CURRENT_PASSWORD_INCORRECT = "current_password_incorrect"
    CURSOR_OFFSET_CONFLICT = "cursor_offset_conflict"
    CURSOR_QUERY_MISMATCH = "cursor_query_mismatch"
    DOI_ALREADY_RECORDED = "doi_already_recorded"
    ELECTRONIC_STATE_LABEL_INVALID = "electronic_state_label_invalid"
    EMAIL_TAKEN = "email_taken"
    ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_NOT_APPLICABLE = "energy_correction_scheme_frequency_level_not_applicable"
    ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_WITHOUT_ENERGY_LEVEL = "energy_correction_scheme_frequency_level_without_energy_level"
    ENERGY_CORRECTION_SCHEME_IDENTITY_CONFLICT = "energy_correction_scheme_identity_conflict"
    ENERGY_CORRECTION_SCHEME_LITERATURE_ALREADY_SET = "energy_correction_scheme_literature_already_set"
    ENERGY_CORRECTION_SCHEME_SOFTWARE_ALREADY_SET = "energy_correction_scheme_software_already_set"
    ENERGY_CORRECTION_SCHEME_WORKFLOW_TOOL_RELEASE_ALREADY_SET = "energy_correction_scheme_workflow_tool_release_already_set"
    ENERGY_TRANSFER_SCOPE_COLUMNS_DISAGREE = "energy_transfer_scope_columns_disagree"
    ENTHALPY_DECLARATION_WITHOUT_CONTENT = "enthalpy_declaration_without_content"
    ENTHALPY_QUANTITY_NOT_STORABLE_HERE = "enthalpy_quantity_not_storable_here"
    ENTHALPY_REFERENCE_KIND_UNRECOGNIZED = "enthalpy_reference_kind_unrecognized"
    EVIDENCE_GAPS_OPEN = "evidence_gaps_open"
    EXPORT_ALL_CAP_EXCEEDED = "export_all_cap_exceeded"
    EXPORT_CHEMKIN_NAMING_POLICY_UNSUPPORTED = "export_chemkin_naming_policy_unsupported"
    EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG = "export_chemkin_species_name_too_long"
    EXPORT_ENERGY_UNIT_UNKNOWN = "export_energy_unit_unknown"
    EXPORT_NO_REACTION_DIRECTION = "export_no_reaction_direction"
    EXPORT_NO_SPECIES_ENTRY = "export_no_species_entry"
    EXPORT_REF_REFERENCE_TIER = "export_ref_reference_tier"
    EXPORT_REF_UNMATCHED = "export_ref_unmatched"
    EXPORT_SEED_EMPTY = "export_seed_empty"
    EXPORT_SEED_UNRESOLVED = "export_seed_unresolved"
    EXPORT_SELECTION_AMBIGUOUS = "export_selection_ambiguous"
    FREQ_LIST_EXCEEDS_GEOMETRY_DEGREES_OF_FREEDOM = "freq_list_exceeds_geometry_degrees_of_freedom"
    FREQ_MODE_INDEX_NOT_UNIQUE = "freq_mode_index_not_unique"
    FREQ_N_IMAG_DISAGREES_WITH_MODES = "freq_n_imag_disagrees_with_modes"
    GEOMETRY_ISOTOPE_SYMBOL_CONFLICT = "geometry_isotope_symbol_conflict"
    GEOMETRY_KEY_UNRESOLVED = "geometry_key_unresolved"
    GEOMETRY_TOO_LARGE = "geometry_too_large"
    GROUP_HAS_MEMBERS = "group_has_members"
    GROUP_MERGE_INTO_SELF = "group_merge_into_self"
    GROUP_NAME_TAKEN = "group_name_taken"
    GROUP_NOT_ACTIVE = "group_not_active"
    GROUP_NOT_FOUND = "group_not_found"
    HANDLE_NOT_FOUND = "handle_not_found"
    HANDLE_TYPE_MISMATCH = "handle_type_mismatch"
    HESSIAN_METHOD_CONTRADICTS_INPUT_DECK = "hessian_method_contradicts_input_deck"
    HESSIAN_NOT_FOUND = "hessian_not_found"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    IDENTITY_RECORD_REJECTED = "identity_record_rejected"
    INCLUDE_NOT_IMPLEMENTED_YET = "include_not_implemented_yet"
    INCLUDE_REFERENCE_NEEDS_SCIENTIFIC_ROUTE = "include_reference_needs_scientific_route"
    INVALID_CURSOR = "invalid_cursor"
    INVALID_FORMULA = "invalid_formula"
    INVALID_HANDLE = "invalid_handle"
    INVALID_IDEMPOTENCY_KEY = "invalid_idempotency_key"
    INVALID_PAGINATION = "invalid_pagination"
    INVALID_PROPERTY_KIND = "invalid_property_kind"
    INVALID_RANGE = "invalid_range"
    INVALID_STRUCTURE_QUERY = "invalid_structure_query"
    INVALID_TEMPERATURE_RANGE = "invalid_temperature_range"
    INVITE_ALREADY_USED = "invite_already_used"
    INVITE_EXPIRED = "invite_expired"
    INVITE_INVALID = "invite_invalid"
    INVITE_NOT_FOUND = "invite_not_found"
    IRC_RESULT_NOT_FOUND = "irc_result_not_found"
    KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP = "kinetics_additive_component_needs_group"
    KINETICS_ARRHENIUS_A_NOT_POSITIVE = "kinetics_arrhenius_a_not_positive"
    KINETICS_ARRHENIUS_SUM_NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
    KINETICS_ARRHENIUS_SUM_UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
    KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE = "kinetics_barrierless_correction_factor_out_of_range"
    KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD = "kinetics_barrierless_field_not_for_method"
    KINETICS_BARRIERLESS_FILE_LABEL_INVALID = "kinetics_barrierless_file_label_invalid"
    KINETICS_BARRIERLESS_ILT_CITES_ILT = "kinetics_barrierless_ilt_cites_ilt"
    KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE = "kinetics_barrierless_ilt_rate_not_citable"
    KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT = "kinetics_barrierless_ilt_rate_not_high_pressure_limit"
    KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION = "kinetics_barrierless_ilt_rate_of_other_reaction"
    KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS = "kinetics_barrierless_method_not_barrierless"
    KINETICS_BARRIERLESS_NOT_COMPUTED = "kinetics_barrierless_not_computed"
    KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID = "kinetics_barrierless_path_coordinate_invalid"
    KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION = "kinetics_barrierless_protocol_contradiction"
    KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION = "kinetics_barrierless_symmetry_contradiction"
    KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE = "kinetics_barrierless_symmetry_incomplete"
    KINETICS_BARRIERLESS_WITH_TRANSITION_STATE = "kinetics_barrierless_with_transition_state"
    KINETICS_BATH_GAS_AT_HIGH_PRESSURE_LIMIT = "kinetics_bath_gas_at_high_pressure_limit"
    KINETICS_BATH_GAS_DUPLICATE_SPECIES = "kinetics_bath_gas_duplicate_species"
    KINETICS_BATH_GAS_MOLE_FRACTION_SUM = "kinetics_bath_gas_mole_fraction_sum"
    KINETICS_DECLARATION_CONTRADICTS_RECORD = "kinetics_declaration_contradicts_record"
    KINETICS_DECLARATION_INVALID = "kinetics_declaration_invalid"
    KINETICS_DECLARATION_VERSION_UNSUPPORTED = "kinetics_declaration_version_unsupported"
    KINETICS_DETERMINATION_INVALID = "kinetics_determination_invalid"
    KINETICS_DETERMINATION_MISMATCH = "kinetics_determination_mismatch"
    KINETICS_ENERGY_LEVEL_CONTRADICTION = "kinetics_energy_level_contradiction"
    KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH = "kinetics_interpretation_conformer_selection_owner_mismatch"
    KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH = "kinetics_interpretation_statmech_owner_mismatch"
    KINETICS_PROTOCOL_CALCULATION_OWNER_MISMATCH = "kinetics_protocol_calculation_owner_mismatch"
    KINETICS_REACTION_PATH_POINT_INVALID = "kinetics_reaction_path_point_invalid"
    KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS = "kinetics_reaction_path_scan_needs_barrierless"
    KINETICS_SELECTION_POPULATION_TOO_LARGE = "kinetics_selection_population_too_large"
    LAST_ADMIN_DEMOTION = "last_admin_demotion"
    LAST_GROUP_MEMBERSHIP = "last_group_membership"
    LEVEL_OF_THEORY_HANDLE_CONFLICT = "level_of_theory_handle_conflict"
    LEVEL_OF_THEORY_METHOD_IS_COMPOUND = "level_of_theory_method_is_compound"
    LEVEL_OF_THEORY_METHOD_WITH_COMPOSITE_SCHEME = "level_of_theory_method_with_composite_scheme"
    LEVEL_OF_THEORY_REQUIRES_METHOD_OR_COMPOSITE_SCHEME = "level_of_theory_requires_method_or_composite_scheme"
    LIMIT_TOO_LARGE = "limit_too_large"
    LOWEST_ENERGY_ACROSS_LEVELS = "lowest_energy_across_levels"
    LOWEST_ENERGY_UNAVAILABLE = "lowest_energy_unavailable"
    MACHINE_REVIEW_CURATOR_REQUESTS_DISABLED = "machine_review_curator_requests_disabled"
    MACHINE_REVIEW_DISABLED = "machine_review_disabled"
    MACHINE_REVIEW_JOB_CONFLICT = "machine_review_job_conflict"
    MACHINE_REVIEW_JOB_NOT_CANCELLABLE = "machine_review_job_not_cancellable"
    MACHINE_REVIEW_JOB_NOT_FOUND = "machine_review_job_not_found"
    MACHINE_REVIEW_JOB_NOT_OWNED = "machine_review_job_not_owned"
    MACHINE_REVIEW_LESSON_NOT_FOUND = "machine_review_lesson_not_found"
    MACHINE_REVIEW_LESSON_RETIRED = "machine_review_lesson_retired"
    MACHINE_REVIEW_LESSON_UNKNOWN_CHECK_CODE = "machine_review_lesson_unknown_check_code"
    MACHINE_REVIEW_MODE_OFF = "machine_review_mode_off"
    MACHINE_REVIEW_NOT_ALLOWED_FOR_USER = "machine_review_not_allowed_for_user"
    MACHINE_REVIEW_PROVIDER_NOT_CONFIGURED = "machine_review_provider_not_configured"
    MACHINE_REVIEW_REMOTE_RUNNER_UNAVAILABLE = "machine_review_remote_runner_unavailable"
    MANIFEST_ALREADY_FROZEN = "manifest_already_frozen"
    MANIFEST_NOT_FROZEN = "manifest_not_frozen"
    MICRO_REACTION_KEY_UNDECLARED = "micro_reaction_key_undeclared"
    MISSING_FILTER = "missing_filter"
    MISSING_IDENTIFIER = "missing_identifier"
    MISSING_REACTION_SEARCH_FILTER = "missing_reaction_search_filter"
    MISSING_STRUCTURE_QUERY = "missing_structure_query"
    MISSING_VERSION_PARENT = "missing_version_parent"
    ML_EXPORT_ALL_CAP_EXCEEDED = "ml_export_all_cap_exceeded"
    ML_EXPORT_LOT_UNRESOLVED = "ml_export_lot_unresolved"
    ML_EXPORT_SEED_EMPTY = "ml_export_seed_empty"
    ML_EXPORT_SEED_UNRESOLVED = "ml_export_seed_unresolved"
    MULTIPLE_STRUCTURE_QUERIES = "multiple_structure_queries"
    N_IMAG_CONTRADICTS_MINIMUM = "n_imag_contradicts_minimum"
    NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT = "network_channel_high_pressure_kinetics_without_ilt"
    NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE = "network_channel_ilt_kinetics_not_citable"
    NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT = "network_channel_ilt_kinetics_not_high_pressure_limit"
    NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH = "network_channel_ilt_kinetics_reaction_mismatch"
    NETWORK_CHANNEL_ILT_KINETICS_REQUIRED = "network_channel_ilt_kinetics_required"
    NETWORK_CHANNEL_KEY_UNDECLARED = "network_channel_key_undeclared"
    NETWORK_CHANNEL_KIND_MISMATCH = "network_channel_kind_mismatch"
    NETWORK_CHANNEL_TREATMENT_INCONSISTENT = "network_channel_treatment_inconsistent"
    NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED = "network_channel_treatment_path_undeclared"
    NETWORK_DECLARATION_INVALID = "network_declaration_invalid"
    NETWORK_DECLARATION_VERSION_UNSUPPORTED = "network_declaration_version_unsupported"
    NETWORK_ENERGY_SOURCE_SUBJECT_MISMATCH = "network_energy_source_subject_mismatch"
    NETWORK_ENERGY_SOURCE_TYPE_MISMATCH = "network_energy_source_type_mismatch"
    NETWORK_EXPORT_BODY_TOO_LARGE = "network_export_body_too_large"
    NETWORK_EXPORT_CHOICE_NOT_ALLOWED = "network_export_choice_not_allowed"
    NETWORK_EXPORT_MANIFEST_INVALID = "network_export_manifest_invalid"
    NETWORK_EXPORT_MANIFEST_STALE = "network_export_manifest_stale"
    NETWORK_EXPORT_REPRESENTATION_CHOICE_INVALID = "network_export_representation_choice_invalid"
    NETWORK_EXPORT_UNSUPPORTED_FORM = "network_export_unsupported_form"
    NETWORK_KINETICS_BATCH_EVALUATE_GRID_TOO_LARGE = "network_kinetics_batch_evaluate_grid_too_large"
    NETWORK_KINETICS_EVALUATE_GRID_TOO_LARGE = "network_kinetics_evaluate_grid_too_large"
    NETWORK_KINETICS_EVALUATE_INVALID_POINT = "network_kinetics_evaluate_invalid_point"
    NETWORK_KINETICS_EVALUATE_MISSING_PRESSURE = "network_kinetics_evaluate_missing_pressure"
    NETWORK_KINETICS_EVALUATE_MISSING_TEMPERATURE = "network_kinetics_evaluate_missing_temperature"
    NETWORK_KINETICS_EVALUATE_MODEL_KIND_NOT_SUPPORTED = "network_kinetics_evaluate_model_kind_not_supported"
    NETWORK_KINETICS_RATE_UNITS_MISSING = "network_kinetics_rate_units_missing"
    NETWORK_SELECTION_POPULATION_TOO_LARGE = "network_selection_population_too_large"
    NETWORK_SELECTION_SNAPSHOT_TOO_LARGE = "network_selection_snapshot_too_large"
    NETWORK_SOLVE_BATH_GAS_MISSING = "network_solve_bath_gas_missing"
    NETWORK_SOLVE_METHOD_MISSING = "network_solve_method_missing"
    NETWORK_SOLVE_METHOD_NOTE_MISSING = "network_solve_method_note_missing"
    NETWORK_SOLVE_REPORTED_REQUIRES_LITERATURE = "network_solve_reported_requires_literature"
    NETWORK_SOLVE_SOFTWARE_MISSING = "network_solve_software_missing"
    NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES = "network_solve_transport_no_lennard_jones"
    NETWORK_SOLVE_TRANSPORT_NOT_CITABLE = "network_solve_transport_not_citable"
    NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH = "network_solve_transport_species_mismatch"
    NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE = "network_solve_transport_species_outside_solve"
    NETWORK_SOLVE_TRANSPORT_UNDECLARED = "network_solve_transport_undeclared"
    NETWORK_STATE_DUPLICATE_COMPOSITION = "network_state_duplicate_composition"
    NETWORK_STATE_DUPLICATE_PARTICIPANT = "network_state_duplicate_participant"
    NETWORK_STATE_ENERGY_SUM_MISMATCH = "network_state_energy_sum_mismatch"
    NETWORK_STATE_KEY_UNDECLARED = "network_state_key_undeclared"
    NETWORK_STATE_SURFACE_MISMATCH = "network_state_surface_mismatch"
    NETWORK_STATE_SURFACE_UNDETERMINED = "network_state_surface_undetermined"
    NETWORK_TABLE_AXIS_UNITS_NOT_BAR_KELVIN = "network_table_axis_units_not_bar_kelvin"
    NETWORK_TABLE_ORIGIN_REFIT = "network_table_origin_refit"
    NETWORK_TABLE_POINT_DUPLICATE = "network_table_point_duplicate"
    NETWORK_TABLE_POINT_NOT_POSITIVE_FINITE = "network_table_point_not_positive_finite"
    NETWORK_TABLE_POINT_OUTSIDE_STATED_RANGE = "network_table_point_outside_stated_range"
    NETWORK_TABLE_RATE_UNITS_CONTRADICT_ORDER = "network_table_rate_units_contradict_order"
    NETWORK_TABLE_RATE_UNITS_MISSING = "network_table_rate_units_missing"
    NETWORK_WELL_NOT_SINGLE_SPECIES = "network_well_not_single_species"
    NON_FINITE_VALUE = "non_finite_value"
    OBSERVATION_IDENTITY_ALREADY_SET = "observation_identity_already_set"
    OBSERVATION_IDENTITY_ATTACH_REQUIRES_SUBMISSION = "observation_identity_attach_requires_submission"
    OBSERVATION_IDENTITY_HINT_CONFLICT = "observation_identity_hint_conflict"
    OBSERVATION_IDENTITY_TARGET_NOT_GROUND_STATE_MINIMUM = "observation_identity_target_not_ground_state_minimum"
    OFFSET_TOO_LARGE = "offset_too_large"
    ORCID_TAKEN = "orcid_taken"
    ORIENTATION_REQUIRES_REACTION_SIDES = "orientation_requires_reaction_sides"
    OUTPUT_LOG_SIGNATURE_UNRECOGNIZED = "output_log_signature_unrecognized"
    OWNER_MISSING = "owner_missing"
    PARAMETER_RENAMED = "parameter_renamed"
    PARAMETER_VALUE_REQUIRES_KEY = "parameter_value_requires_key"
    PATH_SEARCH_RESULT_NOT_FOUND = "path_search_result_not_found"
    POST_SEARCH_FIELDS_MUST_BE_IN_BODY = "post_search_fields_must_be_in_body"
    PRESSURE_ALIAS_CONFLICT = "pressure_alias_conflict"
    QUERY_TOO_EXPENSIVE = "query_too_expensive"
    RATE_LIMIT_EXCEEDED = "rate_limit_exceeded"
    RATIONALE_REQUIRED = "rationale_required"
    REACTANT_SIDE_NOT_A_SIDE_OF_ENTRY = "reactant_side_not_a_side_of_entry"
    REACTION_CHARGE_NOT_CONSERVED = "reaction_charge_not_conserved"
    REACTION_ENTRY_HANDLE_CONFLICT = "reaction_entry_handle_conflict"
    REACTION_ENTRY_NULL_REACTION = "reaction_entry_null_reaction"
    REACTION_FAMILY_CONFLICT = "reaction_family_conflict"
    REACTION_FAMILY_NEAR_MATCH = "reaction_family_near_match"
    REACTION_HANDLE_CONFLICT = "reaction_handle_conflict"
    REACTION_MASS_BALANCE_FAILED = "reaction_mass_balance_failed"
    REACTION_REVERSIBLE_PARAMETER_REMOVED = "reaction_reversible_parameter_removed"
    RECORD_DELETED = "record_deleted"
    RECORD_DELETION_CITED = "record_deletion_cited"
    RECORD_DELETION_IN_PUBLISHED_RELEASE = "record_deletion_in_published_release"
    RECORD_DELETION_TYPE_NOT_SUPPORTED = "record_deletion_type_not_supported"
    RECORD_HAS_EVIDENCE_GAPS = "record_has_evidence_gaps"
    RECORD_HAS_NO_SUBJECT = "record_has_no_subject"
    RECORD_IMMUTABLE = "record_immutable"
    RECORD_IS_REFERENCE_TIER = "record_is_reference_tier"
    RECORD_NOT_APPROVED = "record_not_approved"
    RECORD_NOT_FOUND = "record_not_found"
    RECORD_REF_NOT_SELECTABLE = "record_ref_not_selectable"
    RECORD_SELF_APPROVAL = "record_self_approval"
    RECORD_SELF_CHECK = "record_self_check"
    RECORD_SUBJECT_MISMATCH = "record_subject_mismatch"
    RECORD_TYPE_NOT_REVIEWABLE = "record_type_not_reviewable"
    RECORD_TYPE_NOT_SELECTABLE = "record_type_not_selectable"
    REFERENCE_CONFLICT = "reference_conflict"
    REFERENCE_PAGING_REQUIRES_INCLUDE_REFERENCE = "reference_paging_requires_include_reference"
    REFERENCE_RECORD_NOT_APPROVABLE = "reference_record_not_approvable"
    RELATIVE_CONFORMER_ENERGY_COMPARE_IDENTICAL_PROTOCOLS = "relative_conformer_energy_compare_identical_protocols"
    RELATIVE_CONFORMER_ENERGY_POPULATION_TOO_LARGE = "relative_conformer_energy_population_too_large"
    RELATIVE_CONFORMER_ENERGY_SCOPE_OWNER_MISMATCH = "relative_conformer_energy_scope_owner_mismatch"
    RELATIVE_CONFORMER_ENERGY_UNSUPPORTED = "relative_conformer_energy_unsupported"
    RELEASE_NOT_DRAFT = "release_not_draft"
    RELEASE_NOT_PUBLISHED = "release_not_published"
    RELEASE_SCOPING_NOT_IMPLEMENTED = "release_scoping_not_implemented"
    RELEASE_SELECTION_REFERENCE_TIER = "release_selection_reference_tier"
    RELEASE_SELECTS_NOTHING = "release_selects_nothing"
    RELEASE_TAG_TAKEN = "release_tag_taken"
    REQUEST_BODY_TOO_LARGE = "request_body_too_large"
    REQUIRED_SOURCES_NOT_APPROVED = "required_sources_not_approved"
    RIGHTS_ATTESTATION_NOT_DEPOSITOR = "rights_attestation_not_depositor"
    RIGHTS_ATTESTATION_REQUIRES_CURATOR = "rights_attestation_requires_curator"
    RIGHTS_BASIS_INCOMPATIBLE = "rights_basis_incompatible"
    RIGHTS_BASIS_MISSING = "rights_basis_missing"
    RIGHTS_LICENSE_BLANK = "rights_license_blank"
    RIGHTS_SOURCE_TERMS_REQUIRED = "rights_source_terms_required"
    SCAN_RESULT_NOT_FOUND = "scan_result_not_found"
    SCF_STABILITY_SOURCE_CALCULATION_OWNER_MISMATCH = "scf_stability_source_calculation_owner_mismatch"
    SCF_STABILITY_SOURCE_CONFORMER_UNANCHORED = "scf_stability_source_conformer_unanchored"
    SCF_STABILITY_SOURCE_CYCLE = "scf_stability_source_cycle"
    SCF_STABILITY_SOURCE_GEOMETRY_MISMATCH = "scf_stability_source_geometry_mismatch"
    SELECTION_ALREADY_STANDS = "selection_already_stands"
    SELECTION_ALREADY_SUPERSEDED = "selection_already_superseded"
    SELECTION_NO_LONGER_APPROVED = "selection_no_longer_approved"
    SELECTION_SOURCE_WITHDRAWN = "selection_source_withdrawn"
    SMILES_TOO_LONG = "smiles_too_long"
    SP_ENERGY_COMPONENT_DERIVED = "sp_energy_component_derived"
    SP_ENERGY_COMPONENT_DUPLICATE = "sp_energy_component_duplicate"
    SP_ENERGY_COMPONENT_NOT_ON_SP = "sp_energy_component_not_on_sp"
    SP_ENERGY_COMPONENT_TOTAL_MISMATCH = "sp_energy_component_total_mismatch"
    SP_ENERGY_COMPONENTS_DO_NOT_SUM = "sp_energy_components_do_not_sum"
    SP_ENERGY_COMPONENTS_REQUIRE_ENERGY = "sp_energy_components_require_energy"
    SPECIES_ENTRY_HANDLE_CONFLICT = "species_entry_handle_conflict"
    SPECIES_ENTRY_REF_CONTRADICTS_QUERY = "species_entry_ref_contradicts_query"
    SPECIES_GEOMETRY_COMPOSITION_MISMATCH = "species_geometry_composition_mismatch"
    SPECIES_GEOMETRY_ISOTOPE_MISMATCH = "species_geometry_isotope_mismatch"
    SPECIES_HANDLE_CONFLICT = "species_handle_conflict"
    SPECIES_KEY_UNDECLARED = "species_key_undeclared"
    SPECIES_KIND_CONFLICT = "species_kind_conflict"
    SPECIES_MULTIPLICITY_PARITY_MISMATCH = "species_multiplicity_parity_mismatch"
    SPECIES_NAME_DUPLICATE = "species_name_duplicate"
    SPECIES_NAME_INVALID = "species_name_invalid"
    SPECIES_NAME_QUERY_INVALID = "species_name_query_invalid"
    SPECIES_SMILES_CHARGE_MISMATCH = "species_smiles_charge_mismatch"
    SPECIES_SMILES_DATIVE_ACCEPTOR_HYDROGENS = "species_smiles_dative_acceptor_hydrogens"
    SPECIES_SMILES_HYDROGEN_DATIVE_DONOR = "species_smiles_hydrogen_dative_donor"
    SPECIES_SMILES_HYDROGEN_FOLDED = "species_smiles_hydrogen_folded"
    SPECIES_SMILES_INVALID = "species_smiles_invalid"
    SPECIES_STEREO_CONTRADICTION = "species_stereo_contradiction"
    SPECIES_STEREO_LABEL_INVALID = "species_stereo_label_invalid"
    SPECIES_STEREO_ON_NON_ELEMENT_BOND = "species_stereo_on_non_element_bond"
    STATE_CONFLICT = "state_conflict"
    STATMECH_CALCULATION_KEY_UNDECLARED = "statmech_calculation_key_undeclared"
    STATMECH_ENERGY_LEVEL_AMBIGUOUS = "statmech_energy_level_ambiguous"
    STATMECH_ENERGY_LEVEL_CONTRADICTION = "statmech_energy_level_contradiction"
    STATMECH_ENERGY_LEVEL_REQUIRES_SP = "statmech_energy_level_requires_sp"
    STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED = "statmech_energy_sp_and_composite_linked"
    STATMECH_MODEL_DECLARATION_INVALID = "statmech_model_declaration_invalid"
    STATMECH_MODEL_DECLARATION_MISMATCH = "statmech_model_declaration_mismatch"
    STATMECH_MODEL_DECLARATION_VERSION_UNSUPPORTED = "statmech_model_declaration_version_unsupported"
    STATMECH_ROLE_DUPLICATE = "statmech_role_duplicate"
    STATMECH_SELECTION_BOUND_EXCEEDED = "statmech_selection_bound_exceeded"
    STATMECH_SELECTION_SCOPE_OWNER_MISMATCH = "statmech_selection_scope_owner_mismatch"
    STATMECH_SELECTION_UNSUPPORTED = "statmech_selection_unsupported"
    STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH = "statmech_source_calculation_owner_mismatch"
    STATMECH_SOURCE_ROLE_TYPE_MISMATCH = "statmech_source_role_type_mismatch"
    STATMECH_SP_GEOMETRY_MISMATCH = "statmech_sp_geometry_mismatch"
    STATMECH_SUBJECT_NOT_EXACTLY_ONE = "statmech_subject_not_exactly_one"
    STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH = "statmech_torsion_scan_calculation_owner_mismatch"
    STORED_SPECIES_SMILES_UNPARSEABLE = "stored_species_smiles_unparseable"
    STRUCTURE_DECLARATION_INVALID = "structure_declaration_invalid"
    STRUCTURE_DECLARATION_VERSION_UNSUPPORTED = "structure_declaration_version_unsupported"
    STRUCTURE_DETERMINATION_INVALID = "structure_determination_invalid"
    STRUCTURE_DETERMINATION_MISMATCH = "structure_determination_mismatch"
    STRUCTURE_FINDING_ADJUDICATION_NEEDS_TARGET = "structure_finding_adjudication_needs_target"
    STRUCTURE_FINDING_ALREADY_SETTLED = "structure_finding_already_settled"
    STRUCTURE_FINDING_CORRECTION_NEEDS_ADJUDICATION = "structure_finding_correction_needs_adjudication"
    STRUCTURE_FINDING_CORRECTION_SUBJECT_MISMATCH = "structure_finding_correction_subject_mismatch"
    STRUCTURE_FINDING_DISMISSAL_NEEDS_TARGET = "structure_finding_dismissal_needs_target"
    STRUCTURE_FINDING_LITERATURE_UNIDENTIFIED = "structure_finding_literature_unidentified"
    STRUCTURE_FINDING_RATIONALE_REQUIRED = "structure_finding_rationale_required"
    STRUCTURE_FINDING_REFERENCE_INVALID = "structure_finding_reference_invalid"
    STRUCTURE_FINDING_REFERENCE_NOT_FOUND = "structure_finding_reference_not_found"
    STRUCTURE_FINDING_ROLE_MISMATCH = "structure_finding_role_mismatch"
    STRUCTURE_FINDING_SCOPE_SUBJECT_MISMATCH = "structure_finding_scope_subject_mismatch"
    STRUCTURE_FINDING_SUBJECT_NOT_FOUND = "structure_finding_subject_not_found"
    STRUCTURE_SELECTION_EVIDENCE_TOO_LARGE = "structure_selection_evidence_too_large"
    STRUCTURE_SELECTION_MANIFEST_TOO_LARGE = "structure_selection_manifest_too_large"
    STRUCTURE_SELECTION_POPULATION_TOO_LARGE = "structure_selection_population_too_large"
    STRUCTURE_SELECTION_TRAVERSAL_TOO_DEEP = "structure_selection_traversal_too_deep"
    STRUCTURE_SELECTION_UNSUPPORTED = "structure_selection_unsupported"
    SUBJECT_TYPE_MISMATCH = "subject_type_mismatch"
    SUBMISSION_APPROVAL_BLOCKED = "submission_approval_blocked"
    SUBMISSION_HAS_NO_APPROVABLE_RECORD = "submission_has_no_approvable_record"
    SUBMISSION_REJECTION_BLOCKED = "submission_rejection_blocked"
    SUBMISSION_REVIEW_INCOMPLETE = "submission_review_incomplete"
    SUBMISSION_SELF_APPROVAL = "submission_self_approval"
    SUBMISSION_SUPERSEDE_NOT_OWNER = "submission_supersede_not_owner"
    SUPERSEDED_RECORD_NOT_APPROVABLE = "superseded_record_not_approvable"
    SUPERSEDES_SAME_RECORD = "supersedes_same_record"
    TCKDB_CLIENT_VERSION_INVALID = "tckdb_client_version_invalid"
    TCKDB_CLIENT_VERSION_MISSING = "tckdb_client_version_missing"
    TCKDB_CLIENT_VERSION_UNSUPPORTED = "tckdb_client_version_unsupported"
    TERM_SYMBOL_INVALID = "term_symbol_invalid"
    THERMO_DECLARATION_INVALID = "thermo_declaration_invalid"
    THERMO_DECLARED_BY_RECORD_INCOHERENT = "thermo_declared_by_record_incoherent"
    THERMO_DECLARED_BY_TARGET_INCOHERENT = "thermo_declared_by_target_incoherent"
    THERMO_ENERGY_LEVEL_AMBIGUOUS = "thermo_energy_level_ambiguous"
    THERMO_ENERGY_LEVEL_CONTRADICTION = "thermo_energy_level_contradiction"
    THERMO_ENERGY_LEVEL_REQUIRES_SP = "thermo_energy_level_requires_sp"
    THERMO_ENERGY_SP_AND_COMPOSITE_LINKED = "thermo_energy_sp_and_composite_linked"
    THERMO_PROTOCOL_CALCULATION_OWNER_MISMATCH = "thermo_protocol_calculation_owner_mismatch"
    THERMO_PROTOCOL_VERSION_UNSUPPORTED = "thermo_protocol_version_unsupported"
    THERMO_RECIPE_NAME_LISTED = "thermo_recipe_name_listed"
    THERMO_ROLE_DUPLICATE = "thermo_role_duplicate"
    THERMO_SELECTION_CONDITION_CONFLICT = "thermo_selection_condition_conflict"
    THERMO_SELECTION_POPULATION_TOO_LARGE = "thermo_selection_population_too_large"
    THERMO_SOURCE_CALCULATION_OWNER_MISMATCH = "thermo_source_calculation_owner_mismatch"
    THERMO_SOURCE_ROLE_TYPE_MISMATCH = "thermo_source_role_type_mismatch"
    THERMO_SP_GEOMETRY_MISMATCH = "thermo_sp_geometry_mismatch"
    THERMO_STATMECH_OWNER_MISMATCH = "thermo_statmech_owner_mismatch"
    THERMO_TARGET_GROUP_NOT_ALLOWED = "thermo_target_group_not_allowed"
    THERMO_TARGET_GROUP_OWNER_MISMATCH = "thermo_target_group_owner_mismatch"
    THERMO_TARGET_GROUP_REQUIRED = "thermo_target_group_required"
    THERMOML_DOI_CONFLICT = "thermoml_doi_conflict"
    THERMOML_FILE_TOO_LARGE = "thermoml_file_too_large"
    THERMOML_INVALID_BASE64 = "thermoml_invalid_base64"
    THERMOML_NO_SUPPORTED_CONTENT = "thermoml_no_supported_content"
    THERMOML_SCHEMA_INVALID = "thermoml_schema_invalid"
    TOO_MANY_ELEMENT_SYMBOLS = "too_many_element_symbols"
    TRANSITION_STATE_CALCULATION_CONFORMER_KEY = "transition_state_calculation_conformer_key"
    TRANSITION_STATE_CALCULATION_SPECIES_GEOMETRY = "transition_state_calculation_species_geometry"
    TRANSITION_STATE_CHARGE_MISMATCH = "transition_state_charge_mismatch"
    TRANSITION_STATE_COMPOSITION_MISMATCH = "transition_state_composition_mismatch"
    TRANSITION_STATE_IRC_MAPPING_ELEMENT_MISMATCH = "transition_state_irc_mapping_element_mismatch"
    TRANSITION_STATE_KEY_UNDECLARED = "transition_state_key_undeclared"
    TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH = "transition_state_multiplicity_parity_mismatch"
    TRANSITION_STATE_NO_IMAGINARY_MODE = "transition_state_no_imaginary_mode"
    TRANSITION_STATE_REACTION_COORDINATE_AMBIGUOUS = "transition_state_reaction_coordinate_ambiguous"
    TRANSITION_STATE_REACTION_COORDINATE_NOT_DESIGNATED = "transition_state_reaction_coordinate_not_designated"
    TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH = "transport_source_calculation_owner_mismatch"
    TS_ENERGY_ORDERING_SOURCE_TYPE_MISMATCH = "ts_energy_ordering_source_type_mismatch"
    TS_ENERGY_ORDERING_STATED_ENERGY_MISMATCH = "ts_energy_ordering_stated_energy_mismatch"
    UNIQUE_CONFLICT = "unique_conflict"
    UNKNOWN_CALCULATION_ARTIFACT_REF = "unknown_calculation_artifact_ref"
    UNKNOWN_CALCULATION_REF = "unknown_calculation_ref"
    UNKNOWN_CONFORMER_GROUP_REF = "unknown_conformer_group_ref"
    UNKNOWN_CONFORMER_SELECTION = "unknown_conformer_selection"
    UNKNOWN_CURATION_POLICY = "unknown_curation_policy"
    UNKNOWN_ELEMENT_SYMBOL = "unknown_element_symbol"
    UNKNOWN_INCLUDE_TOKEN = "unknown_include_token"
    UNKNOWN_KINETICS_DETERMINATION_REF = "unknown_kinetics_determination_ref"
    UNKNOWN_KINETICS_REF = "unknown_kinetics_ref"
    UNKNOWN_MANIFEST_SCHEMA = "unknown_manifest_schema"
    UNKNOWN_NETWORK_CHANNEL = "unknown_network_channel"
    UNKNOWN_NETWORK_KINETICS_REF = "unknown_network_kinetics_ref"
    UNKNOWN_NETWORK_SOLVE_REF = "unknown_network_solve_ref"
    UNKNOWN_QUERY_PARAMETER = "unknown_query_parameter"
    UNKNOWN_RECORD = "unknown_record"
    UNKNOWN_RECORD_TYPE = "unknown_record_type"
    UNKNOWN_RELEASE = "unknown_release"
    UNKNOWN_RELEASE_ARTIFACT = "unknown_release_artifact"
    UNKNOWN_SELECTION = "unknown_selection"
    UNKNOWN_STATMECH_CANDIDATE_REF = "unknown_statmech_candidate_ref"
    UNKNOWN_STATMECH_REF = "unknown_statmech_ref"
    UNKNOWN_STRUCTURE_DETERMINATION_REF = "unknown_structure_determination_ref"
    UNKNOWN_STRUCTURE_MEMBER_REF = "unknown_structure_member_ref"
    UNKNOWN_TRANSITION_STATE_ENTRY_REF = "unknown_transition_state_entry_ref"
    UNKNOWN_TRANSPORT_REF = "unknown_transport_ref"
    UNSAFE_LOWEST_ENERGY_COMPARISON = "unsafe_lowest_energy_comparison"
    UNSUPPORTED_FILTER = "unsupported_filter"
    UNSUPPORTED_RANKING_FOR_CALCULATION_TYPE = "unsupported_ranking_for_calculation_type"
    UNSUPPORTED_REACTION_MOLECULARITY = "unsupported_reaction_molecularity"
    UNSUPPORTED_RELEASE_RECORD_TYPE = "unsupported_release_record_type"
    USER_NOT_FOUND = "user_not_found"
    USERNAME_TAKEN = "username_taken"
    WITHDRAW_REASON_REQUIRED = "withdraw_reason_required"


#: Codes carried by an HTTP 422: the payload was refused before
#: anything was written, so nothing was stored and a corrected
#: payload may be sent again under the same idempotency key.
VALIDATION_REJECTION_CODES: frozenset[RejectionCode] = frozenset(
    {
        RejectionCode.ACCOUNT_REQUEST_GROUP_ACTION_INVALID,
        RejectionCode.ACCOUNT_REQUEST_GROUP_REQUIRED,
        RejectionCode.AMBIGUOUS_CONFORMER_SELECTION_LOCATOR,
        RejectionCode.APPLIED_ENERGY_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
        RejectionCode.APPLIED_ENERGY_CORRECTION_SOURCE_KEY_UNDECLARED,
        RejectionCode.APPLIED_ENERGY_CORRECTION_VALUE_CONFLICT,
        RejectionCode.ARRHENIUS_A_UNITS_MOLECULARITY_MISMATCH,
        RejectionCode.ARTIFACT_DECOMPRESSED_TOO_LARGE,
        RejectionCode.ARTIFACT_DECOMPRESSION_FAILED,
        RejectionCode.ARTIFACT_EMPTY,
        RejectionCode.ARTIFACT_ENCODED_PAYLOAD_TOO_LARGE,
        RejectionCode.ARTIFACT_INVALID_BASE64,
        RejectionCode.ARTIFACT_NOT_UTF8_TEXT,
        RejectionCode.ARTIFACT_SHA256_MISMATCH,
        RejectionCode.ARTIFACT_SIZE_MISMATCH,
        RejectionCode.ARTIFACT_TOO_LARGE,
        RejectionCode.ARTIFACT_TOTAL_ENCODED_PAYLOAD_TOO_LARGE,
        RejectionCode.ARTIFACT_TOTAL_SIZE_TOO_LARGE,
        RejectionCode.ARTIFACT_ZSTD_DECLARATION_MISSING,
        RejectionCode.ASSESSMENT_INPUT_CHECK_LIMIT,
        RejectionCode.ATOM_MAP_ATOMS_UNACCOUNTED_FOR,
        RejectionCode.ATOM_MAP_CONTRADICTS_IRC_MAPPING,
        RejectionCode.ATOM_MAP_ELEMENT_NOT_CONSERVED,
        RejectionCode.ATOM_MAP_GEOMETRY_UNPARSEABLE,
        RejectionCode.ATOM_MAP_INDICES_NOT_GEOMETRY_RELATIVE,
        RejectionCode.ATOM_MAP_INFERRED_REQUIRES_NOTE,
        RejectionCode.ATOM_MAP_NOT_A_BIJECTION,
        RejectionCode.ATOM_MAP_PARTICIPANT_NOT_DECLARED,
        RejectionCode.ATOM_MAP_WITHOUT_TRANSITION_STATE,
        RejectionCode.BAC_TOTAL_REQUIRES_COMPONENTS,
        RejectionCode.BROWSE_PARAMETER_REMOVED,
        RejectionCode.BUNDLE_TOO_MANY_RECORDS,
        RejectionCode.CALCULATION_GEOMETRY_COMPOSITION_MISMATCH,
        RejectionCode.CALCULATION_GEOMETRY_CONFORMER_MISMATCH,
        RejectionCode.CALCULATION_GEOMETRY_ISOTOPE_MISMATCH,
        RejectionCode.CALCULATION_HANDLE_CONFLICT,
        RejectionCode.CALCULATION_INPUT_GEOMETRY_MISMATCH,
        RejectionCode.CALCULATION_KEY_UNDECLARED,
        RejectionCode.CALCULATION_OUTPUT_LOG_CONTRADICTION,
        RejectionCode.CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL,
        RejectionCode.CALCULATION_SOFTWARE_RELEASE_REQUIRED,
        RejectionCode.CANDIDATE_RIGHTS_BASIS_INCOMPATIBLE,
        RejectionCode.CANDIDATE_RIGHTS_BASIS_MISSING,
        RejectionCode.CANONICAL_PARAMETER_VALUE_REQUIRES_KEY,
        RejectionCode.CHECK_INPUTS_NEEDS_ASSESSMENTS,
        RejectionCode.CHECK_INPUTS_NOT_SUPPORTED,
        RejectionCode.CLIENT_SORT_NOT_SUPPORTED,
        RejectionCode.COMPOSED_SEARCH_CANDIDATE_LIMIT_EXCEEDED,
        RejectionCode.COMPOSED_SEARCH_INVALID_PAGE,
        RejectionCode.COMPOSED_SEARCH_PAGINATION_CHANGED,
        RejectionCode.COMPOSED_SEARCH_PAGINATION_STALLED,
        RejectionCode.COMPOSITE_ASSEMBLED_CANNOT_BE_PRIMARY,
        RejectionCode.COMPOSITE_ASSEMBLED_NOT_ACCEPTED,
        RejectionCode.COMPOSITE_E0_INCONSISTENT,
        RejectionCode.COMPOSITE_INPUT_DUPLICATE,
        RejectionCode.COMPOSITE_INPUT_EDGE_IS_DERIVED,
        RejectionCode.COMPOSITE_INPUT_GEOMETRY_MISMATCH,
        RejectionCode.COMPOSITE_INPUT_LEVEL_MISMATCH,
        RejectionCode.COMPOSITE_INPUT_MISSING,
        RejectionCode.COMPOSITE_INPUT_OWNER_MISMATCH,
        RejectionCode.COMPOSITE_INPUT_REFERENCE_INVALID,
        RejectionCode.COMPOSITE_INPUT_SLOT_UNKNOWN,
        RejectionCode.COMPOSITE_INPUT_TYPE_INVALID,
        RejectionCode.COMPOSITE_INPUTS_REQUIRE_ASSEMBLED,
        RejectionCode.COMPOSITE_LEVEL_NOT_SCHEME_BOUND,
        RejectionCode.COMPOSITE_PROGRAM_RUN_REQUIRES_SOFTWARE,
        RejectionCode.COMPOSITE_RESULT_REQUIRES_COMPOSITE_TYPE,
        RejectionCode.COMPOSITE_SCHEME_MALFORMED,
        RejectionCode.COMPOSITE_SCHEME_NAMED_METHOD_NOT_SENDABLE,
        RejectionCode.COMPOSITE_SCHEME_NESTED,
        RejectionCode.COMPOSITE_TERM_POSITION_UNKNOWN,
        RejectionCode.COMPOSITE_TERMS_DO_NOT_SUM,
        RejectionCode.COMPOSITE_TOTAL_MISMATCH,
        RejectionCode.COMPOSITE_TOTAL_REQUIRED,
        RejectionCode.COMPOSITE_TYPE_REQUIRES_COMPOSITE_RESULT,
        RejectionCode.CONFORMER_KEY_UNDECLARED,
        RejectionCode.CURSOR_OFFSET_CONFLICT,
        RejectionCode.CURSOR_QUERY_MISMATCH,
        RejectionCode.ELECTRONIC_STATE_LABEL_INVALID,
        RejectionCode.ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_NOT_APPLICABLE,
        RejectionCode.ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_WITHOUT_ENERGY_LEVEL,
        RejectionCode.ENTHALPY_DECLARATION_WITHOUT_CONTENT,
        RejectionCode.ENTHALPY_QUANTITY_NOT_STORABLE_HERE,
        RejectionCode.ENTHALPY_REFERENCE_KIND_UNRECOGNIZED,
        RejectionCode.EXPORT_ALL_CAP_EXCEEDED,
        RejectionCode.EXPORT_CHEMKIN_NAMING_POLICY_UNSUPPORTED,
        RejectionCode.EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG,
        RejectionCode.EXPORT_ENERGY_UNIT_UNKNOWN,
        RejectionCode.EXPORT_NO_REACTION_DIRECTION,
        RejectionCode.EXPORT_NO_SPECIES_ENTRY,
        RejectionCode.EXPORT_REF_REFERENCE_TIER,
        RejectionCode.EXPORT_REF_UNMATCHED,
        RejectionCode.EXPORT_SEED_EMPTY,
        RejectionCode.EXPORT_SEED_UNRESOLVED,
        RejectionCode.EXPORT_SELECTION_AMBIGUOUS,
        RejectionCode.FREQ_LIST_EXCEEDS_GEOMETRY_DEGREES_OF_FREEDOM,
        RejectionCode.FREQ_MODE_INDEX_NOT_UNIQUE,
        RejectionCode.FREQ_N_IMAG_DISAGREES_WITH_MODES,
        RejectionCode.GEOMETRY_ISOTOPE_SYMBOL_CONFLICT,
        RejectionCode.GEOMETRY_KEY_UNRESOLVED,
        RejectionCode.GEOMETRY_TOO_LARGE,
        RejectionCode.HANDLE_TYPE_MISMATCH,
        RejectionCode.HESSIAN_METHOD_CONTRADICTS_INPUT_DECK,
        RejectionCode.INCLUDE_NOT_IMPLEMENTED_YET,
        RejectionCode.INCLUDE_REFERENCE_NEEDS_SCIENTIFIC_ROUTE,
        RejectionCode.INVALID_CURSOR,
        RejectionCode.INVALID_FORMULA,
        RejectionCode.INVALID_HANDLE,
        RejectionCode.INVALID_PAGINATION,
        RejectionCode.INVALID_PROPERTY_KIND,
        RejectionCode.INVALID_RANGE,
        RejectionCode.INVALID_STRUCTURE_QUERY,
        RejectionCode.INVALID_TEMPERATURE_RANGE,
        RejectionCode.KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP,
        RejectionCode.KINETICS_ARRHENIUS_A_NOT_POSITIVE,
        RejectionCode.KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
        RejectionCode.KINETICS_ARRHENIUS_SUM_UNITS_DIFFER,
        RejectionCode.KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE,
        RejectionCode.KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD,
        RejectionCode.KINETICS_BARRIERLESS_FILE_LABEL_INVALID,
        RejectionCode.KINETICS_BARRIERLESS_ILT_CITES_ILT,
        RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE,
        RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT,
        RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION,
        RejectionCode.KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS,
        RejectionCode.KINETICS_BARRIERLESS_NOT_COMPUTED,
        RejectionCode.KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID,
        RejectionCode.KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION,
        RejectionCode.KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION,
        RejectionCode.KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE,
        RejectionCode.KINETICS_BARRIERLESS_WITH_TRANSITION_STATE,
        RejectionCode.KINETICS_BATH_GAS_AT_HIGH_PRESSURE_LIMIT,
        RejectionCode.KINETICS_BATH_GAS_DUPLICATE_SPECIES,
        RejectionCode.KINETICS_BATH_GAS_MOLE_FRACTION_SUM,
        RejectionCode.KINETICS_DECLARATION_CONTRADICTS_RECORD,
        RejectionCode.KINETICS_DECLARATION_INVALID,
        RejectionCode.KINETICS_DECLARATION_VERSION_UNSUPPORTED,
        RejectionCode.KINETICS_DETERMINATION_INVALID,
        RejectionCode.KINETICS_DETERMINATION_MISMATCH,
        RejectionCode.KINETICS_ENERGY_LEVEL_CONTRADICTION,
        RejectionCode.KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH,
        RejectionCode.KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH,
        RejectionCode.KINETICS_PROTOCOL_CALCULATION_OWNER_MISMATCH,
        RejectionCode.KINETICS_REACTION_PATH_POINT_INVALID,
        RejectionCode.KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS,
        RejectionCode.KINETICS_SELECTION_POPULATION_TOO_LARGE,
        RejectionCode.LEVEL_OF_THEORY_HANDLE_CONFLICT,
        RejectionCode.LEVEL_OF_THEORY_METHOD_IS_COMPOUND,
        RejectionCode.LEVEL_OF_THEORY_METHOD_WITH_COMPOSITE_SCHEME,
        RejectionCode.LEVEL_OF_THEORY_REQUIRES_METHOD_OR_COMPOSITE_SCHEME,
        RejectionCode.LIMIT_TOO_LARGE,
        RejectionCode.LOWEST_ENERGY_ACROSS_LEVELS,
        RejectionCode.LOWEST_ENERGY_UNAVAILABLE,
        RejectionCode.MACHINE_REVIEW_LESSON_UNKNOWN_CHECK_CODE,
        RejectionCode.MICRO_REACTION_KEY_UNDECLARED,
        RejectionCode.MISSING_FILTER,
        RejectionCode.MISSING_IDENTIFIER,
        RejectionCode.MISSING_REACTION_SEARCH_FILTER,
        RejectionCode.MISSING_STRUCTURE_QUERY,
        RejectionCode.MISSING_VERSION_PARENT,
        RejectionCode.ML_EXPORT_ALL_CAP_EXCEEDED,
        RejectionCode.ML_EXPORT_LOT_UNRESOLVED,
        RejectionCode.ML_EXPORT_SEED_EMPTY,
        RejectionCode.ML_EXPORT_SEED_UNRESOLVED,
        RejectionCode.MULTIPLE_STRUCTURE_QUERIES,
        RejectionCode.N_IMAG_CONTRADICTS_MINIMUM,
        RejectionCode.NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT,
        RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE,
        RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT,
        RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH,
        RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_REQUIRED,
        RejectionCode.NETWORK_CHANNEL_KEY_UNDECLARED,
        RejectionCode.NETWORK_CHANNEL_KIND_MISMATCH,
        RejectionCode.NETWORK_CHANNEL_TREATMENT_INCONSISTENT,
        RejectionCode.NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED,
        RejectionCode.NETWORK_DECLARATION_INVALID,
        RejectionCode.NETWORK_DECLARATION_VERSION_UNSUPPORTED,
        RejectionCode.NETWORK_ENERGY_SOURCE_SUBJECT_MISMATCH,
        RejectionCode.NETWORK_ENERGY_SOURCE_TYPE_MISMATCH,
        RejectionCode.NETWORK_EXPORT_CHOICE_NOT_ALLOWED,
        RejectionCode.NETWORK_EXPORT_MANIFEST_INVALID,
        RejectionCode.NETWORK_EXPORT_MANIFEST_STALE,
        RejectionCode.NETWORK_EXPORT_REPRESENTATION_CHOICE_INVALID,
        RejectionCode.NETWORK_EXPORT_UNSUPPORTED_FORM,
        RejectionCode.NETWORK_KINETICS_BATCH_EVALUATE_GRID_TOO_LARGE,
        RejectionCode.NETWORK_KINETICS_EVALUATE_GRID_TOO_LARGE,
        RejectionCode.NETWORK_KINETICS_EVALUATE_INVALID_POINT,
        RejectionCode.NETWORK_KINETICS_EVALUATE_MISSING_PRESSURE,
        RejectionCode.NETWORK_KINETICS_EVALUATE_MISSING_TEMPERATURE,
        RejectionCode.NETWORK_KINETICS_EVALUATE_MODEL_KIND_NOT_SUPPORTED,
        RejectionCode.NETWORK_KINETICS_RATE_UNITS_MISSING,
        RejectionCode.NETWORK_SELECTION_POPULATION_TOO_LARGE,
        RejectionCode.NETWORK_SELECTION_SNAPSHOT_TOO_LARGE,
        RejectionCode.NETWORK_SOLVE_BATH_GAS_MISSING,
        RejectionCode.NETWORK_SOLVE_METHOD_MISSING,
        RejectionCode.NETWORK_SOLVE_METHOD_NOTE_MISSING,
        RejectionCode.NETWORK_SOLVE_SOFTWARE_MISSING,
        RejectionCode.NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES,
        RejectionCode.NETWORK_SOLVE_TRANSPORT_NOT_CITABLE,
        RejectionCode.NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH,
        RejectionCode.NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE,
        RejectionCode.NETWORK_SOLVE_TRANSPORT_UNDECLARED,
        RejectionCode.NETWORK_STATE_DUPLICATE_COMPOSITION,
        RejectionCode.NETWORK_STATE_DUPLICATE_PARTICIPANT,
        RejectionCode.NETWORK_STATE_ENERGY_SUM_MISMATCH,
        RejectionCode.NETWORK_STATE_KEY_UNDECLARED,
        RejectionCode.NETWORK_STATE_SURFACE_MISMATCH,
        RejectionCode.NETWORK_STATE_SURFACE_UNDETERMINED,
        RejectionCode.NETWORK_TABLE_AXIS_UNITS_NOT_BAR_KELVIN,
        RejectionCode.NETWORK_TABLE_ORIGIN_REFIT,
        RejectionCode.NETWORK_TABLE_POINT_DUPLICATE,
        RejectionCode.NETWORK_TABLE_POINT_NOT_POSITIVE_FINITE,
        RejectionCode.NETWORK_TABLE_POINT_OUTSIDE_STATED_RANGE,
        RejectionCode.NETWORK_TABLE_RATE_UNITS_CONTRADICT_ORDER,
        RejectionCode.NETWORK_TABLE_RATE_UNITS_MISSING,
        RejectionCode.NETWORK_WELL_NOT_SINGLE_SPECIES,
        RejectionCode.NON_FINITE_VALUE,
        RejectionCode.OBSERVATION_IDENTITY_ALREADY_SET,
        RejectionCode.OBSERVATION_IDENTITY_ATTACH_REQUIRES_SUBMISSION,
        RejectionCode.OBSERVATION_IDENTITY_HINT_CONFLICT,
        RejectionCode.OBSERVATION_IDENTITY_TARGET_NOT_GROUND_STATE_MINIMUM,
        RejectionCode.OFFSET_TOO_LARGE,
        RejectionCode.ORIENTATION_REQUIRES_REACTION_SIDES,
        RejectionCode.OUTPUT_LOG_SIGNATURE_UNRECOGNIZED,
        RejectionCode.PARAMETER_RENAMED,
        RejectionCode.PARAMETER_VALUE_REQUIRES_KEY,
        RejectionCode.POST_SEARCH_FIELDS_MUST_BE_IN_BODY,
        RejectionCode.PRESSURE_ALIAS_CONFLICT,
        RejectionCode.QUERY_TOO_EXPENSIVE,
        RejectionCode.RATIONALE_REQUIRED,
        RejectionCode.REACTANT_SIDE_NOT_A_SIDE_OF_ENTRY,
        RejectionCode.REACTION_CHARGE_NOT_CONSERVED,
        RejectionCode.REACTION_ENTRY_HANDLE_CONFLICT,
        RejectionCode.REACTION_ENTRY_NULL_REACTION,
        RejectionCode.REACTION_FAMILY_CONFLICT,
        RejectionCode.REACTION_FAMILY_NEAR_MATCH,
        RejectionCode.REACTION_HANDLE_CONFLICT,
        RejectionCode.REACTION_MASS_BALANCE_FAILED,
        RejectionCode.REACTION_REVERSIBLE_PARAMETER_REMOVED,
        RejectionCode.RECORD_DELETION_TYPE_NOT_SUPPORTED,
        RejectionCode.RECORD_HAS_EVIDENCE_GAPS,
        RejectionCode.RECORD_HAS_NO_SUBJECT,
        RejectionCode.RECORD_NOT_APPROVED,
        RejectionCode.RECORD_REF_NOT_SELECTABLE,
        RejectionCode.RECORD_SUBJECT_MISMATCH,
        RejectionCode.RECORD_TYPE_NOT_REVIEWABLE,
        RejectionCode.RECORD_TYPE_NOT_SELECTABLE,
        RejectionCode.REFERENCE_PAGING_REQUIRES_INCLUDE_REFERENCE,
        RejectionCode.RELATIVE_CONFORMER_ENERGY_COMPARE_IDENTICAL_PROTOCOLS,
        RejectionCode.RELATIVE_CONFORMER_ENERGY_POPULATION_TOO_LARGE,
        RejectionCode.RELATIVE_CONFORMER_ENERGY_SCOPE_OWNER_MISMATCH,
        RejectionCode.RELATIVE_CONFORMER_ENERGY_UNSUPPORTED,
        RejectionCode.RELEASE_SCOPING_NOT_IMPLEMENTED,
        RejectionCode.RELEASE_SELECTION_REFERENCE_TIER,
        RejectionCode.RELEASE_SELECTS_NOTHING,
        RejectionCode.RIGHTS_BASIS_INCOMPATIBLE,
        RejectionCode.RIGHTS_BASIS_MISSING,
        RejectionCode.RIGHTS_LICENSE_BLANK,
        RejectionCode.RIGHTS_SOURCE_TERMS_REQUIRED,
        RejectionCode.SCF_STABILITY_SOURCE_CALCULATION_OWNER_MISMATCH,
        RejectionCode.SCF_STABILITY_SOURCE_CONFORMER_UNANCHORED,
        RejectionCode.SCF_STABILITY_SOURCE_CYCLE,
        RejectionCode.SCF_STABILITY_SOURCE_GEOMETRY_MISMATCH,
        RejectionCode.SELECTION_NO_LONGER_APPROVED,
        RejectionCode.SELECTION_SOURCE_WITHDRAWN,
        RejectionCode.SMILES_TOO_LONG,
        RejectionCode.SP_ENERGY_COMPONENT_DERIVED,
        RejectionCode.SP_ENERGY_COMPONENT_DUPLICATE,
        RejectionCode.SP_ENERGY_COMPONENT_NOT_ON_SP,
        RejectionCode.SP_ENERGY_COMPONENT_TOTAL_MISMATCH,
        RejectionCode.SP_ENERGY_COMPONENTS_DO_NOT_SUM,
        RejectionCode.SP_ENERGY_COMPONENTS_REQUIRE_ENERGY,
        RejectionCode.SPECIES_ENTRY_HANDLE_CONFLICT,
        RejectionCode.SPECIES_ENTRY_REF_CONTRADICTS_QUERY,
        RejectionCode.SPECIES_GEOMETRY_COMPOSITION_MISMATCH,
        RejectionCode.SPECIES_GEOMETRY_ISOTOPE_MISMATCH,
        RejectionCode.SPECIES_HANDLE_CONFLICT,
        RejectionCode.SPECIES_KEY_UNDECLARED,
        RejectionCode.SPECIES_KIND_CONFLICT,
        RejectionCode.SPECIES_MULTIPLICITY_PARITY_MISMATCH,
        RejectionCode.SPECIES_NAME_INVALID,
        RejectionCode.SPECIES_NAME_QUERY_INVALID,
        RejectionCode.SPECIES_SMILES_CHARGE_MISMATCH,
        RejectionCode.SPECIES_SMILES_DATIVE_ACCEPTOR_HYDROGENS,
        RejectionCode.SPECIES_SMILES_HYDROGEN_DATIVE_DONOR,
        RejectionCode.SPECIES_SMILES_HYDROGEN_FOLDED,
        RejectionCode.SPECIES_SMILES_INVALID,
        RejectionCode.SPECIES_STEREO_CONTRADICTION,
        RejectionCode.SPECIES_STEREO_LABEL_INVALID,
        RejectionCode.SPECIES_STEREO_ON_NON_ELEMENT_BOND,
        RejectionCode.STATMECH_CALCULATION_KEY_UNDECLARED,
        RejectionCode.STATMECH_ENERGY_LEVEL_AMBIGUOUS,
        RejectionCode.STATMECH_ENERGY_LEVEL_CONTRADICTION,
        RejectionCode.STATMECH_ENERGY_LEVEL_REQUIRES_SP,
        RejectionCode.STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED,
        RejectionCode.STATMECH_MODEL_DECLARATION_INVALID,
        RejectionCode.STATMECH_MODEL_DECLARATION_MISMATCH,
        RejectionCode.STATMECH_MODEL_DECLARATION_VERSION_UNSUPPORTED,
        RejectionCode.STATMECH_ROLE_DUPLICATE,
        RejectionCode.STATMECH_SELECTION_BOUND_EXCEEDED,
        RejectionCode.STATMECH_SELECTION_SCOPE_OWNER_MISMATCH,
        RejectionCode.STATMECH_SELECTION_UNSUPPORTED,
        RejectionCode.STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH,
        RejectionCode.STATMECH_SOURCE_ROLE_TYPE_MISMATCH,
        RejectionCode.STATMECH_SP_GEOMETRY_MISMATCH,
        RejectionCode.STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH,
        RejectionCode.STORED_SPECIES_SMILES_UNPARSEABLE,
        RejectionCode.STRUCTURE_DECLARATION_INVALID,
        RejectionCode.STRUCTURE_DECLARATION_VERSION_UNSUPPORTED,
        RejectionCode.STRUCTURE_DETERMINATION_INVALID,
        RejectionCode.STRUCTURE_DETERMINATION_MISMATCH,
        RejectionCode.STRUCTURE_FINDING_ADJUDICATION_NEEDS_TARGET,
        RejectionCode.STRUCTURE_FINDING_ALREADY_SETTLED,
        RejectionCode.STRUCTURE_FINDING_CORRECTION_NEEDS_ADJUDICATION,
        RejectionCode.STRUCTURE_FINDING_CORRECTION_SUBJECT_MISMATCH,
        RejectionCode.STRUCTURE_FINDING_DISMISSAL_NEEDS_TARGET,
        RejectionCode.STRUCTURE_FINDING_LITERATURE_UNIDENTIFIED,
        RejectionCode.STRUCTURE_FINDING_RATIONALE_REQUIRED,
        RejectionCode.STRUCTURE_FINDING_REFERENCE_INVALID,
        RejectionCode.STRUCTURE_FINDING_ROLE_MISMATCH,
        RejectionCode.STRUCTURE_FINDING_SCOPE_SUBJECT_MISMATCH,
        RejectionCode.STRUCTURE_SELECTION_EVIDENCE_TOO_LARGE,
        RejectionCode.STRUCTURE_SELECTION_MANIFEST_TOO_LARGE,
        RejectionCode.STRUCTURE_SELECTION_POPULATION_TOO_LARGE,
        RejectionCode.STRUCTURE_SELECTION_TRAVERSAL_TOO_DEEP,
        RejectionCode.STRUCTURE_SELECTION_UNSUPPORTED,
        RejectionCode.SUBJECT_TYPE_MISMATCH,
        RejectionCode.SUPERSEDES_SAME_RECORD,
        RejectionCode.TERM_SYMBOL_INVALID,
        RejectionCode.THERMO_DECLARATION_INVALID,
        RejectionCode.THERMO_DECLARED_BY_RECORD_INCOHERENT,
        RejectionCode.THERMO_DECLARED_BY_TARGET_INCOHERENT,
        RejectionCode.THERMO_ENERGY_LEVEL_AMBIGUOUS,
        RejectionCode.THERMO_ENERGY_LEVEL_CONTRADICTION,
        RejectionCode.THERMO_ENERGY_LEVEL_REQUIRES_SP,
        RejectionCode.THERMO_ENERGY_SP_AND_COMPOSITE_LINKED,
        RejectionCode.THERMO_PROTOCOL_CALCULATION_OWNER_MISMATCH,
        RejectionCode.THERMO_PROTOCOL_VERSION_UNSUPPORTED,
        RejectionCode.THERMO_RECIPE_NAME_LISTED,
        RejectionCode.THERMO_ROLE_DUPLICATE,
        RejectionCode.THERMO_SELECTION_CONDITION_CONFLICT,
        RejectionCode.THERMO_SELECTION_POPULATION_TOO_LARGE,
        RejectionCode.THERMO_SOURCE_CALCULATION_OWNER_MISMATCH,
        RejectionCode.THERMO_SOURCE_ROLE_TYPE_MISMATCH,
        RejectionCode.THERMO_SP_GEOMETRY_MISMATCH,
        RejectionCode.THERMO_STATMECH_OWNER_MISMATCH,
        RejectionCode.THERMO_TARGET_GROUP_NOT_ALLOWED,
        RejectionCode.THERMO_TARGET_GROUP_OWNER_MISMATCH,
        RejectionCode.THERMO_TARGET_GROUP_REQUIRED,
        RejectionCode.THERMOML_DOI_CONFLICT,
        RejectionCode.THERMOML_FILE_TOO_LARGE,
        RejectionCode.THERMOML_INVALID_BASE64,
        RejectionCode.THERMOML_NO_SUPPORTED_CONTENT,
        RejectionCode.THERMOML_SCHEMA_INVALID,
        RejectionCode.TOO_MANY_ELEMENT_SYMBOLS,
        RejectionCode.TRANSITION_STATE_CALCULATION_CONFORMER_KEY,
        RejectionCode.TRANSITION_STATE_CALCULATION_SPECIES_GEOMETRY,
        RejectionCode.TRANSITION_STATE_CHARGE_MISMATCH,
        RejectionCode.TRANSITION_STATE_COMPOSITION_MISMATCH,
        RejectionCode.TRANSITION_STATE_IRC_MAPPING_ELEMENT_MISMATCH,
        RejectionCode.TRANSITION_STATE_KEY_UNDECLARED,
        RejectionCode.TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH,
        RejectionCode.TRANSITION_STATE_NO_IMAGINARY_MODE,
        RejectionCode.TRANSITION_STATE_REACTION_COORDINATE_AMBIGUOUS,
        RejectionCode.TRANSITION_STATE_REACTION_COORDINATE_NOT_DESIGNATED,
        RejectionCode.TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH,
        RejectionCode.TS_ENERGY_ORDERING_SOURCE_TYPE_MISMATCH,
        RejectionCode.TS_ENERGY_ORDERING_STATED_ENERGY_MISMATCH,
        RejectionCode.UNKNOWN_ELEMENT_SYMBOL,
        RejectionCode.UNKNOWN_INCLUDE_TOKEN,
        RejectionCode.UNKNOWN_QUERY_PARAMETER,
        RejectionCode.UNKNOWN_RECORD_TYPE,
        RejectionCode.UNSAFE_LOWEST_ENERGY_COMPARISON,
        RejectionCode.UNSUPPORTED_FILTER,
        RejectionCode.UNSUPPORTED_RANKING_FOR_CALCULATION_TYPE,
        RejectionCode.UNSUPPORTED_REACTION_MOLECULARITY,
        RejectionCode.UNSUPPORTED_RELEASE_RECORD_TYPE,
        RejectionCode.WITHDRAW_REASON_REQUIRED,
    }
)

#: Codes carried by an HTTP 409: the write reached the database
#: and a position it holds refused it, or an idempotency key was
#: reused. A code may appear in both sets -- the same claim can be
#: enforced at the wire boundary and again in the schema, and which
#: one fires depends on the write path, not on what the depositor
#: did wrong. Members in neither set are carried by some other 4xx
#: (404, 426, 429); read the HTTP status for those.
CONFLICT_REJECTION_CODES: frozenset[RejectionCode] = frozenset(
    {
        RejectionCode.ACCOUNT_HAS_CREDENTIAL,
        RejectionCode.ACCOUNT_INACTIVE,
        RejectionCode.ACCOUNT_REQUEST_NOT_PENDING,
        RejectionCode.ACCOUNT_ROLE_NOT_INVITABLE,
        RejectionCode.APPROVED_RECORD_BASIS_LOST,
        RejectionCode.ATOM_MAP_ELEMENT_NOT_CONSERVED,
        RejectionCode.ATOM_MAP_NOT_A_BIJECTION,
        RejectionCode.CALCULATION_DEPENDENCY_CYCLE,
        RejectionCode.CURATION_POLICY_VERSION_CONFLICT,
        RejectionCode.DOI_ALREADY_RECORDED,
        RejectionCode.EMAIL_TAKEN,
        RejectionCode.ENERGY_CORRECTION_SCHEME_IDENTITY_CONFLICT,
        RejectionCode.ENERGY_CORRECTION_SCHEME_LITERATURE_ALREADY_SET,
        RejectionCode.ENERGY_CORRECTION_SCHEME_SOFTWARE_ALREADY_SET,
        RejectionCode.ENERGY_CORRECTION_SCHEME_WORKFLOW_TOOL_RELEASE_ALREADY_SET,
        RejectionCode.ENERGY_TRANSFER_SCOPE_COLUMNS_DISAGREE,
        RejectionCode.EVIDENCE_GAPS_OPEN,
        RejectionCode.GROUP_HAS_MEMBERS,
        RejectionCode.GROUP_MERGE_INTO_SELF,
        RejectionCode.GROUP_NAME_TAKEN,
        RejectionCode.GROUP_NOT_ACTIVE,
        RejectionCode.IDEMPOTENCY_CONFLICT,
        RejectionCode.IDENTITY_RECORD_REJECTED,
        RejectionCode.LAST_ADMIN_DEMOTION,
        RejectionCode.LAST_GROUP_MEMBERSHIP,
        RejectionCode.MACHINE_REVIEW_DISABLED,
        RejectionCode.MACHINE_REVIEW_JOB_CONFLICT,
        RejectionCode.MACHINE_REVIEW_JOB_NOT_CANCELLABLE,
        RejectionCode.MACHINE_REVIEW_LESSON_RETIRED,
        RejectionCode.MACHINE_REVIEW_MODE_OFF,
        RejectionCode.MACHINE_REVIEW_PROVIDER_NOT_CONFIGURED,
        RejectionCode.MACHINE_REVIEW_REMOTE_RUNNER_UNAVAILABLE,
        RejectionCode.MANIFEST_ALREADY_FROZEN,
        RejectionCode.NETWORK_SOLVE_REPORTED_REQUIRES_LITERATURE,
        RejectionCode.ORCID_TAKEN,
        RejectionCode.RECORD_DELETION_CITED,
        RejectionCode.RECORD_DELETION_IN_PUBLISHED_RELEASE,
        RejectionCode.RECORD_IMMUTABLE,
        RejectionCode.REFERENCE_CONFLICT,
        RejectionCode.REFERENCE_RECORD_NOT_APPROVABLE,
        RejectionCode.RELEASE_NOT_DRAFT,
        RejectionCode.RELEASE_NOT_PUBLISHED,
        RejectionCode.RELEASE_TAG_TAKEN,
        RejectionCode.REQUIRED_SOURCES_NOT_APPROVED,
        RejectionCode.SELECTION_ALREADY_STANDS,
        RejectionCode.SELECTION_ALREADY_SUPERSEDED,
        RejectionCode.SPECIES_NAME_DUPLICATE,
        RejectionCode.STATE_CONFLICT,
        RejectionCode.STATMECH_SUBJECT_NOT_EXACTLY_ONE,
        RejectionCode.SUBMISSION_APPROVAL_BLOCKED,
        RejectionCode.SUBMISSION_HAS_NO_APPROVABLE_RECORD,
        RejectionCode.SUBMISSION_REJECTION_BLOCKED,
        RejectionCode.SUBMISSION_REVIEW_INCOMPLETE,
        RejectionCode.SUPERSEDED_RECORD_NOT_APPROVABLE,
        RejectionCode.UNIQUE_CONFLICT,
        RejectionCode.UNKNOWN_MANIFEST_SCHEMA,
        RejectionCode.USERNAME_TAKEN,
    }
)

#: The HTTP status(es) each code arrives at. Every member appears
#: here, including the ones carried by a status with no named set
#: above -- a 404 that names a missing record, a 426 that asks the
#: client to upgrade, a 429 that asks it to wait. A member with no
#: status would be a code a consumer is told about with no
#: indication of what to do next, which is what
#: ``tests/test_rejection_codes.py`` refuses.
#:
#: A frozenset rather than an int because a claim enforced at the
#: wire boundary and again in the schema reports the same code from
#: both, at two different statuses.
REJECTION_STATUSES: dict[RejectionCode, frozenset[int]] = {
    RejectionCode.ACCOUNT_HAS_CREDENTIAL: frozenset({409}),
    RejectionCode.ACCOUNT_INACTIVE: frozenset({409}),
    RejectionCode.ACCOUNT_REQUEST_GROUP_ACTION_INVALID: frozenset({422}),
    RejectionCode.ACCOUNT_REQUEST_GROUP_REQUIRED: frozenset({422}),
    RejectionCode.ACCOUNT_REQUEST_NOT_FOUND: frozenset({404}),
    RejectionCode.ACCOUNT_REQUEST_NOT_PENDING: frozenset({409}),
    RejectionCode.ACCOUNT_REQUESTS_CLOSED: frozenset({403}),
    RejectionCode.ACCOUNT_ROLE_NOT_INVITABLE: frozenset({409}),
    RejectionCode.AMBIGUOUS_CONFORMER_SELECTION_LOCATOR: frozenset({422}),
    RejectionCode.ANONYMOUS_BODY_TOO_LARGE: frozenset({413}),
    RejectionCode.APPLIED_ENERGY_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.APPLIED_ENERGY_CORRECTION_SOURCE_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.APPLIED_ENERGY_CORRECTION_VALUE_CONFLICT: frozenset({422}),
    RejectionCode.APPROVED_RECORD_BASIS_LOST: frozenset({409}),
    RejectionCode.ARRHENIUS_A_UNITS_MOLECULARITY_MISMATCH: frozenset({422}),
    RejectionCode.ARTIFACT_DECOMPRESSED_TOO_LARGE: frozenset({422}),
    RejectionCode.ARTIFACT_DECOMPRESSION_FAILED: frozenset({422}),
    RejectionCode.ARTIFACT_EMPTY: frozenset({422}),
    RejectionCode.ARTIFACT_ENCODED_PAYLOAD_TOO_LARGE: frozenset({422}),
    RejectionCode.ARTIFACT_INVALID_BASE64: frozenset({422}),
    RejectionCode.ARTIFACT_NOT_UTF8_TEXT: frozenset({422}),
    RejectionCode.ARTIFACT_SHA256_MISMATCH: frozenset({422}),
    RejectionCode.ARTIFACT_SIZE_MISMATCH: frozenset({422}),
    RejectionCode.ARTIFACT_TOO_LARGE: frozenset({422}),
    RejectionCode.ARTIFACT_TOTAL_ENCODED_PAYLOAD_TOO_LARGE: frozenset({422}),
    RejectionCode.ARTIFACT_TOTAL_SIZE_TOO_LARGE: frozenset({422}),
    RejectionCode.ARTIFACT_ZSTD_DECLARATION_MISSING: frozenset({422}),
    RejectionCode.ASSESSMENT_INPUT_CHECK_LIMIT: frozenset({422}),
    RejectionCode.ATOM_MAP_ATOMS_UNACCOUNTED_FOR: frozenset({422}),
    RejectionCode.ATOM_MAP_CONTRADICTS_IRC_MAPPING: frozenset({422}),
    RejectionCode.ATOM_MAP_ELEMENT_NOT_CONSERVED: frozenset({409, 422}),
    RejectionCode.ATOM_MAP_GEOMETRY_UNPARSEABLE: frozenset({422}),
    RejectionCode.ATOM_MAP_INDICES_NOT_GEOMETRY_RELATIVE: frozenset({422}),
    RejectionCode.ATOM_MAP_INFERRED_REQUIRES_NOTE: frozenset({422}),
    RejectionCode.ATOM_MAP_NOT_A_BIJECTION: frozenset({409, 422}),
    RejectionCode.ATOM_MAP_PARTICIPANT_NOT_DECLARED: frozenset({422}),
    RejectionCode.ATOM_MAP_WITHOUT_TRANSITION_STATE: frozenset({422}),
    RejectionCode.BAC_TOTAL_REQUIRES_COMPONENTS: frozenset({422}),
    RejectionCode.BROWSE_PARAMETER_REMOVED: frozenset({422}),
    RejectionCode.BUNDLE_TOO_LARGE: frozenset({413}),
    RejectionCode.BUNDLE_TOO_MANY_RECORDS: frozenset({422}),
    RejectionCode.CALCULATION_DEPENDENCY_CYCLE: frozenset({409}),
    RejectionCode.CALCULATION_GEOMETRY_COMPOSITION_MISMATCH: frozenset({422}),
    RejectionCode.CALCULATION_GEOMETRY_CONFORMER_MISMATCH: frozenset({422}),
    RejectionCode.CALCULATION_GEOMETRY_ISOTOPE_MISMATCH: frozenset({422}),
    RejectionCode.CALCULATION_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.CALCULATION_INPUT_GEOMETRY_MISMATCH: frozenset({422}),
    RejectionCode.CALCULATION_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.CALCULATION_OUTPUT_LOG_CONTRADICTION: frozenset({422}),
    RejectionCode.CALCULATION_SOFTWARE_IS_WORKFLOW_TOOL: frozenset({422}),
    RejectionCode.CALCULATION_SOFTWARE_RELEASE_REQUIRED: frozenset({422}),
    RejectionCode.CANDIDATE_RIGHTS_BASIS_INCOMPATIBLE: frozenset({422}),
    RejectionCode.CANDIDATE_RIGHTS_BASIS_MISSING: frozenset({422}),
    RejectionCode.CANONICAL_PARAMETER_VALUE_REQUIRES_KEY: frozenset({422}),
    RejectionCode.CHECK_INPUTS_NEEDS_ASSESSMENTS: frozenset({422}),
    RejectionCode.CHECK_INPUTS_NOT_SUPPORTED: frozenset({422}),
    RejectionCode.CLIENT_SORT_NOT_SUPPORTED: frozenset({422}),
    RejectionCode.COMPOSED_SEARCH_CANDIDATE_LIMIT_EXCEEDED: frozenset({422}),
    RejectionCode.COMPOSED_SEARCH_INVALID_PAGE: frozenset({422}),
    RejectionCode.COMPOSED_SEARCH_PAGINATION_CHANGED: frozenset({422}),
    RejectionCode.COMPOSED_SEARCH_PAGINATION_STALLED: frozenset({422}),
    RejectionCode.COMPOSITE_ASSEMBLED_CANNOT_BE_PRIMARY: frozenset({422}),
    RejectionCode.COMPOSITE_ASSEMBLED_NOT_ACCEPTED: frozenset({422}),
    RejectionCode.COMPOSITE_E0_INCONSISTENT: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_DUPLICATE: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_EDGE_IS_DERIVED: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_GEOMETRY_MISMATCH: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_LEVEL_MISMATCH: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_MISSING: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_REFERENCE_INVALID: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_SLOT_UNKNOWN: frozenset({422}),
    RejectionCode.COMPOSITE_INPUT_TYPE_INVALID: frozenset({422}),
    RejectionCode.COMPOSITE_INPUTS_REQUIRE_ASSEMBLED: frozenset({422}),
    RejectionCode.COMPOSITE_LEVEL_NOT_SCHEME_BOUND: frozenset({422}),
    RejectionCode.COMPOSITE_PROGRAM_RUN_REQUIRES_SOFTWARE: frozenset({422}),
    RejectionCode.COMPOSITE_RESULT_REQUIRES_COMPOSITE_TYPE: frozenset({422}),
    RejectionCode.COMPOSITE_SCHEME_MALFORMED: frozenset({422}),
    RejectionCode.COMPOSITE_SCHEME_NAMED_METHOD_NOT_SENDABLE: frozenset({422}),
    RejectionCode.COMPOSITE_SCHEME_NESTED: frozenset({422}),
    RejectionCode.COMPOSITE_TERM_POSITION_UNKNOWN: frozenset({422}),
    RejectionCode.COMPOSITE_TERMS_DO_NOT_SUM: frozenset({422}),
    RejectionCode.COMPOSITE_TOTAL_MISMATCH: frozenset({422}),
    RejectionCode.COMPOSITE_TOTAL_REQUIRED: frozenset({422}),
    RejectionCode.COMPOSITE_TYPE_REQUIRES_COMPOSITE_RESULT: frozenset({422}),
    RejectionCode.CONFORMER_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.CURATION_POLICY_VERSION_CONFLICT: frozenset({409}),
    RejectionCode.CURATOR_TASK_NOT_FOUND: frozenset({404}),
    RejectionCode.CURRENT_PASSWORD_INCORRECT: frozenset({403}),
    RejectionCode.CURSOR_OFFSET_CONFLICT: frozenset({422}),
    RejectionCode.CURSOR_QUERY_MISMATCH: frozenset({422}),
    RejectionCode.DOI_ALREADY_RECORDED: frozenset({409}),
    RejectionCode.ELECTRONIC_STATE_LABEL_INVALID: frozenset({422}),
    RejectionCode.EMAIL_TAKEN: frozenset({409}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_NOT_APPLICABLE: frozenset({422}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_FREQUENCY_LEVEL_WITHOUT_ENERGY_LEVEL: frozenset({422}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_IDENTITY_CONFLICT: frozenset({409}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_LITERATURE_ALREADY_SET: frozenset({409}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_SOFTWARE_ALREADY_SET: frozenset({409}),
    RejectionCode.ENERGY_CORRECTION_SCHEME_WORKFLOW_TOOL_RELEASE_ALREADY_SET: frozenset({409}),
    RejectionCode.ENERGY_TRANSFER_SCOPE_COLUMNS_DISAGREE: frozenset({409}),
    RejectionCode.ENTHALPY_DECLARATION_WITHOUT_CONTENT: frozenset({422}),
    RejectionCode.ENTHALPY_QUANTITY_NOT_STORABLE_HERE: frozenset({422}),
    RejectionCode.ENTHALPY_REFERENCE_KIND_UNRECOGNIZED: frozenset({422}),
    RejectionCode.EVIDENCE_GAPS_OPEN: frozenset({409}),
    RejectionCode.EXPORT_ALL_CAP_EXCEEDED: frozenset({422}),
    RejectionCode.EXPORT_CHEMKIN_NAMING_POLICY_UNSUPPORTED: frozenset({422}),
    RejectionCode.EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG: frozenset({422}),
    RejectionCode.EXPORT_ENERGY_UNIT_UNKNOWN: frozenset({422}),
    RejectionCode.EXPORT_NO_REACTION_DIRECTION: frozenset({422}),
    RejectionCode.EXPORT_NO_SPECIES_ENTRY: frozenset({422}),
    RejectionCode.EXPORT_REF_REFERENCE_TIER: frozenset({422}),
    RejectionCode.EXPORT_REF_UNMATCHED: frozenset({422}),
    RejectionCode.EXPORT_SEED_EMPTY: frozenset({422}),
    RejectionCode.EXPORT_SEED_UNRESOLVED: frozenset({422}),
    RejectionCode.EXPORT_SELECTION_AMBIGUOUS: frozenset({422}),
    RejectionCode.FREQ_LIST_EXCEEDS_GEOMETRY_DEGREES_OF_FREEDOM: frozenset({422}),
    RejectionCode.FREQ_MODE_INDEX_NOT_UNIQUE: frozenset({422}),
    RejectionCode.FREQ_N_IMAG_DISAGREES_WITH_MODES: frozenset({422}),
    RejectionCode.GEOMETRY_ISOTOPE_SYMBOL_CONFLICT: frozenset({422}),
    RejectionCode.GEOMETRY_KEY_UNRESOLVED: frozenset({422}),
    RejectionCode.GEOMETRY_TOO_LARGE: frozenset({422}),
    RejectionCode.GROUP_HAS_MEMBERS: frozenset({409}),
    RejectionCode.GROUP_MERGE_INTO_SELF: frozenset({409}),
    RejectionCode.GROUP_NAME_TAKEN: frozenset({409}),
    RejectionCode.GROUP_NOT_ACTIVE: frozenset({409}),
    RejectionCode.GROUP_NOT_FOUND: frozenset({404}),
    RejectionCode.HANDLE_NOT_FOUND: frozenset({404}),
    RejectionCode.HANDLE_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.HESSIAN_METHOD_CONTRADICTS_INPUT_DECK: frozenset({422}),
    RejectionCode.HESSIAN_NOT_FOUND: frozenset({404}),
    RejectionCode.IDEMPOTENCY_CONFLICT: frozenset({409}),
    RejectionCode.IDENTITY_RECORD_REJECTED: frozenset({409}),
    RejectionCode.INCLUDE_NOT_IMPLEMENTED_YET: frozenset({422}),
    RejectionCode.INCLUDE_REFERENCE_NEEDS_SCIENTIFIC_ROUTE: frozenset({422}),
    RejectionCode.INVALID_CURSOR: frozenset({422}),
    RejectionCode.INVALID_FORMULA: frozenset({422}),
    RejectionCode.INVALID_HANDLE: frozenset({422}),
    RejectionCode.INVALID_IDEMPOTENCY_KEY: frozenset({400}),
    RejectionCode.INVALID_PAGINATION: frozenset({422}),
    RejectionCode.INVALID_PROPERTY_KIND: frozenset({422}),
    RejectionCode.INVALID_RANGE: frozenset({422}),
    RejectionCode.INVALID_STRUCTURE_QUERY: frozenset({422}),
    RejectionCode.INVALID_TEMPERATURE_RANGE: frozenset({422}),
    RejectionCode.INVITE_ALREADY_USED: frozenset({410}),
    RejectionCode.INVITE_EXPIRED: frozenset({410}),
    RejectionCode.INVITE_INVALID: frozenset({404}),
    RejectionCode.INVITE_NOT_FOUND: frozenset({404}),
    RejectionCode.IRC_RESULT_NOT_FOUND: frozenset({404}),
    RejectionCode.KINETICS_ADDITIVE_COMPONENT_NEEDS_GROUP: frozenset({422}),
    RejectionCode.KINETICS_ARRHENIUS_A_NOT_POSITIVE: frozenset({422}),
    RejectionCode.KINETICS_ARRHENIUS_SUM_NOT_POSITIVE: frozenset({422}),
    RejectionCode.KINETICS_ARRHENIUS_SUM_UNITS_DIFFER: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_CORRECTION_FACTOR_OUT_OF_RANGE: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_FIELD_NOT_FOR_METHOD: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_FILE_LABEL_INVALID: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_ILT_CITES_ILT: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_NOT_CITABLE: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_NOT_HIGH_PRESSURE_LIMIT: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_ILT_RATE_OF_OTHER_REACTION: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_METHOD_NOT_BARRIERLESS: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_NOT_COMPUTED: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_PATH_COORDINATE_INVALID: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_PROTOCOL_CONTRADICTION: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_SYMMETRY_CONTRADICTION: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_SYMMETRY_INCOMPLETE: frozenset({422}),
    RejectionCode.KINETICS_BARRIERLESS_WITH_TRANSITION_STATE: frozenset({422}),
    RejectionCode.KINETICS_BATH_GAS_AT_HIGH_PRESSURE_LIMIT: frozenset({422}),
    RejectionCode.KINETICS_BATH_GAS_DUPLICATE_SPECIES: frozenset({422}),
    RejectionCode.KINETICS_BATH_GAS_MOLE_FRACTION_SUM: frozenset({422}),
    RejectionCode.KINETICS_DECLARATION_CONTRADICTS_RECORD: frozenset({422}),
    RejectionCode.KINETICS_DECLARATION_INVALID: frozenset({422}),
    RejectionCode.KINETICS_DECLARATION_VERSION_UNSUPPORTED: frozenset({422}),
    RejectionCode.KINETICS_DETERMINATION_INVALID: frozenset({422}),
    RejectionCode.KINETICS_DETERMINATION_MISMATCH: frozenset({422}),
    RejectionCode.KINETICS_ENERGY_LEVEL_CONTRADICTION: frozenset({422}),
    RejectionCode.KINETICS_INTERPRETATION_CONFORMER_SELECTION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.KINETICS_INTERPRETATION_STATMECH_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.KINETICS_PROTOCOL_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.KINETICS_REACTION_PATH_POINT_INVALID: frozenset({422}),
    RejectionCode.KINETICS_REACTION_PATH_SCAN_NEEDS_BARRIERLESS: frozenset({422}),
    RejectionCode.KINETICS_SELECTION_POPULATION_TOO_LARGE: frozenset({422}),
    RejectionCode.LAST_ADMIN_DEMOTION: frozenset({409}),
    RejectionCode.LAST_GROUP_MEMBERSHIP: frozenset({409}),
    RejectionCode.LEVEL_OF_THEORY_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.LEVEL_OF_THEORY_METHOD_IS_COMPOUND: frozenset({422}),
    RejectionCode.LEVEL_OF_THEORY_METHOD_WITH_COMPOSITE_SCHEME: frozenset({422}),
    RejectionCode.LEVEL_OF_THEORY_REQUIRES_METHOD_OR_COMPOSITE_SCHEME: frozenset({422}),
    RejectionCode.LIMIT_TOO_LARGE: frozenset({422}),
    RejectionCode.LOWEST_ENERGY_ACROSS_LEVELS: frozenset({422}),
    RejectionCode.LOWEST_ENERGY_UNAVAILABLE: frozenset({422}),
    RejectionCode.MACHINE_REVIEW_CURATOR_REQUESTS_DISABLED: frozenset({403}),
    RejectionCode.MACHINE_REVIEW_DISABLED: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_JOB_CONFLICT: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_JOB_NOT_CANCELLABLE: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_JOB_NOT_FOUND: frozenset({404}),
    RejectionCode.MACHINE_REVIEW_JOB_NOT_OWNED: frozenset({403}),
    RejectionCode.MACHINE_REVIEW_LESSON_NOT_FOUND: frozenset({404}),
    RejectionCode.MACHINE_REVIEW_LESSON_RETIRED: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_LESSON_UNKNOWN_CHECK_CODE: frozenset({422}),
    RejectionCode.MACHINE_REVIEW_MODE_OFF: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_NOT_ALLOWED_FOR_USER: frozenset({403}),
    RejectionCode.MACHINE_REVIEW_PROVIDER_NOT_CONFIGURED: frozenset({409}),
    RejectionCode.MACHINE_REVIEW_REMOTE_RUNNER_UNAVAILABLE: frozenset({409}),
    RejectionCode.MANIFEST_ALREADY_FROZEN: frozenset({409}),
    RejectionCode.MANIFEST_NOT_FROZEN: frozenset({404}),
    RejectionCode.MICRO_REACTION_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.MISSING_FILTER: frozenset({422}),
    RejectionCode.MISSING_IDENTIFIER: frozenset({422}),
    RejectionCode.MISSING_REACTION_SEARCH_FILTER: frozenset({422}),
    RejectionCode.MISSING_STRUCTURE_QUERY: frozenset({422}),
    RejectionCode.MISSING_VERSION_PARENT: frozenset({422}),
    RejectionCode.ML_EXPORT_ALL_CAP_EXCEEDED: frozenset({422}),
    RejectionCode.ML_EXPORT_LOT_UNRESOLVED: frozenset({422}),
    RejectionCode.ML_EXPORT_SEED_EMPTY: frozenset({422}),
    RejectionCode.ML_EXPORT_SEED_UNRESOLVED: frozenset({422}),
    RejectionCode.MULTIPLE_STRUCTURE_QUERIES: frozenset({422}),
    RejectionCode.N_IMAG_CONTRADICTS_MINIMUM: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_ILT_KINETICS_REQUIRED: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_KIND_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_TREATMENT_INCONSISTENT: frozenset({422}),
    RejectionCode.NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED: frozenset({422}),
    RejectionCode.NETWORK_DECLARATION_INVALID: frozenset({422}),
    RejectionCode.NETWORK_DECLARATION_VERSION_UNSUPPORTED: frozenset({422}),
    RejectionCode.NETWORK_ENERGY_SOURCE_SUBJECT_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_ENERGY_SOURCE_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_EXPORT_BODY_TOO_LARGE: frozenset({413}),
    RejectionCode.NETWORK_EXPORT_CHOICE_NOT_ALLOWED: frozenset({422}),
    RejectionCode.NETWORK_EXPORT_MANIFEST_INVALID: frozenset({422}),
    RejectionCode.NETWORK_EXPORT_MANIFEST_STALE: frozenset({422}),
    RejectionCode.NETWORK_EXPORT_REPRESENTATION_CHOICE_INVALID: frozenset({422}),
    RejectionCode.NETWORK_EXPORT_UNSUPPORTED_FORM: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_BATCH_EVALUATE_GRID_TOO_LARGE: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_EVALUATE_GRID_TOO_LARGE: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_EVALUATE_INVALID_POINT: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_EVALUATE_MISSING_PRESSURE: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_EVALUATE_MISSING_TEMPERATURE: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_EVALUATE_MODEL_KIND_NOT_SUPPORTED: frozenset({422}),
    RejectionCode.NETWORK_KINETICS_RATE_UNITS_MISSING: frozenset({422}),
    RejectionCode.NETWORK_SELECTION_POPULATION_TOO_LARGE: frozenset({422}),
    RejectionCode.NETWORK_SELECTION_SNAPSHOT_TOO_LARGE: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_BATH_GAS_MISSING: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_METHOD_MISSING: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_METHOD_NOTE_MISSING: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_REPORTED_REQUIRES_LITERATURE: frozenset({409}),
    RejectionCode.NETWORK_SOLVE_SOFTWARE_MISSING: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_TRANSPORT_NOT_CITABLE: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE: frozenset({422}),
    RejectionCode.NETWORK_SOLVE_TRANSPORT_UNDECLARED: frozenset({422}),
    RejectionCode.NETWORK_STATE_DUPLICATE_COMPOSITION: frozenset({422}),
    RejectionCode.NETWORK_STATE_DUPLICATE_PARTICIPANT: frozenset({422}),
    RejectionCode.NETWORK_STATE_ENERGY_SUM_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_STATE_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.NETWORK_STATE_SURFACE_MISMATCH: frozenset({422}),
    RejectionCode.NETWORK_STATE_SURFACE_UNDETERMINED: frozenset({422}),
    RejectionCode.NETWORK_TABLE_AXIS_UNITS_NOT_BAR_KELVIN: frozenset({422}),
    RejectionCode.NETWORK_TABLE_ORIGIN_REFIT: frozenset({422}),
    RejectionCode.NETWORK_TABLE_POINT_DUPLICATE: frozenset({422}),
    RejectionCode.NETWORK_TABLE_POINT_NOT_POSITIVE_FINITE: frozenset({422}),
    RejectionCode.NETWORK_TABLE_POINT_OUTSIDE_STATED_RANGE: frozenset({422}),
    RejectionCode.NETWORK_TABLE_RATE_UNITS_CONTRADICT_ORDER: frozenset({422}),
    RejectionCode.NETWORK_TABLE_RATE_UNITS_MISSING: frozenset({422}),
    RejectionCode.NETWORK_WELL_NOT_SINGLE_SPECIES: frozenset({422}),
    RejectionCode.NON_FINITE_VALUE: frozenset({422}),
    RejectionCode.OBSERVATION_IDENTITY_ALREADY_SET: frozenset({422}),
    RejectionCode.OBSERVATION_IDENTITY_ATTACH_REQUIRES_SUBMISSION: frozenset({422}),
    RejectionCode.OBSERVATION_IDENTITY_HINT_CONFLICT: frozenset({422}),
    RejectionCode.OBSERVATION_IDENTITY_TARGET_NOT_GROUND_STATE_MINIMUM: frozenset({422}),
    RejectionCode.OFFSET_TOO_LARGE: frozenset({422}),
    RejectionCode.ORCID_TAKEN: frozenset({409}),
    RejectionCode.ORIENTATION_REQUIRES_REACTION_SIDES: frozenset({422}),
    RejectionCode.OUTPUT_LOG_SIGNATURE_UNRECOGNIZED: frozenset({422}),
    RejectionCode.OWNER_MISSING: frozenset({404}),
    RejectionCode.PARAMETER_RENAMED: frozenset({422}),
    RejectionCode.PARAMETER_VALUE_REQUIRES_KEY: frozenset({422}),
    RejectionCode.PATH_SEARCH_RESULT_NOT_FOUND: frozenset({404}),
    RejectionCode.POST_SEARCH_FIELDS_MUST_BE_IN_BODY: frozenset({422}),
    RejectionCode.PRESSURE_ALIAS_CONFLICT: frozenset({422}),
    RejectionCode.QUERY_TOO_EXPENSIVE: frozenset({422}),
    RejectionCode.RATE_LIMIT_EXCEEDED: frozenset({429}),
    RejectionCode.RATIONALE_REQUIRED: frozenset({422}),
    RejectionCode.REACTANT_SIDE_NOT_A_SIDE_OF_ENTRY: frozenset({422}),
    RejectionCode.REACTION_CHARGE_NOT_CONSERVED: frozenset({422}),
    RejectionCode.REACTION_ENTRY_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.REACTION_ENTRY_NULL_REACTION: frozenset({422}),
    RejectionCode.REACTION_FAMILY_CONFLICT: frozenset({422}),
    RejectionCode.REACTION_FAMILY_NEAR_MATCH: frozenset({422}),
    RejectionCode.REACTION_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.REACTION_MASS_BALANCE_FAILED: frozenset({422}),
    RejectionCode.REACTION_REVERSIBLE_PARAMETER_REMOVED: frozenset({422}),
    RejectionCode.RECORD_DELETED: frozenset({410}),
    RejectionCode.RECORD_DELETION_CITED: frozenset({409}),
    RejectionCode.RECORD_DELETION_IN_PUBLISHED_RELEASE: frozenset({409}),
    RejectionCode.RECORD_DELETION_TYPE_NOT_SUPPORTED: frozenset({422}),
    RejectionCode.RECORD_HAS_EVIDENCE_GAPS: frozenset({422}),
    RejectionCode.RECORD_HAS_NO_SUBJECT: frozenset({422}),
    RejectionCode.RECORD_IMMUTABLE: frozenset({409}),
    RejectionCode.RECORD_IS_REFERENCE_TIER: frozenset({404}),
    RejectionCode.RECORD_NOT_APPROVED: frozenset({422}),
    RejectionCode.RECORD_NOT_FOUND: frozenset({404}),
    RejectionCode.RECORD_REF_NOT_SELECTABLE: frozenset({422}),
    RejectionCode.RECORD_SELF_APPROVAL: frozenset({403}),
    RejectionCode.RECORD_SELF_CHECK: frozenset({403}),
    RejectionCode.RECORD_SUBJECT_MISMATCH: frozenset({422}),
    RejectionCode.RECORD_TYPE_NOT_REVIEWABLE: frozenset({422}),
    RejectionCode.RECORD_TYPE_NOT_SELECTABLE: frozenset({422}),
    RejectionCode.REFERENCE_CONFLICT: frozenset({409}),
    RejectionCode.REFERENCE_PAGING_REQUIRES_INCLUDE_REFERENCE: frozenset({422}),
    RejectionCode.REFERENCE_RECORD_NOT_APPROVABLE: frozenset({409}),
    RejectionCode.RELATIVE_CONFORMER_ENERGY_COMPARE_IDENTICAL_PROTOCOLS: frozenset({422}),
    RejectionCode.RELATIVE_CONFORMER_ENERGY_POPULATION_TOO_LARGE: frozenset({422}),
    RejectionCode.RELATIVE_CONFORMER_ENERGY_SCOPE_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.RELATIVE_CONFORMER_ENERGY_UNSUPPORTED: frozenset({422}),
    RejectionCode.RELEASE_NOT_DRAFT: frozenset({409}),
    RejectionCode.RELEASE_NOT_PUBLISHED: frozenset({409}),
    RejectionCode.RELEASE_SCOPING_NOT_IMPLEMENTED: frozenset({422}),
    RejectionCode.RELEASE_SELECTION_REFERENCE_TIER: frozenset({422}),
    RejectionCode.RELEASE_SELECTS_NOTHING: frozenset({422}),
    RejectionCode.RELEASE_TAG_TAKEN: frozenset({409}),
    RejectionCode.REQUEST_BODY_TOO_LARGE: frozenset({413}),
    RejectionCode.REQUIRED_SOURCES_NOT_APPROVED: frozenset({409}),
    RejectionCode.RIGHTS_ATTESTATION_NOT_DEPOSITOR: frozenset({403}),
    RejectionCode.RIGHTS_ATTESTATION_REQUIRES_CURATOR: frozenset({403}),
    RejectionCode.RIGHTS_BASIS_INCOMPATIBLE: frozenset({422}),
    RejectionCode.RIGHTS_BASIS_MISSING: frozenset({422}),
    RejectionCode.RIGHTS_LICENSE_BLANK: frozenset({422}),
    RejectionCode.RIGHTS_SOURCE_TERMS_REQUIRED: frozenset({422}),
    RejectionCode.SCAN_RESULT_NOT_FOUND: frozenset({404}),
    RejectionCode.SCF_STABILITY_SOURCE_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.SCF_STABILITY_SOURCE_CONFORMER_UNANCHORED: frozenset({422}),
    RejectionCode.SCF_STABILITY_SOURCE_CYCLE: frozenset({422}),
    RejectionCode.SCF_STABILITY_SOURCE_GEOMETRY_MISMATCH: frozenset({422}),
    RejectionCode.SELECTION_ALREADY_STANDS: frozenset({409}),
    RejectionCode.SELECTION_ALREADY_SUPERSEDED: frozenset({409}),
    RejectionCode.SELECTION_NO_LONGER_APPROVED: frozenset({422}),
    RejectionCode.SELECTION_SOURCE_WITHDRAWN: frozenset({422}),
    RejectionCode.SMILES_TOO_LONG: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENT_DERIVED: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENT_DUPLICATE: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENT_NOT_ON_SP: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENT_TOTAL_MISMATCH: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENTS_DO_NOT_SUM: frozenset({422}),
    RejectionCode.SP_ENERGY_COMPONENTS_REQUIRE_ENERGY: frozenset({422}),
    RejectionCode.SPECIES_ENTRY_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.SPECIES_ENTRY_REF_CONTRADICTS_QUERY: frozenset({422}),
    RejectionCode.SPECIES_GEOMETRY_COMPOSITION_MISMATCH: frozenset({422}),
    RejectionCode.SPECIES_GEOMETRY_ISOTOPE_MISMATCH: frozenset({422}),
    RejectionCode.SPECIES_HANDLE_CONFLICT: frozenset({422}),
    RejectionCode.SPECIES_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.SPECIES_KIND_CONFLICT: frozenset({422}),
    RejectionCode.SPECIES_MULTIPLICITY_PARITY_MISMATCH: frozenset({422}),
    RejectionCode.SPECIES_NAME_DUPLICATE: frozenset({409}),
    RejectionCode.SPECIES_NAME_INVALID: frozenset({422}),
    RejectionCode.SPECIES_NAME_QUERY_INVALID: frozenset({422}),
    RejectionCode.SPECIES_SMILES_CHARGE_MISMATCH: frozenset({422}),
    RejectionCode.SPECIES_SMILES_DATIVE_ACCEPTOR_HYDROGENS: frozenset({422}),
    RejectionCode.SPECIES_SMILES_HYDROGEN_DATIVE_DONOR: frozenset({422}),
    RejectionCode.SPECIES_SMILES_HYDROGEN_FOLDED: frozenset({422}),
    RejectionCode.SPECIES_SMILES_INVALID: frozenset({422}),
    RejectionCode.SPECIES_STEREO_CONTRADICTION: frozenset({422}),
    RejectionCode.SPECIES_STEREO_LABEL_INVALID: frozenset({422}),
    RejectionCode.SPECIES_STEREO_ON_NON_ELEMENT_BOND: frozenset({422}),
    RejectionCode.STATE_CONFLICT: frozenset({409}),
    RejectionCode.STATMECH_CALCULATION_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.STATMECH_ENERGY_LEVEL_AMBIGUOUS: frozenset({422}),
    RejectionCode.STATMECH_ENERGY_LEVEL_CONTRADICTION: frozenset({422}),
    RejectionCode.STATMECH_ENERGY_LEVEL_REQUIRES_SP: frozenset({422}),
    RejectionCode.STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED: frozenset({422}),
    RejectionCode.STATMECH_MODEL_DECLARATION_INVALID: frozenset({422}),
    RejectionCode.STATMECH_MODEL_DECLARATION_MISMATCH: frozenset({422}),
    RejectionCode.STATMECH_MODEL_DECLARATION_VERSION_UNSUPPORTED: frozenset({422}),
    RejectionCode.STATMECH_ROLE_DUPLICATE: frozenset({422}),
    RejectionCode.STATMECH_SELECTION_BOUND_EXCEEDED: frozenset({422}),
    RejectionCode.STATMECH_SELECTION_SCOPE_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.STATMECH_SELECTION_UNSUPPORTED: frozenset({422}),
    RejectionCode.STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.STATMECH_SOURCE_ROLE_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.STATMECH_SP_GEOMETRY_MISMATCH: frozenset({422}),
    RejectionCode.STATMECH_SUBJECT_NOT_EXACTLY_ONE: frozenset({409}),
    RejectionCode.STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.STORED_SPECIES_SMILES_UNPARSEABLE: frozenset({422}),
    RejectionCode.STRUCTURE_DECLARATION_INVALID: frozenset({422}),
    RejectionCode.STRUCTURE_DECLARATION_VERSION_UNSUPPORTED: frozenset({422}),
    RejectionCode.STRUCTURE_DETERMINATION_INVALID: frozenset({422}),
    RejectionCode.STRUCTURE_DETERMINATION_MISMATCH: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_ADJUDICATION_NEEDS_TARGET: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_ALREADY_SETTLED: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_CORRECTION_NEEDS_ADJUDICATION: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_CORRECTION_SUBJECT_MISMATCH: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_DISMISSAL_NEEDS_TARGET: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_LITERATURE_UNIDENTIFIED: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_RATIONALE_REQUIRED: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_REFERENCE_INVALID: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_REFERENCE_NOT_FOUND: frozenset({404}),
    RejectionCode.STRUCTURE_FINDING_ROLE_MISMATCH: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_SCOPE_SUBJECT_MISMATCH: frozenset({422}),
    RejectionCode.STRUCTURE_FINDING_SUBJECT_NOT_FOUND: frozenset({404}),
    RejectionCode.STRUCTURE_SELECTION_EVIDENCE_TOO_LARGE: frozenset({422}),
    RejectionCode.STRUCTURE_SELECTION_MANIFEST_TOO_LARGE: frozenset({422}),
    RejectionCode.STRUCTURE_SELECTION_POPULATION_TOO_LARGE: frozenset({422}),
    RejectionCode.STRUCTURE_SELECTION_TRAVERSAL_TOO_DEEP: frozenset({422}),
    RejectionCode.STRUCTURE_SELECTION_UNSUPPORTED: frozenset({422}),
    RejectionCode.SUBJECT_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.SUBMISSION_APPROVAL_BLOCKED: frozenset({409}),
    RejectionCode.SUBMISSION_HAS_NO_APPROVABLE_RECORD: frozenset({409}),
    RejectionCode.SUBMISSION_REJECTION_BLOCKED: frozenset({409}),
    RejectionCode.SUBMISSION_REVIEW_INCOMPLETE: frozenset({409}),
    RejectionCode.SUBMISSION_SELF_APPROVAL: frozenset({403}),
    RejectionCode.SUBMISSION_SUPERSEDE_NOT_OWNER: frozenset({403}),
    RejectionCode.SUPERSEDED_RECORD_NOT_APPROVABLE: frozenset({409}),
    RejectionCode.SUPERSEDES_SAME_RECORD: frozenset({422}),
    RejectionCode.TCKDB_CLIENT_VERSION_INVALID: frozenset({426}),
    RejectionCode.TCKDB_CLIENT_VERSION_MISSING: frozenset({426}),
    RejectionCode.TCKDB_CLIENT_VERSION_UNSUPPORTED: frozenset({426}),
    RejectionCode.TERM_SYMBOL_INVALID: frozenset({422}),
    RejectionCode.THERMO_DECLARATION_INVALID: frozenset({422}),
    RejectionCode.THERMO_DECLARED_BY_RECORD_INCOHERENT: frozenset({422}),
    RejectionCode.THERMO_DECLARED_BY_TARGET_INCOHERENT: frozenset({422}),
    RejectionCode.THERMO_ENERGY_LEVEL_AMBIGUOUS: frozenset({422}),
    RejectionCode.THERMO_ENERGY_LEVEL_CONTRADICTION: frozenset({422}),
    RejectionCode.THERMO_ENERGY_LEVEL_REQUIRES_SP: frozenset({422}),
    RejectionCode.THERMO_ENERGY_SP_AND_COMPOSITE_LINKED: frozenset({422}),
    RejectionCode.THERMO_PROTOCOL_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_PROTOCOL_VERSION_UNSUPPORTED: frozenset({422}),
    RejectionCode.THERMO_RECIPE_NAME_LISTED: frozenset({422}),
    RejectionCode.THERMO_ROLE_DUPLICATE: frozenset({422}),
    RejectionCode.THERMO_SELECTION_CONDITION_CONFLICT: frozenset({422}),
    RejectionCode.THERMO_SELECTION_POPULATION_TOO_LARGE: frozenset({422}),
    RejectionCode.THERMO_SOURCE_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_SOURCE_ROLE_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_SP_GEOMETRY_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_STATMECH_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_TARGET_GROUP_NOT_ALLOWED: frozenset({422}),
    RejectionCode.THERMO_TARGET_GROUP_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.THERMO_TARGET_GROUP_REQUIRED: frozenset({422}),
    RejectionCode.THERMOML_DOI_CONFLICT: frozenset({422}),
    RejectionCode.THERMOML_FILE_TOO_LARGE: frozenset({422}),
    RejectionCode.THERMOML_INVALID_BASE64: frozenset({422}),
    RejectionCode.THERMOML_NO_SUPPORTED_CONTENT: frozenset({422}),
    RejectionCode.THERMOML_SCHEMA_INVALID: frozenset({422}),
    RejectionCode.TOO_MANY_ELEMENT_SYMBOLS: frozenset({422}),
    RejectionCode.TRANSITION_STATE_CALCULATION_CONFORMER_KEY: frozenset({422}),
    RejectionCode.TRANSITION_STATE_CALCULATION_SPECIES_GEOMETRY: frozenset({422}),
    RejectionCode.TRANSITION_STATE_CHARGE_MISMATCH: frozenset({422}),
    RejectionCode.TRANSITION_STATE_COMPOSITION_MISMATCH: frozenset({422}),
    RejectionCode.TRANSITION_STATE_IRC_MAPPING_ELEMENT_MISMATCH: frozenset({422}),
    RejectionCode.TRANSITION_STATE_KEY_UNDECLARED: frozenset({422}),
    RejectionCode.TRANSITION_STATE_MULTIPLICITY_PARITY_MISMATCH: frozenset({422}),
    RejectionCode.TRANSITION_STATE_NO_IMAGINARY_MODE: frozenset({422}),
    RejectionCode.TRANSITION_STATE_REACTION_COORDINATE_AMBIGUOUS: frozenset({422}),
    RejectionCode.TRANSITION_STATE_REACTION_COORDINATE_NOT_DESIGNATED: frozenset({422}),
    RejectionCode.TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH: frozenset({422}),
    RejectionCode.TS_ENERGY_ORDERING_SOURCE_TYPE_MISMATCH: frozenset({422}),
    RejectionCode.TS_ENERGY_ORDERING_STATED_ENERGY_MISMATCH: frozenset({422}),
    RejectionCode.UNIQUE_CONFLICT: frozenset({409}),
    RejectionCode.UNKNOWN_CALCULATION_ARTIFACT_REF: frozenset({404}),
    RejectionCode.UNKNOWN_CALCULATION_REF: frozenset({404}),
    RejectionCode.UNKNOWN_CONFORMER_GROUP_REF: frozenset({404}),
    RejectionCode.UNKNOWN_CONFORMER_SELECTION: frozenset({404}),
    RejectionCode.UNKNOWN_CURATION_POLICY: frozenset({404}),
    RejectionCode.UNKNOWN_ELEMENT_SYMBOL: frozenset({422}),
    RejectionCode.UNKNOWN_INCLUDE_TOKEN: frozenset({422}),
    RejectionCode.UNKNOWN_KINETICS_DETERMINATION_REF: frozenset({404}),
    RejectionCode.UNKNOWN_KINETICS_REF: frozenset({404}),
    RejectionCode.UNKNOWN_MANIFEST_SCHEMA: frozenset({409}),
    RejectionCode.UNKNOWN_NETWORK_CHANNEL: frozenset({404}),
    RejectionCode.UNKNOWN_NETWORK_KINETICS_REF: frozenset({404}),
    RejectionCode.UNKNOWN_NETWORK_SOLVE_REF: frozenset({404}),
    RejectionCode.UNKNOWN_QUERY_PARAMETER: frozenset({422}),
    RejectionCode.UNKNOWN_RECORD: frozenset({404}),
    RejectionCode.UNKNOWN_RECORD_TYPE: frozenset({422}),
    RejectionCode.UNKNOWN_RELEASE: frozenset({404}),
    RejectionCode.UNKNOWN_RELEASE_ARTIFACT: frozenset({404}),
    RejectionCode.UNKNOWN_SELECTION: frozenset({404}),
    RejectionCode.UNKNOWN_STATMECH_CANDIDATE_REF: frozenset({404}),
    RejectionCode.UNKNOWN_STATMECH_REF: frozenset({404}),
    RejectionCode.UNKNOWN_STRUCTURE_DETERMINATION_REF: frozenset({404}),
    RejectionCode.UNKNOWN_STRUCTURE_MEMBER_REF: frozenset({404}),
    RejectionCode.UNKNOWN_TRANSITION_STATE_ENTRY_REF: frozenset({404}),
    RejectionCode.UNKNOWN_TRANSPORT_REF: frozenset({404}),
    RejectionCode.UNSAFE_LOWEST_ENERGY_COMPARISON: frozenset({422}),
    RejectionCode.UNSUPPORTED_FILTER: frozenset({422}),
    RejectionCode.UNSUPPORTED_RANKING_FOR_CALCULATION_TYPE: frozenset({422}),
    RejectionCode.UNSUPPORTED_REACTION_MOLECULARITY: frozenset({422}),
    RejectionCode.UNSUPPORTED_RELEASE_RECORD_TYPE: frozenset({422}),
    RejectionCode.USER_NOT_FOUND: frozenset({404}),
    RejectionCode.USERNAME_TAKEN: frozenset({409}),
    RejectionCode.WITHDRAW_REASON_REQUIRED: frozenset({422}),
}

#: Codes whose condition is deterministic: the identical request
#: will meet the identical answer however long a client waits, so
#: replaying it is a backoff schedule with no exit. Bare strings
#: rather than ``RejectionCode`` members, because these arrive at a
#: 5xx and refuse nothing the caller did -- there is no branch for a
#: depositor to write, only a retry to abandon.
#:
#: Consulted by ``RetryPolicy.code_is_retryable``. It is a *deny*
#: list on purpose: a code absent from it is retried exactly as it
#: was before this set existed, so a server newer than this package
#: can add a transient failure without a pinned client silently
#: giving up on it. Abandoning a real blip is the worse bug.
NON_RETRYABLE_CODES: frozenset[str] = frozenset(
    {
        "artifact_integrity_failed",
        "artifact_object_missing",
    }
)


def rejection_code(value: object) -> RejectionCode | None:
    """Return the member for *value*, or ``None`` if this client cannot name it.

    ``None`` covers three genuinely different situations, and a caller
    should treat all three the same way -- as a refusal it does not have
    a specific branch for: the server is newer than this client and sent
    a code added since; the refusal was not a scientific one (a rate
    limit, an authentication failure, a generic conflict); or there was
    no code at all.
    """
    if not isinstance(value, str):
        return None
    try:
        return RejectionCode(value)
    except ValueError:
        return None

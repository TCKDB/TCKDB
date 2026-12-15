"""Store a computed rate with no saddle point, with the method that produced it and the files behind it.

Renames the enum type ``network_channel_rate_treatment`` to ``rate_treatment`` and adds ``vrc_tst``,
``variational_tst_scan`` and ``capture`` to it, so one vocabulary names how a network path and a standalone rate was
obtained. Adds ``kinetics_calc_role.reaction_path_scan`` and ``reaction_path_point``.

Adds ``kinetics_barrierless_treatment`` (one row per barrierless kinetics record: the method and the fields of that
method, checked per method) and ``kinetics_artifact`` (a MESS input, a flux file or an optional companion stored with
the record; a flux file carries its MESS barrier label). ``kinetics_source_calculation`` gains ``path_ordinal`` and
``path_coordinate_angstrom``, set for the ``reaction_path_point`` role only. The ``evidence_gaps_known`` check of
``record_review`` accepts the ten ``kinetics_barrierless_*`` gaps. The function of the approval-sources trigger is
replaced: a kinetics record also waits for the scan and the path points it cites and for the high-pressure-limit rate
an inverse Laplace transform starts from.

No stored row changes.

``downgrade`` refuses while a barrierless treatment, a stored kinetics file, or a ``reaction_path_scan`` or
``reaction_path_point`` link exists, or while a network solve states a treatment that exists only here. Otherwise it
restores the previous trigger function and gap check, drops both tables, the new columns and the new types, rebuilds
``kinetics_calc_role`` and ``rate_treatment`` without the new values, and renames the type back.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "153b3e08e506"
down_revision: Union[str, Sequence[str], None] = "c7a4e9d2b6f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_TREATMENTS = ("vrc_tst", "variational_tst_scan", "capture")
_OLD_TREATMENTS = ("rrkm", "variational_tst", "phase_space_theory", "inverse_laplace_transform")
_OLD_ROLES = (
    "reactant_energy",
    "product_energy",
    "ts_energy",
    "freq",
    "irc",
    "master_equation",
    "fit_source",
)

_ARTIFACT_KINDS = (
    "mess_input",
    "vrc_flux",
    "vrc_sampling_template",
    "vrc_tst_input",
    "vrc_dividing_surfaces",
    "vrc_structure_input",
    "vrc_raw_flux",
    "mess_output",
)

_THERMO_GAPS = ("thermo_target_not_stated", "thermo_enthalpy_reference_not_stated")
_BARRIERLESS_GAPS = (
    "kinetics_barrierless_mess_input_missing",
    "kinetics_barrierless_flux_file_missing",
    "kinetics_barrierless_sampling_level_not_stated",
    "kinetics_barrierless_correction_level_not_stated",
    "kinetics_barrierless_correction_factor_not_stated",
    "kinetics_barrierless_path_points_not_linked",
    "kinetics_barrierless_path_coordinate_not_stated",
    "kinetics_barrierless_model_parameters_not_stated",
    "kinetics_barrierless_high_pressure_rate_not_cited",
    "kinetics_barrierless_high_pressure_rate_not_backed",
)
_GAPS_CHECK = "ck_record_review_evidence_gaps_known"
_ILT_CHECK = "ck_network_solve_channel_treatment_ilt_cites_kinetics"
_ILT_EXPRESSION = "(treatment = 'inverse_laplace_transform') = (high_pressure_kinetics_id IS NOT NULL)"

_FUNCTION_HEAD = (
    "CREATE OR REPLACE FUNCTION public.tckdb_record_review_requires_approved_sources() RETURNS trigger\n"
    "    LANGUAGE plpgsql\n"
    "    SET search_path TO 'pg_catalog', 'public'\n"
    "    AS $_$"
)
_FUNCTION_TAIL = "$_$;"

_BODY = r"""
        DECLARE current_status public.record_review_status; open_source boolean; product_ref text;
        BEGIN
            IF NEW.record_type::text NOT IN ('kinetics', 'network_solve', 'statmech', 'thermo', 'transport') THEN
                RETURN NULL;
            END IF;
            SELECT r.status INTO current_status FROM public.record_review r WHERE r.id = NEW.id;
            IF current_status IS DISTINCT FROM 'approved' THEN
                RETURN NULL;
            END IF;
            IF NEW.record_type = 'kinetics' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM kinetics_source_calculation l WHERE l.kinetics_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('freq', 'product_energy', 'reactant_energy', 'reaction_path_point', 'reaction_path_scan', 'ts_energy') UNION ALL SELECT a.statmech_id AS source_id, 'statmech' AS source_type FROM kinetics_interpretation_assignment a WHERE a.kinetics_id = NEW.record_id UNION ALL SELECT a.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_interpretation_assignment a WHERE a.kinetics_id = NEW.record_id AND a.transition_state_entry_id IS NOT NULL UNION ALL SELECT d.target_transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics k JOIN kinetics_determination d ON d.id = k.determination_id WHERE k.id = NEW.record_id AND d.target_transition_state_entry_id IS NOT NULL UNION ALL SELECT a.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_tunneling_application a WHERE a.kinetics_id = NEW.record_id UNION ALL SELECT c.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_source_calculation l JOIN calculation c ON c.id = l.calculation_id WHERE l.kinetics_id = NEW.record_id AND l.role::text IN ('freq', 'product_energy', 'reactant_energy', 'reaction_path_point', 'reaction_path_scan', 'ts_energy') AND c.transition_state_entry_id IS NOT NULL UNION ALL SELECT t.high_pressure_kinetics_id AS source_id, 'kinetics' AS source_type FROM kinetics_barrierless_treatment t WHERE t.kinetics_id = NEW.record_id AND t.high_pressure_kinetics_id IS NOT NULL UNION ALL SELECT nk.solve_id AS source_id, 'network_solve' AS source_type FROM kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id WHERE k.id = NEW.record_id) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'network_solve' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_source_calculation l WHERE l.solve_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('barrier_energy', 'barrier_freq', 'well_energy', 'well_freq') UNION ALL SELECT l.source_calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_state_energy l WHERE l.solve_id = NEW.record_id AND l.source_calculation_id IS NOT NULL UNION ALL SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_state_energy_source l WHERE l.solve_id = NEW.record_id AND l.calculation_id IS NOT NULL UNION ALL SELECT l.source_calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_channel_barrier l WHERE l.solve_id = NEW.record_id AND l.source_calculation_id IS NOT NULL UNION ALL SELECT b.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM network_solve_channel_barrier b WHERE b.solve_id = NEW.record_id UNION ALL SELECT t.high_pressure_kinetics_id AS source_id, 'kinetics' AS source_type FROM network_solve_channel_treatment t WHERE t.solve_id = NEW.record_id AND t.high_pressure_kinetics_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'statmech' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM statmech_source_calculation l WHERE l.statmech_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('composite', 'freq', 'opt', 'scan', 'sp') UNION ALL SELECT t.source_scan_calculation_id AS source_id, 'calculation' AS source_type FROM statmech_torsion t WHERE t.statmech_id = NEW.record_id AND t.source_scan_calculation_id IS NOT NULL UNION ALL SELECT s.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM statmech s WHERE s.id = NEW.record_id AND s.transition_state_entry_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'thermo' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM thermo_source_calculation l WHERE l.thermo_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('composite', 'freq', 'opt', 'sp') UNION ALL SELECT t.statmech_id AS source_id, 'statmech' AS source_type FROM thermo t WHERE t.id = NEW.record_id AND t.statmech_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'transport' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM transport_source_calculation l WHERE l.transport_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('full_transport')) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            END IF;
            IF open_source THEN
                EXECUTE format('SELECT public_ref FROM public.%I WHERE id = $1', NEW.record_type::text)
                    INTO product_ref USING NEW.record_id;
                RAISE EXCEPTION 'required_sources_not_approved: a required source is not approved'
                    USING ERRCODE = '23514', CONSTRAINT = 'tckdb_record_review_requires_approved_sources',
                        DETAIL = format('record_type=%s;record_ref=%s', NEW.record_type, coalesce(product_ref, ''));
            END IF;
            RETURN NULL;
        END;
    """

_HIGH_PRESSURE_EDGE = (
    " UNION ALL SELECT t.high_pressure_kinetics_id AS source_id, 'kinetics' AS source_type "
    "FROM kinetics_barrierless_treatment t WHERE t.kinetics_id = NEW.record_id AND t.high_pressure_kinetics_id IS NOT NULL"
)
_ROLES_NEW = "('freq', 'product_energy', 'reactant_energy', 'reaction_path_point', 'reaction_path_scan', 'ts_energy')"
_ROLES_OLD = "('freq', 'product_energy', 'reactant_energy', 'ts_energy')"


def _previous_body() -> str:
    """The function body before this revision: no scan role and no high-pressure-limit edge."""
    assert _ROLES_NEW in _BODY and _HIGH_PRESSURE_EDGE in _BODY
    return _BODY.replace(_ROLES_NEW, _ROLES_OLD).replace(_HIGH_PRESSURE_EDGE, "")


def _execute(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _gaps_check(gaps: Sequence[str]) -> str:
    return "evidence_gaps <@ ARRAY[" + ", ".join(f"'{gap}'" for gap in gaps) + "]::text[]"


def _sha256_check(table: str) -> None:
    op.create_check_constraint(op.f(f"ck_{table}_sha256_lower_hex"), table, "sha256 ~ '^[0-9a-f]{64}$'")
    op.create_check_constraint(op.f(f"ck_{table}_bytes_gt_0"), table, "bytes > 0")


def upgrade() -> None:
    op.execute("ALTER TYPE network_channel_rate_treatment RENAME TO rate_treatment")
    for value in _NEW_TREATMENTS:
        op.execute(f"ALTER TYPE rate_treatment ADD VALUE IF NOT EXISTS '{value}'")
    op.execute("ALTER TYPE kinetics_calc_role ADD VALUE IF NOT EXISTS 'reaction_path_scan'")
    op.execute("ALTER TYPE kinetics_calc_role ADD VALUE IF NOT EXISTS 'reaction_path_point'")
    kinds = ", ".join(f"'{kind}'" for kind in _ARTIFACT_KINDS)
    op.execute(f"CREATE TYPE kinetics_artifact_kind AS ENUM ({kinds})")
    op.execute("CREATE TYPE capture_model AS ENUM ('langevin', 'su_chesnavich', 'average_dipole_orientation')")
    op.execute("CREATE TYPE pst_tst_level AS ENUM ('ej', 'e', 't', 'j0')")
    op.execute("CREATE TYPE pst_prefactor_source AS ENUM ('computed', 'literature', 'estimated')")

    op.create_table(
        "kinetics_barrierless_treatment",
        sa.Column("kinetics_id", sa.BigInteger(), nullable=False),
        sa.Column("method", postgresql.ENUM(name="rate_treatment", create_type=False), nullable=False),
        sa.Column("sampling_level_of_theory_id", sa.BigInteger(), nullable=True),
        sa.Column("correction_level_of_theory_id", sa.BigInteger(), nullable=True),
        sa.Column("correction_none", sa.Boolean(), nullable=True),
        sa.Column("dynamical_correction_factor", sa.Double(), nullable=True),
        sa.Column("sampling_relative_error", sa.Double(), nullable=True),
        sa.Column("fragment_symmetry_number_a", sa.SmallInteger(), nullable=True),
        sa.Column("fragment_symmetry_number_b", sa.SmallInteger(), nullable=True),
        sa.Column("identical_fragments", sa.Boolean(), nullable=True),
        sa.Column("facets_sampled", sa.Integer(), nullable=True),
        sa.Column("facets_total", sa.Integer(), nullable=True),
        sa.Column("master_equation_symmetry_factor", sa.Double(), nullable=True),
        sa.Column("pst_potential_prefactor_au", sa.Double(), nullable=True),
        sa.Column("pst_potential_exponent", sa.SmallInteger(), nullable=True),
        sa.Column("pst_tst_level", postgresql.ENUM(name="pst_tst_level", create_type=False), nullable=True),
        sa.Column(
            "pst_prefactor_source", postgresql.ENUM(name="pst_prefactor_source", create_type=False), nullable=True
        ),
        sa.Column("path_coordinate_atom_1", sa.SmallInteger(), nullable=True),
        sa.Column("path_coordinate_atom_2", sa.SmallInteger(), nullable=True),
        sa.Column("capture_model", postgresql.ENUM(name="capture_model", create_type=False), nullable=True),
        sa.Column("capture_polarizability_angstrom3", sa.Double(), nullable=True),
        sa.Column("capture_dipole_debye", sa.Double(), nullable=True),
        sa.Column("high_pressure_kinetics_id", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("kinetics_id", name=op.f("pk_kinetics_barrierless_treatment")),
        sa.ForeignKeyConstraint(
            ["kinetics_id"],
            ["kinetics.id"],
            name=op.f("fk_kinetics_barrierless_treatment_kinetics_id_kinetics"),
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["sampling_level_of_theory_id"],
            ["level_of_theory.id"],
            name="fk_kinetics_barrierless_treatment_sampling_lot",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["correction_level_of_theory_id"],
            ["level_of_theory.id"],
            name="fk_kinetics_barrierless_treatment_correction_lot",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["high_pressure_kinetics_id"],
            ["kinetics.id"],
            name="fk_kinetics_barrierless_treatment_high_pressure_kinetics",
            deferrable=True,
            initially="IMMEDIATE",
        ),
    )
    op.create_index(
        op.f("ix_kinetics_barrierless_treatment_high_pressure_kinetics_id"),
        "kinetics_barrierless_treatment",
        ["high_pressure_kinetics_id"],
    )
    for name, expression in (
        (
            "method_is_barrierless",
            "method::text IN ('vrc_tst', 'variational_tst_scan', 'phase_space_theory', 'capture', "
            "'inverse_laplace_transform')",
        ),
        (
            "correction_factor_in_range",
            "dynamical_correction_factor IS NULL OR (dynamical_correction_factor > 0 AND dynamical_correction_factor <= 1)",
        ),
        ("sampling_relative_error_gt_0", "sampling_relative_error IS NULL OR sampling_relative_error > 0"),
        (
            "correction_none_no_level",
            "correction_none IS NULL OR (correction_none AND correction_level_of_theory_id IS NULL)",
        ),
        (
            "sigma_numbers_together",
            "(fragment_symmetry_number_a IS NULL) = (fragment_symmetry_number_b IS NULL)",
        ),
        (
            "sigma_numbers_ge_1",
            "(fragment_symmetry_number_a IS NULL OR fragment_symmetry_number_a >= 1) "
            "AND (fragment_symmetry_number_b IS NULL OR fragment_symmetry_number_b >= 1)",
        ),
        ("facets_together", "(facets_sampled IS NULL) = (facets_total IS NULL)"),
        (
            "facets_ge_1",
            "(facets_sampled IS NULL OR facets_sampled >= 1) AND (facets_total IS NULL OR facets_total >= 1)",
        ),
        (
            "me_symmetry_factor_gt_0",
            "master_equation_symmetry_factor IS NULL OR master_equation_symmetry_factor > 0",
        ),
        ("pst_prefactor_gt_0", "pst_potential_prefactor_au IS NULL OR pst_potential_prefactor_au > 0"),
        ("pst_exponent_gt_2", "pst_potential_exponent IS NULL OR pst_potential_exponent > 2"),
        (
            "path_atoms_together",
            "(path_coordinate_atom_1 IS NULL) = (path_coordinate_atom_2 IS NULL)",
        ),
        (
            "path_atoms_are_two_atoms",
            "path_coordinate_atom_1 IS NULL OR (path_coordinate_atom_1 >= 1 AND path_coordinate_atom_2 >= 1 "
            "AND path_coordinate_atom_1 <> path_coordinate_atom_2)",
        ),
        (
            "capture_polarizability_gt_0",
            "capture_polarizability_angstrom3 IS NULL OR capture_polarizability_angstrom3 > 0",
        ),
        ("capture_dipole_ge_0", "capture_dipole_debye IS NULL OR capture_dipole_debye >= 0"),
        (
            "hp_kinetics_not_self",
            "high_pressure_kinetics_id IS NULL OR high_pressure_kinetics_id <> kinetics_id",
        ),
        (
            "vrc_fields_only_for_vrc_tst",
            "method::text = 'vrc_tst' OR num_nonnulls(sampling_level_of_theory_id, correction_level_of_theory_id, "
            "correction_none, dynamical_correction_factor, sampling_relative_error, facets_sampled, facets_total) = 0",
        ),
        (
            "symmetry_only_vrc_and_pst",
            "method::text IN ('vrc_tst', 'phase_space_theory') OR num_nonnulls(fragment_symmetry_number_a, "
            "fragment_symmetry_number_b, identical_fragments, master_equation_symmetry_factor) = 0",
        ),
        (
            "pst_fields_only_for_pst",
            "method::text = 'phase_space_theory' OR num_nonnulls(pst_potential_prefactor_au, "
            "pst_potential_exponent, pst_tst_level, pst_prefactor_source) = 0",
        ),
        (
            "path_only_for_vtst_scan",
            "method::text = 'variational_tst_scan' OR num_nonnulls(path_coordinate_atom_1, path_coordinate_atom_2) = 0",
        ),
        (
            "capture_only_for_capture",
            "method::text = 'capture' OR num_nonnulls(capture_model, capture_polarizability_angstrom3, "
            "capture_dipole_debye) = 0",
        ),
        (
            "hp_kinetics_only_for_ilt",
            "method::text = 'inverse_laplace_transform' OR high_pressure_kinetics_id IS NULL",
        ),
    ):
        op.create_check_constraint(
            op.f(f"ck_kinetics_barrierless_treatment_{name}"), "kinetics_barrierless_treatment", expression
        )

    op.create_table(
        "kinetics_artifact",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kinetics_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", postgresql.ENUM(name="kinetics_artifact_kind", create_type=False), nullable=False),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("mess_barrier_label", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kinetics_artifact")),
        sa.ForeignKeyConstraint(
            ["kinetics_id"],
            ["kinetics.id"],
            name=op.f("fk_kinetics_artifact_kinetics_id_kinetics"),
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_kinetics_artifact_created_by_app_user"),
            deferrable=True,
            initially="IMMEDIATE",
        ),
    )
    op.create_index(op.f("ix_kinetics_artifact_kinetics_id"), "kinetics_artifact", ["kinetics_id"])
    op.create_index(op.f("ix_kinetics_artifact_sha256"), "kinetics_artifact", ["sha256"])
    _sha256_check("kinetics_artifact")
    op.create_check_constraint(
        op.f("ck_kinetics_artifact_label_only_for_vrc_flux"),
        "kinetics_artifact",
        "(kind::text = 'vrc_flux') = (mess_barrier_label IS NOT NULL)",
    )

    for table in ("kinetics_barrierless_treatment", "kinetics_artifact"):
        op.execute(
            f"CREATE TRIGGER trg_as_child_{table} BEFORE INSERT OR DELETE OR UPDATE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.tckdb_guard_accepted_child('kinetics', 'kinetics_id')"
        )
        op.execute(
            f"CREATE TRIGGER trg_as_truncate_{table} BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.tckdb_reject_truncate()"
        )

    op.add_column("kinetics_source_calculation", sa.Column("path_ordinal", sa.SmallInteger(), nullable=True))
    op.add_column("kinetics_source_calculation", sa.Column("path_coordinate_angstrom", sa.Double(), nullable=True))
    op.create_check_constraint(
        op.f("ck_kinetics_source_calculation_path_fields_with_point_role"),
        "kinetics_source_calculation",
        "(role::text = 'reaction_path_point' AND path_ordinal IS NOT NULL AND path_coordinate_angstrom IS NOT NULL) "
        "OR (role::text <> 'reaction_path_point' AND path_ordinal IS NULL AND path_coordinate_angstrom IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_kinetics_source_calculation_path_point_values_positive"),
        "kinetics_source_calculation",
        "(path_ordinal IS NULL OR path_ordinal >= 1) AND "
        "(path_coordinate_angstrom IS NULL OR path_coordinate_angstrom > 0)",
    )
    op.create_index(
        "uq_kinetics_source_calculation_path_ordinal",
        "kinetics_source_calculation",
        ["kinetics_id", "path_ordinal"],
        unique=True,
        postgresql_where=sa.text("path_ordinal IS NOT NULL"),
    )

    op.drop_constraint(op.f(_GAPS_CHECK), "record_review", type_="check")
    op.create_check_constraint(op.f(_GAPS_CHECK), "record_review", _gaps_check((*_THERMO_GAPS, *_BARRIERLESS_GAPS)))

    _execute(_FUNCTION_HEAD + _BODY + _FUNCTION_TAIL)


def downgrade() -> None:
    bind = op.get_bind()
    treatments = bind.scalar(sa.text("SELECT count(*) FROM kinetics_barrierless_treatment"))
    files = bind.scalar(sa.text("SELECT count(*) FROM kinetics_artifact"))
    scans = bind.scalar(
        sa.text(
            "SELECT count(*) FROM kinetics_source_calculation "
            "WHERE role::text IN ('reaction_path_scan', 'reaction_path_point')"
        )
    )
    paths = bind.scalar(
        sa.text(
            "SELECT count(*) FROM network_solve_channel_treatment WHERE treatment::text IN "
            "('vrc_tst', 'variational_tst_scan', 'capture')"
        )
    )
    if treatments or files or scans or paths:
        raise RuntimeError(
            f"{treatments} barrierless treatment(s), {files} stored kinetics file(s), {scans} reaction_path_scan or "
            f"reaction_path_point link(s) and {paths} channel treatment(s) of a barrierless-only kind exist; delete those records "
            "before downgrading, as dropping the tables or the enum values would delete or merge them."
        )
    _execute(_FUNCTION_HEAD + _previous_body() + _FUNCTION_TAIL)
    op.drop_constraint(op.f(_GAPS_CHECK), "record_review", type_="check")
    op.create_check_constraint(op.f(_GAPS_CHECK), "record_review", _gaps_check(_THERMO_GAPS))
    op.drop_index("uq_kinetics_source_calculation_path_ordinal", table_name="kinetics_source_calculation")
    op.drop_constraint(
        op.f("ck_kinetics_source_calculation_path_point_values_positive"), "kinetics_source_calculation", type_="check"
    )
    op.drop_constraint(
        op.f("ck_kinetics_source_calculation_path_fields_with_point_role"),
        "kinetics_source_calculation",
        type_="check",
    )
    op.drop_column("kinetics_source_calculation", "path_coordinate_angstrom")
    op.drop_column("kinetics_source_calculation", "path_ordinal")
    op.drop_table("kinetics_artifact")
    op.drop_table("kinetics_barrierless_treatment")
    op.execute("DROP TYPE pst_prefactor_source")
    op.execute("DROP TYPE pst_tst_level")
    op.execute("DROP TYPE capture_model")
    op.execute("DROP TYPE kinetics_artifact_kind")

    op.execute("ALTER TYPE kinetics_calc_role RENAME TO kinetics_calc_role_old")
    roles = ", ".join(f"'{role}'" for role in _OLD_ROLES)
    op.execute(f"CREATE TYPE kinetics_calc_role AS ENUM ({roles})")
    op.execute(
        "ALTER TABLE kinetics_source_calculation ALTER COLUMN role TYPE kinetics_calc_role "
        "USING role::text::kinetics_calc_role"
    )
    op.execute("DROP TYPE kinetics_calc_role_old")

    op.drop_constraint(op.f(_ILT_CHECK), "network_solve_channel_treatment", type_="check")
    op.execute("ALTER TYPE rate_treatment RENAME TO network_channel_rate_treatment_new")
    treatments_sql = ", ".join(f"'{value}'" for value in _OLD_TREATMENTS)
    op.execute(f"CREATE TYPE network_channel_rate_treatment AS ENUM ({treatments_sql})")
    op.execute(
        "ALTER TABLE network_solve_channel_treatment ALTER COLUMN treatment TYPE network_channel_rate_treatment "
        "USING treatment::text::network_channel_rate_treatment"
    )
    op.execute("DROP TYPE network_channel_rate_treatment_new")
    op.create_check_constraint(op.f(_ILT_CHECK), "network_solve_channel_treatment", _ILT_EXPRESSION)

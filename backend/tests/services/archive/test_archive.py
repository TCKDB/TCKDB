from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime

import pytest
from sqlalchemy import cast, func, or_, select, text, tuple_
from sqlalchemy.sql.sqltypes import Text

from app.db.base import Base
from app.db.models.api_key import ApiKey
from app.db.models.app_user import AppUser
from app.db.models.calculation import Calculation, CalculationArtifact
from app.db.models.common import (
    AppUserRole,
    CalculationType,
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.execution_environment import ExecutionEnvironmentManifest
from app.db.models.geometry import Geometry, GeometryAtom
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.scientific_record_supersession import ScientificRecordSupersession
from app.db.models.species import Species, SpeciesEntry
from app.db.models.thermo import Thermo
from app.schemas.fragments.execution_environment import ExecutionEnvironmentManifestPayload
from app.services.archive import (
    ArchiveIntegrityError,
    ArchiveNotEmptyError,
    restore_archive,
    write_archive,
)
from app.services.archive import core as archive_core
from app.services.archive.registry import (
    EXCLUDED_TABLES,
    INCLUDED_TABLES,
    MIGRATION_WRITTEN_TABLES,
    PRESEEDED_TABLES,
    included_tables_in_fk_order,
    validate_registry,
)
from app.services.calculation_resolution import resolve_execution_environment_manifest
from tests.services.scientific_read._backing import BACKING_LOGS, review_basis
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_geometry_atoms,
    attach_output_geometry,
    attach_sp_result,
    make_calculation,
    make_geometry,
    make_lot,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
)
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.test_artifact_integrity import _SessionProxy

make_thermo_scalar = bare_factory(make_thermo_scalar)


def _empty_archive_tables(session) -> None:
    # This helper simulates a fresh migrated target. Replica mode is scoped to
    # the test transaction so append-only/accepted-science triggers do not
    # prevent clearing the source fixture; canonical migration seeds remain and
    # rows a test added beside them in a preseeded table (a literature row) go.
    session.execute(text("SET LOCAL session_replication_role = replica"))
    for table in reversed(Base.metadata.sorted_tables):
        if table.name not in PRESEEDED_TABLES:
            session.execute(table.delete())
            continue
        identity_names, expected = PRESEEDED_TABLES[table.name]
        identity = [table.c[name] for name in identity_names]
        session.execute(
            table.delete().where(or_(~tuple_(*identity).in_(list(expected)), *(c.is_(None) for c in identity)))
        )
    session.execute(text("SET LOCAL session_replication_role = origin"))
    session.expunge_all()


def _execution_environment_payload() -> dict:
    return {
        "schema_name": "tckdb.execution-environment", "schema_version": 1, "software_release": {"name": "Gaussian", "version": "16"},
        "runtime": {"runtime_kind": "container", "image": "registry.example/arc@sha256:" + "a" * 64},
        "executable": {"locator": "file:///opt/arc/bin/arc", "digest": "sha256:" + "b" * 64},
        "closure": [
            {"role": "runtime", "locator": "registry.example/arc@sha256:" + "a" * 64, "digest": "sha256:" + "a" * 64},
            {"role": "executable", "locator": "file:///opt/arc/bin/arc", "digest": "sha256:" + "b" * 64},
        ],
    }


def test_registry_classifies_every_orm_table_and_codec() -> None:
    validate_registry(Base.metadata)
    assert set(Base.metadata.tables) == set(INCLUDED_TABLES) | set(EXCLUDED_TABLES)
    assert not (set(INCLUDED_TABLES) & set(EXCLUDED_TABLES))
    tables = included_tables_in_fk_order(Base.metadata)
    archive_core._validate_column_codecs(tables)
    names = [table.name for table in tables]
    assert names[-3:] == [
        "record_review",
        "record_review_event",
        "scientific_record_supersession",
    ]
    assert "execution_environment_manifest" in names
    assert names.index("execution_environment_manifest") < names.index("calculation")


def test_account_request_state_is_excluded_and_the_group_list_is_archived() -> None:
    assert {"contributor_group", "contributor_group_membership"} <= set(INCLUDED_TABLES)
    assert {"account_request", "account_invite"} <= set(EXCLUDED_TABLES)
    assert not {"account_request", "account_invite"} & set(MIGRATION_WRITTEN_TABLES)


def test_archive_round_trip_preserves_groups_merge_forwarding_and_memberships(db_session) -> None:
    from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership
    from app.services import contributor_groups

    admin = AppUser(username="archive-group-admin", role=AppUserRole.admin)
    member = AppUser(username="archive-group-member", role=AppUserRole.user)
    db_session.add_all([admin, member])
    db_session.flush()
    older = contributor_groups.create_group(db_session, name="Older", description="first", actor=admin)
    newer = contributor_groups.create_group(db_session, name="Newer", description=None, actor=admin)
    contributor_groups.add_membership(db_session, member, older, actor=admin)
    contributor_groups.merge_group(db_session, older, newer, actor=admin)
    assert older.id < newer.id
    older_ref, newer_ref = older.public_ref, newer.public_ref

    archive = io.BytesIO()
    write_archive(db_session, archive)
    _empty_archive_tables(db_session)
    assert db_session.scalar(select(ContributorGroup)) is None

    report = restore_archive(db_session, io.BytesIO(archive.getvalue()))

    assert report.table_row_counts["contributor_group"] == 2
    groups_by_ref = {g.public_ref: g for g in db_session.scalars(select(ContributorGroup))}
    assert groups_by_ref[older_ref].merged_into_group_id == groups_by_ref[newer_ref].id
    assert groups_by_ref[older_ref].status.value == "merged"
    memberships = db_session.scalars(select(ContributorGroupMembership)).all()
    live = [m for m in memberships if m.ended_at is None]
    ended = [m for m in memberships if m.ended_at is not None]
    assert [m.group_id for m in live] == [groups_by_ref[newer_ref].id]
    assert [m.end_reason.value for m in ended] == ["group_merged"]


def test_archive_round_trip_keeps_the_seeded_ordering_and_restores_user_versions_and_the_default(db_session) -> None:
    from tckdb_schemas.selection_ordering import RULE_VOCABULARY_VERSION, rules_digest

    from app.db.models.common import SelectionOrderingAuthorKind
    from app.db.models.selection_ordering import SelectionOrdering, SelectionOrderingDefault

    rules = [{"kind": "deposited_at", "direction": "newest_first"}]
    newest = SelectionOrdering(
        name="archive_newest",
        version=1,
        author_kind=SelectionOrderingAuthorKind.instance,
        rule_vocabulary_version=RULE_VOCABULARY_VERSION,
        rules=rules,
        rules_digest=rules_digest(rules),
    )
    db_session.add(newest)
    db_session.flush()
    newest_ref = newest.public_ref
    seed = db_session.scalars(select(SelectionOrdering).where(SelectionOrdering.name == "tckdb_default")).one()
    seed_id, seed_ref = seed.id, seed.public_ref
    db_session.execute(
        SelectionOrderingDefault.__table__.update().values(ordering_id=newest.id)
    )
    archive = io.BytesIO()
    write_archive(db_session, archive)
    user_before = (newest.rules, newest.rules_digest, newest.created_at)
    _empty_archive_tables(db_session)
    # The target's seed keeps its own created_at: the archived copy is skipped, not copied over it.
    target_seed_created_at = datetime(2020, 1, 2, 3, 4, 5)
    db_session.execute(text("SET LOCAL session_replication_role = replica"))
    db_session.execute(
        text("UPDATE selection_ordering SET created_at = :at WHERE id = :id"), {"at": target_seed_created_at, "id": seed_id}
    )
    db_session.execute(text("SET LOCAL session_replication_role = origin"))
    db_session.expire_all()
    assert db_session.scalar(select(SelectionOrdering).where(SelectionOrdering.name == "archive_newest")) is None

    restore_archive(db_session, io.BytesIO(archive.getvalue()))

    restored = {row.name: row for row in db_session.scalars(select(SelectionOrdering))}
    assert set(restored) == {"tckdb_default", "archive_newest"}
    assert (restored["tckdb_default"].id, restored["tckdb_default"].public_ref) == (seed_id, seed_ref)
    assert restored["archive_newest"].public_ref == newest_ref
    assert restored["tckdb_default"].created_at == target_seed_created_at
    assert (
        restored["archive_newest"].rules,
        restored["archive_newest"].rules_digest,
        restored["archive_newest"].created_at,
    ) == user_before
    default = db_session.scalars(select(SelectionOrderingDefault)).one()
    assert default.ordering_id == restored["archive_newest"].id


def _archive_with_altered_seed(db_session, *, rules=None, new_id=None) -> bytes:
    """An archive written while the seeded ordering is altered; the target's seed is then put back."""
    from app.db.models.selection_ordering import SelectionOrdering

    seed = db_session.scalars(select(SelectionOrdering).where(SelectionOrdering.name == "tckdb_default")).one()
    seed_id, seed_rules = seed.id, seed.rules
    db_session.execute(text("SET LOCAL session_replication_role = replica"))
    if rules is not None:
        db_session.execute(
            text("UPDATE selection_ordering SET rules = CAST(:rules AS jsonb) WHERE id = :id"),
            {"rules": json.dumps(rules), "id": seed_id},
        )
    if new_id is not None:
        db_session.execute(text("UPDATE selection_ordering SET id = :new WHERE id = :id"), {"new": new_id, "id": seed_id})
        db_session.execute(text("UPDATE selection_ordering_default SET ordering_id = :new"), {"new": new_id})
    db_session.execute(text("SET LOCAL session_replication_role = origin"))
    db_session.expire_all()
    archive = io.BytesIO()
    write_archive(db_session, archive)
    db_session.execute(text("SET LOCAL session_replication_role = replica"))
    if rules is not None:
        db_session.execute(
            text("UPDATE selection_ordering SET rules = CAST(:rules AS jsonb) WHERE id = :id"),
            {"rules": json.dumps(seed_rules), "id": seed_id},
        )
    if new_id is not None:
        db_session.execute(text("UPDATE selection_ordering SET id = :id WHERE id = :new"), {"new": new_id, "id": seed_id})
        db_session.execute(text("UPDATE selection_ordering_default SET ordering_id = :id"), {"id": seed_id})
    db_session.execute(text("SET LOCAL session_replication_role = origin"))
    db_session.expire_all()
    return archive.getvalue()


def test_restore_refuses_an_archived_seed_whose_rules_differ(db_session) -> None:
    _empty_archive_tables(db_session)
    payload = _archive_with_altered_seed(db_session, rules=[{"kind": "review_rank"}])

    with pytest.raises(archive_core.ArchiveIntegrityError, match="tckdb_default"):
        restore_archive(db_session, io.BytesIO(payload))


def test_restore_refuses_an_archived_seed_with_a_different_id(db_session) -> None:
    _empty_archive_tables(db_session)
    payload = _archive_with_altered_seed(db_session, new_id=987654)

    with pytest.raises(archive_core.ArchiveCompatibilityError, match=r"tckdb_default.*different id"):
        restore_archive(db_session, io.BytesIO(payload))


def test_archive_registry_fails_closed_without_execution_environment_manifest() -> None:
    """A newly classified immutable registry cannot silently fall out of archives."""
    from app.services.archive import registry

    original = registry.INCLUDED_TABLES
    registry.INCLUDED_TABLES = frozenset(name for name in original if name != "execution_environment_manifest")
    try:
        with pytest.raises(registry.ArchiveRegistryError):
            registry.validate_registry(Base.metadata)
    finally:
        registry.INCLUDED_TABLES = original


def test_archive_declares_degeneracy_convention_column() -> None:
    kinetics = Base.metadata.tables["kinetics"]
    assert "degeneracy_convention" in archive_core.included_column_names(kinetics)


def test_archive_round_trip_preserves_execution_environment_manifest_and_calculation_fk(db_session) -> None:
    species = make_species(db_session, inchi_key=next_inchi_key("ARCHENV"))
    entry = make_species_entry(db_session, species)
    calculation = make_calculation(db_session, species_entry_id=entry.id)
    manifest = resolve_execution_environment_manifest(
        db_session, ExecutionEnvironmentManifestPayload.model_validate(_execution_environment_payload())
    )
    calculation.software_release_id = manifest.software_release_id
    calculation.workflow_tool_release_id = manifest.workflow_tool_release_id
    calculation.execution_environment_manifest_id = manifest.id
    db_session.flush()
    archive = io.BytesIO()
    write_archive(db_session, archive)
    _empty_archive_tables(db_session)
    restore_archive(db_session, io.BytesIO(archive.getvalue()))
    restored = db_session.get(Calculation, calculation.id)
    restored_manifest = db_session.get(ExecutionEnvironmentManifest, manifest.id)
    assert restored.execution_environment_manifest_id == restored_manifest.id
    assert restored_manifest.content_digest == manifest.content_digest
    assert restored_manifest.canonical_json == manifest.canonical_json
    assert restored_manifest.software_release_id == manifest.software_release_id
    assert restored_manifest.workflow_tool_release_id == manifest.workflow_tool_release_id


def test_restore_accepts_exact_fresh_migration_seeds(db_session) -> None:
    _empty_archive_tables(db_session)
    archive_file = io.BytesIO()
    manifest = write_archive(db_session, archive_file)

    report = restore_archive(db_session, io.BytesIO(archive_file.getvalue()))

    assert report.rows_restored == manifest["rows"]["count"]
    locked_relations = set(
        db_session.scalars(
            text(
                """
                SELECT relation.relname
                FROM pg_locks AS lock
                JOIN pg_class AS relation ON relation.oid = lock.relation
                WHERE lock.pid = pg_backend_pid()
                  AND lock.mode = 'ShareLock'
                  AND lock.granted
                """
            )
        ).all()
    )
    assert set(Base.metadata.tables) | {"alembic_version"} <= locked_relations
    for table_name, (identity_names, expected) in PRESEEDED_TABLES.items():
        table = Base.metadata.tables[table_name]
        actual = frozenset(
            tuple(row) for row in db_session.execute(select(*(table.c[name] for name in identity_names)))
        )
        assert actual == expected


def test_write_archive_holds_share_locks_for_the_complete_snapshot(db_session) -> None:
    write_archive(db_session, io.BytesIO())

    locked_relations = set(
        db_session.scalars(
            text(
                """
                SELECT relation.relname
                FROM pg_locks AS lock
                JOIN pg_class AS relation ON relation.oid = lock.relation
                WHERE lock.pid = pg_backend_pid()
                  AND lock.mode = 'ShareLock'
                  AND lock.granted
                """
            )
        ).all()
    )
    assert set(INCLUDED_TABLES) | {"alembic_version"} <= locked_relations


def test_archive_round_trip_preserves_rows_and_artifact_bytes(db_session, monkeypatch) -> None:
    actor = AppUser(
        id=9_000_001,
        username="archive_round_trip_actor",
        email="archive@example.test",
        password_hash="must-not-leave-source-instance",
        role=AppUserRole.curator,
    )
    db_session.add(actor)
    db_session.flush()
    db_session.add(
        ApiKey(
            user_id=actor.id,
            key_hash=hashlib.sha256(b"archive-secret").hexdigest(),
            label="excluded credential",
        )
    )

    species = make_species(
        db_session,
        smiles="[OH2]",
        inchi_key=next_inchi_key("ARCHIVE"),
    )
    entry = make_species_entry(db_session, species)
    entry.created_by = actor.id
    geometry = make_geometry(
        db_session,
        natoms=3,
        xyz_text="3\nwater\nO 0 0 0\nH 0 0 1\nH 0 1 0\n",
    )
    attach_geometry_atoms(
        db_session,
        geometry=geometry,
        symbols=["O", "H", "H"],
        coords=[[0.0, 0.0, 0.0], [0.0, 0.0, 0.9572], [0.0, 0.9266, -0.2396]],
    )
    lot = make_lot(db_session, method="archive_method", basis="archive_basis")
    calculation = make_calculation(
        db_session,
        type=CalculationType.sp,
        species_entry_id=entry.id,
        lot_id=lot.id,
    )
    calculation.created_by = actor.id
    calculation.parameters_json = {
        "grid": "ultrafine",
        "thresholds": [1, 1.25, 2.5],
    }
    attach_sp_result(
        db_session,
        calculation=calculation,
        electronic_energy_hartree=-76.12345678901234,
    )
    attach_output_geometry(db_session, calculation=calculation, geometry=geometry)
    thermo = make_thermo_scalar(
        db_session,
        species_entry=entry,
        h298_kj_mol=-241.826123456789,
        s298_j_mol_k=188.835,
        tmin_k=200.0,
        tmax_k=6000.0,
    )
    thermo.created_by = actor.id
    thermo.h298_uncertainty_kj_mol = 0.012345678901234
    thermo.note = "archive representative thermo"

    replacement_thermo = make_thermo_scalar(
        db_session,
        species_entry=entry,
        h298_kj_mol=-241.7,
        s298_j_mol_k=188.9,
        tmin_k=200.0,
        tmax_k=6000.0,
    )
    replacement_thermo.created_by = actor.id
    replacement_thermo.note = "approved replacement thermo"
    db_session.flush()

    old_first_approved_at = datetime(2025, 1, 2, 3, 4, 5, 123456)
    new_first_approved_at = datetime(2025, 2, 3, 4, 5, 6, 654321)
    old_review = RecordReview(
        record_type=SubmissionRecordType.thermo,
        record_id=thermo.id,
        status=RecordReviewStatus.deprecated,
        reviewed_by=actor.id,
        reviewed_at=datetime(2025, 3, 4, 5, 6, 7),
        first_approved_at=old_first_approved_at,
        created_by=actor.id,
        **review_basis(db_session, SubmissionRecordType.thermo, thermo.id),
    )
    new_review = RecordReview(
        record_type=SubmissionRecordType.thermo,
        record_id=replacement_thermo.id,
        status=RecordReviewStatus.approved,
        reviewed_by=actor.id,
        reviewed_at=new_first_approved_at,
        first_approved_at=new_first_approved_at,
        created_by=actor.id,
        **review_basis(db_session, SubmissionRecordType.thermo, replacement_thermo.id),
    )
    db_session.add_all([old_review, new_review])
    db_session.flush()
    review_events = [
        RecordReviewEvent(
            record_review_id=old_review.id,
            event_kind=RecordReviewEventKind.status_change,
            from_status=RecordReviewStatus.approved,
            to_status=RecordReviewStatus.deprecated,
            actor_user_id=actor.id,
            reason="superseded by corrected thermo",
        ),
        RecordReviewEvent(
            record_review_id=new_review.id,
            event_kind=RecordReviewEventKind.status_change,
            from_status=RecordReviewStatus.under_review,
            to_status=RecordReviewStatus.approved,
            actor_user_id=actor.id,
            reason="replacement approved",
        ),
    ]
    db_session.add_all(review_events)
    supersession = ScientificRecordSupersession(
        record_type=SubmissionRecordType.thermo,
        superseded_record_id=thermo.id,
        superseding_record_id=replacement_thermo.id,
        reason="Corrected thermochemistry",
        created_by=actor.id,
    )
    db_session.add(supersession)

    artifact_content = b"Gaussian output\nbyte-exact archive fixture\n"
    artifact_sha = hashlib.sha256(artifact_content).hexdigest()
    artifact = attach_artifact(
        db_session,
        calculation=calculation,
        filename="job.log",
        uri=f"s3://source/{artifact_sha}",
        sha256=artifact_sha,
        bytes_=len(artifact_content),
    )
    artifact.created_by = actor.id
    db_session.flush()

    original = {
        "actor_id": actor.id,
        "species_id": species.id,
        "species_ref": species.public_ref,
        "entry_id": entry.id,
        "entry_ref": entry.public_ref,
        "entry_mol": db_session.scalar(select(cast(SpeciesEntry.mol, Text)).where(SpeciesEntry.id == entry.id)),
        "geometry_id": geometry.id,
        "calculation_id": calculation.id,
        "calculation_ref": calculation.public_ref,
        "thermo_id": thermo.id,
        "replacement_thermo_id": replacement_thermo.id,
        "thermo_h298_hex": thermo.h298_kj_mol.hex(),
        "thermo_uncertainty_hex": thermo.h298_uncertainty_kj_mol.hex(),
        "artifact_id": artifact.id,
        "old_review_id": old_review.id,
        "new_review_id": new_review.id,
        "supersession_id": supersession.id,
    }

    monkeypatch.setattr(
        archive_core,
        "load_artifact_bytes",
        lambda sha256, *, expected_bytes=None, **_k: BACKING_LOGS.get(sha256, artifact_content),
    )
    first = io.BytesIO()
    second = io.BytesIO()
    manifest = write_archive(db_session, first)
    write_archive(db_session, second)
    archive_bytes = first.getvalue()
    assert archive_bytes == second.getvalue()
    assert manifest["format"] == {"name": "tckdb.archive", "version": 1}
    assert manifest["rows"]["count"] > 0
    # The deposited artifact, and the output logs the two reviewed thermo records are backed by.
    backing = db_session.scalars(
        text("SELECT sha256 FROM calculation_artifact WHERE sha256 <> :sha"), {"sha": artifact_sha}
    ).all()
    assert len(backing) == 4
    assert manifest["blobs"] == sorted(
        [{"path": f"blobs/{artifact_sha}", "sha256": artifact_sha, "bytes": len(artifact_content)}]
        + [{"path": f"blobs/{sha}", "sha256": sha, "bytes": len(BACKING_LOGS[sha])} for sha in backing],
        key=lambda blob: blob["path"],
    )

    restored_objects: dict[str, bytes] = {}

    def _store(content: bytes, sha256: str) -> str:
        restored_objects[sha256] = content
        return f"s3://restored/{sha256[:2]}/{sha256}"

    monkeypatch.setattr(archive_core, "store_artifact", _store)
    _empty_archive_tables(db_session)
    report = restore_archive(db_session, io.BytesIO(archive_bytes))

    assert report.rows_restored == manifest["rows"]["count"]
    assert report.blobs_restored == 5
    assert restored_objects == {artifact_sha: artifact_content, **{sha: BACKING_LOGS[sha] for sha in backing}}
    assert db_session.scalar(select(func.count()).select_from(ApiKey)) == 0

    restored_actor = db_session.get(AppUser, original["actor_id"])
    assert restored_actor is not None
    assert restored_actor.username == "archive_round_trip_actor"
    assert restored_actor.password_hash is None

    restored_species = db_session.get(Species, original["species_id"])
    assert restored_species is not None
    assert restored_species.public_ref == original["species_ref"]
    restored_entry = db_session.get(SpeciesEntry, original["entry_id"])
    assert restored_entry is not None
    assert restored_entry.public_ref == original["entry_ref"]
    assert (
        db_session.scalar(select(cast(SpeciesEntry.mol, Text)).where(SpeciesEntry.id == original["entry_id"]))
        == original["entry_mol"]
    )

    restored_geometry = db_session.get(Geometry, original["geometry_id"])
    assert restored_geometry is not None
    atoms = db_session.scalars(
        select(GeometryAtom).where(GeometryAtom.geometry_id == restored_geometry.id).order_by(GeometryAtom.atom_index)
    ).all()
    assert [(atom.element.strip(), atom.x.hex(), atom.y.hex(), atom.z.hex()) for atom in atoms] == [
        ("O", (0.0).hex(), (0.0).hex(), (0.0).hex()),
        ("H", (0.0).hex(), (0.0).hex(), (0.9572).hex()),
        ("H", (0.0).hex(), (0.9266).hex(), (-0.2396).hex()),
    ]

    restored_calculation = db_session.get(Calculation, original["calculation_id"])
    assert restored_calculation is not None
    assert restored_calculation.public_ref == original["calculation_ref"]
    assert restored_calculation.parameters_json == calculation.parameters_json
    restored_thermo = db_session.get(Thermo, original["thermo_id"])
    assert restored_thermo is not None
    assert restored_thermo.h298_kj_mol.hex() == original["thermo_h298_hex"]
    assert restored_thermo.h298_uncertainty_kj_mol.hex() == original["thermo_uncertainty_hex"]
    restored_old_review = db_session.get(RecordReview, original["old_review_id"])
    restored_new_review = db_session.get(RecordReview, original["new_review_id"])
    assert restored_old_review is not None
    assert restored_old_review.status is RecordReviewStatus.deprecated
    assert restored_old_review.first_approved_at == old_first_approved_at
    assert restored_new_review is not None
    assert restored_new_review.status is RecordReviewStatus.approved
    assert restored_new_review.first_approved_at == new_first_approved_at
    restored_supersession = db_session.get(
        ScientificRecordSupersession,
        original["supersession_id"],
    )
    assert restored_supersession is not None
    assert restored_supersession.superseded_record_id == original["thermo_id"]
    assert restored_supersession.superseding_record_id == original["replacement_thermo_id"]
    restored_fixture_event_count = db_session.scalar(
        select(func.count())
        .select_from(RecordReviewEvent)
        .where(
            RecordReviewEvent.record_review_id.in_(
                [original["old_review_id"], original["new_review_id"]]
            )
        )
    )
    assert restored_fixture_event_count == 2
    restored_artifact = db_session.get(CalculationArtifact, original["artifact_id"])
    assert restored_artifact is not None
    assert restored_artifact.uri == f"s3://restored/{artifact_sha[:2]}/{artifact_sha}"

    new_species = make_species(
        db_session,
        smiles="[NH3]",
        inchi_key=next_inchi_key("POSTARCHIVE"),
    )
    assert new_species.id > original["species_id"]


def test_restore_rejects_tampered_rows_before_writing(db_session, monkeypatch) -> None:
    archive_file = io.BytesIO()
    write_archive(db_session, archive_file)
    tampered = bytearray(archive_file.getvalue())
    marker = b'"record_type":"row"'
    offset = tampered.find(marker)
    assert offset >= 0
    tampered[offset + len(marker) - 4 : offset + len(marker) - 1] = b"rox"

    stored: list[str] = []
    monkeypatch.setattr(
        archive_core,
        "store_artifact",
        lambda _content, sha256: stored.append(sha256),
    )
    with pytest.raises(ArchiveIntegrityError, match="checksum mismatch"):
        restore_archive(db_session, io.BytesIO(tampered))
    assert stored == []


def test_restore_requires_an_empty_target(db_session) -> None:
    archive_file = io.BytesIO()
    write_archive(db_session, archive_file)
    make_species(
        db_session,
        smiles="[He]",
        inchi_key=next_inchi_key("NONEMPTY"),
    )

    with pytest.raises(ArchiveNotEmptyError, match="Target contains rows"):
        restore_archive(db_session, io.BytesIO(archive_file.getvalue()))


def test_restore_rejects_migration_seed_identity_drift(db_session) -> None:
    _empty_archive_tables(db_session)
    archive_file = io.BytesIO()
    write_archive(db_session, archive_file)
    reaction_family = Base.metadata.tables["reaction_family"]
    db_session.execute(reaction_family.insert().values(name="noncanonical_archive_test_family"))

    with pytest.raises(ArchiveNotEmptyError, match="migration seeds differ"):
        restore_archive(db_session, io.BytesIO(archive_file.getvalue()))


def test_restore_rejects_excluded_operational_rows(db_session) -> None:
    _empty_archive_tables(db_session)
    archive_file = io.BytesIO()
    write_archive(db_session, archive_file)
    upload_job = Base.metadata.tables["upload_job"]
    db_session.execute(upload_job.insert().values(kind="thermo", payload={}))

    with pytest.raises(ArchiveNotEmptyError, match="'upload_job'"):
        restore_archive(db_session, io.BytesIO(archive_file.getvalue()))


def test_archive_round_trip_preserves_stage2_pdep_and_kinetics_evidence(
    db_session, monkeypatch
) -> None:
    """The scientific result tables must survive a backup/restore cycle.

    Barriers, solve-state energies, channel path identity, interpretation
    assignments, tunneling evidence and TS validation evidence are the most
    scientifically load-bearing rows. If the registry does not
    classify them they are silently absent from every archive, which would
    invalidate the project's restore-tested-backup claim.
    """
    from app.db.models.common import (
        EnergyCorrectionConvention,
        EnergyZeroConvention,
        KineticsDegeneracyInterpretation,
        KineticsEnsemblePolicy,
        KineticsStandardStateConvention,
        NetworkChannelKind,
        NetworkStateKind,
    )
    from app.db.models.kinetics import (
        KineticsInterpretationAssignment,
        KineticsTunnelingApplication,
    )
    from app.db.models.network_pdep import (
        NetworkChannelMicroReaction,
        NetworkSolveChannelBarrier,
        NetworkSolveStateEnergy,
    )
    from app.db.models.transition_state import TransitionStateValidationEvidence
    from tests.services.scientific_read._factories import bare as _bare
    from tests.services.scientific_read._factories import (
        make_chem_reaction,
        make_kinetics,
        make_network,
        make_network_channel,
        make_network_solve,
        make_network_state,
        make_reaction_entry,
        make_statmech,
        make_transition_state,
        make_transition_state_entry,
    )
    make_kinetics = _bare(make_kinetics)
    make_network_solve = _bare(make_network_solve)
    make_statmech = _bare(make_statmech)

    reactant = make_species(db_session, smiles="[CH3]", inchi_key=next_inchi_key("ARCS2A"))
    product = make_species(db_session, smiles="CO", inchi_key=next_inchi_key("ARCS2B"))
    reactant_entry = make_species_entry(db_session, reactant)
    product_entry = make_species_entry(db_session, product)
    chem = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    reaction_entry = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[reactant_entry],
        product_entries=[product_entry],
    )
    ts_entry = make_transition_state_entry(
        db_session,
        transition_state=make_transition_state(db_session, reaction_entry=reaction_entry),
    )
    irc_calc = make_calculation(
        db_session, type=CalculationType.irc, transition_state_entry_id=ts_entry.id
    )
    # The saddle-point geometry the IRC evidence's participant mappings index
    # into. Named on the evidence row itself, because an atom index counted
    # into an unnamed geometry survives the round trip meaning nothing.
    ts_geometry = make_geometry(db_session, natoms=2)
    statmech = make_statmech(db_session, species_entry=reactant_entry)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)

    network = make_network(db_session, name="archive stage2 network")
    state_a = make_network_state(
        db_session, network=network, kind=NetworkStateKind.well, composition_hash="a" * 64
    )
    state_b = make_network_state(
        db_session,
        network=network,
        kind=NetworkStateKind.bimolecular,
        composition_hash="b" * 64,
    )
    channel = make_network_channel(
        db_session,
        network=network,
        source_state=state_a,
        sink_state=state_b,
        kind=NetworkChannelKind.dissociation,
    )
    channel.channel_key = "archive_path_1"
    solve = make_network_solve(db_session, network=network)
    db_session.flush()

    db_session.add_all(
        [
            NetworkChannelMicroReaction(
                channel_id=channel.id,
                reaction_entry_id=reaction_entry.id,
                transition_state_entry_id=ts_entry.id,
            ),
            # A barrierless path: the NULL transition state must survive too.
            NetworkChannelMicroReaction(
                channel_id=channel.id,
                reaction_entry_id=reaction_entry.id,
                transition_state_entry_id=None,
            ),
            NetworkSolveStateEnergy(
                solve_id=solve.id,
                state_id=state_a.id,
                energy_kj_mol=-123.456789012345,
                energy_zero_convention=EnergyZeroConvention.entrance_channel,
                correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
            ),
            NetworkSolveChannelBarrier(
                solve_id=solve.id,
                channel_id=channel.id,
                reaction_entry_id=reaction_entry.id,
                transition_state_entry_id=ts_entry.id,
                # Submerged: signed barriers must survive byte-exact.
                forward_barrier_kj_mol=-8.125,
                reverse_barrier_kj_mol=137.03125,
                energy_zero_convention=EnergyZeroConvention.entrance_channel,
                correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
            ),
            KineticsInterpretationAssignment(
                kinetics_id=kinetics.id,
                subject_key="reactant:1",
                role="reactant",
                statmech_id=statmech.id,
                ensemble_policy=KineticsEnsemblePolicy.single_structure,
                standard_state_convention=KineticsStandardStateConvention.ideal_gas_1_bar,
                degeneracy_interpretation=(
                    KineticsDegeneracyInterpretation.reaction_path_degeneracy
                ),
            ),
            KineticsTunnelingApplication(
                kinetics_id=kinetics.id,
                model="eckart",
                transition_state_entry_id=ts_entry.id,
                imaginary_frequency_cm1=-1234.5,
                forward_barrier_kj_mol=42.5,
                reverse_barrier_kj_mol=91.25,
                energy_zero_convention=EnergyZeroConvention.separated_reactants,
                energy_correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
            ),
            TransitionStateValidationEvidence(
                transition_state_entry_id=ts_entry.id,
                kind="irc",
                passed=True,
                rationale="IRC connects the declared endpoints",
                reconstruction_calculation_id=irc_calc.id,
                reactant_participant_mapping={"reactant:1": [1, 2]},
                product_participant_mapping={"product:1": [1, 2]},
                transition_state_geometry_id=ts_geometry.id,
            ),
        ]
    )
    db_session.flush()

    original = {
        "kinetics_id": kinetics.id,
        "solve_id": solve.id,
        "channel_id": channel.id,
        "ts_entry_id": ts_entry.id,
        "ts_geometry_id": ts_geometry.id,
        "reaction_entry_id": reaction_entry.id,
        "state_a_id": state_a.id,
        "forward_hex": (-8.125).hex(),
        "energy_hex": (-123.456789012345).hex(),
    }

    monkeypatch.setattr(
        archive_core, "load_artifact_bytes", lambda sha256, *, expected_bytes=None, **_k: b""
    )
    buffer = io.BytesIO()
    write_archive(db_session, buffer)
    archive_bytes = buffer.getvalue()

    monkeypatch.setattr(archive_core, "store_artifact", lambda content, sha256: "s3://x")
    _empty_archive_tables(db_session)
    restore_archive(db_session, io.BytesIO(archive_bytes))

    paths = db_session.scalars(
        select(NetworkChannelMicroReaction).where(
            NetworkChannelMicroReaction.channel_id == original["channel_id"]
        )
    ).all()
    assert len(paths) == 2
    assert {path.transition_state_entry_id for path in paths} == {
        original["ts_entry_id"],
        None,
    }

    barrier = db_session.scalars(
        select(NetworkSolveChannelBarrier).where(
            NetworkSolveChannelBarrier.solve_id == original["solve_id"]
        )
    ).one()
    assert barrier.forward_barrier_kj_mol.hex() == original["forward_hex"]
    assert barrier.energy_zero_convention is EnergyZeroConvention.entrance_channel
    assert barrier.correction_convention is EnergyCorrectionConvention.electronic_plus_zpe

    state_energy = db_session.scalars(
        select(NetworkSolveStateEnergy).where(
            NetworkSolveStateEnergy.solve_id == original["solve_id"]
        )
    ).one()
    assert state_energy.energy_kj_mol.hex() == original["energy_hex"]

    assignment = db_session.scalars(
        select(KineticsInterpretationAssignment).where(
            KineticsInterpretationAssignment.kinetics_id == original["kinetics_id"]
        )
    ).one()
    assert assignment.subject_key == "reactant:1"
    assert assignment.ensemble_policy is KineticsEnsemblePolicy.single_structure

    tunneling = db_session.scalars(
        select(KineticsTunnelingApplication).where(
            KineticsTunnelingApplication.kinetics_id == original["kinetics_id"]
        )
    ).one()
    assert tunneling.imaginary_frequency_cm1 == -1234.5
    assert tunneling.forward_barrier_kj_mol == 42.5

    evidence = db_session.scalars(
        select(TransitionStateValidationEvidence).where(
            TransitionStateValidationEvidence.transition_state_entry_id
            == original["ts_entry_id"]
        )
    ).one()
    assert evidence.kind == "irc"
    assert evidence.passed is True
    assert evidence.reactant_participant_mapping == {"reactant:1": [1, 2]}
    # The geometry those indices count into survives too. Restoring the
    # mappings without it would restore atom indices relative to nothing.
    assert evidence.transition_state_geometry_id == original["ts_geometry_id"]


def test_binary_codec_round_trips_frozen_release_artifact_bytes() -> None:
    """``release_artifact.content`` is the only LargeBinary column in the archive.

    A published release's citable bytes live in the database, so a restore that
    silently dropped or corrupted them would restore a database whose releases
    do not resolve. Base64 is tagged (``$bytes``) exactly like ``$float`` so
    a byte string can never be confused with a text column that happens to hold
    base64.
    """
    from sqlalchemy.sql.sqltypes import LargeBinary

    payload = b'{"record_ref":"thm_abc"}\n\xf0\x9f\x94\xac\x00\xff'
    encoded = archive_core._encode_value(payload, LargeBinary())
    assert set(encoded) == {"$bytes"}
    assert archive_core._decode_value(encoded, LargeBinary()) == payload

    with pytest.raises(Exception):
        archive_core._decode_value({"$bytes": "not base64!!"}, LargeBinary())
    with pytest.raises(Exception):
        archive_core._decode_value("bare string", LargeBinary())


def test_release_artifact_content_is_archived_not_silently_dropped() -> None:
    """Registry-level guard: the bytes column must be inside the archive scope."""
    from app.services.archive.registry import included_column_names

    table = Base.metadata.tables["release_artifact"]
    assert "content" in included_column_names(table)
    assert archive_core._supports_type(table.c.content.type)


def test_restore_records_a_corrupt_twin_in_the_destination_store(
    db_session, monkeypatch
) -> None:
    """The one moment TCKDB looks inside a store it is migrating *into*.

    ``store_artifact`` re-reads an object already sitting at the
    content-addressed key before attaching anything else to it, so an
    ``ArtifactIntegrityError`` during restore means the *destination*
    store holds a corrupt twin of a blob this archive carries. Aborting
    is right -- restoring on top of it would bless bytes we cannot vouch
    for -- but aborting alone threw the finding away, and this is the
    only occasion on which TCKDB inspects that store's contents at all.
    """
    from app.db.models.calculation import ArtifactIntegrityEvent
    from app.db.models.common import (
        ArtifactIntegrityDetectionContext,
        ArtifactIntegrityFinding,
    )
    from app.services.artifact_storage import ArtifactIntegrityError

    content = b"blob whose twin in the destination has rotted"
    sha = hashlib.sha256(content).hexdigest()
    species = make_species(db_session, smiles="[Ne]", inchi_key=next_inchi_key("TWIN"))
    entry = make_species_entry(db_session, species=species)
    calculation = make_calculation(
        db_session, type=CalculationType.sp, species_entry_id=entry.id
    )
    attach_artifact(
        db_session, calculation=calculation, sha256=sha, bytes_=len(content)
    )
    db_session.flush()

    monkeypatch.setattr(
        archive_core,
        "load_artifact_bytes",
        lambda sha256, *, expected_bytes=None, **_k: content,
    )
    archive_file = io.BytesIO()
    write_archive(db_session, archive_file)

    def _corrupt_twin(_content, sha256):
        raise ArtifactIntegrityError(
            f"Artifact digest verification failed for sha={sha256}",
            finding=ArtifactIntegrityFinding.digest_mismatch,
            sha256=sha256,
            observed_sha256="b" * 64,
            observed_bytes=7,
        )

    monkeypatch.setattr(archive_core, "store_artifact", _corrupt_twin)
    monkeypatch.setattr(
        "app.services.artifact_integrity.head_artifact_object", lambda *a, **k: None
    )
    monkeypatch.setattr("app.api.deps.SessionLocal", _SessionProxy(db_session))
    _empty_archive_tables(db_session)

    with pytest.raises(ArtifactIntegrityError):
        restore_archive(db_session, io.BytesIO(archive_file.getvalue()))

    event = db_session.scalars(
        select(ArtifactIntegrityEvent).where(ArtifactIntegrityEvent.sha256 == sha)
    ).one()
    assert event.detected_during is ArtifactIntegrityDetectionContext.archive
    assert event.finding is ArtifactIntegrityFinding.digest_mismatch

"""Per-account artifact usage: raw size and size as held in the object store, from the database alone.

The raw and stored sizes of every fixture differ, so a rule that reads the wrong column changes the expected number.
"""

from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select
from tckdb_schemas.fragments.kinetics_barrierless import KineticsArtifactIn

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, ArtifactKind, KineticsArtifactKind
from app.db.models.kinetics import KineticsArtifact
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_storage
from app.services.artifact_compression import CompactionOutcome, compact_digest
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_persistence import persist_artifact_batch, persist_kinetics_artifacts
from app.services.artifact_usage import artifact_usage_for_user
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.scientific_read._factories import make_kinetics, make_reaction_entry
from tests.services.test_artifact_integrity import _SessionProxy

BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
#: As stored: an upload masks a Gaussian log. Compresses to well under a third.
LOG = mask_for_storage((FIXTURES / "gaussian" / "freq_g09.log").read_bytes())[0]
#: A plain text file of another size, for the kinetics table.
FLUX = b"flux file line\n" * 40


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    return SimpleNamespace(store=store, session=db_session, factory=_SessionProxy(db_session))


def _account(world, username: str) -> int:
    user = AppUser(username=username, role=AppUserRole.user)
    world.session.add(user)
    world.session.flush()
    return user.id


@pytest.fixture
def ada(world) -> int:
    return _account(world, "usage-ada")


@pytest.fixture
def bob(world) -> int:
    return _account(world, "usage-bob")


def _upload(world, content: bytes, user_id: int | None):
    _, _, calculation = _make_species_owned_calc(world.session)
    (row,) = persist_artifact_batch(
        world.session,
        calculation_id=calculation.id,
        artifacts=[
            ArtifactIn(
                kind=ArtifactKind.output_log, filename="job.log", content_base64=base64.b64encode(content).decode()
            )
        ],
        created_by=user_id,
    )
    return row


def _kinetics_file(world, content: bytes, user_id: int | None) -> KineticsArtifact:
    entry = make_reaction_entry(world.session, reaction=_reaction(world), reactant_entries=[], product_entries=[])
    kinetics = make_kinetics(world.session, reaction_entry=entry, backed=False)
    (row,) = persist_kinetics_artifacts(
        world.session,
        kinetics_id=kinetics.id,
        artifacts=[
            KineticsArtifactIn(
                kind=KineticsArtifactKind.mess_input,
                filename="mess.inp",
                content_base64=base64.b64encode(content).decode(),
            )
        ],
        created_by=user_id,
    )
    return row


def _reaction(world):
    from app.db.models.reaction import ChemReaction

    reaction = ChemReaction()
    world.session.add(reaction)
    world.session.flush()
    return reaction


def _compact(world, row) -> int:
    """Compress the object behind ``row`` through the real compactor; return the compressed size."""
    outcome = compact_digest(row.sha256, session_factory=world.factory, client=world.store, bucket=BUCKET)
    assert outcome is CompactionOutcome.converted
    world.session.refresh(row)
    assert 0 < row.stored_bytes < row.bytes / 3
    return row.stored_bytes


def _usage(world, user_id: int) -> tuple[int, int]:
    usage = artifact_usage_for_user(world.session, user_id)
    assert (type(usage.raw_bytes), type(usage.stored_bytes)) == (int, int)
    return usage.raw_bytes, usage.stored_bytes


def test_an_account_with_no_artifacts_has_zero_of_both(world, ada) -> None:
    assert _usage(world, ada) == (0, 0)


def test_an_uncompressed_file_counts_at_full_size_in_both(world, ada) -> None:
    _upload(world, LOG, ada)

    assert _usage(world, ada) == (len(LOG), len(LOG))


def test_compaction_lowers_only_the_stored_size(world, ada) -> None:
    row = _upload(world, LOG, ada)
    compressed = _compact(world, row)

    assert _usage(world, ada) == (len(LOG), compressed)


def test_the_same_content_twice_counts_once_before_and_after_compaction(world, ada) -> None:
    row = _upload(world, LOG, ada)
    _upload(world, LOG, ada)
    assert _usage(world, ada) == (len(LOG), len(LOG))

    compressed = _compact(world, row)

    assert _usage(world, ada) == (len(LOG), compressed)


def test_a_reupload_after_compaction_holds_two_objects_until_the_next_one(world, ada) -> None:
    first = _upload(world, LOG, ada)
    compressed = _compact(world, first)
    second = _upload(world, LOG, ada)

    assert _usage(world, ada) == (len(LOG), compressed + len(LOG))

    _compact(world, second)

    assert _usage(world, ada) == (len(LOG), compressed)


def test_shared_content_is_charged_to_each_account_from_its_own_rows(world, ada, bob) -> None:
    first = _upload(world, LOG, ada)
    compressed = _compact(world, first)
    _upload(world, LOG, bob)

    assert _usage(world, ada) == (len(LOG), compressed)
    assert _usage(world, bob) == (len(LOG), len(LOG))


def test_a_kinetics_file_counts_at_full_size(world, ada) -> None:
    _kinetics_file(world, FLUX, ada)

    assert _usage(world, ada) == (len(FLUX), len(FLUX))


def test_a_kinetics_file_that_is_also_a_compressed_log_is_two_objects_and_one_content(world, ada) -> None:
    log = _upload(world, LOG, ada)
    compressed = _compact(world, log)
    _kinetics_file(world, LOG, ada)

    assert _usage(world, ada) == (len(LOG), compressed + len(LOG))


def test_one_object_referenced_from_both_tables_counts_once(world, ada) -> None:
    _upload(world, LOG, ada)
    _kinetics_file(world, LOG, ada)
    _kinetics_file(world, FLUX, ada)
    _kinetics_file(world, FLUX, ada)

    assert _usage(world, ada) == (len(LOG) + len(FLUX), len(LOG) + len(FLUX))


def test_different_contents_of_the_same_size_both_count(world, ada) -> None:
    _kinetics_file(world, b"a" * 100, ada)
    _kinetics_file(world, b"b" * 100, ada)

    assert _usage(world, ada) == (200, 200)


def test_rows_without_an_uploader_count_for_nobody(world, ada) -> None:
    _upload(world, LOG, None)
    _kinetics_file(world, FLUX, None)
    assert world.session.scalars(select(KineticsArtifact.created_by)).all() == [None]

    assert _usage(world, ada) == (0, 0)


def test_usage_is_one_statement_and_never_reads_the_store(world, ada, monkeypatch) -> None:
    _upload(world, LOG, ada)
    _kinetics_file(world, FLUX, ada)
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: pytest.fail("object store contacted"))
    statements: list[str] = []
    connection = world.session.connection()

    def record(conn, cursor, statement, *args) -> None:
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        artifact_usage_for_user(world.session, ada)
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert len(statements) == 1

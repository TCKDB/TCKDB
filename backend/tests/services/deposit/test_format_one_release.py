"""A release frozen under the retired manifest format 1 cannot be deposited or verified, and says so.

``verify_release`` refuses such a release with ``unknown_manifest_schema``. The deposit builder turns that into its own
refusal, and the operator CLI ends with a message and a non-zero status, never a traceback.
"""

from __future__ import annotations

import pytest

from app.services.deposit.build import (
    ReleaseNotPublishableError,
    collect_release_members,
    verify_deposit,
    write_deposit,
)
from app.services.release.manifest import ReleaseManifestStateConflict
from scripts.ops import build_publication_deposit as cli
from tests.services.deposit.test_build import (
    GENERATOR_ROOT,
    GENERATOR_SPEC,
    REPO_ROOT,
    _allowlist,
    _publish,
    built_deposit,  # noqa: F401  (a fixture)
)
from tests.services.release._format_one import refreeze_as_format_one


class _Borrowed:
    """What ``SessionLocal()`` returns in the CLI: the test's own session, which is not closed on exit."""

    def __init__(self, session) -> None:
        self._session = session

    def __enter__(self):
        return self._session

    def __exit__(self, *exc) -> bool:
        return False


@pytest.fixture
def format_one(db_session, draft_release, curator, thermo_candidates, species_entry):
    _publish(db_session, draft_release, curator, thermo_candidates[0], species_entry)
    refreeze_as_format_one(db_session, draft_release)
    return draft_release


def test_collecting_the_members_of_a_format_one_release_is_refused_by_name(db_session, format_one) -> None:
    with pytest.raises(ReleaseNotPublishableError, match="release_not_verified.*unknown_manifest_schema"):
        collect_release_members(db_session, format_one)


def test_a_build_for_a_format_one_release_is_refused_and_leaves_nothing_behind(db_session, format_one, tmp_path) -> None:
    with pytest.raises(ReleaseNotPublishableError, match="unknown_manifest_schema"):
        write_deposit(
            db_session,
            release_tag=format_one.tag,
            output_dir=tmp_path / "out",
            author_accounts=_allowlist(db_session),
            repo_root=REPO_ROOT,
            generator_spec=GENERATOR_SPEC,
            generator_root=GENERATOR_ROOT,
            require_clean_tree=False,
            require_exact_tag=False,
        )
    assert not (tmp_path / "out").exists()


def test_the_verify_database_check_reports_a_format_one_release_as_a_problem(built_deposit, db_session) -> None:  # noqa: F811
    from sqlalchemy import select

    from app.db.models.dataset_release import DatasetRelease

    assert verify_deposit(built_deposit, session=db_session).ok
    refreeze_as_format_one(db_session, db_session.scalars(select(DatasetRelease)).one())

    report = verify_deposit(built_deposit, session=db_session)

    assert not report.ok
    assert any(p.startswith("database: unknown_manifest_schema") for p in report.problems), report.problems


def test_the_verify_command_exits_non_zero_with_the_problem_on_stderr(built_deposit, db_session, monkeypatch, capsys) -> None:  # noqa: F811
    from sqlalchemy import select

    from app.db.models.dataset_release import DatasetRelease

    refreeze_as_format_one(db_session, db_session.scalars(select(DatasetRelease)).one())
    monkeypatch.setattr(cli, "SessionLocal", lambda: _Borrowed(db_session))

    status = cli.main(["verify", str(built_deposit), "--db"])

    assert status == cli.EXIT_VERIFICATION_FAILED
    assert "problem: database: unknown_manifest_schema" in capsys.readouterr().err


def test_the_build_command_turns_a_release_state_error_into_a_message_and_a_status(monkeypatch, capsys, tmp_path) -> None:
    """Whatever release error reaches the CLI, the operator gets a line and exit status 1, not a traceback."""

    def _refused(*args, **kwargs):
        raise ReleaseManifestStateConflict("unknown_manifest_schema: this build has no renderer for the format.")

    monkeypatch.setattr(cli, "write_deposit", _refused)
    monkeypatch.setattr(cli, "SessionLocal", lambda: _Borrowed(object()))

    status = cli.main(
        [
            "build",
            "--release",
            "2026.01.0",
            "--output",
            str(tmp_path / "out"),
            "--generators",
            GENERATOR_SPEC,
            "--generator-root",
            str(GENERATOR_ROOT),
        ]
    )

    assert status == 1
    assert "refused: unknown_manifest_schema" in capsys.readouterr().err

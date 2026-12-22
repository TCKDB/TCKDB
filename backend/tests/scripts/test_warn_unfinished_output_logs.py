"""The script that judges the output logs already stored: dry run by default, one log at a time, repeatable."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models.calculation import CalculationArtifact
from app.db.models.common import ArtifactKind, SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning, DepositWarningRetirement
from app.services import artifact_storage
from app.services.artifact_storage import store_artifact
from app.services.deposit_warnings import current_warnings
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.test_artifact_integrity import _SessionProxy

_TOOL = Path(__file__).parents[2] / "scripts" / "ops" / "warn_unfinished_output_logs.py"
BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GAUSSIAN = (FIXTURES / "gaussian" / "water_default_g16.log").read_bytes()
GAUSSIAN_CUT = GAUSSIAN[: len(GAUSSIAN) // 2]
GAUSSIAN_FAILED = GAUSSIAN_CUT + b"\n Error termination via Lnk1e in /g16/l502.exe.\n"
ORCA = (FIXTURES / "orca" / "sp_hf_default_grid_orca.out").read_bytes()
PYSCF = (FIXTURES / "pyscf" / "no_disp.pyscf.log").read_bytes()
T0 = datetime(2024, 1, 1)


def _load_tool():
    spec = importlib.util.spec_from_file_location("warn_unfinished_output_logs", _TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    return SimpleNamespace(store=store, session=db_session, factory=_SessionProxy(db_session))


def _calculation(world):
    _, _, calculation = _make_species_owned_calc(world.session)
    return calculation


def _row(world, content: bytes, calculation=None, *, minutes: int = 0) -> CalculationArtifact:
    calculation = calculation or _calculation(world)
    sha = hashlib.sha256(content).hexdigest()
    row = CalculationArtifact(
        calculation_id=calculation.id,
        kind=ArtifactKind.output_log,
        uri=store_artifact(content, sha, client=world.store, bucket=BUCKET),
        sha256=sha,
        bytes=len(content),
        filename="job.log",
        created_at=T0 + timedelta(minutes=minutes),
    )
    world.session.add(row)
    world.session.flush()
    return row


def _run(world, **kwargs) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = tool.run(world.factory, client=world.store, bucket=BUCKET, out=lines.append, **kwargs)
    return code, lines


def _counts(lines: list[str]) -> dict[str, dict[str, int]]:
    out = {}
    for line in lines:
        if line.startswith("program="):
            program, *pairs = line.split()
            out[program.removeprefix("program=")] = {key: int(value) for key, value in (p.split("=") for p in pairs)}
    return out


def _warnings(world, *, current: bool = True) -> list[DepositWarning]:
    statement = select(DepositWarning).order_by(DepositWarning.id)
    return list(world.session.scalars(current_warnings(statement) if current else statement))


def _legacy(world) -> dict[str, CalculationArtifact]:
    return {
        "complete": _row(world, GAUSSIAN),
        "cut": _row(world, GAUSSIAN_CUT),
        "failed": _row(world, GAUSSIAN_FAILED),
        "orca": _row(world, ORCA),
        "pyscf": _row(world, PYSCF),
    }


def test_the_default_run_reports_and_writes_nothing(world) -> None:
    rows = _legacy(world)

    code, lines = _run(world)

    assert code == 0
    assert _counts(lines) == {
        "gaussian": {"complete": 1, "failed": 1, "cut_off": 1, "not_judged": 0},
        "orca": {"complete": 1, "failed": 0, "cut_off": 0, "not_judged": 0},
        "pyscf": {"complete": 0, "failed": 0, "cut_off": 0, "not_judged": 1},
    }
    text = "\n".join(lines)
    for name in ("cut", "failed"):
        assert rows[name].calculation.public_ref in text
    assert rows["complete"].calculation.public_ref not in text
    assert _warnings(world, current=False) == []


def test_apply_writes_the_warnings_once(world) -> None:
    rows = _legacy(world)

    code, lines = _run(world, apply=True)

    assert code == 0 and "written=2" in lines[-1]
    found = {(w.record_id, w.code, w.context["artifact_ref"]) for w in _warnings(world)}
    assert found == {
        (rows["cut"].calculation_id, "output_log_cut_off", rows["cut"].public_ref),
        (rows["failed"].calculation_id, "output_log_ends_in_failure", rows["failed"].public_ref),
    }
    assert {w.record_type for w in _warnings(world)} == {SubmissionRecordType.calculation}

    code, lines = _run(world, apply=True)
    assert code == 0 and "written=0" in lines[-1]
    assert len(_warnings(world, current=False)) == 2


def test_a_retired_warning_is_not_written_again(world) -> None:
    _row(world, GAUSSIAN_CUT)
    _run(world, apply=True)
    (warning,) = _warnings(world)
    world.session.add(DepositWarningRetirement(deposit_warning_id=warning.id, retired_reason_code="artifact_attached"))
    world.session.flush()

    _, lines = _run(world, apply=True)

    assert "written=0" in lines[-1]
    assert _warnings(world) == []


@pytest.mark.parametrize(("later", "written"), [(GAUSSIAN, 0), (ORCA, 1), (GAUSSIAN_FAILED, 2)], ids=["same", "other", "failed"])
def test_a_log_answered_by_a_later_complete_log_of_its_program_is_left_alone(world, later, written) -> None:
    calculation = _calculation(world)
    _row(world, GAUSSIAN_CUT, calculation)
    _row(world, later, calculation, minutes=5)

    _, lines = _run(world, apply=True)

    assert f"written={written}" in lines[-1]


def test_a_complete_log_of_the_same_request_answers_nothing(world) -> None:
    calculation = _calculation(world)
    _row(world, GAUSSIAN_CUT, calculation)
    _row(world, GAUSSIAN, calculation)

    _, lines = _run(world, apply=True)

    assert "written=1" in lines[-1]


def test_limit_and_sha256_narrow_the_run(world) -> None:
    rows = _legacy(world)
    _, lines = _run(world, sha256=rows["cut"].sha256)
    assert _counts(lines) == {"gaussian": {"complete": 0, "failed": 0, "cut_off": 1, "not_judged": 0}}
    _, lines = _run(world, limit=1)
    assert _counts(lines) == {"gaussian": {"complete": 1, "failed": 0, "cut_off": 0, "not_judged": 0}}


def test_an_unreadable_object_is_reported_and_the_rest_are_judged(world) -> None:
    rows = _legacy(world)
    del world.store.buckets[BUCKET][artifact_storage.stored_object_key(rows["complete"].sha256, rows["complete"].storage_encoding)]

    code, lines = _run(world, apply=True)

    assert code == 1
    assert any(line.startswith(f"  FAILED {rows['complete'].sha256}") for line in lines)
    assert len(_warnings(world)) == 2


@pytest.mark.parametrize(
    ("apply", "name", "acknowledged", "refused"),
    [
        (False, "tckdb_prod", False, False),
        (True, "tckdb_test", False, False),
        (True, "tckdb_prod", False, True),
        (True, "tckdb_prod", True, False),
    ],
)
def test_apply_on_a_database_that_is_not_a_test_database_needs_the_acknowledgement(apply, name, acknowledged, refused) -> None:
    assert (tool.refusal(apply=apply, db_name=name, acknowledged=acknowledged) is not None) is refused

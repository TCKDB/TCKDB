"""A data root outside the run directory: the ingester finds ``Log()`` files and data files there.

The fixture's ``run/`` has no ``Data/`` directory and its ``input.py`` names every data file by an absolute path
that does not exist here, as a run whose outputs live in a separate tree does.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path
from scripts.pdep_ingestion.builder import build_network_pdep_payload
from scripts.pdep_ingestion.cli import main
from tests.scripts.test_pdep_ingestion import FIXTURE_DIR, _irc_log

ROOT_FIXTURE = Path(__file__).parents[1] / "fixtures" / "pdep" / "hydrazine_data_root"
RUN = ROOT_FIXTURE / "run"
DATA_ROOT = ROOT_FIXTURE / "data_MRCI"
# Calculation key -> file under the data root, for every calculation that carries a log.
_LOGGED = {
    "N2H4_freq": "N2H4/freq.out",
    "N2H4_sp": "N2H4/sp.out",
    "N2H4_scan": "N2H4/scan.out",
    "TS1_freq": "TS1/freq.out",
    "TS1_sp": "TS1/sp.out",
}


def _calculations(payload: dict) -> dict[str, dict]:
    return {
        calc["key"]: calc
        for entity in (*payload["species"], *payload["transition_states"])
        for calc in entity.get("calculations", [])
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _copy_root_fixture(tmp_path: Path) -> tuple[Path, Path]:
    shutil.copytree(ROOT_FIXTURE, tmp_path / "fx")
    return tmp_path / "fx" / "run", tmp_path / "fx" / "data_MRCI"


def test_logs_and_data_files_are_found_under_a_separate_data_root() -> None:
    assert not (RUN / "Data").exists() and not (RUN / "data").exists()

    payload, _gap = build_network_pdep_payload(RUN, include_artifacts=True, data_root=DATA_ROOT)

    calculations = _calculations(payload)
    assert set(_LOGGED) <= set(calculations), "the scan calculation exists only when its data file resolves"
    for key, relative in _LOGGED.items():
        (artifact,) = calculations[key]["artifacts"]
        assert artifact["kind"] == "output_log"
        assert artifact["filename"] == Path(relative).name
        assert artifact["sha256"] == _sha(DATA_ROOT / relative), key
    with_log = {key for key, calc in calculations.items() if calc.get("artifacts")}
    assert with_log == set(_LOGGED)


def test_without_a_data_root_the_run_attaches_no_logs() -> None:
    payload, _gap = build_network_pdep_payload(RUN, include_artifacts=True)

    calculations = _calculations(payload)
    assert "N2H4_scan" not in calculations
    assert not any(calc.get("artifacts") for calc in calculations.values())
    assert build_network_pdep_payload(FIXTURE_DIR, include_artifacts=True) == build_network_pdep_payload(
        FIXTURE_DIR, include_artifacts=True, data_root=None
    )


def test_the_run_data_directory_is_searched_before_the_data_root(tmp_path) -> None:
    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    root = tmp_path / "root"
    (root / "N2H4").mkdir(parents=True)
    (root / "N2H4" / "sp.out").write_text("a different file\n")

    payload, _gap = build_network_pdep_payload(run, include_artifacts=True, data_root=root)

    sp = _calculations(payload)["N2H4_sp"]
    (artifact,) = sp["artifacts"]
    assert artifact["sha256"] == _sha(run / "Data" / "N2H4" / "sp.out")


@pytest.mark.parametrize("case", ["dotdot", "symlink"])
def test_a_log_cannot_lead_out_of_the_data_root(tmp_path, case) -> None:
    run, root = _copy_root_fixture(tmp_path)
    data_file = root / "N2H4.py"
    if case == "dotdot":
        data_file.write_text(data_file.read_text().replace("/data_MRCI/N2H4/sp.out", "/data_MRCI/../../outside/sp.out"))
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "sp.out").write_text("not part of the data root\n")
        shutil.rmtree(root / "N2H4")
        (root / "N2H4").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="escapes"):
        build_network_pdep_payload(run, include_artifacts=True, data_root=root)


def test_a_log_cannot_lead_out_of_the_data_root_by_dotdot_through_a_link(tmp_path) -> None:
    run, root = _copy_root_fixture(tmp_path)
    target = tmp_path / "elsewhere" / "target"
    target.mkdir(parents=True)
    (tmp_path / "elsewhere" / "other").mkdir()
    (tmp_path / "elsewhere" / "other" / "sp.out").write_text("not part of the data root\n")
    (root / "inner").symlink_to(target, target_is_directory=True)
    data_file = root / "N2H4.py"
    data_file.write_text(data_file.read_text().replace("/data_MRCI/N2H4/sp.out", "/data_MRCI/inner/../other/sp.out"))

    with pytest.raises(ValueError, match="escapes the run data directory .*data_MRCI"):
        build_network_pdep_payload(run, include_artifacts=True, data_root=root)


def _name_another_data_directory(root: Path) -> None:
    for data_file in root.glob("*.py"):
        data_file.write_text(data_file.read_text().replace("/data_MRCI/", "/data_CCSDT/"))


def test_a_data_file_naming_another_data_directory_than_the_input_is_refused(tmp_path) -> None:
    run, root = _copy_root_fixture(tmp_path)
    _name_another_data_directory(root)

    payload, gap = build_network_pdep_payload(run, include_artifacts=True, data_root=root)

    assert gap.data_files_from_data_root == []
    for label, name in {"N2H4": "N2H4.py", "H2NN": "NH2N.py", "H2": "H2.py", "TS1": "ts1.py"}.items():
        assert any(
            line.startswith(f"{label}: data file {name}") and "data_MRCI" in line and "data_CCSDT" in line
            for line in gap.followups
        ), label
    assert not any(calc.get("artifacts") for calc in _calculations(payload).values())
    assert "N2H4_scan" not in _calculations(payload)


def test_data_files_taken_from_a_matching_data_root_are_listed() -> None:
    _payload, gap = build_network_pdep_payload(RUN, include_artifacts=True, data_root=DATA_ROOT)

    assert sorted(gap.data_files_from_data_root) == [
        "H2: H2.py",
        "H2NN: NH2N.py",
        "N2H4: N2H4.py",
        "TS1: ts1.py",
    ]
    assert not any("data file" in line for line in gap.followups)


def test_files_found_under_the_run_are_not_listed_as_from_the_data_root() -> None:
    _payload, gap = build_network_pdep_payload(FIXTURE_DIR, include_artifacts=True)

    assert gap.data_files_from_data_root == []


def test_an_irc_log_beside_a_ts_log_in_the_data_root_is_attached(tmp_path) -> None:
    run, root = _copy_root_fixture(tmp_path)
    (root / "TS1" / "irc.out").write_text(_irc_log())

    payload, gap = build_network_pdep_payload(run, include_artifacts=True, data_root=root)

    ts = next(ts for ts in payload["transition_states"] if ts["label"] == "TS1")
    (irc,) = [c for c in ts["calculations"] if c["type"] == "irc"]
    assert irc["artifacts"][0]["filename"] == "irc.out"
    assert gap.ts_irc_logs == ["TS1/irc.out"]


def test_a_ts_frequency_log_directly_in_the_data_root_is_still_refused_an_irc_search(tmp_path) -> None:
    run, root = _copy_root_fixture(tmp_path)
    ts_file = root / "ts1.py"
    ts_file.write_text(ts_file.read_text().replace("/data_MRCI/TS1/freq.out", "/data_MRCI/freq.out"))
    shutil.copy(root / "TS1" / "freq.out", root / "freq.out")
    (root / "irc.out").write_text(_irc_log())

    payload, gap = build_network_pdep_payload(run, include_artifacts=True, data_root=root)

    ts = next(ts for ts in payload["transition_states"] if ts["label"] == "TS1")
    assert not [c for c in ts["calculations"] if c["type"] == "irc"]
    assert any("data root, shared by every transition state" in line for line in gap.followups)


def test_resolve_log_path_falls_back_to_the_data_root(tmp_path) -> None:
    run = tmp_path / "run"
    (run / "Data" / "X").mkdir(parents=True)
    root = tmp_path / "root"
    (root / "X").mkdir(parents=True)
    (root / "X" / "only_in_root.out").write_text("root")
    (root / "X" / "both.out").write_text("root")
    (run / "Data" / "X" / "both.out").write_text("run")
    embedded = "/home/user/PES/data_L/X/{}"

    assert resolve_log_path(embedded.format("only_in_root.out"), run, data_root=root) == (
        root / "X" / "only_in_root.out"
    ).resolve()
    assert resolve_log_path(embedded.format("both.out"), run, data_root=root) == (
        run / "Data" / "X" / "both.out"
    ).resolve()
    assert resolve_log_path(embedded.format("only_in_root.out"), run) == (
        run / "Data" / "X" / "only_in_root.out"
    ).resolve()


def test_cli_data_root(tmp_path, capsys) -> None:
    out = tmp_path / "p.json"

    code = main([str(RUN), "--data-root", str(DATA_ROOT), "--artifacts", "--out", str(out)])

    assert code == 0
    payload = json.loads(out.read_text())
    assert any(calc.get("artifacts") for calc in _calculations(payload).values())
    assert main([str(RUN), "--data-root", str(tmp_path / "missing"), "--artifacts"]) == 2
    assert "ERROR:" in capsys.readouterr().err


def test_a_data_root_that_is_not_a_directory_is_refused(tmp_path) -> None:
    a_file = tmp_path / "file"
    a_file.write_text("x")
    with pytest.raises(ValueError, match="not a directory"):
        build_network_pdep_payload(RUN, data_root=a_file)

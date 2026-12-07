"""Gaussian timing is masked in served bytes; stored bytes and parsers are untouched."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from app.services import artifact_egress
from app.services.artifact_egress import (
    ACTIVE_RULE_VERSIONS,
    MASK_TOKEN,
    MaskingApplied,
    mask_for_egress,
)
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GAUSSIAN_BANNER = OUTPUT_LOG_SIGNATURES["gaussian"]


def _gaussian_fixtures() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*") if p.is_file() and GAUSSIAN_BANNER in p.read_bytes()[:4096])


GAUSSIAN = _gaussian_fixtures()
IDS = [str(p.relative_to(FIXTURES)) for p in GAUSSIAN]

#: Labels whose value spans become the token; every other line must be byte-identical.
_MASKED_LINE = re.compile(
    rb"^[ \t]*(?:Leave Link|Job cpu time:|Elapsed time:|Time for triples=|Normal termination|Error termination)"
)
_DURATION = re.compile(rb"\d+ days +\d+ hours")
_CPU_ELAP_VALUE = re.compile(rb"(?:cpu|elap):\s+[0-9]")
_TIMESTAMP = re.compile(rb"[A-Z][a-z]{2} [A-Z][a-z]{2} +\d+ \d\d:\d\d:\d\d \d{4}")
_TRIPLES_VALUE = re.compile(rb"Time for triples=\s*[0-9]")

NAMED = [
    "gaussian_composite/cbs_qb3_so2oo_g03.log",
    "gaussian/opt_g09.log",
    "gaussian/sp_ub3lyp_g16.log",
    "gaussian_composite/g4_methanol_g16.out",
    "gaussian/water_link1_g16.log",
]


def _read(rel: str) -> bytes:
    return (FIXTURES / rel).read_bytes()


def test_the_fixture_survey_is_not_vacuous() -> None:
    assert len(GAUSSIAN) >= 18
    for rel in NAMED:
        assert FIXTURES / rel in GAUSSIAN


@pytest.mark.parametrize("path", GAUSSIAN, ids=IDS)
def test_masks_every_timing_value_in_gaussian_fixtures(path: Path) -> None:
    original = path.read_bytes()
    masked, applied = mask_for_egress(original)

    assert (applied is None and masked is original) or (applied is not None and applied.rule == "gaussian_timing")
    assert not _DURATION.search(masked)
    assert not _CPU_ELAP_VALUE.search(masked)
    assert not _TRIPLES_VALUE.search(masked)
    for line in masked.splitlines():
        if line.lstrip().startswith((b"Leave Link", b"Normal termination", b"Error termination")):
            assert not _TIMESTAMP.search(line), line
    assert len(masked.splitlines()) == len(original.splitlines())
    assert masked.count(b"\n") == original.count(b"\n")


def test_timing_bearing_fixtures_really_change() -> None:
    for rel in NAMED:
        original = _read(rel)
        masked, applied = mask_for_egress(original)
        assert masked != original
        assert applied is not None and applied.lines_masked > 0
        assert MASK_TOKEN in masked


@pytest.mark.parametrize("path", GAUSSIAN, ids=IDS)
def test_non_timing_lines_are_byte_identical(path: Path) -> None:
    original = path.read_bytes().splitlines(keepends=True)
    masked = mask_for_egress(path.read_bytes())[0].splitlines(keepends=True)
    assert len(original) == len(masked)
    for before, after in zip(original, masked, strict=True):
        if not _MASKED_LINE.match(before):
            assert before == after


def test_labels_survive_and_only_values_become_the_token() -> None:
    masked, _ = mask_for_egress(_read("gaussian/sp_ub3lyp_g16.log"))
    assert re.search(rb"^ Leave Link  101 at <masked>, MaxMem= +5580783616 cpu: <masked> elap: <masked>$", masked, re.M)
    assert re.search(rb"^ Job cpu time: <masked>$", masked, re.M)
    assert re.search(rb"^ Elapsed time: <masked>$", masked, re.M)
    assert re.search(rb"^ Normal termination of Gaussian 16 at <masked>\.$", masked, re.M)
    g09, _ = mask_for_egress(_read("gaussian/opt_g09.log"))
    assert re.search(rb"^ Leave Link  101 at <masked>, MaxMem= +\d+ cpu: <masked>$", g09, re.M)
    composite, _ = mask_for_egress(_read("gaussian_composite/g4_methanol_g16.out"))
    assert re.search(rb"^ Time for triples= <masked>$", composite, re.M)


def test_date_only_lines_are_kept() -> None:
    original = _read("gaussian/sp_ub3lyp_g16.log")
    masked, _ = mask_for_egress(original)
    for date_line in re.findall(rb"^ \d{1,2}-[A-Z][a-z]{2}-\d{4} *$", original, re.M):
        assert date_line in masked


@pytest.mark.parametrize("path", GAUSSIAN, ids=IDS)
def test_masking_is_idempotent(path: Path) -> None:
    once, _ = mask_for_egress(path.read_bytes())
    twice, _ = mask_for_egress(once)
    assert twice == once


def test_crlf_and_non_utf8_bytes_are_preserved() -> None:
    original = _read("gaussian/opt_g09.log")
    crlf = original.replace(b"\n", b"\r\n")
    masked_lf, _ = mask_for_egress(original)
    masked_crlf, _ = mask_for_egress(crlf)
    assert masked_crlf == masked_lf.replace(b"\n", b"\r\n")

    odd = original.replace(b" Job cpu time:", b" \xff\xfe odd\n Job cpu time:", 1)
    masked_odd, _ = mask_for_egress(odd)
    assert b" \xff\xfe odd\n" in masked_odd
    assert not _DURATION.search(masked_odd)


def test_unknown_leave_link_variant_fails_closed() -> None:
    banner = b" Entering Gaussian System, Link 0=g16\n"
    weekday_less = banner + b" Leave Link 9999 at Oct 18 2014, MaxMem=536870912 cpu: 0.1 \n"
    masked, applied = mask_for_egress(weekday_less)
    assert b"Oct 18" not in masked and b"0.1" not in masked
    assert b"MaxMem=536870912" in masked
    assert applied is not None and applied.lines_masked == 1

    malformed = banner + b" Leave Link  502 at somewhere odd 12:01:02 took 4.5 s\n"
    masked, _ = mask_for_egress(malformed)
    assert masked.startswith(banner + b" Leave Link  502")
    assert b"12:01:02" not in masked and b"4.5" not in masked


def test_error_termination_timestamp_is_masked() -> None:
    banner = b" Entering Gaussian System, Link 0=g16\n"
    body = banner + (
        b" Error termination via Lnk1e in /apps/g16/l502.exe at Mon Aug  5 12:00:00 2024.\n"
        b" Error termination request processed by link 9999.\n"
    )
    masked, _ = mask_for_egress(body)
    assert b"12:00:00" not in masked
    assert b" Error termination via Lnk1e in /apps/g16/l502.exe at <masked>.\n" in masked
    assert masked.endswith(b" Error termination request processed by link 9999.\n")


@pytest.mark.parametrize(
    "rel",
    [
        "orca/opt_orca.out",
        "molpro/molpro_TS_freq.out",
        "orca/sp_orca_minimal.txt",
        "gaussian/ts_opt_g09_minimal.txt",
    ],
)
def test_non_gaussian_bytes_are_served_unchanged(rel: str) -> None:
    original = _read(rel)
    assert GAUSSIAN_BANNER not in original[:4096]
    masked, applied = mask_for_egress(original)
    assert masked == original and applied is None


def test_a_gaussian_input_deck_is_served_unchanged() -> None:
    deck = b"%mem=4GB\n#P b3lyp/6-31g(d) opt\n\ntitle\n\n0 1\nH 0 0 0\nH 0 0 0.74\n\n"
    assert mask_for_egress(deck) == (deck, None)


def test_banner_only_file_without_timing_is_unchanged() -> None:
    original = _read("xtb/g98_gfn2_ethanol.out")
    masked, applied = mask_for_egress(original)
    assert masked is original and applied is None


def test_banner_after_the_detection_window_is_not_gaussian() -> None:
    body = b"x" * 5000 + b"\n Entering Gaussian System\n Job cpu time:  0 days  0 hours  1 minutes  1.0 seconds.\n"
    assert mask_for_egress(body) == (body, None)


def test_rule_version_is_data() -> None:
    assert ACTIVE_RULE_VERSIONS == {"gaussian_timing": 1}
    rule = artifact_egress.resolve_rule("gaussian_timing", 1)
    assert (rule.name, rule.version) == ("gaussian_timing", 1)
    with pytest.raises(KeyError):
        artifact_egress.resolve_rule("gaussian_timing", 99)
    assert mask_for_egress(_read("gaussian/opt_g09.log"))[1].version == 1  # type: ignore[union-attr]
    assert MaskingApplied(rule="gaussian_timing", version=1, lines_masked=3).header_value == "gaussian_timing; version=1"


def test_serve_artifact_bytes_reports_both_digests(monkeypatch) -> None:
    original = _read("gaussian/sp_ub3lyp_g16.log")
    calls: list[dict] = []

    def fake_load(sha256, *, encoding, expected_bytes=None, **_kw):
        calls.append({"sha256": sha256, "encoding": encoding, "expected_bytes": expected_bytes})
        return original

    monkeypatch.setattr(artifact_egress, "load_artifact_bytes", fake_load)
    sha = hashlib.sha256(original).hexdigest()
    served = artifact_egress.serve_artifact_bytes(sha, encoding="identity", expected_bytes=len(original))

    assert calls == [{"sha256": sha, "encoding": "identity", "expected_bytes": len(original)}]
    assert served.original_sha256 == sha
    assert served.content == mask_for_egress(original)[0]
    assert served.served_sha256 == hashlib.sha256(served.content).hexdigest() != sha
    assert served.masking is not None and served.masking.rule == "gaussian_timing"


def test_serve_artifact_bytes_propagates_integrity_errors_before_masking(monkeypatch) -> None:
    from app.db.models.common import ArtifactIntegrityFinding
    from app.services.artifact_storage import ArtifactIntegrityError

    def failing(*_a, **_k):
        raise ArtifactIntegrityError("digest mismatch", finding=next(iter(ArtifactIntegrityFinding)), sha256="a" * 64)

    def forbidden(*_a, **_k):
        raise AssertionError("masking ran after a failed integrity check")

    monkeypatch.setattr(artifact_egress, "load_artifact_bytes", failing)
    monkeypatch.setattr(artifact_egress, "mask_for_egress", forbidden)
    with pytest.raises(ArtifactIntegrityError):
        artifact_egress.serve_artifact_bytes("a" * 64, encoding="identity", expected_bytes=1)


def test_parsers_agree_on_masked_and_original(tmp_path: Path) -> None:
    """Parsers read stored originals; masking must not be what they depend on, and they must not break on it."""
    from app.services.gaussian_archive_hessian import read_gaussian_archive_hessian
    from app.services.gaussian_composite_parser import parse_gaussian_composite_summary
    from app.services.gaussian_parameter_parser import (
        parse_all_charge_multiplicity,
        parse_gaussian_log,
        parse_method_basis_jobs,
        parse_software_version,
    )
    from app.services.input_geometry_extraction import parse_gaussian_log_input_geometry
    from app.services.reported_settings_parser import parse_gaussian_reported

    for path in GAUSSIAN:
        original = path.read_bytes()
        masked = mask_for_egress(original)[0]
        o_text, m_text = original.decode("utf-8", "replace"), masked.decode("utf-8", "replace")
        assert parse_gaussian_composite_summary(o_text) == parse_gaussian_composite_summary(m_text), path
        assert parse_software_version(o_text) == parse_software_version(m_text), path
        assert parse_all_charge_multiplicity(o_text) == parse_all_charge_multiplicity(m_text), path
        assert parse_method_basis_jobs(o_text) == parse_method_basis_jobs(m_text), path
        assert parse_gaussian_reported(o_text) == parse_gaussian_reported(m_text), path
        assert read_gaussian_archive_hessian(o_text) == read_gaussian_archive_hessian(m_text), path
        assert parse_gaussian_log_input_geometry(o_text) == parse_gaussian_log_input_geometry(m_text), path
        a, b = tmp_path / "orig.log", tmp_path / "masked.log"
        a.write_bytes(original)
        b.write_bytes(masked)
        assert parse_gaussian_log(a) == parse_gaussian_log(b), path

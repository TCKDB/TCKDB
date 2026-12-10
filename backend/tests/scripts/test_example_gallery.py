"""``scripts/dev/example_gallery.py`` records one example per read route and makes no write.

The script is driven in process with the FastAPI TestClient over the curated sweep world plus the export reference
world. Every call goes through :class:`RecordingClient`, which forwards a request only when it passes this file's OWN
read predicate (independent of the script's allowlist), so a script that tried a write would be seen and blocked.

The populated run is expensive (a large world, several hundred requests), so it is made once per process by
:func:`populated` and read by the tests that need it; everything it needs from the database is captured in that run.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

from tests.api.scientific import _export_reference_world as export_world
from tests.api.scientific._curated_sweep_world import build_sweep_world, give_writable_thermo

BACKEND_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = BACKEND_ROOT / "scripts" / "dev" / "example_gallery.py"
GOLDEN_OPENAPI = BACKEND_ROOT / "tests" / "api" / "golden" / "openapi.json"
SCI = "/api/v1/scientific"

SECTIONS = ["Browse and search", "Record reads", "Selections", "Exports", "Releases", "Refusals"]
OPERATOR_PREFIXES = (
    "/api/v1/admin",
    "/api/v1/auth",
    "/api/v1/submissions",
    "/api/v1/record-reviews",
    "/api/v1/machine-review",
    "/api/v1/jobs",
    "/api/v1/curation",
)

#: This file's own idea of a read POST: under the scientific surface, and one of these verbs. Deliberately not the
#: script's constant, so the two can disagree and the disagreement is a failure.
READ_VERBS = {
    "search",
    "structure-search",
    "select",
    "manifest",
    "relative-energies",
    "compare",
    "evaluate",
    "export-selected",
    "chemkin",
    "cantera",
}


def load_script():
    spec = importlib.util.spec_from_file_location("example_gallery", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["example_gallery"] = module
    spec.loader.exec_module(module)
    return module


def is_read_request(method: str, path: str) -> bool:
    if method == "GET":
        return True
    return method == "POST" and path.startswith(SCI + "/") and path.rstrip("/").rsplit("/", 1)[-1] in READ_VERBS


class RecordingClient:
    """Forwards a request only when it is a read; anything else is blocked with a synthetic 599 and listed."""

    def __init__(self, inner):
        self.inner = inner
        self.calls: list[tuple[str, str]] = []
        self.blocked: list[tuple[str, str]] = []

    def request(self, method, url, **kwargs):
        path = url.split("?", 1)[0]
        self.calls.append((method, path))
        if not is_read_request(method, path):
            self.blocked.append((method, path))
            return httpx.Response(599, json={"detail": "blocked by the test"}, request=httpx.Request(method, "http://x" + path))
        return self.inner.request(method, url, **kwargs)


def run(client, out_dir, *, openapi=None, **kwargs):
    module = load_script()
    return module, module.run_gallery(
        client,
        out_dir,
        openapi=openapi if openapi is not None else client.inner.app.openapi() if hasattr(client, "inner") else client.app.openapi(),
        delay=0,
        sleep=lambda _seconds: None,
        **kwargs,
    )


def sections_of(examples_json: dict) -> dict[str, list[dict]]:
    return {section["name"]: section["examples"] for section in examples_json["sections"]}


def all_examples(examples_json: dict) -> list[dict]:
    return [example for section in examples_json["sections"] for example in section["examples"]]


# ---------------------------------------------------------------------------
# The populated run, made once.
# ---------------------------------------------------------------------------

_POPULATED: dict = {}


def _row_counts(db_session) -> dict[str, int]:
    from sqlalchemy import func, select

    from app.db.models.calculation import Calculation, CalculationArtifact
    from app.db.models.dataset_release import DatasetRelease
    from app.db.models.kinetics import Kinetics
    from app.db.models.network import Network
    from app.db.models.network_pdep import NetworkSolve
    from app.db.models.reaction import ReactionEntry
    from app.db.models.software import Software
    from app.db.models.species import ConformerGroup, Species, SpeciesEntry
    from app.db.models.species_name import SpeciesName
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.db.models.transition_state import TransitionState, TransitionStateEntry
    from app.db.models.transport import Transport
    from app.db.models.workflow import WorkflowTool

    models = {
        "release": DatasetRelease,
        "network": Network,
        "network_solve": NetworkSolve,
        "calculation_with_artifacts": CalculationArtifact,
        "calculation": Calculation,
        "transition_state": TransitionState,
        "transition_state_entry": TransitionStateEntry,
        "reaction_entry": ReactionEntry,
        "reaction_entry_with_kinetics": Kinetics,
        "species": Species,
        "species_entry": SpeciesEntry,
        "species_name": SpeciesName,
        "conformer_group": ConformerGroup,
        "statmech": Statmech,
        "transport": Transport,
        "thermo": Thermo,
        "software": Software,
        "workflow_tool": WorkflowTool,
    }
    return {kind: db_session.scalar(select(func.count()).select_from(model)) for kind, model in models.items()}


def add_entry_with_no_target(db_session) -> None:
    """A species entry whose thermo states no target, which the sweep and export worlds do not hold."""
    from tests.services.scientific_read._factories import (
        make_species,
        make_species_entry,
        make_thermo_scalar,
        next_inchi_key,
    )

    species = make_species(db_session, smiles="[He]", inchi_key=next_inchi_key("NT"))
    entry = make_species_entry(db_session, species)
    make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=None)


def populated(client, db_session, login_as, _api_curator_user, tmp_path_factory) -> dict:
    """Build the world, run the gallery once as a curator, and keep everything the tests read."""
    if _POPULATED:
        return _POPULATED
    world = build_sweep_world(db_session)
    give_writable_thermo(db_session, world)
    export_world.build_world(db_session)
    add_entry_with_no_target(db_session)
    login_as(world.extra["curator"].id)

    out = tmp_path_factory.mktemp("gallery")
    recorder = RecordingClient(client)
    module, result = run(recorder, out, max_probe=40)

    examples_json = json.loads((out / "examples.json").read_text())
    fresh = {}
    for example in all_examples(examples_json):
        if example.get("truncated") and example["method"] == "GET" and example["status"] == 200:
            response = client.get(example["path"], params=example["query"])
            body = response.json()
            fresh = {
                "example_path": example["path"],
                "example_query": example["query"],
                "stored": example["response_body"],
                "truncated": example["truncated"],
                "fresh_body": body,
            }
            break
    _POPULATED.update(
        module=module,
        result=result,
        out=out,
        recorder=recorder,
        examples=examples_json,
        coverage_md=(out / "coverage.md").read_text(),
        counts=_row_counts(db_session),
        fresh=fresh,
    )
    return _POPULATED


@pytest.fixture
def gallery(client, db_session, login_as, _api_curator_user, tmp_path_factory):
    return populated(client, db_session, login_as, _api_curator_user, tmp_path_factory)


# ---------------------------------------------------------------------------
# No write
# ---------------------------------------------------------------------------


def test_the_gallery_makes_no_write(gallery):
    """Kills: the script sending a deposit, review, curation or auth call; a PATCH, PUT or DELETE."""
    recorder = gallery["recorder"]
    assert recorder.blocked == []
    methods = {method for method, _ in recorder.calls}
    assert methods <= {"GET", "POST"}
    posts = [path for method, path in recorder.calls if method == "POST"]
    # Not vacuous: the run really made selections and exports.
    assert any(path.endswith("/select") for path in posts), posts
    assert any("/export/" in path for path in posts), posts
    assert all(path.startswith(SCI + "/") for path in posts)


def test_no_write_check_goes_red_without_the_read_only_filter(client, tmp_path, monkeypatch):
    """The mutation check: with the read-only filter gone, the script reaches a write route and the recorder blocks it."""
    module = load_script()
    monkeypatch.setattr(module, "is_read_only_post", lambda *args, **kwargs: True)
    recorder = RecordingClient(client)
    module.run_gallery(recorder, tmp_path, openapi=client.app.openapi(), delay=0, sleep=lambda _s: None)
    assert recorder.blocked, "a script that calls every POST must be caught by the recorder"
    assert any(not path.startswith(SCI + "/") for method, path in recorder.blocked if method == "POST")


def test_read_only_post_allowlist_is_every_scientific_post(client):
    """A new scientific POST fails this until someone classes it as a read or a write."""
    module = load_script()
    openapi = client.app.openapi()
    scientific_posts = {
        path for path, ops in openapi["paths"].items() if "scientific" in ops.get("post", {}).get("tags", [])
    }
    assert scientific_posts
    assert set(module.READ_ONLY_POSTS) == scientific_posts
    for path in module.READ_ONLY_POSTS:
        assert "post" in openapi["paths"][path]
    # And the classifier agrees with the set, in both directions.
    for path, ops in openapi["paths"].items():
        if "post" in ops:
            assert module.is_read_only_post("POST", path, ops["post"]) is (path in scientific_posts), path


def test_operator_routes_are_never_requested(gallery):
    """Kills: calling an account, operator or raw-download route; leaving one out of coverage.md."""
    paths = [path for _, path in gallery["recorder"].calls]
    for prefix in OPERATOR_PREFIXES:
        assert not [p for p in paths if p.startswith(prefix)], prefix
    assert not [p for p in paths if p.endswith("/download")]
    assert not [p for p in paths if p in ("/api/v1/health", "/api/v1/readyz", "/api/v1/meta")]
    coverage = gallery["examples"]["coverage"]
    by_code = {(entry["method"], entry["path"]): entry["reason_code"] for entry in coverage}
    assert by_code[("GET", "/api/v1/admin/users")] == "excluded_operator_route"
    assert by_code[("GET", "/api/v1/auth/me")] == "excluded_operator_route"
    assert by_code[("GET", "/api/v1/scientific/artifacts/{sha256}/download")] == "excluded_raw_download"
    assert "/api/v1/admin/users" in gallery["coverage_md"]


# ---------------------------------------------------------------------------
# Sections, subjects, coverage
# ---------------------------------------------------------------------------


def test_every_section_has_examples_and_subjects_are_found(gallery):
    """Kills: a section that is empty; a subject kind the discovery never finds on a world that holds it."""
    examples = gallery["examples"]
    assert [section["name"] for section in examples["sections"]] == SECTIONS
    for section in examples["sections"]:
        assert section["examples"], section["name"]
    for example in all_examples(examples):
        for key in ("section", "title", "description", "method", "path", "query", "request_body", "status", "headers"):
            assert key in example, (key, example["path"])
    subjects = examples["subjects"]
    for kind in (
        "species_entry_multi_thermo",
        "species_entry_reference_only",
        "reaction_entry_with_kinetics",
        "transition_state",
        "network",
        "network_solve",
        "calculation_with_artifacts",
        "reference_thermo",
        "thermo_no_target",
        "conformer_group",
    ):
        assert subjects[kind] is not None, kind
        assert subjects[kind]["ref"]
    assert subjects["release"] is None
    assert "no release in this instance" in gallery["coverage_md"]
    meta = examples["meta"]
    assert meta["api_version"] == "0.1.0"
    assert meta["openapi_source"] == "instance"
    assert meta["request_count"] > 100


def test_a_skipped_route_really_had_no_subject(gallery):
    """Kills: coverage.md blaming a missing subject on an instance that holds one."""
    coverage = gallery["examples"]["coverage"]
    skipped = [entry for entry in coverage if entry["reason_code"] == "no_subject"]
    assert skipped, "the world has no release, so at least the release routes are skipped"
    counts = gallery["counts"]
    for entry in skipped:
        kind = entry["kind"]
        assert kind in counts, f"unmapped subject kind {kind!r}: map it to its table in _row_counts"
        assert counts[kind] == 0, (entry["method"], entry["path"], kind)
        assert entry["path"] in gallery["coverage_md"]
    assert any(entry["kind"] == "release" for entry in skipped)


def test_truncation_notes_the_original_length():
    module = load_script()
    body = {"a": list(range(7)), "b": {"c": [{"d": list(range(5))}, {"d": [1]}, {"d": []}, {"d": [9, 9]}]}, "e": [1, 2]}
    cut, noted = module.truncate_json(body)
    assert cut["a"] == [0, 1, 2]
    assert cut["e"] == [1, 2]
    assert len(cut["b"]["c"]) == 3
    assert cut["b"]["c"][0]["d"] == [0, 1, 2]
    assert noted == {"/a": 7, "/b/c": 4, "/b/c/0/d": 5}
    # The input is not changed.
    assert len(body["a"]) == 7


def test_truncation_in_the_run_matches_a_fresh_request(gallery):
    """Kills: a stored list of 3 whose noted length is not the real one."""
    fresh = gallery["fresh"]
    assert fresh, "no truncated example in the run"
    for pointer, original in fresh["truncated"].items():
        node = fresh["fresh_body"]
        stored = fresh["stored"]
        for part in pointer.lstrip("/").split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            node = node[int(part)] if isinstance(node, list) else node[part]
            stored = stored[int(part)] if isinstance(stored, list) else stored[part]
        assert len(node) == original
        assert len(stored) == 3


def test_variants_and_refusals_are_recorded(gallery):
    """Kills: no include_reference or curated variant; the fixed refusals missing."""
    examples = all_examples(gallery["examples"])
    template = f"{SCI}/species-entries/{{species_entry_id}}/thermo"
    mine = [e for e in examples if e["path_template"] == template]
    variants = {e["variant"] for e in mine}
    assert {None, "include_reference", "profile_curated"} <= variants, variants
    reference = next(e for e in mine if e["variant"] == "include_reference")
    assert reference["query"]["include_reference"] is True or reference["query"]["include_reference"] == "true"
    # Every route that declares include_reference has the variant (unless it never answered 200).
    by_route: dict[tuple[str, str], set] = {}
    for example in examples:
        by_route.setdefault((example["method"], example["path_template"]), set()).add(example["variant"])
    openapi = json.loads(GOLDEN_OPENAPI.read_text())
    missing = []
    for (method, template), seen in by_route.items():
        op = openapi["paths"].get(template, {}).get(method.lower())
        if not op or template.startswith("/api/v1/applied"):
            continue
        declares = any(p["name"] == "include_reference" for p in op.get("parameters", []))
        base_ok = any(e["status"] == 200 for e in examples if (e["method"], e["path_template"], e["variant"]) == (method, template, None))
        if declares and base_ok and "include_reference" not in seen:
            missing.append((method, template))
    assert not missing, missing

    refusals = {e["refusal"]: e for e in sections_of(gallery["examples"])["Refusals"]}
    assert refusals["unknown_ref"]["status"] == 404
    assert refusals["unknown_query_key"]["status"] == 422
    assert refusals["unknown_query_key"]["response_body"]["code"] == "unknown_query_parameter"
    assert refusals["export_reference_ref"]["status"] == 422
    assert refusals["export_reference_ref"]["response_body"]["code"] == "export_ref_reference_tier"
    assert "export_no_target" in refusals
    assert refusals["export_ambiguous"]["response_body"]["code"] == "export_selection_ambiguous"


def test_exports_are_written_as_files(gallery):
    """Kills: an export body stored inline, or a zip left packed."""
    out = gallery["out"]
    files = sorted(p.relative_to(out / "files").as_posix() for p in (out / "files").rglob("*") if p.is_file())
    assert any(name.endswith(".ndjson") for name in files), files
    assert any(name.endswith("/manifest.json") for name in files), files
    assert any(name.endswith("chem.inp") for name in files), files
    exports = sections_of(gallery["examples"])["Exports"]
    with_files = [e for e in exports if e.get("files")]
    assert with_files
    for example in with_files:
        for name in example["files"]:
            assert (out / "files" / name).is_file(), name
            assert ".." not in Path(name).parts


# ---------------------------------------------------------------------------
# Empty instance, timeouts, key, exit codes
# ---------------------------------------------------------------------------


def test_an_empty_instance_writes_coverage_that_says_so(client, tmp_path):
    module = load_script()
    result = module.run_gallery(client, tmp_path, openapi=client.app.openapi(), delay=0, sleep=lambda _s: None)
    examples = json.loads((tmp_path / "examples.json").read_text())
    coverage = (tmp_path / "coverage.md").read_text()
    assert result.examples is not None
    assert "no species with several thermo records in this instance" in coverage
    assert "no network in this instance" in coverage
    assert examples["subjects"]["network"] is None
    assert [section["name"] for section in examples["sections"]] == SECTIONS


def test_a_timeout_is_recorded_and_the_run_continues(client, tmp_path):
    class Slow:
        def request(self, method, url, **kwargs):
            if url.split("?", 1)[0] == f"{SCI}/species/browse":
                raise httpx.ReadTimeout("slow")
            return client.request(method, url, **kwargs)

    module = load_script()
    module.run_gallery(Slow(), tmp_path, openapi=client.app.openapi(), delay=0, sleep=lambda _s: None)
    examples = all_examples(json.loads((tmp_path / "examples.json").read_text()))
    slow = [e for e in examples if e["path_template"] == f"{SCI}/species/browse"]
    assert slow and all(e["status"] == "timeout" for e in slow)
    later = [e for e in examples if e["path_template"] == f"{SCI}/reactions/browse"]
    assert later and later[0]["status"] == 200
    coverage = json.loads((tmp_path / "examples.json").read_text())["coverage"]
    assert any(c["reason_code"] == "timeout" and c["path"] == f"{SCI}/species/browse" for c in coverage)


def test_a_429_is_retried_after_retry_after_at_most_twice(client, tmp_path):
    seen = {"count": 0}
    sleeps: list[float] = []

    class Limited:
        def request(self, method, url, **kwargs):
            if url.split("?", 1)[0] == f"{SCI}/species/browse":
                seen["count"] += 1
                return httpx.Response(429, headers={"Retry-After": "3"}, json={}, request=httpx.Request(method, "http://x"))
            return client.request(method, url, **kwargs)

    module = load_script()
    module.run_gallery(Limited(), tmp_path, openapi=client.app.openapi(), delay=0, sleep=sleeps.append)
    examples = all_examples(json.loads((tmp_path / "examples.json").read_text()))
    browse = [e for e in examples if e["path_template"] == f"{SCI}/species/browse" and e["variant"] is None]
    assert browse and browse[0]["status"] == 429
    assert 3.0 in sleeps
    assert seen["count"] % 3 == 0 and seen["count"] >= 3


def test_a_429_gets_exactly_two_retries_and_a_capped_wait():
    class Always429:
        def __init__(self, retry_after):
            self.calls = 0
            self.retry_after = retry_after

        def request(self, method, url, **kwargs):
            self.calls += 1
            return httpx.Response(429, headers={"Retry-After": self.retry_after}, json={}, request=httpx.Request(method, "http://x"))

    module = load_script()
    sleeps: list[float] = []
    stub = Always429("3")
    reply = module.Runner(stub, delay=0, timeout=1, sleep=sleeps.append).call("GET", "/x")
    assert (reply.status, stub.calls, sleeps) == (429, 3, [3.0, 3.0])
    sleeps.clear()
    module.Runner(Always429("9999"), delay=0, timeout=1, sleep=sleeps.append).call("GET", "/x")
    assert sleeps == [60.0, 60.0]


def test_the_api_key_never_reaches_output(client, tmp_path, monkeypatch, capsys):
    from tests.conftest import _TEST_API_KEY

    module = load_script()
    monkeypatch.setenv("TCKDB_API_KEY", _TEST_API_KEY)
    openapi_file = tmp_path / "openapi.json"
    openapi_file.write_text(json.dumps(client.app.openapi()))
    out = tmp_path / "out"
    code = module.main(
        ["--base-url", "http://testserver", "--out", str(out), "--openapi-file", str(openapi_file), "--delay", "0"],
        client=client,
    )
    assert code == 0
    captured = capsys.readouterr()
    assert _TEST_API_KEY not in captured.out + captured.err
    for path in out.rglob("*"):
        if path.is_file():
            assert _TEST_API_KEY.encode() not in path.read_bytes(), path
    assert captured.out.strip(), "a short summary is printed"


def test_exit_code_is_2_without_an_openapi_document(client, tmp_path, capsys):
    module = load_script()

    class NoOpenapi:
        def request(self, method, url, **kwargs):
            if url.split("?", 1)[0] == "/openapi.json":
                return httpx.Response(404, json={}, request=httpx.Request(method, "http://x" + url))
            return client.request(method, url, **kwargs)

    code = module.main(["--base-url", "http://testserver", "--out", str(tmp_path / "a"), "--delay", "0"], client=NoOpenapi())
    assert code == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1

    openapi_file = tmp_path / "openapi.json"
    openapi_file.write_text(GOLDEN_OPENAPI.read_text())
    code = module.main(
        ["--base-url", "http://testserver", "--out", str(tmp_path / "b"), "--openapi-file", str(openapi_file), "--delay", "0"],
        client=NoOpenapi(),
    )
    assert code == 0


# ---------------------------------------------------------------------------
# Static properties of the script
# ---------------------------------------------------------------------------


def test_the_script_imports_only_stdlib_and_httpx():
    tree = ast.parse(SCRIPT.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative imports"
            names.add((node.module or "").split(".")[0])
    assert names
    assert all(name in sys.stdlib_module_names or name == "httpx" for name in names), names


def test_ref_prefixes_match_the_app():
    from app.services.public_refs import PREFIXES

    module = load_script()
    expected = {
        "species": "Species",
        "species_entry": "SpeciesEntry",
        "reaction": "ChemReaction",
        "reaction_entry": "ReactionEntry",
        "transition_state": "TransitionState",
        "transition_state_entry": "TransitionStateEntry",
        "network": "Network",
        "network_solve": "NetworkSolve",
        "network_kinetics": "NetworkKinetics",
        "calculation": "Calculation",
        "statmech": "Statmech",
        "transport": "Transport",
        "thermo": "Thermo",
        "kinetics": "Kinetics",
        "conformer_group": "ConformerGroup",
        "conformer_observation": "ConformerObservation",
        "level_of_theory": "LevelOfTheory",
        "literature": "Literature",
        "energy_correction_scheme": "EnergyCorrectionScheme",
        "frequency_scale_factor": "FrequencyScaleFactor",
        "composite_scheme": "CompositeScheme",
        "geometry": "Geometry",
        "release": "DatasetRelease",
    }
    assert dict(module.KIND_PREFIX) == {kind: PREFIXES[model] for kind, model in expected.items()}
    assert set(module.REF_PREFIXES) == set(module.KIND_PREFIX.values())


def test_the_script_never_writes_the_key_or_request_headers():
    source = SCRIPT.read_text()
    assert "TCKDB_API_KEY" in source
    assert source.count("X-API-Key") == 1

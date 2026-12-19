"""``scripts/dev/example_gallery.py`` records one example per read route and makes no write.

The script is driven in process with the FastAPI TestClient over the curated sweep world plus the export reference
world. Every call goes through :class:`RecordingClient`, which forwards a request only when it passes this file's OWN
read predicate (independent of the script's allowlist), so a script that tried a write would be seen and blocked.

The populated run is expensive (a large world, several hundred requests), so it is made once per process by
:func:`populated` and read by the tests that need it; everything it needs from the database is captured in that run.
"""

from __future__ import annotations

import ast
import fnmatch
import importlib.util
import io
import itertools
import json
import math
import re
import sys
import zipfile
from dataclasses import dataclass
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
        self.asked: list[tuple[str, str, dict]] = []
        self.blocked: list[tuple[str, str]] = []

    def request(self, method, url, **kwargs):
        path = url.split("?", 1)[0]
        self.calls.append((method, path))
        self.asked.append((method, path, dict(kwargs.get("params") or {})))
        if not is_read_request(method, path):
            self.blocked.append((method, path))
            return httpx.Response(599, json={"detail": "blocked by the test"}, request=httpx.Request(method, "http://x" + path))
        return self.inner.request(method, url, **kwargs)


def golden_openapi() -> dict:
    return json.loads(GOLDEN_OPENAPI.read_text())


def mkref(prefix: str, seed: str = "a") -> str:
    return f"{prefix}_{seed * 26}"


@dataclass
class Raw:
    """A non-JSON answer."""

    content: bytes
    content_type: str


@dataclass
class Fail:
    """An answer with a status other than 200."""

    status: int
    body: object


@dataclass
class Call:
    method: str
    path: str
    params: dict | None
    body: object


class StubClient:
    """An instance that answers the routes it is given with 200 and everything else with 404; no database."""

    def __init__(self, routes: dict):
        self.routes = list(routes.items())
        self.calls: list[Call] = []

    def request(self, method, url, params=None, json=None, timeout=None):
        path = url.split("?", 1)[0]
        self.calls.append(Call(method, path, params, json))
        request = httpx.Request(method, "http://stub" + path)
        for (verb, pattern), answer in self.routes:
            if verb == method and fnmatch.fnmatchcase(path, pattern):
                answer = answer(params, json) if callable(answer) else answer
                if isinstance(answer, Fail):
                    return httpx.Response(answer.status, json=answer.body, request=request)
                if isinstance(answer, Raw):
                    return httpx.Response(200, content=answer.content, headers={"content-type": answer.content_type}, request=request)
                return httpx.Response(200, json=answer, request=request)
        return httpx.Response(404, json={"code": "resource_not_found", "detail": "none", "context": {}}, request=request)

    def posts(self, suffix: str) -> list[Call]:
        return [c for c in self.calls if c.method == "POST" and c.path.endswith(suffix)]

    def gets(self, suffix: str) -> list[Call]:
        return [c for c in self.calls if c.method == "GET" and c.path.endswith(suffix)]


def run_stub(routes: dict, out_dir, **kwargs):
    stub = StubClient(routes)
    module = load_script()
    kwargs.setdefault("post_delay", 0)
    kwargs.setdefault("openapi", golden_openapi())
    result = module.run_gallery(stub, out_dir, delay=0, sleep=lambda _s: None, **kwargs)
    return stub, module, result


SPE_A, SPE_B = mkref("spe", "a"), mkref("spe", "b")


def thermo_world(b_target: dict | None = None) -> dict:
    """Entry A has two thermo records stating a target on a conformer group; entry B has three, stating ``b_target``."""
    a_target = {"kind": "single_conformer", "conformer_group_ref": mkref("cg", "a")}
    return {
        ("POST", f"{SCI}/species-entries/*/thermo/select"): {},
        ("GET", f"{SCI}/species/browse"): {
            "records": [
                {
                    "species_ref": mkref("spc"),
                    "canonical_smiles": "C",
                    "charge": 0,
                    "multiplicity": 1,
                    "entries": [
                        {"species_entry_ref": ref, "availability": {"has_thermo": True}} for ref in (SPE_A, SPE_B)
                    ],
                }
            ],
            "reference_entries": [],
        },
        ("GET", f"{SCI}/species-entries/{SPE_A}/thermo"): {
            "records": [
                {"thermo_ref": mkref("thm", "a"), "thermodynamic_target": a_target},
                {"thermo_ref": mkref("thm", "b"), "thermodynamic_target": a_target},
            ],
            "reference_records": [{"thermo_ref": mkref("thm", "r")}],
        },
        ("GET", f"{SCI}/species-entries/{SPE_B}/thermo"): {
            "records": [{"thermo_ref": mkref("thm", c), "thermodynamic_target": b_target} for c in "cde"],
            "reference_records": [],
        },
    }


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

    from app.db.models.calculation import Calculation, CalculationArtifact, CalculationWavefunctionDiagnostic
    from app.db.models.dataset_release import DatasetRelease
    from app.db.models.kinetics import Kinetics
    from app.db.models.network import Network
    from app.db.models.network_pdep import NetworkSolve
    from app.db.models.reaction import ReactionEntry
    from app.db.models.record_source_task import RecordSourceTask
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
        "record_source_tasks": RecordSourceTask,
        "network": Network,
        "network_solve": NetworkSolve,
        "calculation_with_artifacts": CalculationArtifact,
        "calculation": Calculation,
        "calculation_wavefunction_diagnostic": CalculationWavefunctionDiagnostic,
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


def add_conformers_with_energies(db_session) -> dict[str, str]:
    """An approved species entry whose two conformer groups have a declared energy at a level no other entry uses."""
    from tests.api.scientific.test_api_relative_conformer_energies import conformer
    from tests.services.scientific_read._factories import make_lot
    from tests.services.structure_selection._support import make_world

    world = make_world(db_session)
    level = make_lot(db_session, method="ccsd(t)", basis="cc-pvtz")
    reference, _ = conformer(world, -76.400, approve=True, lot=level)
    conformer(world, -76.401, approve=True, lot=level)
    world.settle()
    return {"species_entry": world.entry.public_ref, "level": level.public_ref, "reference": reference.public_ref}


def populated(client, db_session, login_as, _api_curator_user, tmp_path_factory) -> dict:
    """Build the world, run the gallery once as a curator, and keep everything the tests read."""
    if _POPULATED:
        return _POPULATED
    world = build_sweep_world(db_session)
    give_writable_thermo(db_session, world)
    export_world.build_world(db_session)
    add_entry_with_no_target(db_session)
    energy_world = add_conformers_with_energies(db_session)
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
        asked=recorder.asked,
        examples=examples_json,
        coverage_md=(out / "coverage.md").read_text(),
        counts=_row_counts(db_session),
        energy_world=energy_world,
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


def test_every_scientific_post_is_classed_in_exactly_one_set(client):
    """A new scientific POST fails this until someone puts it in READ_ONLY_POSTS or UNCALLED_SCIENTIFIC_POSTS."""
    module = load_script()
    openapi = client.app.openapi()
    scientific_posts = {
        path for path, ops in openapi["paths"].items() if "scientific" in ops.get("post", {}).get("tags", [])
    }
    assert scientific_posts
    reads, uncalled = set(module.READ_ONLY_POSTS), set(module.UNCALLED_SCIENTIFIC_POSTS)
    assert not reads & uncalled, "a POST is either read or uncalled, not both"
    assert reads | uncalled == scientific_posts, {
        "unclassified": sorted(scientific_posts - reads - uncalled),
        "not in the app": sorted((reads | uncalled) - scientific_posts),
    }
    for path in reads | uncalled:
        assert "post" in openapi["paths"][path]
    # The classifier sends only the reads, and a POST outside both sets is a write.
    for path, ops in openapi["paths"].items():
        if "post" in ops:
            assert module.is_read_only_post("POST", path, ops["post"]) is (path in reads), path
            assert module.classify("POST", path, ops["post"]) == ("read" if path in reads else "write"), path


def test_a_scientific_post_outside_both_sets_is_a_write_and_never_called(tmp_path):
    """Kills: a new writing POST being sent because it carries the scientific tag, refusal examples included."""
    module = load_script()
    openapi = golden_openapi()
    path = f"{SCI}/export/chemkin"
    module.READ_ONLY_POSTS = module.READ_ONLY_POSTS - {path}
    assert module.classify("POST", path, openapi["paths"][path]["post"]) == "write"
    stub = StubClient(thermo_world())
    module.run_gallery(stub, tmp_path, openapi=openapi, delay=0, sleep=lambda _s: None)
    assert not [call for call in stub.calls if call.path == path], "the refusals must obey the classification too"
    unmutated = StubClient(thermo_world())
    load_script().run_gallery(unmutated, tmp_path / "again", openapi=openapi, delay=0, sleep=lambda _s: None)
    assert [call for call in unmutated.calls if call.path == path], "the world does reach the export when it is a read"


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
    # Every route that declares include_reference was asked for it; a route without the variant answered as its default.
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
    asked = {(method, path) for method, path, query in gallery["asked"] if query.get("include_reference") in (True, "true")}
    unasked = [
        (method, template)
        for method, template in missing
        if not any(m == method and re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path) for m, path in asked)
    ]
    assert not unasked, unasked
    assert len(missing) <= gallery["examples"]["meta"]["identical_variants_dropped"], missing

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
# Request inputs come from what the instance holds
# ---------------------------------------------------------------------------


def reaction_world(coverage_records: list) -> dict:
    return {
        ("GET", f"{SCI}/reactions/browse"): {
            "records": [
                {
                    "reaction_entry_ref": mkref("rxe"),
                    "reaction_ref": mkref("rxn"),
                    "availability": {"has_kinetics": True},
                    "reactants": [{"participant_index": 0, "species_entry_ref": mkref("spe", "r"), "smiles": "C"}],
                    "products": [{"participant_index": 0, "species_entry_ref": mkref("spe", "p"), "smiles": "CC"}],
                }
            ]
        },
        ("GET", f"{SCI}/reaction-entries/*/kinetics"): {"records": coverage_records},
        ("POST", f"{SCI}/reaction-entries/*/kinetics/select"): {},
    }


def test_the_kinetics_select_window_lies_inside_the_records_stated_range(tmp_path):
    """Kills: a window that is never read (a fixed 500 to 1500 K) and so asks outside a record that covers 1200 to 1800 K."""
    records = [
        {"temperature_coverage": None},
        {"temperature_coverage": {"record_min_k": 1200.0, "record_max_k": 1800.0, "covers_requested_range": True}},
    ]
    stub, _, _ = run_stub(reaction_world(records), tmp_path)
    selects = stub.posts("/kinetics/select")
    assert selects
    for select in selects:
        low, high = select.body["temperature_min_k"], select.body["temperature_max_k"]
        assert 1200.0 < low < high < 1800.0
        assert (low, high) != (500.0, 1500.0)


def test_a_kinetics_record_with_no_stated_range_is_skipped_not_guessed(tmp_path):
    stub, _, result = run_stub(reaction_world([{"temperature_coverage": {"record_min_k": None, "record_max_k": None}}]), tmp_path)
    assert not stub.posts("/kinetics/select")
    skipped = [c for c in result.coverage if "/reaction-entries/" in c["path"] and c["path"].endswith("/kinetics/select")]
    assert skipped and "no temperature range" in skipped[0]["reason"]


FIT = {"tmin_k": 1500.0, "tmax_k": 2500.0, "pmin_bar": 5.0, "pmax_bar": 50.0}


def network_world(fits: list[dict]) -> dict:
    network = mkref("net")
    return {
        ("GET", f"{SCI}/networks/browse"): {"records": [{"network": {"network_ref": network}, "evidence_summary": {"solve_count": 1}}]},
        ("GET", f"{SCI}/network-kinetics/search"): {
            "records": [{"network_kinetics": {"network_kinetics_ref": mkref("nkin", c), **fit}} for c, fit in zip("abc", fits, strict=False)]
        },
        ("GET", f"{SCI}/network-kinetics/*/evaluate"): {"points": []},
        ("POST", f"{SCI}/networks/*/kinetics/evaluate"): {"fits": []},
    }


def test_network_evaluate_points_lie_inside_a_fit_that_does_not_cover_one_bar_or_1000_k(tmp_path):
    """Kills: a fixed 1000 K, 1 bar point, which a fit valid only from 1500 K and 5 bar answers out of range."""
    stub, _, _ = run_stub(network_world([FIT]), tmp_path)
    gets, posts = stub.gets("/evaluate"), stub.posts("/kinetics/evaluate")
    assert gets and posts
    expected = (2000.0, math.sqrt(5.0 * 50.0))
    points = [(call.params["temperature_k"], call.params["pressure_bar"]) for call in gets]
    points += [(call.body["temperature_k"][0], call.body["pressure_bar"][0]) for call in posts]
    for t, p in points:
        assert (t, p) == pytest.approx(expected)
        assert FIT["tmin_k"] <= t <= FIT["tmax_k"] and FIT["pmin_bar"] <= p <= FIT["pmax_bar"]


def test_a_network_evaluation_point_is_inside_every_fit_when_they_share_one(tmp_path):
    other = {"tmin_k": 1800.0, "tmax_k": 3000.0, "pmin_bar": 20.0, "pmax_bar": 200.0}
    stub, _, _ = run_stub(network_world([FIT, other]), tmp_path)
    posts = stub.posts("/kinetics/evaluate")
    assert posts
    for post in posts:
        t, p = post.body["temperature_k"][0], post.body["pressure_bar"][0]
        for fit in (FIT, other):
            assert fit["tmin_k"] <= t <= fit["tmax_k"] and fit["pmin_bar"] <= p <= fit["pmax_bar"]


def test_a_network_with_no_readable_fit_range_is_skipped_not_evaluated_at_a_guess(tmp_path):
    stub, _, result = run_stub(network_world([{"tmin_k": None, "tmax_k": None, "pmin_bar": None, "pmax_bar": None}]), tmp_path)
    assert not stub.posts("/kinetics/evaluate")
    assert any(c["path"].endswith("/kinetics/evaluate") and c["reason_code"] == "no_subject" for c in result.coverage)


@pytest.mark.parametrize(
    "own_target, expected",
    [
        (None, {"kind": "equilibrium_ensemble"}),
        ({"kind": "single_conformer", "conformer_group_ref": mkref("cg", "b")}, {"kind": "single_conformer", "conformer_group_ref": mkref("cg", "b")}),
    ],
)
def test_the_thermo_target_comes_from_the_entry_it_is_sent_with(tmp_path, own_target, expected):
    """Kills: entry B (the one with most records) being sent entry A's conformer group, which A's thermo stated."""
    stub, _, _ = run_stub(thermo_world(own_target), tmp_path)
    selects = stub.posts("/thermo/select")
    assert selects
    for select in selects:
        assert SPE_B in select.path
        assert select.body == {"target": expected}


def test_relative_energies_use_a_level_where_the_reference_has_an_energy(gallery):
    """Kills: the first level seen anywhere in the run, which the reference conformer has no energy at."""
    subject = gallery["energy_world"]
    mine = [
        e
        for e in all_examples(gallery["examples"])
        if "/conformers/relative-energies" in e["path_template"] and e["variant"] is None and e["section"] != "Refusals"
    ]
    assert len(mine) == 4
    for example in mine:
        assert example["status"] == 200, example["path"]
        assert subject["species_entry"] in example["path"]
        body = example["request_body"]
        assert body["reference_conformer_ref"]
        levels = [body["level"]] if "level" in body else [body["candidate"]["level"], body["reference"]["level"]]
        assert {lot["level_of_theory_ref"] for lot in levels} == {subject["level"]}
    plain = next(e for e in mine if e["path_template"].endswith("/relative-energies"))
    out = plain["response_body"]
    assert out["outcome"] == "relative_energies"
    values = [m["relative_energy_kj_mol"] for m in out["members"] if m["status"] in {"present", "reference"}]
    assert len(values) == 2 and all(isinstance(v, float) for v in values)
    assert any(v != 0.0 for v in values)
    compare = next(e for e in mine if e["path_template"].endswith("/relative-energies/compare"))
    assert compare["response_body"]["outcome"] == "compared"


def test_calculation_sub_results_are_asked_of_a_calculation_that_holds_one(gallery):
    """Kills: every sub-result read taking the first harvested calculation id and so answering 404."""
    template = "/api/v1/calculations/{calculation_id}/"
    examples = [e for e in all_examples(gallery["examples"]) if e["path_template"].startswith(template) and e["variant"] is None]
    by_route = {e["path_template"][len(template):]: e for e in examples}
    holds = ("sp-result", "freq-result", "hessian", "scan-result", "irc-result", "path-search-result", "geometry-validation")
    for name in holds:
        assert by_route[name]["status"] == 200, (name, by_route[name]["path"])
    assert by_route["sp-result"]["subject"]["calculation_id"] != "1"
    assert len({by_route[name]["subject"]["calculation_id"] for name in holds}) > 1
    # No calculation holds a wavefunction diagnostic: nothing is asked, and coverage says how many were checked.
    assert gallery["counts"]["calculation_wavefunction_diagnostic"] == 0
    assert "wavefunction-diagnostic" not in by_route
    entry = next(c for c in gallery["examples"]["coverage"] if c["path"].endswith("/wavefunction-diagnostic") and c["path"].startswith("/api/v1/calculations"))
    assert entry["reason_code"] == "no_holder_found"
    assert re.search(r"none of the [1-9]\d* calculations", entry["reason"])
    assert "in this instance" not in entry["reason"]
    assert entry["reason"] in gallery["coverage_md"]
    for name in holds:
        assert not any(c["path"].endswith("/" + name) and c["path"].startswith("/api/v1/calculations") for c in gallery["examples"]["coverage"])
    # The search hides integer ids, so a subject was found by reading calculations by id, not by trying the oldest ids.
    read = {int(path.rsplit("/", 1)[1]) for method, path in gallery["recorder"].calls if method == "GET" and re.fullmatch(rf"{re.escape(SCI)}/calculations/\d+", path)}
    for name in holds:
        assert int(by_route[name]["subject"]["calculation_id"]) in read, name


CALC_SEARCH = f"{SCI}/calculations/search"
SECTION_FLAGS = (
    "has_results",
    "has_hessian",
    "has_wavefunction_diagnostic",
    "has_spin_diagnostic",
    "has_geometry_validation",
    "has_scf_stability",
    "has_scan",
    "has_irc",
    "has_path_search",
)


def calc_ref(calculation_id: int) -> str:
    return f"calc_{calculation_id:026d}"


def search_row(calculation_id: int, kind: str, **flags: bool) -> dict:
    """A calculation as the scientific reads show it by default: a ref and sections, never the integer id."""
    return {
        "calculation": {"calculation_ref": calc_ref(calculation_id), "type": kind},
        "available_sections": {**dict.fromkeys(SECTION_FLAGS, False), **flags},
    }


def row_id(row: dict) -> int:
    return int(row["calculation"]["calculation_ref"][len("calc_") :])


def calculation_world(rows: dict[str, list[dict]], pages: list[tuple[str, int]], answers: dict | None = None) -> dict:
    """An instance whose scientific reads hide integer ids.

    The search pages each type newest first, the legacy list gives ids oldest first, and the detail read by integer id
    gives a calculation's ref and sections.
    """

    def search(params, _body):
        kind, offset, limit = params["calculation_type"], int(params.get("offset", 0)), int(params.get("limit", 50))
        pages.append((kind, offset))
        mine = sorted(rows.get(kind, []), key=lambda row: -row_id(row))
        page = mine[offset : offset + limit]
        return {
            "records": page,
            "pagination": {"offset": offset, "limit": limit, "returned": len(page), "total": len(mine), "mode": "offset"},
        }

    def legacy(params, _body):
        ids = sorted(row_id(row) for row in rows.get((params or {}).get("type"), []))
        skip, limit = int(params.get("skip", 0)), int(params.get("limit", 50))
        return {"items": [{"id": i} for i in ids[skip : skip + limit]], "total": len(ids), "skip": skip, "limit": limit}

    details = {("GET", f"{SCI}/calculations/{row_id(row)}"): {"record": row} for kind_rows in rows.values() for row in kind_rows}
    return {("GET", CALC_SEARCH): search, ("GET", "/api/v1/calculations"): legacy, **details, **(answers or {})}


def recorded(result, template: str) -> list[dict]:
    return [e for e in result.examples if e["path_template"] == template and e["variant"] is None]


def detail_reads(stub) -> list[int]:
    return [int(c.path.rsplit("/", 1)[1]) for c in stub.calls if re.fullmatch(rf"{re.escape(SCI)}/calculations/\d+", c.path)]


def test_a_sub_result_is_asked_of_a_calculation_whose_sections_say_it_holds_one(tmp_path):
    """Kills: sub-result reads asked only of the ten oldest calculations of a type, which hold nothing."""
    rows = {
        "freq": [search_row(i, "freq", has_hessian=i == 115, has_results=i == 150) for i in range(101, 171)],
        "sp": [search_row(i, "sp", has_wavefunction_diagnostic=i == 212) for i in range(201, 271)],
        "opt": [search_row(301, "opt", has_hessian=True)],
    }
    pages: list[tuple[str, int]] = []
    answers = {("GET", f"/api/v1/calculations/{i}/{name}"): {"id": i} for i, name in ((115, "hessian"), (212, "wavefunction-diagnostic"), (150, "freq-result"), (150, "sp-result"))}
    stub, _, result = run_stub(calculation_world(rows, pages, answers), tmp_path)
    for name, expected in (("hessian", "115"), ("wavefunction-diagnostic", "212"), ("freq-result", "150")):
        (example,) = recorded(result, f"/api/v1/calculations/{{calculation_id}}/{name}")
        assert (example["status"], example["subject"]["calculation_id"]) == (200, expected), name
    assert not ({115, 212} & (set(range(101, 111)) | set(range(201, 211)))), "the holders are past the ten oldest of their type"
    assert {c.path for c in stub.gets("/hessian")} == {"/api/v1/calculations/115/hessian"}, "the opt calculation is searched after freq"
    assert not stub.gets("/sp-result"), "has_results is read only on a calculation of the route's own type"
    assert skipped(result, "/sp-result", "GET", "/api/v1/calculations")[0]["reason_code"] == "no_holder_found"
    assert {115, 150, 212} <= set(detail_reads(stub)), "the subjects come from reading calculations by id"
    reads = detail_reads(stub)
    assert len(reads) == len(set(reads)), "no calculation is read twice"
    assert len(pages) == len(set(pages)), "no search page is requested twice"


def test_a_scientific_irc_read_is_asked_of_a_calculation_with_has_irc(tmp_path):
    """Kills: the scientific irc read made once, on the calculation the artifact search happened to name."""
    rows = {"irc": [search_row(401, "irc", has_irc=True), search_row(402, "irc", has_irc=True), search_row(403, "irc")]}
    answers = {
        ("GET", f"{SCI}/artifacts/search"): {"records": [{"calculation": {"calculation_ref": calc_ref(1)}, "artifact": {"sha256": "a" * 64}}]},
        ("GET", f"{SCI}/calculations/{calc_ref(401)}/irc"): {"records": []},
    }
    stub, _, result = run_stub(calculation_world(rows, [], answers), tmp_path)
    (example,) = recorded(result, f"{SCI}/calculations/{{calculation_ref_or_id}}/irc")
    assert (example["status"], example["subject"]["calculation_ref_or_id"]) == (200, calc_ref(401))
    asked = list(dict.fromkeys(c.path.split("/")[-2] for c in stub.gets("/irc")))
    assert asked == [calc_ref(402), calc_ref(401)], "the newest holder is tried first and the next one after its 404"


@pytest.mark.parametrize(
    ("count", "pages_allowed", "expected"),
    [
        (120, 2, "none of the 100 calculations examined has wavefunction diagnostic among its available sections; it stopped at its limit of 2 pages of 50"),
        (30, 20, "none of the 30 calculations listed has wavefunction diagnostic among its available sections"),
    ],
)
def test_no_holder_within_the_budget_names_the_count_checked(tmp_path, count, pages_allowed, expected):
    """Kills: a coverage reason that claims the instance holds none when only some calculations were checked."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, count + 1)]}
    stub, _, result = run_stub(calculation_world(rows, []), tmp_path, max_calc_pages=pages_allowed)
    (entry,) = skipped(result, "/wavefunction-diagnostic", "GET", "/api/v1/calculations")
    assert entry["reason_code"] == "no_holder_found"
    assert entry["reason"] == expected
    assert "in this instance" not in entry["reason"]
    assert entry["reason"] in (tmp_path / "coverage.md").read_text()
    assert not stub.gets("/wavefunction-diagnostic")
    assert len(detail_reads(stub)) == min(count, 50 * pages_allowed), "each calculation is read once, newest first"


def test_a_result_route_names_the_type_it_looked_at(tmp_path):
    """Kills: a reason that says no calculation holds a result when only the route's own type was looked at."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 31)], "freq": [search_row(150, "freq", has_results=True)]}
    _, _, result = run_stub(calculation_world(rows, []), tmp_path)
    (entry,) = skipped(result, "/sp-result", "GET", "/api/v1/calculations")
    assert entry["reason"] == "none of the 30 sp calculations listed has results among its available sections"


def test_a_route_that_answers_for_a_calculation_with_nothing_keeps_its_first_candidate(tmp_path):
    """Kills: the scf-stability route skipped as having no holder, when it answers 200 with a not-checked status."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 31)]}
    answers = {("GET", "/api/v1/calculations/*/scf-stability"): {"status": "not_checked"}}
    _, _, result = run_stub(calculation_world(rows, [], answers), tmp_path)
    assert not skipped(result, "/scf-stability", "GET", "/api/v1/calculations")
    (example,) = recorded(result, "/api/v1/calculations/{calculation_id}/scf-stability")
    assert example["status"] == 200


SCF_STABILITY = "/api/v1/calculations/{calculation_id}/scf-stability"
NOT_CHECKED = {"calculation_id": 1, "status": "not_checked", "lowest_eigenvalue": None}


def test_an_always_answered_route_with_no_holder_says_how_many_were_checked(tmp_path):
    """Kills: a not-checked answer shown with nothing to say that no calculation holds a result."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 31)]}
    answers = {("GET", "/api/v1/calculations/*/scf-stability"): NOT_CHECKED}
    _, _, result = run_stub(calculation_world(rows, [], answers), tmp_path)
    (example,) = recorded(result, SCF_STABILITY)
    assert example["status"] == 200
    assert example["note"].startswith("None of the 30 calculations on this instance has SCF stability among its available sections")
    assert example["note"].endswith("(status not_checked).")
    stored = [e for section in json.loads((tmp_path / "examples.json").read_text())["sections"] for e in section["examples"]]
    assert [e["note"] for e in stored if e["path_template"] == SCF_STABILITY and e["variant"] is None] == [example["note"]]


def test_the_note_is_built_from_cached_searches_and_asks_for_nothing_more(tmp_path):
    """Kills: a note that makes its own requests, so the request count of a run changes."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 31)]}
    answers = {("GET", "/api/v1/calculations/*/scf-stability"): NOT_CHECKED}
    stub, _, result = run_stub(calculation_world(rows, [], answers), tmp_path)
    reads = detail_reads(stub)
    assert len(reads) == len(set(reads)), "no calculation is read twice"
    assert result.meta["request_count"] == len(stub.calls)


def test_a_search_that_stopped_at_its_limit_does_not_say_the_instance_holds_none(tmp_path):
    """Kills: a note that claims a whole instance after examining only the pages the budget allowed."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 121)]}
    answers = {("GET", "/api/v1/calculations/*/scf-stability"): NOT_CHECKED}
    _, _, result = run_stub(calculation_world(rows, [], answers), tmp_path, max_calc_pages=2)
    (example,) = recorded(result, SCF_STABILITY)
    assert "100 calculations examined" in example["note"]
    assert "limit of 2 pages of 50" in example["note"]
    assert "on this instance" not in example["note"]
    assert example["note"].endswith("(status not_checked).")


def test_a_calculation_that_holds_the_result_gets_no_note(tmp_path):
    """Kills: a note on an example whose calculation does hold the result."""
    rows = {"sp": [search_row(1, "sp", has_scf_stability=True), search_row(2, "sp")]}
    answers = {("GET", "/api/v1/calculations/1/scf-stability"): {"calculation_id": 1, "status": "stable"}}
    _, _, result = run_stub(calculation_world(rows, [], answers), tmp_path)
    (example,) = recorded(result, SCF_STABILITY)
    assert example["subject"]["calculation_id"] == "1"
    assert "note" not in example


def test_only_a_sub_result_route_without_a_holder_carries_a_note(tmp_path):
    """Kills: a note on an ordinary example."""
    rows = {"sp": [search_row(i, "sp") for i in range(1, 31)]}
    answers = {("GET", "/api/v1/calculations/*/scf-stability"): NOT_CHECKED}
    _, _, result = run_stub({**calculation_world(rows, [], answers), **species_page_world()}, tmp_path)
    assert {e["path_template"] for e in result.examples if "note" in e} == {SCF_STABILITY}
    assert any(e["status"] == 200 for e in result.examples if e["path_template"] != SCF_STABILITY)


@pytest.mark.parametrize("detail", ["missing", "failing"])
def test_without_a_readable_calculation_the_old_probe_runs(tmp_path, detail):
    """Kills: a 404 note that says none of the ids holds a result when only the ids tried were asked."""
    openapi = golden_openapi()
    rows = {"freq": [search_row(i, "freq") for i in range(101, 121)]}
    world = calculation_world(rows, [])
    if detail == "missing":
        del openapi["paths"][f"{SCI}/calculations/{{calculation_ref_or_id}}"]["get"]
    world = {key: answer for key, answer in world.items() if not re.fullmatch(rf"{re.escape(SCI)}/calculations/\d+", key[1])}
    if detail == "failing":
        world[("GET", f"{SCI}/calculations/[0-9]*")] = Fail(500, {"code": "internal_error", "detail": "x", "context": {}})
    stub, _, result = run_stub(world, tmp_path, openapi=openapi)
    (entry,) = skipped(result, "/hessian", "GET", "/api/v1/calculations")
    assert entry["reason_code"] == "non_2xx"
    assert "for each of the 10 ids tried" in entry["reason"] and "none holds one" not in entry["reason"]
    assert len(stub.gets("/hessian")) == 10
    assert (detail == "missing") == (not detail_reads(stub))


RELATIVE = f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies"
NETWORK_MANIFEST = f"{SCI}/networks/{{network_ref}}/kinetics/select/manifest"


def discovery_post_world() -> dict:
    """An instance in which both discovery POSTs (the relative-energies probe, the network selection manifest) are reachable."""
    fit = {"network_kinetics_ref": mkref("nkin"), **FIT}
    world = network_world([FIT])
    world.update(
        {
            ("GET", f"{SCI}/conformers/search"): {
                "records": [
                    {
                        "conformer_group": {"conformer_group_ref": mkref("cg")},
                        "species": {"species_entry_ref": SPE_A},
                        "evidence_summary": {"levels_of_theory": {"sp": [{"level_of_theory_ref": mkref("lot")}]}},
                    }
                ]
            },
            ("GET", f"{SCI}/network-solves/search"): {"records": [{"network_solve": {"network_solve_ref": mkref("nsolve")}}]},
            ("GET", f"{SCI}/network-solves/*"): {
                "record": {
                    "network_solve": {
                        "determinations": [{"channel_key": "assoc", "observable": "product_resolved_coefficient"}],
                        "target": {"partition": {"retained": ["h"]}},
                    },
                    "bath_gas": [{"species_entry_ref": SPE_B}],
                    "kinetics": [fit],
                }
            },
            ("POST", f"{SCI}/species-entries/*/conformers/relative-energies"): {"outcome": "reference_unavailable"},
            ("POST", NETWORK_MANIFEST.replace("{network_ref}", "*")): {},
        }
    )
    return world


@pytest.mark.parametrize(
    "template, suffix",
    [(RELATIVE, "/conformers/relative-energies"), (NETWORK_MANIFEST, "/kinetics/select/manifest")],
)
def test_a_discovery_post_outside_the_read_only_set_is_never_sent(tmp_path, template, suffix):
    """Kills: the two POSTs the script sends from discovery checking only that the route exists."""
    control = StubClient(discovery_post_world())
    load_script().run_gallery(control, tmp_path / "control", openapi=golden_openapi(), delay=0, post_delay=0, sleep=lambda _s: None)
    assert [c for c in control.posts(suffix) if "/networks/" in c.path or "/relative-energies" in c.path], "the world reaches it"

    module = load_script()
    module.READ_ONLY_POSTS = module.READ_ONLY_POSTS - {template}
    stub = StubClient(discovery_post_world())
    module.run_gallery(stub, tmp_path / "mutated", openapi=golden_openapi(), delay=0, post_delay=0, sleep=lambda _s: None)
    sent = [c.path for c in stub.calls if c.method == "POST" and c.path.endswith(suffix)]
    network_manifest = [p for p in sent if "/networks/" in p] if "networks" in template else sent
    assert not network_manifest, network_manifest


# ---------------------------------------------------------------------------
# Subjects an instance holds that the first browse page does not show
# ---------------------------------------------------------------------------
#
# The worlds below copy small fragments of what a real instance answered: a browse page whose first rows carry no
# thermo or kinetics, reference-tier records listed only under their own keys, a solve that declares nothing.


def skipped(result, suffix: str, method: str = "POST", within: str = "") -> list[dict]:
    return [c for c in result.coverage if c["method"] == method and c["path"].endswith(suffix) and within in c["path"]]


TRANSPORT_REF = mkref("trn", "t")


def transport_world() -> dict:
    """Transport that is all reference tier: the default lists are empty and the records sit under their own keys."""
    reference = {
        "transport": {
            "transport_ref": TRANSPORT_REF,
            "scientific_origin": "computed",
            "sigma_angstrom": 3.62,
            "epsilon_over_k_k": 344.72221857636055,
        },
        "tier": "reference",
        "reported_as": "computed",
        "evidence_basis": "none",
    }

    def scientific_search(params, _body):
        shown = (params or {}).get("include_reference") == "true" and (params or {}).get("has_lj_parameters") == "true"
        body = {"records": [], "pagination": {"offset": 0, "limit": 5, "returned": 0, "total": 0, "mode": "offset"}}
        return {**body, "reference_records": [reference]} if shown else body

    def legacy_list(params, _body):
        body = {"items": [], "total": 0, "skip": 0, "limit": 5}
        if (params or {}).get("include_reference") == "true":
            body["reference_items"] = [{"id": 1, "species_entry_id": 1, "sigma_angstrom": 3.62}]
        return body

    return {
        ("GET", f"{SCI}/transport/search"): scientific_search,
        ("GET", f"{SCI}/transport/{TRANSPORT_REF}"): {"record": {"transport": {"transport_ref": TRANSPORT_REF}}},
        ("GET", "/api/v1/transport"): legacy_list,
        ("GET", "/api/v1/transport/1"): {"id": 1},
    }


def test_transport_that_is_all_reference_tier_is_found_through_its_reference_list(tmp_path):
    """Kills: transport discovery that reads only the default lists, which hold nothing when every record is reference tier."""
    stub, _, result = run_stub(transport_world(), tmp_path)
    assert result.subjects["transport"]["ref"] == TRANSPORT_REF
    assert stub.gets(f"/transport/{TRANSPORT_REF}"), "the scientific detail read is asked about the found record"
    assert stub.gets("/api/v1/transport/1"), "the legacy detail read is asked about an id the reference list named"
    assert not [c for c in result.coverage if c["reason_code"] == "no_subject" and c.get("kind") == "transport"]


def test_a_variant_that_is_refused_does_not_change_why_a_detail_route_is_skipped(tmp_path):
    """Kills: a refused include_reference variant (422 on a bare-array list) turning "no transport" into "the list answered 422"."""
    refused = Fail(422, {"code": "include_reference_needs_scientific_route", "detail": "x", "context": {}})

    def legacy_list(params, _body):
        return refused if (params or {}).get("include_reference") == "true" else {"items": [], "total": 0, "skip": 0, "limit": 5}

    _, _, result = run_stub({("GET", "/api/v1/transport"): legacy_list}, tmp_path)
    (entry,) = skipped(result, "/transport/{transport_id}", "GET")
    assert entry["reason_code"] == "no_subject"
    assert "answered 422" not in entry["reason"]


def solve_world(solves: dict[str, dict]) -> dict:
    """A network with the given solves, ``{ref: record}``, each record as the solve detail read answers it."""
    world = network_world([FIT])
    world[("GET", f"{SCI}/network-solves/search")] = {
        "records": [{"network_solve": {"network_solve_ref": ref}} for ref in solves]
    }
    for ref, record in solves.items():
        world[("GET", f"{SCI}/network-solves/{ref}")] = {"record": record}
    for suffix in ("kinetics/select", "kinetics/select/manifest", "kinetics/export-selected"):
        world[("POST", f"{SCI}/networks/*/{suffix}")] = {}
    return world


SOLVE_BARE, SOLVE_FULL = mkref("nsolve", "a"), mkref("nsolve", "b")
#: What a solve deposited by a master-equation run that declared no determination and no target answers.
BARE_SOLVE = {
    "network_solve": {"network_solve_ref": SOLVE_BARE, "target": None, "determinations": [], "tmin_k": 300.0, "tmax_k": 2000.0},
    "kinetics": [{"network_kinetics_ref": mkref("nkin"), **FIT}],
}
FULL_SOLVE = {
    "network_solve": {
        "network_solve_ref": SOLVE_FULL,
        "determinations": [{"channel_key": "assoc", "observable": "product_resolved_coefficient"}],
        "target": {"partition": {"retained": ["h"]}},
    },
    "bath_gas": [{"species_entry_ref": SPE_B}],
    "kinetics": [{"network_kinetics_ref": mkref("nkin"), **FIT}],
}


def test_a_solve_that_declares_no_determination_is_skipped_for_that_reason_not_as_absent(tmp_path):
    """Kills: coverage saying "no network solve in this instance" for a selection route when a solve was found."""
    stub, _, result = run_stub(solve_world({SOLVE_BARE: BARE_SOLVE}), tmp_path)
    assert result.subjects["network_solve"]["ref"] == SOLVE_BARE
    assert not stub.posts("/kinetics/select")
    for suffix in ("/kinetics/select", "/kinetics/select/manifest", "/kinetics/export-selected"):
        (entry,) = skipped(result, suffix, within="/networks/")
        assert entry["reason_code"] == "unfillable_body"
        assert "no network solve" not in entry["reason"]
        assert "determination" in entry["reason"]


def test_a_solve_with_null_or_malformed_parts_is_skipped_alone(tmp_path):
    """Kills: a null bath_gas or kinetics, or one malformed solve, losing the whole network step."""
    nulled = {**BARE_SOLVE, "bath_gas": None, "kinetics": None}
    malformed = {"network_solve": "not an object"}
    solves = {mkref("nsolve", "c"): nulled, mkref("nsolve", "d"): malformed, SOLVE_FULL: FULL_SOLVE}
    stub, _, result = run_stub(solve_world(solves), tmp_path)
    assert result.subjects["network"] is not None
    assert result.subjects["network_solve"]["ref"] == SOLVE_FULL
    assert stub.posts("/kinetics/select")


def test_the_selection_routes_use_a_solve_that_states_what_a_request_needs(tmp_path):
    """Kills: using the first solve listed even when another solve of the network declares a channel to ask about."""
    stub, _, result = run_stub(solve_world({SOLVE_BARE: BARE_SOLVE, SOLVE_FULL: FULL_SOLVE}), tmp_path)
    assert result.subjects["network_solve"]["ref"] == SOLVE_FULL
    selects = stub.posts("/kinetics/select")
    assert selects and all(call.body["channel_key"] == "assoc" for call in selects)
    assert not skipped(result, "/kinetics/select", within="/networks/")


SOLVE_DETAIL = f"{SCI}/network-solves/{{network_solve_ref_or_id}}"
SOLVE_WITH_SECTIONS = {**FULL_SOLVE, "collision_parameters": [{"epsilon_over_k_k": 344.7}], "state_energies": [{"state_key": "w1"}]}


def solve_answering(on_include) -> dict:
    """The solve world whose detail read answers ``on_include`` to the gallery's include_all request and the plain record otherwise."""

    def answer(params, _body):
        # Discovery also reads the solve with include=all, without include_reference; only the gallery's variant sends both.
        asked = (params or {}).get("include") == ["all"] and "include_reference" in (params or {})
        if not asked:
            return {"record": FULL_SOLVE}
        return on_include if isinstance(on_include, Fail) else {"record": on_include}

    world = solve_world({SOLVE_FULL: FULL_SOLVE})
    world[("GET", f"{SCI}/network-solves/{SOLVE_FULL}")] = answer
    return world


def include_all_examples(result) -> list[dict]:
    return [e for e in result.examples if e["variant"] == "include_all"]


def refused_notes(result) -> list[dict]:
    return [c for c in result.coverage if c["reason_code"].startswith("include_all")]


def test_a_route_with_include_gets_an_include_all_example_that_sends_include_all(tmp_path):
    """Kills: no include_all variant; a variant that lists tokens or sends internal_ids; one without include_reference."""
    stub, _, result = run_stub(solve_answering(SOLVE_WITH_SECTIONS), tmp_path)
    (example,) = include_all_examples(result)
    assert example["path_template"] == SOLVE_DETAIL
    assert example["query"]["include"] == ["all"]
    assert example["query"]["include_reference"] is True
    assert example["response_body"]["record"]["collision_parameters"]
    assert "every optional section" in example["title"].lower() and "every optional section" in example["description"].lower()
    assert {"include": ["all"], "include_reference": "true"} in [c.params for c in stub.calls]
    assert not [c for c in stub.calls if "internal_ids" in str((c.params or {}).get("include"))]
    assert not refused_notes(result)


def test_an_include_all_that_is_refused_is_a_coverage_note_and_no_example(tmp_path):
    """Kills: recording the 4xx answer as an example; a refusal that leaves no trace in coverage."""
    refusal = Fail(422, {"code": "unknown_include_token", "detail": "x", "context": {}})
    _, _, result = run_stub(solve_answering(refusal), tmp_path)
    assert not include_all_examples(result)
    (entry,) = [c for c in refused_notes(result) if c["path"] == SOLVE_DETAIL]
    assert entry["reason_code"] == "include_all_refused" and "422" in entry["reason"]


def test_an_include_all_that_answers_as_the_base_does_is_not_recorded(tmp_path):
    """Kills: recording include_all examples that show nothing the default example does not."""
    _, _, result = run_stub(solve_answering(FULL_SOLVE), tmp_path)
    assert not include_all_examples(result)
    assert not [c for c in refused_notes(result) if c["path"] == SOLVE_DETAIL]


def test_a_route_without_include_gets_no_include_all(tmp_path):
    """Kills: an include_all variant on a route that takes no include parameter."""
    document = golden_openapi()
    stub, _, result = run_stub(solve_answering(SOLVE_WITH_SECTIONS), tmp_path, openapi=document)
    takes_include = {
        path for path, verbs in document["paths"].items() if any(p["name"] == "include" for p in verbs.get("get", {}).get("parameters", []))
    }
    answered = {e["path_template"] for e in result.examples if e["method"] == "GET" and e["status"] == 200 and e["variant"] is None}
    without = answered - takes_include
    assert without, "the run should answer some route that takes no include"
    assert {e["path_template"] for e in include_all_examples(result)} <= takes_include
    assert not [c for c in refused_notes(result) if c["path"] in without]
    patterns = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", template) + "$") for template in without]
    sent = [c for c in stub.calls if any(p.match(c.path) for p in patterns)]
    assert sent, "a route that takes no include was called"
    assert not [c for c in sent if (c.params or {}).get("include") == ["all"]]


def species_browse_that_walls_its_reference_list(include_adds: bool) -> dict:
    """A walled list: asked for the reference tier it always adds an empty ``reference_entries`` and its pagination."""
    base = species_page_world()
    plain = base[("GET", f"{SCI}/species/browse")]

    def answer(params, _body):
        params = params or {}
        body = dict(plain)
        if params.get("include_reference") == "true":
            body = {**body, "reference_entries": [], "reference_pagination": {"returned": 0, "total": 0}}
            if include_adds and params.get("include") == ["all"]:
                body["records"] = [{**plain["records"][0], "sections": ["everything"]}]
        return body

    return {**base, ("GET", f"{SCI}/species/browse"): answer}


def test_include_all_on_a_walled_list_that_adds_nothing_is_not_recorded(tmp_path):
    """Kills: comparing include_all, sent with include_reference, against a default answer that lacks the reference keys."""
    _, _, result = run_stub(species_browse_that_walls_its_reference_list(False), tmp_path)
    assert not [e for e in include_all_examples(result) if e["path_template"] == f"{SCI}/species/browse"]


def test_include_all_on_a_walled_list_that_adds_a_section_is_recorded(tmp_path):
    """Kills: the walled-list comparison hiding an include_all answer that does differ."""
    _, _, result = run_stub(species_browse_that_walls_its_reference_list(True), tmp_path)
    assert [e for e in include_all_examples(result) if e["path_template"] == f"{SCI}/species/browse"]


def test_include_all_is_compared_with_the_default_answer_when_the_reference_variant_failed(tmp_path):
    """Kills: comparing include_all with a failed include_reference reply instead of falling back to the default answer."""
    world = species_page_world()
    plain = world[("GET", f"{SCI}/species/browse")]

    def answer(params, _body):
        params = params or {}
        # Discovery asks with limit 50; only the gallery's include_reference variant asks with limit 5 and no include.
        if params.get("include_reference") == "true" and "include" not in params and params.get("limit") == 5:
            return Fail(422, {"code": "include_reference_refused", "detail": "x", "context": {}})
        return plain

    world[("GET", f"{SCI}/species/browse")] = answer
    _, _, result = run_stub(world, tmp_path)
    variants = {e["variant"] for e in result.examples if e["path_template"] == f"{SCI}/species/browse"}
    assert "include_reference" in variants, "the reference variant should have been asked and recorded as refused"
    assert "include_all" not in variants


def test_include_all_is_not_asked_of_a_list_with_no_rows(tmp_path):
    """Kills: asking include=all of a route whose default answer holds nothing to expand."""
    world = species_page_world()
    world[("GET", f"{SCI}/species/browse")] = lambda params, _body: {"records": [], "note": "asked"} if "include" in (params or {}) else {"records": []}
    _, _, result = run_stub(world, tmp_path)
    assert not [e for e in include_all_examples(result) if e["path_template"] == f"{SCI}/species/browse"]
    assert not [c for c in refused_notes(result) if c["path"] == f"{SCI}/species/browse"]


@pytest.mark.parametrize("failure", [Fail(500, {"code": "internal_error", "detail": "x", "context": {}}), Fail(503, {})])
def test_an_include_all_that_fails_server_side_is_noted_as_failed_not_refused(tmp_path, failure):
    """Kills: a 5xx reported as the server refusing include=all; a failed answer recorded as an example."""
    _, _, result = run_stub(solve_answering(failure), tmp_path)
    assert not include_all_examples(result)
    (entry,) = [c for c in refused_notes(result) if c["path"] == SOLVE_DETAIL]
    assert entry["reason_code"] == "include_all_failed" and str(failure.status) in entry["reason"]


def test_variants_not_recorded_are_listed_under_their_own_heading(tmp_path):
    """Kills: listing a route that has a default example under "Routes without an example"."""
    refusal = Fail(422, {"code": "unknown_include_token", "detail": "x", "context": {}})
    run_stub(solve_answering(refusal), tmp_path)
    text = (tmp_path / "coverage.md").read_text()
    line = f"`GET {SOLVE_DETAIL}` [include_all_refused]"
    before, _, after = text.partition("## Variants not recorded")
    assert line in after and line not in before
    assert after.index(line) < after.index("## Not called")


BROWSE = f"{SCI}/species/browse"


def browse_records(count: int) -> list[dict]:
    return [
        {
            "species_ref": mkref("spc", tag),
            "canonical_smiles": "N=N",
            "formula": "H2N2",
            "charge": 0,
            "multiplicity": 1,
            "entries": [{"species_entry_ref": mkref("spe", tag), "species_entry_label": "E", "availability": {}}],
        }
        for tag in "abcdefgh"[:count]
    ]


def browse_world(plain: dict, with_reference) -> dict:
    """A species page whose answer to the include_reference variant is ``with_reference(plain)``."""

    def answer(params, _body):
        params = params or {}
        if params.get("include_reference") == "true" and "include" not in params and "profile" not in params:
            return with_reference(plain)
        return plain

    return {**species_page_world(), ("GET", BROWSE): answer}


def reference_variants(result, template: str = BROWSE) -> list[dict]:
    return [e for e in result.examples if e["path_template"] == template and e["variant"] == "include_reference"]


def reference_requests(stub, suffix: str) -> list:
    return [c for c in stub.gets(suffix) if (c.params or {}).get("include_reference") == "true" and "include" not in (c.params or {})]


def test_a_variant_that_answers_as_the_default_is_dropped_and_counted(tmp_path):
    """Kills: an include_reference example that shows exactly what the default example shows."""
    plain = {"records": browse_records(2)}
    stub, _, result = run_stub(browse_world(plain, lambda body: body), tmp_path)
    assert reference_requests(stub, "/species/browse"), "the variant was still asked"
    assert not reference_variants(result)
    dropped = result.meta["identical_variants_dropped"]
    assert dropped > 1
    document = json.loads((tmp_path / "examples.json").read_text())
    assert document["meta"]["identical_variants_dropped"] == dropped
    text = (tmp_path / "coverage.md").read_text()
    _, _, after = text.partition("## Variants not recorded")
    assert f"- {dropped} variants answered as an example already shown and are not recorded." in after.partition("## Not called")[0]
    assert text.index("## Routes without an example") < text.index("## Variants not recorded") < text.index("## Not called")


def test_a_variant_whose_body_differs_is_kept_and_not_counted(tmp_path):
    """Kills: dropping a variant that shows a key the default does not."""
    plain = {"records": browse_records(2)}
    stub, _, result = run_stub(browse_world(plain, lambda body: {**body, "reference_entries": [{"x": 1}]}), tmp_path)
    (variant,) = reference_variants(result)
    assert variant["response_body"]["reference_entries"] == [{"x": 1}]
    baseline_stub, _, baseline = run_stub(browse_world(plain, lambda body: body), tmp_path / "same")
    assert result.meta["identical_variants_dropped"] < baseline.meta["identical_variants_dropped"]


def test_a_variant_that_is_refused_is_kept(tmp_path):
    """Kills: comparing bodies without comparing statuses."""
    plain = {"records": browse_records(2)}
    _, _, result = run_stub(browse_world(plain, lambda body: Fail(422, body)), tmp_path)
    (variant,) = reference_variants(result)
    assert variant["status"] == 422


def test_a_variant_is_compared_after_the_cut_the_page_shows(tmp_path):
    """Kills: a comparison on the full body, which keeps a variant that differs only past the third record."""
    plain = {"records": browse_records(5)}

    def changed_fifth(body):
        records = list(body["records"])
        records[4] = {**records[4], "formula": "changed"}
        return {**body, "records": records}

    _, _, result = run_stub(browse_world(plain, changed_fifth), tmp_path)
    assert not reference_variants(result)


def test_a_variant_with_a_different_number_of_records_is_kept(tmp_path):
    """Kills: dropping a variant whose cut notes a different length."""
    plain = {"records": browse_records(5)}
    _, _, result = run_stub(browse_world(plain, lambda body: {**body, "records": browse_records(6)}), tmp_path)
    (variant,) = reference_variants(result)
    assert variant["truncated"]["/records"] == 6


NDJSON = f"{SCI}/export/ndjson"


def ndjson_world(reference: bytes) -> dict:
    def answer(params, _body):
        content = reference if (params or {}).get("include_reference") == "true" else b'{"a": 1}\n{"a": 2}\n'
        return Raw(content, "application/x-ndjson")

    return {**species_page_world(), ("GET", NDJSON): answer}


def test_an_export_file_with_the_default_bytes_is_dropped_and_writes_no_file(tmp_path):
    """Kills: an include_reference file written for a variant that answers byte for byte as the default."""
    stub, _, result = run_stub(ndjson_world(b'{"a": 1}\n{"a": 2}\n'), tmp_path)
    assert reference_requests(stub, "/export/ndjson")
    assert not reference_variants(result, NDJSON)
    assert [e for e in result.examples if e["path_template"] == NDJSON and e["variant"] is None]
    assert not list((tmp_path / "files").glob("*include_reference*"))
    assert result.meta["identical_variants_dropped"] >= 1


def test_an_export_file_with_other_bytes_is_kept_and_written(tmp_path):
    """Kills: dropping an export whose records differ because its first lines are the same."""
    _, _, result = run_stub(ndjson_world(b'{"a": 1}\n{"a": 2}\n{"a": 3}\n'), tmp_path)
    (variant,) = reference_variants(result, NDJSON)
    assert variant["response_kind"] == "file"
    assert (tmp_path / "files" / variant["files"][0]).read_bytes().endswith(b'{"a": 3}\n')


def test_include_all_asks_for_geometry_on_the_routes_that_know_only_that_token():
    """Kills: sending include=all to the lookup routes, which expand ``geometry`` alone and ignore ``all``."""
    module = load_script()
    routes = {route.path: route for route in module.list_routes(golden_openapi()) if route.method == "GET"}
    for path in ("/api/v1/lookup/calculations", "/api/v1/lookup/species-calculation"):
        assert module.include_all_tokens(routes[path]) == ["geometry"], path
    assert module.include_all_tokens(routes[SOLVE_DETAIL]) == ["all"]


RXE_FIRST, RXE_KINETICS = mkref("rxe", "f"), mkref("rxe", "k")
#: The first browse page of a real instance: newest reactions first, none with kinetics, 92 in all.
BROWSE_PAGE = {
    "records": [
        {
            "reaction_ref": mkref("rxn", "f"),
            "reaction_entry_ref": RXE_FIRST,
            "equation": "NN = [H] + [NH]N",
            "availability": {"has_kinetics": False, "has_transition_state": False, "kinetics_count": 0},
            "reactants": [{"species_entry_ref": mkref("spe", "r"), "smiles": "NN", "stoichiometry": 1, "participant_index": 1}],
            "products": [{"species_entry_ref": mkref("spe", "p"), "smiles": "[H]", "stoichiometry": 1, "participant_index": 1}],
        }
    ],
    "pagination": {"offset": 0, "limit": 50, "returned": 1, "total": 92, "mode": "offset"},
}


def kinetics_elsewhere_world(read_record: dict) -> dict:
    """Kinetics held by a reaction the first browse page does not list, found through the analytics list."""
    analytics_row = {
        "kinetics_ref": mkref("kin"),
        "reaction_entry_ref": RXE_KINETICS,
        "scientific_origin": "computed",
        "model_kind": "modified_arrhenius",
        "tmin_k": 300.0,
        "tmax_k": 3000.0,
        "review_status": "not_reviewed",
    }

    def reactions_search(params, _body):
        if (params or {}).get("reaction_entry_ref") != RXE_KINETICS:
            return {"records": []}
        record = {
            "reaction_ref": mkref("rxn", "k"),
            "reaction_entry_ref": RXE_KINETICS,
            "availability": {"has_kinetics": True, "kinetics_count": 1},
            "reactants": [{"species_entry_ref": mkref("spe", "q"), "smiles": "C", "participant_index": 1}],
            "products": [{"species_entry_ref": mkref("spe", "s"), "smiles": "CC", "participant_index": 1}],
        }
        return {"records": [record]}

    return {
        ("GET", f"{SCI}/reactions/browse"): BROWSE_PAGE,
        ("GET", f"{SCI}/analytics/kinetics"): {"records": [analytics_row], "reference_records": []},
        ("GET", f"{SCI}/reactions/search"): reactions_search,
        ("GET", f"{SCI}/reaction-entries/{RXE_FIRST}/kinetics"): {"records": [], "reference_records": []},
        ("GET", f"{SCI}/reaction-entries/{RXE_KINETICS}/kinetics"): {"records": [read_record], "reference_records": []},
        ("POST", f"{SCI}/reaction-entries/*/kinetics/select"): {},
    }


def test_kinetics_on_a_later_page_of_reactions_is_found_through_the_kinetics_list(tmp_path):
    """Kills: finding kinetics only among the first browse page, then asking for a range "the record does not state"."""
    coverage = {"record_min_k": 300.0, "record_max_k": 3000.0, "covers_requested_range": True}
    stub, _, result = run_stub(kinetics_elsewhere_world({"kinetics_ref": mkref("kin"), "temperature_coverage": coverage}), tmp_path)
    assert result.subjects["reaction_entry_with_kinetics"]["ref"] == RXE_KINETICS
    selects = stub.posts("/kinetics/select")
    assert selects
    for select in selects:
        assert RXE_KINETICS in select.path
        assert 300.0 < select.body["temperature_min_k"] < select.body["temperature_max_k"] < 3000.0
    assert not skipped(result, "/kinetics/select", within="/reaction-entries/")


def test_the_range_of_the_kinetics_list_row_is_used_when_the_read_states_none(tmp_path):
    """Kills: skipping the selection as "no temperature range" when the read's coverage is unset but the list row states one."""
    unset = {
        "requested_min_k": None,
        "requested_max_k": None,
        "record_min_k": None,
        "record_max_k": None,
        "covers_requested_range": True,
        "overlap_fraction": None,
        "extrapolation_distance_k": 0.0,
    }
    stub, _, result = run_stub(kinetics_elsewhere_world({"kinetics_ref": mkref("kin"), "temperature_coverage": unset}), tmp_path)
    selects = stub.posts("/kinetics/select")
    assert selects
    assert all(300.0 < s.body["temperature_min_k"] < s.body["temperature_max_k"] < 3000.0 for s in selects)
    assert not skipped(result, "/kinetics/select", within="/reaction-entries/")


SPE_MANY, SPE_LONE, SPE_REFERENCE = mkref("spe", "m"), mkref("spe", "n"), mkref("spe", "o")


def thermo_elsewhere_world() -> dict:
    """The first species page holds no thermo; the analytics list holds thermo records, none stating a target."""

    def row(entry: str, tag: str) -> dict:
        return {
            "thermo_ref": mkref("thm", tag),
            "species_entry_ref": entry,
            "scientific_origin": "computed",
            "model_kind": "nasa7",
            "thermodynamic_target_kind": None,
            "review_status": "not_reviewed",
        }

    def species_search(params, _body):
        ref = (params or {}).get("species_entry_ref")
        record = {
            "species_ref": mkref("spc", ref[4] if ref else "z"),
            "canonical_smiles": "CC(C)S",
            "charge": 0,
            "multiplicity": 1,
            "entries": [{"species_entry_ref": ref, "availability": {"has_thermo": True}}],
        }
        return {"records": [record] if ref else []}

    def read(*tags: str, reference: tuple[str, ...] = ()) -> dict:
        return {
            "records": [{"thermo_ref": mkref("thm", t), "thermodynamic_target": None} for t in tags],
            "reference_records": [{"thermo_ref": mkref("thm", t), "tier": "reference"} for t in reference],
        }

    return {
        ("GET", f"{SCI}/species/browse"): {
            "records": [
                {
                    "species_ref": mkref("spc", "a"),
                    "canonical_smiles": "CC(C)S",
                    "formula": "C3H8S",
                    "charge": 0,
                    "multiplicity": 1,
                    "entries": [{"species_entry_ref": SPE_A, "species_entry_label": None, "availability": {"has_thermo": False}}],
                }
            ],
            "reference_entries": [],
            "pagination": {"offset": 0, "limit": 50, "returned": 1, "total": 126, "mode": "offset"},
        },
        ("GET", f"{SCI}/analytics/thermo"): {
            "records": [row(SPE_MANY, "p"), row(SPE_MANY, "q"), row(SPE_LONE, "r")],
            "reference_records": [{**row(SPE_REFERENCE, "s"), "tier": "reference"}],
        },
        ("GET", f"{SCI}/species/search"): species_search,
        ("GET", f"{SCI}/species-entries/{SPE_A}/thermo"): {"records": [], "reference_records": []},
        ("GET", f"{SCI}/species-entries/{SPE_MANY}/thermo"): read("p", "q"),
        ("GET", f"{SCI}/species-entries/{SPE_LONE}/thermo"): read("r"),
        ("GET", f"{SCI}/species-entries/{SPE_REFERENCE}/thermo"): read(reference=("s",)),
        ("POST", f"{SCI}/species-entries/*/thermo/select"): {},
    }


def test_thermo_the_first_species_page_does_not_show_is_found_through_the_thermo_list(tmp_path):
    """Kills: thermo subjects read only from the first species page, so an instance full of thermo reports none."""
    stub, _, result = run_stub(thermo_elsewhere_world(), tmp_path)
    assert result.subjects["species_entry_multi_thermo"]["ref"] == SPE_MANY
    assert result.subjects["thermo_no_target"] is not None
    assert result.subjects["reference_thermo"]["ref"] == mkref("thm", "s")
    selects = stub.posts("/thermo/select")
    assert selects
    assert all(SPE_MANY in s.path and s.body == {"target": {"kind": "equilibrium_ensemble"}} for s in selects)


def species_page_world() -> dict:
    def record(tag: str, label, formula: str) -> dict:
        return {
            "species_ref": mkref("spc", tag),
            "canonical_smiles": "N=N",
            "formula": formula,
            "charge": 0,
            "multiplicity": 1,
            "entries": [{"species_entry_ref": mkref("spe", tag), "species_entry_label": label, "availability": {}}],
        }

    def name_search(params, _body):
        found = (params or {}).get("q") == "H2N2"
        return {"matches": [{"species_ref": mkref("spc", "a"), "name": "diazene"}] if found else [], "truncated": False}

    return {
        ("GET", f"{SCI}/species/browse"): {"records": [record("a", "E", "H2N2"), record("b", None, "C3H8S")]},
        ("GET", f"{SCI}/species/name-search"): name_search,
    }


def test_the_name_search_query_comes_from_a_discovered_species(tmp_path):
    """Kills: name-search skipped as "a query value the script cannot derive" on an instance that has species."""
    stub, _, result = run_stub(species_page_world(), tmp_path)
    queries = [call.params["q"] for call in stub.gets("/species/name-search")]
    assert queries and "H2N2" in queries
    assert all(len(q) >= 2 for q in queries), "a one-letter stereo label is not a valid query and is not sent"
    assert not skipped(result, "/species/name-search", "GET")


def test_a_name_search_with_no_curated_name_asks_one_formula_and_says_so(tmp_path):
    """Kills: up to five formula queries that all answer nothing, when the instance exposes no curated name."""
    world = species_page_world()
    world[("GET", f"{SCI}/species/name-search")] = {"matches": [], "truncated": False}
    stub, _, result = run_stub(world, tmp_path)
    asked = [call.params["q"] for call in stub.gets("/species/name-search") if not {"include_reference", "profile"} & set(call.params)]
    assert asked == ["H2N2"]
    (entry,) = skipped(result, "/species/name-search", "GET")
    assert entry["reason_code"] == "no_curated_names"


LEVEL_A, LEVEL_B = mkref("lot", "a"), mkref("lot", "b")


def energy_world(levels: dict[str, list[str]]) -> dict:
    """One conformer group whose calculations ran at ``levels`` (kind -> level refs); no energy is stored for it."""
    by_kind = {kind: [{"level_of_theory_ref": ref, "composite_scheme": None} for ref in refs] for kind, refs in levels.items()}
    return {
        ("GET", f"{SCI}/conformers/search"): {
            "records": [
                {
                    "conformer_group": {"conformer_group_ref": mkref("cg")},
                    "species": {"species_entry_ref": SPE_A},
                    "evidence_summary": {"levels_of_theory": by_kind},
                }
            ]
        },
        ("POST", f"{SCI}/species-entries/*/conformers/relative-energies"): lambda _p, body: {
            "outcome": "reference_unavailable",
            "level": {**body["level"], "composite_scheme_ref": None, "recipe_cohort_id": None, "recipe_facts": []},
            "reference": {"status": "absent", "absent_reason": "no_structure_determination"},
        },
        ("POST", f"{SCI}/species-entries/*/conformers/relative-energies/compare"): {},
        ("POST", f"{SCI}/species-entries/*/conformers/relative-energies/compare/manifest"): {},
    }


@pytest.mark.parametrize("suffix", ["/relative-energies/compare", "/relative-energies/compare/manifest"])
def test_a_compare_is_not_sent_when_the_instance_states_no_second_protocol(tmp_path, suffix):
    """Kills: sending a comparison of a protocol with itself, which the route refuses (422)."""
    stub, _, result = run_stub(energy_world({"opt": [LEVEL_A], "freq": [LEVEL_A]}), tmp_path)
    assert stub.posts("/conformers/relative-energies"), "the plain read is still sent"
    assert not stub.posts(suffix)
    (entry,) = skipped(result, suffix)
    assert entry["reason_code"] == "unfillable_body"
    assert "second protocol" in entry["reason"]


def test_a_compare_names_two_distinct_levels_the_group_reports(tmp_path):
    """Kills: a comparison whose candidate and reference are the same level when the group ran at two."""
    stub, _, result = run_stub(energy_world({"opt": [LEVEL_A], "sp": [LEVEL_B]}), tmp_path)
    compares = stub.posts("/relative-energies/compare")
    assert compares
    for call in compares:
        candidate, reference = call.body["candidate"]["level"], call.body["reference"]["level"]
        assert {candidate["level_of_theory_ref"], reference["level_of_theory_ref"]} == {LEVEL_A, LEVEL_B}
    assert not skipped(result, "/relative-energies/compare")


KEY = 'k3y"echo-this'


def echo_world() -> dict:
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("member.txt", f"inside the zip {KEY}")
    return {
        ("GET", f"{SCI}/reactions/browse"): {"records": [], "echo": KEY},
        ("GET", f"{SCI}/methods"): Raw(f"a text export that echoes {KEY}".encode(), "text/plain"),
        ("GET", f"{SCI}/basis-sets"): Raw(archive.getvalue(), "application/zip"),
    }


def everything_written(out: Path) -> str:
    return "\n".join(p.read_bytes().decode("utf-8", errors="replace") for p in sorted(out.rglob("*")) if p.is_file())


def test_the_key_is_redacted_from_a_json_body_a_text_export_and_a_zip_member(tmp_path):
    """Kills: the key reaching examples.json, coverage.md or files/ when the instance echoes it."""
    escaped = json.dumps(KEY)[1:-1]
    _, _, _ = run_stub(echo_world(), tmp_path / "plain")
    leaked = everything_written(tmp_path / "plain")
    # Without redaction the echo is everywhere: the check can fail.
    assert KEY in leaked and escaped in leaked
    assert len(list((tmp_path / "plain" / "files").rglob("*.*"))) >= 2

    _, _, _ = run_stub(echo_world(), tmp_path / "safe", secret=KEY)
    out = tmp_path / "safe"
    for name in ("examples.json", "coverage.md"):
        assert KEY not in (out / name).read_text() and escaped not in (out / name).read_text()
    files = [p for p in (out / "files").rglob("*") if p.is_file()]
    assert len(files) >= 2
    for path in files:
        assert KEY.encode() not in path.read_bytes() and escaped.encode() not in path.read_bytes(), path
    assert "<redacted>" in everything_written(out)


@pytest.mark.parametrize("bad", ["../x", "a/../b", "a//b", "./a", "/abs", "a/.", "..", ""])
def test_an_unsafe_release_artifact_path_is_skipped_not_requested(tmp_path, bad):
    """Kills: a crafted manifest making the artifact route resolve ``..`` to another path."""
    release = mkref("rel")

    def world(path):
        return {
            ("GET", f"{SCI}/releases"): {"records": [{"release_ref": release}]},
            ("GET", f"{SCI}/releases/*/manifest"): {"files": [{"path": path}]},
        }

    safe, _, _ = run_stub(world("files/a.json"), tmp_path / "safe")
    assert [c for c in safe.gets("files/a.json") if "/releases/" in c.path], "a plain path is requested"

    stub, _, result = run_stub(world(bad), tmp_path / "bad")
    assert not [c for c in stub.calls if "/releases/" in c.path and "/artifacts/" in c.path]
    entry = next(c for c in result.coverage if c["path"].endswith("/artifacts/{artifact_path}"))
    assert entry["reason_code"] == "unsafe_artifact_path"
    assert "artifacts/{artifact_path}" in (tmp_path / "bad" / "coverage.md").read_text()


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class TimedStub(StubClient):
    def __init__(self, routes, clock: Clock):
        super().__init__(routes)
        self.clock = clock
        self.times: list[tuple[str, float]] = []

    def request(self, method, url, **kwargs):
        self.times.append((method, self.clock.now))
        return super().request(method, url, **kwargs)


def test_posts_are_spaced_by_the_post_delay_and_gets_are_not(tmp_path):
    """Kills: a run that sends its select, manifest and export POSTs faster than the write rate limit allows."""
    clock = Clock()
    stub = TimedStub(discovery_post_world(), clock)
    load_script().run_gallery(
        stub, tmp_path, openapi=golden_openapi(), delay=0.25, post_delay=2.1, sleep=clock.sleep, clock=lambda: clock.now
    )
    posts = [t for method, t in stub.times if method == "POST"]
    assert len(posts) >= 5
    assert all(b - a >= 2.1 - 1e-9 for a, b in itertools.pairwise(posts))
    gets = [t for method, t in stub.times if method == "GET"]
    assert any(b - a < 2.1 for a, b in itertools.pairwise(gets)), "GETs keep the short delay"
    # About 30 a minute at most: the run's POSTs fit the app's write bucket.
    assert (len(posts) - 1) * 60 / (posts[-1] - posts[0]) <= 30


# ---------------------------------------------------------------------------
# A response the script cannot interpret
# ---------------------------------------------------------------------------


def test_a_malformed_body_is_recorded_and_the_run_still_writes_its_files(tmp_path):
    """Kills: a KeyError in discovery or in one route aborting the run before examples.json and coverage.md exist."""
    routes = {
        # Discovery reads ``species_entry_ref`` from each entry: this one has none.
        ("GET", f"{SCI}/species/browse"): {"records": [{"entries": [{"availability": {"has_thermo": True}}]}]},
        # A route's own query value comes from ``rows[0]["value"]``: this row has none.
        ("GET", f"{SCI}/meta/software"): {"results": [{"label": "no value here"}]},
        ("GET", f"{SCI}/reactions/browse"): {"records": []},
    }
    _, _, result = run_stub(routes, tmp_path)
    assert (tmp_path / "examples.json").is_file() and (tmp_path / "coverage.md").is_file()
    document = json.loads((tmp_path / "examples.json").read_text())
    assert [section["name"] for section in document["sections"]] == SECTIONS
    text = (tmp_path / "coverage.md").read_text()
    sentence = "script could not interpret the response (KeyError)"
    assert f"`GET {SCI}/species/browse` [uninterpretable_response]: {sentence}" in text
    assert f"`GET {SCI}/meta/software-versions` [uninterpretable_response]: {sentence}" in text
    # The run went on: a later route has its example.
    later = [e for e in result.examples if e["path_template"] == f"{SCI}/reactions/browse"]
    assert later and later[0]["status"] == 200


# ---------------------------------------------------------------------------
# Hostile zip member names
# ---------------------------------------------------------------------------

HOSTILE = ["../x", "/abs", "a/../../b", "C:\\Windows\\x", "..\\..\\y", "/../z", "a/./b"]


@pytest.mark.parametrize("name", HOSTILE)
def test_safe_member_is_relative_and_never_climbs(name):
    member = load_script().safe_member(name)
    assert member is not None
    assert not member.startswith("/") and ".." not in member.split("/") and ":" not in member


def test_safe_member_of_nothing_is_none():
    module = load_script()
    assert module.safe_member("../..") is None and module.safe_member("") is None and module.safe_member("/") is None


@pytest.mark.parametrize("name", HOSTILE)
def test_write_file_refuses_a_name_that_leaves_the_files_directory(tmp_path, name):
    out = tmp_path / "out"
    gallery = load_script().Gallery(None, None, out, None)
    gallery.write_file(name, b"data")
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert all((out / "files").resolve() in p.resolve().parents for p in written), written


def test_an_unzipped_archive_with_hostile_members_stays_inside_files(tmp_path):
    out = tmp_path / "out"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in [*HOSTILE, "ok/file.txt"]:
            archive.writestr(name, "payload")
    gallery = load_script().Gallery(None, None, out, None)
    names = gallery.unzip(buffer.getvalue(), "slug")
    assert "slug/ok/file.txt" in names and names == sorted(set(names))
    files = out / "files"
    written = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(written) == len(names)
    assert all(files.resolve() in p.resolve().parents for p in written), written
    assert all((files / name).is_file() for name in names)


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
        ["--base-url", "http://testserver", "--out", str(out), "--openapi-file", str(openapi_file), "--delay", "0", "--post-delay", "0"],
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

    code = module.main(["--base-url", "http://testserver", "--out", str(tmp_path / "a"), "--delay", "0", "--post-delay", "0"], client=NoOpenapi())
    assert code == 2
    assert len(capsys.readouterr().err.strip().splitlines()) == 1

    openapi_file = tmp_path / "openapi.json"
    openapi_file.write_text(GOLDEN_OPENAPI.read_text())
    code = module.main(
        ["--base-url", "http://testserver", "--out", str(tmp_path / "b"), "--openapi-file", str(openapi_file), "--delay", "0", "--post-delay", "0"],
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

#!/usr/bin/env python3
"""Record one example per read route of a TCKDB instance, from whatever data it holds.

    TCKDB_API_KEY=... python example_gallery.py --base-url URL --out DIR [--openapi-file FILE]

The script uses HTTP only and imports nothing but the standard library and httpx. It reads the instance's OpenAPI
document, finds subjects (a species with several thermo records, a network with a solve, ...) through the browse and
search routes, fills each route's parameters from them and writes ``DIR/examples.json``, ``DIR/coverage.md`` and
``DIR/files/``. A kind of subject the instance does not hold is recorded in coverage.md, not treated as a failure.

How a route is classed
----------------------
* Every GET is a read, except the operator and account families in ``EXCLUDED_PREFIXES`` and the raw artifact download,
  which are listed in coverage.md and never requested.
* A POST is a read only when it is tagged ``scientific`` in the OpenAPI document AND its path is in
  ``READ_ONLY_POSTS`` (search, select, manifest, relative energies, evaluate, export). Every scientific POST must be
  in exactly one of ``READ_ONLY_POSTS`` and ``UNCALLED_SCIENTIFIC_POSTS`` (scientific POSTs that write or are never
  called); a test fails on a POST in neither. Any other POST, and every PATCH, PUT and DELETE, is a write: it is
  counted in coverage.md and never sent.

The key is read from ``TCKDB_API_KEY``, sent as a header and never printed or written. Exit code 0 means the run
completed, whatever statuses it recorded; 2 means it could not start.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import shutil
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, TypeGuard
from urllib.parse import quote, urlsplit

import httpx

API = "/api/v1"
SCI = API + "/scientific"

SECTIONS = ("Browse and search", "Record reads", "Selections", "Exports", "Releases", "Refusals")

#: The scientific POST routes that read. Pinned against the app's OpenAPI by a test.
READ_ONLY_POSTS = frozenset(
    {
        f"{SCI}/artifacts/search",
        f"{SCI}/calculations/search",
        f"{SCI}/conformers/search",
        f"{SCI}/energy-correction-schemes/search",
        f"{SCI}/export/cantera",
        f"{SCI}/export/chemkin",
        f"{SCI}/frequency-scale-factors/search",
        f"{SCI}/kinetics/search",
        f"{SCI}/level-of-theories/search",
        f"{SCI}/network-kinetics/search",
        f"{SCI}/network-solves/search",
        f"{SCI}/networks/search",
        f"{SCI}/networks/{{network_ref_or_id}}/kinetics/evaluate",
        f"{SCI}/networks/{{network_ref}}/kinetics/export-selected",
        f"{SCI}/networks/{{network_ref}}/kinetics/select",
        f"{SCI}/networks/{{network_ref}}/kinetics/select/manifest",
        f"{SCI}/reaction-entries/{{reaction_entry_ref}}/kinetics/select",
        f"{SCI}/reaction-entries/{{reaction_entry_ref}}/kinetics/select/manifest",
        f"{SCI}/reactions/search",
        f"{SCI}/species-calculations/search",
        f"{SCI}/species-entries/{{species_entry_ref}}/calculations/select",
        f"{SCI}/species-entries/{{species_entry_ref}}/calculations/select/manifest",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies/compare",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies/compare/manifest",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies/manifest",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/select",
        f"{SCI}/species-entries/{{species_entry_ref}}/conformers/select/manifest",
        f"{SCI}/species-entries/{{species_entry_ref}}/thermo/select",
        f"{SCI}/species-entries/{{species_entry_ref}}/thermo/select/manifest",
        f"{SCI}/species/structure-search",
        f"{SCI}/statmech/search",
        f"{SCI}/statmech/select",
        f"{SCI}/statmech/select/manifest",
        f"{SCI}/thermo/search",
        f"{SCI}/transition-state-entries/{{transition_state_entry_ref}}/evidence/select",
        f"{SCI}/transition-state-entries/{{transition_state_entry_ref}}/evidence/select/manifest",
        f"{SCI}/transition-states/search",
        f"{SCI}/transport/search",
    }
)

#: The scientific POST routes that write or are never called. A new scientific POST is in neither set until classed.
UNCALLED_SCIENTIFIC_POSTS: frozenset[str] = frozenset()

#: GET families that are account or operator routes, not scientific reads.
EXCLUDED_PREFIXES = (
    f"{API}/admin",
    f"{API}/auth",
    f"{API}/submissions",
    f"{API}/record-reviews",
    f"{API}/machine-review",
    f"{API}/jobs",
    f"{API}/curation",
)
EXCLUDED_EXACT = frozenset({f"{API}/health", f"{API}/readyz", f"{API}/status", f"{API}/meta"})
EXCLUDED_SUFFIXES = ("/reviews",)
RAW_DOWNLOAD = f"{SCI}/artifacts/{{sha256}}/download"

#: Public-ref kind -> prefix. Pinned against the app's prefix table by a test.
KIND_PREFIX = {
    "species": "spc",
    "species_entry": "spe",
    "reaction": "rxn",
    "reaction_entry": "rxe",
    "transition_state": "ts",
    "transition_state_entry": "tse",
    "network": "net",
    "network_solve": "nsolve",
    "network_kinetics": "nkin",
    "calculation": "calc",
    "statmech": "sm",
    "transport": "trn",
    "thermo": "thm",
    "kinetics": "kin",
    "conformer_group": "cg",
    "conformer_observation": "co",
    "level_of_theory": "lot",
    "literature": "lit",
    "energy_correction_scheme": "ecs",
    "frequency_scale_factor": "fsf",
    "composite_scheme": "csch",
    "geometry": "geom",
    "release": "rel",
}
REF_PREFIXES = frozenset(KIND_PREFIX.values())
PREFIX_KIND = {prefix: kind for kind, prefix in KIND_PREFIX.items()}
REF_RE = re.compile(r"(?<![a-z0-9_])(" + "|".join(sorted(REF_PREFIXES, key=len, reverse=True)) + r")_([a-z2-7]{26})(?![a-z0-9_])")

#: Path parameter -> the kind of ref it takes.
PARAM_KIND = {
    "species_entry_ref": "species_entry",
    "species_entry_id": "species_entry",
    "reaction_entry_ref": "reaction_entry",
    "reaction_entry_id": "reaction_entry",
    "transition_state_entry_ref": "transition_state_entry",
    "transition_state_entry_ref_or_id": "transition_state_entry",
    "transition_state_ref_or_id": "transition_state",
    "network_ref": "network",
    "network_ref_or_id": "network",
    "network_solve_ref_or_id": "network_solve",
    "network_kinetics_ref_or_id": "network_kinetics",
    "calculation_ref_or_id": "calculation",
    "statmech_ref_or_id": "statmech",
    "transport_ref_or_id": "transport",
    "conformer_group_ref_or_id": "conformer_group",
    "conformer_observation_ref_or_id": "conformer_observation",
    "level_of_theory_ref_or_id": "level_of_theory",
    "literature_ref_or_id": "literature",
    "energy_correction_scheme_ref_or_id": "energy_correction_scheme",
    "frequency_scale_factor_ref_or_id": "frequency_scale_factor",
    "composite_scheme_ref": "composite_scheme",
    "geometry_handle": "geometry",
    "release_handle": "release",
}

#: Search filters that take a ref, in the order a search is tried.
SEARCH_REF_PARAMS = (
    ("species_entry_ref", "species_entry"),
    ("reaction_entry_ref", "reaction_entry"),
    ("transition_state_entry_ref", "transition_state_entry"),
    ("network_ref", "network"),
    ("network_solve_ref", "network_solve"),
    ("calculation_ref", "calculation"),
    ("species_ref", "species"),
    ("reaction_ref", "reaction"),
    ("transition_state_ref", "transition_state"),
    ("conformer_group_ref", "conformer_group"),
    ("statmech_ref", "statmech"),
    ("transport_ref", "transport"),
    ("network_kinetics_ref", "network_kinetics"),
    ("level_of_theory_ref", "level_of_theory"),
    ("energy_correction_scheme_ref", "energy_correction_scheme"),
    ("frequency_scale_factor_ref", "frequency_scale_factor"),
)
SEARCH_FLAGS = (
    "has_sha256",
    "has_kinetics",
    "has_calculations",
    "has_lj_parameters",
    "has_selection",
    "has_artifacts",
    "has_source_calculations",
    "has_chebyshev",
)

#: Path segment of an older entity route -> the kind its ids name.
SEGMENT_KIND = {
    "applied-energy-corrections": "applied_energy_correction",
    "calculations": "calculation",
    "conformer-groups": "conformer_group",
    "conformer-observations": "conformer_observation",
    "energy-correction-schemes": "energy_correction_scheme",
    "frequency-scale-factors": "frequency_scale_factor",
    "geometries": "geometry",
    "levels-of-theory": "level_of_theory",
    "networks": "network",
    "reactions": "reaction",
    "software-releases": "software_release",
    "transition-states": "transition_state",
    "workflow-tool-releases": "workflow_tool_release",
    "workflow-tools": "workflow_tool",
}

#: Calculation sub-route -> the calculation types that can hold its result; others are probed after those.
SUBRESULT_TYPES = {
    "sp-result": ("sp",),
    "freq-result": ("freq",),
    "hessian": ("freq",),
    "scan-result": ("scan",),
    "scan-points": ("scan",),
    "scan-coordinates": ("scan",),
    "irc-result": ("irc",),
    "irc-points": ("irc",),
    "path-search-result": ("path_search",),
    "path-search-points": ("path_search",),
    "opt-result": ("opt",),
    "wavefunction-diagnostic": ("sp",),
    "scf-stability": ("sp",),
    "geometry-validation": ("opt",),
    "irc": ("irc",),
    "scan": ("scan",),
    "path-search": ("path_search",),
}
CALCULATION_TYPES = ("opt", "freq", "sp", "irc", "scan", "path_search", "conf", "composite")

#: Calculation sub-route -> (``available_sections`` flag that says the calculation holds it, whether only its own types can).
SUBRESULT_FLAGS = {
    "sp-result": ("has_results", True),
    "opt-result": ("has_results", True),
    "freq-result": ("has_results", True),
    "hessian": ("has_hessian", False),
    "wavefunction-diagnostic": ("has_wavefunction_diagnostic", False),
    "geometry-validation": ("has_geometry_validation", False),
    "scf-stability": ("has_scf_stability", False),
    "scan-result": ("has_scan", False),
    "scan-points": ("has_scan", False),
    "scan-coordinates": ("has_scan", False),
    "irc-result": ("has_irc", False),
    "irc-points": ("has_irc", False),
    "path-search-result": ("has_path_search", False),
    "path-search-points": ("has_path_search", False),
    "irc": ("has_irc", False),
    "scan": ("has_scan", False),
    "path-search": ("has_path_search", False),
}
#: Sub-routes that answer 200 for a calculation holding nothing, so they keep their first candidate when none holds one.
SUBRESULT_ALWAYS_ANSWERED = frozenset({"scf-stability"})
_ACRONYMS = {"scf": "SCF", "irc": "IRC"}


def section_words(flag: str) -> str:
    """A section flag in words, with acronyms in capitals: ``has_scf_stability`` is ``SCF stability``."""
    return " ".join(_ACRONYMS.get(word, word) for word in flag.removeprefix("has_").split("_"))
CALCULATION_SEARCH = f"{SCI}/calculations/search"
CALCULATION_DETAIL = f"{SCI}/calculations/{{calculation_ref_or_id}}"
CALCULATION_LIST = f"{API}/calculations"
SEARCH_PAGE = 50

#: Every subject kind the run reports, and the sentence coverage.md uses when the instance holds none.
SUBJECT_ABSENT = {
    "species_entry_multi_thermo": "no species with several thermo records in this instance",
    "species_entry_reference_only": "no species with only reference-tier records in this instance",
    "reaction_entry_with_kinetics": "no reaction with kinetics in this instance",
    "transition_state": "no transition state in this instance",
    "network": "no network in this instance",
    "network_solve": "no network solve in this instance",
    "calculation_with_artifacts": "no calculation with artifacts in this instance",
    "release": "no release in this instance",
    "reference_thermo": "no reference-tier thermo record in this instance",
    "thermo_no_target": "no thermo record without a stated target in this instance",
    "transport": "no transport in this instance",
    "conformer_group": "no conformer group in this instance",
}

#: The evidence flags of the transport search, which refuses a request with no filter.
TRANSPORT_FLAGS = ("has_lj_parameters", "has_source_calculations", "has_dipole_moment", "has_polarizability", "has_rotational_relaxation")

OPTIONAL_COMMON = frozenset({"include_reference", "limit", "profile", "include"})
KEPT_HEADERS = ("content-type", "content-disposition", "etag", "retry-after")
SCALAR_KEYS = ("method", "basis", "geom_hash")
MAX_ZIP_MEMBER = 20_000_000
FIRST_SENTENCE = re.compile(r"(.+?[.!?])(?:\s|$)", re.S)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@dataclass
class Route:
    method: str
    path: str
    op: dict
    kind: str  # read | write | excluded | raw_download
    path_params: list[str]
    query_params: list[dict]
    body_props: set[str]

    @property
    def key(self) -> tuple[str, str]:
        return (self.method, self.path)

    @property
    def query_names(self) -> set[str]:
        return {p["name"] for p in self.query_params}

    def declares(self, name: str) -> bool:
        return name in self.query_names or name in self.body_props

    @property
    def title(self) -> str:
        return self.op.get("summary") or f"{self.method} {self.path}"

    @property
    def sentence(self) -> str:
        return first_sentence(self.op.get("description"), self.title)


def first_sentence(text: str | None, fallback: str) -> str:
    cleaned = re.sub(r"`+", "", text or "").strip()
    if not cleaned:
        return fallback
    paragraph = cleaned.split("\n\n")[0].replace("\n", " ")
    match = FIRST_SENTENCE.match(paragraph)
    return (match.group(1) if match else paragraph).strip()[:300]


def is_read_only_post(method: str, path: str, operation: dict) -> bool:
    """A POST that reads: tagged ``scientific`` and listed in ``READ_ONLY_POSTS``."""
    return method == "POST" and "scientific" in operation.get("tags", []) and path in READ_ONLY_POSTS


def classify(method: str, path: str, operation: dict) -> str:
    if method == "POST":
        return "read" if is_read_only_post(method, path, operation) else "write"
    if method != "GET":
        return "write"
    if path == RAW_DOWNLOAD:
        return "raw_download"
    if path.startswith(EXCLUDED_PREFIXES) or path in EXCLUDED_EXACT or path.endswith(EXCLUDED_SUFFIXES):
        return "excluded"
    return "read"


def _body_properties(openapi: dict, operation: dict) -> set[str]:
    schema = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
    ref = schema.get("$ref")
    if ref:
        schema = openapi.get("components", {}).get("schemas", {}).get(ref.rsplit("/", 1)[-1], {})
    return set(schema.get("properties", {}))


def list_routes(openapi: dict) -> list[Route]:
    """Every GET and POST of the document, classed; PATCH, PUT and DELETE are classed as writes."""
    routes = []
    for path in sorted(openapi.get("paths", {})):
        for verb, operation in sorted(openapi["paths"][path].items()):
            if verb not in {"get", "post", "put", "patch", "delete"}:
                continue
            method = verb.upper()
            params = operation.get("parameters", [])
            routes.append(
                Route(
                    method=method,
                    path=path,
                    op=operation,
                    kind=classify(method, path, operation),
                    path_params=[p["name"] for p in params if p.get("in") == "path"],
                    query_params=[p for p in params if p.get("in") == "query"],
                    body_props=_body_properties(openapi, operation),
                )
            )
    return routes


def section_of(route: Route) -> str:
    path = route.path
    if path.startswith(f"{SCI}/releases"):
        return "Releases"
    if "/export/" in path or path.endswith("/export-selected"):
        return "Exports"
    if "/select" in path or "/relative-energies" in path:
        return "Selections"
    last = path.rsplit("/", 1)[-1]
    if (
        last in {"browse", "search", "name-search", "structure-search", "methods", "basis-sets"}
        or "/lookup/" in path
        or "/analytics/" in path
        or "/meta/" in path
        or not route.path_params
    ):
        return "Browse and search"
    return "Record reads"


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------


def truncate_json(value: Any, limit: int = 3) -> tuple[Any, dict[str, int]]:
    """Cut every array, at any depth, to ``limit`` items; return the original length of each cut by JSON pointer."""
    noted: dict[str, int] = {}

    def walk(node: Any, pointer: str) -> Any:
        if isinstance(node, list):
            if len(node) > limit:
                noted[pointer or "/"] = len(node)
            return [walk(item, f"{pointer}/{i}") for i, item in enumerate(node[:limit])]
        if isinstance(node, dict):
            return {key: walk(item, f"{pointer}/{str(key).replace('~', '~0').replace('/', '~1')}") for key, item in node.items()}
        return node

    return walk(value, ""), noted


def find_first(node: Any, names: tuple[str, ...]) -> Any:
    """The first value of any key in ``names``, depth first."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in names and value is not None and not isinstance(value, (dict, list)):
                return value
        for value in node.values():
            found = find_first(value, names)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = find_first(item, names)
            if found is not None:
                return found
    return None


def refs_in(node: Any, kind: str) -> list[str]:
    prefix = KIND_PREFIX[kind]
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, str):
            for match in REF_RE.finditer(value):
                if match.group(1) == prefix and match.group(0) not in found:
                    found.append(match.group(0))
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(node)
    return found


def _number(value: Any) -> TypeGuard[float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _range(low: Any, high: Any) -> tuple[float, float] | None:
    return (float(low), float(high)) if _number(low) and _number(high) and 0 < low < high else None


def record_window(records: list) -> tuple[float, float] | None:
    """The temperature range the first kinetics record states in ``temperature_coverage``, if any."""
    for record in records:
        coverage = record.get("temperature_coverage") if isinstance(record, dict) else None
        found = _range((coverage or {}).get("record_min_k"), (coverage or {}).get("record_max_k"))
        if found:
            return found
    return None


def row_window(row: Any) -> tuple[float, float] | None:
    """The range a kinetics list row states in ``tmin_k`` and ``tmax_k``."""
    return _range(row.get("tmin_k"), row.get("tmax_k")) if isinstance(row, dict) else None


def states_target(item: Any) -> bool:
    """Whether a thermo record names its target: ``thermodynamic_target`` on a read, ``thermodynamic_target_kind`` in a list."""
    if not isinstance(item, dict):
        return False
    target = item.get("thermodynamic_target")
    return bool(target.get("kind") if isinstance(target, dict) else target) or bool(item.get("thermodynamic_target_kind"))


def valid_name_query(text: Any) -> bool:
    """Whether the name search accepts ``text``: 2 to 64 characters of letters, digits, space and ``- , ' ( ) [ ] + . :``."""
    return (
        isinstance(text, str)
        and 2 <= len(text.strip()) <= 64
        and any(ch.isalnum() for ch in text)
        and all(ch.isalnum() or ch in " -,'()[]+.:" for ch in text)
    )


def has_rows(body: Any) -> bool:
    if isinstance(body, dict):
        for key in ("records", "items", "matches"):
            if isinstance(body.get(key), list):
                return bool(body[key])
    return True


#: Keys that repeat the request or the profile, which differ between profiles whatever the records are.
ECHO_KEYS = frozenset(
    {"request", "review_status_by_ref", "profile", "profile_recommendation", "hidden_by_default", "entries_hidden_by_default", "next_cursor"}
)


def strip_echo(body: Any) -> Any:
    if isinstance(body, dict):
        return {key: value for key, value in body.items() if key not in ECHO_KEYS}
    return body


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


@dataclass
class Reply:
    status: int | str
    headers: dict[str, str] = field(default_factory=dict)
    content: bytes = b""
    error: str | None = None
    _json: Any = field(default=None, repr=False)
    _parsed: bool = field(default=False, repr=False)

    @property
    def ok(self) -> bool:
        return isinstance(self.status, int) and 200 <= self.status < 300

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "")

    def json(self) -> Any:
        if not self._parsed:
            self._parsed = True
            try:
                self._json = json.loads(self.content.decode("utf-8")) if self.content else None
            except (UnicodeDecodeError, ValueError):
                self._json = None
        return self._json

    def is_zip(self) -> bool:
        return self.content[:4] == b"PK\x03\x04"

    def kept_headers(self) -> dict[str, str]:
        kept = {}
        for name, value in sorted(self.headers.items()):
            if name in KEPT_HEADERS or name.startswith("x-tckdb-") or "licen" in name:
                kept[name] = value
        return kept


def is_ndjson(content_type: str, path_template: str) -> bool:
    return "ndjson" in content_type.lower() or path_template.endswith(("/export/ndjson", ".ndjson"))


def include_all_tokens(route: Route) -> list[str]:
    """``all`` expands every section; a route whose ``include`` text names only ``geometry`` is sent that token."""
    param = next((p for p in route.query_params if p["name"] == "include"), {})
    return ["geometry"] if "geometry" in (param.get("description") or "").lower() else ["all"]


def encode_params(params: dict | None) -> dict | None:
    if not params:
        return None
    encoded: dict[str, Any] = {}
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            encoded[key] = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            encoded[key] = [("true" if v is True else "false" if v is False else v) for v in value]
        else:
            encoded[key] = value
    return encoded


class Runner:
    """The one place a request leaves the script: sequential, with a pause, a timeout and a bounded 429 retry.

    POSTs are also spaced by ``post_delay``, so a run stays inside the write rate limit of the key.
    """

    def __init__(
        self,
        client: Any,
        *,
        delay: float,
        timeout: float,
        sleep: Callable[[float], None],
        post_delay: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.client = client
        self.delay = delay
        self.post_delay = post_delay
        self.timeout = timeout
        self.sleep = sleep
        self.clock = clock
        self.count = 0
        self.last_post: float | None = None

    def call(self, method: str, url: str, *, params: dict | None = None, body: Any = None) -> Reply:
        retries = 0
        while True:
            if self.count and self.delay:
                self.sleep(self.delay)
            if method == "POST" and self.post_delay:
                if self.last_post is not None and self.post_delay > self.clock() - self.last_post:
                    self.sleep(self.post_delay - (self.clock() - self.last_post))
                self.last_post = self.clock()
            self.count += 1
            try:
                response = self.client.request(method, url, params=encode_params(params), json=body, timeout=self.timeout)
            except httpx.TimeoutException:
                return Reply("timeout", error="timeout")
            except Exception as exc:
                return Reply("error", error=type(exc).__name__)
            reply = Reply(
                response.status_code,
                {name.lower(): value for name, value in response.headers.items()},
                response.content,
            )
            if reply.status == 429 and retries < 2:
                retries += 1
                self.sleep(retry_after(reply.headers))
                continue
            return reply


def retry_after(headers: dict[str, str]) -> float:
    try:
        return min(max(float(headers.get("retry-after", "1")), 0.0), 60.0)
    except ValueError:
        return 1.0


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------


class Skip(Exception):
    """A route cannot be exercised: ``code`` is a coverage reason code, ``kind`` the subject it lacks."""

    def __init__(self, code: str, kind: str | None = None, reason: str | None = None):
        super().__init__(code)
        self.code = code
        self.kind = kind
        self.reason = reason


@dataclass(frozen=True)
class CalcRow:
    """One calculation: its ref, which result sections it holds, and its integer id when the legacy list gave it."""

    calculation_id: int | None
    ref: str
    sections: dict


@dataclass
class Holders:
    """Calculations found to hold a result, how many were checked, and why the search stopped."""

    rows: list[CalcRow]
    checked: int
    stop: str  # found | budget | exhausted | failed | unavailable


def calc_row(record: Any, ident: int | None = None) -> CalcRow | None:
    """A calculation record's ref and sections; its integer id is never read from the record, which hides it."""
    core = record.get("calculation") if isinstance(record, dict) else None
    sections = record.get("available_sections") if isinstance(record, dict) else None
    if not isinstance(core, dict) or not isinstance(sections, dict) or not isinstance(core.get("calculation_ref"), str):
        return None
    return CalcRow(ident, core["calculation_ref"], sections)


def sub_result_shape(route: Route) -> tuple[str, bool] | None:
    """The sub-result name and whether the route is on the scientific surface, for a calculation sub-result route."""
    parts = route.path.split("/")
    if route.method != "GET" or len(route.path_params) != 1:
        return None
    if len(parts) == 6 and parts[3] == "calculations" and parts[5] in SUBRESULT_FLAGS and not route.path.startswith(SCI + "/"):
        return parts[5], False
    if len(parts) == 7 and route.path.startswith(SCI + "/calculations/") and parts[6] in SUBRESULT_FLAGS:
        return parts[6], True
    return None


class Context:
    """What the run has learned about the instance: subjects, refs seen, ids seen."""

    def __init__(self, runner: Runner, routes: list[Route], max_probe: int, openapi: dict | None = None, max_calc_pages: int = 20):
        self.runner = runner
        self.schemas = (openapi or {}).get("components", {}).get("schemas", {})
        self.routes = {route.key: route for route in routes}
        self.max_probe = max_probe
        self.max_calc_pages = max_calc_pages
        self.calc_pages: dict[str, list[list[CalcRow]]] = {}
        self.calc_id_pages: dict[str, list[list[int]]] = {}
        self.calc_totals: dict[str, int] = {}
        self.calc_detail: dict[int, CalcRow | None] = {}
        self.calc_listed: set[tuple[str, bool]] = set()
        self.calc_failed: set[tuple[str, bool]] = set()
        self.calc_working: dict[bool, bool | None] = {False: None, True: None}
        self.holders_cache: dict[tuple, Holders] = {}
        self.subjects: dict[str, dict | None] = dict.fromkeys(SUBJECT_ABSENT)
        self.pick: dict[str, str] = {}
        self.pool: dict[str, list[str]] = {}
        self.ids: dict[str, list[int]] = {}
        self.scalars: dict[str, Any] = {}
        self.names: list[str] = []
        self.labels: list[str] = []
        self.formulas: list[str] = []
        self.species: dict[str, Any] = {}
        self.reaction: dict[str, Any] = {}
        self.thermo_target: dict[str, Any] = {"kind": "equilibrium_ensemble"}
        self.kinetics_window: tuple[float, float] | None = None
        self.fit_ranges: dict[str, dict[str, Any]] = {}
        self.network_fits: list[dict[str, Any]] = []
        self.conformer: dict[str, str] | None = None
        self.energy_subject: dict[str, Any] | None = None
        self.calc_by_type: dict[str, list[int]] = {}
        self.errors: list[dict[str, str]] = []
        self.sha256: str | None = None
        self.release_artifact_path: str | None = None
        self.method_handle: str | None = None
        self.basis_handle: str | None = None
        self.ordering_ref: str | None = None
        self.solve_detail: dict | None = None
        self.reference_thermo_entry: str | None = None
        self.no_target_entry: str | None = None
        self.manifests: dict[tuple[str, str], Any] = {}
        self.listing: dict[str, int | str] = {}

    # -- requests ----------------------------------------------------------

    def declared(self, method: str, path: str) -> set[str]:
        route = self.routes.get((method, path))
        if route is None:
            route = next(
                (r for r in self.routes.values() if r.method == method and r.path_params and self.matches(r.path, path)),
                None,
            )
        return route.query_names if route else set()

    @staticmethod
    def matches(template: str, path: str) -> bool:
        pattern = "^" + re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(template)) + "$"
        return re.match(pattern, path) is not None

    def get(self, path: str, **params: Any) -> Any:
        declared = self.declared("GET", path)
        use = {k: v for k, v in params.items() if k not in OPTIONAL_COMMON or k in declared}
        reply = self.runner.call("GET", path, params=use)
        if not reply.ok:
            return None
        body = reply.json()
        self.harvest(body)
        return body

    # -- what has been seen ------------------------------------------------

    def harvest(self, node: Any) -> None:
        if isinstance(node, str):
            for match in REF_RE.finditer(node):
                refs = self.pool.setdefault(match.group(1), [])
                if match.group(0) not in refs:
                    refs.append(match.group(0))
        elif isinstance(node, dict):
            for name, value in node.items():
                if isinstance(value, int) and not isinstance(value, bool) and name.endswith("_id"):
                    known = self.ids.setdefault(name, [])
                    if value not in known:
                        known.append(value)
                elif name in SCALAR_KEYS and isinstance(value, str) and value:
                    self.scalars.setdefault(name, value)
                elif name in {"names", "species_names"} and isinstance(value, list):
                    for item in value:
                        text = item.get("name") if isinstance(item, dict) else item
                        if isinstance(text, str) and text not in self.names:
                            self.names.append(text)
                elif name in {"species_entry_label", "formula"} and isinstance(value, str) and value:
                    kept = self.labels if name == "species_entry_label" else self.formulas
                    if value not in kept:
                        kept.append(value)
                elif isinstance(value, list) and value and all(isinstance(i, dict) and isinstance(i.get("id"), int) for i in value):
                    listed = self.ids.setdefault(name, [])
                    listed.extend(i["id"] for i in value if i["id"] not in listed)
                self.harvest(value)
        elif isinstance(node, list):
            for item in node:
                self.harvest(item)

    def note_route_reply(self, route: Route, reply: Reply, *, variant: bool = False) -> None:
        """A list route names the ids its detail routes take: keep them, and whether the default list could be read.

        A variant's reply adds ids but never changes the status noted for the list.
        """
        last = route.path.rsplit("/", 1)[-1]
        if route.method != "GET" or last.startswith("{") or route.path.startswith(SCI + "/"):
            return
        if not variant:
            self.listing[last] = reply.status
        body = reply.json() if reply.ok else None
        lists = [body] if isinstance(body, list) else [body.get("items"), body.get("reference_items")] if isinstance(body, dict) else []
        bucket = self.ids.setdefault(last, [])
        for items in lists:
            if isinstance(items, list):
                bucket.extend(i["id"] for i in items if isinstance(i, dict) and isinstance(i.get("id"), int) and i["id"] not in bucket)

    def ref(self, kind: str) -> str | None:
        if kind in self.pick:
            return self.pick[kind]
        pool = self.pool.get(KIND_PREFIX.get(kind, ""), [])
        return pool[0] if pool else None

    # -- discovery ---------------------------------------------------------

    def discover(self) -> None:
        """Run each step; a step that cannot read its response is recorded and the others still run."""
        for step, path in (
            (self._species, f"{SCI}/species/browse"),
            (self._reactions, f"{SCI}/reactions/browse"),
            (self._transition_states, f"{SCI}/transition-states/browse"),
            (self._networks, f"{SCI}/networks/browse"),
            (self._transport, f"{SCI}/transport/search"),
            (self._artifacts, f"{SCI}/artifacts/search"),
            (self._releases, f"{SCI}/releases"),
            (self._catalogue, f"{SCI}/methods"),
            (self._conformers, f"{SCI}/conformers/search"),
            (self._relative_energies, f"{SCI}/conformers/search"),
            (self._calculations, f"{API}/calculations"),
        ):
            try:
                step()
            except Exception as exc:
                self.errors.append({"method": "GET", "path": path, "exception": type(exc).__name__})

    def _species(self) -> None:
        body = self.get(f"{SCI}/species/browse", include_reference=True, limit=50)
        if not isinstance(body, dict):
            return
        entries = []
        for record in body.get("records", []):
            for entry in record.get("entries", []):
                entries.append((entry, record))
        with_thermo = [pair for pair in entries if pair[0].get("availability", {}).get("has_thermo")]
        probe = (with_thermo or entries)[: self.max_probe]
        state: dict[str, Any] = {"best": None, "targets": {}}
        self._probe_thermo(probe, state)
        best = state["best"]
        if (best is None or best[0] < 2 or self.reference_thermo_entry is None or self.no_target_entry is None):
            seen = {pair[0].get("species_entry_ref") for pair in probe}
            self._probe_thermo(self._thermo_listing(seen), state)
        best, targets = state["best"], state["targets"]
        chosen = best[1:] if best else (entries[0] if entries else None)
        if chosen:
            entry, record = chosen
            self.thermo_target = targets.get(entry["species_entry_ref"]) or {"kind": "equilibrium_ensemble"}
            self.pick["species_entry"] = entry["species_entry_ref"]
            if record.get("species_ref"):
                self.pick["species"] = record["species_ref"]
            self.species = {
                "smiles": record.get("canonical_smiles"),
                "charge": record.get("charge"),
                "multiplicity": record.get("multiplicity"),
            }
            if best and best[0] >= 2:
                self.subjects["species_entry_multi_thermo"] = {
                    "ref": entry["species_entry_ref"],
                    "role": f"species entry with {best[0]} thermo records",
                }
        reference_entries = body.get("reference_entries", [])
        if reference_entries and reference_entries[0].get("entries"):
            self.subjects["species_entry_reference_only"] = {
                "ref": reference_entries[0]["entries"][0]["species_entry_ref"],
                "role": "species entry whose only records are reference tier",
            }

    def _probe_thermo(self, pairs: list[tuple[dict, dict]], state: dict[str, Any]) -> None:
        """Read each entry's thermo; note the entry with most records, the targets stated, and the subjects found."""
        for entry, record in pairs:
            ref = entry["species_entry_ref"]
            thermo = self.get(f"{SCI}/species-entries/{ref}/thermo", include_reference=True, limit=50)
            if not isinstance(thermo, dict):
                continue
            records = thermo.get("records", [])
            for item in records:
                if not states_target(item) and self.no_target_entry is None and item.get("thermo_ref"):
                    self.no_target_entry = ref
                    self.subjects["thermo_no_target"] = {"ref": ref, "role": "species entry with a thermo record that states no target"}
            for item in thermo.get("reference_records", []):
                if self.reference_thermo_entry is None and item.get("thermo_ref"):
                    self.reference_thermo_entry = ref
                    self.pick["reference_thermo"] = item["thermo_ref"]
                    self.subjects["reference_thermo"] = {"ref": item["thermo_ref"], "role": "reference-tier thermo record"}
            target = next((r.get("thermodynamic_target") for r in records if r.get("thermodynamic_target")), None)
            if isinstance(target, dict) and target.get("kind"):
                state["targets"][ref] = {k: target[k] for k in ("kind", "conformer_group_ref") if target.get(k)}
            if state["best"] is None or len(records) > state["best"][0]:
                state["best"] = (len(records), entry, record)

    def _thermo_listing(self, skip: set) -> list[tuple[dict, dict]]:
        """Entries the thermo list names, which the first page of species may not show: the fullest, one stating no target, one with reference thermo."""
        path = f"{SCI}/analytics/thermo"
        body = self.get(path, include_reference=True, limit=200) if self.sendable("GET", path) else None
        if not isinstance(body, dict):
            return []
        counts: dict[str, int] = {}
        untargeted: list[str] = []
        for row in body.get("records") or []:
            ref = row.get("species_entry_ref") if isinstance(row, dict) else None
            if isinstance(ref, str):
                counts[ref] = counts.get(ref, 0) + 1
                if not states_target(row) and ref not in untargeted:
                    untargeted.append(ref)
        reference = [r.get("species_entry_ref") for r in body.get("reference_records") or [] if isinstance(r, dict)]
        wanted: list[str] = []
        for ref in (*sorted(counts, key=lambda r: -counts[r])[:2], *untargeted[:1], *reference[:1]):
            if isinstance(ref, str) and ref not in wanted and ref not in skip:
                wanted.append(ref)
        pairs = []
        for ref in wanted[: self.max_probe]:
            found = self.get(f"{SCI}/species/search", species_entry_ref=ref, limit=1) if self.sendable("GET", f"{SCI}/species/search") else None
            rows = found.get("records", []) if isinstance(found, dict) else []
            record = rows[0] if rows else {}
            entry = next((e for e in record.get("entries", []) if e.get("species_entry_ref") == ref), {"species_entry_ref": ref})
            pairs.append((entry, record))
        return pairs

    def _reactions(self) -> None:
        body = self.get(f"{SCI}/reactions/browse", include_reference=True, limit=50)
        records = body.get("records", []) if isinstance(body, dict) else []
        if not records:
            return
        flagged = [r for r in records if r.get("availability", {}).get("has_kinetics")]
        probe = [(record, None) for record in (flagged or records)[: self.max_probe]]
        chosen = self._with_kinetics(probe) or self._with_kinetics(self._kinetics_listing({r["reaction_entry_ref"] for r, _ in probe})) or records[0]
        self.pick["reaction_entry"] = chosen["reaction_entry_ref"]
        if chosen.get("reaction_ref"):
            self.pick["reaction"] = chosen["reaction_ref"]
        reactants = sorted(chosen.get("reactants", []), key=lambda p: p.get("participant_index", 0))
        products = sorted(chosen.get("products", []), key=lambda p: p.get("participant_index", 0))
        self.reaction = {
            "reactant_entries": [p["species_entry_ref"] for p in reactants if p.get("species_entry_ref")],
            "reactant_smiles": [p["smiles"] for p in reactants if p.get("smiles")],
            "product_smiles": [p["smiles"] for p in products if p.get("smiles")],
        }

    def _with_kinetics(self, pairs: list[tuple[dict, dict | None]]) -> dict | None:
        """The first reaction record whose kinetics read lists a record, noting its temperature range.

        The range is the read's own; failing that, the one the list row it was found by states.
        """
        for record, row in pairs:
            kinetics = self.get(f"{SCI}/reaction-entries/{record['reaction_entry_ref']}/kinetics", include_reference=True, limit=5)
            if isinstance(kinetics, dict) and kinetics.get("records"):
                self.kinetics_window = record_window(kinetics["records"]) or row_window(row)
                self.subjects["reaction_entry_with_kinetics"] = {
                    "ref": record["reaction_entry_ref"],
                    "role": "reaction entry with a kinetics record",
                }
                return record
        return None

    def _kinetics_listing(self, skip: set) -> list[tuple[dict, dict | None]]:
        """Reactions the kinetics list names, which the first page of reactions may not show, each with its list row."""
        path = f"{SCI}/analytics/kinetics"
        body = self.get(path, limit=200) if self.sendable("GET", path) else None
        rows = [r for r in (body.get("records") or []) if isinstance(r, dict)] if isinstance(body, dict) else []
        pairs: list[tuple[dict, dict | None]] = []
        taken = set(skip)
        for row in rows:
            ref = row.get("reaction_entry_ref")
            if not isinstance(ref, str) or ref in taken or len(pairs) >= 3:
                continue
            taken.add(ref)
            search = f"{SCI}/reactions/search"
            found = self.get(search, reaction_entry_ref=ref, limit=1) if self.sendable("GET", search) else None
            matches = found.get("records", []) if isinstance(found, dict) else []
            pairs.append((matches[0] if matches else {"reaction_entry_ref": ref}, row))
        return pairs

    def _transition_states(self) -> None:
        body = self.get(f"{SCI}/transition-states/browse", include_reference=True, limit=20)
        records = body.get("records", []) if isinstance(body, dict) else []
        if not records:
            return
        first = records[0]
        ts = first.get("transition_state", {}).get("transition_state_ref")
        tse = first.get("transition_state_entry", {}).get("transition_state_entry_ref")
        if ts:
            self.pick["transition_state"] = ts
            self.subjects["transition_state"] = {"ref": ts, "role": "transition state"}
        if tse:
            self.pick["transition_state_entry"] = tse

    def _networks(self) -> None:
        body = self.get(f"{SCI}/networks/browse", include_reference=True, limit=20)
        records = body.get("records", []) if isinstance(body, dict) else []
        if not records:
            return
        with_solve = [r for r in records if r.get("evidence_summary", {}).get("solve_count")]
        network = (with_solve or records)[0]["network"]["network_ref"]
        self.pick["network"] = network
        self.subjects["network"] = {"ref": network, "role": "network" + (" with a solve" if with_solve else "")}
        self.network_fits = []
        fits = self.get(f"{SCI}/network-kinetics/search", include_reference=True, limit=50, network_ref=network)
        for row in fits.get("records", []) if isinstance(fits, dict) else []:
            fit = self.note_fit(row.get("network_kinetics"))
            if fit:
                self.network_fits.append(fit)
        if self.network_fits:
            self.pick["network_kinetics"] = self.network_fits[0]["ref"]
        route = self.routes.get(("GET", f"{SCI}/network-solves/search"))
        if route is None:
            return
        for query in ({"network_ref": network}, {"has_kinetics": True}):
            solves = self.get(route.path, include_reference=True, limit=5, **query)
            rows = solves.get("records", []) if isinstance(solves, dict) else []
            for row in rows[: self.max_probe]:
                try:
                    solve = row["network_solve"]["network_solve_ref"]
                    detail = self.get(f"{SCI}/network-solves/{solve}", include=["all"])
                    record = detail.get("record") if isinstance(detail, dict) else None
                    usable = not network_facts(record)[1]
                except (KeyError, TypeError, AttributeError, IndexError):
                    self.errors.append({"method": "GET", "path": f"{SCI}/network-solves/{{network_solve_ref_or_id}}", "exception": "MalformedSolve"})
                    continue
                if "network_solve" not in self.pick or usable:
                    self.pick["network_solve"] = solve
                    self.subjects["network_solve"] = {"ref": solve, "role": "network solve"}
                    self.solve_detail = record
                if usable:
                    return
            if rows:
                break

    def _transport(self) -> None:
        """Find a transport record, in the list of records or of reference-tier records the search answers.

        The search needs a filter, so each evidence flag it declares is tried in turn.
        """
        route = self.routes.get(("GET", f"{SCI}/transport/search"))
        if route is None or route.kind != "read":
            return
        flags = [flag for flag in TRANSPORT_FLAGS if flag in route.query_names]
        for flt in [{flag: True} for flag in flags] + [{flag: False} for flag in flags]:
            body = self.get(route.path, include_reference=True, limit=5, **flt)
            for key, role in (("records", "transport record"), ("reference_records", "reference-tier transport record")):
                found = refs_in(body.get(key) or [], "transport") if isinstance(body, dict) else []
                if found:
                    self.pick["transport"] = found[0]
                    self.subjects["transport"] = {"ref": found[0], "role": role}
                    return

    def _artifacts(self) -> None:
        body = self.get(f"{SCI}/artifacts/search", include_reference=True, limit=5, has_sha256=True)
        rows = body.get("records", []) if isinstance(body, dict) else []
        if rows:
            calculation = rows[0].get("calculation", {}).get("calculation_ref")
            self.sha256 = rows[0].get("artifact", {}).get("sha256")
            if calculation:
                self.pick["calculation"] = calculation
                self.subjects["calculation_with_artifacts"] = {"ref": calculation, "role": "calculation with stored artifacts"}

    def _releases(self) -> None:
        body = self.get(f"{SCI}/releases", limit=5)
        found = refs_in(body.get("records", []), "release") if isinstance(body, dict) else []
        if not found:
            return
        self.pick["release"] = found[0]
        self.subjects["release"] = {"ref": found[0], "role": "citable release"}
        manifest = self.get(f"{SCI}/releases/{found[0]}/manifest")
        path = find_first(manifest, ("path",)) if manifest else None
        self.release_artifact_path = path if isinstance(path, str) else None

    @staticmethod
    def unsafe_artifact_path(path: str) -> bool:
        """A path with an empty, ``.`` or ``..`` segment, or a leading ``/``, could resolve to another route."""
        return path.startswith("/") or any(part in {"", ".", ".."} for part in path.split("/"))

    def _catalogue(self) -> None:
        for path, attr in ((f"{SCI}/methods", "method_handle"), (f"{SCI}/basis-sets", "basis_handle")):
            body = self.get(path)
            rows = body.get("records", []) if isinstance(body, dict) else []
            if rows and isinstance(rows[0].get("key"), str):
                setattr(self, attr, rows[0]["key"])
        body = self.get(f"{SCI}/selection-orderings")
        rows = body.get("records", []) if isinstance(body, dict) else []
        if rows and isinstance(rows[0].get("ordering_ref"), str):
            self.ordering_ref = rows[0]["ordering_ref"]

    def _conformers(self) -> None:
        candidates = [self.pick.get("species_entry")] + [
            s["ref"] for s in (self.subjects["species_entry_multi_thermo"],) if s
        ]
        candidates += self.pool.get("spe", [])
        seen: list[str] = []
        for entry in candidates:
            if entry and entry not in seen:
                seen.append(entry)
        for entry in seen[: self.max_probe]:
            body = self.get(f"{SCI}/conformers/search", species_entry_ref=entry, limit=5)
            rows = body.get("records", []) if isinstance(body, dict) else []
            if rows and rows[0].get("conformer_group", {}).get("conformer_group_ref"):
                group = rows[0]["conformer_group"]["conformer_group_ref"]
                self.conformer = {"species_entry": entry, "conformer_group": group}
                self.pick["conformer_group"] = group
                self.subjects["conformer_group"] = {"ref": group, "role": "conformer group"}
                return

    def note_fit(self, fit: Any) -> dict[str, Any] | None:
        """A network kinetics fit's ref and validity range, kept when all four bounds are numbers."""
        if not isinstance(fit, dict) or not isinstance(fit.get("network_kinetics_ref"), str):
            return None
        bounds = {key: fit.get(key) for key in ("tmin_k", "tmax_k", "pmin_bar", "pmax_bar")}
        if not all(_number(value) for value in bounds.values()):
            return None
        noted = {"ref": fit["network_kinetics_ref"], **bounds}
        self.fit_ranges[noted["ref"]] = noted
        return noted

    def fit_range(self, ref: str) -> dict[str, Any] | None:
        if ref not in self.fit_ranges:
            body = self.get(f"{SCI}/network-kinetics/{ref}")
            record = body.get("record") if isinstance(body, dict) else None
            self.note_fit(record.get("network_kinetics") if isinstance(record, dict) else None)
        return self.fit_ranges.get(ref)

    def _calculations(self) -> None:
        """List calculations of each type, so a sub-result route is asked about a calculation of the right type."""
        route = self.routes.get(("GET", f"{API}/calculations"))
        if route is None or "type" not in route.query_names:
            return
        schema = next(p.get("schema", {}) for p in route.query_params if p["name"] == "type")
        for kind in self.enum_values(schema) or list(CALCULATION_TYPES):
            body = self.get(route.path, type=kind, limit=min(self.max_probe, 100))
            items = body.get("items") if isinstance(body, dict) else None
            ids = [i["id"] for i in items or [] if isinstance(i, dict) and isinstance(i.get("id"), int)]
            if ids:
                self.calc_by_type[kind] = ids

    def calc_search_types(self, legacy: bool = False) -> list[str]:
        route = self.routes.get(("GET", CALCULATION_LIST if legacy else CALCULATION_SEARCH))
        name = "type" if legacy else "calculation_type"
        param = next((p for p in route.query_params if p["name"] == name), None) if route else None
        return (self.enum_values(param.get("schema", {})) if param else []) or list(CALCULATION_TYPES)

    def calc_unreadable(self, kind: str, legacy: bool) -> None:
        """A read that failed: the first one of its source means the source is unusable, a later one skips the rest of the type."""
        self.calc_listed.add((kind, legacy))
        if self.calc_working[legacy] is None:
            self.calc_working[legacy] = False
        else:
            self.calc_failed.add((kind, legacy))

    def read_calc_page(self, kind: str, legacy: bool = False) -> None:
        """Read the next page of one calculation type, newest first; the pages are kept, so a page is asked for once.

        The scientific search shows the sections of 50 calculations per page. The legacy list shows ids only,
        oldest first, so its pages are taken from the end.
        """
        if legacy:
            self.read_id_page(kind)
            return
        pages = self.calc_pages.setdefault(kind, [])
        params = {"calculation_type": kind, "limit": SEARCH_PAGE, "offset": len(pages) * SEARCH_PAGE}
        reply = self.runner.call("GET", CALCULATION_SEARCH, params=params)
        body = reply.json() if reply.ok else None
        records = body.get("records") if isinstance(body, dict) else None
        if not isinstance(records, list):
            self.calc_unreadable(kind, False)
            return
        self.calc_working[False] = True
        pages.append([row for row in map(calc_row, records) if row])
        if len(records) < SEARCH_PAGE:
            self.calc_listed.add((kind, False))

    def read_id_page(self, kind: str) -> None:
        pages = self.calc_id_pages.setdefault(kind, [])
        if kind not in self.calc_totals:
            reply = self.runner.call("GET", CALCULATION_LIST, params={"type": kind, "limit": 1})
            body = reply.json() if reply.ok else None
            total = body.get("total") if isinstance(body, dict) else None
            if not isinstance(total, int) or isinstance(total, bool):
                self.calc_unreadable(kind, True)
                return
            self.calc_totals[kind] = total
        remaining = self.calc_totals[kind] - len(pages) * SEARCH_PAGE
        if remaining <= 0:
            self.calc_listed.add((kind, True))
            return
        size = min(SEARCH_PAGE, remaining)
        reply = self.runner.call("GET", CALCULATION_LIST, params={"type": kind, "skip": remaining - size, "limit": size})
        body = reply.json() if reply.ok else None
        items = body.get("items") if isinstance(body, dict) else None
        if not isinstance(items, list):
            self.calc_unreadable(kind, True)
            return
        self.calc_working[True] = True
        pages.append(sorted((i["id"] for i in items if isinstance(i, dict) and isinstance(i.get("id"), int)), reverse=True))
        if size == remaining:
            self.calc_listed.add((kind, True))

    def read_calc_detail(self, ident: int) -> CalcRow | None:
        """A calculation's ref and sections by integer id; read once. ``None`` when the read failed."""
        if ident not in self.calc_detail:
            reply = self.runner.call("GET", f"{SCI}/calculations/{ident}")
            body = reply.json() if reply.ok else None
            row = calc_row(body.get("record") if isinstance(body, dict) else None, ident)
            self.calc_detail[ident] = row
            if row is None and not any(self.calc_detail.values()):
                self.calc_working[True] = False
        return self.calc_detail[ident]

    def holders(self, flag: str, types: tuple[str, ...], strict: bool, legacy: bool = False) -> Holders:
        """Calculations whose ``available_sections`` has ``flag`` set: ``types`` are searched first, newest first.

        At most ``max_calc_pages`` pages of 50 calculations are examined, cached pages included; a page or a
        calculation read for one flag is reused, not read again, by the next. ``legacy`` asks for integer ids, which
        the scientific reads hide, from the legacy list and reads each calculation's sections by that id.
        """
        key = (flag, types, strict, legacy)
        if key not in self.holders_cache:
            self.holders_cache[key] = self.find_holders(flag, types, strict, legacy)
        return self.holders_cache[key]

    def find_holders(self, flag: str, types: tuple[str, ...], strict: bool, legacy: bool = False) -> Holders:
        listed = self.calc_search_types(legacy)
        order = [kind for kind in [*types, *([] if strict else listed)] if kind in listed]
        order = list(dict.fromkeys(order))
        seen: set[Any] = set()
        found: list[CalcRow] = []
        budget = self.max_calc_pages
        stop = "exhausted"
        limit = max(self.max_probe, 1)
        for kind in order:
            index = 0
            while self.calc_working[legacy] is not False:
                pages = (self.calc_id_pages if legacy else self.calc_pages).setdefault(kind, [])
                if index >= len(pages) and (kind, legacy) in self.calc_listed:
                    break
                if budget <= 0:
                    stop = "budget"
                    break
                if index >= len(pages):
                    self.read_calc_page(kind, legacy)
                    continue
                budget -= 1
                for item in pages[index]:
                    row = self.read_calc_detail(item) if legacy else item
                    if row is None:
                        self.calc_failed.add((kind, legacy))
                        if self.calc_working[legacy] is False:
                            break
                        continue
                    if row.ref not in seen:
                        seen.add(row.ref)
                        if row.sections.get(flag) is True:
                            found.append(row)
                            if len(found) >= limit:
                                break
                index += 1
                if found:
                    return Holders(found[:limit], len(seen), "found")
            if self.calc_working[legacy] is False:
                return Holders([], 0, "unavailable")
            if stop == "budget":
                break
        if stop == "exhausted" and any((kind, legacy) in self.calc_failed for kind in order):
            stop = "failed"
        return Holders([], len(seen), stop)

    def subresult_search(self, route: Route) -> tuple[str, str, bool, bool, Holders] | None:
        """The sub-result name, its section flag, whether only its own types can hold it, whether the route is
        scientific, and the cached holder search; ``None`` when the route is not a sub-result route or the instance
        has no usable way to list calculations and read their sections.
        """
        shape = sub_result_shape(route)
        if shape is None:
            return None
        name, scientific = shape
        if scientific:
            usable = self.sendable("GET", CALCULATION_SEARCH)
        else:
            usable = self.sendable("GET", CALCULATION_LIST) and self.sendable("GET", CALCULATION_DETAIL)
        if not usable:
            return None
        flag, strict = SUBRESULT_FLAGS[name]
        holders = self.holders(flag, SUBRESULT_TYPES.get(name, ()), strict, not scientific)
        if holders.stop == "unavailable":
            return None
        return name, flag, strict, scientific, holders

    def none_held(self, flag: str, strict: bool, name: str, holders: Holders) -> str:
        """Which calculations a search covered and found none holding ``flag``: the count, its type, and why it stopped."""
        noun = (f"{SUBRESULT_TYPES[name][0]} " if strict else "") + "calculation" + ("" if holders.checked == 1 else "s")
        label = section_words(flag)
        reason = f"{holders.checked} {noun} "
        if holders.stop == "exhausted":
            return reason + f"listed has {label} among its available sections"
        why = f"it stopped at its limit of {self.max_calc_pages} pages of {SEARCH_PAGE}" if holders.stop == "budget" else "a read could not be completed"
        return reason + f"examined has {label} among its available sections; {why}"

    def subresult_subjects(self, route: Route) -> list[str] | None:
        """Values of the calculation parameter of a sub-result route that name calculations holding the result.

        ``None`` when the route is not a sub-result route, the instance has no usable way to list calculations and
        read their sections, or the route answers 200 for a calculation that holds nothing.
        """
        search = self.subresult_search(route)
        if search is None:
            return None
        name, flag, strict, scientific, holders = search
        values = [row.ref if scientific else str(row.calculation_id) for row in holders.rows]
        if values:
            return values
        if holders.stop == "found" or name in SUBRESULT_ALWAYS_ANSWERED:
            return None
        raise Skip("no_holder_found", None, "none of the " + self.none_held(flag, strict, name, holders))

    def subresult_note(self, route: Route, reply: Reply) -> str | None:
        """What to say beside a sub-result answer given for a calculation the holder search found not to hold it.

        Built from the cached search, so it asks for nothing. The whole instance is named only when every calculation
        of the relevant type was read.
        """
        search = self.subresult_search(route) if reply.ok else None
        if search is None or search[4].rows or search[4].stop == "found":
            return None
        name, flag, strict, _, holders = search
        if holders.stop == "exhausted":
            label = section_words(flag)
            noun = (f"{SUBRESULT_TYPES[name][0]} " if strict else "") + "calculation" + ("" if holders.checked == 1 else "s")
            text = f"None of the {holders.checked} {noun} on this instance has {label} among its available sections, so this is the answer for a calculation that has none"
        else:
            text = f"None of the {self.none_held(flag, strict, name, holders)}, so the calculation shown is not known to hold one"
        body = reply.json()
        status = body.get("status") if isinstance(body, dict) else None
        return text + (f" (status {status})." if isinstance(status, str) else ".")

    RELATIVE_ENERGIES = f"{SCI}/species-entries/{{species_entry_ref}}/conformers/relative-energies"

    def sendable(self, method: str, template: str) -> bool:
        """Whether a route is in the document and classed a read, which every POST the script sends must be."""
        route = self.routes.get((method, template))
        return route is not None and route.kind == "read"

    def _relative_energies(self) -> None:
        """Find a conformer group and a level at which it has an energy, by asking the relative-energies route.

        Candidates come from the conformer search, which lists the levels of each group's calculations; the first one
        the route answers with a reference value is kept. When none does, the first candidate stands, so the example
        shows what a user gets from this instance.
        """
        if not self.sendable("POST", self.RELATIVE_ENERGIES) or ("GET", f"{SCI}/conformers/search") not in self.routes:
            return
        search = self.routes[("GET", f"{SCI}/conformers/search")]
        rows: list = []
        flags = [{flag: True} for flag in SEARCH_FLAGS if flag in search.query_names]
        for flt in flags + self.search_filters(search.query_names, search.query_params):
            body = self.get(search.path, limit=50, **flt)
            rows = body.get("records", []) if isinstance(body, dict) else []
            if rows:
                break
        candidates: list[dict[str, str]] = []
        for row in rows:
            group = row.get("conformer_group", {}).get("conformer_group_ref")
            entry = row.get("species", {}).get("species_entry_ref")
            by_kind = row.get("evidence_summary", {}).get("levels_of_theory", {})
            kinds = sorted(by_kind, key=lambda kind: (kind != "sp", kind))
            levels = list(
                dict.fromkeys(
                    lot["level_of_theory_ref"]
                    for kind in kinds
                    for lot in by_kind[kind]
                    if lot.get("level_of_theory_ref") and not lot.get("composite_scheme")
                )
            )
            for ref in levels:
                if group and entry:
                    found = {"species_entry": entry, "conformer_group": group, "level": ref}
                    other = next((level for level in levels if level != ref), None)
                    if other:
                        found["other_level"] = other
                    if found not in candidates:
                        candidates.append(found)
        fallback = None
        for candidate in candidates[: self.max_probe]:
            path = self.RELATIVE_ENERGIES.format(species_entry_ref=quote(candidate["species_entry"], safe=""))
            reply = self.runner.call("POST", path, body=relative_energy_request(candidate["conformer_group"], candidate["level"]))
            answer = reply.json() if reply.ok else None
            answer = answer if isinstance(answer, dict) else {}
            outcome = answer.get("outcome")
            if outcome == "relative_energies":
                recipe = established_recipe(answer.get("level", {}).get("recipe_facts"))
                self.energy_subject = {**candidate, "recipe": recipe} if recipe else candidate
                return
            if outcome == "reference_only" and fallback is None:
                fallback = candidate
        self.energy_subject = fallback or (candidates[0] if candidates else None)

    # -- filling a route ---------------------------------------------------

    def id_keys(self, path: str, param: str) -> list[str]:
        parts = path.split("/")
        segment = parts[3] if len(parts) > 3 else ""
        if param == "solve_id":
            return ["solves"]
        if param == "channel_id":
            return ["channels"]
        if segment == "species-entries":
            return ["species_entry_id"]
        if segment == "reaction-entries":
            return ["reaction_entry_id"]
        if segment == "transition-states" and "/entries/" in path:
            return ["transition_state_entry_id", "entries", "transition_state_entries"]
        return [segment]

    def id_candidates(self, route: Route, param: str) -> list[int]:
        """Ids a detail route can be asked about: for a calculation sub-result, those of a type that can hold it first."""
        ids: list[int] = []
        parts = route.path.split("/")
        if len(parts) > 5 and parts[3] == "calculations":
            for kind in SUBRESULT_TYPES.get(parts[5], ()):
                ids += self.calc_by_type.get(kind, [])
        for key in self.id_keys(route.path, param):
            ids += self.ids.get(key, [])
        if len(parts) > 3 and parts[3] == "calculations":
            for found in self.calc_by_type.values():
                ids += found
        return list(dict.fromkeys(ids))

    def id_kind(self, path: str, param: str) -> str:
        key = self.id_keys(path, param)[0]
        if key == "solves":
            return "network_solve"
        if key == "channels":
            return "network_channel"
        if key.endswith("_entry_id"):
            return key[: -len("_id")]
        if key == "transition_state_entry_id":
            return "transition_state_entry"
        return SEGMENT_KIND.get(key, key.replace("-", "_"))

    def path_value(self, route: Route, name: str) -> str:
        scientific = route.path.startswith(SCI + "/")
        if name == "sha256":
            if self.sha256:
                return self.sha256
            raise Skip("no_subject", "calculation_with_artifacts")
        if name == "artifact_path":
            if self.release_artifact_path is None:
                raise Skip("no_subject", "release")
            if self.unsafe_artifact_path(self.release_artifact_path):
                raise Skip("unsafe_artifact_path", None, "the release manifest names an artifact path with an empty, '.' or '..' segment or a leading '/'")
            return self.release_artifact_path
        if name in {"calculation_id", "calculation_ref_or_id"}:
            found = self.subresult_subjects(route)
            if found:
                return found[0]
        if name == "ordering_ref":
            if self.ordering_ref:
                return self.ordering_ref
            raise Skip("no_subject", "selection_ordering")
        if name in {"method_handle", "basis_set_handle"}:
            handle = self.method_handle if name == "method_handle" else self.basis_handle
            if handle:
                return handle
            raise Skip("no_subject", "method" if name == "method_handle" else "basis_set")
        if scientific and name in PARAM_KIND:
            kind = PARAM_KIND[name]
            if kind == "species_entry" and "/relative-energies" in route.path and self.energy_subject:
                return self.energy_subject["species_entry"]
            if kind == "species_entry" and self.conformer and ("/conformers" in route.path or "/calculations/select" in route.path):
                return self.conformer["species_entry"]
            value = self.ref(kind)
            if value:
                return value
            raise Skip("no_subject", kind)
        keys = self.id_keys(route.path, name)
        candidates = self.id_candidates(route, name)
        if candidates:
            return str(candidates[0])
        state = self.listing.get(keys[0])
        kind = self.id_kind(route.path, name)
        if state is not None and not (isinstance(state, int) and 200 <= state < 300):
            raise Skip("non_2xx", kind, f"no id to use: the list route that names ids answered {state}")
        raise Skip("no_subject", kind)

    def query_value(self, name: str) -> Any:
        s = self.species
        table: dict[str, Callable[[], Any]] = {
            "smiles": lambda: s.get("smiles"),
            "query_smiles": lambda: s.get("smiles"),
            "charge": lambda: s.get("charge"),
            "multiplicity": lambda: s.get("multiplicity"),
            "q": lambda: next(iter(self.name_queries()), None),
            "species_entry_id": lambda: next(iter(self.ids.get("species_entry_id", [])), None),
            "reaction_entry_id": lambda: next(iter(self.ids.get("reaction_entry_id", [])), None),
            "species_entry_ids": lambda: (self.ids.get("species_entry_id") or [])[:2] or None,
            "geom_hash": lambda: self.scalars.get("geom_hash"),
            "reactants": lambda: self.reaction.get("reactant_smiles") or None,
            "products": lambda: self.reaction.get("product_smiles") or None,
            "method": lambda: self.scalars.get("method"),
            "basis": lambda: self.scalars.get("basis"),
            "type": lambda: "opt",
        }
        getter = table.get(name)
        return getter() if getter else None

    def name_queries(self) -> list[str]:
        """Queries for the name search, from what the instance showed of its species: names, then labels, then formulas."""
        return list(dict.fromkeys(text for text in (*self.names, *self.labels, *self.formulas) if valid_name_query(text)))

    def enum_values(self, schema: dict) -> list[str]:
        schema = self.schemas.get(schema["$ref"].rsplit("/", 1)[-1], {}) if "$ref" in schema else schema
        for option in [schema, *schema.get("anyOf", [])]:
            if "$ref" in option:
                option = self.schemas.get(option["$ref"].rsplit("/", 1)[-1], {})
            if isinstance(option.get("enum"), list):
                return [v for v in option["enum"] if isinstance(v, str)]
        return []

    def search_filters(self, declared: set[str], params: list[dict] | None = None) -> list[dict]:
        out: list[dict] = []
        for name, kind in SEARCH_REF_PARAMS:
            if name in declared and self.ref(kind):
                out.append({name: self.ref(kind)})
        if "smiles" in declared and self.species.get("smiles"):
            out.append({"smiles": self.species["smiles"]})
        out.extend({flag: True} for flag in SEARCH_FLAGS if flag in declared)
        out.append({})
        for param in params or []:
            if param["name"] in self.ENUM_FILTERS:
                values = self.enum_values(param.get("schema", {}))[:10]
                if values:
                    out.extend({param["name"]: value} for value in values)
                    break
        return out

    #: Searches that hold a catalogue of kinds can be found by asking for each kind.
    ENUM_FILTERS = frozenset({"scheme_kind", "scale_kind", "model_kind", "kind"})


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------


def thermo_body(ctx: Context) -> dict:
    return {"target": dict(ctx.thermo_target)}


def kinetics_body(ctx: Context) -> dict:
    if not ctx.reaction.get("reactant_entries"):
        raise Skip("no_subject", "reaction_entry")
    if ctx.kinetics_window is None:
        raise Skip("unfillable_body", None, "the kinetics record states no temperature range to select within")
    low, high = inner_range(*ctx.kinetics_window)
    return {
        "reactant_side": ctx.reaction["reactant_entries"],
        "target": {"kind": "whole_reaction"},
        "coefficient_basis": "elementary_coefficient",
        "temperature_min_k": low,
        "temperature_max_k": high,
        "pressure": {"kind": "independent"},
    }


def statmech_body(ctx: Context) -> dict:
    if not ctx.conformer:
        raise Skip("no_subject", "conformer_group")
    return {
        "intent": "qualify",
        "task": "within_basin_thermal",
        "observable": "entropy",
        "target": {
            "kind": "species_entry",
            "species_entry_ref": ctx.conformer["species_entry"],
            "scope": {"kind": "basin", "conformer_group_ref": ctx.conformer["conformer_group"]},
            "isotope_convention": "entry_documented_masses",
            "electronic_scope": "entry_state",
            "stereochemical_scope": "entry_identity",
        },
        "conditions": {"temperature_domain_k": {"min": 298.15, "max": 500.0}, "normalization": "internal_only"},
    }


def evaluation_point(fits: list[dict[str, Any]]) -> tuple[float, float] | None:
    """A (temperature K, pressure bar) inside every fit's range, or inside the first fit's when they share no point.

    Temperature is the midpoint and pressure the geometric mean, since a fit spans orders of magnitude of pressure.
    """

    def inside(group: list[dict[str, Any]]) -> tuple[float, float] | None:
        t_low, t_high = max(f["tmin_k"] for f in group), min(f["tmax_k"] for f in group)
        p_low, p_high = max(f["pmin_bar"] for f in group), min(f["pmax_bar"] for f in group)
        if t_low > t_high or p_low > p_high:
            return None
        return (t_low + t_high) / 2, math.sqrt(p_low * p_high) if p_low > 0 else (p_low + p_high) / 2

    return (inside(fits) if fits else None) or (inside(fits[:1]) if fits else None)


def inner_range(low: float, high: float) -> tuple[float, float]:
    """The middle half of a range, which a request inside it is sure to fall in."""
    return low + 0.25 * (high - low), high - 0.25 * (high - low)


def inner_window(source: dict) -> dict[str, float]:
    """The middle half of a fit's or solve's temperature and pressure range."""
    out = {}
    for low, high in (("tmin_k", "tmax_k"), ("pmin_bar", "pmax_bar")):
        a, b = source.get(low), source.get(high)
        if a is None or b is None:
            return {}
        out[low], out[high] = inner_range(a, b)
    return out


def network_facts(record: dict | None) -> tuple[dict, list[str]]:
    """What a network selection request is built from, and the facts of the solve record that it does not state."""
    record = record or {}
    solve = record.get("network_solve") or {}
    determinations = solve.get("determinations") or []
    retained = ((solve.get("target") or {}).get("partition") or {}).get("retained")
    bath = [b["species_entry_ref"] for b in record.get("bath_gas") or [] if b.get("species_entry_ref")]
    window = inner_window(next((f for f in record.get("kinetics") or [] if f.get("tmin_k") is not None), solve))
    facts = {"determinations": determinations, "retained": retained, "bath": bath, "window": window}
    wanted = (("determination", determinations), ("retained states", retained), ("bath gas", bath), ("temperature and pressure range", window))
    return facts, [name for name, value in wanted if not value]


def network_body(ctx: Context) -> dict:
    if ctx.solve_detail is None:
        if ctx.pick.get("network_solve"):
            raise Skip("unfillable_body", None, "the network solve's detail could not be read")
        raise Skip("no_subject", "network_solve")
    facts, missing = network_facts(ctx.solve_detail)
    if missing:
        raise Skip("unfillable_body", None, "the network solve states no " + ", no ".join(missing) + ", which a selection request needs")
    determinations, retained, bath, window = facts["determinations"], facts["retained"], facts["bath"], facts["window"]
    observable = determinations[0].get("observable")
    if isinstance(observable, dict):
        basis, name, degeneracy = observable.get("coefficient_basis"), observable.get("observable"), observable.get("degeneracy_applied")
    else:
        basis, name, degeneracy = None, observable, None
    body = {
        "scope": "single_channel",
        "channel_key": determinations[0]["channel_key"],
        "observable": name or "product_resolved_coefficient",
        "coefficient_basis": basis or "kernel",
        "temperature_min_k": window["tmin_k"],
        "temperature_max_k": window["tmax_k"],
        "pressure_min_bar": window["pmin_bar"],
        "pressure_max_bar": window["pmax_bar"],
        "bath": {"components": [{"species_ref": bath[0]}]},
        "partition": {"retained": retained},
    }
    if degeneracy is not None:
        body["degeneracy_applied"] = degeneracy
    return body


def established_recipe(facts: Any) -> dict | None:
    """A recipe narrowing by one fact the energies' own protocol states, so a comparison has two different protocols."""
    by_name = {f["name"]: f for f in facts or [] if isinstance(f, dict) and f.get("state") == "known" and f.get("value")}
    for name in ("spin_treatment", "relativistic_treatment", "core_treatment"):
        if name in by_name:
            return {
                "version": 1,
                "source": {"origin": "producer_declared", "producer": "arc"},
                name: {"state": "known", "value": by_name[name]["value"]},
            }
    return None


def relative_energy_request(group: str, level: str) -> dict:
    return {
        "reference_conformer_ref": group,
        "energy_kind": "electronic_energy",
        "certificate": "local_minimum_any_surface",
        "level": {"level_of_theory_ref": level},
    }


def relative_energy_body(ctx: Context, *, compare: bool) -> dict:
    """The reference conformer and level found by discovery, at which the reference has an energy."""
    if not ctx.energy_subject:
        raise Skip("no_subject", "conformer_group")
    body = relative_energy_request(ctx.energy_subject["conformer_group"], ctx.energy_subject["level"])
    if not compare:
        return body
    level = body.pop("level")
    candidate: dict[str, Any] = {"level": level}
    if ctx.energy_subject.get("recipe"):
        candidate["recipe"] = ctx.energy_subject["recipe"]
    elif ctx.energy_subject.get("other_level"):
        candidate = {"level": {"level_of_theory_ref": ctx.energy_subject["other_level"]}}
    else:
        raise Skip(
            "unfillable_body",
            None,
            "the instance states no second protocol: the group's energies name one level and no recipe fact to narrow it by",
        )
    return {**body, "candidate": candidate, "reference": {"level": level}, "pairing": "same_basin"}


def export_selected_body(ctx: Context, runner_call: Callable[..., Reply], profile: str | None) -> dict:
    """The export of a network selection is the manifest the selection route wrote, and the node it picked."""
    network = ctx.ref("network")
    if not network:
        raise Skip("no_subject", "network")
    if not ctx.sendable("POST", f"{SCI}/networks/{{network_ref}}/kinetics/select/manifest"):
        raise Skip("unfillable_body", None, "the selection manifest route is not classed as a read")
    body = network_body(ctx)
    key = (network, profile or "exploratory")
    if key not in ctx.manifests:
        reply = runner_call(
            "POST",
            f"{SCI}/networks/{network}/kinetics/select/manifest",
            params={"profile": profile} if profile else None,
            body=body,
        )
        ctx.manifests[key] = reply.json() if reply.ok else None
    manifest = ctx.manifests[key]
    if isinstance(manifest, dict) and isinstance(manifest.get("manifest"), dict):
        manifest = manifest["manifest"]
    try:
        decision = manifest["decision"]
        node = decision["selected_ref"] or decision["fronts"][0][0]
        row = next(a for a in manifest["assessments"]["determinations"] if a["determination_ref"] == node)
    except (KeyError, IndexError, StopIteration, TypeError):
        raise Skip("unfillable_body", None, "the selection answered no node to export") from None
    return {
        "manifest": manifest,
        "node_ref": node,
        "representation_refs": list(row.get("eligible_fit_refs", [])),
        "allow_administrative_choice": True,
    }


# ---------------------------------------------------------------------------
# The gallery
# ---------------------------------------------------------------------------


@dataclass
class Attempt:
    query: dict
    body: Any = None
    #: Asks for everything the route holds, so an answer settles whether there is anything to find.
    unfiltered: bool = False


@dataclass
class GalleryResult:
    examples: list[dict]
    coverage: list[dict]
    subjects: dict
    meta: dict
    out_dir: Path


def redaction_forms(secret: str | None) -> list[str]:
    """The key as written raw and as escaped inside a JSON string."""
    return [secret, json.dumps(secret)[1:-1]] if secret else []


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:100] or "example"


def safe_member(name: str) -> str | None:
    """A zip member name as a relative path: no root, no ``..``, no drive letter."""
    parts = [
        p for p in PurePosixPath(name.replace("\\", "/")).parts if p not in {"", ".", "..", "/"} and not re.fullmatch(r"[A-Za-z]:", p)
    ]
    return "/".join(parts) or None


class Gallery:
    def __init__(self, ctx: Context, runner: Runner, out_dir: Path, secret: str | None):
        self.ctx = ctx
        self.runner = runner
        self.out_dir = out_dir
        self.files_dir = out_dir / "files"
        self.secret = secret
        self.examples: list[dict] = []
        self.coverage: list[dict] = []
        self.slugs: set[str] = set()
        self.probed: dict[tuple[str, str], int] = {}
        self.identical: dict[tuple[str, str], int] = {}
        self.ambiguous_recorded = False

    # -- building attempts -------------------------------------------------

    def fill_route(self, route: Route) -> tuple[dict[str, str], dict]:
        values = {name: self.ctx.path_value(route, name) for name in route.path_params}
        query: dict[str, Any] = {}
        if route.method == "GET" and route.path.endswith("/evaluate") and {"temperature_k", "pressure_bar"} <= route.query_names:
            fit = self.ctx.fit_range(next(iter(values.values()), ""))
            point = evaluation_point([fit] if fit else [])
            if point is None:
                raise Skip("unfillable_query", None, "the fit's validity range could not be read")
            query["temperature_k"], query["pressure_bar"] = point
        for param in route.query_params:
            if param.get("required") and param["name"] not in query:
                value = self.ctx.query_value(param["name"])
                if value is None:
                    raise Skip("unfillable_query", None, "needs a query value the script cannot derive")
                query[param["name"]] = value
        if "limit" in route.query_names and route.method == "GET":
            query.setdefault("limit", 5)
        return values, query

    def attempts(self, route: Route, base_query: dict, profile: str | None) -> list[Attempt]:
        ctx = self.ctx
        path = route.path
        last = path.rsplit("/", 1)[-1]
        declared = route.query_names if route.method == "GET" else route.body_props
        if last == "search" or last == "structure-search":
            if last == "structure-search":
                smiles = ctx.species.get("smiles")
                if not smiles:
                    raise Skip("no_subject", "species")
                filters: list[dict] = [{"query_smiles": smiles}]
            else:
                filters = ctx.search_filters(declared, route.query_params if route.method == "GET" else None)
            out = []
            for flt in filters:
                if route.method == "GET":
                    out.append(Attempt({**base_query, **flt}, unfiltered=not flt))
                else:
                    body = dict(flt)
                    if "limit" in route.body_props:
                        body["limit"] = 5
                    out.append(Attempt(dict(base_query), body, unfiltered=not flt))
            return out
        if route.method == "GET" and path.endswith("/species/name-search"):
            # With no curated name seen, a formula is a guess: one is asked, and the answer says what it was.
            return [Attempt({**base_query, "q": query}) for query in ctx.name_queries()[: 5 if ctx.names else 1]]
        if route.method == "GET":
            return [Attempt(self.get_query(route, base_query))]
        body = self.post_body(route, profile)
        return [Attempt(dict(base_query), body)]

    def get_query(self, route: Route, base_query: dict) -> dict:
        ctx = self.ctx
        query = dict(base_query)
        path = route.path
        entry, reaction = ctx.ref("species_entry"), ctx.ref("reaction_entry")
        if path == f"{SCI}/export/ndjson":
            if entry:
                query["species_ref"] = [entry]
            if reaction:
                query["reaction_ref"] = [reaction]
            if not entry and not reaction:
                raise Skip("no_subject", "species_entry")
        elif path == f"{SCI}/export/ml/species.ndjson":
            if not entry:
                raise Skip("no_subject", "species_entry")
            query["species_ref"] = [entry]
        elif path == f"{SCI}/export/ml/reactions.ndjson":
            if not reaction:
                raise Skip("no_subject", "reaction_entry")
            query["reaction_ref"] = [reaction]
        elif path.endswith(("/meta/software-versions", "/meta/workflow-tool-versions")):
            software = path.endswith("/meta/software-versions")
            listing = ctx.get(f"{SCI}/meta/{'software' if software else 'workflow-tools'}")
            rows = listing.get("results", []) if isinstance(listing, dict) else []
            if not rows:
                raise Skip("no_subject", "software" if software else "workflow_tool")
            query["software" if software else "workflow_tool"] = rows[0]["value"]
        return query

    def mechanism_body(self) -> dict:
        ctx = self.ctx
        seed: dict[str, Any] = {}
        if ctx.ref("reaction_entry"):
            seed["reaction_refs"] = [ctx.ref("reaction_entry")]
        entry = ctx.subjects["species_entry_multi_thermo"] and ctx.subjects["species_entry_multi_thermo"]["ref"]
        if entry or ctx.ref("species_entry"):
            seed["species_refs"] = [entry or ctx.ref("species_entry")]
        if not seed:
            raise Skip("no_subject", "species_entry")
        return {"seed": seed}

    def post_body(self, route: Route, profile: str | None) -> Any:
        ctx = self.ctx
        path = route.path
        if path.endswith("/export/chemkin") or path.endswith("/export/cantera"):
            return self.mechanism_body()
        if path.endswith("/kinetics/export-selected"):
            return export_selected_body(ctx, self.runner.call, profile)
        if "/thermo/select" in path:
            return thermo_body(ctx)
        if "/reaction-entries/" in path and "/kinetics/select" in path:
            return kinetics_body(ctx)
        if path.startswith(f"{SCI}/networks/") and "/kinetics/select" in path:
            return network_body(ctx)
        if path.startswith(f"{SCI}/statmech/select"):
            return statmech_body(ctx)
        if "/relative-energies/compare" in path:
            return relative_energy_body(ctx, compare=True)
        if "/relative-energies" in path:
            return relative_energy_body(ctx, compare=False)
        if path.endswith("/kinetics/evaluate"):
            point = evaluation_point(ctx.network_fits)
            if point is None:
                raise Skip("no_subject", "network_kinetics")
            return {"temperature_k": [point[0]], "pressure_bar": [point[1]]}
        return {}

    # -- requests ----------------------------------------------------------

    def send(self, route: Route, values: dict[str, str], attempt: Attempt) -> Reply:
        path = route.path.format(**{k: quote(v, safe="/" if k == "artifact_path" else "") for k, v in values.items()})
        body = attempt.body if route.method == "POST" else None
        if route.method == "POST" and body is None:
            body = {}
        return self.runner.call(route.method, path, params=attempt.query, body=body)

    def best(self, route: Route, values: dict[str, str], attempts: list[Attempt]) -> tuple[Attempt, Reply]:
        chosen: tuple[Attempt, Reply] | None = None
        fallback_ok: tuple[Attempt, Reply] | None = None
        for attempt in attempts:
            reply = self.send(route, values, attempt)
            chosen = (attempt, reply)
            if reply.ok:
                fallback_ok = fallback_ok or (attempt, reply)
                if has_rows(reply.json()) or attempt.unfiltered:
                    return (attempt, reply) if has_rows(reply.json()) else fallback_ok
        return fallback_ok or chosen  # type: ignore[return-value]

    # -- recording ---------------------------------------------------------

    def record(
        self,
        route: Route,
        values: dict[str, str],
        attempt: Attempt,
        reply: Reply,
        *,
        variant: str | None,
        section: str | None = None,
        refusal: str | None = None,
        title: str | None = None,
        description: str | None = None,
    ) -> dict:
        path = route.path.format(**{k: quote(v, safe="/" if k == "artifact_path" else "") for k, v in values.items()})
        example: dict[str, Any] = {
            "section": section or section_of(route),
            "title": title or route.title,
            "description": description or route.sentence,
            "method": route.method,
            "path_template": route.path,
            "path": path,
            "query": dict(attempt.query),
            "request_body": attempt.body if route.method == "POST" else None,
            "variant": variant,
            "status": reply.status,
            "headers": reply.kept_headers(),
            "subject": dict(values),
            "response_kind": "none",
            "response_body": None,
            "truncated": {},
            "files": [],
        }
        if refusal:
            example["refusal"] = refusal
        note = self.ctx.subresult_note(route, reply)
        if note:
            example["note"] = note
        self.store_body(example, reply)
        self.examples.append(example)
        return example

    def store_body(self, example: dict, reply: Reply) -> None:
        if not reply.content:
            return
        content_type = reply.content_type.lower()
        slug_base = slugify(f"{example['method']}_{example['path_template'].replace(API + '/', '')}_{example['variant'] or example.get('refusal') or 'default'}")
        slug = slug_base
        n = 1
        while slug in self.slugs:
            n += 1
            slug = f"{slug_base}_{n}"
        self.slugs.add(slug)
        if reply.is_zip():
            files = self.unzip(reply.content, slug)
            example.update(response_kind="file", files=files)
            return
        parsed = reply.json()
        ndjson = is_ndjson(content_type, example["path_template"])
        if parsed is not None and not ndjson:
            cut, noted = truncate_json(parsed)
            example.update(response_kind="json", response_body=cut, truncated=noted)
            return
        text_like = ndjson or content_type.startswith("text/") or "yaml" in content_type or "json" in content_type
        if text_like:
            extension = "ndjson" if ndjson or "json" in content_type else "yaml" if "yaml" in content_type else "txt"
            if not reply.ok and len(reply.content) <= 4000:
                example.update(response_kind="text", response_body=reply.content.decode("utf-8", errors="replace"))
                return
            name = f"{slug}.{extension}"
            self.write_file(name, reply.content)
            example.update(response_kind="file", files=[name])
            return
        example.update(response_kind="binary", response_body={"bytes": len(reply.content), "content_type": content_type})

    def write_file(self, relative: str, data: bytes) -> None:
        target = (self.files_dir / relative).resolve()
        if self.files_dir.resolve() not in target.parents:
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        for form in redaction_forms(self.secret):
            data = data.replace(form.encode(), b"<redacted>")
        target.write_bytes(data)

    def unzip(self, content: bytes, slug: str) -> list[str]:
        names: list[str] = []
        try:
            archive = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile:
            return names
        with archive:
            for info in archive.infolist():
                member = safe_member(info.filename)
                if info.is_dir() or member is None or info.file_size > MAX_ZIP_MEMBER:
                    continue
                relative = f"{slug}/{member}"
                self.write_file(relative, archive.read(info))
                names.append(relative)
        return sorted(set(names))

    # -- one route ---------------------------------------------------------

    def process(self, route: Route) -> None:
        """Record one route; a response the script cannot interpret is noted in coverage, not raised."""
        try:
            self._process(route)
        except Exception as exc:
            self.coverage.append(uninterpretable(route.method, route.path, type(exc).__name__))

    def probe_ids(self, route: Route, values: dict[str, str], attempt: Attempt, reply: Reply) -> tuple[dict, Reply]:
        """A detail route that answered 404 for its first id is asked about the other candidate ids, up to --max-probe.

        A calculation sub-result route is asked only of calculations whose sections say they hold the result.
        """
        ctx = self.ctx
        if reply.status != 404 or route.method != "GET" or len(route.path_params) != 1:
            return values, reply
        name = route.path_params[0]
        holders = ctx.subresult_subjects(route)
        if holders is None and route.path.startswith(SCI + "/"):
            return values, reply
        found = holders if holders is not None else [str(i) for i in ctx.id_candidates(route, name)]
        candidates = [c for c in found if c != values.get(name)]
        probed = 1
        for candidate in candidates[: max(ctx.max_probe - 1, 0)]:
            probed += 1
            found = {name: candidate}
            answer = self.send(route, found, attempt)
            if answer.ok:
                return found, answer
        self.probed[route.key] = probed
        return values, reply

    def _process(self, route: Route) -> None:
        try:
            values, base_query = self.fill_route(route)
            if route.path.endswith(("/export/chemkin", "/export/cantera")):
                self.process_mechanism(route, values, base_query)
                return
            attempts = self.attempts(route, base_query, None)
        except Skip as skip:
            self.skip(route, skip)
            return
        attempt, reply = self.best(route, values, attempts)
        values, reply = self.probe_ids(route, values, attempt, reply)
        self.record(route, values, attempt, reply, variant=None)
        if reply.ok:
            self.ctx.harvest(reply.json())
            if route.path.endswith("/species/name-search") and not self.ctx.names and not has_rows(reply.json()):
                self.coverage.append(
                    {
                        "method": route.method,
                        "path": route.path,
                        "reason_code": "no_curated_names",
                        "reason": "the example answered no match: the instance exposes no curated species name, so one formula was asked",
                    }
                )
        self.ctx.note_route_reply(route, reply)
        self.after_base(route, values, attempt, reply)

    def after_base(self, route: Route, values: dict, attempt: Attempt, reply: Reply) -> None:
        if not reply.ok:
            self.note_failure(route, reply)
            return
        variants: list[tuple[str, dict, Any, str | None]] = []
        if route.declares("include_reference") and "include_reference" in route.query_names:
            variants.append(("include_reference", {"include_reference": True}, attempt.body, None))
        if "min_review_status" in route.query_names and route.method == "GET" and "/export/" in route.path:
            variants.append(("min_review_status", {"min_review_status": "not_reviewed"}, attempt.body, None))
        if "profile" in route.query_names:
            variants.append(("profile_curated", {"profile": "curated"}, attempt.body, "curated"))
        if "include" in route.query_names and has_rows(reply.json()):
            extra = {"include": include_all_tokens(route)}
            if "include_reference" in route.query_names:
                extra["include_reference"] = True
            variants.append(("include_all", extra, attempt.body, None))
        base_reply = reply
        reference_reply: Reply | None = None
        for label, extra, body, profile in variants:
            query = {**attempt.query, **extra}
            if profile and route.path.endswith("/kinetics/export-selected"):
                try:
                    body = export_selected_body(self.ctx, self.runner.call, profile)
                except Skip:
                    continue
            varied = Attempt(query, body)
            reply = self.send(route, values, varied)
            if label == "profile_curated" and reply.ok and base_reply.ok and self.same_answer(base_reply, reply):
                self.dropped(route)
                continue
            if label == "include_all":
                if not reply.ok:
                    code = "include_all_refused" if isinstance(reply.status, int) and 400 <= reply.status < 500 else "include_all_failed"
                    self.coverage.append(
                        {
                            "method": route.method,
                            "path": route.path,
                            "reason_code": code,
                            "reason": f"include={','.join(extra['include'])} answered {reply.status}, so no include_all example was recorded",
                        }
                    )
                    continue
                compared = reference_reply if reference_reply is not None and reference_reply.ok else base_reply
                if self.same_answer(compared, reply):
                    self.dropped(route)
                    continue
            if label == "include_reference":
                reference_reply = reply
                self.ctx.note_route_reply(route, reply, variant=True)
            if label in {"include_reference", "min_review_status"} and self.same_as_recorded(route, base_reply, reply):
                self.dropped(route)
                continue
            if label == "include_all":
                self.record(
                    route,
                    values,
                    varied,
                    reply,
                    variant=label,
                    title=f"{route.title} (every optional section requested)",
                    description=f"{route.sentence} Every optional section was requested.",
                )
            else:
                self.record(route, values, varied, reply, variant=label)

    def dropped(self, route: Route) -> None:
        self.identical[route.key] = self.identical.get(route.key, 0) + 1

    @staticmethod
    def same_as_recorded(route: Route, shown: Reply, reply: Reply) -> bool:
        """Whether ``reply`` would be recorded exactly as ``shown`` is: the same status and the same body after the cut."""
        if shown.status != reply.status:
            return False
        if is_ndjson(shown.content_type, route.path) or is_ndjson(reply.content_type, route.path):
            return shown.content == reply.content and shown.content_type == reply.content_type
        a, b = shown.json(), reply.json()
        if a is None or b is None or shown.is_zip() or reply.is_zip():
            return shown.content == reply.content and shown.content_type == reply.content_type
        return truncate_json(a) == truncate_json(b)

    @staticmethod
    def same_answer(left: Reply, right: Reply) -> bool:
        a, b = left.json(), right.json()
        if a is None and b is None:
            return left.content == right.content
        return strip_echo(a) == strip_echo(b)

    def retry_unanswered(self, reads: list[Route]) -> None:
        """Once every route has been read, ask again those that lacked a subject or a filter the first pass could not know."""
        for route in reads:
            wanted = [e for e in self.coverage if (e["method"], e["path"]) == route.key and e["reason_code"] in {"no_subject", "non_2xx"}]
            if not wanted or route.key in self.probed:
                continue
            self.coverage = [e for e in self.coverage if (e["method"], e["path"]) != route.key]
            self.examples = [e for e in self.examples if (e["method"], e["path_template"]) != route.key or e["section"] == "Refusals"]
            self.identical.pop(route.key, None)
            self.process(route)

    # -- mechanism exports -------------------------------------------------

    def process_mechanism(self, route: Route, values: dict, base_query: dict) -> None:
        body = self.mechanism_body()
        attempt = Attempt(dict(base_query), body)
        reply = self.send(route, values, attempt)
        for _ in range(3):
            parsed = reply.json() if reply.status == 422 else None
            if not (isinstance(parsed, dict) and parsed.get("code") == "export_selection_ambiguous"):
                break
            if not self.ambiguous_recorded:
                self.ambiguous_recorded = True
                self.record(
                    route,
                    values,
                    attempt,
                    reply,
                    variant=None,
                    section="Refusals",
                    refusal="export_ambiguous",
                    title="A mechanism export that does not say which record to write",
                    description="A species or reaction with several records is refused until the request names one.",
                )
            body = self.resolve_ambiguity(body, parsed)
            attempt = Attempt(dict(base_query), body)
            reply = self.send(route, values, attempt)
        self.record(route, values, attempt, reply, variant=None)
        if not reply.ok:
            self.note_failure(route, reply)
            return
        extra_floor = {"min_review_status": "not_reviewed"}
        varied = Attempt(dict(base_query), {**body, **extra_floor})
        for label, candidate in (
            ("min_review_status", varied),
            ("include_reference", Attempt({**base_query, "include_reference": True}, body)),
        ):
            if label == "include_reference" and "include_reference" not in route.query_names:
                continue
            answer = self.send(route, values, candidate)
            if self.same_as_recorded(route, reply, answer):
                self.dropped(route)
                continue
            self.record(route, values, candidate, answer, variant=label)

    @staticmethod
    def resolve_ambiguity(body: dict, refusal: dict) -> dict:
        names = {"thermo": "thermo_refs", "transport": "transport_refs", "kinetics": "kinetics_refs"}
        updated = json.loads(json.dumps(body))
        for item in refusal.get("context", {}).get("ambiguous", []):
            field_name = names.get(item.get("record_kind"))
            candidates = item.get("candidate_refs") or []
            if field_name and candidates:
                updated.setdefault(field_name, [])
                if candidates[0] not in updated[field_name]:
                    updated[field_name].append(candidates[0])
        return updated

    # -- coverage ----------------------------------------------------------

    def skip(self, route: Route, skip: Skip) -> None:
        if skip.code == "no_subject":
            absent = SUBJECT_ABSENT.get(skip.kind or "", f"no {(skip.kind or 'subject').replace('_', ' ')} in this instance")
            reason = skip.reason or absent
        else:
            reason = skip.reason or skip.code
        entry = {"method": route.method, "path": route.path, "reason_code": skip.code, "reason": reason}
        if skip.kind:
            entry["kind"] = skip.kind
        self.coverage.append(entry)

    def note_failure(self, route: Route, reply: Reply) -> None:
        status = reply.status
        if status == "timeout":
            code, reason = "timeout", "the request timed out"
        elif status == "error":
            code, reason = "error", f"the request failed ({reply.error})"
        elif status in (401, 403) and ("/export/" in route.path or route.path.endswith("export-selected")):
            code, reason = "needs_curator_key", f"answered {status}: the export needs a curator or admin key"
        else:
            body = reply.json()
            detail = body.get("code") if isinstance(body, dict) and isinstance(body.get("code"), str) else None
            code, reason = "non_2xx", f"answered {status}" + (f" ({detail})" if detail else "")
            if status == 404 and route.key in self.probed:
                reason += f" for each of the {self.probed[route.key]} ids tried"
        self.coverage.append({"method": route.method, "path": route.path, "reason_code": code, "reason": reason})

    # -- refusals ----------------------------------------------------------

    def refusals(self) -> None:
        ctx = self.ctx
        routes = {key: route for key, route in ctx.routes.items() if route.kind == "read"}
        transport = routes.get(("GET", f"{SCI}/transport/{{transport_ref_or_id}}"))
        if transport:
            ref = "trn_" + "a" * 26
            self.refuse(transport, {"transport_ref_or_id": ref}, Attempt({}), "unknown_ref", "A record that does not exist", "A ref that names no record answers 404.")
        browse = routes.get(("GET", f"{SCI}/species/browse"))
        if browse:
            self.refuse(
                browse,
                {},
                Attempt({"no_such_key": "1"}),
                "unknown_query_key",
                "A query key the route does not take",
                "An unrecognised query key is refused, not ignored.",
            )
        chemkin = routes.get(("POST", f"{SCI}/export/chemkin"))
        if not chemkin:
            return
        if ctx.reference_thermo_entry and ctx.pick.get("reference_thermo"):
            body = {
                "seed": {"species_refs": [ctx.reference_thermo_entry]},
                "thermo_refs": [ctx.pick["reference_thermo"]],
                "min_review_status": "not_reviewed",
            }
            self.refuse(
                chemkin,
                {},
                Attempt({}, body),
                "export_reference_ref",
                "A reference-tier record named in a CHEMKIN export without the switch",
                "A reference-tier record is written only when the request carries include_reference=true.",
            )
        if ctx.no_target_entry:
            body = {"seed": {"species_refs": [ctx.no_target_entry]}, "min_review_status": "not_reviewed"}
            self.refuse(
                chemkin,
                {},
                Attempt({}, body),
                "export_no_target",
                "A CHEMKIN export of a species whose thermo states no target",
                "A thermo record that does not say what it describes is left out of a mechanism export.",
            )

    def refuse(self, route: Route, values: dict, attempt: Attempt, slug: str, title: str, description: str) -> None:
        reply = self.send(route, values, attempt)
        self.record(route, values, attempt, reply, variant=None, section="Refusals", refusal=slug, title=title, description=description)

    def guarded_refusals(self) -> None:
        try:
            self.refusals()
        except Exception as exc:
            self.coverage.append(uninterpretable("POST", f"{SCI}/export/chemkin", type(exc).__name__))


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def uninterpretable(method: str, path: str, exception: str) -> dict:
    return {
        "method": method,
        "path": path,
        "reason_code": "uninterpretable_response",
        "reason": f"script could not interpret the response ({exception})",
    }


def variant_rank(variant: str | None) -> int:
    return {None: 0, "include_reference": 1, "min_review_status": 2, "profile_curated": 3, "include_all": 4}.get(variant, 9)


def example_sort_key(example: dict) -> tuple:
    return (example["path_template"], example["method"], variant_rank(example["variant"]), example.get("refusal") or "", json.dumps(example["query"], sort_keys=True, default=str))


def build_sections(examples: list[dict]) -> list[dict]:
    return [
        {"name": name, "examples": sorted([e for e in examples if e["section"] == name], key=example_sort_key)}
        for name in SECTIONS
    ]


def coverage_markdown(meta: dict, subjects: dict, coverage: list[dict], write_count: int, excluded_count: int) -> str:
    lines = [
        "# Example gallery coverage",
        "",
        f"- Instance host: {meta['base_url_host']}",
        f"- API version: {meta['api_version']}",
        f"- Schema revision: {meta['alembic_revision']}",
        f"- Generated: {meta['generated_at']}",
        f"- OpenAPI document: {meta['openapi_source']}",
        f"- Requests made: {meta['request_count']}",
        "",
        "## Subjects",
        "",
    ]
    for kind in sorted(SUBJECT_ABSENT):
        subject = subjects.get(kind)
        lines.append(f"- {kind}: {subject['role']}" if subject else f"- {kind}: {SUBJECT_ABSENT[kind]}")
    unrecorded = [e for e in coverage if e["reason_code"].startswith("include_all_")]
    without = [e for e in coverage if not e["reason_code"].startswith("include_all_")]
    lines += ["", "## Routes without an example", ""]
    for entry in sorted(without, key=lambda e: (e["path"], e["method"])):
        lines.append(f"- `{entry['method']} {entry['path']}` [{entry['reason_code']}]: {entry['reason']}")
    dropped = meta["identical_variants_dropped"]
    lines += ["", "## Variants not recorded", ""]
    lines.append(f"- {dropped} variant{'s' if dropped != 1 else ''} answered as an example already shown and {'are' if dropped != 1 else 'is'} not recorded.")
    for entry in sorted(unrecorded, key=lambda e: (e["path"], e["method"])):
        lines.append(f"- `{entry['method']} {entry['path']}` [{entry['reason_code']}]: {entry['reason']}")
    lines += ["", "## Not called", "", f"- {write_count} write routes are never called.", f"- {excluded_count} account and operator routes are listed above and never called."]
    return "\n".join(lines) + "\n"


def run_gallery(
    client: Any,
    out_dir: Path | str,
    *,
    openapi: dict,
    openapi_source: str = "instance",
    base_url: str = "",
    delay: float = 0.25,
    post_delay: float = 2.1,
    timeout: float = 30.0,
    max_probe: int = 10,
    max_calc_pages: int = 20,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] | None = None,
    secret: str | None = None,
) -> GalleryResult:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out / "files", ignore_errors=True)
    runner = Runner(client, delay=delay, timeout=timeout, sleep=sleep, post_delay=post_delay, clock=clock)
    routes = list_routes(openapi)
    ctx = Context(runner, routes, max_probe, openapi, max_calc_pages)
    status = runner.call("GET", f"{API}/status")
    revision = "unavailable"
    try:
        revision = status.json()["components"]["database"]["alembic_revision"] or "unavailable"
    except (KeyError, TypeError, AttributeError):
        pass
    ctx.discover()
    gallery = Gallery(ctx, runner, out, secret)
    gallery.coverage.extend(uninterpretable(e["method"], e["path"], e["exception"]) for e in ctx.errors)

    reads = sorted((r for r in routes if r.kind == "read"), key=lambda r: (bool(r.path_params), r.path, r.method))
    for route in reads:
        gallery.process(route)
    gallery.retry_unanswered(reads)
    gallery.guarded_refusals()

    for route in routes:
        if route.kind == "excluded":
            gallery.coverage.append(
                {
                    "method": route.method,
                    "path": route.path,
                    "reason_code": "excluded_operator_route",
                    "reason": "account or operator route, not a scientific read",
                }
            )
        elif route.kind == "raw_download":
            gallery.coverage.append(
                {
                    "method": route.method,
                    "path": route.path,
                    "reason_code": "excluded_raw_download",
                    "reason": "raw deposited bytes; a failed read also writes an integrity event",
                }
            )
    covered = {(e["method"], e["path"]) for e in gallery.coverage}
    successes = {(e["method"], e["path_template"]) for e in gallery.examples if e["status"] == 200 and e["section"] != "Refusals"}
    attempted = {(e["method"], e["path_template"]) for e in gallery.examples}
    for route in reads:
        if route.key not in successes and route.key not in attempted and route.key not in covered:
            gallery.coverage.append({"method": route.method, "path": route.path, "reason_code": "error", "reason": "no example was recorded"})

    stamp = (now or (lambda: datetime.now(timezone.utc)))()
    meta = {
        "base_url_host": urlsplit(base_url).netloc or base_url or "unknown",
        "api_version": openapi.get("info", {}).get("version", "unknown"),
        "alembic_revision": revision,
        "generated_at": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "openapi_source": openapi_source,
        "request_count": runner.count,
        "identical_variants_dropped": sum(gallery.identical.values()),
    }
    coverage = sorted(gallery.coverage, key=lambda e: (e["path"], e["method"], e["reason_code"]))
    subjects = {kind: ctx.subjects[kind] for kind in sorted(ctx.subjects)}
    document: dict[str, Any] = {
        "meta": meta,
        "subjects": subjects,
        "sections": build_sections(gallery.examples),
        "coverage": coverage,
    }
    text = json.dumps(document, indent=2, default=str) + "\n"
    markdown = coverage_markdown(
        meta,
        ctx.subjects,
        coverage,
        sum(1 for r in routes if r.kind == "write"),
        sum(1 for r in routes if r.kind == "excluded"),
    )
    for form in redaction_forms(secret):
        text, markdown = text.replace(form, "<redacted>"), markdown.replace(form, "<redacted>")
    (out / "examples.json").write_text(text)
    (out / "coverage.md").write_text(markdown)
    return GalleryResult(gallery.examples, coverage, subjects, meta, out)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def load_openapi(client: Any, path: str | None, timeout: float) -> tuple[dict | None, str, bool]:
    """The OpenAPI document, where it came from, and whether the instance was reachable."""
    try:
        response = client.request("GET", "/openapi.json", params=None, json=None, timeout=timeout)
    except Exception:
        return None, "", False
    if response.status_code == 200:
        try:
            document = response.json()
        except ValueError:
            document = None
        if isinstance(document, dict) and "paths" in document:
            return document, "instance", True
    if path:
        try:
            return json.loads(Path(path).read_text()), "file", True
        except (OSError, ValueError):
            return None, "", True
    return None, "", True


def main(argv: list[str] | None = None, *, client: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Record one example per read route of a TCKDB instance.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--openapi-file", help="used when the instance does not serve /openapi.json")
    parser.add_argument("--delay", type=float, default=0.25, help="seconds between requests")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds before a request is recorded as a timeout")
    parser.add_argument("--post-delay", type=float, default=2.1, help="minimum seconds between POSTs (the write rate limit)")
    parser.add_argument("--max-probe", type=int, default=10, help="candidates probed per kind of subject")
    parser.add_argument(
        "--max-calc-pages",
        type=int,
        default=20,
        help="pages of 50 calculations examined per sub-result when looking for a calculation that holds it",
    )
    args = parser.parse_args(argv)

    key = os.environ.get("TCKDB_API_KEY") or None
    owned = client is None
    if owned:
        client = httpx.Client(base_url=args.base_url, headers={"X-API-Key": key} if key else {}, timeout=args.timeout)
    try:
        openapi, source, reachable = load_openapi(client, args.openapi_file, args.timeout)
        if not reachable:
            print("cannot reach the instance at the base URL", file=sys.stderr)
            return 2
        if openapi is None:
            print("no OpenAPI document: the instance does not serve /openapi.json and --openapi-file was not usable", file=sys.stderr)
            return 2
        result = run_gallery(
            client,
            args.out,
            openapi=openapi,
            openapi_source=source,
            base_url=args.base_url,
            delay=args.delay,
            post_delay=args.post_delay,
            timeout=args.timeout,
            max_probe=args.max_probe,
            max_calc_pages=args.max_calc_pages,
            secret=key,
        )
    finally:
        if owned:
            client.close()
    print(
        f"{len(result.examples)} examples, {len(result.coverage)} routes in coverage, "
        f"{result.meta['request_count']} requests; wrote {result.out_dir / 'examples.json'}, "
        f"{result.out_dir / 'coverage.md'} and {result.out_dir / 'files'}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

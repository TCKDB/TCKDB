"""Every test file in the repository must be run by a required CI job.

This is a repo-check, not a backend test: it reads the gate scripts and
the workflows under ``.github/workflows/`` and asserts that the union of
what the required jobs select covers every ``test_*.py`` in the tree --
``backend/tests/``, ``clients/python/``, ``integrations/mcp/`` and
``schemas/python/`` alike.

It exists because that property silently stopped holding and nothing
noticed. Twice.

The first time was inside ``backend/tests/``. The two required jobs ran
``tests/api/`` and ``tests/api/scientific/`` + ``tests/services/
scientific_read/``. Everything else -- tests/db/, tests/workflows/,
tests/invariants/, tests/services/ outside scientific_read, tests/
schemas/, tests/importers/, tests/parsers/, tests/cli/, tests/workers/,
tests/integration/ -- 3,806 tests, more than half the suite by count,
gated no pull request at all. It ran nightly, so a defect merged green
and surfaced the next morning attached to no pull request:
``tests/db/test_identifier_lengths.py`` sat red on main for days that
way. The complement gate and the first version of this file closed that.

The second time was everything this file could not see, because its walk
stopped at ``backend/tests/``:

  * ``clients/python/tests/test_openapi_parity.py`` can sit red on main from
    the moment a route is added without being classified,
    until it is noticed by hand. The "Python client tests" job exists -- it simply
    was not consulted, because nothing made a red client suite block a
    merge, and a job that exists is not a job that is read.
  * ``clients/python/adapters/chemkin/tests/`` -- 54 tests -- ran in no
    job at all. ``testpaths = ["tests"]`` in ``clients/python/
    pyproject.toml`` means bare ``pytest`` there never sees the adapter,
    and the workflow ran bare ``pytest``.
  * ``schemas/python/tckdb-schemas/tests/`` -- 38 tests over the wire
    contract every client and the backend share -- ran in no job at all.
    Two workflows install the package; neither tests it.
  * ``integrations/mcp/tests/`` ran in backend-ci, whose ``paths:``
    filter does not mention ``integrations/**``. A pull request touching
    only the MCP server therefore triggered no workflow whatsoever: the
    job covered the files and could not be reached by a change to them.

That last one is why coverage alone is not the property. A required job
that runs a file but does not *trigger* on it is a gate the file can
walk around, so ``test_every_test_file_is_run_by_a_job_that_triggers_on_it``
matches each file against the ``paths:`` filter of the workflow that
runs it.

The check is deliberately mechanical about the *files*, not the
directories: it enumerates the real ``test_*.py`` on disk and asks which
job would run each one, so a new directory is caught the moment it
exists rather than the next time somebody audits a list.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import tomllib
from functools import cache
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"


def _load_module(name: str, path: Path):
    """Import by path, without putting ``backend/scripts`` on ``sys.path``.

    This file is run by the repo gate with ``--noconftest`` and no backend
    rootdir, so the usual ``from scripts import ...`` is unavailable; and
    ``backend/scripts`` contains ``lib``, ``dev``, ``ops`` and
    ``validation``, which have no business shadowing anything.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


#: The path-filter reader lives with the aggregate gate that depends on it
#: at runtime (``backend/scripts/aggregate_pr_gates.py``) and is imported
#: here rather than reimplemented. Two answers to "would this workflow
#: trigger on this file" is one answer too many: the aggregate excuses an
#: absent run when the filter says it could not have started, and this
#: file asserts a covered file can reach the job that covers it. If those
#: two disagreed, a file could be declared reachable here and excused
#: there.
gates = _load_module("aggregate_pr_gates", BACKEND_ROOT / "scripts" / "aggregate_pr_gates.py")

#: The workflows whose jobs gate a pull request. Everything else under
#: ``.github/workflows/`` is a schedule, a deploy, or a docs build, and a
#: test that only those run is a test that gates nothing.
#:
#: This is an include-list, and it is the only one here on purpose: there
#: is no way to derive "required" from the repository -- GitHub keeps it
#: in branch settings, not in the tree. Everything downstream of it (which
#: files exist, which jobs run them, which paths reach those jobs) is
#: derived rather than listed.
#:
#: Three of these four are required *indirectly*. Those three are path-filtered,
#: and a path-filtered check cannot be listed in branch protection: it
#: never reports on a pull request outside its paths and GitHub waits for
#: it forever, so listing ``Backend CI`` would make every ``paper/`` typo
#: permanently unmergeable. They gate a merge through the "Required gates"
#: job in ``repo-gate.yml``, which always runs and reports their
#: conclusions. ``test_every_required_workflow_is_actually_required``
#: below is what keeps this list and that job's list the same list.
REQUIRED_WORKFLOWS = (
    ".github/workflows/repo-gate.yml",
    ".github/workflows/backend-ci.yml",
    ".github/workflows/frontend-ci.yml",
    ".github/workflows/python-client-ci.yml",
)

#: The workflow holding the checks branch protection lists by name. Every
#: other required workflow reaches branch protection through it.
DIRECTLY_REQUIRED_WORKFLOW = ".github/workflows/repo-gate.yml"

#: The job names branch protection lists as required contexts. Renaming a
#: job silently un-requires whatever it gates, because a context that
#: never reports is a context GitHub stops waiting for only if an admin
#: removes it -- and an admin who removes it removes the gate.
REQUIRED_CONTEXTS = ("CI gate coverage", "Required gates")

#: The gate scripts the backend workflow is required to invoke. Their union
#: is supposed to cover ``backend/tests/`` between them; deleting one of
#: these entries is exactly the regression this file is here to refuse.
REQUIRED_GATE_SCRIPTS = (
    "backend/scripts/test-api.sh",
    "backend/scripts/test-scientific.sh",
    "backend/scripts/test-rest.sh",
)

#: Directory names the walk never descends into. ``.``-prefixed components
#: are skipped wholesale, which matters more than it looks: this repository
#: is developed in git worktrees under ``.claude/worktrees/``, each a full
#: copy of the tree. Walking one would let a stale checkout decide whether
#: this repository's CI is complete.
SKIPPED_DIR_NAMES = frozenset(
    {
        "__pycache__",
        "node_modules",
        "site-packages",
        "build",
        "dist",
        "venv",
        "site",
    }
)

#: pytest options that consume the following token, so that the value is
#: not mistaken for a positional test path.
OPTIONS_TAKING_A_VALUE = frozenset(
    {
        "-c",
        "-k",
        "-m",
        "-n",
        "-o",
        "-p",
        "-W",
        "--deselect",
        "--dist",
        "--ignore",
        "--ignore-glob",
        "--import-mode",
        "--junitxml",
        "--maxfail",
        "--rootdir",
        "--tb",
    }
)


class Selection:
    """A pytest invocation reduced to "which files would this run".

    ``paths`` are the positional test paths and ``ignored`` the
    ``--ignore`` arguments, both resolved to repository-relative POSIX
    paths with any trailing slash removed -- the scripts and the
    workflows are inconsistent about it (``tests/api/`` in one,
    ``tests/api`` in the other) and that difference must not change the
    answer.

    ``workflow`` is the workflow file the invocation came from, which is
    what lets the trigger check ask whether a change to a covered file
    would actually start the job that covers it.
    """

    def __init__(self, label: str, workflow: str | None = None) -> None:
        self.label = label
        self.workflow = workflow
        self.paths: set[str] = set()
        self.ignored: set[str] = set()

    def covers(self, rel_path: str) -> bool:
        if any(_is_under(rel_path, ignored) for ignored in self.ignored):
            return False
        return any(_is_under(rel_path, path) for path in self.paths)

    def __repr__(self) -> str:  # pragma: no cover - diagnostic only
        return f"Selection({self.label!r}, paths={sorted(self.paths)}, ignored={sorted(self.ignored)})"


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def _resolve(base: str, token: str) -> str:
    """Repository-relative POSIX form of ``token`` interpreted under ``base``."""
    joined = Path(base) / token if base not in ("", ".") else Path(token)
    normalized = Path(joined.as_posix().replace("./", "")).as_posix().rstrip("/")
    return normalized


def _is_under(rel_path: str, prefix: str) -> bool:
    """True when ``rel_path`` is ``prefix`` or lives inside it.

    Compared segment-wise rather than with ``str.startswith`` so that
    ``backend/tests/api`` does not appear to contain
    ``backend/tests/api_extra/x.py``.
    """
    path_parts = Path(rel_path).parts
    prefix_parts = Path(prefix).parts
    return path_parts[: len(prefix_parts)] == prefix_parts


# ---------------------------------------------------------------------------
# Shell / pytest argument parsing
# ---------------------------------------------------------------------------


def _absorb_args(selection: Selection, tokens: list[str], base: str, *, after_pytest: bool = False) -> None:
    """Fold one pytest argument list, interpreted under ``base``, into ``selection``.

    Nothing is read as a pytest argument until the ``pytest`` token has
    been seen, and this is load-bearing in both directions. Everything to
    the left belongs to a launcher with its own flag vocabulary, in which
    the same spellings mean other things: ``conda run -n tckdb_env
    pytest`` would contribute the environment name as a test path if
    positionals were taken from the start, and ``python -m pytest ...``
    is worse -- ``-m`` is pytest's marker option, so consuming its value
    swallows the word ``pytest`` itself, the invocation parses as having
    no arguments at all, and the selection silently falls back to
    ``testpaths``. Both of those were live defects in the first draft of
    this parser, and the second made the whole check vacuous while every
    assertion in this file passed.

    ``after_pytest=True`` is for gate-script invocations, whose extra
    arguments (``--ignore=...``, ``--maxfail=5``) are forwarded to pytest
    by the script and so are pytest arguments despite no ``pytest`` token
    appearing on the line.

    Positional paths are taken only when they exist on disk. The
    existence test rejects the unexpanded shell fragments the gate
    scripts are written with (``"${TCKDB_PYTEST_ARGS[@]}"``, ``"$@"``);
    the failure direction is safe, because a path this drops shows up as
    an uncovered file rather than as silent coverage.
    """
    seen_pytest = after_pytest
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if not seen_pytest:
            seen_pytest = token == "pytest" or token.endswith("/pytest")
        elif token.startswith("--ignore="):
            selection.ignored.add(_resolve(base, token.split("=", 1)[1]))
        elif token in ("--ignore", "--ignore-glob") and index + 1 < len(tokens):
            selection.ignored.add(_resolve(base, tokens[index + 1]))
            index += 1
        elif token in OPTIONS_TAKING_A_VALUE and index + 1 < len(tokens):
            index += 1
        elif token.startswith("-"):
            pass
        elif "$" not in token and (REPO_ROOT / _resolve(base, token)).exists():
            selection.paths.add(_resolve(base, token))
        index += 1


def _is_syntax_check(tokens: list[str]) -> bool:
    """``bash -n <script>`` parses a script; it does not run its tests.

    Adjacency matters. The real gate steps read
    ``conda run -n tckdb_env bash backend/scripts/test-api.sh ...``, which
    contains both ``bash`` and ``-n`` while being an invocation -- a
    membership test would classify every gate step as a syntax check and
    report the whole suite uncovered.
    """
    return any(
        token == "bash" and index + 1 < len(tokens) and tokens[index + 1] == "-n"
        for index, token in enumerate(tokens)
    )


def _join_continuations(text: str) -> list[str]:
    """Collapse backslash-continued shell lines into single logical lines."""
    lines: list[str] = []
    pending = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        lines.append(pending + stripped)
        pending = ""
    if pending:
        lines.append(pending)
    return lines


def _testpaths(base: str) -> list[str]:
    """``testpaths`` from the pyproject governing a bare ``pytest`` in ``base``.

    A bare ``pytest`` is not "run everything under the working
    directory": ``clients/python/pyproject.toml`` sets
    ``testpaths = ["tests"]``, which is precisely why 54 CHEMKIN adapter
    tests sitting one directory over ran in no job while the workflow
    step looked like it ran the package.
    """
    pyproject = REPO_ROOT / base / "pyproject.toml" if base not in ("", ".") else REPO_ROOT / "pyproject.toml"
    if not pyproject.is_file():
        return [base]
    config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    paths = config.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("testpaths")
    if not paths:
        return [base]
    return [_resolve(base, path) for path in paths]


def _script_selection(script_rel: str) -> Selection:
    """The selection a gate script performs when run with no extra args.

    The gate scripts ``cd`` to the directory above ``scripts/`` before
    invoking pytest, so their ``tests/`` arguments are relative to
    ``backend/`` rather than to wherever CI called them from.
    """
    script = REPO_ROOT / script_rel
    base = Path(script_rel).parent.parent.as_posix()
    selection = Selection(script_rel)
    for line in _join_continuations(script.read_text(encoding="utf-8")):
        if line.startswith("#") or "pytest" not in line:
            continue
        _absorb_args(selection, shlex.split(line), base)
    return selection


# ---------------------------------------------------------------------------
# Workflow parsing
# ---------------------------------------------------------------------------


def _workflow(workflow_rel: str) -> dict:
    return gates.load_workflow(workflow_rel, REPO_ROOT)


#: The ``on:`` block. PyYAML is a YAML 1.1 parser, in which the bare key
#: ``on`` is the boolean ``True``; reading ``workflow["on"]`` returns
#: nothing and every path filter silently reads as absent, which would
#: make the trigger check below pass unconditionally.
_triggers = gates.workflow_triggers


def _workflow_triggers_on(workflow_rel: str, rel_path: str) -> bool:
    """Would editing ``rel_path`` start this workflow's pull_request run?"""
    return gates.workflow_triggers_on(_parsed_workflow(workflow_rel), rel_path)


@cache
def _parsed_workflow(workflow_rel: str) -> dict:
    """One parse per workflow for the trigger question, which is asked once per test file.

    Read-only: :func:`_workflow` still returns a fresh dict for any caller that edits it.
    """
    return _workflow(workflow_rel)


def _step_base(workflow: dict, job: dict, step: dict) -> str:
    for source in (step, job.get("defaults", {}).get("run", {}), workflow.get("defaults", {}).get("run", {})):
        directory = source.get("working-directory")
        if directory:
            return str(directory).rstrip("/")
    return "."


def _workflow_selections() -> list[Selection]:
    """Every pytest selection reachable from a required job.

    All matrix legs are unioned because all of them are required: the
    ``backend-ci`` job needs ``backend-gate`` and asserts its result is
    ``success``, so a test run by any leg is a test that gates the pull
    request.
    """
    selections: list[Selection] = []
    for workflow_rel in REQUIRED_WORKFLOWS:
        workflow = _workflow(workflow_rel)
        for job_name, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                run = step.get("run")
                if not run:
                    continue
                base = _step_base(workflow, job, step)
                label = f"{workflow_rel}::{job_name}:{step.get('name', '<unnamed>')}"
                for line in _join_continuations(run):
                    if line.startswith("#"):
                        continue
                    try:
                        tokens = shlex.split(line)
                    except ValueError:
                        # Heredoc bodies and Python fragments are not shell
                        # commands; nothing in them invokes pytest.
                        continue
                    if _is_syntax_check(tokens):
                        # ``bash -n backend/scripts/test-rest.sh`` parses the
                        # script and runs nothing. Counting it would let the
                        # complement gate be deleted from the matrix while the
                        # hygiene step kept this file green -- the exact shape
                        # of the defect being guarded against.
                        continue
                    gate = next((token for token in tokens if token in REQUIRED_GATE_SCRIPTS), None)
                    if gate is not None:
                        selection = _script_selection(gate)
                        selection.label = f"{label} -> {gate}"
                        selection.workflow = workflow_rel
                        _absorb_args(
                            selection,
                            tokens,
                            Path(gate).parent.parent.as_posix(),
                            after_pytest=True,
                        )
                        selections.append(selection)
                    elif "pytest" in tokens:
                        selection = Selection(label, workflow_rel)
                        _absorb_args(selection, tokens, base)
                        if not selection.paths:
                            selection.paths.update(_testpaths(base))
                        selections.append(selection)
    return selections


def _is_test_file(name: str) -> bool:
    """pytest's default ``python_files``, both spellings.

    ``*_test.py`` is not used in this repository today. It is matched
    anyway, because the first file written that way would otherwise be
    collected by pytest and invisible to this check -- an uncovered test
    that the coverage guard itself agrees is fine.
    """
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def _test_files() -> list[str]:
    """Every file pytest would collect as a test module, repository-relative."""
    found: list[str] = []
    stack = [REPO_ROOT]
    while stack:
        directory = stack.pop()
        for entry in directory.iterdir():
            if entry.is_dir():
                if entry.name.startswith(".") or entry.name in SKIPPED_DIR_NAMES or entry.name.endswith(".egg-info"):
                    continue
                stack.append(entry)
            elif _is_test_file(entry.name):
                found.append(entry.relative_to(REPO_ROOT).as_posix())
    return sorted(found)


# ---------------------------------------------------------------------------
# The property
# ---------------------------------------------------------------------------


def test_every_test_file_is_run_by_a_required_ci_job() -> None:
    selections = _workflow_selections()
    files = _test_files()
    assert files, "no test files discovered; the walk is wrong, not the repo"

    uncovered = [path for path in files if not any(sel.covers(path) for sel in selections)]
    assert not uncovered, (
        "these test files are run by no required CI job, so a defect in them "
        "merges green and surfaces -- if at all -- attached to no pull "
        "request:\n  " + "\n  ".join(uncovered)
    )


def test_every_test_file_is_run_by_a_job_that_triggers_on_it() -> None:
    """Coverage is not enough: the covering job has to start.

    ``integrations/mcp/tests/`` was run by backend-ci, whose ``paths:``
    filter listed ``backend/**`` and ``schemas/**`` and nothing else, so
    a pull request that changed only the MCP server started no workflow
    at all. The job covered the files; a change to them could not reach
    the job.
    """
    selections = _workflow_selections()
    unreachable = [
        path
        for path in _test_files()
        if not any(
            sel.covers(path) and sel.workflow is not None and _workflow_triggers_on(sel.workflow, path)
            for sel in selections
        )
    ]
    assert not unreachable, (
        "these test files are run only by workflows whose paths: filter a "
        "change to them does not match, so the pull request that breaks them "
        "starts no job that would notice:\n  " + "\n  ".join(unreachable)
    )


def test_complement_gate_excludes_only_what_another_gate_runs() -> None:
    """test-rest.sh may subtract only subtrees another gate owns.

    Adding an ``--ignore`` here is the cheapest possible way to reopen the
    gap, because it looks like a narrowing rather than a deletion.
    """
    rest = _script_selection("backend/scripts/test-rest.sh")
    others = [
        _script_selection("backend/scripts/test-api.sh"),
        _script_selection("backend/scripts/test-scientific.sh"),
    ]
    assert rest.paths == {"backend/tests"}, (
        "test-rest.sh must select the whole tree and subtract from it. An "
        "include-list stops covering a directory the day somebody adds one."
    )
    for ignored in sorted(rest.ignored):
        owned_by = [
            other.label
            for other in others
            # Either direction: the complement may subtract a subtree another
            # gate selects wholesale (tests/services/scientific_read), or one
            # that contains what another gate selects (tests/api, of which the
            # scientific gate takes tests/api/scientific).
            if any(_is_under(path, ignored) or _is_under(ignored, path) for path in other.paths)
        ]
        assert owned_by, (
            f"test-rest.sh ignores {ignored!r}, which no other gate script "
            "selects, so nothing on a pull request runs it."
        )


@pytest.mark.parametrize("script_rel", REQUIRED_GATE_SCRIPTS)
def test_workflow_invokes_every_gate_script(script_rel: str) -> None:
    """Named, so a deleted matrix leg fails here and not only in aggregate.

    Asserted against the parsed invocations rather than against the file
    text: the hygiene step mentions all three scripts under ``bash -n``,
    and a substring search would call that an invocation.
    """
    invoked = {
        label.split(" -> ", 1)[1]
        for label in (selection.label for selection in _workflow_selections())
        if " -> " in label
    }
    assert script_rel in invoked, (
        f"{script_rel} is not invoked by a required workflow. A gate script "
        "that no workflow runs is documentation, not a gate."
    )


# ---------------------------------------------------------------------------
# Slices of a gate
#
# A gate may be run as several jobs, each taking a share of the gate's test
# files (backend/tests/ci_sharding.py). The properties above -- every file is
# selected by some required job, and that job can be reached -- are about the
# gate. These are about the slices, and they are what stop "the gate is split
# in three" from quietly becoming "two thirds of the gate is run".
# ---------------------------------------------------------------------------

#: gate name used in ``TCKDB_TEST_SHARD`` and the plan -> the gate script that
#: defines what the gate selects.
GATE_SCRIPTS = {
    "api": "backend/scripts/test-api.sh",
    "scientific": "backend/scripts/test-scientific.sh",
    "rest": "backend/scripts/test-rest.sh",
}

#: The environment the workflow must hand to every slice, verbatim.
EXPECTED_SHARD_ENV = "${{ matrix.gate }}:${{ matrix.slice }}/${{ matrix.slices }}"

ci_sharding = _load_module("ci_sharding_for_gate_coverage", BACKEND_ROOT / "tests" / "ci_sharding.py")


def _matrix_slices() -> dict[str, list[dict]]:
    """``backend-gate``'s matrix entries, grouped by gate."""
    job = _workflow(".github/workflows/backend-ci.yml")["jobs"]["backend-gate"]
    grouped: dict[str, list[dict]] = {}
    for entry in job["strategy"]["matrix"]["include"]:
        grouped.setdefault(entry["gate"], []).append(entry)
    return grouped


def _gate_selection(gate: str) -> Selection:
    script = GATE_SCRIPTS[gate]
    matches = [selection for selection in _workflow_selections() if selection.label.endswith(f" -> {script}")]
    assert len(matches) == 1, (
        f"expected exactly one workflow step invoking {script}, found {len(matches)}; a gate that is "
        "invoked twice is sliced twice"
    )
    return matches[0]


def _backend_test_files() -> list[str]:
    """``tests/...py`` paths relative to ``backend/``, the form pytest reports."""
    return [
        path.removeprefix("backend/")
        for path in _test_files()
        if path.startswith("backend/tests/")
    ]


def test_every_gate_is_split_into_exactly_the_slices_the_plan_was_built_for() -> None:
    """The matrix holds slices 1..n of each gate, once each, and nothing else.

    A slice deleted from the matrix is the cheapest way to make a gate
    green: the other slices pass, the files assigned to the missing one are
    never run, and nothing is red. ``Backend CI`` also checks the *reports*
    at run time; this is the static half, and it fails on the pull request
    that edits the workflow.
    """
    plan = ci_sharding.load_plan()
    grouped = _matrix_slices()
    assert set(grouped) == set(GATE_SCRIPTS) == set(plan), (
        f"gates in the matrix {sorted(grouped)}, gate scripts {sorted(GATE_SCRIPTS)}, plan {sorted(plan)} "
        "must all be the same set"
    )
    for gate, entries in grouped.items():
        count = plan[gate]["slices"]
        assert sorted(entry["slice"] for entry in entries) == list(range(1, count + 1)), (
            f"{gate}: the matrix must hold slices 1..{count} exactly once each (the plan was built for {count}); "
            f"it holds {sorted(entry['slice'] for entry in entries)}"
        )
        assert {entry["slices"] for entry in entries} == {count}, (
            f"{gate}: every matrix entry must say slices: {count}, the count the plan was built for"
        )
        names = [entry["name"] for entry in entries]
        assert len(set(names)) == len(names), f"{gate}: two slices share a job name {names}"


def test_every_slice_is_told_which_slice_it_is() -> None:
    """The gate steps must see ``TCKDB_TEST_SHARD`` and the report path."""
    job = _workflow(".github/workflows/backend-ci.yml")["jobs"]["backend-gate"]
    assert job["env"]["TCKDB_TEST_SHARD"] == EXPECTED_SHARD_ENV
    assert job["env"]["TCKDB_TEST_SHARD_REPORT"].endswith("shard-${{ matrix.gate }}-${{ matrix.slice }}.json")
    # No step may override it: a step that sets its own value could run a
    # different share than the matrix entry says.
    for step in job["steps"]:
        assert "TCKDB_TEST_SHARD" not in (step.get("env") or {}), step.get("name")


@pytest.mark.parametrize("gate", sorted(GATE_SCRIPTS))
def test_every_file_a_gate_selects_is_run_by_exactly_one_slice(gate: str) -> None:
    """The partition property, evaluated over the files on disk.

    ``shard_of`` is a pure function of the path, so a file cannot be in two
    slices; what can go wrong is a slice number outside ``1..n`` (a file no
    job asks for), a slice that is empty (a job that checks nothing), or a
    plan entry that files a test under the wrong gate.
    """
    plan = ci_sharding.load_plan()
    count = plan[gate]["slices"]
    selection = _gate_selection(gate)
    files = [path for path in _backend_test_files() if selection.covers(f"backend/{path}")]
    assert files, f"{gate}: the gate selects no test files; the selection is being read wrongly"

    slices = ci_sharding.partition(files, gate, count, plan)
    assert sorted(slices) == list(range(1, count + 1))
    flat = [path for members in slices.values() for path in members]
    assert sorted(flat) == sorted(files), f"{gate}: the slices do not add up to the gate's files"
    assert len(flat) == len(set(flat)), f"{gate}: a file is in two slices"
    empty = [index for index, members in slices.items() if not members]
    assert not empty, f"{gate}: slice(s) {empty} would run nothing"

    misfiled = sorted(
        path
        for path in plan[gate]["files"]
        if (REPO_ROOT / "backend" / path).exists() and path not in set(files)
    )
    assert not misfiled, (
        f"the plan files these under {gate!r} but the gate does not select them (regenerate it with "
        f"backend/scripts/ci_shard_plan.py): {misfiled}"
    )


def test_a_file_the_plan_has_never_seen_still_lands_in_a_slice() -> None:
    """A new test file needs no plan entry to be run -- that is the safety."""
    plan = ci_sharding.load_plan()
    for gate in GATE_SCRIPTS:
        count = plan[gate]["slices"]
        seen = {ci_sharding.shard_of(f"tests/brand_new/test_{n}.py", gate, count, plan) for n in range(400)}
        assert seen <= set(range(1, count + 1))
        assert seen == set(range(1, count + 1)), "the fallback should spread new files over every slice"


def test_backend_ci_checks_the_slices_add_up() -> None:
    """The aggregate job runs the cross-slice check, after a checkout, on every slice's report."""
    workflow = _workflow(".github/workflows/backend-ci.yml")
    job = workflow["jobs"]["backend-ci"]
    assert set(job["needs"]) == {"quick-checks", "backend-gate"}
    runs = [step.get("run", "") for step in job["steps"]]
    assert any("check_gate_shards.py" in run for run in runs)
    assert any(str(step.get("uses", "")).startswith("actions/checkout@") for step in job["steps"])
    downloads = [step for step in job["steps"] if str(step.get("uses", "")).startswith("actions/download-artifact@")]
    assert len(downloads) == 1 and downloads[0]["with"]["pattern"] == "shard-*"
    # The slice reports are produced by an upload step in every slice.
    uploads = [
        step for step in workflow["jobs"]["backend-gate"]["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    assert uploads and uploads[0]["with"]["name"].startswith("shard-")
    assert not any(step.get("if") for step in job["steps"]), (
        "no step of the aggregate may be conditional: a skipped check is a passed one"
    )
    assert not any(step.get("continue-on-error") for step in job["steps"])


def test_quick_checks_keep_every_check_that_left_the_api_slice() -> None:
    """Lint, types, hygiene, migrations, OpenAPI and MCP moved; none was dropped."""
    steps = {step.get("name") for step in _workflow(".github/workflows/backend-ci.yml")["jobs"]["quick-checks"]["steps"]}
    required = {
        "Lint (ruff)",
        "Lint (non-ASCII in runtime strings)",
        "Type check (mypy, scoped)",
        "Hygiene checks",
        "Alembic upgrade head",
        "Alembic drift check",
        "OpenAPI golden snapshot",
        "MCP integration gate",
    }
    assert required <= steps, f"missing from quick-checks: {sorted(required - steps)}"
    job = _workflow(".github/workflows/backend-ci.yml")["jobs"]["quick-checks"]
    assert not any(step.get("if") or step.get("continue-on-error") for step in job["steps"])


def test_quick_checks_install_the_mcp_package_before_its_gate() -> None:
    """The HTTP-mode tests need the ``mcp`` SDK; they fail, not skip, on CI without it."""
    steps = _workflow(".github/workflows/backend-ci.yml")["jobs"]["quick-checks"]["steps"]
    names = [step.get("name") for step in steps]
    install = names.index("Install backend packages")
    gate = names.index("MCP integration gate")
    assert install < gate
    assert "pip install -e integrations/mcp" in steps[install]["run"]


def _required_modules() -> set[tuple[str, str]]:
    """``require_module(name, install=...)`` calls under backend/tests/.

    ``(test file, install command)`` pairs. Read with ``ast``
    rather than imported, since this file runs with ``--noconftest`` and
    without the backend on the path.
    """
    import ast

    found: set[tuple[str, str]] = set()
    for path in sorted((BACKEND_ROOT / "tests").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "require_module(" not in source:
            continue
        tree = ast.parse(source)
        # ``install=`` may name a module-level string constant.
        constants = {
            target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "require_module"):
                continue
            install = next((kw.value for kw in node.keywords if kw.arg == "install"), None)
            if isinstance(install, ast.Name):
                value = constants.get(install.id)
            elif isinstance(install, ast.Constant) and isinstance(install.value, str):
                value = install.value
            else:
                value = None
            assert value is not None, (
                f"{path.relative_to(REPO_ROOT)}:{node.lineno}: require_module needs install= as a "
                "string literal or a module-level string constant, so this check can read it"
            )
            found.add((path.relative_to(REPO_ROOT).as_posix(), value))
    return found


def _pip_installs(workflow_rel: str, flag: str) -> set[str]:
    """Every ``pip install ... <flag> <target>`` target in a workflow's run steps.

    ``flag`` is ``-e`` (an editable path) or ``-r`` (a requirements file).
    """
    targets: set[str] = set()
    for job in _workflow(workflow_rel)["jobs"].values():
        for step in job.get("steps", []):
            for line in _join_continuations(step.get("run") or ""):
                if line.startswith("#"):
                    continue
                tokens = shlex.split(line)
                for index, token in enumerate(tokens[:-1]):
                    if token == flag and "install" in tokens[:index]:
                        targets.add(tokens[index + 1].split("[", 1)[0])
    return targets


#: The install commands ``require_module`` may cite, and the pip flag whose
#: target the workflow has to install.
_INSTALL_FORMS = (("pip install -e ", "-e"), ("pip install --no-deps -r ", "-r"))


@pytest.mark.parametrize(
    "workflow_rel",
    [".github/workflows/backend-ci.yml", ".github/workflows/backend-nightly.yml"],
)
def test_backend_workflows_install_what_require_module_needs(workflow_rel: str) -> None:
    """A dependency a test fails-not-skips on CI must be installed by CI.

    ``tests/_ci_dependency.require_module`` turns a missing package into a
    collection error on CI, so a missing install line is caught when the
    suite runs. This catches it earlier and names the step: every install
    command a backend test cites must appear in each workflow that runs
    the backend suite.
    """
    required = _required_modules()
    # Guard the guard: an empty scan would pass whatever the workflow says.
    assert any(rel.startswith("backend/tests/client_builder_contract/") for rel, _ in required), (
        "found no require_module call in tests/client_builder_contract/; the scan is not seeing them"
    )
    installed = {flag: _pip_installs(workflow_rel, flag) for _, flag in _INSTALL_FORMS}
    missing = sorted(
        (rel, install)
        for rel, install in required
        for prefix, flag in _INSTALL_FORMS
        if install.startswith(prefix) and install.removeprefix(prefix).strip() not in installed[flag]
    )
    assert not missing, (
        f"{workflow_rel} does not install what these tests require (installs: {sorted(installed)}):\n  "
        + "\n  ".join(f"{rel}: {install}" for rel, install in missing)
    )


@pytest.mark.parametrize("workflow_rel", REQUIRED_WORKFLOWS)
def test_required_workflows_run_on_pull_requests(workflow_rel: str) -> None:
    assert "pull_request" in _triggers(_workflow(workflow_rel)), (
        f"{workflow_rel} is listed as a required gate but has no pull_request "
        "trigger, so nothing it checks gates a merge."
    )


@pytest.mark.parametrize("workflow_rel", REQUIRED_WORKFLOWS)
def test_required_workflows_run_in_the_merge_queue(workflow_rel: str) -> None:
    """GitHub evaluates no ``paths:`` filter for a queue commit, so these run in full there.

    A required workflow without this trigger never reports on a queue commit
    and the queue waits on it until its timeout removes the entry.
    """
    merge_group = _triggers(_workflow(workflow_rel)).get("merge_group", "absent")
    assert merge_group != "absent", f"{workflow_rel} has no merge_group trigger, so it never reports in the queue."
    assert isinstance(merge_group, dict), f"{workflow_rel}: merge_group needs an explicit types list"
    assert merge_group.get("types") == ["checks_requested"]
    assert "paths" not in merge_group and "paths-ignore" not in merge_group


def _step_running(workflow_rel: str, script: str) -> dict:
    steps = [
        step
        for job in _workflow(workflow_rel)["jobs"].values()
        for step in job.get("steps", [])
        if script in str(step.get("run", ""))
    ]
    assert len(steps) == 1, f"expected exactly one step running {script}, found {len(steps)}"
    return steps[0]


def test_required_gates_reports_on_the_queue_head() -> None:
    """The gate runs are attached to the queue head, so the job names it rather than relying on a fallback."""
    run = _step_running(DIRECTLY_REQUIRED_WORKFLOW, "python backend/scripts/aggregate_pr_gates.py")["run"]
    head = run.split("--head-sha", 1)[1].split("--run-id", 1)[0]
    assert "github.event.merge_group.head_sha" in head
    assert "github.event.pull_request.head.sha" in head


def test_the_queue_base_is_asserted_in_the_queue() -> None:
    """The version and debt checks compare against ``merge_group.base_sha``; pin what it must be."""
    steps = [step for job in _repo_gate_jobs().values() for step in job.get("steps", [])]
    assertion = [step for step in steps if "merge_group.base_sha" in str(step.get("run", ""))]
    guards = [step for step in assertion if step.get("if") == "github.event_name == 'merge_group'"]
    assert len(guards) == 1, "exactly one step, run only in the queue, asserts the queue commit sits on its group base"
    text = str(guards[0].get("run", ""))
    assert "^1" in text and "exit 1" in text


def test_repo_gate_is_not_path_filtered() -> None:
    """The guard itself must run on every pull request.

    If ``repo-gate.yml`` grew a ``paths:`` filter, a pull request that
    added an ungated test directory outside that filter would not run
    this file, and the check would go quiet in exactly the case it exists
    for. It is cheap enough (no database, no conda, seconds) that there is
    no reason to filter it.
    """
    pull_request = _triggers(_workflow(".github/workflows/repo-gate.yml")).get("pull_request")
    assert not (isinstance(pull_request, dict) and pull_request.get("paths")), (
        "repo-gate.yml must run on every pull request. A path filter here is "
        "a hole shaped exactly like the ones this file exists to close."
    )


# ---------------------------------------------------------------------------
# The bridge from "required" (a GitHub setting) to "runs" (this tree)
#
# REQUIRED_WORKFLOWS above is an include-list because GitHub keeps
# "required" in branch settings. Three of its four entries are path-filtered
# and therefore cannot be listed there at all; they gate a merge only
# because the "Required gates" job in repo-gate.yml waits for them. These
# checks are what stop that sentence from quietly becoming false.
# ---------------------------------------------------------------------------


def _repo_gate_jobs() -> dict:
    return _workflow(DIRECTLY_REQUIRED_WORKFLOW)["jobs"]


def _job_named(name: str) -> dict:
    jobs = [job for job in _repo_gate_jobs().values() if job.get("name") == name]
    assert len(jobs) == 1, f"expected exactly one job named {name!r} in {DIRECTLY_REQUIRED_WORKFLOW}, found {len(jobs)}"
    return jobs[0]


@pytest.mark.parametrize("context", REQUIRED_CONTEXTS)
def test_the_required_contexts_exist_as_job_names(context: str) -> None:
    """Branch protection lists job names. A renamed job is an un-required gate.

    GitHub matches a required status check by its context string. Rename
    the job and the context stops reporting; the pull request then blocks
    on a check that will never arrive, and the fix somebody reaches for
    under pressure is to delete the requirement.
    """
    _job_named(context)


def test_every_required_workflow_is_actually_required() -> None:
    """The two lists have to be one list.

    ``REQUIRED_WORKFLOWS`` says which workflows gate a merge; the
    aggregate job's ``AGGREGATED_WORKFLOWS`` says which ones it waits for.
    A workflow in the first and not the second is a suite this file
    reports as gating a pull request while nothing blocks the merge on it
    -- which is the state the whole repository was in until the aggregate
    existed. A workflow in the second and not the first is a gate that
    blocks merges without being declared.
    """
    aggregated = set(gates.AGGREGATED_WORKFLOWS)
    declared = set(REQUIRED_WORKFLOWS) - {DIRECTLY_REQUIRED_WORKFLOW}
    assert aggregated == declared, (
        "backend/scripts/aggregate_pr_gates.py waits for "
        f"{sorted(aggregated)} but REQUIRED_WORKFLOWS declares {sorted(declared)} "
        "as gating a pull request indirectly."
    )
    assert DIRECTLY_REQUIRED_WORKFLOW not in aggregated, (
        "the aggregate must not wait for its own workflow; it would never finish."
    )


def test_required_gates_job_is_named_and_unconditional() -> None:
    """No ``needs:``, no ``if:``, on purpose.

    A job GitHub skips reports the conclusion ``skipped``, and branch
    protection accepts a skipped required check as satisfied. So any
    condition on this job -- including a ``needs:`` on a sibling that
    failed -- is a way for the gate to be satisfied without running. The
    single event test the script does need lives in Python, where it is a
    code path with a test against it rather than an expression nothing
    evaluates.
    """
    job = _job_named("Required gates")
    assert "needs" not in job, (
        "a `needs:` here means a failed dependency skips this job, and a skipped "
        "required check counts as satisfied."
    )
    assert "if" not in job, "an `if:` here is a way for the required check to pass by being skipped."


def test_required_gates_job_can_read_what_it_reports_on() -> None:
    permissions = _job_named("Required gates").get("permissions", {})
    assert permissions.get("actions") == "read", "without actions: read it cannot see the gate conclusions"
    assert permissions.get("pull-requests") == "read", (
        "without pull-requests: read it cannot see the changed files, which is "
        "what decides whether an absent run is legitimate"
    )


def test_frontend_gate_runs_the_locked_quality_contract() -> None:
    """The frontend workflow must execute every command proved locally.

    Registering a workflow with the aggregate only proves that GitHub waited
    for it. Pinning the steps here proves the awaited job actually installs
    the lockfile, lints, runs the tests, produces a release build, and then
    checks that build loads nothing from another host -- the
    check reads ``dist/``, so it must come after the build step.
    """
    workflow = _workflow(".github/workflows/frontend-ci.yml")
    jobs = list(workflow["jobs"].values())
    assert len(jobs) == 1, "the frontend gate should have one all-or-nothing job"
    job = jobs[0]
    assert "if" not in job, "a conditional frontend job can skip the required quality contract"
    assert not job.get("continue-on-error", False), "frontend failures must fail the required job"
    assert job.get("defaults", {}).get("run", {}).get("working-directory") == "frontend"

    command_steps = [step for step in job.get("steps", []) if step.get("run")]
    commands = [step["run"] for step in command_steps]
    assert commands == ["npm ci", "npm run lint", "npm test", "npm run build", "npm run check:dist"]
    for step in command_steps:
        assert "if" not in step, f"{step['run']!r} must run unconditionally"
        assert not step.get("continue-on-error", False), f"{step['run']!r} must block on failure"
        assert step.get("working-directory", "frontend") == "frontend"

    setup_node = [
        step
        for step in job.get("steps", [])
        if str(step.get("uses", "")).startswith("actions/setup-node@")
    ]
    assert len(setup_node) == 1
    with_config = setup_node[0].get("with", {})
    assert str(with_config.get("node-version")) == "22"
    assert with_config.get("cache") == "npm"
    assert with_config.get("cache-dependency-path") == "frontend/package-lock.json"


def test_frontend_gate_runs_for_frontend_prs_and_main_pushes() -> None:
    """The merge gate and post-merge run must share the same narrow paths."""
    triggers = _triggers(_workflow(".github/workflows/frontend-ci.yml"))
    pull_request = triggers.get("pull_request")
    push = triggers.get("push")
    assert isinstance(pull_request, dict)
    assert isinstance(push, dict)
    assert push.get("branches") == ["main"]
    assert push.get("paths") == pull_request.get("paths") == [
        ".github/workflows/frontend-ci.yml",
        "frontend/**",
        "docs/guides/api_vocabulary.md",  # read by frontend/src/domain/apiVocabulary.parity.test.ts
    ]
    assert "workflow_dispatch" in triggers


IMAGE_TAGS_BLOCK_NEEDLES = (
    "type=raw,value=latest,enable={{is_default_branch}}",
    "type=sha,format=long",
    "type=semver,pattern={{version}}",
    "type=semver,pattern={{major}}.{{minor}}",
)


def _tag_lines(tags: str) -> list[str]:
    return [
        line.strip()
        for line in tags.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def _assert_native_multiarch_workflow(
    workflow: dict, *, cache_prefix: str, context: str, dockerfile: str, smoke_name: str
) -> tuple[dict, dict]:
    """Pin the native per-platform build-then-merge image layout.

    Each assertion exists because dropping the thing it checks leaves a green
    workflow that publishes something wrong: no arm64 leg means an image the
    Pi cannot pull, QEMU is the hang this layout removes, a missing timeout
    is a 6-hour hang, and a missing tag or digest guard changes what gets
    published.
    """
    jobs = workflow["jobs"]
    assert set(jobs) == {"build", "merge"}
    job = jobs["build"]
    merge = jobs["merge"]
    assert job.get("if") == "github.repository == 'TCKDB/TCKDB'"
    assert merge.get("if") == "github.repository == 'TCKDB/TCKDB'"
    assert merge.get("needs") == "build"

    include = job["strategy"]["matrix"]["include"]
    assert {entry["platform"] for entry in include} == {"linux/amd64", "linux/arm64"}
    assert {entry["runner"] for entry in include} == {"ubuntu-latest", "ubuntu-24.04-arm"}
    for entry in include:
        assert entry["arch"] in entry["platform"]
    for wf_job in (job, merge):
        for step in wf_job.get("steps", []):
            assert not str(step.get("uses", "")).startswith("docker/setup-qemu-action@")

    assert "timeout-minutes" in job and "timeout-minutes" in merge
    steps = job["steps"]
    for wf_job in (job, merge):
        for step in wf_job["steps"]:
            if str(step.get("uses", "")).startswith("docker/build-push-action@"):
                assert "timeout-minutes" in step, step.get("name")

    names = [step.get("name") for step in steps]
    smoke = names.index(smoke_name)
    publish = names.index("Push by digest")
    assert "timeout-minutes" in steps[smoke], "the smoke step must have its own timeout"
    assert smoke < publish, "the image must be run before it is published"
    login = [
        i for i, step in enumerate(steps)
        if str(step.get("uses", "")).startswith("docker/login-action@")
    ]
    assert login and login[0] < publish, "the build leg must log in before it pushes"

    for step in steps[:publish]:
        if str(step.get("uses", "")).startswith("docker/build-push-action@"):
            assert step["with"]["platforms"] == "${{ matrix.platform }}"
            assert f"scope={cache_prefix}-${{{{ matrix.arch }}}}" in step["with"]["cache-from"]

    publish_step = steps[publish]
    assert publish_step["with"]["context"] == context
    assert publish_step["with"]["file"] == dockerfile
    assert publish_step["with"]["platforms"] == "${{ matrix.platform }}"
    assert "push-by-digest=true" in publish_step["with"]["outputs"]
    assert f"scope={cache_prefix}-${{{{ matrix.arch }}}}" in publish_step["with"]["cache-from"]
    assert f"scope={cache_prefix}-${{{{ matrix.arch }}}}" in publish_step["with"]["cache-to"]

    # The full tags block, in both metadata steps, so labels and tags agree
    # with what main published before the split.
    build_meta = next(step for step in steps if step.get("id") == "meta")
    merge_meta = next(step for step in merge["steps"] if step.get("id") == "meta")
    merge_tags = _tag_lines(merge_meta["with"]["tags"])
    assert merge_tags == list(IMAGE_TAGS_BLOCK_NEEDLES)
    assert _tag_lines(build_meta["with"]["tags"]) == merge_tags

    download = next(
        step for step in merge["steps"]
        if str(step.get("uses", "")).startswith("actions/download-artifact@")
    )
    assert download["with"]["merge-multiple"] is True

    create = next(
        step for step in merge["steps"] if "imagetools create" in str(step.get("run", ""))
    )
    assert '[ "$(ls | wc -l)" = "2" ]' in create["run"], "the 2-digest guard"
    assert create["env"]["META_JSON"] == "${{ steps.meta.outputs.json }}"
    assert '"$META_JSON"' in create["run"]

    inspect = next(
        step for step in merge["steps"] if "imagetools inspect" in str(step.get("run", ""))
    )
    assert "sha-${{ github.sha }}" in inspect["env"]["IMAGE_REF"]
    for platform in ("linux/amd64", "linux/arm64"):
        assert platform in inspect["run"], f"the inspect step must assert {platform}"
    return job, merge


def test_api_image_publish_workflow_is_native_per_platform() -> None:
    """The API image must build each platform natively and merge by digest."""
    workflow = _workflow(".github/workflows/build-api-image.yml")
    triggers = _triggers(workflow)
    push = triggers.get("push")
    assert isinstance(push, dict)
    assert push.get("branches") == ["main"]
    assert push.get("tags") == ["v*"]
    assert "workflow_dispatch" in triggers
    job, _merge = _assert_native_multiarch_workflow(
        workflow,
        cache_prefix="api",
        context=".",
        dockerfile="backend/Dockerfile",
        smoke_name="Smoke test — the image must import and serve",
    )
    names = [step.get("name") for step in job["steps"]]
    assert any(str(n).startswith("Smoke test — imports on") for n in names), (
        "every leg must run the native import check"
    )


def test_mcp_image_publish_workflow_is_native_per_platform() -> None:
    """The MCP image is published only after a container has served MCP and forwarded a key."""
    smoke_name = "Smoke test — MCP over HTTP forwards the caller's key and refuses a bad Origin"
    workflow = _workflow(".github/workflows/build-mcp-image.yml")
    triggers = _triggers(workflow)
    push = triggers.get("push")
    assert isinstance(push, dict)
    assert push.get("branches") == ["main"]
    assert push.get("tags") == ["v*"]
    assert set(push.get("paths", [])) == {"integrations/mcp/**", ".github/workflows/build-mcp-image.yml"}
    assert "workflow_dispatch" in triggers
    assert workflow["env"]["REGISTRY_IMAGE"] == "docker.io/${{ secrets.DOCKERHUB_USERNAME }}/tckdb-mcp"

    job, _merge = _assert_native_multiarch_workflow(
        workflow,
        cache_prefix="mcp",
        context="integrations/mcp",
        dockerfile="integrations/mcp/Dockerfile",
        smoke_name=smoke_name,
    )
    smoke = next(step for step in job["steps"] if step.get("name") == smoke_name)["run"]
    for expected in (
        "integrations/mcp/scripts/smoke_api.py",
        '"method":"initialize"',
        '"method":"tools/list"',
        "Authorization: Bearer smoke-key",
        '.headers.x_api_key == "smoke-key"',
        ".headers.authorization == null",
        '.headers.x_real_ip == "203.0.113.9"',
        "Origin: https://evil.example",
        "403",
    ):
        assert expected in smoke, f"the MCP smoke must prove {expected!r}"


def test_frontend_image_publish_workflow_cannot_silently_skip_shipping_changes() -> None:
    """The Pi image workflow must follow every shipping input and smoke first.

    Image publication intentionally happens only after merge, but a changed
    frontend Dockerfile, deploy script, or workflow must still start it on
    ``main``. This keeps a UI commit from becoming an undeployable commit
    merely because CI's path filter did not know its deployment files existed.
    """
    workflow = _workflow(".github/workflows/build-frontend-image.yml")
    triggers = _triggers(workflow)
    push = triggers.get("push")
    assert isinstance(push, dict)
    assert push.get("branches") == ["main"]
    assert set(push.get("paths", [])) == {
        "frontend/**",
        ".github/workflows/build-frontend-image.yml",
    }
    assert "workflow_dispatch" in triggers

    job, merge = _assert_native_multiarch_workflow(
        workflow,
        cache_prefix="frontend",
        context="frontend",
        dockerfile="frontend/Dockerfile",
        smoke_name="Smoke test — SPA fallback and same-origin API proxy",
    )
    steps = job["steps"]
    smoke = [step.get("name") for step in steps].index(
        "Smoke test — SPA fallback and same-origin API proxy"
    )
    smoke_step = steps[smoke]
    command = smoke_step["run"]
    for expected in (
        "frontend/scripts/ops/smoke_api.py",
        "X-Real-IP: 203.0.113.9",
        "X-Forwarded-Proto: https",
        "docker rm -f tckdb-api",
        "old_api_ip=",
        "api-ip-reservation",
        'test "$old_api_ip" != "$new_api_ip"',
        "API_RESPONSE=api-new",
        ".response == \"api-new\"",
    ):
        assert expected in command, f"frontend smoke must prove {expected!r}"

    jq = re.search(r"jq -e \\\n\s+'(?P<program>[^']+)'", command)
    assert jq, "the forwarded-header jq program must be a single shell-safe argument"
    assert re.sub(r"\s+", " ", jq.group("program")).strip() == (
        '(.response == "api-old") and (.headers.x_real_ip == "203.0.113.9") '
        'and (.headers.x_forwarded_proto == "https")'
    )


def test_the_aggregate_and_its_tests_both_run_in_the_unfiltered_workflow() -> None:
    """The aggregate's own tests must not be gated by the aggregate.

    ``backend/tests/scripts/`` is covered by the complement gate, which is
    path-filtered on ``backend/**`` -- so a pull request that broke the
    aggregator while touching backend/ would be reported on by the very
    mechanism it broke. Running these two in the unfiltered workflow makes
    the report independent of its subject.
    """
    text = (REPO_ROOT / DIRECTLY_REQUIRED_WORKFLOW).read_text(encoding="utf-8")
    assert "backend/scripts/aggregate_pr_gates.py" in text, (
        "repo-gate.yml must invoke the aggregate script; a required context "
        "whose job runs nothing is the defect this repository keeps shipping."
    )
    assert "backend/tests/scripts/test_aggregate_pr_gates.py" in text


# ---------------------------------------------------------------------------
# Non-vacuity: the checks above pass trivially if the parser reports
# everything as covered, so pin that each mechanism actually discriminates.
# ---------------------------------------------------------------------------


def test_ignores_are_honoured_by_the_parser() -> None:
    rest = _script_selection("backend/scripts/test-rest.sh")
    assert rest.covers("backend/tests/db/test_identifier_lengths.py")
    assert not rest.covers("backend/tests/api/test_api_health.py")
    assert not rest.covers("backend/tests/services/scientific_read/test_species.py")


def test_prefix_matching_is_segment_wise() -> None:
    assert _is_under("backend/tests/api/test_x.py", "backend/tests/api")
    assert not _is_under("backend/tests/api_extra/test_x.py", "backend/tests/api")
    assert _is_under("backend/tests/api", "backend/tests/api")


def test_bare_pytest_resolves_testpaths_rather_than_the_whole_directory() -> None:
    """Bare ``pytest`` in clients/python sees testpaths, not every test under the directory."""
    assert _testpaths("clients/python") == ["clients/python/tests"]


def test_positional_paths_are_taken_only_after_the_pytest_token() -> None:
    selection = Selection("probe")
    _absorb_args(selection, shlex.split("conda run -n tckdb_env pytest -q backend/tests/scripts"), ".")
    assert selection.paths == {"backend/tests/scripts"}, (
        "`-n tckdb_env` must not contribute a path, and the path after pytest must."
    )


def test_launcher_flags_do_not_swallow_the_pytest_token() -> None:
    """``python -m pytest X`` selects X.

    ``-m`` is also pytest's marker option. A parser that starts consuming
    option values before it has seen ``pytest`` treats the word ``pytest``
    as the value of ``-m``, finds no arguments, and falls back to
    ``testpaths`` -- which is how the first draft of this file reported
    the whole repository as covered by a step that runs one test module,
    with all eighteen assertions green.
    """
    selection = Selection("probe")
    _absorb_args(selection, shlex.split("python -m pytest --noconftest -q backend/tests/scripts"), ".")
    assert selection.paths == {"backend/tests/scripts"}

    client = Selection("probe")
    _absorb_args(client, shlex.split("python -m pytest tests"), "clients/python")
    assert client.paths == {"clients/python/tests"}


def test_gate_script_arguments_are_pytest_arguments() -> None:
    """No ``pytest`` token appears on a gate-script line; its flags are still pytest's."""
    selection = Selection("probe")
    _absorb_args(
        selection,
        shlex.split("conda run -n tckdb_env bash backend/scripts/test-api.sh --ignore=tests/api/scientific/"),
        "backend",
        after_pytest=True,
    )
    assert selection.ignored == {"backend/tests/api/scientific"}


def test_unexpanded_shell_fragments_are_not_paths() -> None:
    selection = Selection("probe")
    _absorb_args(selection, shlex.split('pytest "${TCKDB_PYTEST_ARGS[@]}" tests/ "$@"'), "backend")
    assert selection.paths == {"backend/tests"}


def test_syntax_checks_are_not_counted_as_invocations() -> None:
    assert _is_syntax_check(shlex.split("bash -n backend/scripts/test-rest.sh"))
    assert not _is_syntax_check(shlex.split("conda run -n tckdb_env bash backend/scripts/test-rest.sh"))


def test_path_filter_matching_discriminates() -> None:
    assert _workflow_triggers_on(".github/workflows/backend-ci.yml", "backend/tests/db/test_x.py")
    assert not _workflow_triggers_on(".github/workflows/backend-ci.yml", "clients/python/tests/test_x.py")
    assert _workflow_triggers_on(".github/workflows/python-client-ci.yml", "clients/python/tests/test_x.py")
    assert not _workflow_triggers_on(".github/workflows/python-client-ci.yml", "backend/tests/db/test_x.py")
    # No filter at all means every pull request.
    assert _workflow_triggers_on(".github/workflows/repo-gate.yml", "anywhere/test_x.py")


def test_the_walk_reaches_beyond_the_backend() -> None:
    """A walk that stopped at backend/tests/ is the defect, not the design."""
    files = _test_files()
    for expected in (
        "backend/tests/scripts/test_gate_coverage.py",
        "clients/python/tests/test_openapi_parity.py",
        "integrations/mcp/tests/test_config.py",
        "schemas/python/tckdb-schemas/tests/test_import_boundaries.py",
    ):
        assert expected in files, f"{expected} exists but the walk did not find it"


def test_both_pytest_file_spellings_are_walked() -> None:
    assert _is_test_file("test_thing.py")
    assert _is_test_file("thing_test.py")
    assert not _is_test_file("contest_helpers.py")
    assert not _is_test_file("test_fixture.json")

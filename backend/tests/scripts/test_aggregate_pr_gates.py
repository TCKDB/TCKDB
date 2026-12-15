"""The aggregate gate must be able to fail.

``backend/scripts/aggregate_pr_gates.py`` is the check that branch
protection lists, so every test suite in this repository gates a merge
through it and nothing else. That makes the interesting property not
"does it pass on a good pull request" but "is there any pull request on
which it passes without having checked anything". This repository has
shipped four guards that could not fail (a nightly red nobody read,
a sweep that verified nothing and exited 0, a step that never
executed, three suites run by no job), and two of the guards written
to close that family shipped containing it. So the tests below are
weighted toward the four ways this one could join them:

  * an absent workflow run read as "legitimately skipped" when it is
    merely late -- a false pass;
  * a failing gate whose conclusion is not one of the strings the folder
    treats as failure -- a false pass;
  * a gate that never appears being waited on forever -- a hang, which
    on a required check is indistinguishable from a block;
  * a GitHub API hiccup reported as though a gate had gone red -- a false
    *fail*, the mirror image of the first three and the one that actually
    bites when a 504 blocks a pull request whose gates had
    all passed.

The retry tests below assert **attempt counts**, not just outcomes. A
test that only asserts "a bad status exits non-zero" passes against the
unfixed code, which is how the defect survived: the outcome was right and
the number of attempts was the whole bug.

The decision core is pure and the API is a callable, so all four are
reachable here without a network -- the fourth by handing that callable
an exception instead of a payload.

Run under ``--noconftest`` by ``.github/workflows/repo-gate.yml`` as well
as by the backend complement gate, hence the importlib loader below
rather than ``from scripts import ...``: the repo gate has no backend
rootdir and no conftest, and inserting ``backend/scripts`` onto
``sys.path`` there would put ``lib``, ``dev``, ``ops`` and ``validation``
ahead of real packages.
"""

from __future__ import annotations

import email.message
import importlib.util
import urllib.error
from pathlib import Path

import pytest
import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gates = _load_module("aggregate_pr_gates", BACKEND_ROOT / "scripts" / "aggregate_pr_gates.py")

BACKEND_CI = ".github/workflows/backend-ci.yml"
CLIENT_CI = ".github/workflows/python-client-ci.yml"
FRONTEND_CI = ".github/workflows/frontend-ci.yml"

OWN_RUN_ID = 999


def run(path: str, *, status: str = "completed", conclusion: str | None = "success", run_id: int = 1, **extra):
    payload = {
        "id": run_id,
        "path": path,
        "event": "pull_request",
        "status": status,
        "conclusion": conclusion,
        "run_started_at": "2026-08-12T00:00:00Z",
    }
    payload.update(extra)
    return payload


def own_run(event: str = "pull_request"):
    """The repo-gate run this job is executing in, as the API reports it."""
    return run(".github/workflows/repo-gate.yml", status="in_progress", conclusion=None, run_id=OWN_RUN_ID, event=event)


def queue_run(path: str, **kwargs):
    """A run of ``path`` started by the merge queue."""
    return run(path, event="merge_group", **kwargs)


# ---------------------------------------------------------------------------
# The three states, at the level of one workflow
# ---------------------------------------------------------------------------


def test_a_passing_run_passes():
    state, _ = gates.classify_workflow(
        BACKEND_CI, runs=[own_run(), run(BACKEND_CI)], path_expected=True, listing_settled=True
    )
    assert state == gates.PASSED


@pytest.mark.parametrize(
    "conclusion",
    ["failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale", "neutral", "skipped"],
)
def test_every_non_success_conclusion_is_a_failure(conclusion):
    """The fold is an allow-list of one, on purpose.

    ``skipped`` is in this list and is the subtle one: a *run* concluding
    skipped means every job in it was skipped, so the gate did not
    execute. Reading that as "fine, nothing to do" is precisely the shape
    of a step that never executed.
    """
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), run(BACKEND_CI, conclusion=conclusion)],
        path_expected=True,
        listing_settled=True,
    )
    assert state == gates.FAILED, f"{conclusion!r} must not be read as success"


def test_an_absent_run_the_filter_explains_is_not_applicable():
    state, _ = gates.classify_workflow(CLIENT_CI, runs=[own_run()], path_expected=False, listing_settled=True)
    assert state == gates.NOT_APPLICABLE


# ---------------------------------------------------------------------------
# Skipped vs not started -- the distinction the whole design turns on
# ---------------------------------------------------------------------------


def test_absence_means_nothing_until_this_job_can_see_its_own_run():
    """The interlock. Before it, an empty listing is pending, never a pass.

    Without this, a listing that has not yet been populated for the event
    reads as "no gates ran" and every pull request passes instantly --
    the false pass that a required check makes invisible, because a green
    check is what everyone expects to see.
    """
    state, reason = gates.classify_workflow(CLIENT_CI, runs=[], path_expected=False, listing_settled=False)
    assert state == gates.PENDING
    assert "own run" in reason


def test_an_absent_run_the_filter_does_not_explain_stays_pending():
    """Expected but missing is never excused; it waits and then fails."""
    state, _ = gates.classify_workflow(BACKEND_CI, runs=[own_run()], path_expected=True, listing_settled=True)
    assert state == gates.PENDING


def test_a_run_that_exists_is_honoured_even_when_the_filter_did_not_expect_it():
    """Filter disagreement resolves toward checking, not toward excusing.

    A bug in the glob matcher can cost a wait. It must not be able to buy
    a pass for a workflow that actually ran and failed.
    """
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), run(BACKEND_CI, conclusion="failure")],
        path_expected=False,
        listing_settled=True,
    )
    assert state == gates.FAILED


def test_an_unfinished_run_is_pending_not_passed():
    for status in ("queued", "in_progress", "waiting", "requested", "pending"):
        state, _ = gates.classify_workflow(
            BACKEND_CI,
            runs=[own_run(), run(BACKEND_CI, status=status, conclusion=None)],
            path_expected=True,
            listing_settled=True,
        )
        assert state == gates.PENDING, status


def test_completed_without_a_conclusion_is_pending():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), run(BACKEND_CI, conclusion=None)],
        path_expected=True,
        listing_settled=True,
    )
    assert state == gates.PENDING


def test_the_latest_run_for_a_workflow_wins():
    stale = run(BACKEND_CI, conclusion="failure", run_id=1, run_started_at="2026-08-12T00:00:00Z")
    fresh = run(BACKEND_CI, conclusion="success", run_id=2, run_started_at="2026-08-12T01:00:00Z")
    state, _ = gates.classify_workflow(
        BACKEND_CI, runs=[own_run(), stale, fresh], path_expected=True, listing_settled=True
    )
    assert state == gates.PASSED


def test_a_dispatch_run_does_not_stand_in_for_the_pull_request_run():
    """Otherwise a green manual re-run at the same commit launders a red PR."""
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), run(BACKEND_CI, event="workflow_dispatch")],
        path_expected=True,
        listing_settled=True,
    )
    assert state == gates.PENDING


def test_another_workflows_run_is_not_mistaken_for_this_one():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), run(CLIENT_CI, conclusion="success")],
        path_expected=True,
        listing_settled=True,
    )
    assert state == gates.PENDING


# ---------------------------------------------------------------------------
# The fold
# ---------------------------------------------------------------------------


def test_failure_beats_pending_beats_success():
    assert gates.overall_state({"a": (gates.PASSED, ""), "b": (gates.FAILED, "")}) == gates.FAILED
    assert gates.overall_state({"a": (gates.PENDING, ""), "b": (gates.FAILED, "")}) == gates.FAILED
    assert gates.overall_state({"a": (gates.PASSED, ""), "b": (gates.PENDING, "")}) == gates.PENDING
    assert gates.overall_state({"a": (gates.PASSED, ""), "b": (gates.NOT_APPLICABLE, "")}) == gates.PASSED


# ---------------------------------------------------------------------------
# Path filters against the real workflows in this repository
# ---------------------------------------------------------------------------


def _real(rel: str) -> dict:
    return gates.load_workflow(rel, REPO_ROOT)


def test_a_paper_only_change_expects_no_gate():
    """Case 3 of the bite tests, as a unit."""
    changed = ["paper/manuscript.tex"]
    for rel in gates.AGGREGATED_WORKFLOWS:
        assert not gates.workflow_is_expected(_real(rel), changed), rel


def test_a_markdown_only_change_outside_docs_expects_no_gate():
    assert not gates.workflow_is_expected(_real(BACKEND_CI), ["README.md"])
    assert not gates.workflow_is_expected(_real(CLIENT_CI), ["README.md"])
    assert not gates.workflow_is_expected(_real(FRONTEND_CI), ["README.md"])


def test_a_backend_change_expects_the_backend_gate_and_not_the_client_gate():
    """A backend change *outside* the API surface stays backend-only.

    ``app/services/`` is deliberately not under ``backend/app/api/**`` --
    see ``test_an_api_surface_change_expects_the_client_gate_too`` below
    for the change that must (and, before that test's fix, silently did
    not) also wake the client gate.
    """
    changed = ["backend/app/services/scientific_read/species.py"]
    assert gates.workflow_is_expected(_real(BACKEND_CI), changed)
    assert not gates.workflow_is_expected(_real(CLIENT_CI), changed)
    assert not gates.workflow_is_expected(_real(FRONTEND_CI), changed)


def test_an_api_surface_change_expects_the_client_gate_too():
    """A backend API change must not land without a ``_parity.py`` entry.

    ``clients/python/tests/test_openapi_parity.py`` requires every backend
    operation to be triaged in ``tckdb_client._parity``. A client workflow that
    triggers only on ``clients/python/**`` and ``schemas/python/tckdb-schemas/**``
    never runs for a backend-only PR that adds a route, so a route file under
    ``backend/app/api/**`` and a regenerated OpenAPI golden snapshot must both
    wake the client gate, alongside the backend gate; neither wakes the
    frontend gate.
    """
    for changed in (
        ["backend/app/api/routes/scientific/species_browse.py"],
        ["backend/tests/api/golden/openapi.json"],
    ):
        assert gates.workflow_is_expected(_real(BACKEND_CI), changed), changed
        assert gates.workflow_is_expected(_real(CLIENT_CI), changed), changed
        assert not gates.workflow_is_expected(_real(FRONTEND_CI), changed), changed


def test_a_client_source_change_expects_the_client_and_backend_gates():
    """Client *source* also wakes the backend gate.

    ``backend/tests/client_builder_contract/`` validates the client's
    builder payloads against the backend's upload schemas and runs in the
    backend job, the only one with both packages installed. A pull request
    that changes only a builder is the one that can break that contract, so
    it must reach the backend gate as well as the client gate.
    """
    for changed in (
        ["clients/python/src/tckdb_client/builders/species.py"],
        ["clients/python/pyproject.toml"],
    ):
        assert gates.workflow_is_expected(_real(CLIENT_CI), changed), changed
        assert gates.workflow_is_expected(_real(BACKEND_CI), changed), changed
        assert not gates.workflow_is_expected(_real(FRONTEND_CI), changed), changed


def test_a_client_change_outside_its_source_expects_only_the_client_gate():
    """The client's own tests, docs and adapters cannot affect the backend's
    builder contract tests, so they wake the client gate alone."""
    for changed in (
        ["clients/python/tests/test_client.py"],
        ["clients/python/README.md"],
        ["clients/python/docs/development.md"],
    ):
        assert gates.workflow_is_expected(_real(CLIENT_CI), changed), changed
        assert not gates.workflow_is_expected(_real(BACKEND_CI), changed), changed
        assert not gates.workflow_is_expected(_real(FRONTEND_CI), changed), changed


def test_a_frontend_change_expects_only_the_frontend_gate():
    changed = ["frontend/src/App.tsx"]
    assert gates.workflow_is_expected(_real(FRONTEND_CI), changed)
    assert not gates.workflow_is_expected(_real(BACKEND_CI), changed)
    assert not gates.workflow_is_expected(_real(CLIENT_CI), changed)


def test_the_frontend_workflow_can_trigger_its_own_gate():
    changed = [FRONTEND_CI]
    assert gates.workflow_is_expected(_real(FRONTEND_CI), changed)


def test_a_shared_schemas_change_expects_backend_and_client_gates():
    changed = ["schemas/python/tckdb-schemas/tckdb_schemas/enums.py"]
    assert gates.workflow_is_expected(_real(BACKEND_CI), changed)
    assert gates.workflow_is_expected(_real(CLIENT_CI), changed)
    assert not gates.workflow_is_expected(_real(FRONTEND_CI), changed)


def test_a_rename_counts_both_of_its_paths():
    """A file moved out of backend/ still changed backend/."""
    fetched = []

    def fetch(path: str):
        fetched.append(path)
        if "/files" in path:
            if "page=1" in path:
                return [{"filename": "docs/moved.py", "previous_filename": "backend/app/moved.py"}]
            return []
        return {"changed_files": 1}

    files, truncated = gates.fetch_changed_files(fetch, "o/r", 1)
    assert not truncated
    assert files == ["docs/moved.py", "backend/app/moved.py"]
    assert gates.workflow_is_expected(_real(BACKEND_CI), files)


def test_a_listing_that_hit_the_api_cap_expects_everything():
    """Past the API's own listing cap the filter cannot be evaluated."""
    assert gates.workflow_is_expected(_real(CLIENT_CI), ["paper/x.tex"], files_truncated=True)


def test_exactly_the_cap_is_truncated():
    api = FakeApi([f"docs/f{i}.md" for i in range(gates.CHANGED_FILES_API_CAP)], [])
    assert gates.fetch_changed_files(api, "o/r", 1)[1]


def test_rename_entries_count_once_each_toward_the_cap():
    entries = [{"filename": f"docs/n{i}.py", "previous_filename": f"docs/o{i}.py"} for i in range(1600)]
    files, truncated = gates.fetch_changed_files(FakeApi(entries, []), "o/r", 1)
    assert len(files) == 3200
    assert not truncated


def test_a_short_middle_page_is_truncated_and_expects_everything():
    changed = [f"docs/f{i}.md" for i in range(400)] + ["frontend/src/App.tsx"]
    cut = [{"filename": "docs/x.md"}] * 10
    api = FakeApi(changed, [[own_run()]], files_hook=lambda page: cut if page == 2 else None)
    assert gates.fetch_changed_files(api, "o/r", 1)[1]
    ok, states = drive(api, deadline_seconds=100.0)
    assert not ok
    assert states[FRONTEND_CI][0] == gates.PENDING


def test_a_non_list_page_is_truncated():
    api = FakeApi(["docs/a.md"], [], files_hook=lambda page: {"message": "oops"})
    assert gates.fetch_changed_files(api, "o/r", 1)[1]


def test_a_listing_shorter_than_the_reported_count_is_truncated():
    api = FakeApi([f"docs/f{i}.md" for i in range(150)], [], reported=151)
    assert gates.fetch_changed_files(api, "o/r", 1)[1]


def test_an_unreadable_changed_file_count_is_truncated():
    def fetch(path: str):
        return [] if "/files" in path else {}

    assert gates.fetch_changed_files(fetch, "o/r", 1)[1]


def test_the_full_listing_is_fetched_past_the_first_page():
    api = FakeApi([f"docs/f{i}.md" for i in range(375)], [])
    files, truncated = gates.fetch_changed_files(api, "o/r", 1)
    assert len(files) == 375
    assert not truncated


def test_the_listing_reports_truncation_only_at_the_api_cap():
    names = [f"docs/f{i}.md" for i in range(gates.CHANGED_FILES_API_CAP + 100)]
    files, truncated = gates.fetch_changed_files(FakeApi(names, []), "o/r", 1)
    assert truncated
    assert len(files) == gates.CHANGED_FILES_API_CAP
    exact = FakeApi(names[: gates.CHANGED_FILES_API_CAP - 1], [])
    assert not gates.fetch_changed_files(exact, "o/r", 1)[1]


def test_glob_star_does_not_cross_a_separator():
    assert gates.glob_to_regex("docs/*.md").match("docs/a.md")
    assert not gates.glob_to_regex("docs/*.md").match("docs/nested/a.md")
    assert gates.glob_to_regex("docs/**").match("docs/nested/a.md")
    assert not gates.glob_to_regex("backend/**").match("backendish/a.py")


def test_the_on_key_is_read_despite_yaml_1_1_booleans():
    """``on:`` parses as the boolean True. Missing that makes every filter absent.

    In this module the failure direction is a hang rather than a false
    pass -- but only because absence is also cross-checked. Pin it anyway.
    """
    parsed = yaml.safe_load("on:\n  pull_request:\n    paths:\n      - 'backend/**'\n")
    assert "on" not in parsed or parsed.get("on") is None
    assert gates.workflow_triggers(parsed)["pull_request"]["paths"] == ["backend/**"]


def test_a_workflow_without_a_pull_request_trigger_never_expects_to_run():
    parsed = yaml.safe_load("on:\n  schedule:\n    - cron: '0 0 * * *'\n")
    assert not gates.workflow_triggers_on(parsed, "backend/app/x.py")


def test_paths_ignore_is_honoured():
    parsed = yaml.safe_load("on:\n  pull_request:\n    paths-ignore:\n      - '**.md'\n")
    assert not gates.workflow_triggers_on(parsed, "backend/README.md")
    assert gates.workflow_triggers_on(parsed, "backend/app/x.py")


# ---------------------------------------------------------------------------
# The driver, end to end, against a scripted API
# ---------------------------------------------------------------------------


class FakeApi:
    """A GitHub whose run listing changes between polls."""

    def __init__(
        self,
        changed: list[str | dict],
        run_sequence: list[list[dict]],
        *,
        reported: int | None = None,
        files_hook=None,
    ):
        self.changed = changed
        self.run_sequence = run_sequence
        self.reported = len(changed) if reported is None else reported
        self.files_hook = files_hook
        self.run_calls = 0
        self.paths: list[str] = []

    def __call__(self, path: str):
        self.paths.append(path)
        if "/files" in path:
            page = int(path.rsplit("page=", 1)[1])
            if self.files_hook is not None:
                override = self.files_hook(page)
                if override is not None:
                    return override
            # The real API lists at most 3000 files.
            listed = self.changed[: gates.CHANGED_FILES_API_CAP]
            return [{"filename": e} if isinstance(e, str) else e for e in listed[(page - 1) * 100 : page * 100]]
        if path.endswith("/pulls/1"):
            return {"changed_files": self.reported}
        index = min(self.run_calls, len(self.run_sequence) - 1)
        self.run_calls += 1
        return {"workflow_runs": self.run_sequence[index]}


def drive(api: FakeApi, *, deadline_seconds: float = 600.0, event: str = "pull_request", pr_number: int = 1):
    clock = {"t": 0.0}

    def now():
        return clock["t"]

    def sleep(seconds: float):
        clock["t"] += seconds

    return gates.aggregate(
        fetch=api,
        repo="o/r",
        pr_number=pr_number,
        head_sha="deadbeef",
        own_run_id=OWN_RUN_ID,
        repo_root=REPO_ROOT,
        deadline_seconds=deadline_seconds,
        poll_seconds=20.0,
        now=now,
        sleep=sleep,
        log=lambda _message: None,
        **({} if event == "pull_request" else {"event": event}),
    )


def test_docs_only_pull_request_passes_without_waiting_for_anything():
    api = FakeApi(["paper/manuscript.tex"], [[own_run()]])
    ok, states = drive(api)
    assert ok
    assert {state for state, _ in states.values()} == {gates.NOT_APPLICABLE}


def test_a_large_pull_request_with_no_frontend_path_does_not_wait_for_frontend_ci():
    changed = [f"backend/app/gen/f{i}.py" for i in range(375)]
    runs = [own_run(), run(BACKEND_CI, run_id=2), run(CLIENT_CI, run_id=3)]
    ok, states = drive(FakeApi(changed, [runs]))
    assert ok
    assert states[FRONTEND_CI][0] == gates.NOT_APPLICABLE


def test_a_large_pull_request_with_a_matching_path_late_in_the_listing_expects_that_workflow():
    changed = [f"backend/app/gen/f{i}.py" for i in range(375)] + ["frontend/src/App.tsx"]
    api = FakeApi(changed, [[own_run(), run(BACKEND_CI, run_id=2), run(CLIENT_CI, run_id=3)]])
    ok, states = drive(api, deadline_seconds=100.0)
    assert not ok
    assert states[FRONTEND_CI][0] == gates.PENDING
    done = [own_run(), run(BACKEND_CI, run_id=2), run(CLIENT_CI, run_id=3), run(FRONTEND_CI, run_id=4)]
    ok, _ = drive(FakeApi(changed, [done]))
    assert ok


def test_a_listing_at_the_api_cap_expects_every_workflow():
    changed = [f"paper/f{i}.tex" for i in range(gates.CHANGED_FILES_API_CAP + 1)]
    ok, states = drive(FakeApi(changed, [[own_run()]]), deadline_seconds=100.0)
    assert not ok
    assert {state for state, _ in states.values()} == {gates.PENDING}


def test_docs_only_pull_request_does_not_pass_before_the_listing_settles():
    """The first poll sees an empty listing; passing there would be the bug."""
    api = FakeApi(["paper/manuscript.tex"], [[], [], [own_run()]])
    ok, _ = drive(api)
    assert ok
    assert api.run_calls == 3, "it must not have concluded on the empty listings"


def test_a_backend_pull_request_waits_and_then_fails_on_a_red_gate():
    api = FakeApi(
        ["backend/app/x.py"],
        [
            [own_run()],
            [own_run(), run(BACKEND_CI, status="in_progress", conclusion=None)],
            [own_run(), run(BACKEND_CI, conclusion="failure")],
        ],
    )
    ok, states = drive(api)
    assert not ok
    assert states[BACKEND_CI][0] == gates.FAILED
    assert states[CLIENT_CI][0] == gates.NOT_APPLICABLE


def test_a_backend_pull_request_passes_on_a_green_gate():
    api = FakeApi(["backend/app/x.py"], [[own_run()], [own_run(), run(BACKEND_CI, conclusion="success")]])
    ok, states = drive(api)
    assert ok
    assert states[BACKEND_CI][0] == gates.PASSED


def test_a_gate_that_never_appears_fails_on_the_deadline_rather_than_passing():
    """The hang is converted into a failure. It is never converted into a pass."""
    api = FakeApi(["backend/app/x.py"], [[own_run()]])
    ok, states = drive(api, deadline_seconds=60.0)
    assert not ok
    assert states[BACKEND_CI][0] == gates.PENDING


def test_a_listing_that_never_settles_fails_on_the_deadline():
    """If the head SHA were wrong we would never see ourselves. That must fail."""
    api = FakeApi(["paper/manuscript.tex"], [[]])
    ok, _ = drive(api, deadline_seconds=60.0)
    assert not ok


def test_aggregating_nothing_is_refused_rather_than_folded_to_success():
    """A fold over an empty list returns success. That must not be reachable."""
    api = FakeApi(["backend/app/x.py"], [[own_run()]])
    with pytest.raises(ValueError, match="not a check"):
        gates.aggregate(
            fetch=api,
            repo="o/r",
            pr_number=1,
            head_sha="deadbeef",
            own_run_id=OWN_RUN_ID,
            workflows=(),
            repo_root=REPO_ROOT,
            log=lambda _message: None,
        )


def test_a_red_gate_short_circuits_the_wait():
    """Failure is reported without waiting out a sibling that is still running."""
    api = FakeApi(
        ["schemas/python/tckdb-schemas/x.py"],
        [[own_run(), run(BACKEND_CI, conclusion="failure"), run(CLIENT_CI, status="in_progress", conclusion=None)]],
    )
    ok, _ = drive(api)
    assert not ok
    assert api.run_calls == 1


# ---------------------------------------------------------------------------
# Transient GitHub failures vs real ones
#
# The property under test is the *number of attempts*, in both directions.
# "A 504 exits non-zero" and "a 404 exits non-zero" are both true of the
# code before the retry existed, so neither is evidence of anything.
# ---------------------------------------------------------------------------


def http_error(code: int, **headers: str) -> urllib.error.HTTPError:
    """A GitHub error response, headers and all."""
    message = email.message.Message()
    for name, value in headers.items():
        message[name.replace("_", "-")] = value
    return urllib.error.HTTPError("https://api.github.com/repos/o/r/actions/runs", code, "error", message, None)


class FlakyFetch:
    """A fetch that fails ``failures`` times and then answers.

    Counts every call, which is the assertion the retry tests are for.
    """

    def __init__(self, error: BaseException, failures: int = 10**6, answer: object = "ok"):
        self.error = error
        self.failures = failures
        self.answer = answer
        self.calls = 0

    def __call__(self, path: str) -> object:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.answer


def wrap(fetch, *, attempts: int = 5):
    """``retrying_fetch`` with the clock replaced, plus the list of waits."""
    waits: list[float] = []
    wrapped = gates.retrying_fetch(
        fetch,
        sleep=waits.append,
        attempts=attempts,
        backoff_seconds=2.0,
        max_backoff_seconds=30.0,
        log=lambda _message: None,
    )
    return wrapped, waits


def test_the_two_status_sets_are_populated_and_disjoint():
    """A parametrize over an empty set is a green test that ran nothing.

    Two of the tests below iterate these sets, so emptying either one
    would turn them into skips rather than failures -- the house defect,
    reintroduced in the very tests written to close it. Pin the contents
    directly, where an edit has to argue with a literal.
    """
    assert gates.RETRYABLE_STATUSES == {429, 500, 502, 503, 504}
    assert gates.FAIL_FAST_STATUSES == {401, 404}
    assert not gates.RETRYABLE_STATUSES & gates.FAIL_FAST_STATUSES
    assert 403 not in gates.RETRYABLE_STATUSES | gates.FAIL_FAST_STATUSES, "403 is decided by headers, not by a set"


@pytest.mark.parametrize("code", sorted(gates.RETRYABLE_STATUSES))
def test_a_transient_status_is_retried_and_succeeds_when_github_recovers(code):
    """More than one attempt, and the recovery is actually taken.

    This is the 504 incident as a unit: the first call gets a 504
    from a GitHub that is having a bad minute, the second gets the run
    listing, and the pull request is not blocked.
    """
    fetch = FlakyFetch(http_error(code), failures=2, answer={"workflow_runs": []})
    wrapped, waits = wrap(fetch)

    assert wrapped("/anything") == {"workflow_runs": []}
    assert fetch.calls == 3, "a transient status must be retried, not reported as a gate result"
    assert waits == [2.0, 4.0], "and the retries must back off rather than hammer"


@pytest.mark.parametrize("code", sorted(gates.FAIL_FAST_STATUSES))
def test_a_status_that_cannot_clear_is_attempted_exactly_once(code):
    """401 and 404 are misconfigurations. Retrying hides them behind a timeout."""
    fetch = FlakyFetch(http_error(code))
    wrapped, waits = wrap(fetch)

    with pytest.raises(urllib.error.HTTPError):
        wrapped("/anything")
    assert fetch.calls == 1, f"{code} must not be retried; waiting cannot fix it"
    assert waits == []


def test_a_404_is_attempted_exactly_once_even_if_it_would_have_recovered():
    """The count is the point, so pin it against a server that recovers.

    If 404 were retryable this fetch would answer on the second call and
    the test would see two attempts and no exception.
    """
    fetch = FlakyFetch(http_error(404), failures=1, answer={"workflow_runs": []})
    wrapped, _ = wrap(fetch)

    with pytest.raises(urllib.error.HTTPError):
        wrapped("/anything")
    assert fetch.calls == 1


def test_retries_are_bounded_and_the_error_survives_them():
    fetch = FlakyFetch(http_error(503))
    wrapped, waits = wrap(fetch, attempts=4)

    with pytest.raises(urllib.error.HTTPError) as caught:
        wrapped("/anything")
    assert caught.value.code == 503
    assert fetch.calls == 4, "exactly the attempt budget, no more and no fewer"
    assert waits == [2.0, 4.0, 8.0], "one wait between attempts, none after the last"


def test_the_backoff_is_capped():
    fetch = FlakyFetch(http_error(500))
    wrapped, waits = wrap(fetch, attempts=8)

    with pytest.raises(urllib.error.HTTPError):
        wrapped("/anything")
    assert waits == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]


def test_a_fetch_that_is_never_attempted_is_refused():
    """Zero attempts is a wrapper that reports nothing, vacuously."""
    with pytest.raises(ValueError, match="never attempted"):
        gates.retrying_fetch(FlakyFetch(http_error(500)), attempts=0)


# --- the 403, in both directions -------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({"Retry-After": "1"}, id="secondary-rate-limit-retry-after"),
        pytest.param({"X-RateLimit-Remaining": "0"}, id="primary-rate-limit-exhausted"),
        pytest.param({"x-ratelimit-remaining": "0"}, id="lowercase-as-github-actually-sends-it"),
    ],
)
def test_a_403_that_the_headers_call_a_rate_limit_is_retried(headers):
    """GitHub overloads 403. The headers are what tell the two apart."""
    error = http_error(403, **headers)
    assert gates.forbidden_is_rate_limiting(error)
    assert gates.is_retryable(error)

    fetch = FlakyFetch(error, failures=1, answer={"workflow_runs": []})
    wrapped, _ = wrap(fetch)
    assert wrapped("/anything") == {"workflow_runs": []}
    assert fetch.calls == 2, "a rate-limited 403 clears by waiting and must be waited on"


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({}, id="no-headers-at-all"),
        pytest.param({"X-RateLimit-Remaining": "4998"}, id="budget-remaining-so-not-a-rate-limit"),
    ],
)
def test_a_403_the_headers_do_not_excuse_is_attempted_exactly_once(headers):
    """A permissions 403 is a missing token scope. Backing off just delays the news."""
    error = http_error(403, **headers)
    assert not gates.forbidden_is_rate_limiting(error)

    fetch = FlakyFetch(error, failures=1, answer={"workflow_runs": []})
    wrapped, waits = wrap(fetch)
    with pytest.raises(urllib.error.HTTPError):
        wrapped("/anything")
    assert fetch.calls == 1, "a permissions 403 must fail fast, not burn the backoff"
    assert waits == []


def test_retry_after_overrides_the_backoff_schedule():
    fetch = FlakyFetch(http_error(429, Retry_After="7"), failures=1, answer="ok")
    wrapped, waits = wrap(fetch)
    assert wrapped("/anything") == "ok"
    assert waits == [7.0], "the server's own requested wait wins over our schedule"


def test_a_hostile_retry_after_is_clamped_and_a_malformed_one_ignored():
    assert gates.retry_after_seconds(http_error(429, Retry_After="99999")) == gates.MAX_RETRY_AFTER_SECONDS
    assert gates.retry_after_seconds(http_error(429, Retry_After="Wed, 21 Oct 2026 07:28:00 GMT")) is None
    assert gates.retry_after_seconds(http_error(429)) is None


def test_a_connection_that_never_produced_a_response_is_retried():
    """No HTTP status at all: a reset, a DNS blip, a read timeout."""
    fetch = FlakyFetch(urllib.error.URLError("connection reset by peer"), failures=1, answer="ok")
    wrapped, _ = wrap(fetch)
    assert wrapped("/anything") == "ok"
    assert fetch.calls == 2

    fetch = FlakyFetch(TimeoutError("timed out"), failures=1, answer="ok")
    wrapped, _ = wrap(fetch)
    assert wrapped("/anything") == "ok"
    assert fetch.calls == 2


# --- the same thing, through the real driver -------------------------------


class FlakyApi(FakeApi):
    """A FakeApi that throws ``error`` on the first ``failures`` run listings."""

    def __init__(self, changed, run_sequence, error: BaseException, failures: int):
        super().__init__(changed, run_sequence)
        self.error = error
        self.failures = failures
        self.raised = 0

    def __call__(self, path: str):
        if "/files" not in path and self.raised < self.failures:
            self.raised += 1
            raise self.error
        return super().__call__(path)


def test_the_driver_survives_a_transient_error_on_the_run_listing():
    """The incident, end to end: a 504 mid-poll must not turn a green tree red."""
    api = FlakyApi(
        ["backend/app/x.py"],
        [[own_run(), run(BACKEND_CI, conclusion="success")]],
        http_error(504),
        failures=2,
    )
    ok, states = drive(api)
    assert ok, "a 504 on the run listing is not a red gate"
    assert api.raised == 2, "the transient failures must actually have been hit"
    assert states[BACKEND_CI][0] == gates.PASSED


def test_the_driver_does_not_retry_a_misconfiguration():
    api = FlakyApi(["backend/app/x.py"], [[own_run()]], http_error(404), failures=1)
    with pytest.raises(urllib.error.HTTPError):
        drive(api)
    assert api.raised == 1, "the 404 must reach the caller on the first attempt"


def test_the_driver_gives_up_after_its_attempt_budget():
    api = FlakyApi(["backend/app/x.py"], [[own_run()]], http_error(502), failures=10**6)
    with pytest.raises(urllib.error.HTTPError):
        drive(api)
    assert api.raised == gates.API_ATTEMPTS


# --- what it says when it could not look -----------------------------------


def test_the_exhausted_message_says_it_is_not_a_test_failure():
    """``GitHub API error 504`` on a check named "Required gates" reads as "your code is bad"."""
    report = gates.indeterminate_report(http_error(504))
    assert "NOT a test failure" in report
    assert "COULD NOT BE DETERMINED" in report
    assert "504" in report
    assert report.splitlines()[0].startswith("GATE STATE COULD NOT BE DETERMINED")
    assert "no gate reported red" in report


def test_the_fail_fast_message_names_the_misconfiguration_instead():
    report = gates.indeterminate_report(http_error(404))
    flowed = " ".join(report.split())  # the message is hard-wrapped; the wording is not
    assert "NOT a test failure" in flowed
    assert "not retried" in flowed.lower()
    assert "githubstatus" not in flowed.lower(), "a 404 is not an outage; do not send the reader there"


def test_main_reports_an_exhausted_retry_as_indeterminate(monkeypatch, capsys):
    """Non-zero, because a check that could not look must not report green."""

    def explode(**_kwargs):
        raise http_error(504)

    # Do not append this deliberate failure to the real job summary: these
    # tests run inside the Repo Gate job, where GITHUB_STEP_SUMMARY is set.
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(gates, "aggregate", explode)
    code = gates.main(
        ["--event-name", "pull_request", "--repo", "o/r", "--pr-number", "3", "--head-sha", "abc", "--run-id", "9"]
    )
    assert code == 2
    stderr = capsys.readouterr().err
    assert "NOT a test failure" in stderr
    assert "504" in stderr


def test_main_reports_a_misconfiguration_without_retrying_it(monkeypatch, capsys):
    """The whole path, not a stubbed aggregate: no sleep happens, so it is fast."""
    calls: list[str] = []

    def fetch(path: str):
        calls.append(path)
        raise http_error(401)

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(gates, "_api_fetch", lambda _base, _token: fetch)
    code = gates.main(
        ["--event-name", "pull_request", "--repo", "o/r", "--pr-number", "3", "--head-sha", "abc", "--run-id", "9"]
    )
    assert code == 2
    assert len(calls) == 1, "a 401 must not be retried through the real entry point either"
    assert "NOT a test failure" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def test_a_non_pull_request_event_reports_nothing_and_does_not_pretend_to():
    assert gates.main(["--event-name", "push", "--repo", "o/r"]) == 0


def test_incomplete_input_is_refused_rather_than_passed():
    """Missing arguments must not become "no gates found, all good"."""
    assert gates.main(["--event-name", "pull_request", "--repo", "o/r", "--pr-number", "0"]) == 2
    assert (
        gates.main(
            ["--event-name", "pull_request", "--repo", "", "--pr-number", "3", "--head-sha", "x", "--run-id", "1"]
        )
        == 2
    )


# ---------------------------------------------------------------------------
# The merge queue
#
# A queue commit has no pull request and no path filter: every required
# workflow runs in full on it, so absence is never excused.
# ---------------------------------------------------------------------------

ALL_WORKFLOWS = (BACKEND_CI, FRONTEND_CI, CLIENT_CI)


def all_queue_runs(**overrides):
    runs = [own_run("merge_group")]
    for index, workflow in enumerate(ALL_WORKFLOWS, start=2):
        runs.append(queue_run(workflow, run_id=index, **overrides.get(workflow, {})))
    return runs


def test_a_queue_run_that_succeeded_passes():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run("merge_group"), queue_run(BACKEND_CI)],
        path_expected=True,
        listing_settled=True,
        event="merge_group",
    )
    assert state == gates.PASSED


def test_a_queue_run_that_failed_fails():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run("merge_group"), queue_run(BACKEND_CI, conclusion="failure")],
        path_expected=True,
        listing_settled=True,
        event="merge_group",
    )
    assert state == gates.FAILED


def test_an_absent_queue_run_is_pending_and_never_not_applicable():
    state, reason = gates.classify_workflow(
        CLIENT_CI,
        runs=[own_run("merge_group")],
        path_expected=True,
        listing_settled=True,
        event="merge_group",
    )
    assert state == gates.PENDING
    assert "merge" in reason and "paths" not in reason


def test_a_pull_request_run_does_not_stand_in_for_the_queue_run():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run("merge_group"), run(BACKEND_CI, conclusion="success")],
        path_expected=True,
        listing_settled=True,
        event="merge_group",
    )
    assert state == gates.PENDING


def test_a_queue_run_does_not_stand_in_for_the_pull_request_run():
    state, _ = gates.classify_workflow(
        BACKEND_CI,
        runs=[own_run(), queue_run(BACKEND_CI, conclusion="success")],
        path_expected=True,
        listing_settled=True,
    )
    assert state == gates.PENDING


def test_the_queue_driver_passes_when_every_gate_is_green():
    ok, states = drive(FakeApi([], [all_queue_runs()]), event="merge_group", pr_number=0)
    assert ok
    assert {state for state, _ in states.values()} == {gates.PASSED}


def test_the_queue_driver_makes_no_pull_request_call():
    api = FakeApi([], [all_queue_runs()])
    drive(api, event="merge_group", pr_number=0)
    assert api.paths, "it must have read the run listing"
    assert not any("/pulls/" in path for path in api.paths)


def test_the_queue_driver_fails_when_one_gate_never_appears():
    runs = [run for run in all_queue_runs() if run["path"] != CLIENT_CI]
    ok, states = drive(FakeApi([], [runs]), deadline_seconds=60.0, event="merge_group", pr_number=0)
    assert not ok
    assert states[CLIENT_CI][0] == gates.PENDING
    assert states[BACKEND_CI][0] == gates.PASSED


def test_the_queue_driver_fails_on_a_red_gate():
    runs = all_queue_runs(**{FRONTEND_CI: {"conclusion": "failure"}})
    ok, states = drive(FakeApi([], [runs]), event="merge_group", pr_number=0)
    assert not ok
    assert states[FRONTEND_CI][0] == gates.FAILED


def test_the_queue_driver_fails_when_the_listing_never_settles():
    ok, _ = drive(FakeApi([], [[]]), deadline_seconds=60.0, event="merge_group", pr_number=0)
    assert not ok


def test_a_queue_entry_that_changes_only_documentation_still_waits_for_every_gate():
    """No path filter applies in the queue, so a docs-only change is not excused."""
    api = FakeApi(["docs/x.md"], [[own_run("merge_group")]])
    ok, states = drive(api, deadline_seconds=60.0, event="merge_group", pr_number=0)
    assert not ok
    assert {state for state, _ in states.values()} == {gates.PENDING}


def test_main_aggregates_a_queue_commit(monkeypatch):
    seen: dict = {}

    def fake_aggregate(**kwargs):
        seen.update(kwargs)
        return True, {BACKEND_CI: (gates.PASSED, "")}

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(gates, "aggregate", fake_aggregate)
    argv = ["--event-name", "merge_group", "--repo", "o/r", "--head-sha", "abc", "--run-id", "9"]
    assert gates.main(argv) == 0
    assert seen["event"] == "merge_group"
    assert seen["head_sha"] == "abc"


def test_main_fails_a_queue_commit_whose_gates_did_not_pass(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(gates, "aggregate", lambda **_k: (False, {BACKEND_CI: (gates.FAILED, "")}))
    argv = ["--event-name", "merge_group", "--repo", "o/r", "--head-sha", "abc", "--run-id", "9"]
    assert gates.main(argv) == 1


@pytest.mark.parametrize("missing", ["--repo", "--head-sha", "--run-id"])
def test_main_refuses_a_queue_commit_with_incomplete_input(missing, monkeypatch):
    # --repo and --run-id default to GITHUB_REPOSITORY and GITHUB_RUN_ID, which every Actions runner sets;
    # clear them so the input is really missing.
    for name in ("GITHUB_REPOSITORY", "GITHUB_RUN_ID"):
        monkeypatch.delenv(name, raising=False)

    def must_not_aggregate(**_kwargs):
        raise AssertionError("incomplete input must be refused before any aggregation")

    monkeypatch.setattr(gates, "aggregate", must_not_aggregate)
    values = {"--repo": "o/r", "--head-sha": "abc", "--run-id": "9"}
    del values[missing]
    argv = ["--event-name", "merge_group"] + [part for item in values.items() for part in item]
    assert gates.main(argv) == 2


@pytest.mark.parametrize("event", ["schedule", "pull_request_target", "release", ""])
def test_an_event_nobody_routed_fails_closed(event, monkeypatch):
    def must_not_aggregate(**_kwargs):
        raise AssertionError("an unrouted event must not reach the aggregation")

    monkeypatch.setattr(gates, "aggregate", must_not_aggregate)
    assert gates.main(["--event-name", event, "--repo", "o/r", "--head-sha", "abc", "--run-id", "9"]) == 2


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
def test_events_with_nothing_to_aggregate_still_report_success(event):
    assert gates.main(["--event-name", event, "--repo", "o/r"]) == 0


def test_every_repo_gate_trigger_is_routed():
    """A trigger added to repo-gate.yml without a route in main() would exit 2."""
    triggers = set(gates.workflow_triggers(_real(".github/workflows/repo-gate.yml")))
    routed = {"pull_request", "merge_group"} | set(gates.NOTHING_TO_AGGREGATE_EVENTS)
    assert triggers <= routed, sorted(triggers - routed)
    assert "merge_group" in triggers

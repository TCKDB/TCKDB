"""The changelog-fragment tool: what a fragment is, how it is checked, ordered and folded.

WHY THESE TESTS BUILD REAL GIT REPOSITORIES
    Fragment order comes from git history and the base rule reads a diff
    across a merge base, so a mocked ``git`` would be a mock of the exact
    thing in doubt. Every test builds a throwaway repository under
    ``tmp_path`` with fixed commit dates. Nothing here reads the fragments
    or the git state of the repository this file ships in; the wiring tests
    at the bottom read the workflow, the precheck script and the root
    CHANGELOG.md on purpose, and nothing else.

ISOLATION
    ``GIT_*`` variables from a hook or from CI would point git at the real
    repository, and ``GITHUB_*`` variables must not influence the tool. The
    autouse fixture clears both and gives git an empty global config.

VACUITY
    Negative cases assert the exit code, the file named and the reason.
    Positive cases assert what was examined (ordered headings, rewritten
    files), never only the absence of a failure.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "repo-gate.yml"
PRECHECK = BACKEND_ROOT / "scripts" / "precheck.sh"
ROOT_CHANGELOG = REPO_ROOT / "CHANGELOG.md"


def _load_module(name: str, path: Path):
    """Import by path, as the repo gate runs this file with ``--noconftest``."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_module("changelog_fragments", BACKEND_ROOT / "scripts" / "changelog_fragments.py")

MARKER = tool.MARKER

CHANGELOG = f"""# Changelog

Intro paragraph.

{MARKER}

## Backend: older thing (Unreleased)

- an old bullet
"""

#: Git reads a small raw timestamp as a date in another format; offsets are added to this.
EPOCH = 1_700_000_000

GOOD = "## Backend: a thing\n\n- one bullet\n"


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("GIT_", "GITHUB_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


class Repo:
    """A throwaway repository whose commits carry chosen timestamps."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "T")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str, date: int | None = None) -> str:
        env = dict(os.environ)
        if date is not None:
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"{EPOCH + date} +0000"
        done = subprocess.run(
            ["git", "-C", str(self.path), *args], capture_output=True, text=True, env=env, check=True
        )
        return done.stdout

    def write(self, rel: str, text: str | bytes) -> Path:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            target.write_bytes(text)
        else:
            target.write_text(text, encoding="utf-8")
        return target

    def commit(self, message: str, date: int) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message, date=date)

    def read(self, rel: str) -> str:
        return (self.path / rel).read_text(encoding="utf-8")


def run(repo: Repo | Path, capsys, *args: str) -> tuple[int, str]:
    root = repo.path if isinstance(repo, Repo) else repo
    code = tool.main(["--root", str(root), *args])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.fixture
def repo(tmp_path) -> Repo:
    r = Repo(tmp_path / "repo")
    r.write("CHANGELOG.md", CHANGELOG)
    r.write("changelog.d/README.md", "How to write a fragment. Free prose, not a fragment.\n")
    r.commit("base", 1_000)
    return r


def headings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("## ")]


# ---------------------------------------------------------------------------
# check: what a fragment is
# ---------------------------------------------------------------------------


def test_a_well_formed_fragment_passes(repo, capsys):
    repo.write("changelog.d/a-thing.md", GOOD)
    repo.write("changelog.d/pdep-ingester.md", "## PDep ingester: free text area\n\n- bullet\n")
    code, out = run(repo, capsys, "check")
    assert code == 0, out
    assert out.strip() == ""


MALFORMED = [
    ("Upper_Case.md", GOOD, "name"),
    ("under_score.md", GOOD, "name"),
    ("bad-heading.md", "# x\n\n- b\n", "first line"),
    ("no-area.md", "## no area\n\n- b\n", "first line"),
    ("unreleased.md", "## Backend: x (Unreleased)\n\n- b\n", "(Unreleased)"),
    ("dated.md", "## Backend: x (2026-01-02)\n\n- b\n", "date"),
    ("second-heading.md", "## Backend: x\n\n- b\n\n## Backend: y\n\n- c\n", "second"),
    ("no-body.md", "## Backend: x\n\n\n", "body"),
    ("no-newline.md", "## Backend: x\n\n- b", "newline"),
    ("latin-one.md", "## Backend: caf\xe9\n\n- b\n".encode("latin-1"), "UTF-8"),
    ("bom.md", b"\xef\xbb\xbf## Backend: x\n\n- b\n", "BOM"),
    ("notes.txt", "stray\n", "not a fragment"),
]


@pytest.mark.parametrize(("name", "content", "reason"), MALFORMED, ids=[m[0] for m in MALFORMED])
def test_each_malformed_fragment_is_reported_on_one_line(repo, capsys, name, content, reason):
    repo.write(f"changelog.d/{name}", content)
    code, out = run(repo, capsys, "check")
    assert code == 1, out
    lines = [line for line in out.splitlines() if line.strip()]
    assert lines, "a failing check must say why"
    assert all(line.startswith("changelog.d/") for line in lines), out
    assert any(f"changelog.d/{name}" in line and reason in line for line in lines), out


def test_a_second_hash_heading_is_reported_but_a_shell_comment_in_a_fence_is_not(repo, capsys):
    repo.write("changelog.d/fenced.md", "## Backend: x\n\n```bash\n# a comment\nrun\n```\n")
    assert run(repo, capsys, "check")[0] == 0
    repo.write("changelog.d/title.md", "## Backend: x\n\n# Another title\n\n- b\n")
    code, out = run(repo, capsys, "check")
    assert code == 1
    assert "changelog.d/title.md" in out


def test_readme_is_not_a_fragment(repo, capsys):
    repo.write("changelog.d/real.md", GOOD)
    code, out = run(repo, capsys, "check")
    assert code == 0, out
    code, out = run(repo, capsys, "preview")
    assert code == 0
    assert "Free prose" not in out
    assert "a thing" in out
    code, _ = run(repo, capsys, "fold", "--label", "1.0")
    assert code == 0
    assert (repo.path / "changelog.d" / "README.md").exists()
    assert not (repo.path / "changelog.d" / "real.md").exists()


# ---------------------------------------------------------------------------
# check --base: a section written into CHANGELOG.md instead of a fragment
# ---------------------------------------------------------------------------


def test_a_new_section_written_into_changelog_fails_the_base_rule(repo, capsys):
    repo.git("checkout", "-q", "-b", "feature")
    repo.write("CHANGELOG.md", repo.read("CHANGELOG.md") + "\n## Backend: y (Unreleased)\n\n- new\n")
    repo.commit("section in the file", 2_000)
    code, out = run(repo, capsys, "check", "--base", "main")
    assert code == 1, out
    assert "CHANGELOG.md" in out
    assert "changelog.d" in out
    assert "## Backend: y (Unreleased)" in out


def test_editing_changelog_text_and_headings_passes(repo, capsys):
    repo.git("checkout", "-q", "-b", "feature")
    edited = repo.read("CHANGELOG.md").replace("an old bullet", "an older bullet")
    edited = edited.replace("Backend: older thing", "Backend: oldest thing")
    repo.write("CHANGELOG.md", edited)
    repo.commit("typo fixes", 2_000)
    code, out = run(repo, capsys, "check", "--base", "main")
    assert code == 0, out


def test_removing_a_section_passes(repo, capsys):
    repo.git("checkout", "-q", "-b", "feature")
    repo.write("CHANGELOG.md", CHANGELOG.split("## Backend: older")[0])
    repo.commit("drop a section", 2_000)
    assert run(repo, capsys, "check", "--base", "main")[0] == 0


def test_a_fold_commit_passes_the_base_rule(repo, capsys):
    repo.write("changelog.d/first.md", "## Backend: first\n\n- one\n")
    repo.write("changelog.d/second.md", "## Web UI: second\n\n- two\n")
    repo.commit("fragments", 2_000)
    repo.git("checkout", "-q", "-b", "release")
    assert run(repo, capsys, "fold", "--label", "0.6.0")[0] == 0
    repo.commit("fold", 3_000)
    code, out = run(repo, capsys, "check", "--base", "main")
    assert code == 0, out


def test_a_fold_commit_that_adds_one_more_heading_than_it_deleted_fails(repo, capsys):
    repo.write("changelog.d/first.md", "## Backend: first\n\n- one\n")
    repo.commit("fragment", 2_000)
    repo.git("checkout", "-q", "-b", "release")
    assert run(repo, capsys, "fold", "--label", "0.6.0")[0] == 0
    repo.write("CHANGELOG.md", repo.read("CHANGELOG.md") + "\n## Backend: smuggled (0.6.0)\n\n- x\n")
    repo.commit("fold plus an extra section", 3_000)
    code, out = run(repo, capsys, "check", "--base", "main")
    assert code == 1, out
    assert "## Backend: smuggled (0.6.0)" in out
    # The relabelled (Unreleased) headings and the folded fragment's heading are not listed as added sections.
    assert [line for line in out.splitlines() if "added line" in line] == [
        "CHANGELOG.md: added line: ## Backend: smuggled (0.6.0)"
    ], out


def test_an_unknown_base_fails_closed(repo, capsys):
    code, out = run(repo, capsys, "check", "--base", "nosuchref")
    assert code == 2, out
    assert "nosuchref" in out


# ---------------------------------------------------------------------------
# preview: order
# ---------------------------------------------------------------------------


def _preview_headings(repo, capsys) -> list[str]:
    code, out = run(repo, capsys, "preview")
    assert code == 0, out
    return headings(out)


def test_preview_orders_by_first_add_commit_newest_first(repo, capsys):
    for slug, label, when in (("b-frag", "B", 2_000), ("a-frag", "A", 3_000), ("c-frag", "C", 4_000)):
        repo.write(f"changelog.d/{slug}.md", f"## Backend: {label}\n\n- {label}\n")
        repo.commit(slug, when)
    repo.write("changelog.d/z-uncommitted.md", "## Backend: U\n\n- U\n")
    assert _preview_headings(repo, capsys) == [
        "## Backend: U (Unreleased)",
        "## Backend: C (Unreleased)",
        "## Backend: A (Unreleased)",
        "## Backend: B (Unreleased)",
    ]


def test_preview_breaks_ties_by_file_name(repo, capsys):
    repo.write("changelog.d/b-frag.md", "## Backend: B\n\n- B\n")
    repo.write("changelog.d/a-frag.md", "## Backend: A\n\n- A\n")
    repo.commit("both at once", 2_000)
    repo.write("changelog.d/y-new.md", "## Backend: Y\n\n- Y\n")
    repo.write("changelog.d/x-new.md", "## Backend: X\n\n- X\n")
    assert _preview_headings(repo, capsys) == [
        "## Backend: X (Unreleased)",
        "## Backend: Y (Unreleased)",
        "## Backend: A (Unreleased)",
        "## Backend: B (Unreleased)",
    ]


def test_a_later_edit_does_not_move_a_fragment(repo, capsys):
    repo.write("changelog.d/old-frag.md", "## Backend: Old\n\n- v1\n")
    repo.commit("add old", 2_000)
    repo.write("changelog.d/new-frag.md", "## Backend: New\n\n- v1\n")
    repo.commit("add new", 3_000)
    repo.write("changelog.d/old-frag.md", "## Backend: Old\n\n- v2\n")
    repo.commit("edit old", 4_000)
    assert _preview_headings(repo, capsys) == ["## Backend: New (Unreleased)", "## Backend: Old (Unreleased)"]


def test_a_renamed_fragment_takes_the_time_of_the_commit_that_renamed_it(repo, capsys):
    repo.write("changelog.d/first-name.md", "## Backend: Renamed\n\n- x\n")
    repo.commit("add", 2_000)
    repo.write("changelog.d/other.md", "## Backend: Other\n\n- x\n")
    repo.commit("add other", 3_000)
    repo.git("mv", "changelog.d/first-name.md", "changelog.d/second-name.md")
    repo.commit("rename", 4_000)
    repo.write("changelog.d/later.md", "## Backend: Later\n\n- x\n")
    repo.commit("add later", 5_000)
    assert _preview_headings(repo, capsys) == [
        "## Backend: Later (Unreleased)",
        "## Backend: Renamed (Unreleased)",
        "## Backend: Other (Unreleased)",
    ]


def test_preview_renders_the_body_after_the_suffixed_heading(repo, capsys):
    repo.write("changelog.d/one.md", "## Docs: One\n\n- first\n- second\n")
    code, out = run(repo, capsys, "preview")
    assert code == 0
    assert out.startswith("## Docs: One (Unreleased)\n\n- first\n- second\n")


def test_preview_refuses_a_malformed_fragment(repo, capsys):
    repo.write("changelog.d/bad.md", "no heading\n")
    code, out = run(repo, capsys, "preview")
    assert code == 1
    assert "changelog.d/bad.md" in out


# ---------------------------------------------------------------------------
# fold
# ---------------------------------------------------------------------------


def _two_fragments(repo: Repo) -> None:
    repo.write("changelog.d/older-one.md", "## Backend: older fragment\n\n- older\n")
    repo.commit("older", 2_000)
    repo.write("changelog.d/newer-one.md", "## Web UI: newer fragment\n\n- newer\n")
    repo.commit("newer", 3_000)


def test_fold_inserts_below_the_marker_relabels_and_deletes(repo, capsys):
    legacy = "\n## Unreleased\n\n### Sub\n\n- legacy\n"
    repo.write("CHANGELOG.md", repo.read("CHANGELOG.md") + legacy)
    repo.commit("legacy", 1_500)
    before = repo.read("CHANGELOG.md")
    _two_fragments(repo)
    code, out = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 0, out
    text = repo.read("CHANGELOG.md")
    assert text.split(MARKER)[0] == before.split(MARKER)[0]
    assert headings(text.split(MARKER)[1]) == [
        "## Web UI: newer fragment (0.6.0)",
        "## Backend: older fragment (0.6.0)",
        "## Backend: older thing (0.6.0)",
        "## Unreleased",
    ]
    assert "(Unreleased)" not in text
    assert "- newer\n\n## Backend: older fragment (0.6.0)\n\n- older\n\n## Backend: older thing (0.6.0)" in text
    assert text.endswith("- legacy\n")
    assert sorted(p.name for p in (repo.path / "changelog.d").iterdir()) == ["README.md"]


def test_fold_twice_is_a_no_op(repo, capsys):
    _two_fragments(repo)
    assert run(repo, capsys, "fold", "--label", "0.6.0")[0] == 0
    once = repo.read("CHANGELOG.md")
    assert run(repo, capsys, "fold", "--label", "0.7.0")[0] == 0
    assert repo.read("CHANGELOG.md") == once


def test_a_second_release_lands_at_the_marker_not_in_the_middle(repo, capsys):
    _two_fragments(repo)
    assert run(repo, capsys, "fold", "--label", "0.6.0")[0] == 0
    repo.commit("release one", 4_000)
    repo.write("changelog.d/third.md", "## Docs: third\n\n- third\n")
    repo.commit("third", 5_000)
    assert run(repo, capsys, "fold", "--label", "0.7.0")[0] == 0
    assert headings(repo.read("CHANGELOG.md").split(MARKER)[1]) == [
        "## Docs: third (0.7.0)",
        "## Web UI: newer fragment (0.6.0)",
        "## Backend: older fragment (0.6.0)",
        "## Backend: older thing (0.6.0)",
    ]


def test_fold_on_an_empty_directory_without_unreleased_is_byte_identical(repo, capsys):
    repo.write("CHANGELOG.md", f"# Changelog\n\n{MARKER}\n\n## Backend: released (0.5.0)\n\n- x\n")
    repo.commit("released only", 1_500)
    before = (repo.path / "CHANGELOG.md").read_bytes()
    code, out = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 0, out
    assert (repo.path / "CHANGELOG.md").read_bytes() == before


def test_fold_on_an_empty_directory_still_relabels_unreleased_headings(repo, capsys):
    code, _ = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 0
    assert "## Backend: older thing (0.6.0)" in repo.read("CHANGELOG.md")


def test_fold_puts_an_uncommitted_fragment_first(repo, capsys):
    _two_fragments(repo)
    repo.write("changelog.d/zz-fresh.md", "## CI: fresh\n\n- fresh\n")
    assert run(repo, capsys, "fold", "--label", "0.6.0")[0] == 0
    assert headings(repo.read("CHANGELOG.md").split(MARKER)[1])[0] == "## CI: fresh (0.6.0)"


def test_fold_refuses_without_the_marker_and_changes_nothing(repo, capsys):
    repo.write("CHANGELOG.md", CHANGELOG.replace(MARKER, ""))
    repo.commit("no marker", 1_500)
    _two_fragments(repo)
    before = repo.read("CHANGELOG.md")
    code, out = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 1
    assert "marker" in out
    assert repo.read("CHANGELOG.md") == before
    assert (repo.path / "changelog.d" / "newer-one.md").exists()


def test_fold_refuses_a_duplicated_marker(repo, capsys):
    repo.write("CHANGELOG.md", repo.read("CHANGELOG.md") + f"\n{MARKER}\n")
    code, out = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 1
    assert "marker" in out


@pytest.mark.parametrize("label", ["Unreleased", "unreleased", "", "0.6 (rc)", "a\nb", "(1)"])
def test_fold_refuses_a_bad_label(repo, capsys, label):
    _two_fragments(repo)
    before = repo.read("CHANGELOG.md")
    code, out = run(repo, capsys, "fold", "--label", label)
    assert code == 1, out
    assert "label" in out
    assert repo.read("CHANGELOG.md") == before
    assert (repo.path / "changelog.d" / "older-one.md").exists()


def test_fold_refuses_a_malformed_fragment_and_changes_nothing(repo, capsys):
    _two_fragments(repo)
    repo.write("changelog.d/bad.md", "no heading\n")
    before = repo.read("CHANGELOG.md")
    code, out = run(repo, capsys, "fold", "--label", "0.6.0")
    assert code == 1
    assert "changelog.d/bad.md" in out
    assert repo.read("CHANGELOG.md") == before
    assert (repo.path / "changelog.d" / "older-one.md").exists()


def test_fold_refuses_in_a_shallow_clone(repo, tmp_path, capsys):
    _two_fragments(repo)
    clone = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo.path}", str(clone)], check=True)
    before = (clone / "CHANGELOG.md").read_text(encoding="utf-8")
    code, out = run(clone, capsys, "fold", "--label", "0.6.0")
    assert code == 1
    assert "shallow" in out
    assert (clone / "CHANGELOG.md").read_text(encoding="utf-8") == before
    assert (clone / "changelog.d" / "newer-one.md").exists()


# ---------------------------------------------------------------------------
# wiring: where the check runs
# ---------------------------------------------------------------------------


def _gate_steps() -> list[dict]:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["gate-coverage"]["steps"]


def test_the_check_runs_in_the_unfiltered_workflow():
    steps = [s for s in _gate_steps() if "changelog_fragments.py check --base" in " ".join(s.get("run", "").split())]
    assert len(steps) == 1
    step = steps[0]
    assert "if" not in step
    command = " ".join(step["run"].split())
    for expected in ("github.event.pull_request.base.sha", "github.event.merge_group.base_sha", "github.event.before"):
        assert expected in command


def test_the_tests_of_the_check_run_where_the_check_runs():
    commands = [" ".join(s.get("run", "").split()) for s in _gate_steps()]
    assert any(
        "--noconftest" in c and "backend/tests/scripts/test_changelog_fragments.py" in c for c in commands
    )


def test_precheck_runs_the_check_with_its_base():
    text = PRECHECK.read_text(encoding="utf-8")
    assert 'changelog_fragments.py check --base "$BASE"' in text


def test_the_real_changelog_carries_the_marker_once_before_the_first_unreleased_section():
    text = ROOT_CHANGELOG.read_text(encoding="utf-8")
    assert text.count(MARKER) == 1
    first_unreleased = min(
        (i for i, line in enumerate(text.splitlines(keepends=True)) if line.startswith("## ") and "(Unreleased)" in line),
        default=None,
    )
    assert first_unreleased is not None
    offset = sum(len(line) for line in text.splitlines(keepends=True)[:first_unreleased])
    assert text.index(MARKER) < offset

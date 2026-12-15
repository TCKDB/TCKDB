#!/usr/bin/env python3
"""Changelog fragments: one file per change, folded into CHANGELOG.md at release.

A change is recorded as one Markdown file in ``changelog.d/`` instead of a
section written at the top of the root CHANGELOG.md, so two open pull requests
never edit the same lines. A fragment is exactly one section:

    ## <Area>: <title>

    - what changed, as bullets

The heading carries no ``(Unreleased)`` and no date; ``fold`` adds the release
label. ``changelog.d/README.md`` is not a fragment.

Subcommands (all take ``--root DIR``, default the repository this file is in):

``check [--base REF]``
    Every fragment is well formed. With ``--base``, the root CHANGELOG.md may
    not gain ``## `` headings beyond the number of fragment files the same
    change deletes. Editing, fixing or removing existing text is allowed, and
    so is a release change that folds fragments in (it deletes as many files
    as it adds headings).
``preview``
    Print the fragments as ``fold`` would write them, newest first, each
    heading suffixed `` (Unreleased)``.
``fold --label LABEL``
    Insert the fragments directly below the marker comment in CHANGELOG.md,
    newest first, each heading suffixed `` (LABEL)``; rewrite every existing
    `` (Unreleased)`` heading suffix to `` (LABEL)``; delete the fragment files.
    With nothing to fold and nothing unreleased the file is not changed.

ORDER
    Newest first, by the time a file was first added in this checkout's git
    history (the oldest commit that adds the path); a path that is not yet
    committed counts as newest; ties are broken by file name. A squash merge
    gives one commit per change, so this is merge order. A file that was
    renamed counts from the commit that gave it its current name. A shallow
    clone has no such history, so ``fold`` refuses to run in one.

Exit status: 0 clean, 1 a problem was found, 2 the tool could not run (usage,
git, an unresolvable ``--base``). It fails closed: it never reports success for
a comparison it could not make.

Standard library only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

FRAGMENT_DIR = "changelog.d"
README = "README.md"
CHANGELOG = "CHANGELOG.md"
MARKER = "<!-- changelog.d fragments are folded in below this line -->"

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\.md$")
HEADING_RE = re.compile(r"^## (?P<area>[^:\n]+): (?P<title>\S.*)$")
DATED_SUFFIX_RE = re.compile(r"\(\d{4}-\d{2}-\d{2}[^)]*\)\s*$")
UNRELEASED_RE = re.compile(r"^(## .*) \(Unreleased\)[ \t]*$", re.MULTILINE)
SECTION_LINE_RE = re.compile(r"^## ", re.MULTILINE)


class ToolError(Exception):
    """The tool could not run; maps to exit status 2."""


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "-c", "core.quotepath=off", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError as exc:
        raise ToolError(f"cannot run git: {exc}") from exc
    if check and done.returncode != 0:
        detail = done.stderr.strip().splitlines()[-1] if done.stderr.strip() else f"exit {done.returncode}"
        raise ToolError(f"git {' '.join(args[:2])} failed: {detail}")
    return done


# ---------------------------------------------------------------------------
# Fragments
# ---------------------------------------------------------------------------


def fragment_files(root: Path) -> tuple[list[Path], list[str]]:
    """The fragment files, and a problem line for every entry that is not one."""
    directory = root / FRAGMENT_DIR
    if not directory.is_dir():
        return [], []
    files: list[Path] = []
    problems: list[str] = []
    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        if entry.name == README and entry.is_file():
            continue
        rel = f"{FRAGMENT_DIR}/{entry.name}"
        if not entry.is_file() or not entry.name.endswith(".md"):
            problems.append(f"{rel}: not a fragment (only .md files belong in {FRAGMENT_DIR}/)")
        else:
            files.append(entry)
    return files, problems


def validate_fragment(path: Path) -> list[str]:
    rel = f"{FRAGMENT_DIR}/{path.name}"
    problems: list[str] = []
    if not NAME_RE.match(path.name):
        problems.append(f"{rel}: bad name, use lower-case kebab-case such as my-change.md")
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        problems.append(f"{rel}: starts with a BOM")
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        problems.append(f"{rel}: not valid UTF-8")
        return problems
    if not text.endswith("\n"):
        problems.append(f"{rel}: must end with a newline")
    lines = text.split("\n")
    match = HEADING_RE.match(lines[0])
    if not match:
        problems.append(f"{rel}: first line must be '## <Area>: <title>'")
    else:
        title = lines[0]
        if title.rstrip().endswith("(Unreleased)"):
            problems.append(f"{rel}: heading must not end in (Unreleased); fold adds the label")
        elif DATED_SUFFIX_RE.search(title):
            problems.append(f"{rel}: heading must not end in a date; fold adds the label")
    in_fence = False
    for number, line in enumerate(lines[1:], start=2):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        if line.startswith("## ") or (line.startswith("# ") and not in_fence):
            problems.append(f"{rel}: line {number}: a second heading; one fragment is one section")
    if not any(line.strip() for line in lines[1:]):
        problems.append(f"{rel}: no body after the heading")
    return problems


def all_problems(root: Path) -> tuple[list[Path], list[str]]:
    files, problems = fragment_files(root)
    for path in files:
        problems.extend(validate_fragment(path))
    return files, problems


def _is_shallow(root: Path) -> bool:
    return _git(root, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"


def _first_added(root: Path) -> dict[str, int]:
    """Oldest commit time at which each path under changelog.d was added."""
    if _git(root, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode != 0:
        return {}
    out = _git(
        root,
        "log",
        "--no-renames",
        "--diff-filter=A",
        "--format=%x00%ct",
        "--name-only",
        "--",
        FRAGMENT_DIR,
    ).stdout
    added: dict[str, int] = {}
    for chunk in out.split("\0")[1:]:
        lines = [line for line in chunk.split("\n") if line]
        when = int(lines[0])
        for name in lines[1:]:
            added[name] = min(when, added.get(name, when))
    return added


def ordered(root: Path, files: list[Path]) -> list[Path]:
    """Newest first; uncommitted files first of all; ties by file name."""
    added = _first_added(root)
    never = float("inf")

    def key(path: Path) -> tuple[float, str]:
        when = added.get(f"{FRAGMENT_DIR}/{path.name}")
        return (-(never if when is None else when), path.name)

    return sorted(files, key=key)


def render(path: Path, label: str) -> str:
    text = path.read_text(encoding="utf-8")
    first, _, rest = text.partition("\n")
    return f"{first.rstrip()} ({label})\n{rest}".rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def _count_sections(text: str) -> int:
    return len(SECTION_LINE_RE.findall(text))


def _file_at(root: Path, rev: str, rel: str) -> str:
    if _git(root, "cat-file", "-e", f"{rev}:{rel}", check=False).returncode != 0:
        return ""
    return _git(root, "show", f"{rev}:{rel}").stdout


def _without_suffix(heading: str) -> str:
    """A section heading without its trailing ``(Unreleased)`` or release-label suffix."""
    return re.sub(r" \([^()]*\)$", "", heading.rstrip())


def check_base(root: Path, base: str) -> list[str]:
    resolved = _git(root, "rev-parse", "--verify", "-q", f"{base}^{{commit}}", check=False)
    if resolved.returncode != 0:
        raise ToolError(f"--base {base}: not a commit that can be resolved here")
    merge_base = _git(root, "merge-base", base, "HEAD", check=False)
    if merge_base.returncode != 0 or not merge_base.stdout.strip():
        raise ToolError(f"--base {base}: no merge base with HEAD (is this a shallow clone?)")
    mb = merge_base.stdout.strip()
    grown = _count_sections(_file_at(root, "HEAD", CHANGELOG)) - _count_sections(_file_at(root, mb, CHANGELOG))
    deleted = _git(root, "diff", "--no-renames", "--name-only", "--diff-filter=D", mb, "HEAD", "--", FRAGMENT_DIR)
    folded = sum(
        1
        for name in deleted.stdout.splitlines()
        if name.startswith(f"{FRAGMENT_DIR}/") and name != f"{FRAGMENT_DIR}/{README}"
    )
    if grown <= folded:
        return []
    diff = _git(root, "diff", "--no-renames", "-U0", mb, "HEAD", "--", CHANGELOG).stdout
    # Name only the sections nobody accounts for: a relabelled heading (same text, new suffix) and a folded
    # fragment's heading are expected, and listing them would bury the offender among hundreds of lines.
    explained = {_without_suffix(line[1:]) for line in diff.splitlines() if line.startswith("-## ")}
    for name in deleted.stdout.splitlines():
        if name.startswith(f"{FRAGMENT_DIR}/") and name != f"{FRAGMENT_DIR}/{README}":
            explained.add(_without_suffix(_file_at(root, mb, name).split("\n", 1)[0]))
    added = [
        line[1:] for line in diff.splitlines()
        if line.startswith("+## ") and _without_suffix(line[1:]) not in explained
    ]
    problems = [
        f"{CHANGELOG}: gains {grown - folded} section(s); write each change as a file in "
        f"{FRAGMENT_DIR}/ (see {FRAGMENT_DIR}/{README}), not a '## ' section in {CHANGELOG}"
    ]
    problems.extend(f"{CHANGELOG}: added line: {line}" for line in added)
    return problems


def cmd_check(root: Path, base: str | None) -> int:
    _, problems = all_problems(root)
    if base:
        problems.extend(check_base(root, base))
    for line in problems:
        print(line)
    return 1 if problems else 0


def cmd_preview(root: Path) -> int:
    files, problems = all_problems(root)
    if problems:
        for line in problems:
            print(line)
        return 1
    if files and _is_shallow(root):
        print("warning: shallow clone, fragment order is not reliable", file=sys.stderr)
    print("\n".join(render(p, "Unreleased") for p in ordered(root, files)), end="")
    return 0


def _bad_label(label: str) -> str | None:
    if not label.strip():
        return "label is empty"
    if "(" in label or ")" in label or "\n" in label or "\r" in label:
        return "label must not contain parentheses or a newline"
    if label.strip().lower() == "unreleased":
        return "label must not be 'Unreleased'"
    return None


def cmd_fold(root: Path, label: str) -> int:
    reason = _bad_label(label)
    if reason:
        print(f"--label: {reason}")
        return 1
    files, problems = all_problems(root)
    changelog = root / CHANGELOG
    if not changelog.is_file():
        problems.append(f"{CHANGELOG}: not found")
    else:
        text = changelog.read_text(encoding="utf-8")
        if text.count(MARKER) != 1:
            problems.append(f"{CHANGELOG}: needs exactly one marker line: {MARKER}")
    if _is_shallow(root):
        problems.append("shallow clone: fragment order cannot be read; fetch the full history first")
    if problems:
        for line in problems:
            print(line)
        return 1

    text = UNRELEASED_RE.sub(lambda m: f"{m.group(1)} ({label})", text)
    marker_end = text.index(MARKER) + len(MARKER)
    if text[marker_end : marker_end + 1] == "\n":
        marker_end += 1
    inserted = "".join("\n" + render(p, label) for p in ordered(root, files))
    new_text = text[:marker_end] + inserted + text[marker_end:]
    if new_text != changelog.read_text(encoding="utf-8"):
        changelog.write_text(new_text, encoding="utf-8")
    for path in files:
        path.unlink()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="every fragment is well formed; no section is written into CHANGELOG.md")
    check.add_argument("--base", help="ref to compare CHANGELOG.md against (merge base with HEAD)")
    sub.add_parser("preview", help="print the fragments as they would be folded")
    fold = sub.add_parser("fold", help="fold the fragments into CHANGELOG.md for a release")
    fold.add_argument("--label", required=True, help="release label replacing (Unreleased)")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        if args.command == "check":
            return cmd_check(root, args.base)
        if args.command == "preview":
            return cmd_preview(root)
        return cmd_fold(root, args.label)
    except ToolError as exc:
        print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

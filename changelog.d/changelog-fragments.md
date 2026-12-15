## CI: changes are recorded as files in changelog.d

- A change to the software is one Markdown file in `changelog.d/`, so two open pull requests no longer edit the same
  lines at the top of `CHANGELOG.md`. The first line is `## <Area>: <title>`; `changelog.d/README.md` says how to write one.
- `backend/scripts/changelog_fragments.py` has three subcommands: `check` (every fragment is well formed, and with
  `--base` the root `CHANGELOG.md` gains no `## ` section beyond the fragments a change deletes), `preview` (the
  fragments newest first) and `fold --label LABEL` (insert them below the marker in `CHANGELOG.md` and relabel
  every `(Unreleased)` heading).
- The check runs in the repo gate and in `backend/scripts/precheck.sh`. Package changelogs are unchanged.

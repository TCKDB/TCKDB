# Changelog fragments

Record a change as one Markdown file here, not as a section in `CHANGELOG.md`.

- Name it in kebab-case; a pull request uses its branch name, for example `selection-orderings.md`.
- The first line is `## <Area>: <title>` (Backend, Schemas, Web UI, Client, MCP, Docs, CI, ...). It carries no
  `(Unreleased)` and no date; they are added when the fragments are folded into `CHANGELOG.md` at release.
- Then the body, as bullets like the existing sections. No other `#` or `##` heading, and a final newline.
- Check with `python backend/scripts/changelog_fragments.py check`; `preview` shows the order they will be folded in.
- Package changelogs (client, schemas, MCP) are not fragments; they are keyed by version.

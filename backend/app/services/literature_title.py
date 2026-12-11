"""Literature titles as the registry gives them: inline markup kept to an allow-list, formatting whitespace removed.

Crossref returns titles with JATS/HTML inline markup, pretty-printed ("N\\n   <sub>2</sub>\\n   H\\n   <sub>3</sub>\\n
potential"). :func:`normalize_title_markup` is what is stored; :func:`plain_title` is what a plain-text output prints.
"""

from __future__ import annotations

import html
import re

#: What survives in a stored title. Everything else is dropped to its text.
ALLOWED_TITLE_TAGS = frozenset({"sub", "sup", "i", "b", "sc"})

# JATS names (``jats:italic``) onto the allow-list. Only ``jats:`` and ``mml:`` prefixes are mapped.
_PREFIXED = {"sub": "sub", "sup": "sup", "i": "i", "italic": "i", "b": "b", "bold": "b", "sc": "sc"}
_PREFIXES = frozenset({"jats", "mml"})

# A tag (``<sub>``, ``</i>``, ``<jats:italic toggle="yes">``): a name, then anything but angle brackets. Linear on any input.
_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")
_TAG_NAME_RE = re.compile(r"</?\s*([A-Za-z][\w.\-]*)(?::([A-Za-z][\w.\-]*))?")
_WS_RE = re.compile(r"\s+")
_MAX_PASSES = 8


def _classify(raw: str) -> tuple[str, str | None]:
    """(``open``|``close``, canonical name or ``None`` when the tag is not on the allow-list)."""

    kind = "close" if raw.startswith("</") else "open"
    if raw.endswith("/>"):
        return kind, None
    match = _TAG_NAME_RE.match(raw)
    if match is None:
        return kind, None
    first, second = match.group(1).lower(), match.group(2)
    if second is not None:
        name = _PREFIXED.get(second.lower()) if first in _PREFIXES else None
    else:
        name = first if first in ALLOWED_TITLE_TAGS else None
    return kind, name


def _tokens(title: str) -> list[list]:
    """``[kind, text_or_name, keep]``: ``text`` runs and ``open``/``close`` tags; ``keep`` is set on allowed, balanced tags."""

    out: list[list] = []
    stack: list[int] = []
    position = 0
    for match in _TAG_RE.finditer(title):
        if match.start() > position:
            out.append(["text", title[position : match.start()], True])
        position = match.end()
        kind, name = _classify(match.group())
        entry = [kind, name, False]
        if name is not None:
            if kind == "open":
                stack.append(len(out))
            elif stack and out[stack[-1]][1] == name:
                out[stack.pop()][2] = True
                entry[2] = True
        out.append(entry)
    if position < len(title):
        out.append(["text", title[position:], True])
    return out


def _lead_gap(whitespace: str, before: list | None, *, formula_part: bool) -> str:
    """Whitespace between the previous tag and the text that follows it: nothing, or one space."""

    if before is None or not whitespace:
        return ""
    if "\n" not in whitespace:
        return " "
    # Newline whitespace beside a tag is the pretty-printer's. After a closing tag it is also where a real space
    # may have been ("</sub>\n potential"), so it goes only when a formula continues ("</sub>\n H\n <sub>").
    return " " if before[0] == "close" and not formula_part else ""


def _trail_gap(whitespace: str, after: list | None) -> str:
    """Whitespace between text and the next tag."""

    if after is None or not whitespace:
        return ""
    return "" if "\n" in whitespace else " "


def _normalize_once(title: str) -> str:
    tokens = _tokens(title)
    pieces: list[str] = []
    for index, token in enumerate(tokens):
        kind = token[0]
        if kind != "text":
            if token[2]:
                pieces.append(f"</{token[1]}>" if kind == "close" else f"<{token[1]}>")
            continue
        before = tokens[index - 1] if index else None
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        lead, core, trail = re.fullmatch(r"(\s*)(.*?)(\s*)", token[1], flags=re.DOTALL).groups()  # type: ignore[union-attr]
        if not core:
            # Whitespace alone between two tags (or at an end).
            pieces.append(_lead_gap(lead, before, formula_part=True) if after is not None else "")
            continue
        # One word with a tag on its right is a formula part: the "H" of N<sub>2</sub>H<sub>3</sub>.
        formula_part = not _WS_RE.search(core) and after is not None and (not trail or "\n" in trail)
        pieces.append(_lead_gap(lead, before, formula_part=formula_part))
        pieces.append(_WS_RE.sub(" ", core))
        pieces.append(_trail_gap(trail, after))
    return re.sub(r" {2,}", " ", "".join(pieces)).strip()


def normalize_title_markup(title: str) -> str:
    """The title as it is stored: allow-listed inline tags kept, formatting whitespace gone, nothing else markup.

    - ``sub``, ``sup``, ``i``, ``b`` and ``sc`` survive, with their attributes removed; ``jats:``/``mml:`` forms
      (``jats:italic``, ``jats:sub``) map onto them. Any other tag, and any allowed tag left unbalanced, is dropped
      and its text stays.
    - Whitespace holding a newline beside a tag is pretty-printing and is removed, except after a closing tag when
      the next text is a word and not a formula part; any other run of whitespace becomes one space.
    - Entities are left as they are, so applying this twice gives what applying it once did.
    """

    current = title
    for _ in range(_MAX_PASSES):
        following = _normalize_once(current)
        if following == current:
            break
        current = following
    return current


def plain_title(title: str) -> str:
    """The title for a plain-text output (a comment line, a citation string): no tags, entities decoded."""

    stripped = _TAG_RE.sub("", normalize_title_markup(title))
    return _WS_RE.sub(" ", html.unescape(stripped)).strip()

"""Literature titles as the registry gives them, tidied for reading: inline markup cut to an allow-list, formatting whitespace gone.

Crossref returns titles with JATS/HTML inline markup, pretty-printed ("N\\n   <sub>2</sub>\\n   H\\n   <sub>3</sub>\\n
potential"). The stored title is that string, as received. :func:`normalize_title_markup` is applied when a title is
read; :func:`plain_title` is what a plain-text output prints.
"""

from __future__ import annotations

import html
import re

#: What survives in a read title. Every other known tag is dropped to its text.
ALLOWED_TITLE_TAGS = frozenset({"sub", "sup", "i", "b", "sc"})

# JATS names (``jats:italic``) onto the allow-list. Only ``jats:`` and ``mml:`` prefixes are mapped.
_PREFIXED = {"sub": "sub", "sup": "sup", "i": "i", "italic": "i", "b": "b", "bold": "b", "sc": "sc"}
_PREFIXES = frozenset({"jats", "mml"})

#: Unprefixed names that are stripped to their text: HTML, JATS and MathML inline markup. A ``<...>`` whose name is
#: not here (nor ``jats:``/``mml:`` prefixed) is not markup: "T<Tc and P>Pc" is text.
_KNOWN_STRIPPED = frozenset(
    "span em strong a u s strike del ins small big tt code kbd var mark abbr cite q font br wbr p div nobr bdi bdo "
    "italic bold underline monospace roman sans-serif scp "
    "math mi mn mo ms mtext mrow msub msup msubsup mfrac mover munder munderover msqrt mroot mstyle mspace".split()
)
_MATHML = frozenset("math mi mn mo ms mtext mrow msub msup msubsup mfrac mover munder munderover msqrt mroot mstyle mspace".split())

# A tag (``<sub>``, ``</i>``, ``<jats:italic toggle="yes">``): a name, then anything but angle brackets. Linear on any input.
_TAG_RE = re.compile(r"</?[A-Za-z][^<>]*>")
_TAG_NAME_RE = re.compile(r"</?\s*([A-Za-z][\w.\-]*)(?::([A-Za-z][\w.\-]*))?")
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[A-Z][a-z]{2,}")
_MAX_PASSES = 8

# Characters that take no space from a closing tag before them, and no space after them before an italic start.
_NO_SPACE_AFTER_CLOSE = frozenset("-\u2010\u2013\u2212)]},.;:")
_NO_SPACE_BEFORE_INLINE = frozenset("-\u2010/([{")


def _classify(raw: str) -> tuple[str, str | None, bool] | None:
    """(``open``|``close``, canonical allowed name or ``None``, from MathML) for a known tag; ``None`` for text."""

    kind = "close" if raw.startswith("</") else "open"
    match = _TAG_NAME_RE.match(raw)
    if match is None:
        return None
    first, second = match.group(1).lower(), match.group(2)
    if second is not None:
        if first not in _PREFIXES:
            return None
        return kind, _PREFIXED.get(second.lower()), first == "mml"
    if first in ALLOWED_TITLE_TAGS:
        return kind, first, False
    if first in _KNOWN_STRIPPED:
        return kind, None, first in _MATHML
    return None


class _Token:
    __slots__ = ("keep", "kind", "math", "script", "value")

    def __init__(self, kind: str, value: str, keep: bool = True, script: bool = False, math: bool = False) -> None:
        self.kind = kind  # text | open | close
        self.value = value  # the text, or the allowed tag name
        self.keep = keep
        self.script = script  # sub or sup
        self.math = math


def _tokens(title: str) -> list[_Token]:
    out: list[_Token] = []
    stack: list[int] = []
    pending: list[str] = []
    position = 0
    for match in _TAG_RE.finditer(title):
        raw = match.group()
        classified = _classify(raw)
        if classified is None:
            continue  # not markup: it stays in the text
        pending.append(title[position : match.start()])
        position = match.end()
        if raw.endswith("/>"):
            continue  # a void tag leaves nothing, and the text around it joins
        if pending and "".join(pending):
            out.append(_Token("text", "".join(pending)))
        pending = []
        kind, name, math = classified
        token = _Token(kind, name or "", False, name in ("sub", "sup"), math)
        if name is not None:
            if kind == "open":
                stack.append(len(out))
            elif stack and out[stack[-1]].value == name:
                out[stack.pop()].keep = True
                token.keep = True
        out.append(token)
    pending.append(title[position:])
    rest = "".join(pending)
    if rest:
        out.append(_Token("text", rest))
    return out


def _gap(whitespace: str, before: _Token | None, after: _Token | None, last: str, next_text: str) -> str:
    """What one run of whitespace between ``before`` and ``after`` becomes: nothing, or one space.

    Only whitespace holding a newline beside a tag is the pretty-printer's; any other run is one space. That one is
    decided by the tag type and the characters beside it.
    """

    if before is None or after is None or not whitespace:
        return ""
    if "\n" not in whitespace:
        return " "
    if after.kind == "close" or before.kind == "open":
        return ""
    if after.kind == "open":
        if after.script:
            return ""
        if before.math and after.math:
            return ""
        return "" if not last or last in _NO_SPACE_BEFORE_INLINE else " "
    # Text follows a closing tag.
    next_char = next_text[:1]
    if next_char in _NO_SPACE_AFTER_CLOSE:
        return ""
    if before.script:
        # An element symbol is at most two letters, so a longer capitalised word ("Radical") is a word.
        if _WORD_RE.match(next_text):
            return " "
        return "" if next_char.isupper() or next_char.isdigit() else " "
    return " "


def _split(text: str) -> tuple[str, str, str]:
    core = text.strip()
    if not core:
        return text, "", ""
    return text[: len(text) - len(text.lstrip())], core, text[len(text.rstrip()) :]


def _normalize_once(title: str) -> str:
    tokens = _tokens(title)
    pieces: list[str] = []
    last = ""

    def emit(piece: str) -> None:
        nonlocal last
        if piece:
            pieces.append(piece)
            last = piece[-1]

    for index, token in enumerate(tokens):
        before = tokens[index - 1] if index else None
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        if token.kind != "text":
            if token.keep:
                emit(f"</{token.value}>" if token.kind == "close" else f"<{token.value}>")
            continue
        lead, core, trail = _split(token.value)
        if not core:
            emit(_gap(lead, before, after, last, ""))
            continue
        emit(_gap(lead, before, token, last, core))
        emit(_WS_RE.sub(" ", core))
        emit(_gap(trail, token, after, last, ""))
    return re.sub(r" {2,}", " ", "".join(pieces)).strip()


def normalize_title_markup(title: str) -> str:
    """The title as a reader gets it: allow-listed inline tags kept, formatting whitespace gone.

    - ``sub``, ``sup``, ``i``, ``b`` and ``sc`` survive, attributes removed; ``jats:``/``mml:`` forms map onto them.
      Any other known markup (``span``, ``em``, ``mml:*``, ...) and any allowed tag left unbalanced is dropped and its
      text stays. A ``<...>`` that is not known markup is text.
    - Whitespace holding a newline beside a tag is pretty-printing; whether a space stands there depends on the tag
      (see :func:`_gap`). Any other run of whitespace is one space.
    - Entities are left as they are, so applying this twice gives what applying it once did.
    """

    current = title
    for _ in range(_MAX_PASSES):
        following = _normalize_once(current)
        if following == current:
            break
        current = following
    return current


def tidy_title(value: str | None) -> str | None:
    """:func:`normalize_title_markup` for a read field: ``None`` stays, and a title that would vanish stays as it was."""

    if value is None:
        return None
    return normalize_title_markup(value) or value


def tidy_read_title(title: str | None, title_source: object) -> str | None:
    """The title as a read serves it: tidied when the registry supplied it, exactly as stored when anyone else typed it."""

    if getattr(title_source, "value", title_source) != "resolved_metadata":
        return title
    return tidy_title(title)


def plain_title(title: str) -> str:
    """The title for a plain-text output (a comment line, a citation string): no tags, entities decoded."""

    stripped = _TAG_RE.sub(lambda m: "" if _classify(m.group()) else m.group(), normalize_title_markup(title))
    return _WS_RE.sub(" ", html.unescape(stripped)).strip()

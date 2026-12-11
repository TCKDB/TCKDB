"""``normalize_title_markup`` and ``plain_title``: the title as stored, and as a plain-text output prints it."""

from __future__ import annotations

import pytest

from app.services.literature_title import normalize_title_markup, plain_title

# Crossref's title for 10.1039/d4cp03837a, verbatim.
CROSSREF_N2H3 = (
    "Pressure-dependent kinetic analysis of the N\n"
    "                    <sub>2</sub>\n"
    "                    H\n"
    "                    <sub>3</sub>\n"
    "                    potential energy surface"
)
STORED_N2H3 = "Pressure-dependent kinetic analysis of the N<sub>2</sub>H<sub>3</sub> potential energy surface"


def test_the_real_crossref_title_loses_its_pretty_printing_and_keeps_its_subscripts() -> None:
    assert normalize_title_markup(CROSSREF_N2H3) == STORED_N2H3


def test_the_plain_text_form_of_that_title_has_no_tags() -> None:
    assert plain_title(CROSSREF_N2H3) == "Pressure-dependent kinetic analysis of the N2H3 potential energy surface"
    assert plain_title(STORED_N2H3) == plain_title(CROSSREF_N2H3)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Whitespace with a newline beside a tag is pretty-printing; a word after a closing tag keeps its space.
        ("H\n  <sub>2</sub>\n  O is wet", "H<sub>2</sub> O is wet"),
        ("Rates of\n  <i>ab initio</i>\n  kinetics", "Rates of<i>ab initio</i> kinetics"),
        ("<sub>\n  2\n  </sub>", "<sub>2</sub>"),
        # Whitespace with no newline is a real space, collapsed to one.
        ("Kinetics   of \t hydrazine", "Kinetics of hydrazine"),
        ("Kinetics of\nhydrazine", "Kinetics of hydrazine"),
        ("H <sub>2</sub>  and   OH", "H <sub>2</sub> and OH"),
        ("  padded  ", "padded"),
        ("H<sub>2</sub>\n + OH", "H<sub>2</sub> + OH"),
        # Entities are left alone, so the result is stable.
        ("Kinetics &amp; thermochemistry", "Kinetics &amp; thermochemistry"),
    ],
)
def test_whitespace_rule(raw: str, expected: str) -> None:
    assert normalize_title_markup(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Rates of <jats:italic>ab initio</jats:italic> kinetics", "Rates of <i>ab initio</i> kinetics"),
        ("H<jats:sub>2</jats:sub>O", "H<sub>2</sub>O"),
        ("10<jats:sup>6</jats:sup> fold", "10<sup>6</sup> fold"),
        ("<jats:bold>Rates</jats:bold>", "<b>Rates</b>"),
        ("<jats:sc>Ab</jats:sc> initio", "<sc>Ab</sc> initio"),
        ("N<mml:sub>2</mml:sub>", "N<sub>2</sub>"),
        ("H<SUB>2</SUB>O", "H<sub>2</sub>O"),
        # Attributes never survive.
        ('H<sub class="x" onclick="alert(1)">2</sub>O', "H<sub>2</sub>O"),
        ('<i style="x">a</i>', "<i>a</i>"),
    ],
)
def test_allow_listed_tags_survive_in_canonical_form(raw: str, expected: str) -> None:
    assert normalize_title_markup(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<script>alert(1)</script>Kinetics", "alert(1)Kinetics"),
        ('Kinetics <img src=x onerror="alert(1)"> of H', "Kinetics of H"),
        ('<a href="https://evil.example">Kinetics</a>', "Kinetics"),
        ("<em>Kinetics</em> and <strong>rates</strong>", "Kinetics and rates"),
        ("<mml:math><mml:msub><mml:mi>N</mml:mi><mml:mn>2</mml:mn></mml:msub></mml:math>", "N2"),
        ("<xlink:sub>2</xlink:sub>", "2"),
        ("H<br/>O", "HO"),
        # An allowed tag that does not balance is dropped with its text kept.
        ("H<sub>2 O", "H2 O"),
        ("H2</sub> O", "H2 O"),
        ("<i><b>x</i></b>", "<b>x</b>"),
        # Not tags at all.
        ("Kinetics of a < b > c", "Kinetics of a < b > c"),
    ],
)
def test_allow_list(raw: str, expected: str) -> None:
    assert normalize_title_markup(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [CROSSREF_N2H3, "<<x>b>", "<i><b>x</i></b>", "a <x> b", "<<i>i>text</i>", "H\n<sub>2</sub>\nO", "", "   "],
)
def test_normalising_twice_changes_nothing(raw: str) -> None:
    once = normalize_title_markup(raw)
    assert normalize_title_markup(once) == once


def test_plain_title_decodes_entities_and_drops_every_tag() -> None:
    assert plain_title("Kinetics &amp; rates of H<jats:sub>2</jats:sub>") == "Kinetics & rates of H2"
    assert plain_title("<script>x</script>y") == "xy"

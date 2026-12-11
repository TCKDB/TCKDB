"""``normalize_title_markup`` and ``plain_title``: a registry title as a reader gets it, and as a plain-text output prints it."""

from __future__ import annotations

import time

import pytest

from app.services.literature_title import normalize_title_markup, plain_title, tidy_title

# Crossref's title for 10.1039/d4cp03837a, verbatim.
CROSSREF_N2H3 = (
    "Pressure-dependent kinetic analysis of the N\n"
    "                    <sub>2</sub>\n"
    "                    H\n"
    "                    <sub>3</sub>\n"
    "                    potential energy surface"
)
READ_N2H3 = "Pressure-dependent kinetic analysis of the N<sub>2</sub>H<sub>3</sub> potential energy surface"


def test_the_real_crossref_title_loses_its_pretty_printing_and_keeps_its_subscripts() -> None:
    assert normalize_title_markup(CROSSREF_N2H3) == READ_N2H3


def test_the_plain_text_form_of_that_title_has_no_tags() -> None:
    assert plain_title(CROSSREF_N2H3) == "Pressure-dependent kinetic analysis of the N2H3 potential energy surface"
    assert plain_title(READ_N2H3) == plain_title(CROSSREF_N2H3)


# (case id, input, normalised, plain). The first six are fragments of pretty-printed Crossref titles a reviewer
# found the earlier rule got wrong; the three after them are constructed. Newline-and-indent runs are shortened to "\n".
GAP_CASES = [
    ("10.1039/c7cp03499g", "a new\n<i>ab initio</i>\nanalytical", "a new <i>ab initio</i> analytical", "a new ab initio analytical"),
    ("10.1039/d5cp01904d", "H\n<sub>2</sub>\nS with OH", "H<sub>2</sub>S with OH", "H2S with OH"),
    ("10.1039/d2cp03919b", "CH\n<sub>3</sub>\nOOH", "CH<sub>3</sub>OOH", "CH3OOH"),
    ("10.1039/c6ra26656h", "O\n<sub>3</sub>\n-initiated", "O<sub>3</sub>-initiated", "O3-initiated"),
    ("10.1039/d5re00181a", "<i>n</i>\n-heptane", "<i>n</i>-heptane", "n-heptane"),
    ("10.1039/d2py00087c", "kinetics of\n<i>N</i>\n-tert", "kinetics of <i>N</i>-tert", "kinetics of N-tert"),
    ("constructed formula", "C\n<sub>2</sub>\nH\n<sub>5</sub>\nOH", "C<sub>2</sub>H<sub>5</sub>OH", "C2H5OH"),
    ("constructed term symbol", "O(\n<sup>1</sup>\nD)", "O(<sup>1</sup>D)", "O(1D)"),
    (
        "constructed italic prefix",
        "<i>trans</i>\n-2-butene and\n<i>cis</i>",
        "<i>trans</i>-2-butene and <i>cis</i>",
        "trans-2-butene and cis",
    ),
    ("space after a subscript before a lower-case word", "H\n<sub>2</sub>\nand O\n<sub>2</sub>\nreact", "H<sub>2</sub> and O<sub>2</sub> react", "H2 and O2 react"),
    ("space after a subscript before an operator", "H\n<sub>2</sub>\n+ OH", "H<sub>2</sub> + OH", "H2 + OH"),
    ("no space before a closing bracket or comma", "(<i>a</i>\n), <i>b</i>\n, c", "(<i>a</i>), <i>b</i>, c", "(a), b, c"),
    ("an italic start after a bracket or slash", "rate (\n<i>k</i>\n) of x/\n<i>y</i>", "rate (<i>k</i>) of x/<i>y</i>", "rate (k) of x/y"),
    ("an italic as the first thing", "\n<i>cis</i>\n-butene", "<i>cis</i>-butene", "cis-butene"),
    ("a number after a superscript", "10\n<sup>6</sup>\n7 fold", "10<sup>6</sup>7 fold", "1067 fold"),
]


@pytest.mark.parametrize(("origin", "raw", "normalised", "plain"), GAP_CASES, ids=[c[0] for c in GAP_CASES])
def test_gap_rule(origin: str, raw: str, normalised: str, plain: str) -> None:
    assert normalize_title_markup(raw) == normalised
    assert plain_title(raw) == plain


def test_a_title_case_word_after_a_subscript_is_joined_to_it() -> None:
    """KNOWN LIMIT, not intended behaviour: after a subscript an upper-case letter is read as a formula continuing
    ("H" in N2H3), so a Title-Case word there is glued on. Whitespace alone cannot tell the two apart."""

    assert normalize_title_markup("NH\n<sub>2</sub>\nRadical") == "NH<sub>2</sub>Radical"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Whitespace with no newline is a real space, collapsed to one.
        ("Kinetics   of \t hydrazine", "Kinetics of hydrazine"),
        ("Kinetics of\nhydrazine", "Kinetics of hydrazine"),
        ("H <sub>2</sub>  and   OH", "H <sub>2</sub> and OH"),
        ("  padded  ", "padded"),
        # Whitespace inside a tag, beside its edge, is formatting.
        ("<sub>\n  2\n  </sub>", "<sub>2</sub>"),
        # Entities are left alone, so the result is stable.
        ("Kinetics &amp; thermochemistry", "Kinetics &amp; thermochemistry"),
    ],
)
def test_other_whitespace(raw: str, expected: str) -> None:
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
        # Known markup that is not on the allow-list is dropped to its text.
        ('<a href="https://evil.example">Kinetics</a>', "Kinetics"),
        ("<em>Kinetics</em> and <strong>rates</strong>", "Kinetics and rates"),
        ("<span class=x>Kinetics</span>", "Kinetics"),
        ("<mml:math><mml:msub><mml:mi>N</mml:mi><mml:mn>2</mml:mn></mml:msub></mml:math>", "N2"),
        ("<mml:math>\n<mml:mi>N</mml:mi>\n<mml:mn>2</mml:mn>\n</mml:math>", "N2"),
        ("<jats:p>Kinetics</jats:p>", "Kinetics"),
        ("H<br/>O", "HO"),
        # An allowed tag that does not balance is dropped with its text kept.
        ("H<sub>2 O", "H2 O"),
        ("H2</sub> O", "H2 O"),
        ("<i><b>x</i></b>", "<b>x</b>"),
    ],
)
def test_known_markup_outside_the_allow_list_is_dropped(raw: str, expected: str) -> None:
    assert normalize_title_markup(raw) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Rate constants for T<Tc and P>Pc",
        "Kinetics of a < b > c",
        "Kinetics of x<y and z>w",
        "<script>alert(1)</script>Kinetics",
        'Kinetics <img src=x onerror="alert(1)"> of H',
        "<xlink:sub>2</xlink:sub>",
        "a <x> b",
    ],
)
def test_angle_brackets_that_are_not_known_markup_are_text(text: str) -> None:
    assert normalize_title_markup(text) == text
    assert plain_title(text) == text


def test_a_name_in_the_known_set_is_stripped_and_one_outside_it_is_not() -> None:
    assert normalize_title_markup("T<span>c</span> and P<mml:mi>c</mml:mi>") == "Tc and Pc"
    assert normalize_title_markup("T<tc>c</tc>") == "T<tc>c</tc>"


@pytest.mark.parametrize(
    "raw",
    [CROSSREF_N2H3, "<<span>b>", "<i><b>x</i></b>", "a <x> b", "<<span>i>text</i>", "H\n<sub>2</sub>\nO", "", "   ", "T<Tc and P>Pc"]
    + [c[1] for c in GAP_CASES],
)
def test_normalising_twice_changes_nothing(raw: str) -> None:
    once = normalize_title_markup(raw)
    assert normalize_title_markup(once) == once


def test_a_title_of_forty_thousand_spaces_normalises_quickly() -> None:
    for raw in (
        "a" + " " * 40_000 + "<i>b</i>" + " " * 40_000,
        " " * 40_000,
        "a\n" + " " * 40_000 + "<sub>2</sub>" + "\n" + " " * 40_000 + "b",
        "<a" * 20_000,
        "<" * 40_000,
    ):
        started = time.perf_counter()
        normalize_title_markup(raw)
        assert time.perf_counter() - started < 0.5


def test_tidy_title_passes_none_and_keeps_a_title_that_would_vanish() -> None:
    assert tidy_title(None) is None
    assert tidy_title("<sub></sub>") == "<sub></sub>"
    assert tidy_title(CROSSREF_N2H3) == READ_N2H3


def test_plain_title_decodes_entities_and_drops_known_tags() -> None:
    assert plain_title("Kinetics &amp; rates of H<jats:sub>2</jats:sub>") == "Kinetics & rates of H2"

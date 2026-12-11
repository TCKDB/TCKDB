from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.common import LiteratureTitleSource
from app.db.models.literature import Literature
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.literature_upload import LiteratureUploadRequest
from app.services.literature_resolution import (
    resolve_literature_submission,
    resolve_or_create_literature,
)
from app.services.provenance_warnings import (
    W_LITERATURE_TITLE_MISMATCH,
    W_LITERATURE_YEAR_MISMATCH,
)


def test_resolve_literature_submission_enriches_from_doi(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata",
        lambda doi: {
            "title": "Canonical Title",
            "container-title": ["Journal of Testing"],
            "issued": 2024,
            "volume": "12",
            "issue": "3",
            "page": "101-110",
            "publisher": "Test Publisher",
            "URL": "https://example.org/article",
        },
    )

    request = LiteratureUploadRequest(doi="https://doi.org/10.1000/ABC")
    resolved = resolve_literature_submission(None, request)  # session currently unused

    assert resolved.kind.value == "article"
    assert resolved.title == "Canonical Title"
    assert resolved.journal == "Journal of Testing"
    assert resolved.year == 2024
    assert resolved.volume == "12"
    assert resolved.issue == "3"
    assert resolved.pages == "101-110"
    assert resolved.publisher == "Test Publisher"
    assert resolved.doi == "10.1000/abc"
    assert str(resolved.url) == "https://example.org/article"


def test_resolve_literature_submission_enriches_from_isbn(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_isbn_metadata",
        lambda isbn: {
            "Title": "Canonical Book",
            "Publisher": "Book Publisher",
            "Year": 1995,
        },
    )

    request = LiteratureUploadRequest(isbn="0-387-95452-X")
    resolved = resolve_literature_submission(None, request)

    assert resolved.kind.value == "book"
    assert resolved.title == "Canonical Book"
    assert resolved.publisher == "Book Publisher"
    assert resolved.year == 1995
    assert resolved.isbn == "9780387954523"


def test_resolve_literature_submission_manual_fallback() -> None:
    request = LiteratureUploadRequest(kind="report", title="Manual Title")
    resolved = resolve_literature_submission(None, request)

    assert resolved.kind.value == "report"
    assert resolved.title == "Manual Title"
    assert resolved.doi is None
    assert resolved.isbn is None


def test_resolve_or_create_literature_reuses_existing_row(
    db_conn, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata",
        lambda doi: {"title": "Should Not Be Used"},
    )

    with Session(db_conn) as session:
        with session.begin():
            existing = Literature(
                kind="article",
                title="Existing",
                doi="10.1000/abc",
            )
            session.add(existing)
            session.flush()

            resolved = resolve_or_create_literature(
                session,
                LiteratureUploadRequest(doi="DOI:10.1000/ABC"),
            )

            assert resolved.id == existing.id
            assert session.scalar(
                select(Literature).where(Literature.id == existing.id)
            )


# ---------------------------------------------------------------------------
# Depositor-vs-fetched-metadata mismatch warnings
# ---------------------------------------------------------------------------


def _stub_doi_metadata(monkeypatch, **overrides) -> None:
    metadata = {
        "title": "Canonical Title",
        "container-title": ["Journal of Testing"],
        "issued": 2024,
        "volume": "12",
        "issue": "3",
        "page": "101-110",
        "publisher": "Test Publisher",
        "URL": "https://example.org/article",
    }
    metadata.update(overrides)
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata",
        lambda doi: metadata,
    )


def test_mismatched_title_keeps_doi_title_and_warns(monkeypatch) -> None:
    _stub_doi_metadata(monkeypatch)

    request = LiteratureUploadRequest(
        doi="https://doi.org/10.1000/ABC", title="A Completely Different Paper"
    )
    warnings: list[UploadWarning] = []
    resolved = resolve_literature_submission(None, request, warnings_out=warnings)

    # The DOI's title is what gets stored -- precedence is unchanged.
    assert resolved.title == "Canonical Title"

    # And the depositor is told both values disagreed.
    title_warnings = [w for w in warnings if w.code == W_LITERATURE_TITLE_MISMATCH]
    assert len(title_warnings) == 1
    # The depositor's title is theirs, under the marked key; the sentence is TCKDB's.
    assert title_warnings[0].context["depositor_supplied"] == {"supplied_title": "A Completely Different Paper"}
    assert title_warnings[0].context["fetched_title"] == "Canonical Title"
    assert "Completely Different" not in title_warnings[0].message


def test_agreeing_title_carries_no_warning(monkeypatch) -> None:
    _stub_doi_metadata(monkeypatch)

    request = LiteratureUploadRequest(
        doi="https://doi.org/10.1000/ABC", title="Canonical Title"
    )
    warnings: list[UploadWarning] = []
    resolved = resolve_literature_submission(None, request, warnings_out=warnings)

    assert resolved.title == "Canonical Title"
    assert warnings == []


def test_title_differing_only_by_case_and_trailing_period_is_not_flagged(
    monkeypatch,
) -> None:
    _stub_doi_metadata(monkeypatch, title="Canonical Title")

    request = LiteratureUploadRequest(
        doi="https://doi.org/10.1000/ABC",
        title="canonical title.",
    )
    warnings: list[UploadWarning] = []
    resolve_literature_submission(None, request, warnings_out=warnings)

    assert warnings == []


# Crossref's title for 10.1039/d4cp03837a, verbatim, markup and indentation included.
_CROSSREF_N2H3_TITLE = (
    "Pressure-dependent kinetic analysis of the N\n"
    "                    <sub>2</sub>\n"
    "                    H\n"
    "                    <sub>3</sub>\n"
    "                    potential energy surface"
)
_DEPOSITOR_N2H3_TITLE = "Pressure-dependent kinetic analysis of the N2H3 potential energy surface"


def _title_warnings(monkeypatch, fetched: str, supplied: str) -> list[UploadWarning]:
    _stub_doi_metadata(monkeypatch, title=fetched)
    warnings: list[UploadWarning] = []
    resolve_literature_submission(
        None, LiteratureUploadRequest(doi="https://doi.org/10.1000/ABC", title=supplied), warnings_out=warnings
    )
    return [w for w in warnings if w.code == W_LITERATURE_TITLE_MISMATCH]


def test_a_crossref_title_with_subscript_markup_matches_the_same_title_in_plain_text(monkeypatch) -> None:
    assert _title_warnings(monkeypatch, _CROSSREF_N2H3_TITLE, _DEPOSITOR_N2H3_TITLE) == []


def test_a_title_typed_with_unicode_subscripts_matches_crossrefs_markup(monkeypatch) -> None:
    typed = _DEPOSITOR_N2H3_TITLE.replace("N2H3", "N₂H₃")
    assert _title_warnings(monkeypatch, _CROSSREF_N2H3_TITLE, typed) == []


_STORED_N2H3_TITLE = "Pressure-dependent kinetic analysis of the N<sub>2</sub>H<sub>3</sub> potential energy surface"


def test_the_title_is_stored_with_its_subscripts_and_without_crossrefs_indentation(monkeypatch) -> None:
    _stub_doi_metadata(monkeypatch, title=_CROSSREF_N2H3_TITLE)
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(doi="https://doi.org/10.1000/ABC", title=_DEPOSITOR_N2H3_TITLE)
    )
    assert resolved.title == _STORED_N2H3_TITLE
    assert resolved.title_source == LiteratureTitleSource.resolved_metadata


def test_a_depositor_typed_title_is_not_rewritten(monkeypatch) -> None:
    monkeypatch.setattr("app.services.literature_resolution.fetch_doi_metadata", lambda doi: None)
    typed = "Kinetics of H\n  <sub>2</sub>\n  O  <script>x</script>"
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(doi="https://doi.org/10.1000/ABC", title=typed)
    )
    assert resolved.title == typed
    assert resolved.title_source == LiteratureTitleSource.depositor_supplied


def test_the_mismatch_warning_carries_the_stored_form_of_the_fetched_title(monkeypatch) -> None:
    warnings = _title_warnings(monkeypatch, _CROSSREF_N2H3_TITLE, "A Completely Different Paper")
    assert [w.context["fetched_title"] for w in warnings] == [_STORED_N2H3_TITLE]


def test_a_genuinely_different_title_still_warns_when_the_other_one_carries_markup(monkeypatch) -> None:
    other_molecule = _DEPOSITOR_N2H3_TITLE.replace("N2H3", "N2H4")
    assert len(_title_warnings(monkeypatch, _CROSSREF_N2H3_TITLE, other_molecule)) == 1
    assert len(_title_warnings(monkeypatch, _CROSSREF_N2H3_TITLE, "A Completely Different Paper")) == 1


@pytest.mark.parametrize(
    ("fetched", "supplied"),
    [
        ("Rates of <i>ab initio</i> kinetics", "Rates of ab initio kinetics"),
        ("Rates of <jats:italic>ab initio</jats:italic> kinetics", "Rates of ab initio kinetics"),
        ("The 10<sup>6</sup> fold rate", "The 106 fold rate"),
        ("Kinetics of H<sub>2</sub> + OH", "Kinetics of H2 + OH"),
        ("Kinetics &amp; thermochemistry of NO<sub>x</sub>", "Kinetics & thermochemistry of NOx"),
        ("Kinetics &lt;i&gt;and&lt;/i&gt; thermochemistry", "Kinetics and thermochemistry"),
        ("KINETICS\n   OF  HYDRAZINE.", "Kinetics of hydrazine"),
        ("Kinetics of hydrazine", "Kinetics of <i>hydrazine</i>"),
        ("Kinetics of N<sub>2</sub>H<sub>3</sub>", "Kinetics of N₂H₃"),
        ("The 10<sup>6</sup> fold rate", "The 10⁶ fold rate"),
    ],
)
def test_markup_entities_whitespace_and_case_do_not_make_two_titles_differ(monkeypatch, fetched, supplied) -> None:
    assert _title_warnings(monkeypatch, fetched, supplied) == []


@pytest.mark.parametrize(
    ("fetched", "supplied"),
    [
        ("Kinetics of H<sub>2</sub> + OH", "Kinetics of H3 + OH"),
        ("Rates of <i>ab initio</i> kinetics", "Rates of semiempirical kinetics"),
        ("Kinetics of a < b > c", "Kinetics of a c"),
        ("Kinetics of N<sub>2</sub>H<sub>3</sub>", "Kinetics of N₂H₄"),
    ],
)
def test_markup_removal_does_not_hide_a_different_title(monkeypatch, fetched, supplied) -> None:
    assert len(_title_warnings(monkeypatch, fetched, supplied)) == 1


@pytest.mark.parametrize("title", ["<a" * 50_000, "<a " * 50_000, "<" + "a" * 50_000, "</" * 50_000])
def test_a_title_made_of_unclosed_tags_is_compared_in_linear_time(title) -> None:
    import time

    from app.services.literature_resolution import _title_comparison_key

    started = time.perf_counter()
    _title_comparison_key(title)
    assert time.perf_counter() - started < 0.5


def test_no_doi_or_isbn_carries_no_mismatch_warning() -> None:
    request = LiteratureUploadRequest(kind="report", title="Manual Title")
    warnings: list[UploadWarning] = []
    resolve_literature_submission(None, request, warnings_out=warnings)

    assert warnings == []


def test_mismatched_year_keeps_doi_year_and_warns(monkeypatch) -> None:
    _stub_doi_metadata(monkeypatch)

    request = LiteratureUploadRequest(
        doi="https://doi.org/10.1000/ABC",
        title="Canonical Title",
        year=1999,
    )
    warnings: list[UploadWarning] = []
    resolved = resolve_literature_submission(None, request, warnings_out=warnings)

    assert resolved.year == 2024
    year_warnings = [w for w in warnings if w.code == W_LITERATURE_YEAR_MISMATCH]
    assert len(year_warnings) == 1
    assert "1999" in year_warnings[0].message
    assert "2024" in year_warnings[0].message


def test_mismatched_isbn_title_keeps_isbn_title_and_warns(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_isbn_metadata",
        lambda isbn: {
            "Title": "Canonical Book",
            "Publisher": "Book Publisher",
            "Year": 1995,
        },
    )

    request = LiteratureUploadRequest(
        isbn="0-387-95452-X", title="A Totally Different Book"
    )
    warnings: list[UploadWarning] = []
    resolved = resolve_literature_submission(None, request, warnings_out=warnings)

    assert resolved.title == "Canonical Book"
    title_warnings = [w for w in warnings if w.code == W_LITERATURE_TITLE_MISMATCH]
    assert len(title_warnings) == 1


def test_no_warnings_out_means_no_comparison_is_attempted(monkeypatch) -> None:
    """Callers that pass no sink (the default) get the old, silent behavior."""

    _stub_doi_metadata(monkeypatch)

    request = LiteratureUploadRequest(
        doi="https://doi.org/10.1000/ABC", title="A Completely Different Paper"
    )
    resolved = resolve_literature_submission(None, request)
    assert resolved.title == "Canonical Title"


def test_resolve_or_create_literature_surfaces_mismatch_on_creation(
    db_conn, monkeypatch
) -> None:
    _stub_doi_metadata(monkeypatch)

    with Session(db_conn) as session:
        with session.begin():
            warnings: list[UploadWarning] = []
            literature = resolve_or_create_literature(
                session,
                LiteratureUploadRequest(
                    doi="https://doi.org/10.1000/XYZ",
                    title="A Completely Different Paper",
                ),
                warnings_out=warnings,
            )

            assert literature.title == "Canonical Title"
            assert any(
                w.code == W_LITERATURE_TITLE_MISMATCH for w in warnings
            )


def test_resolve_or_create_literature_reused_row_does_not_refetch_or_warn(
    db_conn, monkeypatch
) -> None:
    """Adopting an existing row never re-fetches metadata, so there is
    nothing to compare and no warning -- even though the depositor's title
    here disagrees with the title already stored on the existing row."""

    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata",
        lambda doi: (_ for _ in ()).throw(
            AssertionError("fetch_doi_metadata must not be called")
        ),
    )

    with Session(db_conn) as session:
        with session.begin():
            existing = Literature(
                kind="article",
                title="Existing Title",
                doi="10.1000/def",
            )
            session.add(existing)
            session.flush()

            warnings: list[UploadWarning] = []
            resolved = resolve_or_create_literature(
                session,
                LiteratureUploadRequest(
                    doi="DOI:10.1000/DEF", title="Some Other Title"
                ),
                warnings_out=warnings,
            )

            assert resolved.id == existing.id
            assert warnings == []


# ---------------------------------------------------------------------------
# Where the stored title came from (``title_source``)
# ---------------------------------------------------------------------------


def test_title_from_doi_metadata_is_recorded_as_resolved(monkeypatch) -> None:
    _stub_doi_metadata(monkeypatch)
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(doi="10.1000/abc", title="Typed Title")
    )
    assert resolved.title == "Canonical Title"
    assert resolved.title_source == LiteratureTitleSource.resolved_metadata


def test_title_from_isbn_metadata_is_recorded_as_resolved(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_isbn_metadata",
        lambda isbn: {"Title": "Canonical Book"},
    )
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(isbn="0-387-95452-X")
    )
    assert resolved.title_source == LiteratureTitleSource.resolved_metadata


def test_manual_title_is_recorded_as_depositor_supplied() -> None:
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(kind="report", title="Manual Title")
    )
    assert resolved.title_source == LiteratureTitleSource.depositor_supplied


def test_a_failed_lookup_leaves_the_typed_title_marked_depositor_supplied(
    monkeypatch,
) -> None:
    """The DOI was given but the registry returned nothing: the typed title
    must not pass as a resolved one."""
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata", lambda doi: None
    )
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(doi="10.1000/zzz", title="Typed Title")
    )
    assert resolved.title == "Typed Title"
    assert resolved.title_source == LiteratureTitleSource.depositor_supplied


def test_created_row_carries_the_source_and_a_later_match_never_rewrites_it(
    db_conn, monkeypatch
) -> None:
    """Identity rows are adopted as they stand. A row created from a typed
    title keeps ``depositor_supplied`` and its title even when the registry
    would now resolve one."""
    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata", lambda doi: None
    )
    with Session(db_conn) as session:
        with session.begin():
            first = resolve_or_create_literature(
                session, LiteratureUploadRequest(doi="10.1000/src", title="Typed Title")
            )
            assert first.title_source == LiteratureTitleSource.depositor_supplied

            _stub_doi_metadata(monkeypatch)  # the registry now answers
            second = resolve_or_create_literature(
                session, LiteratureUploadRequest(doi="10.1000/src")
            )
            assert second.id == first.id
            assert second.title == "Typed Title"
            assert second.title_source == LiteratureTitleSource.depositor_supplied


def test_crossref_returning_an_empty_title_list_is_treated_as_no_title(monkeypatch) -> None:
    """Crossref can answer ``"title": []``; must not raise IndexError. It
    means "no title", so the typed one stands and is marked as typed."""
    import requests

    from app.services import literature_metadata

    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"message": {"DOI": "10.1000/empty", "title": [], "issued": {"date-parts": [[2020]]}}}

    monkeypatch.setattr(requests, "get", lambda *a, **k: _Response())
    metadata = literature_metadata._fetch_doi_metadata_uncached("10.1000/empty")
    assert metadata is not None and metadata["title"] is None

    monkeypatch.setattr(
        "app.services.literature_resolution.fetch_doi_metadata", lambda doi: metadata
    )
    resolved = resolve_literature_submission(
        None, LiteratureUploadRequest(doi="10.1000/empty", title="Typed Title")
    )
    assert resolved.title == "Typed Title"
    assert resolved.title_source == LiteratureTitleSource.depositor_supplied


# --- trailing-punctuation stripping: linear, and the same answer as the regex it replaced ------------------


def _old_normalize_title_for_comparison(title: str) -> str:
    import html
    import re

    collapsed = re.sub(r"\s+", " ", html.unescape(title)).strip()
    return re.sub(r"[\s.,;:!?]+$", "", collapsed).casefold()


_TITLE_CASES = [
    "Methane",
    "Methane.",
    "Methane . , ; : ! ?",
    "Methane \t\n\r\x0b\x0c ..",
    "Methane\u00a0.\u2003,\u2028",
    "Methane\u3000\u2009!?",
    "A: B; C, D. E",
    "A: B; C, D. E:;",
    "  leading . and . interior ...  ",
    "Title &amp; more &amp;&amp;.",
    "Title &amp;",
    "...",
    " . ",
    "",
    "x",
    "a.b.c.",
    "What?!?! ",
    "Étude: sur l'énergie.",
]


@pytest.mark.parametrize("title", _TITLE_CASES, ids=repr)
def test_title_normalisation_agrees_with_the_regex_it_replaced(title: str) -> None:
    from app.services.literature_resolution import _normalize_title_for_comparison

    assert _normalize_title_for_comparison(title) == _old_normalize_title_for_comparison(title)


def test_title_normalisation_keeps_interior_punctuation_and_drops_only_the_tail() -> None:
    from app.services.literature_resolution import _normalize_title_for_comparison

    assert _normalize_title_for_comparison("A: B; C, D. E ...") == "a: b; c, d. e"


@pytest.mark.parametrize(
    "title",
    [
        "a" + "\t" * 50_000 + "b",
        "a" + " " * 50_000 + "b",
        "a" + "\t" * 50_000,
        "a" + ". " * 50_000,
        "a" + "\u00a0" * 50_000 + "b",
    ],
    ids=["tabs-between", "spaces-between", "trailing-tabs", "trailing-punctuation", "nbsp-between"],
)
def test_title_normalisation_is_fast_on_long_runs(title: str) -> None:
    import time

    from app.services.literature_resolution import _normalize_title_for_comparison

    started = time.perf_counter()
    _normalize_title_for_comparison(title)
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    "spelling",
    [
        "https://dx.doi.org/10.1000/ABC",
        "http://dx.doi.org/10.1000/abc",
        "HTTPS://DOI.ORG/10.1000/abc",
    ],
)
def test_a_doi_url_spelling_reuses_the_row_stored_under_the_bare_doi(db_conn, monkeypatch, spelling) -> None:
    monkeypatch.setattr("app.services.literature_resolution.fetch_doi_metadata", lambda doi: {"title": "A paper"})

    with Session(db_conn) as session:
        with session.begin():
            existing = resolve_or_create_literature(session, LiteratureUploadRequest(doi="10.1000/abc"))

            resolved = resolve_or_create_literature(session, LiteratureUploadRequest(doi=spelling))

            assert resolved.id == existing.id
            assert existing.doi == "10.1000/abc"


@pytest.mark.parametrize(
    "spelling",
    [
        "https://dx.doi.org/10.1000/DX1",
        "http://dx.doi.org/10.1000/dx1",
        "HTTPS://DOI.ORG/10.1000/dx1",
        "Doi:10.1000/dx1",
        " DOI: https://doi.org/10.1000/dx1",
    ],
)
def test_a_new_doi_is_stored_bare_and_fetched_by_the_bare_doi(db_conn, monkeypatch, spelling) -> None:
    import requests

    from app.services import literature_metadata

    urls: list[str] = []

    class _Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"message": {"DOI": "10.1000/dx1", "title": ["Fetched title"]}}

    def _get(url, *args, **kwargs):
        urls.append(url)
        return _Response()

    literature_metadata.clear_metadata_cache()
    monkeypatch.setattr(requests, "get", _get)

    with Session(db_conn) as session:
        with session.begin():
            row = resolve_or_create_literature(session, LiteratureUploadRequest(doi=spelling))

            assert row.doi == "10.1000/dx1"
            assert row.title == "Fetched title"
            assert urls == ["https://api.crossref.org/works/10.1000/dx1"]
            assert resolve_or_create_literature(session, LiteratureUploadRequest(doi="10.1000/dx1")).id == row.id
    literature_metadata.clear_metadata_cache()

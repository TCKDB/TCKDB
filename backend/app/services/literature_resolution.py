from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable

from sqlalchemy import ColumnElement, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.common import LiteratureKind, LiteratureTitleSource
from app.db.models.literature import Literature
from app.schemas.entities.literature import LiteratureCreate
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.literature_upload import LiteratureUploadRequest
from app.services.literature_metadata import (
    fetch_doi_metadata,
    fetch_isbn_metadata,
    normalize_doi,
    normalize_isbn,
)
from app.services.literature_title import normalize_title_markup
from app.services.provenance_warnings import (
    W_LITERATURE_TITLE_MISMATCH,
    W_LITERATURE_YEAR_MISMATCH,
)
from app.services.public_refs import literature_doi_public_ref

# ---------------------------------------------------------------------------
# Depositor-vs-fetched-metadata mismatch
# ---------------------------------------------------------------------------
#
# Which fields are compared, and why only these two
# ---------------------------------------------------------------------------
# ``title`` is the field that matters: it is the one piece of fetched
# metadata a depositor is guaranteed to have an independent opinion about
# (they read the paper), so a disagreement is strong evidence the DOI/ISBN
# names a different work than the one actually being cited. ``year`` is a
# cheap second check with the same property (a depositor who knows the
# paper usually knows the year) and essentially no false-positive surface
# once both sides are present integers.
#
# ``journal``/``pages`` are deliberately NOT compared. Both are
# formatting-heavy in a way title/year are not: "J. Phys. Chem. A" vs.
# "The Journal of Physical Chemistry A", "101-110" vs. "101-10" (Crossref
# sometimes drops a shared prefix) are disagreements about how the same
# fact is written, not about which paper is being cited. Warning on those
# would mostly fire on correctly-cited papers and train depositors to
# ignore this warning family. ``volume``/``issue``/``publisher``/``url``
# are not compared for the same reason (formatting/URL-shape noise) and
# because they carry less identifying signal than title/year in the first
# place.
#
# ISBN gets the identical treatment as DOI. It runs through the same
# ``_metadata_to_fields``/precedence code path below, the failure mode is
# the same (a mistyped or wrong-edition ISBN silently attaches someone
# else's book to this record), and singling it out for different handling
# would be a special case with no justification -- the comparison here
# only ever looks at the already-normalized ``metadata_fields`` dict, so
# there is no source-specific code to write.

_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_title_for_comparison(title: str) -> str:
    """Fold a title down to a comparison key.

    Deliberately a floor, not fuzzy matching: unescape HTML entities
    (Crossref titles carry literal ``&amp;`` etc.), casefold, collapse
    internal whitespace, and strip trailing punctuation. This absorbs the
    noise actually observed between a depositor's manually-typed title and
    Crossref's/isbnlib's rendering of the same title -- it does not
    attempt to reconcile different subtitle separators (":" vs. "-") or
    reorder words, since either of those could just as easily be masking a
    genuinely different work rather than a formatting difference.
    """

    unescaped = html.unescape(title)
    collapsed = _WHITESPACE_RE.sub(" ", unescaped).strip()
    # ``collapsed`` has only single spaces left (and no end spaces), so stripping " .,;:!?" is exactly what the
    # old ``[\s.,;:!?]+$`` did, in linear time: that regex was quadratic on a long run of whitespace, and the
    # title is depositor-supplied.
    stripped = collapsed.rstrip(" .,;:!?")
    return stripped.casefold()


# A tag (``<sub>``, ``</i>``, ``<jats:italic>``): a name, then anything but angle brackets. Linear on any input.
_MARKUP_RE = re.compile(r"</?[A-Za-z][^<>]*>")


def _title_comparison_key(title: str) -> str:
    """Fold a title to what two renderings of the same work share.

    Entities are unescaped, Unicode sub/superscripts folded to plain digits (NFKC) and JATS/HTML tags dropped.
    Whitespace is removed altogether because Crossref indents around ``<sub>`` ("N\\n  <sub>2</sub>\\n  H") where
    the depositor writes "N2H"; then case and trailing punctuation fold as in
    :func:`_normalize_title_for_comparison`. Only the comparison uses this, the stored title is untouched.
    """

    text = _MARKUP_RE.sub("", unicodedata.normalize("NFKC", html.unescape(title)))
    return "".join(_normalize_title_for_comparison(text).split())


def _resolve_literature_field_mismatches(
    request: LiteratureUploadRequest,
    metadata_fields: dict[str, object],
    *,
    field_prefix: str,
) -> list[UploadWarning]:
    """Warn where a depositor-supplied field disagrees with fetched metadata.

    Never changes what is stored -- ``resolve_literature_submission``'s
    existing ``fetched or declared`` precedence is untouched. This only
    decides whether a disagreement between the two is worth telling the
    depositor about.

    :param field_prefix: Dot-path prefix naming *and including* this
        literature fragment's own field, e.g. ``"literature."`` for a
        top-level ``request.literature``, or
        ``"species['ch4'].source_literature."`` for a nested ref. Callers
        default to ``"literature."`` (see ``resolve_literature_submission``)
        since that is the field name on the overwhelming majority of
        requests that embed one.
    """

    warnings: list[UploadWarning] = []

    fetched_title = metadata_fields.get("title")
    if (
        request.title is not None
        and isinstance(fetched_title, str)
        and _title_comparison_key(request.title) != _title_comparison_key(fetched_title)
    ):
        warnings.append(
            UploadWarning.from_code(
                field=f"{field_prefix}title",
                code=W_LITERATURE_TITLE_MISMATCH,
                context={
                    "fetched_title": fetched_title,
                    "depositor_supplied": {"supplied_title": request.title},
                },
            )
        )

    fetched_year = metadata_fields.get("year")
    if (
        request.year is not None
        and isinstance(fetched_year, int)
        and request.year != fetched_year
    ):
        warnings.append(
            UploadWarning.from_code(
                field=f"{field_prefix}year",
                code=W_LITERATURE_YEAR_MISMATCH,
                context={"supplied_year": request.year, "fetched_year": fetched_year},
            )
        )

    return warnings


def _kind_from_identifiers(
    request: LiteratureUploadRequest,
    *,
    normalized_doi: str | None,
    normalized_isbn: str | None,
) -> LiteratureKind:
    if request.kind is not None:
        return request.kind
    if normalized_isbn is not None:
        return LiteratureKind.book
    if normalized_doi is not None:
        return LiteratureKind.article
    raise ValueError(
        "Unable to infer literature kind without DOI, ISBN, or explicit kind"
    )


def _registry_title(value: object) -> object:
    """The registry's title as it is stored: allow-listed markup kept, formatting whitespace removed."""

    if not isinstance(value, str):
        return value
    return normalize_title_markup(value) or None


def _metadata_to_fields(
    metadata: dict[str, object], *, source: str
) -> dict[str, object]:
    if source == "doi":
        return {
            "title": _registry_title(metadata.get("title")),
            "journal": (
                (metadata.get("container-title") or [None])[0]
                if isinstance(metadata.get("container-title"), list)
                else metadata.get("container-title")
            ),
            "year": metadata.get("issued"),
            "volume": metadata.get("volume"),
            "issue": metadata.get("issue"),
            "pages": metadata.get("page"),
            "publisher": metadata.get("publisher"),
            "url": metadata.get("URL"),
        }

    return {
        "title": _registry_title(metadata.get("Title")),
        "publisher": metadata.get("Publisher"),
        "year": metadata.get("Year"),
    }


def resolve_literature_submission(
    session: Session,
    request: LiteratureUploadRequest,
    *,
    warnings_out: list[UploadWarning] | None = None,
    field_prefix: str = "literature.",
) -> LiteratureCreate:
    """Resolve a workflow literature submission into a canonical create schema.

    :param session: Active SQLAlchemy session.
    :param request: Workflow-facing literature submission payload.
    :param warnings_out: Optional sink for non-blocking warnings — currently
        a depositor-supplied ``title``/``year`` that disagrees with the
        metadata fetched from a supplied DOI/ISBN (see
        ``_resolve_literature_field_mismatches``). The fetched value is
        always what gets stored; this only reports the disagreement.
        ``None`` (the default) means the caller does not want these
        warnings surfaced -- unresolved callers do not need updating.
    :param field_prefix: Dot-path prefix naming *and including* this
        literature fragment's own field on the enclosing request, for
        ``warnings_out`` entries. Defaults to ``"literature."``, the field
        name on the overwhelming majority of requests that embed a
        literature fragment; a caller whose field is named differently
        (e.g. ``source_literature``) or nested (e.g. a bundle's
        ``species['ch4'].literature``) passes its own dot-path.
    :returns: Canonical ``LiteratureCreate`` schema.
    :raises ValueError: If ISBN normalization fails or manual submission lacks required fields.
    """

    normalized_doi = normalize_doi(request.doi)
    normalized_isbn = normalize_isbn(request.isbn) if request.isbn is not None else None

    if request.isbn is not None and normalized_isbn is None:
        raise ValueError("Invalid ISBN")

    metadata_fields: dict[str, object] = {}
    if normalized_doi is not None:
        metadata_fields = _metadata_to_fields(
            fetch_doi_metadata(normalized_doi) or {}, source="doi"
        )
    elif normalized_isbn is not None:
        metadata_fields = _metadata_to_fields(
            fetch_isbn_metadata(normalized_isbn) or {},
            source="isbn",
        )

    if warnings_out is not None and (
        normalized_doi is not None or normalized_isbn is not None
    ):
        warnings_out.extend(
            _resolve_literature_field_mismatches(
                request, metadata_fields, field_prefix=field_prefix
            )
        )

    kind = _kind_from_identifiers(
        request,
        normalized_doi=normalized_doi,
        normalized_isbn=normalized_isbn,
    )

    fetched_title = metadata_fields.get("title")
    title = fetched_title or request.title
    if title is None:
        raise ValueError("Resolved literature submission still requires a title")
    # Recorded from what actually happened: a title is "resolved" only when
    # the registry lookup returned one; otherwise it is the depositor's text.
    title_source = (
        LiteratureTitleSource.resolved_metadata
        if fetched_title
        else LiteratureTitleSource.depositor_supplied
    )

    return LiteratureCreate(
        kind=kind,
        title=title,
        title_source=title_source,
        journal=metadata_fields.get("journal") or request.journal,
        year=metadata_fields.get("year") or request.year,
        volume=metadata_fields.get("volume") or request.volume,
        issue=metadata_fields.get("issue") or request.issue,
        pages=metadata_fields.get("pages") or request.pages,
        doi=normalized_doi,
        isbn=normalized_isbn,
        url=metadata_fields.get("url") or request.url,
        publisher=metadata_fields.get("publisher") or request.publisher,
        institution=request.institution,
    )


def literature_doi_clause(normalized_doi: str) -> ColumnElement[bool]:
    """Match the literature row whose public ref equals the one *normalized_doi* would be given."""

    ref = literature_doi_public_ref(normalized_doi)
    return Literature.public_ref == ref if ref is not None else Literature.doi == normalized_doi


def find_literature_by_doi(session: Session, normalized_doi: str) -> Literature | None:
    """Return the literature row a deposit citing *normalized_doi* would collide with on its public ref."""

    return session.scalar(select(Literature).where(literature_doi_clause(normalized_doi)))


def _select_existing_literature(
    session: Session,
    *,
    normalized_doi: str | None,
    normalized_isbn: str | None,
) -> Literature | None:
    """Look up an existing citation by normalized DOI, then normalized ISBN.

    Shared by the pre-insert check and the concurrent-insert recovery so both
    answer "is this citation already here?" the same way.

    :raises ValueError: If the DOI and ISBN resolve to two different rows.
    """
    existing_by_doi = None
    if normalized_doi is not None:
        existing_by_doi = find_literature_by_doi(session, normalized_doi)

    existing_by_isbn = None
    if normalized_isbn is not None:
        existing_by_isbn = session.scalar(
            select(Literature).where(Literature.isbn == normalized_isbn)
        )

    if (
        existing_by_doi is not None
        and existing_by_isbn is not None
        and existing_by_doi.id != existing_by_isbn.id
    ):
        raise ValueError("DOI and ISBN resolve to different existing literature rows")

    return existing_by_doi or existing_by_isbn


def prefetch_literature_metadata(
    session: Session,
    requests: Iterable[LiteratureUploadRequest],
) -> None:
    """Warm the metadata cache for every reference that would be created.

    Makes exactly the lookups :func:`resolve_or_create_literature` would
    make -- DOI first, else ISBN, and only for a reference not already
    held -- ahead of time, so a caller about to take row locks (the bundle
    dry run's rehearsal) does not make them while holding those locks.
    The lookups are cached in :mod:`app.services.literature_metadata`, so
    the later call answers from the cache -- or, for a lookup that failed inside the caller's
    ``literature_metadata.failure_scope``, from that scope's memory of the
    failure, so the failed request is not repeated under those locks. Never raises for an identifier it
    cannot use; the real resolution reports that.
    """
    for request in requests:
        normalized_doi = normalize_doi(request.doi)
        normalized_isbn = normalize_isbn(request.isbn) if request.isbn is not None else None
        if normalized_doi is None and normalized_isbn is None:
            continue
        try:
            existing = _select_existing_literature(
                session,
                normalized_doi=normalized_doi,
                normalized_isbn=normalized_isbn,
            )
        except ValueError:
            continue
        if existing is not None:
            continue
        if normalized_doi is not None:
            fetch_doi_metadata(normalized_doi)
        else:
            fetch_isbn_metadata(normalized_isbn)


def resolve_or_create_literature(
    session: Session,
    request: LiteratureUploadRequest,
    *,
    warnings_out: list[UploadWarning] | None = None,
    field_prefix: str = "literature.",
) -> Literature:
    """Resolve or create a literature row from workflow submission data.

    Idempotent across transactions as well as within one: a concurrent upload
    that creates the same citation first is adopted rather than collided with.

    :param session: Active SQLAlchemy session.
    :param request: Workflow-facing literature submission payload.
    :param warnings_out: Optional sink for non-blocking warnings (see
        ``resolve_literature_submission``). Only populated on the
        first-creation path -- adopting an already-existing row (matched
        by DOI/ISBN) does not re-fetch metadata, so there is nothing new
        to compare against.
    :param field_prefix: Dot-path prefix for ``warnings_out`` entries.
    :returns: Existing or newly created ``Literature`` row.
    :raises ValueError: If identifier normalization or literature resolution fails.
    """

    normalized_doi = normalize_doi(request.doi)
    normalized_isbn = normalize_isbn(request.isbn) if request.isbn is not None else None

    existing = _select_existing_literature(
        session,
        normalized_doi=normalized_doi,
        normalized_isbn=normalized_isbn,
    )
    if existing is not None:
        # Literature is an identity table: an existing row is adopted as it
        # stands. Its title and ``title_source`` are never rewritten, even when
        # the stored title was typed and the registry would now resolve one --
        # that would silently change a row other records already cite.
        return existing

    literature_create = resolve_literature_submission(
        session, request, warnings_out=warnings_out, field_prefix=field_prefix
    )

    def _build() -> Literature:
        return Literature(
            kind=literature_create.kind,
            title=literature_create.title,
            title_source=literature_create.title_source,
            journal=literature_create.journal,
            year=literature_create.year,
            volume=literature_create.volume,
            issue=literature_create.issue,
            pages=literature_create.pages,
            doi=literature_create.doi,
            isbn=literature_create.isbn,
            url=(
                str(literature_create.url)
                if literature_create.url is not None
                else None
            ),
            publisher=literature_create.publisher,
            institution=literature_create.institution,
        )

    # Check-then-insert against the normalized DOI/ISBN uniqueness indexes
    # (``ix_literature_doi_normalized`` / ``ix_literature_isbn_normalized``).
    # Two contributors citing the same paper at the same time both read
    # ``None`` above, and the loser's violation would abort a transaction that
    # already holds its entire upload — literature is resolved *during*
    # deposit, so the collateral is scientific records, not a citation.
    #
    # Every sibling resolver (species, reaction, geometry, software,
    # calculation, energy-correction) already wraps its identity insert this
    # way; this one was the exception. Losing the race is not a conflict: the
    # winner's row is the same citation this call was about to create, so the
    # loser adopts it, exactly as it would have done had it arrived a moment
    # later.
    try:
        with session.begin_nested():
            literature = _build()
            session.add(literature)
            session.flush()
    except IntegrityError:
        existing = _select_existing_literature(
            session,
            normalized_doi=normalized_doi,
            normalized_isbn=normalized_isbn,
        )
        if existing is None:
            # Not the identity race — a genuinely broken row. Let it out.
            raise
        return existing
    return literature

"""A literature title is stored as the registry sent it and tidied on every read that serialises it."""

from __future__ import annotations

import pytest

from app.db.models.common import LiteratureKind, LiteratureTitleSource
from app.db.models.literature import Literature
from app.schemas.entities.literature import LiteratureRead
from app.schemas.reads.scientific_common import LiteratureSummary
from app.schemas.reads.scientific_literature import LiteratureCoreBlock
from app.schemas.reads.scientific_method_catalogue import CatalogueCitation

RAW = "Kinetics of the N\n   <sub>2</sub>\n   H\n   <sub>3</sub>\n   radical"
TIDY = "Kinetics of the N<sub>2</sub>H<sub>3</sub> radical"


def test_the_detail_read_serves_the_tidied_title_and_the_row_keeps_the_raw_one(client, db_session) -> None:
    lit = Literature(
        kind=LiteratureKind.article,
        title=RAW,
        doi="10.9999/tidy.read",
        title_source=LiteratureTitleSource.resolved_metadata,
    )
    db_session.add(lit)
    db_session.flush()

    body = client.get(f"/api/v1/scientific/literature/{lit.public_ref}").json()

    assert body["record"]["literature"]["title"] == TIDY
    db_session.refresh(lit)
    assert lit.title == RAW


@pytest.mark.parametrize("source", [LiteratureTitleSource.depositor_supplied, None])
def test_a_title_the_registry_did_not_supply_is_served_exactly_as_stored(client, db_session, source) -> None:
    typed = "Typed\n  <sub>2</sub>\n  H   <script>x</script>"
    lit = Literature(kind=LiteratureKind.article, title=typed, doi="10.9999/typed.read", title_source=source)
    db_session.add(lit)
    db_session.flush()

    body = client.get(f"/api/v1/scientific/literature/{lit.public_ref}").json()

    assert body["record"]["literature"]["title"] == typed
    assert body["record"]["literature"]["title_source"] == (source.value if source else None)
    assert body["record"]["identifiers"]["doi"] is None


def test_the_summary_read_tidies_a_registry_title_only() -> None:
    def row(source):
        r = Literature(kind=LiteratureKind.article, title=RAW, year=2025, public_ref="lit_x", title_source=source)
        r.id = 1
        return r

    assert LiteratureSummary.from_row(row(LiteratureTitleSource.resolved_metadata)).title == TIDY
    assert LiteratureSummary.from_row(row(LiteratureTitleSource.depositor_supplied)).title == RAW
    assert LiteratureSummary.from_row(row(None)).title == RAW
    assert LiteratureSummary(id=1, literature_ref="lit_x", title=None, title_source=LiteratureTitleSource.resolved_metadata).title is None


def test_the_core_block_tidies_a_registry_title_only() -> None:
    def block(source):
        return LiteratureCoreBlock(literature_ref="lit_x", kind=LiteratureKind.article, title=RAW, title_source=source)

    assert block(LiteratureTitleSource.resolved_metadata).title == TIDY
    assert block(LiteratureTitleSource.depositor_supplied).title == RAW
    assert block(None).title == RAW


def test_a_catalogue_citation_tidies_a_registry_title_only() -> None:
    def cite(source):
        return CatalogueCitation(literature_ref="lit_x", role="original", position=1, title=RAW, title_source=source)

    assert cite(LiteratureTitleSource.resolved_metadata).title == TIDY
    assert cite(LiteratureTitleSource.depositor_supplied).title == RAW
    assert cite(None).title == RAW


@pytest.mark.parametrize(
    ("source", "expected"),
    [(LiteratureTitleSource.resolved_metadata, TIDY), (LiteratureTitleSource.depositor_supplied, RAW), (None, RAW)],
)
def test_the_entity_read_tidies_a_registry_title_only(db_session, source, expected) -> None:
    lit = Literature(kind=LiteratureKind.article, title=RAW, doi=f"10.9999/entity.{source}", title_source=source)
    db_session.add(lit)
    db_session.flush()
    assert LiteratureRead.model_validate(lit).title == expected


@pytest.mark.parametrize("schema", [LiteratureSummary, LiteratureCoreBlock, CatalogueCitation, LiteratureRead])
def test_the_json_schema_of_a_title_field_is_a_plain_string(schema) -> None:
    prop = schema.model_json_schema()["properties"]["title"]
    assert "format" not in prop and "pattern" not in prop

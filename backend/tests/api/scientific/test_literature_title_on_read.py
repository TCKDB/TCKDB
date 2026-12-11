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


def test_a_depositor_typed_title_is_tidied_the_same_and_its_source_is_still_served(client, db_session) -> None:
    lit = Literature(
        kind=LiteratureKind.article,
        title="Typed\n  <script>x</script>",
        doi="10.9999/typed.read",
        title_source=LiteratureTitleSource.depositor_supplied,
    )
    db_session.add(lit)
    db_session.flush()

    body = client.get(f"/api/v1/scientific/literature/{lit.public_ref}").json()

    assert body["record"]["literature"]["title"] == "Typed <script>x</script>"
    assert body["record"]["literature"]["title_source"] == "depositor_supplied"
    assert body["record"]["identifiers"]["doi"] is None


def test_the_summary_read_tidies_the_title() -> None:
    row = Literature(
        kind=LiteratureKind.article, title=RAW, year=2025, public_ref="lit_x", title_source=LiteratureTitleSource.resolved_metadata
    )
    row.id = 1
    assert LiteratureSummary.from_row(row).title == TIDY
    assert LiteratureSummary(id=1, literature_ref="lit_x", title=None).title is None


def test_the_core_block_tidies_the_title() -> None:
    assert LiteratureCoreBlock(literature_ref="lit_x", kind=LiteratureKind.article, title=RAW).title == TIDY


def test_a_catalogue_citation_tidies_the_title() -> None:
    assert CatalogueCitation(literature_ref="lit_x", role="original", position=1, title=RAW).title == TIDY


def test_the_entity_read_tidies_the_title(db_session) -> None:
    lit = Literature(kind=LiteratureKind.article, title=RAW, doi="10.9999/entity.read")
    db_session.add(lit)
    db_session.flush()
    assert LiteratureRead.model_validate(lit).title == TIDY


@pytest.mark.parametrize("schema", [LiteratureSummary, LiteratureCoreBlock, CatalogueCitation, LiteratureRead])
def test_the_json_schema_of_a_title_field_is_a_plain_string(schema) -> None:
    prop = schema.model_json_schema()["properties"]["title"]
    assert "format" not in prop and "pattern" not in prop

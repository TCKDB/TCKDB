"""Every pointer the schema can show to an identity record is declared.

``identity_records_in_use`` only sees the referencing columns it is told about.
A new foreign key to a species entry, reaction entry, ... or a new ``(record
type, record id)`` pair that is in no list would let a submission's rejection
move a record the new table still uses. Pointers the metadata cannot show (an
id inside JSON) are outside this check.
"""

from __future__ import annotations

import app.db.models  # noqa: F401  (registers every table)
from app.db.base import Base
from app.db.models.common import SubmissionRecordType
from app.services.identity_dependents import (
    IDENTITY_ATTRIBUTE_COLUMNS,
    IDENTITY_RECORD_TYPES,
    IDENTITY_REFERENCES,
    TYPED_POINTER_ANNOTATIONS,
    TYPED_POINTER_USES,
)
from app.services.record_models import RECORD_MODELS

_Column = tuple[str, str]


def _foreign_keys_to_identity_tables() -> dict[SubmissionRecordType, set[_Column]]:
    by_table = {RECORD_MODELS[record_type].__tablename__: record_type for record_type in IDENTITY_RECORD_TYPES}
    found: dict[SubmissionRecordType, set[_Column]] = {record_type: set() for record_type in IDENTITY_RECORD_TYPES}
    for table in Base.metadata.tables.values():
        for foreign_key in table.foreign_keys:
            record_type = by_table.get(foreign_key.column.table.name)
            if record_type is not None:
                found[record_type].add((table.name, foreign_key.parent.name))
    return found


def _declared_uses() -> dict[SubmissionRecordType, set[_Column]]:
    return {
        record_type: {(reference.table, reference.column) for reference in references}
        for record_type, references in IDENTITY_REFERENCES.items()
    }


def _undeclared(
    found: dict[SubmissionRecordType, set[_Column]],
    uses: dict[SubmissionRecordType, set[_Column]],
    attributes: frozenset[_Column],
) -> set[_Column]:
    return {
        column
        for record_type, columns in found.items()
        for column in columns
        if column not in uses.get(record_type, set()) and column not in attributes
    }


def test_every_identity_type_has_a_reference_list():
    assert set(IDENTITY_REFERENCES) == set(IDENTITY_RECORD_TYPES)
    assert IDENTITY_RECORD_TYPES <= set(RECORD_MODELS)


def test_every_foreign_key_to_an_identity_table_is_declared():
    found = _foreign_keys_to_identity_tables()
    assert all(found.values()), "the metadata scan found no foreign key for some identity type"

    assert _undeclared(found, _declared_uses(), IDENTITY_ATTRIBUTE_COLUMNS) == set()


def test_the_scan_reports_a_foreign_key_missing_from_both_lists():
    found = _foreign_keys_to_identity_tables()
    uses = _declared_uses()
    uses[SubmissionRecordType.species_entry].discard(("thermo", "species_entry_id"))

    assert _undeclared(found, uses, IDENTITY_ATTRIBUTE_COLUMNS) == {("thermo", "species_entry_id")}
    assert _undeclared(found, _declared_uses(), IDENTITY_ATTRIBUTE_COLUMNS - {("species_name", "species_id")}) == {
        ("species_name", "species_id")
    }


def test_no_column_is_declared_twice_or_declared_without_a_foreign_key():
    found = _foreign_keys_to_identity_tables()
    uses = _declared_uses()
    every_found = set().union(*found.values())

    for record_type, columns in uses.items():
        assert columns <= found[record_type], (record_type, columns - found[record_type])
        assert len(columns) == len(IDENTITY_REFERENCES[record_type])
    assert IDENTITY_ATTRIBUTE_COLUMNS <= every_found, IDENTITY_ATTRIBUTE_COLUMNS - every_found
    # ``reaction_atom_map`` and friends reference two identity tables from two
    # columns; one column is never both a use and an attribute.
    assert not IDENTITY_ATTRIBUTE_COLUMNS & set().union(*uses.values())


def _key_of(column) -> _Column:
    """The key a foreign-key column holds, followed through composite keys to its origin."""
    while column.foreign_keys:
        (column,) = {foreign_key.column for foreign_key in column.foreign_keys}
    return column.table.name, column.name


def test_every_reference_names_columns_that_exist_and_an_owner_that_is_a_record_type():
    tables = Base.metadata.tables
    for references in IDENTITY_REFERENCES.values():
        for reference in references:
            assert reference.owner_type in RECORD_MODELS
            owner_table = RECORD_MODELS[reference.owner_type].__tablename__
            if reference.through is None:
                column = tables[reference.table].c[reference.owner_column]
                if reference.owner_column == "id":
                    assert reference.table == owner_table, reference
                    continue
            else:
                local_column, parent, parent_owner_column = reference.through
                assert {fk.column.table.name for fk in tables[reference.table].c[local_column].foreign_keys} == {parent}
                column = tables[parent].c[parent_owner_column]
            assert _key_of(column) == (owner_table, "id"), reference


def _record_type_columns() -> set[_Column]:
    """Every column typed with the record-type enum: one half of a typed pointer."""
    return {
        (table.name, column.name)
        for table in Base.metadata.tables.values()
        for column in table.columns
        if getattr(column.type, "enum_class", None) is SubmissionRecordType
    }


def test_every_typed_pointer_is_declared_as_a_use_or_an_annotation():
    found = _record_type_columns()
    assert ("release_selection", "subject_type") in found
    declared = {(table, type_column) for table, type_column, _ in TYPED_POINTER_USES | TYPED_POINTER_ANNOTATIONS}

    assert found - declared == set()
    assert declared - found == set()
    assert len(declared) == len(TYPED_POINTER_USES) + len(TYPED_POINTER_ANNOTATIONS)


def test_every_declared_typed_pointer_names_an_id_column_without_a_foreign_key():
    tables = Base.metadata.tables
    for table, _type_column, id_column in TYPED_POINTER_USES | TYPED_POINTER_ANNOTATIONS:
        if id_column is not None:
            assert not tables[table].c[id_column].foreign_keys, (table, id_column)
    assert all(id_column is not None for _, _, id_column in TYPED_POINTER_USES)

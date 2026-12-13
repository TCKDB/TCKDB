"""The catalogue's standard names for the method and basis a level of theory stores.

A level fragment carries ``method`` and ``basis`` as deposited and, beside them, ``method_name`` and ``basis_name``:
the ``short_name`` of the catalogue entry that the stored spelling's identity key names, ``None`` when no entry does.
The names come from the ``method_catalogue_key`` and ``basis_set_catalogue_key`` tables, so they equal the short name
the catalogue pages serve.

The method is looked up by the identity key of its whole stored spelling, so a spelling with a dispersion folded in
(``b3lyp-d3bj``) has no name unless an entry names that exact spelling. A dispersion correction is never a method name.

One pair of statements per session loads both lookups; the session of a request lives one request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.chemistry.basis_set_names import basis_identity_key
from app.chemistry.method_names import method_identity_key
from app.db.models.common import CatalogueMethodKind
from app.db.models.method_catalogue import (
    BasisSetCatalogue,
    BasisSetCatalogueKey,
    MethodCatalogue,
    MethodCatalogueKey,
)

CATALOGUE_NAMES_KEY = "catalogue_names"


@dataclass(frozen=True)
class CatalogueNames:
    """Identity key -> short name, for the method entries and the basis-set entries."""

    methods: Mapping[str, str]
    basis_sets: Mapping[str, str]

    def method_name(self, method: str | None) -> str | None:
        """The short name of the method entry that names ``method``, or ``None``."""
        if not method:
            return None
        return self.methods.get(method_identity_key(method))

    def basis_name(self, basis: str | None) -> str | None:
        """The short name of the basis-set entry that names ``basis``, or ``None`` when there is none."""
        key = basis_identity_key(basis)
        return None if key is None else self.basis_sets.get(key)


def catalogue_names(session: Session) -> CatalogueNames:
    """The names lookup for ``session``, loaded on first use."""
    cached = session.info.get(CATALOGUE_NAMES_KEY)
    if cached is not None:
        return cached
    methods = dict(
        session.execute(
            select(MethodCatalogueKey.key, MethodCatalogue.short_name)
            .join(MethodCatalogue, MethodCatalogue.id == MethodCatalogueKey.method_catalogue_id)
            .where(MethodCatalogue.kind == CatalogueMethodKind.method)
        ).tuples().all()
    )
    basis_sets = dict(
        session.execute(
            select(BasisSetCatalogueKey.key, BasisSetCatalogue.short_name).join(
                BasisSetCatalogue, BasisSetCatalogue.id == BasisSetCatalogueKey.basis_set_catalogue_id
            )
        ).tuples().all()
    )
    names = CatalogueNames(methods=methods, basis_sets=basis_sets)
    session.info[CATALOGUE_NAMES_KEY] = names
    return names

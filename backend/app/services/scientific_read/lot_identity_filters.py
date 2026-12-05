"""Level-of-theory method and basis filters, compared by identity key.

``level_of_theory`` stores the method, basis, dispersion and solvent names
verbatim, and its ``lot_hash`` is taken over their identity keys
(:func:`~app.chemistry.method_names.method_identity_key`,
:func:`~app.chemistry.basis_set_names.basis_identity_key`,
:func:`~app.chemistry.lot_component_names.component_identity_key`). A search that
compared the stored spelling instead answered a question the database no
longer asks: ``?method=wb97xd&basis=def2-tzvp`` found nothing against a row
stored as ``wb97xd`` / ``def2tzvp``, though identity treats both as one level.

These helpers build the predicate every ``method=`` / ``basis=`` filter uses.
The requested value is keyed in Python; the stored column is keyed in SQL by
the same rules, so a row matches exactly when its identity key equals the
request's. The stored spelling is never rewritten, and reads still show it.

There is no index on the key expression: ``level_of_theory`` is one row per
distinct level (thousands at the most), and the filter is always applied
beside far more selective predicates.
"""

from __future__ import annotations

from sqlalchemy import and_, case, false, func, literal, or_, select, true
from sqlalchemy.sql.elements import ColumnElement

from app.chemistry.basis_set_names import HYPHEN_RULES, basis_identity_key
from app.chemistry.dispersion_names import (
    DISPERSION_RULES,
    FOLDED_PATTERN,
    dispersion_identity_key,
    level_identity_keys,
)
from app.chemistry.lot_component_names import component_identity_key
from app.chemistry.method_families import (
    CLASSIFICATION_NAME,
    CLASSIFICATIONS,
    DISPERSION_STRIP_PATTERN,
    SPIN_PREFIXES,
    SUFFIX_STEM_OVERRIDES,
    SUFFIXED_KEYS,
    MethodClassFilter,
)
from app.chemistry.method_names import MRCI_NAME_KEYS, NAME_ALIASES, SUFFIX_RULES
from app.db.models.level_of_theory import LevelOfTheory

#: Edge whitespace, stripped in SQL to mirror ``str.strip`` in Python.
#:
#: Known divergences between the SQL key and the Python key. No real method
#: or basis name is affected, but they are not all harmless misses: a divergence
#: can also match spuriously. A stored name with a capital I with a dot above
#: is keyed in SQL to a plain ``i`` (so it matches a request spelled with ``i``),
#: and a stored double capital sigma matches the request of two small sigmas,
#: where Python's key would treat them as different.
#:
#: * Whitespace. ``LevelOfTheoryRef`` strips values on the wire, so every row
#:   written through the API has none at its edges and the two agree. Rows that
#:   bypass it (archive restore, ``seed_scientific_demo_data.py``) may not, and
#:   Python's ``strip`` removes some characters (NBSP, U+2003, U+3000, U+0085,
#:   U+001C..U+001F) that Postgres ``\s`` may not.
#: * Case. ``lower`` in Postgres follows the database's ctype (the Pi reports
#:   ``server_encoding`` UTF8); Python's follows Unicode. They differ on a few
#:   characters, such as ``I`` with a dot above and Greek final sigma.
_EDGE_WHITESPACE = r"^\s+|\s+$"


def _stripped_lower(column: ColumnElement) -> ColumnElement[str]:
    return func.lower(func.regexp_replace(column, _EDGE_WHITESPACE, "", "g"))


def _name_aliased(key: ColumnElement[str]) -> ColumnElement[str]:
    """Whole-name aliases, decided on the stripped, lower-cased name."""
    # One ``CASE key WHEN ...``: the key expression is written twice however many aliases there are.
    return case({alias.alias: alias.canonical for alias in NAME_ALIASES}, value=key, else_=key)


def method_key_sql(column: ColumnElement) -> ColumnElement[str]:
    """SQL twin of :func:`method_identity_key` over a stored method column.

    The curated aliases come from the same tables the Python key reads
    (``NAME_ALIASES`` and ``SUFFIX_RULES``), so the two cannot list different
    aliases. This is the method *alone*: the key a level of theory is hashed
    under also moves a folded dispersion out, see
    :func:`level_keys_sql`.
    """
    key = _stripped_lower(column)
    # Whitespace is not significant inside a multireference CI name, as in the Python key.
    compact = func.regexp_replace(key, r"\s+", "", "g")
    key = case((compact.in_(sorted(MRCI_NAME_KEYS)), compact), else_=key)
    for pattern, replacement in SUFFIX_RULES:
        key = func.regexp_replace(key, pattern, replacement)
    # A whole-name alias is decided on the stripped name; no suffix rule
    # touches a name alias's spelling, so applying the suffix rules first
    # cannot change which one matches.
    return _name_aliased(key)


def component_key_sql(column: ColumnElement) -> ColumnElement[str | None]:
    """SQL twin of :func:`component_identity_key` over a stored text column.

    ``NULLIF`` makes a blank name key to ``NULL``, as the Python key does.
    """
    return func.nullif(_stripped_lower(column), "")


def dispersion_key_sql(column: ColumnElement) -> ColumnElement[str | None]:
    """SQL twin of :func:`dispersion_identity_key` over a stored dispersion column.

    Built from the same ``DISPERSION_RULES`` the Python key uses.
    """
    key = component_key_sql(column)
    for pattern, replacement in DISPERSION_RULES:
        key = func.regexp_replace(key, pattern, replacement)
    return key


def level_keys_sql(
    method_column: ColumnElement, dispersion_column: ColumnElement
) -> tuple[ColumnElement[str], ColumnElement[str | None]]:
    """SQL twin of :func:`level_identity_keys`: ``(method key, dispersion key)``.

    A recognised dispersion folded into the method moves into the dispersion
    key, under the same pattern (``FOLDED_PATTERN``) and the same condition
    as the Python key: the column is blank or states that same dispersion.
    """
    method = method_key_sql(method_column)
    dispersion = dispersion_key_sql(dispersion_column)
    folds = and_(
        method.op("~")(FOLDED_PATTERN),
        or_(
            dispersion.is_(None),
            dispersion == func.regexp_replace(method, FOLDED_PATTERN, "\\2"),
        ),
    )
    stem = _name_aliased(func.regexp_replace(method, FOLDED_PATTERN, "\\1"))
    suffix = func.regexp_replace(method, FOLDED_PATTERN, "\\2")
    return case((folds, stem), else_=method), case((folds, suffix), else_=dispersion)


def basis_key_sql(column: ColumnElement) -> ColumnElement[str | None]:
    """SQL twin of :func:`basis_identity_key` over a stored basis column.

    Built from the same ``HYPHEN_RULES`` patterns the Python key uses, so the
    two cannot list different rules. ``NULLIF`` makes a blank name key to
    ``NULL``, as ``basis_identity_key`` returns ``None`` for one.
    """
    key = _stripped_lower(column)
    for pattern, replacement, _family in HYPHEN_RULES:
        key = func.regexp_replace(key, pattern.pattern, replacement, "g")
    return func.nullif(key, "")


def method_matches(value: str) -> ColumnElement[bool]:
    """``LevelOfTheory.method`` names the same method as ``value``, up to case and aliases.

    The comparison is on the level's identity key: a stored
    ``b3lyp-d3bj`` has method key ``b3lyp``, as ``b3lyp`` with
    ``dispersion=d3bj`` does. A request that folds a dispersion in
    (``b3lyp-d3bj``) also requires the level to have it.
    """
    want_method, want_dispersion = level_identity_keys(value, None)
    method, dispersion = level_keys_sql(LevelOfTheory.method, LevelOfTheory.dispersion)
    condition = method == literal(want_method)
    if want_dispersion is not None:
        condition = and_(condition, dispersion == literal(want_dispersion))
    return condition


def basis_matches(value: str) -> ColumnElement[bool]:
    """``LevelOfTheory.basis`` names the same basis set as ``value``, by key.

    A blank ``value`` has no key and matches nothing, as it matched nothing
    when the comparison was on the spelling.
    """
    key = basis_identity_key(value)
    if key is None:
        return false()
    return basis_key_sql(LevelOfTheory.basis) == literal(key)


def _layer(source, **columns: ColumnElement):
    """One fenced derived table of ``columns``, correlated to the enclosing query.

    ``OFFSET 0`` stops Postgres pulling the layer up into its parent, so each layer's expression is planned once and
    the next layer reads it by column. Without the fence every reference to a column is a full copy of the expression
    that computed it, and the stem key below compiled to a 7 MB statement that took seconds to plan per request.
    """
    stmt = select(*[expr.label(name) for name, expr in columns.items()])
    if source is not None:
        stmt = stmt.select_from(source).correlate_except(source)
    else:
        stmt = stmt.correlate_except(None)
    return stmt.offset(0).subquery()


def _stem_layer(column: ColumnElement):
    """The last fenced layer of the stem key: a derived table with one column, ``stem``. See :func:`method_stem_key_sql`."""
    known = sorted(CLASSIFICATIONS.get(CLASSIFICATION_NAME))
    return _stem_chain(column, known)


def method_stem_key_sql(column: ColumnElement) -> ColumnElement[str]:
    """SQL twin of :func:`~app.chemistry.method_families.method_stem_key` over a stored method column.

    Same order as the Python lookup: a table row that ends in a dispersion suffix keeps its exact key; else the key
    without the suffix (same strip pattern); else, when that is not a row, the key without a leading ``ro`` / ``r`` /
    ``u`` if what is left is a row.

    Built as a short chain of fenced derived tables (see :func:`_layer`) so the statement stays a few kilobytes
    however many table rows and prefixes there are.
    """
    return select(_stem_layer(column).c.stem).scalar_subquery()


def _stem_chain(column: ColumnElement, known: list[str]):
    keyed = _layer(None, key=method_key_sql(column))
    key = keyed.c.key
    # The suffix-stripped key, itself keyed again (a stem can be an aliased spelling).
    stripped_layer = _layer(
        keyed, key=key, stripped=method_key_sql(func.regexp_replace(key, DISPERSION_STRIP_PATTERN, "\\1"))
    )
    stripped = stripped_layer.c.stripped
    overridden = case(
        *[(and_(stripped != stripped_layer.c.key, stripped == name), repl) for name, repl in SUFFIX_STEM_OVERRIDES.items()],
        else_=stripped,
    )
    stem_layer = _layer(
        stripped_layer, stem=case((stripped_layer.c.key.in_(sorted(SUFFIXED_KEYS)), stripped_layer.c.key), else_=overridden)
    )
    stem = stem_layer.c.stem
    # Each spin prefix's remainder is keyed once, in its own layer, rather than inside the CASE that reads it.
    rests = {
        f"rest{i}": method_key_sql(func.substr(stem, len(prefix) + 1)) for i, prefix in enumerate(SPIN_PREFIXES)
    }
    rest_layer = _layer(stem_layer, stem=stem, **rests)
    branches = [
        (
            and_(
                rest_layer.c.stem.like(prefix + "%"),
                func.length(rest_layer.c.stem) > len(prefix),
                rest_layer.c[f"rest{i}"].in_(known),
            ),
            rest_layer.c[f"rest{i}"],
        )
        for i, prefix in enumerate(SPIN_PREFIXES)
    ]
    final = _layer(
        rest_layer, stem=case((rest_layer.c.stem.in_(known), rest_layer.c.stem), *branches, else_=rest_layer.c.stem)
    )
    return final


def method_family_matches(selected: MethodClassFilter, column: ColumnElement | None = None) -> ColumnElement[bool]:
    """``LevelOfTheory.method`` is classified into the requested families and DFT rungs.

    The classification is the table in :mod:`app.chemistry.method_families`, applied to the stored method by its stem
    key, so a dispersion suffix never changes the class and a name the table does not hold is ``unclassified``. The
    method sets come from the table, so no column is stored and no migration is needed.
    """
    if not selected.active:
        return true()
    keep, unclassified = selected.keys()
    known = sorted(CLASSIFICATIONS.get(CLASSIFICATION_NAME))
    if not keep and not unclassified:
        return false()
    # One scalar subquery holds the whole test, so the stem chain is rendered and run once per row however many
    # parts the test has. A NULL method gives a NULL stem. The IN / NOT IN test is then NULL, and the all-families shortcut
    # (IS NOT NULL) is FALSE; in a WHERE both exclude the row, and no caller negates this predicate, so it matches no
    # family, as before.
    stem = _stem_layer(LevelOfTheory.method if column is None else column).c.stem
    if unclassified and keep == frozenset(known):
        test = stem.is_not(None)  # every name is a table key or is not one
    else:
        parts: list[ColumnElement[bool]] = []
        if keep:
            parts.append(stem.in_(sorted(keep)))
        if unclassified:
            parts.append(stem.not_in(known))
        test = or_(*parts)
    return select(test).scalar_subquery()


def _component_matches(column: ColumnElement, value: str) -> ColumnElement[bool]:
    key = component_identity_key(value)
    if key is None:
        return false()
    return component_key_sql(column) == literal(key)


def dispersion_matches(value: str) -> ColumnElement[bool]:
    """``LevelOfTheory`` has the same dispersion as ``value``, by identity key.

    Includes a dispersion folded into the method (``b3lyp-d3bj`` has ``d3bj``).
    """
    key = dispersion_identity_key(value)
    if key is None:
        return false()
    _method, dispersion = level_keys_sql(LevelOfTheory.method, LevelOfTheory.dispersion)
    return dispersion == literal(key)


def solvent_matches(value: str) -> ColumnElement[bool]:
    """``LevelOfTheory.solvent`` names the same solvent as ``value``, up to case."""
    return _component_matches(LevelOfTheory.solvent, value)


__all__ = [
    "basis_key_sql",
    "basis_matches",
    "component_key_sql",
    "dispersion_key_sql",
    "dispersion_matches",
    "level_keys_sql",
    "method_family_matches",
    "method_key_sql",
    "method_matches",
    "method_stem_key_sql",
    "solvent_matches",
]

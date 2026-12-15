"""Every write that can change a derived evidence basis is accounted for.

``record_review.evidence_basis`` is a stored copy of what
``app.services.evidence_basis.derive_basis`` reads from other tables. It stays
current only while every writer of those tables either stamps the records it
touches or cannot change the basis of a record that already exists. Nothing at
run time checks that, so this module does, structurally:

* the tables the derivation reads are found in its SQL;
* every module under ``app/`` and ``scripts/`` that inserts into one, deletes
  from one, updates a column the derivation reads, or writes a table it picks
  at run time is found by parsing the source;
* each ``(module, table)`` found must be listed in :data:`WRITERS` with how it
  is covered, and each kind of cover is checked against the module where it can be.

A new writer, or a listed writer that starts writing another of the tables,
fails here until it calls the recheck or is listed with its reason. A foreign
key to ``calculation`` on a table the derivation reads fails until the
dependents lookup follows it or it is listed as not read.

What the source scan sees
-------------------------
* a model of a read table constructed by name, through a local alias
  (``Row = Thermo``) or as a module attribute (``models.Thermo(...)``);
* ``insert``/``update``/``delete``/``pg_insert`` called on such a model, bare or
  as ``sa.insert(Model)``, and ``Model.__table__.insert()``;
* ``query(Model)....delete()`` and ``query(Model)....update(...)``;
* ``bulk_insert_mappings(Model, ...)`` and ``bulk_update_mappings(Model, ...)``;
  ``bulk_save_objects`` counts as a table picked at run time;
* ``INSERT INTO``/``DELETE FROM``/``UPDATE ... SET`` in a string literal or the
  constant parts of an f-string, an ``UPDATE`` only when it sets a column the
  derivation reads or its ``SET`` list is built at run time;
* a statement whose table name is an f-string placeholder, and
  ``execute(table.insert())`` on a table object, as a table picked at run time;
* an assignment ``row.<column> = ...`` or ``setattr(row, "<column>", ...)``
  where the column has the name of a link the dependents lookup follows, on a
  row of any type (:data:`LINK_ASSIGNMENTS` lists each one);
* ``session.delete(row)`` on a row of any type (:data:`OBJECT_DELETES`).

What it cannot see
------------------
* ``setattr`` with a computed attribute name, and ``__dict__`` or
  ``set_attribute`` writes;
* SQL assembled from pieces at run time other than an f-string placeholder in
  the table position (string concatenation, ``str.format``, ``%``);
* ``COPY``, ``MERGE``, ``TRUNCATE``, a writable CTE, and a write made by a
  trigger, a database function or a migration;
* a model class reached other than by an import from ``app.db.models`` (a
  registry lookup, ``type(row)(...)``);
* a relationship collection changed in place (``parent.children.append``), and
  rows removed by a cascade.
"""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import Path

from sqlalchemy import PrimaryKeyConstraint, UniqueConstraint

import app.db.models  # noqa: F401  (registers every table)
from app.db.base import Base
from app.services import evidence_basis
from app.services.evidence_basis_recheck import CALCULATION_LINKS, COMPOSITE_INPUT, RECORD_LINKS
from app.services.record_deletion import CITATIONS

BACKEND = Path(__file__).resolve().parents[2]
DYNAMIC = "<table chosen at run time>"

RECHECK = "recheck"
DEPOSIT_WORKFLOW = "deposit workflow"
DEPOSIT_SERVICE = "deposit service"
DATA_STEP = "data step"
RESTORE = "restore"
OTHER_TABLES = "other tables"
SEED = "seed"
STORAGE = "storage columns"

#: The tables the derivation reads. A table it starts to read fails until it is added and its writers are listed.
DERIVATION_TABLES = frozenset(
    {
        "calc_composite_input",
        "calc_composite_result",
        "calc_opt_result",
        "calc_sp_result",
        "calculation",
        "calculation_artifact",
        "calc_scan_coordinate",
        "composite_scheme_term",
        "composite_scheme_term_input",
        "conformer_observation",
        "kinetics",
        "kinetics_artifact",
        "kinetics_barrierless_treatment",
        "kinetics_source_calculation",
        "level_of_theory_composite",
        "network_channel",
        "network_channel_microreaction",
        "network_kinetics",
        "network_solve",
        "network_solve_channel_barrier",
        "network_solve_source_calculation",
        "network_solve_state_energy",
        "network_solve_state_energy_source",
        "network_state",
        "network_state_participant",
        "reaction_entry",
        "reaction_entry_structure_participant",
        "species",
        "species_entry",
        "statmech",
        "statmech_source_calculation",
        "thermo",
        "thermo_nasa",
        "thermo_nasa9_interval",
        "thermo_point",
        "thermo_source_calculation",
        "thermo_wilhoit",
        "transition_state",
        "transition_state_entry",
        "transport",
        "transport_source_calculation",
    }
)

_DEPOSIT_WORKFLOW_REASON = (
    "creates the rows together with the records they belong to and hands those records to apply_review_policy, "
    "which stamps them; results are append-only, so it adds nothing under a record of an earlier deposit"
)
_DEPOSIT_SERVICE_REASON = (
    "inserts the row for the upload workflow that calls it; the product record the row belongs to is created in the "
    "same request and stamped by apply_review_policy"
)

#: ``module -> (cover, tables it writes, reason)``. Tables are exact: a module that starts writing another one fails.
WRITERS: dict[str, tuple[str, frozenset[str], str]] = {
    "app/services/artifact_persistence.py": (
        RECHECK,
        frozenset({"calculation_artifact", "kinetics_artifact"}),
        "the one place a calculation_artifact row is created, for the artifact route and for every deposit workflow, "
        "bundle and worker job that carries artifacts inline; a kinetics_artifact row is written for the barrierless "
        "kinetics record created in the same request, which apply_review_policy stamps",
    ),
    "app/services/artifact_compression.py": (
        STORAGE,
        frozenset({"calculation_artifact"}),
        "switches how an existing artifact's object is stored (storage_encoding, stored_bytes); creates no row and "
        "changes no column a basis reads",
    ),
    "scripts/ops/mask_stored_gaussian_logs.py": (
        DATA_STEP,
        frozenset({"calculation_artifact"}),
        "repoints an existing artifact row at its masked object (uri, sha256, bytes, the storage columns and the "
        "masking record); creates no row and leaves calculation_id and kind, the only columns a basis reads, as they are",
    ),
    "app/services/conformer_basin_store.py": (
        RECHECK,
        frozenset({"conformer_observation"}),
        "moves observations between conformer groups; the records citing their calculations are derived again, and an "
        "approved one that would lose its basis is left as it is",
    ),
    "app/services/conformer_reassignment.py": (
        RECHECK,
        frozenset({"conformer_observation"}),
        "recomputes the conformer groups of a species entry and moves observations; the records citing their "
        "calculations are derived again, and an approved one that would lose its basis is left as it is",
    ),
    "app/services/conformer_resolution.py": (
        RECHECK,
        frozenset({"conformer_observation"}),
        "merges conformer groups of one upload into the oldest; the records citing the moved observations' "
        "calculations are derived again, and an approved one that would lose its basis is left as it is",
    ),
    "app/services/sp_energy_extraction.py": (
        RECHECK,
        frozenset({"calc_sp_result"}),
        "fills a single point's missing energy from an output log; the records citing the calculation are derived again",
    ),
    "app/services/record_deletion.py": (
        RECHECK,
        frozenset({DYNAMIC}),
        "deletes a record and the rows it owns; the records that read them are collected before and stamped after",
    ),
    "app/workflows/computed_reaction.py": (
        DEPOSIT_WORKFLOW,
        frozenset(
            {
                "conformer_observation",
                "kinetics",
                "kinetics_source_calculation",
                "reaction_entry",
                "reaction_entry_structure_participant",
                "statmech",
                "statmech_source_calculation",
                "thermo",
                "thermo_nasa",
                "thermo_point",
                "thermo_source_calculation",
                "transition_state",
                "transition_state_entry",
            }
        ),
        _DEPOSIT_WORKFLOW_REASON,
    ),
    "app/workflows/computed_species.py": (
        DEPOSIT_WORKFLOW,
        frozenset({"conformer_observation", "statmech", "statmech_source_calculation"}),
        _DEPOSIT_WORKFLOW_REASON,
    ),
    "app/workflows/conformer.py": (
        DEPOSIT_WORKFLOW,
        frozenset({"conformer_observation"}),
        _DEPOSIT_WORKFLOW_REASON + "; the observation is created with the calculations it names",
    ),
    "app/workflows/kinetics.py": (DEPOSIT_WORKFLOW, frozenset({"kinetics_source_calculation"}), _DEPOSIT_WORKFLOW_REASON),
    "app/workflows/network_pdep.py": (
        DEPOSIT_WORKFLOW,
        frozenset(
            {
                "conformer_observation",
                "network_channel",
                "network_channel_microreaction",
                "network_kinetics",
                "network_solve",
                "network_solve_channel_barrier",
                "network_solve_source_calculation",
                "network_solve_state_energy",
                "network_solve_state_energy_source",
                "network_state",
                "network_state_participant",
                "transition_state",
                "transition_state_entry",
            }
        ),
        _DEPOSIT_WORKFLOW_REASON + "; the network and its states are created with the solve, never added to later",
    ),
    "app/workflows/reaction.py": (
        DEPOSIT_WORKFLOW,
        frozenset({"reaction_entry", "reaction_entry_structure_participant"}),
        _DEPOSIT_WORKFLOW_REASON + "; a reaction entry is created with its participants",
    ),
    "app/services/calculation_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"calc_opt_result", "calc_sp_result", "calculation"}),
        _DEPOSIT_SERVICE_REASON,
    ),
    "app/services/composite_scheme_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"composite_scheme_term", "composite_scheme_term_input", "level_of_theory_composite"}),
        "inserts a scheme with its terms and binds a level to it; a binding or a term input is only ever added, and an "
        "added binding can only complete an assembled composite's basis",
    ),
    "app/services/composite_input_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"calc_composite_input"}),
        _DEPOSIT_SERVICE_REASON + "; the composite calculation is itself created in that request",
    ),
    "app/services/composite_result_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"calc_composite_result"}),
        _DEPOSIT_SERVICE_REASON + "; the composite calculation is itself created in that request",
    ),
    "app/services/kinetics_resolution.py": (DEPOSIT_SERVICE, frozenset({"kinetics"}), _DEPOSIT_SERVICE_REASON),
    "app/services/kinetics_barrierless.py": (
        DEPOSIT_SERVICE,
        frozenset({"kinetics_barrierless_treatment"}),
        _DEPOSIT_SERVICE_REASON + "; the kinetics record is itself created in that request",
    ),
    "app/services/calculation_scan_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"calc_scan_coordinate"}),
        "inserts the coordinates of a scan calculation created in the same request, before any record cites it",
    ),
    "app/services/species_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"species", "species_entry"}),
        "inserts a new species or entry; no existing record is of an entry that did not exist",
    ),
    "app/services/statmech_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"statmech", "statmech_source_calculation"}),
        _DEPOSIT_SERVICE_REASON,
    ),
    "app/services/thermo_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset(
            {
                "thermo",
                "thermo_nasa",
                "thermo_nasa9_interval",
                "thermo_point",
                "thermo_source_calculation",
                "thermo_wilhoit",
            }
        ),
        _DEPOSIT_SERVICE_REASON,
    ),
    "app/services/transition_state_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"transition_state", "transition_state_entry"}),
        "inserts a new transition state or entry; an existing kinetics record counts only the calculations it links",
    ),
    "app/services/transport_resolution.py": (
        DEPOSIT_SERVICE,
        frozenset({"transport", "transport_source_calculation"}),
        _DEPOSIT_SERVICE_REASON,
    ),
    "app/services/identity_merge.py": (
        DATA_STEP,
        frozenset({"species", "species_entry", DYNAMIC}),
        "the species-identity step of a schema revision: it re-points entries and their rows to a survivor, which no "
        "route does. Run check_evidence_basis.py --stamp after it",
    ),
    "app/services/mrci_level_merge.py": (
        DATA_STEP,
        frozenset({DYNAMIC}),
        "the MRCI-levels step of a schema revision: it re-points the level-of-theory columns of calculations, thermo, "
        "statmech, kinetics, correction schemes and scale factors to the kept level. The derivation reads only a "
        "calculation's level, to follow its composite binding; a level bound to a declared scheme is not merged, so "
        "no stored basis can change",
    ),
    "scripts/ops/merge_duplicate_levels_of_theory.py": (
        DATA_STEP,
        frozenset({"calculation", "composite_scheme_term_input", "level_of_theory_composite"}),
        "merges duplicate spellings of a level of theory: a calculation's level and the composite binding move to the "
        "holder together, a level bound to a declared scheme is not merged, and a scheme input changes the level it "
        "names, not the slot the derivation counts",
    ),
    "app/services/reaction_identity_migration.py": (
        RECHECK,
        frozenset({"reaction_entry"}),
        "the reaction-key step of a schema revision: it moves reaction entries to the surviving reaction, and the "
        "kinetics records under each merged reaction are stamped again in the same step",
    ),
    "app/services/archive/core.py": (
        RESTORE,
        frozenset({DYNAMIC}),
        "loads an archive into an empty database; record_review is one of the tables it copies, so the stored basis "
        "arrives with the rows it was derived from",
    ),
    "scripts/ops/prune_orphan_provenance.py": (
        OTHER_TABLES,
        frozenset({DYNAMIC}),
        "deletes unreferenced software and workflow-tool rows; the tables it picks from are its own list",
    ),
    "app/services/method_catalogue_sync.py": (
        OTHER_TABLES,
        frozenset({DYNAMIC}),
        "writes the method and basis-set catalogue and its literature through table objects it defines itself",
    ),
    "scripts/seed_scientific_demo_data.py": (
        SEED,
        frozenset(
            {
                "calc_opt_result",
                "calc_sp_result",
                "calculation",
                "conformer_observation",
                "kinetics",
                "reaction_entry",
                "reaction_entry_structure_participant",
                "species",
                "species_entry",
            }
        ),
        "seeds a development database with rows that have no review row, so there is no stored basis to go stale",
    ),
}

#: ``(module, assignment target)`` of every assignment to an attribute named like a followed link column, and why
#: it cannot leave a stored basis stale. The row's type is not known to the scan, so every such assignment is listed.
LINK_ASSIGNMENTS: dict[tuple[str, str], str] = {
    ("app/workflows/computed_reaction.py", "linked.statmech_id"): (
        "links a thermo record of this deposit to a statmech record of this deposit, before apply_review_policy "
        "stamps both"
    ),
    ("app/workflows/computed_species.py", "thermo_row.statmech_id"): (
        "links the thermo record of this deposit to its statmech record, before apply_review_policy stamps both"
    ),
    ("app/services/scf_stability_sources.py", "row.source_calculation_id"): (
        "a calc_scf_stability row, which no derivation reads"
    ),
}

#: ``(module, call)`` of every ``session.delete(row)``, and why the row is not one a derivation reads.
OBJECT_DELETES: dict[tuple[str, str], str] = {
    ("app/services/parameter_reconciliation.py", "session.delete(row)"): (
        "a calculation_parameter row parsed from an input deck, which no derivation reads"
    ),
}

#: Foreign keys to ``calculation`` on a derivation table that are not a link from a product record, and why.
CALCULATION_COLUMNS_NOT_LINKS: dict[tuple[str, str], str] = {
    ("calculation_artifact", "calculation_id"): "the artifact's own calculation: the trigger of the recheck",
    ("calc_composite_result", "calculation_id"): "the composite's own result row, written with the calculation",
    ("calc_opt_result", "calculation_id"): "the optimisation's own result row, written with the calculation",
    ("calc_scan_coordinate", "calculation_id"): "the scan's own coordinate rows, written with the calculation",
    ("calc_sp_result", "calculation_id"): (
        "the single point's own result row, written with the calculation; an energy filled from a log afterwards "
        "derives the records citing it again"
    ),
    ("network_solve_state_energy_source", "zpe_calculation_id"): "not read by the derivation",
}

_SQL_SOURCES = (
    "_SPECIES_PRODUCT_SQL",
    "_STATMECH_LINKS",
    "_THERMO_LINKS",
    "_KINETICS_SQL",
    "_BARRIERLESS_SQL",
    "_TRANSPORT_SQL",
    "_THERMO_GAPS_SQL",
    "_SOLVE_SQL",
)
#: ``_SPECIES_PRODUCT_SQL`` takes its record table as a format argument.
_FORMATTED_TABLES = "FROM statmech r FROM thermo r"


@lru_cache(maxsize=1)
def _derivation_sql() -> str:
    return " ".join([*(getattr(evidence_basis, name) for name in _SQL_SOURCES), evidence_basis._logged("x"), _FORMATTED_TABLES])


def _tables_read() -> set[str]:
    named = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_0-9]+)\b", _derivation_sql()))
    return {name for name in named if name in Base.metadata.tables}


@lru_cache(maxsize=None)
def _columns_read(table: str) -> frozenset[str]:
    """The table's columns whose name the derivation SQL uses on any alias: never fewer than it reads."""
    used = set(re.findall(r"\.([a-z_0-9]+)\b", _derivation_sql()))
    return frozenset(column.name for column in Base.metadata.tables[table].columns if column.name in used)


@lru_cache(maxsize=1)
def _model_classes() -> dict[str, str]:
    return {
        mapper.class_.__name__: mapper.local_table.name
        for mapper in Base.registry.mappers
        if mapper.local_table.name in DERIVATION_TABLES
    }


_STATEMENT = re.compile(
    r"\b(INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(?:ONLY\s+)?(?:public\.)?([a-z_]+)\b(?:\s+(?:AS\s+)?(?!SET\b)[a-z_]+)?\s*(SET\b(.*?)(?:\bWHERE\b|\bFROM\b|$))?",
    re.IGNORECASE | re.DOTALL,
)
_DYNAMIC_STATEMENT = re.compile(r"\b(INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+(?:public\.)?$", re.IGNORECASE)


def _string_writes(text_: str, *, dynamic_set: bool) -> set[str]:
    found: set[str] = set()
    for match in _STATEMENT.finditer(text_):
        verb, table, set_clause, assignments = match.group(1).upper(), match.group(2), match.group(3), match.group(4)
        if table not in DERIVATION_TABLES:
            continue
        if verb != "UPDATE":
            found.add(table)
        elif set_clause is not None:
            assigned = set(re.findall(r"(?:^|,)\s*([a-z_0-9]+)\s*=", assignments or "", re.IGNORECASE))
            if dynamic_set or not assigned or assigned & _columns_read(table):
                found.add(table)
    return found


_VERBS = ("insert", "update", "delete")
#: Dialect-specific spellings of ``insert`` as this codebase imports them.
_STATEMENT_BUILDERS = (*_VERBS, "pg_insert", "sqlite_insert")
_BULK_MAPPINGS = ("bulk_insert_mappings", "bulk_update_mappings")


def _query_class(node: ast.AST) -> str | None:
    """The class in ``query(Class)`` at the root of a call chain, if there is one."""
    while True:
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "query" and node.args:
                first = node.args[0]
                return first.id if isinstance(first, ast.Name) else "?"
            node = node.func
        elif isinstance(node, ast.Attribute):
            node = node.value
        else:
            return None


def _model_names(tree: ast.AST) -> tuple[dict[str, str], set[str]]:
    """``(local name -> model class name, names bound to a models module)`` for one module."""
    classes = _model_classes()
    imported: dict[str, str] = {}
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.db"):
            for alias in node.names:
                bound = alias.asname or alias.name
                if node.module.startswith("app.db.models") and alias.name in classes:
                    imported[bound] = alias.name
                else:
                    # ``from app.db import models`` or ``from app.db.models import thermo``.
                    modules.add(bound)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.db.models") and alias.asname:
                    modules.add(alias.asname)
    # ``Row = Thermo`` and ``Row = models.Thermo``, to a fixed point.
    while True:
        before = len(imported)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                model = _model_of(node.value, imported, modules)
                if model is not None:
                    imported.setdefault(node.targets[0].id, model)
        if len(imported) == before:
            return imported, modules


def _model_of(node: ast.AST, imported: dict[str, str], modules: set[str]) -> str | None:
    """The read-table model class an expression names, if it names one."""
    if isinstance(node, ast.Name):
        return imported.get(node.id)
    if isinstance(node, ast.Attribute) and node.attr in _model_classes():
        root = node.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) and root.id in modules:
            return node.attr
    return None


def _writes(source: str) -> set[str]:
    """The derivation tables a module writes, with :data:`DYNAMIC` for a table it picks at run time."""
    classes = _model_classes()
    tree = ast.parse(source)
    imported, modules = _model_names(tree)

    def model(node: ast.AST) -> str | None:
        return _model_of(node, imported, modules)

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if model(func) is not None:
                # ``Model(...)``, ``Alias(...)`` or ``models.Model(...)``.
                found.add(classes[model(func)])
            if isinstance(func, (ast.Name, ast.Attribute)):
                name = func.id if isinstance(func, ast.Name) else func.attr
                if name in _STATEMENT_BUILDERS and node.args and model(node.args[0]) is not None:
                    # ``delete(Model)``, ``sa.insert(models.Model)`` or ``pg_insert(Model)``.
                    found.add(classes[model(node.args[0])])
                if name in _BULK_MAPPINGS and node.args and model(node.args[0]) is not None:
                    found.add(classes[model(node.args[0])])
                if name == "bulk_save_objects":
                    found.add(DYNAMIC)
            if isinstance(func, ast.Attribute) and func.attr in _VERBS:
                # ``session.query(Model)....delete()`` and ``....update({...})``.
                queried = _query_class(func.value)
                if imported.get(queried) in classes:
                    found.add(classes[imported[queried]])
                # ``Model.__table__.insert()``.
                table_of = func.value
                if isinstance(table_of, ast.Attribute) and table_of.attr == "__table__" and model(table_of.value):
                    found.add(classes[model(table_of.value)])
            if isinstance(func, ast.Attribute) and func.attr == "execute":
                # ``session.execute(table.insert(), rows)`` on a table object picked at run time.
                for argument in node.args:
                    if (
                        isinstance(argument, ast.Call)
                        and isinstance(argument.func, ast.Attribute)
                        and argument.func.attr in _VERBS
                        and not argument.args
                        and _query_class(argument.func.value) is None
                        and not (
                            isinstance(argument.func.value, ast.Attribute) and argument.func.value.attr == "__table__"
                        )
                    ):
                        found.add(DYNAMIC)
        elif isinstance(node, ast.JoinedStr):
            parts = [value.value if isinstance(value, ast.Constant) else "\x00" for value in node.values]
            text_ = "".join(str(part) for part in parts)
            if any(_DYNAMIC_STATEMENT.search(chunk) for chunk in text_.split("\x00")[:-1]):
                found.add(DYNAMIC)
            found |= _string_writes(text_.replace("\x00", " "), dynamic_set="\x00" in text_)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found |= _string_writes(node.value, dynamic_set=False)
    return found


def _link_column_names() -> frozenset[str]:
    names = {link.calculation_column for link in CALCULATION_LINKS}
    names |= {COMPOSITE_INPUT[1], COMPOSITE_INPUT[2], "solve_id"}
    names |= {link.column[1] for link in RECORD_LINKS}
    return frozenset(names)


def _link_assignments(source: str) -> set[str]:
    """Targets ``row.<link column>`` a module assigns, by ``=``, an augmented or annotated assignment, or ``setattr``."""
    names = _link_column_names()
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        targets: list[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in names
        ):
            found.add(f"{ast.unparse(node.args[0])}.{node.args[1].value}")
        while targets:
            target = targets.pop()
            if isinstance(target, (ast.Tuple, ast.List)):
                targets.extend(target.elts)
            elif isinstance(target, ast.Starred):
                targets.append(target.value)
            elif isinstance(target, ast.Attribute) and target.attr in names:
                found.add(ast.unparse(target))
    return found


def _object_deletes(source: str) -> set[str]:
    """Calls ``<receiver>.delete(row)`` with one argument that is not a model class or a query."""
    tree = ast.parse(source)
    imported, modules = _model_names(tree)
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "delete"
            and len(node.args) == 1
            and not node.keywords
            and _query_class(node.func.value) is None
            and _table_object(node.args[0]) is False
            and _model_of(node.args[0], imported, modules) is None
        ):
            found.add(ast.unparse(node))
    return found


def _table_object(node: ast.AST) -> bool:
    """Whether a ``delete(x)`` argument is a table object held in a variable or attribute: a statement, not a row.

    Told apart by the receiver: ``sa.delete(t.entry)`` builds a statement, ``session.delete(row)`` removes a row.
    The scan treats an attribute argument as a table object and a bare name as a row.
    """
    return isinstance(node, ast.Attribute)


@lru_cache(maxsize=1)
def _modules() -> dict[str, str]:
    out = {}
    for root in ("app", "scripts"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            relative = path.relative_to(BACKEND).as_posix()
            if relative.startswith("app/db/models/"):
                continue
            out[relative] = path.read_text()
    return out


@lru_cache(maxsize=1)
def _found_writers() -> dict[str, set[str]]:
    found = {}
    for relative, source in _modules().items():
        tables = _writes(source)
        if tables:
            found[relative] = tables
    return found


def _calls(source: str, prefix: str) -> set[str]:
    return {
        node.func.id
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith(prefix)
    }


@lru_cache(maxsize=1)
def _imports() -> dict[str, frozenset[str]]:
    """Per module, the dotted modules it imports from, relative imports resolved."""
    out = {}
    for relative, source in _modules().items():
        package = relative.removesuffix(".py").removesuffix("/__init__").split("/")
        if not relative.endswith("/__init__.py"):
            package = package[:-1]
        names = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom):
                base = package[: len(package) - node.level + 1] if node.level else []
                names.add(".".join([*base, *([node.module] if node.module else [])]))
        out[relative] = frozenset(names)
    return out


def _dotted(module: str) -> str:
    return module.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _importers(module: str) -> set[str]:
    """The modules that import from ``module``, directly or through a package that re-exports it."""
    wanted, found = {_dotted(module)}, set()
    while True:
        more = {relative for relative, imported in _imports().items() if imported & wanted} - found
        if not more:
            return found
        found |= more
        wanted |= {_dotted(relative) for relative in more if relative.endswith("/__init__.py")}


# ---------------------------------------------------------------------------
# what the derivation reads
# ---------------------------------------------------------------------------


def test_the_derivation_reads_exactly_the_listed_tables():
    assert _tables_read() == DERIVATION_TABLES


def test_every_calculation_foreign_key_on_a_read_table_is_followed_or_listed():
    found = {
        (table.name, foreign_key.parent.name)
        for table in Base.metadata.tables.values()
        if table.name in DERIVATION_TABLES
        for foreign_key in table.foreign_keys
        if foreign_key.column.table.name == "calculation"
    }
    followed = {(link.table, link.calculation_column) for link in CALCULATION_LINKS}
    followed |= {(COMPOSITE_INPUT[0], COMPOSITE_INPUT[1]), (COMPOSITE_INPUT[0], COMPOSITE_INPUT[2])}

    assert len(found) == 16
    assert found - followed - set(CALCULATION_COLUMNS_NOT_LINKS) == set()
    assert followed <= found
    assert set(CALCULATION_COLUMNS_NOT_LINKS) <= found
    assert not followed & set(CALCULATION_COLUMNS_NOT_LINKS)
    assert "zpe_calculation_id" not in _derivation_sql()


def test_every_calculation_link_names_its_record_and_is_read_by_the_derivation():
    tables = Base.metadata.tables
    for link in CALCULATION_LINKS:
        column = tables[link.table].c[link.record_column]
        # A composite key carries the record's id through a sibling table.
        while column.foreign_keys:
            (column,) = {foreign_key.column for foreign_key in column.foreign_keys}
        assert (column.table.name, column.name) == (link.record_type.value, "id"), link
        assert link.table in _tables_read(), link
        assert link.calculation_column in _columns_read(link.table), link
    assert {link.record_type for link in CALCULATION_LINKS} == set(evidence_basis.PRODUCT_RECORD_TYPES)


def test_every_record_link_is_a_foreign_key_the_derivation_reads():
    tables = Base.metadata.tables
    for link in RECORD_LINKS:
        table, column = link.column
        assert tables[table].c[column].foreign_keys, link
        assert column in _columns_read(table), link
        assert link.dependent_type in evidence_basis.PRODUCT_RECORD_TYPES
    # A record link must be applied after every link that can add to its source type.
    for position, link in enumerate(RECORD_LINKS):
        assert all(later.dependent_type is not link.source_type for later in RECORD_LINKS[position + 1 :]), link


def test_every_column_the_dependents_lookup_filters_by_leads_an_index():
    tables = Base.metadata.tables
    filtered = {(link.table, link.calculation_column) for link in CALCULATION_LINKS}
    filtered |= {(COMPOSITE_INPUT[0], COMPOSITE_INPUT[2]), ("network_kinetics", "solve_id")}
    filtered |= {link.column for link in RECORD_LINKS}
    assert len(filtered) == 14

    unindexed = set()
    for table, column in filtered:
        leading = {index.expressions[0] for index in tables[table].indexes}
        leading |= {
            constraint.columns.values()[0]
            for constraint in tables[table].constraints
            if isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint)) and constraint.columns
        }
        if not any(getattr(first, "name", None) == column for first in leading):
            unindexed.add((table, column))

    assert unindexed == set()


def test_every_link_the_dependents_lookup_follows_refuses_a_deletion():
    """A deletion that goes through therefore leaves no record whose basis read the deleted rows."""
    citations = {(citation.table, citation.column) for citation in CITATIONS}
    followed = {(link.table, link.calculation_column) for link in CALCULATION_LINKS}
    followed |= {(COMPOSITE_INPUT[0], COMPOSITE_INPUT[2])}
    followed |= {link.column for link in RECORD_LINKS}

    assert followed - citations == set()


# ---------------------------------------------------------------------------
# who writes what it reads
# ---------------------------------------------------------------------------


def test_every_writer_of_a_read_table_is_listed_with_its_tables():
    found = _found_writers()
    assert len(found) >= 20, "the source scan found too few writers to be trusted"

    assert {module: sorted(tables) for module, tables in found.items()} == {
        module: sorted(tables) for module, (_, tables, _) in WRITERS.items()
    }


def test_the_scan_sees_each_kind_of_write():
    models = "from app.db.models.calculation import CalculationArtifact\nfrom app.db.models.thermo import Thermo\n"
    assert _writes(models + "CalculationArtifact(calculation_id=1)") == {"calculation_artifact"}
    assert _writes(models + "session.execute(delete(Thermo).where(Thermo.id == 1))") == {"thermo"}
    assert _writes(models + "session.query(Thermo).filter(Thermo.id == 1).delete(synchronize_session=False)") == {"thermo"}
    assert _writes("text('DELETE FROM calculation_artifact WHERE id = :i')") == {"calculation_artifact"}
    assert _writes("text('INSERT INTO statmech_source_calculation (statmech_id) VALUES (1)')") == {
        "statmech_source_calculation"
    }
    assert _writes("text('UPDATE thermo SET statmech_id = NULL WHERE id = 1')") == {"thermo"}
    assert _writes("text('UPDATE thermo AS t SET note = :n, statmech_id = :s WHERE t.id = 1')") == {"thermo"}
    assert _writes("text(f'UPDATE thermo SET {sets} WHERE id = 1')") == {"thermo"}
    assert _writes("text(f'DELETE FROM {table} WHERE id = 1')") == {DYNAMIC}
    assert _writes("session.execute(table.insert(), rows)") == {DYNAMIC}
    # Not writes of a read column or table.
    assert _writes("text('UPDATE thermo SET target_conformer_group_id = :g WHERE id = :id')") == set()
    assert _writes("text('UPDATE calculation SET software_release_id = :keep WHERE software_release_id = :dup')") == set()
    assert _writes("text('UPDATE calculation SET lot_id = :holder WHERE lot_id = :dup')") == {"calculation"}
    assert _writes("text('DELETE FROM reaction_participant WHERE reaction_id = :r')") == set()
    assert _writes("text('SELECT 1 FROM thermo')") == set()
    assert _writes("import cantera as ct\nct.Species('x', {})") == set()
    assert _writes("from app.db.models.calculation import CalculationParameter\nsession.query(CalculationParameter).delete()") == set()


def test_the_scan_sees_models_reached_by_alias_module_attribute_and_bulk_calls():
    thermo = "from app.db.models.thermo import Thermo\n"
    assert _writes(thermo + "Row = Thermo\nsession.add(Row(id=1))") == {"thermo"}
    assert _writes(thermo + "Row = Thermo\nOther = Row\nOther()") == {"thermo"}
    assert _writes("from app.db import models\nsession.add(models.Thermo(id=1))") == {"thermo"}
    assert _writes("from app.db.models import thermo as t\nsession.add(t.Thermo(id=1))") == {"thermo"}
    assert _writes("import app.db.models.thermo as t\nRow = t.Thermo\nRow()") == {"thermo"}
    assert _writes("from app.db import models\nsession.execute(sa.delete(models.Thermo))") == {"thermo"}
    assert _writes(thermo + "session.execute(pg_insert(Thermo).values(id=1))") == {"thermo"}
    assert _writes(thermo + "session.execute(insert(Thermo), rows)") == {"thermo"}
    assert _writes(thermo + "session.execute(sa.update(Thermo).values(statmech_id=None))") == {"thermo"}
    assert _writes(thermo + "session.query(Thermo).filter(Thermo.id == 1).update({'statmech_id': None})") == {"thermo"}
    assert _writes(thermo + "session.bulk_insert_mappings(Thermo, rows)") == {"thermo"}
    assert _writes(thermo + "session.bulk_update_mappings(Thermo, rows)") == {"thermo"}
    assert _writes(thermo + "session.execute(Thermo.__table__.insert(), rows)") == {"thermo"}
    assert _writes("session.bulk_save_objects(rows)") == {DYNAMIC}
    # A read is not a write, and a module attribute that is not a models module is not a model.
    assert _writes(thermo + "session.query(Thermo).filter(Thermo.id == 1).all()") == set()
    assert _writes("import cantera as ct\nct.Thermo()") == set()
    assert _writes("from app.db import models\nmodels.Literature(id=1)") == set()


def test_the_scan_sees_link_column_assignments_and_row_deletes():
    assert _link_column_names() == {
        "calculation_id",
        "high_pressure_kinetics_id",
        "input_calculation_id",
        "network_id",
        "network_kinetics_id",
        "solve_id",
        "source_calculation_id",
        "statmech_id",
    }
    assert _link_assignments("thermo.statmech_id = None") == {"thermo.statmech_id"}
    assert _link_assignments("self.row.calculation_id: int = 4") == {"self.row.calculation_id"}
    assert _link_assignments("a.solve_id, b.note = 1, 2") == {"a.solve_id"}
    assert _link_assignments("row.network_id += 1") == {"row.network_id"}
    assert _link_assignments("setattr(link, 'calculation_id', other.id)") == {"link.calculation_id"}
    assert _link_assignments("out[row.calculation_id] = 1\nrow.note = 'x'\nstatmech_id = 3") == set()
    assert _object_deletes("session.delete(row)") == {"session.delete(row)"}
    assert _object_deletes("self.db.delete(rows[0])") == {"self.db.delete(rows[0])"}
    assert _object_deletes("from app.db.models.thermo import Thermo\nsession.execute(delete(Thermo))") == set()
    assert _object_deletes("conn.execute(sa.delete(t.entry).where(t.entry.c.id == 1))") == set()
    assert _object_deletes("session.query(Thermo).delete()\nstore.delete(key, version)") == set()


def test_every_link_column_assignment_and_row_delete_is_listed():
    assignments = {
        (module, target) for module, source in _modules().items() for target in _link_assignments(source)
    }
    deletes = {(module, call) for module, source in _modules().items() for call in _object_deletes(source)}

    assert assignments == set(LINK_ASSIGNMENTS)
    assert deletes == set(OBJECT_DELETES)
    # The two thermo links are made before the workflow stamps: the assignment precedes its ``apply_review_policy``.
    for (module, target), _reason in LINK_ASSIGNMENTS.items():
        if not module.startswith("app/workflows/"):
            continue
        tree = ast.parse(_modules()[module])
        assigned = max(
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == target
        )
        stamped = max(
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "apply_review_policy"
        )
        assert assigned < stamped, (module, target)


#: The constructors of a network's rows and the keyword that ties each to its parent, as ``(keyword, parent variable)``.
_NETWORK_CHILDREN = {
    "NetworkState": ("network_id", "network"),
    "NetworkChannel": ("network_id", "network"),
    "NetworkSolve": ("network_id", "network"),
    "NetworkStateParticipant": ("state_id", "state"),
    "NetworkChannelMicroReaction": ("channel_id", "channel_row"),
}
#: What each parent variable may be assigned from in the workflow function.
_NETWORK_PARENT_SOURCES = {
    "network": {"Network"},
    "state": {"NetworkState"},
    "channel_row": {"NetworkChannel", "resolve_network_channel_key"},
}


def test_states_channels_and_solves_are_created_only_under_a_network_made_in_the_same_call():
    """No ORM code path adds a state, a channel or a solve to a network that already exists.

    Covers: the five constructors are called in one function of one module; each call names its parent as
    ``<keyword>=<variable>.id``; ``network`` is assigned once, from ``Network(...)``; ``state`` only from
    ``NetworkState(...)``; ``channel_row`` only from ``NetworkChannel(...)`` or from the lookup of this request's own
    channel keys. Not covered: raw SQL (the writer scan above lists every module that has any), what
    ``resolve_network_channel_key`` is given, and the writers listed as a data step, restore or deletion.
    """
    tables = {"network_state", "network_channel", "network_solve", "network_state_participant", "network_channel_microreaction"}
    orm_writers = {
        module
        for module, found in _found_writers().items()
        if found & tables and WRITERS[module][0] not in (DATA_STEP, RESTORE, RECHECK)
    }
    assert orm_writers == {"app/workflows/network_pdep.py"}

    tree = ast.parse(_modules()["app/workflows/network_pdep.py"])
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    constructing = [
        function
        for function in functions
        if any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _NETWORK_CHILDREN
            for node in ast.walk(function)
        )
    ]
    assert [function.name for function in constructing] == ["persist_network_pdep_upload"]
    (workflow,) = constructing

    seen = dict.fromkeys(_NETWORK_CHILDREN, 0)
    for node in ast.walk(workflow):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _NETWORK_CHILDREN:
            keyword, parent = _NETWORK_CHILDREN[node.func.id]
            (value,) = [k.value for k in node.keywords if k.arg == keyword]
            assert ast.unparse(value) == f"{parent}.id", ast.unparse(node)[:80]
            seen[node.func.id] += 1
    assert all(count >= 1 for count in seen.values()), seen

    sources: dict[str, set[str]] = {name: set() for name in _NETWORK_PARENT_SOURCES}
    for node in ast.walk(workflow):
        named: list[ast.AST] = []
        if isinstance(node, ast.Assign):
            named, value = list(node.targets), node.value
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            named, value = [node.target], node.value
        elif isinstance(node, (ast.For, ast.comprehension)):
            named, value = [node.target], None
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            named, value = [node.optional_vars], None
        for target in named:
            for name in ast.walk(target):
                if isinstance(name, ast.Name) and name.id in sources:
                    called = value.func if isinstance(value, ast.Call) else None
                    sources[name.id].add(called.id if isinstance(called, ast.Name) else "<other>")
    assert sources == _NETWORK_PARENT_SOURCES
    network_assignments = [
        node
        for node in ast.walk(workflow)
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "network" for t in node.targets)
    ]
    assert len(network_assignments) == 1


def test_an_unlisted_writer_is_reported(monkeypatch):
    listed = dict(WRITERS)
    removed = listed.pop("app/services/artifact_persistence.py")
    found = _found_writers()

    assert set(found) - set(listed) == {"app/services/artifact_persistence.py"}
    assert found["app/services/artifact_persistence.py"] == set(removed[1])


def test_a_recheck_writer_calls_the_recheck():
    modules = _modules()
    rechecked = [module for module, (cover, _, _) in WRITERS.items() if cover == RECHECK]
    assert sorted(rechecked) == [
        "app/services/artifact_persistence.py",
        "app/services/conformer_basin_store.py",
        "app/services/conformer_reassignment.py",
        "app/services/conformer_resolution.py",
        "app/services/reaction_identity_migration.py",
        "app/services/record_deletion.py",
        "app/services/sp_energy_extraction.py",
    ]
    for module in rechecked:
        assert module in _importers("app/services/evidence_basis_recheck.py"), module
        assert _calls(modules[module], "recheck_"), module


def test_a_deposit_workflow_hands_its_records_to_the_review_policy():
    modules = _modules()
    workflows = [module for module, (cover, _, _) in WRITERS.items() if cover == DEPOSIT_WORKFLOW]
    assert len(workflows) == 6
    for module in workflows:
        assert module.startswith("app/workflows/"), module
        assert "apply_review_policy" in _calls(modules[module], "apply_review_policy"), module


def test_a_deposit_service_only_inserts():
    modules = _modules()
    services = [module for module, (cover, _, _) in WRITERS.items() if cover == DEPOSIT_SERVICE]
    assert len(services) == 12
    for module in services:
        assert module.startswith("app/services/"), module
        assert DYNAMIC not in WRITERS[module][1], module
        statements = " ".join(
            node.value for node in ast.walk(ast.parse(modules[module])) if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )
        for table in WRITERS[module][1]:
            assert not re.search(rf"\b(DELETE\s+FROM|UPDATE)\s+{table}\b", statements, re.IGNORECASE), (module, table)


def test_a_data_step_or_restore_is_reached_by_no_route_workflow_or_worker():
    for module, (cover, _, _) in WRITERS.items():
        if cover not in (DATA_STEP, RESTORE):
            continue
        reached = {
            path for path in _importers(module) if path.startswith(("app/api/", "app/workflows/", "app/workers/"))
        }
        assert reached == set(), (module, reached)


def test_a_writer_of_other_tables_names_no_read_table():
    modules = _modules()
    others = [module for module, (cover, _, _) in WRITERS.items() if cover == OTHER_TABLES]
    assert len(others) == 2
    for module in others:
        assert WRITERS[module][1] == {DYNAMIC}, module
        named = {
            node.value
            for node in ast.walk(ast.parse(modules[module]))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        assert named & DERIVATION_TABLES == set(), module


def test_a_storage_writer_updates_only_the_storage_columns_of_existing_rows():
    modules = _modules()
    storage = [module for module, (cover, _, _) in WRITERS.items() if cover == STORAGE]
    assert storage == ["app/services/artifact_compression.py"]
    allowed = {"storage_encoding", "stored_bytes"}
    for module in storage:
        tree = ast.parse(modules[module])
        updated = 0
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            if node.func.id in {"insert", "pg_insert"} and node.args and _model_name(node.args[0]) == "CalculationArtifact":
                raise AssertionError(f"{module} creates a calculation_artifact row")
            if node.func.id == "CalculationArtifact":
                raise AssertionError(f"{module} constructs a calculation_artifact row")
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "values":
                chain = ast.dump(node.func.value)
                if "CalculationArtifact" in chain and "'update'" in chain:
                    updated += 1
                    assert {keyword.arg for keyword in node.keywords} <= allowed, module
        assert updated >= 2, "the scan found too few updates to be trusted"


def _model_name(node: ast.AST) -> str | None:
    return node.id if isinstance(node, ast.Name) else None


def test_a_seed_is_a_script_that_creates_no_review_row():
    modules = _modules()
    seeds = [module for module, (cover, _, _) in WRITERS.items() if cover == SEED]
    assert seeds == ["scripts/seed_scientific_demo_data.py"]
    for module in seeds:
        assert "RecordReview" not in modules[module] and "record_review" not in modules[module], module


# ---------------------------------------------------------------------------
# the artifact writer
# ---------------------------------------------------------------------------


def _functions(source: str) -> dict[str, ast.FunctionDef]:
    return {node.name: node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}


def _called_in(function: ast.FunctionDef) -> set[str]:
    return {
        node.func.id for node in ast.walk(function) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }


def test_every_path_that_creates_an_artifact_row_rechecks():
    functions = _functions(_modules()["app/services/artifact_persistence.py"])
    creators = {name for name, function in functions.items() if "CalculationArtifact" in _called_in(function)}
    assert creators == {"_store_and_record"}
    callers = {name for name, function in functions.items() if "_store_and_record" in _called_in(function)}
    assert callers == {"persist_artifact", "persist_artifact_batch"}
    for name in callers:
        assert "_recheck_evidence_basis" in _called_in(functions[name]), name
    assert _called_in(functions["_recheck_evidence_basis"]) >= {"recheck_dependents_of_calculations"}

    # ``_store_and_record`` is private to the module: nothing else reaches the constructor.
    for relative, source in _modules().items():
        if relative == "app/services/artifact_persistence.py" or "_store_and_record" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            assert not (isinstance(node, ast.Attribute) and node.attr == "_store_and_record"), relative
            assert not (isinstance(node, ast.Name) and node.id == "_store_and_record"), relative
            assert not (isinstance(node, ast.alias) and node.name == "_store_and_record"), relative

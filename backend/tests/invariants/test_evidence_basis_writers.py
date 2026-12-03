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

#: The tables the derivation reads. A table it starts to read fails until it is added and its writers are listed.
DERIVATION_TABLES = frozenset(
    {
        "calc_composite_input",
        "calc_composite_result",
        "calculation",
        "calculation_artifact",
        "kinetics",
        "kinetics_source_calculation",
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
        "thermo_source_calculation",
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
        frozenset({"calculation_artifact"}),
        "the one place a calculation_artifact row is created, for the artifact route and for every deposit workflow, "
        "bundle and worker job that carries artifacts inline",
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
                "kinetics",
                "kinetics_source_calculation",
                "reaction_entry",
                "reaction_entry_structure_participant",
                "statmech",
                "statmech_source_calculation",
                "thermo",
                "thermo_source_calculation",
                "transition_state",
                "transition_state_entry",
            }
        ),
        _DEPOSIT_WORKFLOW_REASON,
    ),
    "app/workflows/computed_species.py": (
        DEPOSIT_WORKFLOW,
        frozenset({"statmech", "statmech_source_calculation"}),
        _DEPOSIT_WORKFLOW_REASON,
    ),
    "app/workflows/kinetics.py": (DEPOSIT_WORKFLOW, frozenset({"kinetics_source_calculation"}), _DEPOSIT_WORKFLOW_REASON),
    "app/workflows/network_pdep.py": (
        DEPOSIT_WORKFLOW,
        frozenset(
            {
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
    "app/services/calculation_resolution.py": (DEPOSIT_SERVICE, frozenset({"calculation"}), _DEPOSIT_SERVICE_REASON),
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
        frozenset({"thermo", "thermo_source_calculation"}),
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
        "route does. Run check_evidence_basis.py after it",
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
        frozenset({"calculation", "kinetics", "reaction_entry", "reaction_entry_structure_participant", "species", "species_entry"}),
        "seeds a development database with rows that have no review row, so there is no stored basis to go stale",
    ),
}

#: Foreign keys to ``calculation`` on a derivation table that are not a link from a product record, and why.
CALCULATION_COLUMNS_NOT_LINKS: dict[tuple[str, str], str] = {
    ("calculation_artifact", "calculation_id"): "the artifact's own calculation: the trigger of the recheck",
    ("calc_composite_result", "calculation_id"): "the composite's own result row, written with the calculation",
    ("network_solve_state_energy_source", "zpe_calculation_id"): "not read by the derivation",
}

_SQL_SOURCES = (
    "_SPECIES_PRODUCT_SQL",
    "_STATMECH_LINKS",
    "_THERMO_LINKS",
    "_KINETICS_SQL",
    "_TRANSPORT_SQL",
    "_SOLVE_SQL",
)
#: ``_SPECIES_PRODUCT_SQL`` takes its record table as a format argument.
_FORMATTED_TABLES = "FROM statmech r FROM thermo r"


@lru_cache(maxsize=1)
def _derivation_sql() -> str:
    return " ".join([*(getattr(evidence_basis, name) for name in _SQL_SOURCES), evidence_basis._logged("x"), _FORMATTED_TABLES])


def _tables_read() -> set[str]:
    named = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_]+)\b", _derivation_sql()))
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


def _writes(source: str) -> set[str]:
    """The derivation tables a module writes, with :data:`DYNAMIC` for a table it picks at run time."""
    classes = _model_classes()
    tree = ast.parse(source)
    imported = {
        alias.asname or alias.name: alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.db.models")
        for alias in node.names
    }
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and imported.get(func.id) in classes:
                found.add(classes[imported[func.id]])
            if isinstance(func, (ast.Name, ast.Attribute)):
                name = func.id if isinstance(func, ast.Name) else func.attr
                if name in _VERBS and node.args:
                    # ``delete(Model)`` or ``delete(models.Model)``.
                    first = node.args[0]
                    model = first.id if isinstance(first, ast.Name) else getattr(first, "attr", None)
                    if imported.get(model, model) in classes:
                        found.add(classes[imported.get(model, model)])
            if isinstance(func, ast.Attribute) and func.attr in _VERBS and not node.args:
                # ``session.query(Model)....delete()``.
                queried = _query_class(func.value)
                if imported.get(queried) in classes:
                    found.add(classes[imported[queried]])
            if isinstance(func, ast.Attribute) and func.attr == "execute":
                # ``session.execute(table.insert(), rows)`` on a table object picked at run time.
                for argument in node.args:
                    if (
                        isinstance(argument, ast.Call)
                        and isinstance(argument.func, ast.Attribute)
                        and argument.func.attr in _VERBS
                        and not argument.args
                        and _query_class(argument.func.value) is None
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

    assert len(found) == 13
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
    assert len(filtered) == 13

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
    assert _writes("text('UPDATE calculation SET lot_id = :holder WHERE lot_id = :dup')") == set()
    assert _writes("text('DELETE FROM reaction_participant WHERE reaction_id = :r')") == set()
    assert _writes("text('SELECT 1 FROM thermo')") == set()
    assert _writes("import cantera as ct\nct.Species('x', {})") == set()
    assert _writes("from app.db.models.calculation import CalculationParameter\nsession.query(CalculationParameter).delete()") == set()


def test_an_unlisted_writer_is_reported(monkeypatch):
    listed = dict(WRITERS)
    removed = listed.pop("app/services/artifact_persistence.py")
    found = _found_writers()

    assert set(found) - set(listed) == {"app/services/artifact_persistence.py"}
    assert found["app/services/artifact_persistence.py"] == set(removed[1])


def test_a_recheck_writer_calls_the_recheck():
    modules = _modules()
    rechecked = [module for module, (cover, _, _) in WRITERS.items() if cover == RECHECK]
    assert sorted(rechecked) == ["app/services/artifact_persistence.py", "app/services/record_deletion.py"]
    for module in rechecked:
        assert module in _importers("app/services/evidence_basis_recheck.py"), module
        assert _calls(modules[module], "recheck_"), module


def test_a_deposit_workflow_hands_its_records_to_the_review_policy():
    modules = _modules()
    workflows = [module for module, (cover, _, _) in WRITERS.items() if cover == DEPOSIT_WORKFLOW]
    assert len(workflows) == 5
    for module in workflows:
        assert module.startswith("app/workflows/"), module
        assert "apply_review_policy" in _calls(modules[module], "apply_review_policy"), module


def test_a_deposit_service_only_inserts():
    modules = _modules()
    services = [module for module, (cover, _, _) in WRITERS.items() if cover == DEPOSIT_SERVICE]
    assert len(services) == 9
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

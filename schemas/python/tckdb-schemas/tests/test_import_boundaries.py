"""Boundary tests: ``tckdb_schemas`` must not import the backend.

Both a runtime check (``sys.modules`` after a fresh import in a
subprocess) and a static AST scan of every package source file.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys

PACKAGE_ROOT = pathlib.Path(__file__).resolve().parents[1] / "tckdb_schemas"

FORBIDDEN_PREFIXES = (
    "app",
    "backend",
    "fastapi",
    "sqlalchemy",
    "alembic",
    "rdkit",
    "requests",
    "httpx",
    "boto3",
    "minio",
)


# The ``chemistry`` subpackage is the one place that may import RDKit: it sits behind the ``chem`` extra, and the
# runtime test below checks that nothing outside it pulls RDKit in.
RDKIT_SUBPACKAGE = PACKAGE_ROOT / "chemistry"


def _forbidden(path: pathlib.Path) -> tuple[str, ...]:
    if RDKIT_SUBPACKAGE in path.parents:
        return tuple(name for name in FORBIDDEN_PREFIXES if name != "rdkit")
    return FORBIDDEN_PREFIXES


def _iter_python_files() -> list[pathlib.Path]:
    return sorted(PACKAGE_ROOT.rglob("*.py"))


def _package_parts(path: pathlib.Path) -> list[str]:
    """The dotted package a file sits in, as parts: what a relative import there is resolved against."""
    parts = list(path.relative_to(PACKAGE_ROOT.parent).with_suffix("").parts)
    return parts[:-1]


def _imported_modules(node: ast.AST, path: pathlib.Path) -> list[str]:
    """Every dotted module an import statement may bind, relative imports resolved."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    base = _package_parts(path)
    if node.level:
        base = base[: len(base) - (node.level - 1)]
        base = base + (node.module.split(".") if node.module else [])
    else:
        base = (node.module or "").split(".")
    dotted = ".".join(base)
    return [dotted] + [f"{dotted}.{alias.name}" for alias in node.names]


def test_no_forbidden_static_imports() -> None:
    """Scan every package file for forbidden imports via AST."""

    offenders: list[tuple[pathlib.Path, str]] = []
    for path in _iter_python_files():
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name.split(".", 1)[0]
                    if name in _forbidden(path):
                        offenders.append((path, alias.name))
            elif isinstance(node, ast.ImportFrom):
                if node.module is None:
                    continue
                root = node.module.split(".", 1)[0]
                if root in _forbidden(path):
                    offenders.append((path, node.module))
    assert not offenders, f"forbidden imports found: {offenders}"


def test_no_forbidden_runtime_imports() -> None:
    """Import the public surface in a clean subprocess and verify
    no forbidden modules are present in ``sys.modules`` afterwards.
    """
    code = (
        "import sys\n"
        "import tckdb_schemas\n"
        "import tckdb_schemas.workflows\n"
        "import tckdb_schemas.workflows.computed_species_upload\n"
        "import tckdb_schemas.workflows.computed_reaction_upload\n"
        "import tckdb_schemas.workflows.conformer_upload\n"
        "import tckdb_schemas.workflows.transition_state_upload\n"
        "import tckdb_schemas.workflows.transport_upload\n"
        "forbidden = (\n"
        "    'app', 'backend', 'fastapi', 'sqlalchemy', 'alembic',\n"
        "    'rdkit', 'requests', 'httpx', 'boto3', 'minio',\n"
        ")\n"
        "bad = [n for n in sys.modules if n.split('.', 1)[0] in forbidden]\n"
        "if bad:\n"
        "    print('FORBIDDEN:', bad)\n"
        "    raise SystemExit(1)\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"runtime isolation failed: stdout={result.stdout!r} "
        f"stderr={result.stderr!r}"
    )


def test_nothing_outside_chemistry_imports_it() -> None:
    """The chemistry subpackage needs RDKit, so only a caller that chose the extra may import it."""
    offenders = []
    for path in _iter_python_files():
        if RDKIT_SUBPACKAGE in path.parents:
            continue
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            for module in _imported_modules(node, path):
                if module == "tckdb_schemas.chemistry" or module.startswith("tckdb_schemas.chemistry."):
                    offenders.append((path.name, module))
    assert not offenders, f"imports of tckdb_schemas.chemistry from outside it: {offenders}"


def test_every_module_outside_chemistry_imports_without_rdkit() -> None:
    """Walk the whole package with RDKit hidden and import each module the chemistry subpackage does not own."""
    code = (
        "import importlib, pkgutil, sys\n"
        "sys.modules['rdkit'] = None\n"
        "import tckdb_schemas\n"
        "names = ['tckdb_schemas']\n"
        "names += [i.name for i in pkgutil.walk_packages(tckdb_schemas.__path__, 'tckdb_schemas.', onerror=lambda n: None)]\n"
        "failed = []\n"
        "checked = 0\n"
        "for name in names:\n"
        "    if name == 'tckdb_schemas.chemistry' or name.startswith('tckdb_schemas.chemistry.'):\n"
        "        continue\n"
        "    checked += 1\n"
        "    try:\n"
        "        importlib.import_module(name)\n"
        "    except Exception as error:\n"
        "        failed.append((name, repr(error)))\n"
        "print(checked, failed)\n"
        "raise SystemExit(1 if failed or checked < 50 else 0)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"

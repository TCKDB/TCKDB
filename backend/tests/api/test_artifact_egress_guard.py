"""Stored artifact bytes leave the process only through ``artifact_egress``.

The scan is static: it names every module under ``app/`` that can read stored
artifact bytes, and only the egress module and an explicit list of internal
readers may.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "app"

#: Names that hand back stored artifact bytes.
READER_NAMES = frozenset({"load_artifact_bytes", "_decoded_body"})
#: Method names that read an object from the store directly.
RAW_READ_METHODS = frozenset({"get_object"})

EGRESS = "services/artifact_egress.py"

#: Internal readers; each parses, verifies or archives the stored original and never serves it.
INTERNAL_READERS = frozenset(
    {
        "services/artifact_storage.py",
        "services/artifact_compression.py",
        "services/calculation_parameter_extraction.py",
        "services/input_geometry_extraction.py",
        "services/reproducibility_rubric.py",
        "services/software_release_version_fill.py",
        "services/archive/core.py",
        "scientific_checks/declarations.py",
    }
)
ALLOWED = INTERNAL_READERS | {EGRESS}


def reader_references(source: str) -> set[str]:
    """Every stored-bytes reader a module's source imports, names or calls."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            found.update(a.name for a in node.names if a.name in READER_NAMES)
        elif isinstance(node, ast.Name) and node.id in READER_NAMES:
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            if node.attr in READER_NAMES:
                found.add(node.attr)
            elif node.attr in RAW_READ_METHODS:
                found.add(f".{node.attr}(")
    return found


def imports_egress(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if (node.module or "").endswith("artifact_egress"):
                return True
            if node.module in {"app.services", "."} and any(a.name == "artifact_egress" for a in node.names):
                return True
        elif isinstance(node, ast.Import) and any(a.name.endswith("artifact_egress") for a in node.names):
            return True
    return False


def _modules() -> dict[str, str]:
    return {p.relative_to(APP).as_posix(): p.read_text() for p in sorted(APP.rglob("*.py"))}


def test_only_allowlisted_modules_read_stored_bytes() -> None:
    offenders = {
        rel: sorted(refs) for rel, source in _modules().items() if (refs := reader_references(source)) and rel not in ALLOWED
    }
    assert not offenders, f"modules reading stored artifact bytes outside artifact_egress: {offenders}"


def test_no_api_module_is_allowlisted() -> None:
    assert not [rel for rel in ALLOWED if rel.startswith("api/")]


def test_allowlist_has_no_stale_entries() -> None:
    modules = _modules()
    stale = [rel for rel in sorted(ALLOWED) if rel not in modules or not reader_references(modules[rel])]
    assert not stale, f"allowlisted modules that no longer read stored bytes: {stale}"


def test_the_scanner_flags_a_route_that_reads_bytes_directly() -> None:
    direct_import = "from app.services.artifact_storage import load_artifact_bytes\n\ndef route():\n    return load_artifact_bytes('a')\n"
    via_module = "from app.services import artifact_storage\n\ndef route():\n    return artifact_storage.load_artifact_bytes('a')\n"
    raw = "def route(client):\n    return client.get_object(Bucket='b', Key='k')['Body'].read()\n"
    private = "from app.services.artifact_storage import _decoded_body\n"
    assert reader_references(direct_import) == {"load_artifact_bytes"}
    assert reader_references(via_module) == {"load_artifact_bytes"}
    assert reader_references(raw) == {".get_object("}
    assert reader_references(private) == {"_decoded_body"}
    assert reader_references("def route():\n    return b'x'\n") == set()


@pytest.mark.parametrize("rel", sorted(INTERNAL_READERS))
def test_internal_readers_never_import_the_egress_module(rel: str) -> None:
    assert not imports_egress((APP / rel).read_text()), "internal readers must see stored bytes, not served bytes"

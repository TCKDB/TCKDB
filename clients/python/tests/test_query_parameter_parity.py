"""Every query parameter of a typed operation is a client argument, or is declared as one the client does not offer.

``tests/test_openapi_parity.py`` classifies operations. This file classifies what each typed operation can be sent:
the OpenAPI golden is the list of query parameters, and ``tckdb_client._parity`` maps each to the argument of the
typed method that sends it.
"""

from __future__ import annotations

import inspect

import pytest
from tckdb_client import TCKDBClient
from tckdb_client._parity import entries_with_status, find_openapi_golden, load_openapi


@pytest.fixture(scope="module")
def spec() -> dict:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return dict(load_openapi(path))


def test_every_golden_query_parameter_of_a_typed_operation_is_mapped(spec):
    from tckdb_client._parity import query_parameter_map

    mapped = {(m.method, m.path, m.name) for m in query_parameter_map(spec, TCKDBClient)}
    expected = {
        (entry.method, entry.path, p["name"])
        for entry in entries_with_status("typed")
        for p in spec["paths"][entry.path][entry.method.lower()].get("parameters", [])
        if p["in"] == "query"
    }
    assert len(expected) > 800, "the golden gave too few query parameters; this test must not pass vacuously"
    assert mapped == expected


def test_no_query_parameter_is_untriaged(spec):
    from tckdb_client._parity import diff_query_parameters

    diff = diff_query_parameters(spec, TCKDBClient)
    assert diff.ok, "\n" + diff.describe()


def test_the_reference_switch_is_a_real_argument_wherever_a_typed_route_declares_it(spec):
    from tckdb_client._parity import query_parameter_map

    switch = [m for m in query_parameter_map(spec, TCKDBClient) if m.name == "include_reference"]
    assert len(switch) > 80
    assert all(m.status in {"argument", "passthrough"} for m in switch), [
        m.operation for m in switch if m.status == "unexposed"
    ]


def test_the_switch_cannot_be_declared_unexposed():
    from tckdb_client._parity import unexposed_query_parameters

    assert "include_reference" not in {u.name for u in unexposed_query_parameters()}


def test_dropping_one_methods_parameter_is_caught(spec):
    """Kills: a typed method that loses a query argument its operation declares."""
    from tckdb_client._parity import diff_query_parameters

    original = TCKDBClient.search_thermo
    signature = inspect.signature(original)

    def search_thermo(self, **kwargs):  # pragma: no cover - never called
        return original(self, **kwargs)

    search_thermo.__signature__ = signature.replace(  # type: ignore[attr-defined]
        parameters=[p for name, p in signature.parameters.items() if name != "include_reference"]
    )
    client_class = type("StrippedClient", (TCKDBClient,), {"search_thermo": search_thermo})
    diff = diff_query_parameters(spec, client_class)
    assert not diff.ok
    assert {name for _, _, name, _ in diff.untriaged} == {"include_reference"}
    assert {path for _, path, _, _ in diff.untriaged} == {"/api/v1/scientific/thermo/search"}


def test_a_new_query_parameter_in_the_golden_fails_the_check(spec):
    from tckdb_client._parity import diff_query_parameters

    path = "/api/v1/scientific/species/search"
    operation = spec["paths"][path]["get"]
    mutated = {
        "paths": {
            **spec["paths"],
            path: {
                **spec["paths"][path],
                "get": {**operation, "parameters": [*operation["parameters"], {"name": "brand_new", "in": "query"}]},
            },
        }
    }
    diff = diff_query_parameters(mutated, TCKDBClient)
    assert not diff.ok
    assert ("GET", path, "brand_new", "search_species") in diff.untriaged


def test_every_unexposed_entry_names_a_parameter_the_method_really_lacks(spec):
    from tckdb_client._parity import diff_query_parameters

    diff = diff_query_parameters(spec, TCKDBClient)
    assert diff.stale == (), diff.stale


def test_every_unexposed_reason_is_substantive():
    from tckdb_client._parity import unexposed_query_parameters

    entries = unexposed_query_parameters()
    assert entries
    assert all(len(u.reason) >= 40 for u in entries)


def test_the_reference_paging_parameters_are_arguments_of_every_method_that_declares_them(spec):
    """Kills: declaring the paging of the reference list unexposed, which leaves its second page unreachable."""
    from tckdb_client._parity import query_parameter_map, unexposed_query_parameters

    paging = {"reference_offset", "reference_limit", "reference_cursor"}
    assert not paging & {u.name for u in unexposed_query_parameters()}
    mapped = [m for m in query_parameter_map(spec, TCKDBClient) if m.name in paging]
    assert len(mapped) >= 3 * 15
    assert all(m.status == "argument" for m in mapped), [(m.client_method, m.name) for m in mapped if m.status != "argument"]

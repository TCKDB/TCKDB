"""No scientific read serves an integer database id unless the caller opts in with ``include=internal_ids``.

Every ``/api/v1/scientific/*`` route except the ref-guard-exempt ones (``ref_guard.EXEMPT_ROUTE_PREFIXES``: meta,
releases, artifact download) is called over the curated-sweep world (``_curated_sweep_world``), the ``include=all``
twin of each route that takes ``include`` among them. Every key named ``id``, ``ids``, ending ``_id`` / ``_ids``, or
listed as a user-FK key by the stripper must hold no integer. The stripper's suffix test is not reused: a key it
misses is what this exists to find.

What stops the sweep passing on nothing:

* a positive control: the same crawl with the opt-in on must find integers, so the walker does see them;
* the species search response must show every ``*_summary`` section of an entry populated, derived from the schema, so
  a section the world or the crawl cannot reach, or a new one, fails here;
* the crawl must have reached a minimum number of variants, routes and ``include=all`` twins.
"""

from __future__ import annotations

from collections import defaultdict

from app.schemas.reads.scientific_species import SpeciesEntryScientificRecord
from tests.api.scientific._curated_sweep_analysis import parse_body
from tests.api.scientific._curated_sweep_crawl import enumerate_routes
from tests.api.scientific._curated_sweep_run import install_spy, run_pass
from tests.api.scientific._curated_sweep_world import build_sweep_world, give_writable_thermo
from tests.api.scientific._integer_id_keys import integer_id_leaks

BASE = "/api/v1/scientific"
#: Close to the measured crawl: 287 variants over 105 routes, 86 of them ``include=all`` twins.
MIN_VARIANTS = 270
MIN_ROUTES = 100
MIN_INCLUDE_ALL_TWINS = 80

#: The summary fields of an entry record, from the schema: each must be reachable and populated in the crawl.
SUMMARY_FIELDS = tuple(name for name in SpeciesEntryScientificRecord.model_fields if name.endswith("_summary"))


def _leaks(results) -> dict[tuple[str, str], set[str]]:
    """``{route key: {path, ...}}`` over every 200 response that holds an integer under an id-named key."""
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for (route, _label), result in results.items():
        if result.status != 200:
            continue
        kind, obj = parse_body(result.text)
        if kind == "text":
            continue
        for document in obj if kind == "ndjson" else [obj]:
            for path, _value in integer_id_leaks(document):
                found[route].add(path)
    return found


def _species_search_entries(results) -> list[dict]:
    entries = []
    for (route, _label), result in results.items():
        if route == ("GET", f"{BASE}/species/search") and result.status == 200:
            _, body = parse_body(result.text)
            entries += [e for record in body["records"] for e in record["entries"]]
    return entries


def test_no_scientific_read_serves_an_integer_id_without_the_opt_in(client, db_session, login_as, monkeypatch):
    """Kills: a response field holding a database primary key under a name the stripper does not recognise."""
    from app.api.config import settings

    world = build_sweep_world(db_session)
    give_writable_thermo(db_session, world)
    login_as(world.extra["curator"].id)
    specs = enumerate_routes(client.app)
    spy = install_spy(monkeypatch)

    default = run_pass(client, db_session, specs, world, spy, profile="exploratory")
    monkeypatch.setattr(settings, "allow_public_internal_ids", True)
    opted_in = run_pass(client, db_session, specs, world, spy, profile="exploratory", with_ids=True)
    monkeypatch.setattr(settings, "allow_public_internal_ids", False)

    assert len(default) >= MIN_VARIANTS, f"the crawl made only {len(default)} requests"
    assert len({route for route, _ in default}) >= MIN_ROUTES
    twins = [key for key in default if key[1].endswith("+include")]
    assert len(twins) >= MIN_INCLUDE_ALL_TWINS, f"only {len(twins)} include=all twins"
    assert not [key for key, r in default.items() if r.status >= 500], "a route failed with a server error"

    # Positive control: the opt-in crawl serves integer ids, so the walker is not blind.
    assert _leaks(opted_in), "no integer id found under the opt-in: the walker or the crawl sees nothing"

    leaks = _leaks(default)
    assert not leaks, "integer ids served without include=internal_ids:\n" + "\n".join(
        f"  {method} {path}: {sorted(paths)[:6]}" for (method, path), paths in sorted(leaks.items())
    )

    # Every summary of an entry is reached and populated, each naming its records.
    entries = [e for e in _species_search_entries(default) if any(e.get(name) for name in SUMMARY_FIELDS)]
    assert entries, "no species search response carried a section summary"
    for name in SUMMARY_FIELDS:
        assert any(e.get(name, {}).get("refs") for e in entries), f"{name} is never populated in the crawl"


def test_the_walker_flags_every_id_shaped_key_the_stripper_lists():
    """Kills: a walker that misses ``ids`` or a user-FK key such as ``reviewed_by``."""
    from app.services.scientific_read.internal_ids import _LITERAL_INTERNAL_KEYS

    for key in (*_LITERAL_INTERNAL_KEYS, "ids", "thermo_id", "calculation_ids"):
        assert integer_id_leaks({"records": [{key: 3}]}) == [(f"records[*].{key}", 3)], key
    assert integer_id_leaks({"records": [{"reviewed_by_ref": "usr_x", "n": 3}]}) == []

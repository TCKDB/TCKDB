"""Every product record on the scientific read surface states the licence it is shared under.

The block sits on each record beside its review badge. A record derived from ORCA output reads
``{"identifier": "CC-BY-NC-4.0", "notice_key": "orca-eula-2025-06", ...}``; every other record reads the default. The
notice text is carried once, in the response envelope's ``license_notices``, and is ``null`` when no record cites one.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import event

from app.db.models.kinetics import Kinetics
from app.db.models.network_pdep import NetworkKinetics
from app.services.data_license import DEFAULT_DATA_LICENSE, NC_LICENSE, ORCA_NOTICE_KEY, ORCA_NOTICE_TEXT
from app.services.scientific_read.ref_guard import SUBJECT_IDENTITY
from tests.services._orca_world import PLANTERS, make_world, release_of

pytestmark = pytest.mark.usefixtures("stamped_scientific")

BASE = "/api/v1/scientific"

#: kind -> (planter, ref prefix key in the JSON, model table class for the public ref, search path)
KINDS = {
    "thermo": ("thermo_own", "thermo_ref", "/thermo/search"),
    "kinetics": ("kinetics_own", "kinetics_ref", "/kinetics/search"),
    "statmech": ("statmech_own", "statmech_ref", "/statmech/search"),
    "transport": ("transport_own", "transport_ref", "/transport/search"),
    "network_solve": ("solve_barrier_calculation", "network_solve_ref", "/network-solves/search"),
    "network_kinetics": ("network_kinetics_via_solve", "network_kinetics_ref", "/network-kinetics/search"),
}


def _ref_of(db_session, kind: str, record_id: int) -> str:
    from app.db.models.network_pdep import NetworkSolve
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.db.models.transport import Transport

    model = {
        "thermo": Thermo,
        "kinetics": Kinetics,
        "statmech": Statmech,
        "transport": Transport,
        "network_solve": NetworkSolve,
        "network_kinetics": NetworkKinetics,
    }[kind]
    return db_session.get(model, record_id).public_ref


def _blocks(node, ref_key: str) -> dict[str, dict | None]:
    """Every object that carries ``ref_key`` and a ``license`` key, by ref."""
    found: dict[str, dict | None] = {}
    if isinstance(node, dict):
        if ref_key in node and "license" in node:
            found[node[ref_key]] = node["license"]
        for value in node.values():
            found.update(_blocks(value, ref_key))
    elif isinstance(node, list):
        for value in node:
            found.update(_blocks(value, ref_key))
    return found


def _plant(db_session, kind: str, world) -> str:
    _, record_id = PLANTERS[KINDS[kind][0]](world)
    return _ref_of(db_session, kind, record_id)


def _scope(db_session, kind: str, world) -> dict[str, str]:
    """The search filter a search of ``kind`` needs to name the world's subject."""
    from app.db.models.reaction import ReactionEntry
    from app.db.models.species import SpeciesEntry

    if kind in {"thermo", "statmech", "transport"}:
        return {"species_entry_ref": db_session.get(SpeciesEntry, world.species_entry.id).public_ref}
    if kind == "kinetics":
        return {"reaction_entry_ref": db_session.get(ReactionEntry, world.reaction_entry.id).public_ref}
    return {"network_solve": {"kind": "computed"}, "network_kinetics": {"model_kind": "plog"}}[kind]


def _two_programs(db_session, kind: str):
    """One ORCA record and one Gaussian record of ``kind`` on the same subject, and the search filter naming it."""
    world = make_world(db_session, "ORCA")
    other = replace(world, release=release_of(db_session, "Gaussian"))
    return _plant(db_session, kind, world), _plant(db_session, kind, other), _scope(db_session, kind, world)


ORCA_BLOCK = {"identifier": NC_LICENSE, "notice_key": ORCA_NOTICE_KEY, "derived_from_programs": ["ORCA"]}
PLAIN_BLOCK = {"identifier": DEFAULT_DATA_LICENSE, "notice_key": None, "derived_from_programs": []}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_list_record_carries_license_block(client, db_session, kind):
    orca, plain, scope = _two_programs(db_session, kind)
    resp = client.get(BASE + KINDS[kind][2], params={"limit": 50, **scope})
    assert resp.status_code == 200, resp.text
    blocks = _blocks(resp.json(), KINDS[kind][1])
    assert blocks[orca] == ORCA_BLOCK
    assert blocks[plain] == PLAIN_BLOCK
    assert resp.json()["license_notices"] == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_envelope_carries_no_notice_when_no_record_cites_one(client, db_session, kind):
    world = make_world(db_session, "Gaussian")
    plain = _plant(db_session, kind, world)
    body = client.get(BASE + KINDS[kind][2], params={"limit": 50, **_scope(db_session, kind, world)}).json()
    assert _blocks(body, KINDS[kind][1])[plain] == PLAIN_BLOCK
    assert "license_notices" in body and body["license_notices"] is None


def _detail(client, db_session, kind: str, program: str):
    """The detail read of one record of ``kind``, and its ref."""
    from app.db.models.reaction import ReactionEntry
    from app.db.models.species import SpeciesEntry

    world = make_world(db_session, program)
    _, record_id = PLANTERS[KINDS[kind][0]](world)
    ref = _ref_of(db_session, kind, record_id)
    if kind == "thermo":
        entry = db_session.get(SpeciesEntry, world.species_entry.id)
        return client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo"), ref
    if kind == "kinetics":
        entry = db_session.get(ReactionEntry, world.reaction_entry.id)
        return client.get(f"{BASE}/reaction-entries/{entry.public_ref}/kinetics"), ref
    path = {
        "statmech": "statmech",
        "transport": "transport",
        "network_solve": "network-solves",
        "network_kinetics": "network-kinetics",
    }[kind]
    return client.get(f"{BASE}/{path}/{ref}"), ref


@pytest.mark.parametrize("kind", sorted(KINDS))
@pytest.mark.parametrize(("program", "expected"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_detail_record_carries_license_block(client, db_session, kind, program, expected):
    resp, ref = _detail(client, db_session, kind, program)
    assert resp.status_code == 200, resp.text
    assert _blocks(resp.json(), KINDS[kind][1])[ref] == expected
    notices = resp.json()["license_notices"]
    assert notices == ({ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT} if program == "ORCA" else None)


def test_a_reference_tier_record_carries_the_block_too(client, db_session):
    """An item of ``reference_records`` is a product record like any other."""
    world = make_world(db_session, "ORCA")
    _, thermo_id = PLANTERS["thermo_own"](world)
    ref = _ref_of(db_session, "thermo", thermo_id)
    scope = _scope(db_session, "thermo", world)
    from sqlalchemy import update

    from app.db.models.common import EvidenceBasis
    from app.db.models.record_review import RecordReview

    db_session.execute(
        update(RecordReview).where(RecordReview.record_id == thermo_id).values(evidence_basis=EvidenceBasis.none)
    )
    resp = client.get(f"{BASE}/thermo/search", params={"include_reference": "true", "limit": 50, **scope})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    shown = _blocks(body.get("reference_records") or [], "thermo_ref")
    assert shown.get(ref) == ORCA_BLOCK, body.keys()
    assert body["license_notices"] == {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}


class _Statements:
    def __init__(self, bind):
        self.bind, self.licence, self.total = bind, 0, 0

    def __enter__(self):
        event.listen(self.bind, "before_cursor_execute", self._count)
        return self

    def __exit__(self, *exc):
        event.remove(self.bind, "before_cursor_execute", self._count)

    def _count(self, conn, cursor, statement, *_):
        self.total += 1
        if "WITH RECURSIVE roots" in statement:
            self.licence += 1


def test_license_stamp_adds_one_statement_per_page(client, db_session):
    world = make_world(db_session, "ORCA")
    for _ in range(6):
        _plant(db_session, "thermo", world)
    scope = _scope(db_session, "thermo", world)
    bind = db_session.get_bind()
    with _Statements(bind) as six:
        resp = client.get(f"{BASE}/thermo/search", params={"limit": 50, **scope})
    assert resp.status_code == 200 and len(resp.json()["records"]) == 6
    with _Statements(bind) as one:
        resp = client.get(f"{BASE}/thermo/search", params={"limit": 1, **scope})
    assert resp.status_code == 200 and len(resp.json()["records"]) == 1
    assert six.licence == 1 and one.licence == 1


def test_a_page_with_no_product_record_costs_no_licence_statement(client, db_session):
    with _Statements(db_session.get_bind()) as seen:
        resp = client.get(f"{BASE}/species/search", params={"smiles": "C", "limit": 5})
    assert resp.status_code == 200, resp.text
    assert seen.licence == 0


def test_every_product_subject_model_is_licensed():
    """A product record model added to the registry of subjects must be given a licence block."""
    from app.services.scientific_read.record_license import LICENSED_MODELS

    product_kinds = {"thermo", "kinetics", "statmech", "transport", "network_solve", "network_kinetics"}
    named = {cls.__name__ for cls in LICENSED_MODELS}
    product_subjects = {
        name
        for name, identity in SUBJECT_IDENTITY.items()
        if any(identity[-1].startswith(kind + "_ref") for kind in product_kinds)
    }
    # A search or selection row names its record through a nested model, which carries the block instead.
    wrapped = {"KineticsSearchRecord", "ThermoSearchRecord", "ScientificStatmechRecord", "ScientificTransportRecord", "ScientificNetworkSolveRecord", "ScientificNetworkKineticsRecord"}
    assert product_subjects - wrapped <= named, sorted(product_subjects - wrapped - named)
    assert len(named) >= 9


def _component_names(cls) -> set[str]:
    """The names OpenAPI may give ``cls``: its class name, or the module-prefixed one when two classes share it."""
    return {cls.__name__, f"{cls.__module__.replace('.', '__')}__{cls.__name__}"}


def _licensed_component_names() -> set[str]:
    """Every OpenAPI name of a licensed model or of a subclass of one (the reference-tier records, for example)."""
    from app.services.scientific_read.record_license import LICENSED_MODELS

    seen: set[type] = set()
    pending = list(LICENSED_MODELS)
    while pending:
        cls = pending.pop()
        if cls not in seen:
            seen.add(cls)
            pending.extend(cls.__subclasses__())
    return {name for cls in seen for name in _component_names(cls)}


def _responses_missing_notice(schema: dict, licensed: set[str]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """The 200 JSON responses that reach a licensed component and lack ``license_notices``, and every one checked."""
    components = schema["components"]["schemas"]

    def reaches(name: str, seen: set[str]) -> bool:
        if name in licensed:
            return True
        if name in seen or name not in components:
            return False
        seen.add(name)
        return any(reaches(ref, seen) for ref in _refs(components[name]))

    missing: list[tuple[str, str, str]] = []
    checked: list[str] = []
    for path, item in schema["paths"].items():
        if not path.startswith(BASE) or "export" in path or path.rstrip("/").endswith(("select", "manifest")) or "/releases" in path:
            continue
        for method, op in item.items():
            ok = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema")
            if not ok:
                continue
            for name in _refs(ok):
                if reaches(name, set()):
                    checked.append(name)
                    if "license_notices" not in components.get(name, {}).get("properties", {}):
                        missing.append((method.upper(), path, name))
    return missing, checked


def test_every_response_holding_a_licensed_record_can_carry_the_notice():
    """A notice that has nowhere to go is a response that ships ORCA-derived data without it."""
    from app.schemas.reads import scientific_calculation, scientific_species_calculations
    from main import app

    schema = app.openapi()
    components = schema["components"]["schemas"]
    licensed = _licensed_component_names()
    # Two classes are called CalculationCoreBlock, so OpenAPI names both by module; the guard must know those names.
    for cls in (scientific_calculation.CalculationCoreBlock, scientific_species_calculations.CalculationCoreBlock):
        assert _component_names(cls) - {"CalculationCoreBlock"} <= set(components), cls
        assert _component_names(cls) - {"CalculationCoreBlock"} <= licensed, cls

    missing, checked = _responses_missing_notice(schema, licensed)
    assert len(checked) > 15, "the walk found too few responses holding a licensed record to mean anything"
    assert not missing, missing


def test_the_guard_flags_a_response_that_embeds_a_calculation_block_without_notices():
    """Mutation check: a synthetic response embedding the module-named calculation block must be reported."""
    from app.schemas.reads import scientific_calculation

    block = f"{scientific_calculation.CalculationCoreBlock.__module__.replace('.', '__')}__CalculationCoreBlock"
    licensed = _licensed_component_names()
    assert block in licensed

    def schema(response_properties: dict) -> dict:
        return {
            "paths": {
                f"{BASE}/synthetic": {
                    "get": {
                        "responses": {
                            "200": {
                                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Synthetic"}}}
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "Synthetic": {"properties": response_properties},
                    block: {"properties": {}},
                }
            },
        }

    embeds = {"record": {"$ref": f"#/components/schemas/{block}"}}
    missing, checked = _responses_missing_notice(schema(embeds), licensed)
    assert checked == ["Synthetic"] and missing == [("GET", f"{BASE}/synthetic", "Synthetic")]
    missing, _ = _responses_missing_notice(schema({**embeds, "license_notices": {"type": "object"}}), licensed)
    assert missing == []


def _refs(node) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            out.append(ref.rsplit("/", 1)[-1])
        for value in node.values():
            out.extend(_refs(value))
    elif isinstance(node, list):
        for value in node:
            out.extend(_refs(value))
    return out

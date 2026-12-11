"""Every scientific route, under both profiles, names no reference-tier record.

The curated-sweep world holds, for every product type, hidden records the visible ones link to. Here the hidden product
records are made reference tier (their stored basis is lowered), so what a shown record links to is a reference record,
and every route is crawled under ``exploratory`` and ``curated``.

What keeps the test from passing over nothing:

* a positive control: before the records are lowered, every one of them is named by some wall-covered route;
* the crawl must reach many routes, and the echo must report a non-zero count on several;
* a route may answer only 200, or the 404 ``record_is_reference_tier`` for a request that itself names a reference record;
* the routes outside the wall are pinned by name.
"""

from __future__ import annotations

from sqlalchemy import select, update

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.network_pdep import NetworkKinetics
from app.db.models.record_review import RecordReview
from app.services.scientific_read import reference_tier
from tests.api.scientific._curated_sweep_analysis import fmt, parse_body, ref_leaks
from tests.api.scientific._curated_sweep_crawl import enumerate_routes, variants_for
from tests.api.scientific._curated_sweep_run import install_spy, run_pass
from tests.api.scientific._curated_sweep_world import build_sweep_world
from tests.api.scientific.test_curated_ref_sweep import EXPECTED_EXPLORATORY_SIGHTINGS

R = SubmissionRecordType
#: The kinds of hidden record that carry an evidence basis, and the type of review row each has.
PRODUCT_KINDS = {"thm": R.thermo, "kin": R.kinetics, "sm": R.statmech, "trn": R.transport, "nsolve": R.network_solve}

#: The routes outside the wall: selections, exports of a selection or of the whole population, and releases.
EXEMPT = frozenset(
    {
        ("POST", "/api/v1/scientific/export/cantera"),
        ("POST", "/api/v1/scientific/export/chemkin"),
        ("GET", "/api/v1/scientific/export/ml/reactions.ndjson"),
        ("GET", "/api/v1/scientific/export/ml/species.ndjson"),
        ("GET", "/api/v1/scientific/export/ndjson"),
        ("POST", "/api/v1/scientific/networks/{network_ref}/kinetics/export-selected"),
        ("POST", "/api/v1/scientific/networks/{network_ref}/kinetics/select"),
        ("POST", "/api/v1/scientific/networks/{network_ref}/kinetics/select/manifest"),
        ("POST", "/api/v1/scientific/reaction-entries/{reaction_entry_ref}/kinetics/select"),
        ("POST", "/api/v1/scientific/reaction-entries/{reaction_entry_ref}/kinetics/select/manifest"),
        ("GET", "/api/v1/scientific/releases"),
        ("GET", "/api/v1/scientific/releases/{release_handle}"),
        ("GET", "/api/v1/scientific/releases/{release_handle}/artifacts/{artifact_path}"),
        ("GET", "/api/v1/scientific/releases/{release_handle}/manifest"),
        ("GET", "/api/v1/scientific/releases/{release_handle}/selections"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/calculations/select"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/calculations/select/manifest"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/conformers/select"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/conformers/select/manifest"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/thermo/select"),
        ("POST", "/api/v1/scientific/species-entries/{species_entry_ref}/thermo/select/manifest"),
        ("POST", "/api/v1/scientific/statmech/select"),
        ("POST", "/api/v1/scientific/statmech/select/manifest"),
        ("POST", "/api/v1/scientific/transition-state-entries/{transition_state_entry_ref}/evidence/select"),
        ("POST", "/api/v1/scientific/transition-state-entries/{transition_state_entry_ref}/evidence/select/manifest"),
    }
)


#: Where a response may name a reference-tier record because the record is an input the subject was run with: a transport
#: record a solve cites. Each is a field of ``CITED_INPUT_FIELDS``.
CITED_INPUT_PATHS = (".collision_parameters[*].transport_ref",)


def _is_cited_input(path: str) -> bool:
    return path.endswith(CITED_INPUT_PATHS)


def test_the_routes_outside_the_wall_are_exactly_the_named_ones(client):
    """Kills: a route that quietly leaves the wall, or a new selection or export that is walled by accident."""
    exempt = {spec.key for spec in enumerate_routes(client.app) if reference_tier.tier_exempt(spec.path)}
    assert exempt == EXEMPT


def _lower_the_hidden_product_records(session, world) -> dict[str, str]:
    """Make every hidden product record reference tier. Returns key -> ref for them and for the fits of their solves."""
    lowered: dict[str, str] = {}
    solve_ids: set[int] = set()
    for key, row in world.hidden.items():
        kind = world.kind_of(key)
        if kind in PRODUCT_KINDS:
            session.execute(
                update(RecordReview)
                .where(RecordReview.record_type == PRODUCT_KINDS[kind], RecordReview.record_id == row.id)
                .values(evidence_basis=EvidenceBasis.none)
            )
            lowered[key] = row.public_ref
            if kind == "nsolve":
                solve_ids.add(row.id)
    session.flush()
    for key, row in world.hidden.items():
        if world.kind_of(key) == "nkin" and row.solve_id in solve_ids:
            lowered[key] = row.public_ref
    return lowered


def _request_text(specs, route, label, world) -> str:
    spec = next(s for s in specs if s.key == route)
    for variant in variants_for(spec, world, with_internal_ids=False):
        if variant.label == label:
            return variant.request_text
    return ""


def test_no_route_names_a_reference_tier_record_under_either_profile(client, db_session, login_as, monkeypatch):
    """Kills: a read that forgets the wall, a pointer left in a shown record, an echo that is never filled."""
    world = build_sweep_world(db_session)
    login_as(world.extra["curator"].id)
    specs = [spec for spec in enumerate_routes(client.app) if not reference_tier.tier_exempt(spec.path)]
    spy = install_spy(monkeypatch)

    before = run_pass(client, db_session, specs, world, spy, profile="exploratory")
    lowered = _lower_the_hidden_product_records(db_session, world)
    assert {world.kind_of(k) for k in lowered} == {*PRODUCT_KINDS, "nkin"}, "the world lacks a product type"

    failures: list[str] = []

    # -- positive control: before the change every lowered record is named by a wall-covered route -----------------
    named_before: dict[str, set[str]] = {}
    for (route, _label), result in before.items():
        for key, _path in ref_leaks(result.text, lowered, ""):
            named_before.setdefault(key, set()).add(route[1])
    for key in sorted(lowered):
        expected = {
            path
            for path in EXPECTED_EXPLORATORY_SIGHTINGS.get(key, set())
            if not reference_tier.tier_exempt(path)
        }
        if expected and key not in named_before:
            failures.append(f"positive control: {key} is named by no wall-covered route before it is lowered")

    # -- the crawl, after ------------------------------------------------------------------------------------------
    echoes = 0
    tier_404s = 0
    cited: dict[str, int] = {"exploratory": 0, "curated": 0}
    for profile in ("exploratory", "curated"):
        crawl = run_pass(client, db_session, specs, world, spy, profile=profile)
        assert len(crawl) > 150, f"{profile}: the crawl reached too little ({len(crawl)} requests)"
        for (route, label), result in crawl.items():
            request_text = _request_text(specs, route, label, world)
            if result.unplaceable is not None or result.status >= 500:
                failures.append(f"[{profile}] {fmt(route, label)} failed with {result.status} {result.unplaceable}")
                continue
            if result.status == 404 and reference_tier.REFERENCE_TIER_CODE in result.text:
                if not any(ref in request_text for ref in lowered.values()):
                    failures.append(f"[{profile}] {fmt(route, label)} answered a reference-tier 404 to a request naming none")
                tier_404s += 1
                detail = parse_body(result.text)[1].get("detail", "")
                if "not found" in detail.lower() or "exists" not in detail or "include_reference=true" not in detail:
                    failures.append(f"[{profile}] {fmt(route, label)} reference-tier 404 does not say the record exists: {detail!r}")
                continue
            if result.status != 200:
                failures.append(f"[{profile}] {fmt(route, label)} answered {result.status}; register inputs")
                continue
            for key, path in ref_leaks(result.text, lowered, request_text):
                if _is_cited_input(path):
                    cited[profile] += 1
                    continue
                failures.append(f"[{profile}] {fmt(route, label)} names reference record {key} @ {path}")
            kind, body = parse_body(result.text)
            if kind == "json" and isinstance(body, dict):
                tier = (body.get("request") or {}).get("reference_tier")
                if tier is not None and tier["not_shown"] > 0:
                    echoes += 1
    if not tier_404s:
        failures.append("positive control: no route answered the reference-tier 404, so its wording was not checked")
    if echoes < 4:
        failures.append(f"only {echoes} responses reported a non-zero reference count: the echo is not exercised")
    for profile, count in cited.items():
        if not count:
            failures.append(f"positive control: no solve read listed a cited reference-tier record under {profile}")
    assert not failures, "\n".join(failures)


def test_the_sweep_world_lowers_a_record_of_every_product_type(db_session):
    world = build_sweep_world(db_session)
    kinds = {world.kind_of(k) for k in world.hidden}
    assert set(PRODUCT_KINDS) | {"nkin"} <= kinds
    row = world.hidden[next(k for k in world.hidden if world.kind_of(k) == "sm")]
    review = db_session.scalar(select(RecordReview).where(RecordReview.record_type == R.statmech, RecordReview.record_id == row.id))
    assert review is not None, "a hidden product record keeps a review row, so lowering its basis is an update"
    assert NetworkKinetics is not None


#: Where a reference-tier record may be named when the request asked for the reference list.
REFERENCE_BLOCKS = ("reference_records[", "reference_entries[", "reference_results[", "reference_record.", "reference_items[")


def test_with_the_switch_reference_records_never_reach_records(client, db_session, login_as, monkeypatch):
    """Kills: a route that, with the switch, names a reference record anywhere but in the reference block."""
    world = build_sweep_world(db_session)
    login_as(world.extra["curator"].id)
    specs = [spec for spec in enumerate_routes(client.app) if not reference_tier.tier_exempt(spec.path)]
    spy = install_spy(monkeypatch)
    lowered = _lower_the_hidden_product_records(db_session, world)

    failures: list[str] = []
    sighted: dict[str, set[str]] = {}
    for profile in ("exploratory", "curated"):
        crawl = run_pass(client, db_session, specs, world, spy, profile=profile, include_reference=True)
        assert len(crawl) > 150, f"{profile}: the crawl reached too little ({len(crawl)} requests)"
        for (route, label), result in crawl.items():
            request_text = _request_text(specs, route, label, world)
            if result.unplaceable is not None or result.status >= 500:
                failures.append(f"[{profile}] {fmt(route, label)} failed with {result.status} {result.unplaceable}")
                continue
            if result.status == 404 and reference_tier.REFERENCE_TIER_CODE in result.text:
                continue
            if result.status != 200:
                failures.append(f"[{profile}] {fmt(route, label)} answered {result.status}")
                continue
            for key, path in ref_leaks(result.text, lowered, request_text):
                if path.startswith(REFERENCE_BLOCKS):
                    sighted.setdefault(world.kind_of(key), set()).add(route[1])
                elif _is_cited_input(path):
                    continue
                else:
                    failures.append(f"[{profile}] {fmt(route, label)} names reference record {key} @ {path}")
    for kind in (*PRODUCT_KINDS, "nkin"):
        if not sighted.get(kind):
            failures.append(f"positive control: no route listed a {kind} reference record under the switch")
    assert not failures, "\n".join(failures)


def test_the_count_only_routes_accept_the_switch_and_echo_the_count(client, db_session):
    """Composed reads accept the switch and keep their count; they carry no reference list."""
    from app.api.routes.scientific._reference import COUNT_ONLY_ROUTES
    from tests.services.scientific_read._reference_world import build_reference_world

    world = build_reference_world(db_session)
    reaction = world.extra["reaction_entry"].public_ref
    network = world.extra["network"].public_ref
    for url in (
        f"/api/v1/scientific/reaction-entries/{reaction}/full",
        f"/api/v1/scientific/reaction-entries/{reaction}/energy-profile",
        f"/api/v1/scientific/networks/{network}",
    ):
        response = client.get(url, params={"include_reference": "true"})
        assert response.status_code == 200, (url, response.text)
        body = response.json()
        assert not {"reference_records", "reference_pagination"} & set(body), url
        assert body["request"]["reference_tier"] is not None, url
    assert COUNT_ONLY_ROUTES

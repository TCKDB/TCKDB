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
                continue
            if result.status != 200:
                failures.append(f"[{profile}] {fmt(route, label)} answered {result.status}; register inputs")
                continue
            for key, path in ref_leaks(result.text, lowered, request_text):
                failures.append(f"[{profile}] {fmt(route, label)} names reference record {key} @ {path}")
            kind, body = parse_body(result.text)
            if kind == "json" and isinstance(body, dict):
                tier = (body.get("request") or {}).get("reference_tier")
                if tier is not None and tier["not_shown"] > 0:
                    echoes += 1
    if echoes < 4:
        failures.append(f"only {echoes} responses reported a non-zero reference count: the echo is not exercised")
    assert not failures, "\n".join(failures)


def test_the_sweep_world_lowers_a_record_of_every_product_type(db_session):
    world = build_sweep_world(db_session)
    kinds = {world.kind_of(k) for k in world.hidden}
    assert set(PRODUCT_KINDS) | {"nkin"} <= kinds
    row = world.hidden[next(k for k in world.hidden if world.kind_of(k) == "sm")]
    review = db_session.scalar(select(RecordReview).where(RecordReview.record_type == R.statmech, RecordReview.record_id == row.id))
    assert review is not None, "a hidden product record keeps a review row, so lowering its basis is an update"
    assert NetworkKinetics is not None

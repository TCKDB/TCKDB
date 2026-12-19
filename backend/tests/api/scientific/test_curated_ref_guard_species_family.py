"""The species-side route families withhold hidden refs under ``?profile=curated`` (and only there).

What this pins, beyond the all-routes sweep (``test_curated_ref_sweep.py``, which is enforce-only and covers
every route):

* **Leaks.** Every species-side route, crawled under ``curated`` with and without ``internal_ids``, names no hidden
  record by ref or by integer id, and answers 200. Without the guard this fails: the same crawl finds hidden refs
  and ids.
* **No substitution.** Curated is a withholding of exploratory on those routes: values equal or ``null``, lists only
  shorter.
* **No cascading hide.** A visible conformer observation whose group is hidden stays visible with ``conformer_group`` null. Widening
  the field alone is not enough: the guard also needs the block registered as a pointer, or the request fails closed.
* **Fail closed.** A hidden ref the guard cannot place still fails closed.
* **Counts follow the floor.** Availability flags, ``calculation_count`` and ``*_summary.refs`` on a species entry follow the curated
  floor, and are unchanged under exploratory.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import func, select, text

from app.db.models.calculation import Calculation
from app.db.models.common import CalculationType, ProfileRecommendation, ReadProfile, RecordReviewStatus
from app.db.models.common import SubmissionRecordType as R
from app.db.models.species import ConformerGroup
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.db.models.transport import Transport
from app.services.scientific_read import ref_guard
from app.services.scientific_read.profile import (
    EXPLORATORY,
    ResolvedReadProfile,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.species import (
    _compute_availability,
    _compute_section_refs,
    _listed_conformer_groups,
)
from tests.api.scientific._curated_families import SPECIES_SIDE_PREFIXES
from tests.api.scientific._curated_sweep_analysis import (
    id_leaks,
    parse_body,
    ref_leaks,
    withholding_violations,
)
from tests.api.scientific._curated_sweep_crawl import enumerate_routes, variants_for
from tests.api.scientific._curated_sweep_run import install_spy, run_pass
from tests.api.scientific._curated_sweep_world import build_sweep_world
from tests.services.scientific_read._factories import (
    make_calculation,
    make_conformer_group,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
    set_review,
    unbacked,
)

make_statmech = unbacked(make_statmech)
make_thermo_scalar = unbacked(make_thermo_scalar)
make_transport = unbacked(make_transport)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

BASE = "/api/v1/scientific"
CURATED = ResolvedReadProfile(profile=ReadProfile.curated, recommendation=ProfileRecommendation.approved_floor_only)
APPROVED = RecordReviewStatus.approved
UNDER_REVIEW = RecordReviewStatus.under_review


def _is_selection_document(path: str) -> bool:
    """Hashed, replayable documents (`./select`, `./relative-energies`, `./relative-energies/compare`, each with `/manifest`).

    They never pass the boundary hook (they stamp the profile and return), carry population counts that follow the
    floor by design, and get their own seam."""
    return path.endswith(
        (
            "/select",
            "/select/manifest",
            "/relative-energies",
            "/relative-energies/manifest",
            "/relative-energies/compare",
            "/relative-energies/compare/manifest",
        )
    )


def _in_species_side_family(path: str) -> bool:
    return ref_guard.route_matches(path, SPECIES_SIDE_PREFIXES) and not _is_selection_document(path)


def _species_side(specs):
    return [s for s in specs if _in_species_side_family(s.path)]


def _request_text(spec, world, label, *, ids):
    for variant in variants_for(spec, world, with_internal_ids=ids):
        if variant.label == label:
            return variant.request_text
    return ""


@pytest.mark.usefixtures("keep_withheld_roles")
def test_species_side_routes_name_no_hidden_record_under_curated(client, db_session, login_as, monkeypatch):
    """The crawl finds no ref or id leak on a world that holds every response shape.

    Also: no species-side route is left unplaceable (a 500 from ``RefGuardUnplaceable``), every request answers 200,
    and curated is only ever a withholding of exploratory (no sibling is substituted into a gap).

    Kills: not enabling a family; a family whose pointer class is missing (the request would fail closed, so this
    crawl would see a 500); a hide that substitutes a visible sibling; a crawl that visits nothing.
    """
    from app.api.config import settings

    world = build_sweep_world(db_session)
    login_as(world.extra["curator"].id)
    specs = _species_side(enumerate_routes(client.app))
    assert len(specs) > 25, "the species-side crawl is empty or truncated"
    spy = install_spy(monkeypatch)
    hidden = world.hidden_refs()

    exploratory = run_pass(client, db_session, specs, world, spy, profile="exploratory")
    world.withhold_hidden(db_session)  # the crawl above saw the records unlisted; from here they are withheld
    curated = run_pass(client, db_session, specs, world, spy, profile="curated")
    monkeypatch.setattr(settings, "allow_public_internal_ids", True)
    curated_ids = run_pass(client, db_session, specs, world, spy, profile="curated", with_ids=True)
    monkeypatch.setattr(settings, "allow_public_internal_ids", False)

    problems: list[str] = []
    for name, results in (("curated", curated), ("curated+ids", curated_ids)):
        for (route, label), r in results.items():
            if r.status != 200:
                problems.append(f"[{name}] {route} {label} answered {r.status} (unplaceable={r.unplaceable})")
            if r.unplaceable is not None:
                problems.append(f"[{name}] {route} {label} unplaceable {r.unplaceable}")
    for (route, label), r in curated.items():
        spec = next(s for s in specs if s.key == route)
        for key, path in ref_leaks(r.text, hidden, _request_text(spec, world, label, ids=False)):
            problems.append(f"hidden ref {key} at {route[1]} {path}")
    for (route, _label), r in curated_ids.items():
        for key, path in id_leaks(r.text, world):
            problems.append(f"hidden id {key} at {route[1]} {path}")
    for (route, label), c in curated.items():
        ekind, eobj = parse_body(exploratory[(route, label)].text)
        ckind, cobj = parse_body(c.text)
        if ekind == "json" and ckind == "json":
            problems.extend(f"not a withholding: {route[1]} {p}" for p in withholding_violations(eobj, cobj))
    # The guard really ran and really removed something on these routes.
    assert sum(len(r.applied_sites) for r in curated.values()) > 20, "the enabled guard withheld almost nothing"
    # And the exploratory pass still names the hidden records (the control that makes the curated zero mean something).
    exploratory_text = "\n".join(r.text for r in exploratory.values())
    for key in ("calc_h", "cg_h", "co_h", "tse_h", "thm_h"):
        assert hidden[key] in exploratory_text, f"positive control: {key} never named under exploratory"
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------------------
# No cascading hide, and fail closed: the owner block of a conformer observation
# ---------------------------------------------------------------------------


def _get(client, path, profile):
    params = {"profile": profile}
    response = client.get(f"{BASE}{path}", params=params)
    # Fail with the body, not with a KeyError two lines later: a one-off
    # statement timeout once surfaced as ``KeyError: 'records'``.
    assert response.status_code == 200, (path, params, response.status_code, response.text)
    return response


def test_a_visible_observation_of_a_hidden_group_stays_visible_with_the_group_blanked(client, db_session, login_as):
    """No cascading hide. The observation, its species and review are kept; only the group block goes.

    Kills: hiding the child (404 or dropped); leaving the group named; blanking the group when it is visible;
    touching exploratory.
    """
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    hidden_group = world.hidden["cg_h"].public_ref
    visible_group = world.visible["cg_v"].public_ref
    under_hidden = world.visible["co_v2"].public_ref
    under_visible = world.visible["co_v"].public_ref

    cur = _get(client, f"/conformer-observations/{under_hidden}", "curated")
    assert cur.status_code == 200, cur.text
    record = cur.json()["record"]
    assert record["conformer_group"] is None
    assert record["conformer_observation"]["conformer_observation_ref"] == under_hidden
    assert record["species"] and record["evidence_summary"] is not None
    assert hidden_group not in cur.text

    exp = _get(client, f"/conformer-observations/{under_hidden}", "exploratory")
    assert exp.json()["record"]["conformer_group"]["conformer_group_ref"] == hidden_group

    ok = _get(client, f"/conformer-observations/{under_visible}", "curated")
    assert ok.json()["record"]["conformer_group"]["conformer_group_ref"] == visible_group


def test_widening_the_owner_field_alone_still_fails_closed(client, db_session, login_as, monkeypatch):
    """Without the group block registered as a pointer the guard has nowhere to put
    a hidden group ref, so the request fails instead of leaking.

    Kills: the guard emitting the ref when it cannot place it; treating the nullable field as enough.
    """
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    from app.schemas.reads.scientific_conformer import ConformerGroupCoreBlock

    monkeypatch.setattr(ref_guard, "POINTER_MODELS", ref_guard.POINTER_MODELS - {ConformerGroupCoreBlock})
    with pytest.raises(ref_guard.RefGuardUnplaceable) as caught:
        _get(client, f"/conformer-observations/{world.visible['co_v2'].public_ref}", "curated")
    assert caught.value.ref_prefix == "cg"


# ---------------------------------------------------------------------------
# Availability flags, counts and summary refs follow the floor
# ---------------------------------------------------------------------------


def _entry_with(db_session, *, approved: bool):
    """A species entry owning one of each record the availability flags look at, all approved or none."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("D5A")))
    rows = {
        "thermo": (R.thermo, make_thermo_scalar(db_session, species_entry=entry)),
        "statmech": (R.statmech, make_statmech(db_session, species_entry=entry)),
        "transport": (R.transport, make_transport(db_session, species_entry=entry)),
        "conformers": (R.conformer_group, make_conformer_group(db_session, entry)),
        "calc": (R.calculation, make_calculation(db_session, type=CalculationType.opt, species_entry_id=entry.id)),
    }
    for record_type, row in rows.values():
        if approved:
            set_review(db_session, record_type=record_type, record_id=row.id, status=APPROVED)
        else:
            set_review(db_session, record_type=record_type, record_id=row.id, status=UNDER_REVIEW)
    return entry, {k: row for k, (_, row) in rows.items()}


def _under(profile, fn):
    token = set_current_read_profile(profile)
    try:
        return fn()
    finally:
        reset_current_read_profile(token)


def test_availability_counts_and_summary_refs_follow_the_curated_floor(client, db_session):
    """A species entry whose only records are hidden reports none under curated, and everything under exploratory.

    The exploratory expectation is computed here with plain queries, independent of the function under test, so it is
    the unguarded behaviour and not a restatement of the guarded code.

    Kills: counting hidden records under curated; filtering under exploratory (the default profile must stay
    byte-identical); a floor applied to only some of the five counts; summary refs that still list hidden records; a
    missing review row read as visible.
    """
    hidden_entry, hidden_rows = _entry_with(db_session, approved=False)
    shown_entry, shown_rows = _entry_with(db_session, approved=True)
    # A mixed entry: one approved and one hidden thermo; the flag stays true, the ref list holds only the approved one.
    mixed = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("D5M")))
    t_ok = make_thermo_scalar(db_session, species_entry=mixed)
    t_hid = make_thermo_scalar(db_session, species_entry=mixed, h298_kj_mol=-99.0)
    set_review(db_session, record_type=R.thermo, record_id=t_ok.id, status=APPROVED)
    # An entry with records and no review row at all reads as not_reviewed, hence hidden.
    bare = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("D5B")))
    make_thermo_scalar(db_session, species_entry=bare)
    make_calculation(db_session, type=CalculationType.sp, species_entry_id=bare.id)

    entries = [hidden_entry, shown_entry, mixed, bare]
    includes = {"thermo", "statmech", "transport", "conformers"}

    def compute():
        groups = _listed_conformer_groups(db_session, [e.id for e in entries])
        return (
            _compute_availability(db_session, entries, groups),
            _compute_section_refs(db_session, entries, includes, groups),
        )

    # Exploratory: what the plain unfiltered queries say.
    def plain_count(model, entry):
        return db_session.scalar(select(func.count(model.id)).where(model.species_entry_id == entry.id))

    availability, sections = _under(EXPLORATORY, compute)
    for entry in entries:
        a = availability[entry.id]
        assert a.has_thermo == bool(plain_count(Thermo, entry))
        assert a.has_statmech == bool(plain_count(Statmech, entry))
        assert a.has_transport == bool(plain_count(Transport, entry))
        assert a.has_conformers == bool(plain_count(ConformerGroup, entry))
        assert a.calculation_count == plain_count(Calculation, entry)
    assert hidden_entry.id in availability and availability[hidden_entry.id].calculation_count == 1
    assert sections[mixed.id]["thermo"].refs == [t_ok.public_ref, t_hid.public_ref]

    availability, sections = _under(CURATED, compute)
    gone = availability[hidden_entry.id]
    assert (gone.has_thermo, gone.has_statmech, gone.has_transport, gone.has_conformers, gone.calculation_count) == (
        False,
        False,
        False,
        False,
        0,
    )
    assert all(sections[hidden_entry.id][k].refs == [] for k in includes)
    kept = availability[shown_entry.id]
    assert (kept.has_thermo, kept.has_statmech, kept.has_transport, kept.has_conformers, kept.calculation_count) == (
        True,
        True,
        True,
        True,
        1,
    )
    assert sections[shown_entry.id]["thermo"].refs == [shown_rows["thermo"].public_ref]
    assert sections[shown_entry.id]["conformers"].refs == [shown_rows["conformers"].public_ref]
    assert availability[mixed.id].has_thermo is True
    assert sections[mixed.id]["thermo"].refs == [t_ok.public_ref]
    barely = availability[bare.id]
    assert (barely.has_thermo, barely.calculation_count) == (False, 0)
    assert hidden_rows  # the hidden entry really owns records


def test_species_search_flags_follow_the_floor_over_http(client, db_session, login_as):
    """The same, through ``GET /species/search``: the wire shows the floor under curated and not under exploratory.

    Kills: applying the floor in the service helper but not on the route that serialises it.
    """
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    entry, _ = _entry_with(db_session, approved=False)
    # The entry itself must pass the curated floor to be listed; only its records are hidden.
    set_review(db_session, record_type=R.species_entry, record_id=entry.id, status=APPROVED)
    set_review(db_session, record_type=R.species, record_id=entry.species_id, status=APPROVED)
    params = {"species_entry_ref": entry.public_ref, "include": "thermo,statmech,transport,conformers", "limit": 5}

    def availability(profile):
        r = client.get(f"{BASE}/species/search", params={**params, "profile": profile})
        assert r.status_code == 200, r.text
        (record,) = r.json()["records"]
        (entry_record,) = record["entries"]
        return entry_record

    exploratory = availability("exploratory")
    assert exploratory["availability"]["has_thermo"] is True
    assert exploratory["availability"]["calculation_count"] == 1
    assert (exploratory["availability"]["thermo_count"], exploratory["availability"]["statmech_count"]) == (1, 1)
    assert len(exploratory["thermo_summary"]["refs"]) == 1
    curated = availability("curated")
    assert curated["availability"] == {
        "has_thermo": False,
        "has_statmech": False,
        "has_transport": False,
        "has_conformers": False,
        "calculation_count": 0,
        "thermo_count": 0,
        "statmech_count": 0,
        "energy_levels": [],
        "energy_levels_more": 0,
    }
    assert curated["thermo_summary"]["refs"] == [] and curated["conformers_summary"]["refs"] == []


# ---------------------------------------------------------------------------
# A withheld ref takes its integer id and its endpoint with it
# ---------------------------------------------------------------------------


def _calc_detail(client, ref, profile):
    include = "energy_corrections,scf_stability,internal_ids"
    r = client.get(f"{BASE}/calculations/{ref}", params={"include": include, "profile": profile})
    assert r.status_code == 200, r.text
    return r.json()["record"]


def test_a_withheld_ref_takes_its_id_and_its_endpoint_with_it(client, db_session, login_as, monkeypatch):
    """The ref, the integer id beside it and the URL that names the same record are all null together.

    Two shapes, both with a visible calculation naming a hidden record: an SCF-stability row whose origin
    calculation is hidden (`source_calculation_ref` + `_id`), and an applied correction that targets a hidden TS entry
    (`target_record_ref` + `_id` + `target_endpoint`). The exploratory read is the control: all of them are present.

    Kills: blanking the ref but not the `_id` beside it; blanking the ref but not the endpoint URL; blanking
    everything under exploratory; a world that never builds the shape.
    """
    from app.api.config import settings

    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    monkeypatch.setattr(settings, "allow_public_internal_ids", True)
    ref = world.visible["calc_vopt"].public_ref
    hidden_calc, hidden_tse = world.hidden["calc_h"], world.hidden["tse_h"]

    exploratory = _calc_detail(client, ref, "exploratory")
    (scf,) = exploratory["scf_stability"]
    assert (scf["source_calculation_ref"], scf["source_calculation_id"]) == (hidden_calc.public_ref, hidden_calc.id)
    (corr,) = [c for c in exploratory["energy_corrections"] if c["target_record_ref"] == hidden_tse.public_ref]
    assert corr["target_record_id"] == hidden_tse.id
    assert corr["target_endpoint"].endswith(f"/{hidden_tse.public_ref}")

    curated = _calc_detail(client, ref, "curated")
    (scf,) = curated["scf_stability"]
    assert (scf["source_calculation_ref"], scf["source_calculation_id"]) == (None, None)
    withheld = [c for c in curated["energy_corrections"] if c["target_record_ref"] is None]
    assert len(withheld) == 1
    assert (withheld[0]["target_record_id"], withheld[0]["target_endpoint"]) == (None, None)
    assert hidden_tse.public_ref not in json.dumps(curated)


def _url_forms(hidden: str) -> dict[str, str]:
    """Every shape a URL naming ``hidden`` can take. Each must be withheld from a URL-valued field."""
    first = format(ord(hidden[0]), "02x")  # the first character, percent-encoded below
    base = f"{BASE}/transition-state-entries"
    return {
        "last segment": f"{base}/{hidden}",
        "trailing slash": f"{base}/{hidden}/",
        "query value": f"{base}/search?transition_state_entry_ref={hidden}",
        "query only": f"?target={hidden}",
        "fragment": f"{base}#{hidden}",
        "absolute": f"https://tckdb.example/api/v1/scientific/transition-state-entries/{hidden}",
        "middle segment": f"{BASE}/calculations/{hidden}/scan",
        "short path": f"/c/{hidden}",
        "path params": f"{base};ref={hidden}",
        "bare path params": f"{base};{hidden}",
        "encoded slash": f"/api%2Fv1%2Fscientific%2Fcalculations%2F{hidden}",
        "encoded ref": f"{base}/%{first}{hidden[1:]}",
        "double encoded ref": f"{base}/%25{first}{hidden[1:]}",
        "triple encoded ref": f"{base}/%2525{first}{hidden[1:]}",
        "trailing encoded newline": f"{base}/{hidden}%0a",
        "trailing raw newline": f"{base}/{hidden}\n",
        "whitespace in the query": f"{BASE}/calculations/{hidden}/scan?q=a b",
        "longer than 500 characters": "/" + "a/" * 300 + hidden,
    }


def _withhold_one(db_session, value, *, field="target_endpoint"):
    from pydantic import BaseModel

    class Row(BaseModel):
        target_endpoint: str | None = None  # registered as URL-valued (`*_endpoint`)
        note: str | None = None  # free text

    row = Row(**{field: value})
    ref_guard.withhold_in_model(db_session, row, profile=CURATED)
    return getattr(row, field)


def test_a_url_naming_a_hidden_record_is_withheld_like_the_ref(client, db_session):
    """Planner level: a URL-valued field that names a hidden ref anywhere is nulled, in every URL form.

    Query, fragment, absolute, middle-segment, short, ``;params`` (with and without ``=``), single, double and triple
    percent-encoding, a trailing newline (raw and ``%0a``), whitespace in the query and a URL over 500 characters are
    all read. None is emitted by an enabled family today; The ``/full`` route builds middle-segment URLs.

    Kills: reading only the last path segment; skipping the query or the fragment; keeping the 40-character shortcut
    for short paths; decoding once; not splitting ``;params``; ``$`` instead of ``\\Z`` and not splitting on
    whitespace; a length cap or a whitespace shortcut applied to a URL-valued field.
    """
    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["tse_h"].public_ref
    for form, url in _url_forms(hidden).items():
        assert _withhold_one(db_session, url) is None, f"{form}: {url!r} was kept"
    # A bare ref with a stray newline is that ref, in a free-text field too.
    for value in (f"{hidden}\n", f"\n{hidden}", f"{hidden}\r\n"):
        assert _withhold_one(db_session, value, field="note") is None, f"{value!r} was kept"


def test_a_url_valued_field_that_cannot_be_read_fails_closed(client, db_session):
    """A URL-valued field the guard cannot parse is refused, never kept; free text that merely looks like a URL
    is left alone.

    Kills: swallowing the parse error in a URL-valued field; raising on free text; a percent-encoding that never settles
    being kept (seven layers deep is refused, three is read).
    """
    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["tse_h"].public_ref
    for url in ("http://[::1", f"/x/%{'25' * 7}2F{hidden}"):
        with pytest.raises(ref_guard.RefGuardUnplaceable):
            _withhold_one(db_session, url)
    assert _withhold_one(db_session, "http://[::1", field="note") == "http://[::1"


def test_a_url_or_text_that_names_only_visible_records_is_kept(client, db_session):
    """The readers do not over-reach: visible refs, ordinary text and look-alikes are left alone.

    Kills: nulling every URL or every string; matching a ref-shaped token with the wrong prefix, length or a trailing
    suffix; treating a visible ref in a note as hidden; blanking text only because it contains ``%``.
    """
    world = build_sweep_world(db_session, withheld=True)
    hidden, visible = world.hidden["tse_h"].public_ref, world.visible["tse_v"].public_ref
    kept = [
        f"{BASE}/transition-state-entries/{visible}",
        f"{BASE}/calculations/{visible}/scan?x={visible}#{visible}",
        f"{BASE}/lookalike/lot_{hidden.split('_', 1)[1]}",  # an ungated prefix
        f"{BASE}/transition-state-entries/{hidden}x",  # wrong length
        f"{BASE}/transition-state-entries/{hidden.upper()}",  # uppercase is not a ref: no route resolves it
        "/api/v1/scientific/meta/software",
    ]
    for value in kept:
        assert _withhold_one(db_session, value) == value, value
    for value in (
        f"see {visible} for details",
        f"({visible}).",
        f"_{visible}_ and __{visible}__",
        f"{visible}_freq.log",
        "50% yield, 100%25 sure",
        f"{hidden}x is not a ref",  # an alphanumeric suffix: not a ref
        f"x{hidden} is not a ref",  # an alphanumeric prefix: not a ref
    ):
        assert _withhold_one(db_session, value, field="note") == value, value


def _hidden_text_forms(hidden: str) -> dict[str, str]:
    """Free text that names ``hidden``: each of these must be blanked whole."""
    first = format(ord(hidden[0]), "02x")
    return {
        "prose": f"duplicate of {hidden}",
        "punctuation": f"(see {hidden}).",
        "comma list": f"a,{hidden},b",
        "quoted": f'"{hidden}"',
        "a url in text": f"see https://x.example/calculations/{hidden}/scan?q=1 for details",
        "encoded": f"duplicate of %{first}{hidden[1:]}",
        "double encoded": f"duplicate of %25{first}{hidden[1:]}",
        "with newline": f"first line\n{hidden}\nlast line",
        "markdown italics": f"see _{hidden}_",
        "markdown bold": f"__{hidden}__",
        "file name": f"{hidden}_freq.log",
        "joined by an underscore": f"foo_{hidden}",
        "soft hyphen inside the ref": f"duplicate of {hidden[:6]}\u00ad{hidden[6:]}",
        "zero-width space inside the ref": f"duplicate of {hidden[:9]}\u200b{hidden[9:]}",
        "soft hyphen after decoding": f"duplicate of {hidden[:6]}%C2%AD{hidden[6:]}",
    }


def test_free_text_naming_a_hidden_record_is_blanked_whole(client, db_session):
    """A note, label or file name that names a hidden record is blanked as a whole field, never edited token by token.

    ``None`` when the field is nullable, ``""`` when it is required. Exploratory (no floor) is untouched, and so is
    text that names only visible records.

    Kills: leaving free text alone; partial redaction (which would show where the ref was); ``None`` written into a
    required field; reading only whole-string refs; not splitting on punctuation or not decoding.
    """
    from pydantic import BaseModel

    from app.schemas.reads.scientific_common import RecordReviewBadge

    class Row(BaseModel):
        review: RecordReviewBadge
        label: str  # required free text

    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["calc_h"].public_ref
    for form, body in _hidden_text_forms(hidden).items():
        row = Row(review=RecordReviewBadge(status="approved", note=body), label=body)
        ref_guard.withhold_in_model(db_session, row, profile=CURATED)
        assert row.review.note is None, f"{form}: the nullable note was kept: {row.review.note!r}"
        assert row.label == "", f"{form}: the required label was not emptied: {row.label!r}"
        untouched = Row(review=RecordReviewBadge(status="approved", note=body), label=body)
        ref_guard.withhold_in_model(db_session, untouched, profile=EXPLORATORY)
        assert untouched.review.note == body and untouched.label == body, f"{form}: exploratory was changed"


def test_a_review_note_naming_a_hidden_record_is_blanked_over_http(client, db_session, login_as):
    """The same, on a real response: a curator's note on a visible statmech that says "duplicate of <hidden calc>".

    Kills: a boundary hook that does not reach free text; blanking the note under exploratory.
    """
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    hidden = world.hidden["calc_h"].public_ref
    sm = world.visible["sm_v"]
    db_session.execute(
        text("UPDATE record_review SET note = :note WHERE record_type = 'statmech' AND record_id = :id"),
        {"note": f"duplicate of {hidden}, see notes", "id": sm.id},
    )
    db_session.expire_all()

    def note(profile):
        r = client.get(f"{BASE}/statmech/{sm.public_ref}", params={"profile": profile})
        assert r.status_code == 200, r.text
        return r.json()["record"]["statmech"]["review"]["note"], r.text

    exploratory_note, _ = note("exploratory")
    assert exploratory_note == f"duplicate of {hidden}, see notes"
    curated_note, curated_text = note("curated")
    assert curated_note is None
    assert hidden not in curated_text


def test_text_whose_encoding_never_settles_is_blanked_not_refused(client, db_session):
    """Free text that does not settle under percent-decoding is blanked, never an error (a depositor's odd text must
    not 500 a page), whether or not it names a ref.

    Kills: raising on free text; keeping an unsettled value; failing to blank a required field to ``""``.
    """
    from pydantic import BaseModel

    class Row(BaseModel):
        note: str | None = None
        label: str = ""

    build_sweep_world(db_session, withheld=True)
    odd = f"odd %{'25' * 7}2F text"
    row = Row(note=odd, label=odd)
    ref_guard.withhold_in_model(db_session, row, profile=CURATED)
    assert (row.note, row.label) == (None, "")
    plain = Row(note="odd %41 text", label="ok")  # settles in one round: kept
    ref_guard.withhold_in_model(db_session, plain, profile=CURATED)
    assert (plain.note, plain.label) == ("odd %41 text", "ok")


def test_a_literature_url_is_free_text_not_a_url_valued_field(client, db_session):
    """``LiteratureIdentifiers.url`` is depositor-supplied, so it is read as free text: a relative URL, or one with
    whitespace, that carries a hidden ref is blanked; a clean one is kept. It is never refused.

    Kills: making the field fail closed; treating it as server-built; keeping a relative or whitespace-bearing URL.
    """
    from app.schemas.reads.scientific_literature import LiteratureIdentifiers

    world = build_sweep_world(db_session, withheld=True)
    hidden, visible = world.hidden["calc_h"].public_ref, world.visible["calc_vf"].public_ref
    for url in (f"calculations/{hidden}", f"/x/{hidden} y", f"https://example.org/p?q=a b&r={hidden}", f"see {hidden}"):
        ids = LiteratureIdentifiers(doi="10.1/x", url=url)
        ref_guard.withhold_in_model(db_session, ids, profile=CURATED)
        assert ids.url is None and ids.doi == "10.1/x", url
    clean = LiteratureIdentifiers(url=f"https://example.org/calculations/{visible}")
    ref_guard.withhold_in_model(db_session, clean, profile=CURATED)
    assert clean.url == f"https://example.org/calculations/{visible}"


def test_an_empty_identity_with_nowhere_to_go_fails_closed(client, db_session):
    """Collapsing an emptied ``GeometryIdentity`` needs a nullable field to null; with none (a required field, a list)
    the guard refuses instead of emitting the empty shell. The nullable case is the control.

    Kills: ``continue`` instead of raising when the container is not a model or the field is not nullable.
    """
    from pydantic import BaseModel

    from app.schemas.reads.scientific_geometry import GeometryIdentity, GeometryIdentityOwnerRef

    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["tse_h"].public_ref

    def identity():
        owner = GeometryIdentityOwnerRef(kind="transition_state_entry", ref=hidden)
        return GeometryIdentity(ambiguous_owners=[owner])

    class Nullable(BaseModel):
        identity: GeometryIdentity | None = None

    class Required(BaseModel):
        identity: GeometryIdentity

    class InList(BaseModel):
        identities: list[GeometryIdentity]

    ok = Nullable(identity=identity())
    ref_guard.withhold_in_model(db_session, ok, profile=CURATED)
    assert ok.identity is None
    for payload in (Required(identity=identity()), InList(identities=[identity()])):
        with pytest.raises(ref_guard.RefGuardUnplaceable):
            ref_guard.withhold_in_model(db_session, payload, profile=CURATED)


def test_a_dry_run_reports_collapses_and_changes_nothing(client, db_session):
    """``apply=False`` reports what an applied run would do, collapse-empty sites included, and mutates nothing.

    Kills: a dry run that skips the collapse step; a dry run that mutates the payload.
    """
    from pydantic import BaseModel

    from app.schemas.reads.scientific_geometry import GeometryIdentity, GeometryIdentityOwnerRef

    class Holder(BaseModel):
        identity: GeometryIdentity | None = None

    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["tse_h"].public_ref
    owner = GeometryIdentityOwnerRef(kind="transition_state_entry", ref=hidden)
    payload = Holder(identity=GeometryIdentity(ambiguous_owners=[owner]))

    dry = ref_guard.withhold_in_model(db_session, payload, profile=CURATED, apply=False)
    assert [site.action for site in dry.sites] == ["delete_pointer", "collapse_empty"]
    assert payload.identity is not None and len(payload.identity.ambiguous_owners) == 1  # untouched

    real = ref_guard.withhold_in_model(db_session, payload, profile=CURATED)
    assert [site.action for site in real.sites] == [site.action for site in dry.sites]
    assert payload.identity is None


def test_an_identity_with_no_owner_left_is_not_emitted_at_all(client, db_session, login_as):
    """When every owner of a geometry is withheld, ``identity`` is null, as for a geometry with no owner.

    One hidden owning TS entry, and two hidden TS-entry owners of a shared geometry, both give ``identity: null`` (a
    client cannot tell "all withheld" from "no owner"). An ambiguous geometry with one visible owner left keeps its
    identity and lists only that owner. Exploratory is the control.

    Kills: emitting ``{kind: null, ambiguous_owners: []}`` or a bare ``kind`` with no block; collapsing an identity
    that still has a visible owner.
    """
    from tests.services.scientific_read._factories import make_geometry, make_transition_state_entry

    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    tse_h2 = make_transition_state_entry(db_session, transition_state=world.visible["ts_v"], multiplicity=6)
    shared = make_geometry(db_session)
    from tests.services.scientific_read._factories import attach_output_geometry

    for tse in (world.hidden["tse_h"], tse_h2):
        calc = make_calculation(db_session, type=CalculationType.sp, transition_state_entry_id=tse.id)
        attach_output_geometry(db_session, calculation=calc, geometry=shared)
        set_review(db_session, record_type=R.calculation, record_id=calc.id, status=APPROVED)
    # The second owner is created after the world: withheld like the first, so every owner of the shared geometry is.
    set_review(db_session, record_type=R.transition_state_entry, record_id=tse_h2.id, status=RecordReviewStatus.rejected)

    def identity(geometry, profile):
        r = client.get(f"{BASE}/geometries/{geometry.public_ref}", params={"profile": profile})
        assert r.status_code == 200, r.text
        return r.json()["identity"]

    for geometry in (world.extra["geometry_hidden_ts_entry"], shared):
        assert identity(geometry, "exploratory") is not None
        assert identity(geometry, "curated") is None
    assert len(identity(shared, "exploratory")["ambiguous_owners"]) == 2

    partial = identity(world.extra["geometry_ambiguous_owners"], "curated")
    assert partial is not None and partial["kind"] is None
    assert [o["kind"] for o in partial["ambiguous_owners"]] == ["species_entry"]


def test_ids_are_dropped_with_their_own_row_not_with_the_same_index(client, db_session):
    """``supporting_calculation_ids`` is matched to the dropped row by value.

    In step (``[h, v]`` for rows ``[h, v]``) the hidden id goes and the visible id stays. The same length in another
    order (``[v, h]`` for rows ``[h, v]``) is a list the guard cannot trust, so it fails closed instead of dropping
    the visible id and keeping the hidden one.

    Kills: deleting the aligned index without comparing the id to the row's; comparing lengths only; not deleting the
    id at all.
    """
    from pydantic import BaseModel

    from app.schemas.reads.scientific_species_calculations import CalculationProvenanceBlock, SupportingCalculationRef

    class Env(BaseModel):
        provenance: CalculationProvenanceBlock

    world = build_sweep_world(db_session, withheld=True)
    h, v = world.hidden["calc_h"], world.visible["calc_vf"]

    def block(ids):
        rows = [
            SupportingCalculationRef(calculation_id=h.id, calculation_ref=h.public_ref),
            SupportingCalculationRef(calculation_id=v.id, calculation_ref=v.public_ref),
        ]
        return Env(provenance=CalculationProvenanceBlock(supporting_calculation_ids=ids, supporting_calculations=rows))

    in_step = block([h.id, v.id])
    ref_guard.withhold_in_model(db_session, in_step, profile=CURATED)
    assert in_step.provenance.supporting_calculation_ids == [v.id]
    assert [r.calculation_ref for r in in_step.provenance.supporting_calculations] == [v.public_ref]

    with pytest.raises(ref_guard.RefGuardUnplaceable):
        ref_guard.withhold_in_model(db_session, block([v.id, h.id]), profile=CURATED)


def test_the_review_shapes_each_build_a_hidden_link_and_none_fails_closed(client, db_session, login_as):
    """Each shape that made a curated read fail in review is built by the world and answers 200 with the link gone.

    One request per shape, on the route the review named. A 500 here is a `RefGuardUnplaceable`: the block holding
    the hidden ref is not registered.

    Kills: removing any of the seven pointer registrations (the request fails closed); a world that stops building a
    shape (the exploratory control does not name the hidden record).
    """
    world = build_sweep_world(db_session, withheld=True)
    login_as(world.extra["curator"].id)
    hid = world.hidden
    shapes = [
        # (route, params, hidden record that must be named under exploratory and absent under curated)
        ("/species-calculations/search", {"species_entry_ref": world.extra["species_entry"].public_ref}, "calc_h"),
        ("/calculations/" + world.visible["calc_comp"].public_ref, {"include": "all"}, "calc_h"),
        ("/conformer-groups/" + world.visible["cg_v"].public_ref, {"include": "all"}, "calc_hgeo"),
        ("/conformer-observations/" + world.visible["co_v"].public_ref, {"include": "all"}, "calc_hgeo"),
        ("/conformers/search", {"conformer_group_ref": world.visible["cg_v"].public_ref, "include": "all"}, "calc_hgeo"),
        ("/geometries/" + world.extra["geometry_hidden_ts_entry"].public_ref, {}, "tse_h"),
        ("/geometries/" + world.extra["geometry_ambiguous_owners"].public_ref, {}, "tse_h"),
        ("/species-entries/" + world.extra["species_entry"].public_ref + "/thermo", {}, "calc_h"),
        ("/thermo/search", {"species_entry_ref": world.extra["species_entry"].public_ref}, "calc_h"),
    ]
    for route, params, key in shapes:
        ref = hid[key].public_ref
        exploratory = client.get(f"{BASE}{route}", params={**params, "profile": "exploratory"})
        assert exploratory.status_code == 200, (route, exploratory.text)
        assert ref in exploratory.text, f"{route}: the world does not build the shape (exploratory never names {key})"
        curated = client.get(f"{BASE}{route}", params={**params, "profile": "curated"})
        assert curated.status_code == 200, (route, curated.text)
        assert ref not in curated.text, f"{route}: curated still names {key}"


def test_a_required_field_that_is_exactly_a_hidden_ref_fails_closed(client, db_session):
    """A required free-text field whose whole value is a bare hidden ref is a ref in the wrong place, most likely a
    pointer the registry missed: it raises so the registry gets fixed, instead of being quietly emptied. The same
    value in a nullable field is nulled.

    Kills: treating a whole-value ref as free text and blanking it to ``""``.
    """
    from pydantic import BaseModel

    class Required(BaseModel):
        label: str

    class Nullable(BaseModel):
        label: str | None = None

    world = build_sweep_world(db_session, withheld=True)
    hidden = world.hidden["calc_h"].public_ref
    with pytest.raises(ref_guard.RefGuardUnplaceable):
        ref_guard.withhold_in_model(db_session, Required(label=hidden), profile=CURATED)
    nullable = Nullable(label=hidden)
    ref_guard.withhold_in_model(db_session, nullable, profile=CURATED)
    assert nullable.label is None

"""A level-of-theory fragment names its method and basis the way the catalogue does, and keeps the deposited spelling.

``method_name`` and ``basis_name`` are the catalogue's short names for what the stored ``method`` and ``basis`` spell,
``null`` when the catalogue has no entry. ``method``, ``basis``, ``display``, ``label`` and ``notation`` are unchanged.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import event

from app.db.models.common import CalculationType, StatmechCalculationRole
from app.schemas.reads.scientific_kinetics import KineticsReadRequest
from app.services.scientific_read.catalogue_names import CATALOGUE_NAMES_KEY
from app.services.scientific_read.kinetics import get_reaction_kinetics
from tests.api.scientific.test_level_programs_by_role import _kinetics_chain
from tests.services.scientific_read._factories import (
    attach_statmech_source_calculation,
    make_calculation,
    make_lot,
    make_software_release,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    next_inchi_key,
    unbacked,
)

make_statmech = unbacked(make_statmech)
make_thermo_scalar = unbacked(make_thermo_scalar)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

R = StatmechCalculationRole
OPT = ("wb97xd", "def2tzvp")
SP = ("dlpno-ccsd(t)-f12", "cc-pvtz-f12")


def _record(db_session, *, opt=OPT, sp=SP):
    """A statmech with an opt at ``opt`` and a single point at ``sp``, and the calculations it links."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("NAM")))
    release = make_software_release(db_session, name="orca", version="6.0.0")
    sm = make_statmech(db_session, species_entry=entry)
    calcs = []
    for ctype, (method, basis), role in ((CalculationType.opt, opt, R.opt), (CalculationType.sp, sp, R.sp)):
        lot = make_lot(db_session, method=method, basis=basis)
        calc = make_calculation(
            db_session, type=ctype, species_entry_id=entry.id, lot_id=lot.id, software_release_id=release.id
        )
        attach_statmech_source_calculation(db_session, statmech=sm, calculation=calc, role=role)
        calcs.append(calc)
    return entry, sm, calcs


def _statmech(client, sm):
    r = client.get(f"/api/v1/scientific/statmech/{sm.public_ref}", params={"profile": "exploratory"})
    assert r.status_code == 200, r.text
    return r.json()["record"]


def _fragments(node):
    """Every level-of-theory fragment anywhere in a response body."""
    if isinstance(node, dict):
        if "level_of_theory_ref" in node:
            yield node
        for value in node.values():
            yield from _fragments(value)
    elif isinstance(node, list):
        for item in node:
            yield from _fragments(item)


def test_a_catalogued_level_is_named_and_keeps_its_deposited_spelling(client, db_session):
    _, sm, _ = _record(db_session)
    levels = _statmech(client, sm)["levels"]
    geometry, energy = levels["geometry"], levels["energy"]
    assert (geometry["method_name"], geometry["basis_name"]) == ("ωB97X-D", "def2-TZVP")
    assert (energy["method_name"], energy["basis_name"]) == ("DLPNO-CCSD(T)-F12", "cc-pVTZ-F12")
    # The deposited spelling and everything built from it is untouched.
    assert (geometry["method"], geometry["basis"], geometry["display"]) == ("wb97xd", "def2tzvp", "wb97xd/def2tzvp")
    assert geometry["label"] == "wb97xd/def2tzvp"
    assert energy["display"] == "dlpno-ccsd(t)-f12/cc-pvtz-f12"
    assert levels["notation"] == "dlpno-ccsd(t)-f12/cc-pvtz-f12//wb97xd/def2tzvp"


def test_an_uncatalogued_method_and_basis_read_null_names_and_keep_the_stored_strings(client, db_session):
    _, sm, _ = _record(db_session, opt=("made-up-method", "aug-cc-pVTZ-F12"), sp=("made-up-method", "aug-cc-pVTZ-F12"))
    geometry = _statmech(client, sm)["levels"]["geometry"]
    assert (geometry["method_name"], geometry["basis_name"]) == (None, None)
    assert (geometry["method"], geometry["basis"]) == ("made-up-method", "aug-cc-pVTZ-F12")


def test_a_catalogued_method_with_an_uncatalogued_basis_is_named_for_the_method_only(client, db_session):
    _, sm, _ = _record(db_session, opt=("wb97xd", "aug-cc-pVTZ-F12"), sp=("wb97xd", None))
    levels = _statmech(client, sm)["levels"]
    assert (levels["geometry"]["method_name"], levels["geometry"]["basis_name"]) == ("ωB97X-D", None)
    assert (levels["energy"]["method_name"], levels["energy"]["basis_name"]) == ("ωB97X-D", None)


def test_an_alias_is_named_and_a_dispersion_folded_into_the_method_is_not(client, db_session):
    _, sm, _ = _record(db_session, opt=("wb97xd3", "6-31g*"), sp=("b3lyp-d3bj", "def2tzvp"))
    levels = _statmech(client, sm)["levels"]
    assert (levels["geometry"]["method_name"], levels["geometry"]["basis_name"]) == ("ωB97X-D3", "6-31G(d)")
    assert levels["energy"]["method_name"] is None
    assert levels["energy"]["method"] == "b3lyp-d3bj"


def test_the_method_name_is_the_short_name_the_method_page_serves(client, db_session):
    _, sm, _ = _record(db_session)
    energy = _statmech(client, sm)["levels"]["energy"]
    served = client.get("/api/v1/scientific/methods/dlpno-ccsd(t)-f12").json()["record"]["method"]
    assert energy["method_name"] == served["short_name"]
    basis = client.get("/api/v1/scientific/basis-sets/cc-pvtz-f12").json()["record"]["basis_set"]
    assert energy["basis_name"] == basis["short_name"]


def _kinetics_dump(db_session):
    chain = _kinetics_chain(db_session)
    response = get_reaction_kinetics(db_session, reaction_entry_id=chain.entry.id, request=KineticsReadRequest())
    return response.model_dump(mode="json")


@pytest.mark.parametrize("read", ["statmech", "calculation", "species_calculations", "kinetics"])
def test_every_kind_of_fragment_carries_both_names(client, db_session, read):
    entry, sm, (opt, _sp) = _record(db_session)
    if read == "statmech":
        body = _statmech(client, sm)
    elif read == "calculation":
        body = client.get(f"/api/v1/scientific/calculations/{opt.public_ref}").json()
    elif read == "species_calculations":
        found = client.get("/api/v1/scientific/species-calculations/search", params={"species_entry_ref": entry.public_ref})
        assert found.status_code == 200, found.text
        body = found.json()
        assert len(body["records"]) == 2
    else:
        body = _kinetics_dump(db_session)
    fragments = list(_fragments(body))
    assert fragments, "the read shows no level of theory, so the check would pass on nothing"
    for fragment in fragments:
        assert "method_name" in fragment and "basis_name" in fragment, fragment
    named = [f for f in fragments if f["method"] in ("wb97xd", "dlpno-ccsd(t)-f12")]
    assert named and all(f["method_name"] for f in named)


def test_a_declared_energy_level_is_named(db_session):
    chain = _kinetics_chain(db_session, declare_energy=True)
    response = get_reaction_kinetics(db_session, reaction_entry_id=chain.entry.id, request=KineticsReadRequest())
    declared = response.records[0].levels.declared_energy
    assert declared is not None
    assert (declared.method_name, declared.basis_name) == ("DLPNO-CCSD(T)-F12", "cc-pVTZ-F12")


def _catalogue_statements(db_session, call):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        if re.search(r"method_catalogue_key|basis_set_catalogue_key", statement):
            seen.append(statement)

    bind = db_session.get_bind()
    db_session.info.pop(CATALOGUE_NAMES_KEY, None)
    event.listen(bind, "before_cursor_execute", hook)
    try:
        out = call()
    finally:
        event.remove(bind, "before_cursor_execute", hook)
    return out, len(seen)


def test_the_names_cost_a_fixed_number_of_statements_whatever_the_page_size(client, db_session):
    entry, sm, _ = _record(db_session)
    for _ in range(50):
        make_thermo_scalar(db_session, species_entry=entry, statmech_id=sm.id)
    url = f"/api/v1/scientific/species-entries/{entry.id}/thermo"

    def read(limit):
        r = client.get(url, params={"limit": limit, "profile": "exploratory"})
        assert r.status_code == 200, r.text
        return r.json()["records"]

    one, one_count = _catalogue_statements(db_session, lambda: read(1))
    many, many_count = _catalogue_statements(db_session, lambda: read(50))
    assert (len(one), len(many)) == (1, 50)
    assert one_count <= 2 and many_count == one_count
    for record in many:
        assert record["levels"]["energy"]["method_name"] == "DLPNO-CCSD(T)-F12"
        assert record["levels"]["geometry"]["basis_name"] == "def2-TZVP"

"""A kinetics bundle carries the whole rate: every child row of the record, in the upload shape.

Each case deposits a record through the upload workflow, exports it, re-validates the bundle,
submits it, and compares the re-deposited record with the original: the child rows field by
field with ``==`` and the rate at a grid of (T, P) points.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

import pytest
from sqlalchemy.orm import Session

from app.chemistry.network_kinetics_eval import (
    PlogEntry,
    evaluate_chebyshev,
    evaluate_multi_plog,
    evaluate_plog,
    modified_arrhenius_k,
)
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from app.db.models.kinetics import Kinetics
from app.schemas.contribution_bundle_submit import SubmittedRecordAction, SubmittedRecordType
from app.schemas.workflows.contribution_bundle import ContributionBundle
from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.services.contribution_bundle_export import BundleExportOmission, export_kinetics_bundle
from app.workflows.contribution_bundle_submit import submit_contribution_bundle
from app.workflows.kinetics import persist_kinetics_upload

TEMPERATURES_K = (300.0, 800.0, 1500.0, 2000.0)
PRESSURES_BAR = (0.01, 0.5, 1.0, 10.0, 100.0)

REACTION = {
    "reactants": [
        {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
        {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
    ],
    "products": [{"species_entry": {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}}],
}
ARGON = {"smiles": "[Ar]", "charge": 0, "multiplicity": 1}
NITROGEN = {"smiles": "N#N", "charge": 0, "multiplicity": 1}


@contextmanager
def _isolated_session(db_engine) -> Iterator[Session]:
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


def _body(model_kind: str, **extra: Any) -> dict[str, Any]:
    """A kinetics upload with no scalar rate (the child rows carry it) unless ``extra`` gives one."""
    body: dict[str, Any] = {
        "reaction": REACTION,
        "scientific_origin": "computed",
        "model_kind": model_kind,
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
        "workflow_tool_release": {"name": "ARC", "version": "1.0.0"},
    }
    body.update(extra)
    return body


def _plog(index: int, pressure: float, a: float, **extra: Any) -> dict[str, Any]:
    return {"entry_index": index, "pressure_bar": pressure, "a": a, **extra}


def _cases() -> dict[str, dict[str, Any]]:
    return {
        "modified_arrhenius": _body(
            "modified_arrhenius",
            a=1.23e12,
            a_units="cm3_mol_s",
            n=0.5,
            t0_k=1.0,
            reported_ea=2.94,
            reported_ea_units="kcal_mol",
            degeneracy=2.0,
        ),
        "modified_arrhenius_third_body": _body(
            "modified_arrhenius",
            is_third_body=True,
            a=4.0e17,
            a_units="cm6_mol2_s",
            n=-1.0,
            reported_ea=0.0,
            reported_ea_units="kj_mol",
            third_body_efficiencies=[
                {"collider": ARGON, "efficiency": 0.7},
                {"collider": NITROGEN, "efficiency": 1.3},
            ],
        ),
        "plog": _body(
            "plog",
            a_units="cm3_mol_s",
            plog_entries=[
                _plog(1, 0.1, 1.0e12, n=0.25, ea_kj_mol=5.5),
                _plog(2, 1.0, 2.0e12, a_units="cm3_mol_s", n=0.5, ea_kj_mol=6.5),
                _plog(3, 1.0, 5.0e11, n=0.1, ea_kj_mol=7.5),
                _plog(4, 10.0, 3.0e13, a_units="cm3_mol_s"),
            ],
        ),
        "multi_plog": _body(
            "multi_plog",
            a_units="cm3_mol_s",
            plog_terms=[
                [
                    _plog(1, 0.1, 1.0e12, n=0.25, ea_kj_mol=5.5),
                    _plog(2, 1.0, 2.0e12, n=0.5, ea_kj_mol=6.5),
                    _plog(3, 10.0, 3.0e12, a_units="cm3_mol_s", n=0.75, ea_kj_mol=7.5),
                ],
                [
                    _plog(1, 0.01, 4.0e11, n=0.0, ea_kj_mol=1.5),
                    _plog(2, 1.0, 5.0e11, n=0.1, ea_kj_mol=2.5),
                    _plog(3, 100.0, 6.0e11, n=0.2, ea_kj_mol=3.5),
                ],
            ],
        ),
        "chebyshev": _body(
            "chebyshev",
            a_units="cm3_mol_s",
            chebyshev={
                "n_temperature": 3,
                "n_pressure": 2,
                "tmin_k": 300.0,
                "tmax_k": 2000.0,
                "pmin_bar": 0.01,
                "pmax_bar": 100.0,
                "coefficients": [[-12.3456789012345, 0.1234567890123], [1.5, -0.25], [0.0625, 0.03125]],
            },
        ),
        "multi_arrhenius": _body(
            "multi_arrhenius",
            a_units="cm3_mol_s",
            arrhenius_entries=[
                {
                    "entry_index": 1,
                    "a": 2.0e13,
                    "n": 0.0,
                    "reported_ea": 1.0,
                    "reported_ea_units": "kcal_mol",
                },
                {"entry_index": 2, "a": -1.0e11, "a_units": "cm3_mol_s", "n": 0.5},
                {"entry_index": 3, "a": 1.0e12, "reported_ea": 4.0, "reported_ea_units": "kj_mol"},
            ],
        ),
        "lindemann": _body(
            "lindemann",
            a=1.0e13,
            a_units="cm3_mol_s",
            n=0.5,
            reported_ea=10.0,
            reported_ea_units="kj_mol",
            falloff={"low_a": 3.0e18, "low_a_units": "cm6_mol2_s", "low_n": -1.0, "low_ea_kj_mol": 2.0, "note": "k0"},
            third_body_efficiencies=[{"collider": ARGON, "efficiency": 0.7}],
        ),
        "troe": _body(
            "troe",
            a=1.0e13,
            a_units="cm3_mol_s",
            n=0.5,
            reported_ea=10.0,
            reported_ea_units="kj_mol",
            falloff={
                "low_a": 3.0e18,
                "low_a_units": "cm6_mol2_s",
                "low_n": -1.0,
                "low_ea_kj_mol": 2.0,
                "troe_alpha": 0.62,
                "troe_t3": 100.0,
                "troe_t1": 9000.0,
                "troe_t2": 1.0e4,
                "note": "Troe fit",
            },
            third_body_efficiencies=[
                {"collider": ARGON, "efficiency": 0.7},
                {"collider": NITROGEN, "efficiency": 1.3},
            ],
        ),
        "sri": _body(
            "sri",
            a=1.0e13,
            a_units="cm3_mol_s",
            n=0.5,
            reported_ea=10.0,
            reported_ea_units="kj_mol",
            falloff={
                "low_a": 3.0e18,
                "low_a_units": "cm6_mol2_s",
                "sri_a": 0.45,
                "sri_b": 797.0,
                "sri_c": 979.0,
                "sri_d": 1.0,
                "sri_e": 0.0,
            },
        ),
    }


def _make_user(session: Session) -> AppUser:
    user = AppUser(username="bundle-rates", role=AppUserRole.user)
    session.add(user)
    session.flush()
    return user


def _plog_rows(kinetics: Kinetics) -> list[tuple]:
    return [
        (r.term_index, r.entry_index, r.pressure_bar, r.a, r.a_units, r.n, r.ea_kj_mol)
        for r in sorted(kinetics.plog_entries, key=lambda r: (r.term_index, r.entry_index))
    ]


def _rows(kinetics: Kinetics) -> dict[str, Any]:
    """Every stored rate field of a record, comparable with ``==``."""
    chebyshev = kinetics.chebyshev
    falloff = kinetics.falloff
    return {
        "scalar": (
            kinetics.model_kind,
            kinetics.a,
            kinetics.a_units,
            kinetics.n,
            kinetics.t0_k,
            kinetics.ea_kj_mol,
            kinetics.is_third_body,
            kinetics.tmin_k,
            kinetics.tmax_k,
            kinetics.degeneracy,
        ),
        "arrhenius": [
            (r.entry_index, r.a, r.a_units, r.n, r.ea_kj_mol)
            for r in sorted(kinetics.arrhenius_entries, key=lambda r: r.entry_index)
        ],
        "plog": _plog_rows(kinetics),
        "chebyshev": None
        if chebyshev is None
        else (
            chebyshev.n_temperature,
            chebyshev.n_pressure,
            chebyshev.tmin_k,
            chebyshev.tmax_k,
            chebyshev.pmin_bar,
            chebyshev.pmax_bar,
            [list(row) for row in chebyshev.coefficients],
        ),
        "falloff": None
        if falloff is None
        else (
            falloff.low_a,
            falloff.low_a_units,
            falloff.low_n,
            falloff.low_ea_kj_mol,
            falloff.troe_alpha,
            falloff.troe_t3,
            falloff.troe_t1,
            falloff.troe_t2,
            falloff.sri_a,
            falloff.sri_b,
            falloff.sri_c,
            falloff.sri_d,
            falloff.sri_e,
            falloff.note,
        ),
        "third_body": sorted(
            (t.collider_species.public_ref, t.efficiency) for t in kinetics.third_body_efficiencies
        ),
    }


def _plog_terms(kinetics: Kinetics) -> list[list[PlogEntry]]:
    terms: dict[int, list[PlogEntry]] = {}
    for r in sorted(kinetics.plog_entries, key=lambda r: (r.term_index, r.entry_index)):
        terms.setdefault(r.term_index, []).append(
            PlogEntry(
                pressure_bar=r.pressure_bar,
                a=r.a,
                n=r.n if r.n is not None else 0.0,
                ea_kj_mol=r.ea_kj_mol if r.ea_kj_mol is not None else 0.0,
                a_units=(r.a_units or kinetics.a_units).value if (r.a_units or kinetics.a_units) else None,
            )
        )
    return list(terms.values())


def _rate_grid(kinetics: Kinetics) -> list[float]:
    """The record's k at the (T, P) grid, by model kind."""
    kind = kinetics.model_kind.value
    if kind == "plog":
        (entries,) = _plog_terms(kinetics)
        return [
            evaluate_plog(t, p, entries=entries, tmin_k=kinetics.tmin_k, tmax_k=kinetics.tmax_k).k
            for t in TEMPERATURES_K
            for p in PRESSURES_BAR
        ]
    if kind == "multi_plog":
        terms = _plog_terms(kinetics)
        return [
            evaluate_multi_plog(t, p, terms=terms, tmin_k=kinetics.tmin_k, tmax_k=kinetics.tmax_k).k
            for t in TEMPERATURES_K
            for p in PRESSURES_BAR
        ]
    if kind == "chebyshev":
        c = kinetics.chebyshev
        assert c is not None
        return [
            evaluate_chebyshev(
                t,
                p,
                coefficients=c.coefficients,
                tmin_k=c.tmin_k,
                tmax_k=c.tmax_k,
                pmin_bar=c.pmin_bar,
                pmax_bar=c.pmax_bar,
            ).k
            for t in TEMPERATURES_K
            for p in PRESSURES_BAR
        ]
    if kind == "multi_arrhenius":
        return [
            sum(
                modified_arrhenius_k(t, a=r.a, n=r.n or 0.0, ea_kj_mol=r.ea_kj_mol or 0.0)
                for r in kinetics.arrhenius_entries
            )
            for t in TEMPERATURES_K
        ]
    return [
        modified_arrhenius_k(t, a=kinetics.a, n=kinetics.n or 0.0, ea_kj_mol=kinetics.ea_kj_mol or 0.0)
        for t in TEMPERATURES_K
    ]


def _round_trip(
    session: Session, request_body: dict[str, Any]
) -> tuple[Kinetics, Kinetics, list[BundleExportOmission]]:
    original = persist_kinetics_upload(session, KineticsUploadRequest(**request_body))
    session.flush()

    omissions: list[BundleExportOmission] = []
    bundle = export_kinetics_bundle(
        session,
        kinetics_ids=[original.id],
        title="Rate round trip",
        summary="Every rate row of one record.",
        exporter_label="tester",
        omissions=omissions,
    )
    revalidated = ContributionBundle.model_validate(bundle.model_dump(mode="json"))
    result = submit_contribution_bundle(session, revalidated, actor=_make_user(session))
    session.flush()

    (imported,) = [
        r
        for r in result.records
        if r.record_type is SubmittedRecordType.kinetics and r.action is SubmittedRecordAction.imported
    ]
    assert imported.record_id != original.id
    copy = session.get(Kinetics, imported.record_id)
    assert copy is not None
    return original, copy, omissions


@pytest.mark.parametrize("case", list(_cases()))
def test_the_re_deposited_rate_equals_the_original(db_engine, case: str) -> None:
    with _isolated_session(db_engine) as session:
        original, copy, omissions = _round_trip(session, _cases()[case])

        assert _rows(copy) == _rows(original)
        assert _rate_grid(copy) == _rate_grid(original)
        assert omissions == []


def test_a_multi_plog_exports_its_terms_not_a_flat_table(db_engine) -> None:
    with _isolated_session(db_engine) as session:
        original = persist_kinetics_upload(session, KineticsUploadRequest(**_cases()["multi_plog"]))
        session.flush()
        bundle = export_kinetics_bundle(
            session, kinetics_ids=[original.id], title="t", summary="s", exporter_label="tester"
        )
        upload = bundle.records.kinetics_uploads[0]

        assert upload.plog_entries == []
        assert [[e.entry_index for e in term] for term in upload.plog_terms] == [[1, 2, 3], [1, 2, 3]]
        assert [[e.pressure_bar for e in term] for term in upload.plog_terms] == [[0.1, 1.0, 10.0], [0.01, 1.0, 100.0]]


def test_a_plain_plog_exports_a_flat_table(db_engine) -> None:
    with _isolated_session(db_engine) as session:
        original = persist_kinetics_upload(session, KineticsUploadRequest(**_cases()["plog"]))
        session.flush()
        bundle = export_kinetics_bundle(
            session, kinetics_ids=[original.id], title="t", summary="s", exporter_label="tester"
        )
        upload = bundle.records.kinetics_uploads[0]

        assert upload.plog_terms == []
        assert [e.entry_index for e in upload.plog_entries] == [1, 2, 3, 4]


def test_a_sum_term_activation_energy_is_exported_in_kj_mol(db_engine) -> None:
    with _isolated_session(db_engine) as session:
        original = persist_kinetics_upload(session, KineticsUploadRequest(**_cases()["multi_arrhenius"]))
        session.flush()
        bundle = export_kinetics_bundle(
            session, kinetics_ids=[original.id], title="t", summary="s", exporter_label="tester"
        )
        terms = bundle.records.kinetics_uploads[0].arrhenius_entries
        stored = sorted(original.arrhenius_entries, key=lambda r: r.entry_index)

        assert [t.reported_ea for t in terms] == [stored[0].ea_kj_mol, None, stored[2].ea_kj_mol]
        assert [t.reported_ea_units for t in terms][1] is None
        assert all(t.reported_ea_units.value == "kj_mol" for t in (terms[0], terms[2]))
        assert terms[1].a == -1.0e11

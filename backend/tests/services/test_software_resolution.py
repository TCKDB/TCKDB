from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.software import Software, SoftwareRelease
from app.schemas.fragments.refs import SoftwareReleaseRef
from app.services.software_resolution import resolve_software_release_ref


def test_resolve_software_release_ref_consolidates_same_software_and_release(
    db_conn,
) -> None:
    with Session(db_conn) as session:
        with session.begin():
            first = resolve_software_release_ref(
                session,
                SoftwareReleaseRef(
                    name="orca",
                    version="5.0.4",
                    revision="4e2c7d8",
                ),
            )
            second = resolve_software_release_ref(
                session,
                SoftwareReleaseRef(
                    name="ORCA",
                    version="5.0.4",
                    revision="4e2c7d8",
                ),
            )

            assert first.id == second.id

            software = session.scalar(
                select(Software).where(Software.id == first.software_id)
            )
            assert software is not None
            assert software.name == "ORCA"

            release = session.scalar(
                select(SoftwareRelease).where(SoftwareRelease.id == first.id)
            )
            assert release is not None
            assert release.version == "5.0.4"
            assert release.revision == "4e2c7d8"

            software_count = session.scalar(
                select(func.count())
                .select_from(Software)
                .where(Software.id == first.software_id)
            )
            release_count = session.scalar(
                select(func.count())
                .select_from(SoftwareRelease)
                .where(
                    SoftwareRelease.software_id == first.software_id,
                    SoftwareRelease.version == "5.0.4",
                    SoftwareRelease.revision == "4e2c7d8",
                    SoftwareRelease.build.is_(None),
                )
            )
            assert software_count == 1
            assert release_count == 1


def test_resolve_software_release_ref_reuses_software_but_splits_versions(
    db_conn,
) -> None:
    first_version = "test-9.9.1"
    second_version = "test-9.9.2"

    with Session(db_conn) as session:
        with session.begin():
            existing_software = session.scalar(
                select(Software).where(Software.name == "ORCA")
            )
            existing_release_count = 0
            if existing_software is not None:
                existing_release_count = session.scalar(
                    select(func.count())
                    .select_from(SoftwareRelease)
                    .where(SoftwareRelease.software_id == existing_software.id)
                )

            first = resolve_software_release_ref(
                session,
                SoftwareReleaseRef(
                    name="ORCA",
                    version=first_version,
                ),
            )
            second = resolve_software_release_ref(
                session,
                SoftwareReleaseRef(
                    name="orca",
                    version=second_version,
                ),
            )

            assert first.id != second.id
            assert first.software_id == second.software_id

            software = session.scalar(
                select(Software).where(Software.id == first.software_id)
            )
            assert software is not None
            assert software.name == "ORCA"

            releases = session.scalars(
                select(SoftwareRelease).where(
                    SoftwareRelease.software_id == first.software_id
                )
            ).all()
            versions = {release.version for release in releases}
            assert first_version in versions
            assert second_version in versions

            software_count = session.scalar(
                select(func.count())
                .select_from(Software)
                .where(Software.id == first.software_id)
            )
            release_count = session.scalar(
                select(func.count())
                .select_from(SoftwareRelease)
                .where(SoftwareRelease.software_id == first.software_id)
            )
            assert software_count == 1
            assert release_count == existing_release_count + 2


# --- trailing version token: linear, and the same answer as the regex it replaced -------------------------


def _old_strip_trailing_version(folded: str) -> str:
    import re

    return re.sub(r"[\s._-]+v?\d[\w.+-]*$", "", folded, flags=re.IGNORECASE)


@pytest.mark.parametrize(
    "name",
    [
        "arc 1.1.0", "arc-1.1.0", "arc_v3", "arc v3.0", "rmg-py 3.2.0", "orca 6.1.0", "archem", "arc v",
        "arc 1.1.0 beta", "arc 1.1.0-rc1+build", "a--1", "a.1", "a v1 v2", "arc  v3", "arc-1é",
        "arc ٣", "arc 1 x", "1", " ", "", "v1", "-1", "a -1",
    ],
    ids=repr,
)
def test_trailing_version_strip_agrees_with_the_regex_it_replaced(name: str) -> None:
    from app.services.software_resolution import _strip_trailing_version

    folded = " ".join(name.split()).lower()
    assert _strip_trailing_version(folded) == _old_strip_trailing_version(folded)


def test_trailing_version_strip_agrees_with_the_regex_on_random_names() -> None:
    import random

    from app.services.software_resolution import _strip_trailing_version

    rng = random.Random(7)
    alphabet = ["a", "b", "1", "v", " ", "_", ".", "-", "+", "é", "3", "x", "(", "²", "٣"]
    for _ in range(20_000):
        folded = " ".join("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12))).split()).lower()
        assert _strip_trailing_version(folded) == _old_strip_trailing_version(folded), folded


@pytest.mark.parametrize(
    "name",
    ["a" + "_" * 200_000 + "b", "a-" + "1-" * 100_000 + " x", "a" + "-1" * 100_000],
    ids=["underscores", "digits", "long-token"],
)
def test_trailing_version_strip_is_fast_on_long_runs(name: str) -> None:
    import time

    from app.services.software_resolution import _strip_trailing_version

    started = time.perf_counter()
    _strip_trailing_version(name)
    # Catches a blow-up, not runner load: the linear code takes about 0.02 s on these inputs, and the regex it replaced
    # takes about 4 s on only a tenth of the first one (it is quadratic: hundreds of seconds at this size).
    assert time.perf_counter() - started < 2.0


def test_case_variants_of_an_unaliased_name_resolve_to_one_software(db_conn) -> None:
    with Session(db_conn) as session:
        with session.begin():
            first = resolve_software_release_ref(session, SoftwareReleaseRef(name="Psi4", version="1.9.1"))
            second = resolve_software_release_ref(session, SoftwareReleaseRef(name="PSI4", version="1.9.1"))
            third = resolve_software_release_ref(session, SoftwareReleaseRef(name=" psi4 ", version="1.9.1"))

            assert first.id == second.id == third.id
            assert first.software.name == "Psi4"
            count = session.scalar(select(func.count()).select_from(Software).where(func.lower(Software.name) == "psi4"))
            assert count == 1


def test_insert_conflict_retry_finds_the_existing_case_variant(db_conn, monkeypatch) -> None:
    from app.services import software_resolution

    real_find = software_resolution.find_software_by_name
    with Session(db_conn) as session:
        with session.begin():
            existing = software_resolution.resolve_software(session, "Psi4")
            calls = {"n": 0}

            def blind_first_lookup(sess, name):
                calls["n"] += 1
                return None if calls["n"] == 1 else real_find(sess, name)

            monkeypatch.setattr(software_resolution, "find_software_by_name", blind_first_lookup)
            again = software_resolution.resolve_software(session, "PSI4")

            assert calls["n"] == 2
            assert again.id == existing.id


def test_insert_conflict_with_no_matching_row_raises_instead_of_returning_none(db_conn, monkeypatch) -> None:
    from app.services import software_resolution

    with Session(db_conn) as session:
        with session.begin():
            software_resolution.resolve_software(session, "Psi4")
            monkeypatch.setattr(software_resolution, "find_software_by_name", lambda sess, name: None)
            with pytest.raises(RuntimeError, match="uniqueness constraint"):
                software_resolution.resolve_software(session, "PSI4")


@pytest.mark.parametrize("name", ["ΑΣ", "İxx"])
def test_a_name_whose_python_and_sql_case_folds_differ_resolves_to_one_software(db_conn, name) -> None:
    from app.services import software_resolution

    with Session(db_conn) as session:
        with session.begin():
            first = software_resolution.resolve_software(session, name)
            second = software_resolution.resolve_software(session, name)

            assert first.id == second.id
            assert session.scalar(select(func.count()).select_from(Software).where(Software.public_ref == first.public_ref)) == 1


@pytest.mark.parametrize("name", ["Q-Chem", "ΑΣ", "İxx", "NWChem 7"])
def test_the_lookup_ref_is_the_ref_an_inserted_row_gets(db_conn, name) -> None:
    from app.db.models.workflow import WorkflowTool
    from app.services.public_refs import software_public_ref, workflow_tool_public_ref

    with Session(db_conn) as session:
        with session.begin():
            software = Software(name=name)
            tool = WorkflowTool(name=name)
            session.add_all([software, tool])
            session.flush()

            assert software.public_ref == software_public_ref(name)
            assert tool.public_ref == workflow_tool_public_ref(name)


def test_qchem_spellings_and_banner_version_resolve_to_one_release(db_conn) -> None:
    from app.services.public_refs import software_public_ref

    with Session(db_conn) as session:
        with session.begin():
            declared = resolve_software_release_ref(session, SoftwareReleaseRef(name="qchem", version="Q-Chem 6.1"))
            read = resolve_software_release_ref(session, SoftwareReleaseRef(name="Q-Chem", version="6.1"))
            folded = resolve_software_release_ref(session, SoftwareReleaseRef(name=" q-chem ", version="6.1"))

            assert declared.id == read.id == folded.id
            assert declared.software.name == "Q-Chem"
            assert declared.version == "6.1"
            assert declared.software.public_ref == software_public_ref("Q-Chem")
            count = session.scalar(
                select(func.count()).select_from(Software).where(func.replace(func.lower(Software.name), "-", "") == "qchem")
            )
            assert count == 1

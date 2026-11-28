"""Shared setup for the resonance data revision and its read-only preflight: scratch database and seed rows."""

from __future__ import annotations

import hashlib
import json
import subprocess
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, text

REPO_BACKEND = Path(__file__).resolve().parents[2]
FRAME_REVISION = "a4d9c2e7b516"
REVISION = "f2c8a5d3b7e1"
PREVIOUS = "e7a3c9d1b5f2"


def _alembic(direction: str, revision: str, env: dict[str, str], *, check: bool = True):
    return subprocess.run(
        ["conda", "run", "-n", "tckdb_env", "alembic", direction, revision],
        cwd=REPO_BACKEND,
        env=env,
        check=check,
        capture_output=True,
        text=True,
    )


@contextmanager
def scratch_database():
    from conftest import _database_url, _db_env, scratch_database_name

    db_name = scratch_database_name("species_resonance")
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    engine = create_engine(_database_url(db_name), pool_pre_ping=True)
    try:
        yield engine, _db_env(db_name)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"), {"n": db_name}
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin.dispose()


def _species(conn, smiles: str, key: str, multiplicity: int, charge: int = 0, *, identity_key: bool = False) -> int:
    """Insert a species; ``identity_key`` also writes the identity key column, which exists from the data revision on."""
    columns, values = "", ""
    params = {"s": smiles, "k": key, "m": multiplicity, "c": charge}
    if identity_key:
        from app.chemistry.identity_key import identity_key_of_smiles

        columns, values = ", identity_inchi_fixedh", ", :ik"
        params["ik"] = identity_key_of_smiles(smiles)
    return conn.scalar(
        text(
            f"INSERT INTO species (kind, smiles, inchi_key, charge, multiplicity, stereo_kind{columns}) VALUES "
            f"(CAST('molecule' AS molecule_kind), :s, :k, :c, :m, CAST('achiral' AS stereo_kind){values}) RETURNING id"
        ),
        params,
    )


def _entry(conn, species: int, mol: str) -> int:
    return conn.scalar(
        text("INSERT INTO species_entry (species_id, mol) VALUES (:sp, mol_from_smiles(CAST(:m AS cstring))) RETURNING id"),
        {"sp": species, "m": mol},
    )


def _hash(reactants: dict[int, int], products: dict[int, int]) -> str:
    payload = {"reversible": True, "reactants": sorted(reactants.items()), "products": sorted(products.items())}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _reaction(conn, reactants: dict[int, int], products: dict[int, int]) -> tuple[int, int]:
    reaction = conn.scalar(
        text("INSERT INTO chem_reaction (reversible, stoichiometry_hash) VALUES (true, :h) RETURNING id"),
        {"h": _hash(reactants, products)},
    )
    for role, side in (("reactant", reactants), ("product", products)):
        for species, n in side.items():
            conn.execute(
                text(
                    "INSERT INTO reaction_participant (reaction_id, species_id, role, stoichiometry) "
                    "VALUES (:r, :s, CAST(:role AS reaction_role), :n)"
                ),
                {"r": reaction, "s": species, "role": role, "n": n},
            )
    entry = conn.scalar(text("INSERT INTO reaction_entry (reaction_id) VALUES (:r) RETURNING id"), {"r": reaction})
    return reaction, entry


def _seed(conn) -> dict[str, int]:
    ids: dict[str, int] = {}
    ids["enoxy"] = _species(conn, "C=C(C)[O]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
    ids["acetonyl"] = _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
    ids["alkyl"] = _species(conn, "C[C](C)C=O", "IVJRWJRXATUQHM-UHFFFAOYSA-N", 2)
    ids["enoxy2"] = _species(conn, "CC(C)=C[O]", "IVJRWJRXATUQHM-UHFFFAOYSA-N", 2)
    ids["propyne"] = _species(conn, "CC#C", "MWLNPPYJOZHQHU-UHFFFAOYSA-N", 1)
    ids["oh"] = _species(conn, "[OH]", "TUJKJAMUKRIRHC-UHFFFAOYSA-N", 2)
    ids["e_enoxy"] = _entry(conn, ids["enoxy"], "C=C(C)[O]")
    ids["e_acetonyl"] = _entry(conn, ids["acetonyl"], "[CH2]C(C)=O")
    ids["calc"] = conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST('sp' AS calc_type), :e) RETURNING id"),
        {"e": ids["e_acetonyl"]},
    )
    conn.execute(
        text("INSERT INTO calc_sp_result (calculation_id, electronic_energy_hartree) VALUES (:c, -192.5)"),
        {"c": ids["calc"]},
    )
    ids["r_enoxy"], ids["re_enoxy"] = _reaction(conn, {ids["propyne"]: 1, ids["oh"]: 1}, {ids["enoxy"]: 1})
    ids["r_acetonyl"], ids["re_acetonyl"] = _reaction(conn, {ids["propyne"]: 1, ids["oh"]: 1}, {ids["acetonyl"]: 1})
    return ids


def _entry_with_stereo(conn, species: int, mol: str, descriptor: str | None) -> int:
    return conn.scalar(
        text(
            "INSERT INTO species_entry (species_id, mol, stereo_descriptor, stereo_resolution) VALUES "
            "(:sp, mol_from_smiles(CAST(:m AS cstring)), :d, CAST(:r AS stereo_resolution)) RETURNING id"
        ),
        {"sp": species, "m": mol, "d": descriptor, "r": None if descriptor is None else "resolved"},
    )

"""End-to-end tests for scripts/pdep_ingestion.

Parses a trimmed but REAL excerpt of Michal Keslin's hydrazine
``Final_MRCI_PDep`` Arkane run (committed under
``tests/fixtures/pdep/hydrazine_mrci``) into a ``NetworkPDepUploadRequest``,
persists it via ``persist_network_pdep_upload`` on the test DB, and reads the
scientific evidence back.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationFreqMode,
    CalculationFreqResult,
    CalculationSPResult,
)
from app.db.models.common import CalculationType, NetworkEnergyTransferScope, NetworkSolveMethod
from app.db.models.literature import Literature
from app.db.models.network import NetworkReaction, NetworkSpecies
from app.db.models.network_pdep import (
    NetworkChannel,
    NetworkKinetics,
    NetworkKineticsChebyshev,
    NetworkSolve,
    NetworkSolveEnergyTransfer,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
    NetworkSolveTransport,
    NetworkState,
)
from app.db.models.software import SoftwareRelease
from app.db.models.transition_state import TransitionStateEntry
from app.db.models.transport import Transport
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.workflows.network_pdep import persist_network_pdep_upload
from scripts.pdep_ingestion.arkane_pdep_parser import (
    parse_data_file,
    parse_input_file,
    parse_pdep_arrhenius_reactions,
    parse_pdep_reactions,
)
from scripts.pdep_ingestion.builder import (
    _software_release,
    build_dual_form_payload,
    build_dual_form_request,
    build_network_pdep_payload,
    build_network_pdep_request,
)
from scripts.pdep_ingestion.units import (
    HARTREE_TO_J_MOL,
    atm_to_bar,
    j_mol_to_hartree,
    kcal_mol_to_cm_inv,
)

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures" / "pdep" / "hydrazine_mrci"
PLOG_FIXTURE_DIR = (
    Path(__file__).parents[1] / "fixtures" / "pdep" / "hydrazine_mrci_plog"
)

# The 6x4 Chebyshev grid for H2 + H2NN <=> N2H4 (from the fixture output.py).
_EXPECTED_CHEB = [
    [-2.10678, 1.69152, 0.0388832, -0.0128202],
    [7.28692, 0.517624, -0.063172, 0.0163503],
    [0.476769, -0.295246, 0.0239678, -0.000208037],
    [-0.245158, 0.0852448, 0.0133574, -0.00866986],
    [-0.014641, 0.0265802, -0.0237032, 0.00734324],
    [0.0264297, -0.039152, 0.0107025, -0.000344881],
]


@contextmanager
def _rolled_back_session(db_engine) -> Iterator[Session]:
    connection = db_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


# ---------------------------------------------------------------------------
# Unit conversions (the three parser gotchas)
# ---------------------------------------------------------------------------


def test_grain_size_kcal_mol_to_cm_inv() -> None:
    # 0.5 kcal/mol maximumGrainSize -> cm^-1.
    assert kcal_mol_to_cm_inv(0.5) == pytest.approx(174.87755, rel=1e-6)


def test_pressure_atm_to_bar() -> None:
    # 100 bar Chebyshev domain == 98.692 atm in chem.inp.
    assert atm_to_bar(98.69232667) == pytest.approx(100.0, rel=1e-6)
    assert atm_to_bar(1.0) == pytest.approx(1.01325, rel=1e-9)


def test_energy_j_mol_to_hartree() -> None:
    # N2H4 MRCI+Davidson electronic energy: -293284622.0976 J/mol.
    assert j_mol_to_hartree(-293284622.0976381) == pytest.approx(-111.70621, abs=1e-4)
    assert j_mol_to_hartree(HARTREE_TO_J_MOL) == pytest.approx(1.0, rel=1e-12)


# ---------------------------------------------------------------------------
# Lennard-Jones epsilon: the inverse of the multiplication that wrote the J/mol
# ---------------------------------------------------------------------------

# rmgpy/constants.py at RMG-Py 3.2.0, line 78, the R that rmgpy/transport.py:67 multiplies epsilon/k by.
_ARKANE_R = 8.314472

# (label, epsilon in J/mol as input.py states it, epsilon/k in K in the RMG-database library the input names).
# OneDMinN2 entries N2H2, H2NN(S), N2H3, NNH; NOx2018 entries H2, H, NH2, NH, N, NH3.
_N2H3_RUN_EPSILON = [
    ("cN2H2", 2685.64, 323.008),
    ("tN2H2", 2685.64, 323.008),
    ("H2NN", 3222.33, 387.557),
    ("N2H3", 2725.46, 327.797),
    ("NH3N", 2725.46, 327.797),
    ("NNH", 2428.56, 292.088),
    ("H2", 315.95, 38.0),
    ("H", 1205.60, 145.0),
    ("NH2", 665.16, 80.0),
    ("NH", 665.16, 80.0),
    ("N", 593.65, 71.4),
    ("NH3", 3999.26, 481.0),
]


@pytest.mark.parametrize(("label", "joules_per_mol", "library_k"), _N2H3_RUN_EPSILON)
def test_n2h3_epsilon_over_k_is_the_library_value_to_the_printed_precision(label, joules_per_mol, library_k) -> None:
    from scripts.pdep_ingestion.units import epsilon_to_kelvin

    # input.py prints J/mol to 0.01, so the library's K is recoverable only to half of that, divided by R.
    printed_precision_k = 0.005 / _ARKANE_R
    assert abs(epsilon_to_kelvin(joules_per_mol, "J/mol") - library_k) <= printed_precision_k, label


@pytest.mark.parametrize("library_k", sorted({k for _label, _j, k in _N2H3_RUN_EPSILON}))
def test_epsilon_over_k_inverts_the_multiplication_arkane_made(library_k) -> None:
    from scripts.pdep_ingestion.units import epsilon_to_kelvin

    assert epsilon_to_kelvin(library_k * _ARKANE_R, "J/mol") == pytest.approx(library_k, rel=1e-12)


def test_a_library_epsilon_of_80_k_is_not_stored_as_80_00036() -> None:
    from scripts.pdep_ingestion.units import epsilon_to_kelvin

    assert epsilon_to_kelvin(80.0 * _ARKANE_R, "J/mol") == pytest.approx(80.0, rel=1e-12)
    assert epsilon_to_kelvin(80.0 * _ARKANE_R / 1000.0, "kJ/mol") == pytest.approx(80.0, rel=1e-12)


# ---------------------------------------------------------------------------
# Parser: commented pdepreaction blocks are ignored
# ---------------------------------------------------------------------------


def test_parser_skips_commented_pdepreaction() -> None:
    text = (FIXTURE_DIR / "output.py").read_text()
    fits = parse_pdep_reactions(text)
    # The fixture has one active block and one commented-out block.
    assert len(fits) == 1
    fit = fits[0]
    assert fit.reactants == ["H2", "H2NN"]
    assert fit.products == ["N2H4"]
    assert fit.kunits == "cm^3/(mol*s)"
    assert fit.n_temperature == 6
    assert fit.n_pressure == 4
    # output.py labels the pressure domain in bar (no atm->bar conversion).
    assert fit.pressure_units == "bar"
    assert fit.pmin_value == 0.01
    assert fit.pmax_value == 100.0


# ---------------------------------------------------------------------------
# Parser: Data/<x>.py commented fields are ignored
# ---------------------------------------------------------------------------


_DATA_FILE_TEMPLATE = (
    "#!/usr/bin/env python3\n"
    "# encoding: utf-8\n"
    "\n"
    "bonds = {{'H-N': 2, 'N-N': 1}}\n"
    "externalSymmetry = 3\n"
    "spinMultiplicity = 2\n"
    "opticalIsomers = 1\n"
    "energy = Log('data/X/sp.out')\n"
    "geometry = Log('data/X/freq.out')\n"
    "frequencies = Log('data/X/freq.out')\n"
    "{rotors_line}\n"
)


def test_data_file_commented_rotor_yields_no_scan_log() -> None:
    """A commented-out ``#rotors = [HinderedRotor(scanLog=Log(...))]`` line must
    NOT be parsed: no ``scanLog`` is picked up, so no spurious scan calc is
    later emitted. Live (non-commented) fields still parse normally."""
    text = _DATA_FILE_TEMPLATE.format(
        rotors_line="#rotors = [HinderedRotor(scanLog=Log('data/X/scan.out'), "
        "pivots=[1, 2], top=[1, 3], symmetry=3, fit='fourier')]"
    )
    data = parse_data_file(text)
    assert data.scan_logs == []
    # The disabled rotor line does not suppress the live scalar/Log fields.
    assert data.external_symmetry == 3
    assert data.spin_multiplicity == 2
    assert data.optical_isomers == 1
    assert data.bonds == {"H-N": 2, "N-N": 1}
    assert data.energy_log == "data/X/sp.out"
    assert data.geometry_log == "data/X/freq.out"
    assert data.frequencies_log == "data/X/freq.out"


def test_data_file_live_rotor_yields_scan_log() -> None:
    """A LIVE (non-commented) ``rotors = [HinderedRotor(scanLog=Log(...))]`` line
    still produces its ``scanLog`` — the fix only drops commented rotors."""
    text = _DATA_FILE_TEMPLATE.format(
        rotors_line="rotors = [HinderedRotor(scanLog=Log('data/X/scan.out'), "
        "pivots=[1, 2], top=[1, 3], symmetry=3, fit='fourier')]"
    )
    data = parse_data_file(text)
    assert data.scan_logs == ["data/X/scan.out"]
    assert data.external_symmetry == 3


# ---------------------------------------------------------------------------
# Parser: PDepArrhenius (PLOG) blocks
# ---------------------------------------------------------------------------


def test_parse_pdep_arrhenius_reactions_per_pressure_values() -> None:
    """The PLOG parser extracts the ordered per-pressure A / n / Ea and units
    from a ``PDepArrhenius`` block, skipping the commented-out one."""
    text = (PLOG_FIXTURE_DIR / "output.py").read_text()
    fits = parse_pdep_arrhenius_reactions(text)
    assert len(fits) == 1  # one active block; commented one ignored
    fit = fits[0]
    assert fit.reactants == ["H2", "H2NN"]
    assert fit.products == ["N2H4"]
    assert fit.pressure_units == "bar"
    assert fit.temperature_units == "K"
    assert fit.tmin_value == 300.0
    assert fit.tmax_value == 2000.0

    # One Arrhenius term per pressure, in file order.
    assert [e.pressure_value for e in fit.entries] == [0.01, 0.1, 1.0, 10.0, 100.0]
    first = fit.entries[0]
    assert first.a_value == pytest.approx(1.23456e12)
    assert first.a_units == "cm^3/(mol*s)"
    assert first.n == pytest.approx(0.42)
    assert first.ea_value == pytest.approx(35.1)
    assert first.ea_units == "kJ/mol"
    last = fit.entries[-1]
    assert last.a_value == pytest.approx(5.67891e12)
    assert last.n == pytest.approx(0.78)
    assert last.ea_value == pytest.approx(39.5)


def _plog_text(t0: str) -> str:
    return (
        "pdepreaction(\n"
        "    reactants = ['N2H4'],\n"
        "    products = ['H2', 'H2NN'],\n"
        "    kinetics = PDepArrhenius(\n"
        "        pressures = ([0.01, 100], 'bar'),\n"
        "        arrhenius = [\n"
        f"            Arrhenius(A=(1.0, 's^-1'), n=0.5, Ea=(0.0, 'kJ/mol'), T0={t0}),\n"
        f"            Arrhenius(A=(2.0, 's^-1'), n=0.5, Ea=(0.0, 'kJ/mol'), T0={t0}),\n"
        "        ],\n"
        "    ),\n"
        ")\n"
    )


def test_plog_terms_at_another_t0_are_refused_not_silently_stored() -> None:
    """A PLOG term has no T0 column: a term fitted at 298 K would be stored as
    though it were at 1 K, a wrong rate by 298**n. T0 = 1 K still parses."""
    assert len(parse_pdep_arrhenius_reactions(_plog_text("(1, 'K')"))[0].entries) == 2
    with pytest.raises(ValueError, match="stored at T0 = 1 K"):
        parse_pdep_arrhenius_reactions(_plog_text("(298, 'K')"))


# ---------------------------------------------------------------------------
# Dual-form build: one network carrying BOTH Chebyshev and PLOG kinetics
# ---------------------------------------------------------------------------


def test_dual_form_build_attaches_both_parameterizations() -> None:
    """``build_dual_form_request`` yields a channel carrying BOTH a chebyshev
    and a plog ``channel_kinetics`` entry, on the same (source, sink) pair."""
    request = build_dual_form_request(FIXTURE_DIR, PLOG_FIXTURE_DIR)
    solve = request.solve
    assert solve is not None
    # 1 channel -> 1 chebyshev + 1 plog = 2 channel_kinetics.
    assert len(solve.channel_kinetics) == 2
    by_kind = {nk.model_kind.value: nk for nk in solve.channel_kinetics}
    assert set(by_kind) == {"chebyshev", "plog"}

    cheb = by_kind["chebyshev"]
    plog = by_kind["plog"]
    # Both attach to the same channel.
    assert (cheb.source_state_key, cheb.sink_state_key) == (
        plog.source_state_key,
        plog.sink_state_key,
    )
    # Chebyshev grid intact.
    assert cheb.chebyshev is not None
    assert cheb.chebyshev.coefficients == _EXPECTED_CHEB
    # PLOG entries intact (5 pressures, kJ/mol Ea passthrough, bimolecular units).
    assert plog.plog is not None
    assert len(plog.plog.entries) == 5
    assert [e.pressure_bar for e in plog.plog.entries] == [0.01, 0.1, 1.0, 10.0, 100.0]
    assert plog.plog.entries[0].a == pytest.approx(1.23456e12)
    assert plog.plog.entries[0].a_units.value == "cm3_mol_s"
    assert plog.plog.entries[0].ea_kj_mol == pytest.approx(35.1)
    assert plog.rate_units.value == "cm3_mol_s"
    assert plog.pmin_bar == 0.01
    assert plog.pmax_bar == 100.0


def test_dual_form_build_rejects_topology_mismatch(tmp_path) -> None:
    """A PLOG run whose channels do not match the Chebyshev run's is rejected
    (STOP, never silently drop/misalign)."""
    # Reverse-direction channel: (N2H4 -> H2+H2NN) is NOT a Chebyshev channel
    # (the Chebyshev fixture has H2+H2NN -> N2H4).
    (tmp_path / "output.py").write_text(
        "pdepreaction(\n"
        "    reactants = ['N2H4'],\n"
        "    products = ['H2', 'H2NN'],\n"
        "    kinetics = PDepArrhenius(\n"
        "        pressures = ([0.01, 100], 'bar'),\n"
        "        arrhenius = [\n"
        "            Arrhenius(A=(1.0, 's^-1'), n=0.0, Ea=(0.0, 'kJ/mol'), T0=(1,'K')),\n"
        "            Arrhenius(A=(2.0, 's^-1'), n=0.0, Ea=(0.0, 'kJ/mol'), T0=(1,'K')),\n"
        "        ],\n"
        "    ),\n"
        ")\n"
    )
    with pytest.raises(ValueError, match="topology does not match"):
        build_dual_form_payload(FIXTURE_DIR, tmp_path)


def _relabelled_plog_run(tmp_path: Path, old: str, new: str) -> Path:
    """Copy the PLOG fixture with one species label renamed.

    Reproduces the real hydrazine case: the two Arkane inputs name isodiazene
    ``H2NN`` and ``NH2N`` while pointing at the same data file and SMILES.
    """
    run_dir = tmp_path / "plog_relabelled"
    run_dir.mkdir()
    text = (PLOG_FIXTURE_DIR / "output.py").read_text()
    assert old in text, f"fixture does not contain {old!r}"
    (run_dir / "output.py").write_text(re.sub(rf"\b{re.escape(old)}\b", new, text))
    return run_dir


def _plog_fingerprint(request) -> list[tuple]:
    return sorted(
        (nk.source_state_key, nk.sink_state_key, round(e.pressure_bar, 9),
         float(e.a), round(e.n, 9), round(e.ea_kj_mol, 9))
        for nk in request.solve.channel_kinetics
        if nk.model_kind.value == "plog"
        for e in nk.plog.entries
    )


def test_species_alias_recovers_a_relabelled_plog_run(tmp_path) -> None:
    """A PLOG run that only *names* a species differently still maps.

    The alias must be equivalent to having relabelled the run by hand: the
    resulting PLOG fits are identical to those built from the unaltered
    fixture, so nothing about the kinetics depends on the rename.
    """
    run_dir = _relabelled_plog_run(tmp_path, "H2NN", "NH2N")
    aliased = build_dual_form_request(
        FIXTURE_DIR, run_dir, species_aliases={"NH2N": "H2NN"}
    )
    baseline = build_dual_form_request(FIXTURE_DIR, PLOG_FIXTURE_DIR)
    assert _plog_fingerprint(aliased) == _plog_fingerprint(baseline)
    assert len(aliased.solve.channel_kinetics) == 2


def test_a_relabelled_plog_run_without_an_alias_is_rejected(tmp_path) -> None:
    """Without the alias the same run fails the topology check rather than
    silently dropping the channel."""
    run_dir = _relabelled_plog_run(tmp_path, "H2NN", "NH2N")
    with pytest.raises(ValueError, match="topology does not match"):
        build_dual_form_payload(FIXTURE_DIR, run_dir)


@pytest.mark.parametrize(
    "aliases, message",
    [
        ({"NH2N": "NOT_A_SPECIES"}, "targets absent from the Chebyshev run"),
        ({"NEVER_APPEARS": "H2NN"}, "sources absent from the PLOG run"),
        ({"NH2N": "NH2N"}, "maps these labels to themselves"),
        ({"NH2N": "H2NN", "H2": "H2NN"}, "merge distinct species"),
    ],
)
def test_species_alias_rejects_maps_that_cannot_be_right(
    tmp_path, aliases, message
) -> None:
    """An alias merges labels, so a wrong one misattaches a fit silently.

    Each rejected map is a distinct way of being wrong: a typo'd target, a
    source the PLOG run never uses, a no-op, and two labels collapsed onto one
    species.
    """
    run_dir = _relabelled_plog_run(tmp_path, "H2NN", "NH2N")
    with pytest.raises(ValueError, match=message):
        build_dual_form_payload(FIXTURE_DIR, run_dir, species_aliases=aliases)


def test_dual_form_persist_two_kinetics_rows_per_channel(db_engine) -> None:
    """Persist the dual-form request and read back: the one channel carries two
    ``NetworkKinetics`` rows — one chebyshev (with coeffs) and one plog (with
    the pressure-indexed entries), values intact."""
    from app.db.models.network_pdep import NetworkKineticsPlog

    request = build_dual_form_request(FIXTURE_DIR, PLOG_FIXTURE_DIR)

    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None)
        session.flush()

        channels = session.scalars(
            select(NetworkChannel).where(NetworkChannel.network_id == network.id)
        ).all()
        assert len(channels) == 1
        channel = channels[0]

        solve = session.scalars(
            select(NetworkSolve).where(NetworkSolve.network_id == network.id)
        ).one()

        nk_rows = session.scalars(
            select(NetworkKinetics).where(NetworkKinetics.solve_id == solve.id)
        ).all()
        # Both parameterizations coexist on the SAME channel/solve.
        assert len(nk_rows) == 2
        assert {nk.channel_id for nk in nk_rows} == {channel.id}
        by_kind = {nk.model_kind.value: nk for nk in nk_rows}
        assert set(by_kind) == {"chebyshev", "plog"}

        # Chebyshev row -> coefficients intact.
        cheb = session.scalars(
            select(NetworkKineticsChebyshev).where(
                NetworkKineticsChebyshev.network_kinetics_id == by_kind["chebyshev"].id
            )
        ).one()
        assert cheb.n_temperature == 6
        assert cheb.n_pressure == 4
        assert cheb.coefficients == {"coeffs": _EXPECTED_CHEB}
        assert by_kind["chebyshev"].stores_log10_k is True

        # PLOG row -> one child per pressure entry, values intact.
        plog_rows = session.scalars(
            select(NetworkKineticsPlog)
            .where(NetworkKineticsPlog.network_kinetics_id == by_kind["plog"].id)
            .order_by(NetworkKineticsPlog.pressure_bar.asc())
        ).all()
        assert [r.pressure_bar for r in plog_rows] == [0.01, 0.1, 1.0, 10.0, 100.0]
        assert plog_rows[0].a == pytest.approx(1.23456e12)
        assert {r.a_units.value for r in plog_rows} == {"cm3_mol_s"}
        assert plog_rows[0].ea_kj_mol == pytest.approx(35.1)
        assert plog_rows[-1].ea_kj_mol == pytest.approx(39.5)
        assert by_kind["plog"].stores_log10_k is None


# ---------------------------------------------------------------------------
# Build: a schema-valid request from the fixture
# ---------------------------------------------------------------------------


def test_fixture_builds_valid_request() -> None:
    request = build_network_pdep_request(FIXTURE_DIR)
    assert isinstance(request, NetworkPDepUploadRequest)

    assert {s.key for s in request.species} == {"N2H4", "H2NN", "H2", "nitrogen"}
    assert len(request.states) == 2
    assert len(request.channels) == 1
    assert len(request.micro_reactions) == 1
    assert {ts.key for ts in request.transition_states} == {"ts1"}

    # Solve: grain size converted kcal/mol -> cm^-1, bar domain, Arkane tool.
    solve = request.solve
    assert solve is not None
    assert solve.grain_size_cm_inv == pytest.approx(174.87755, rel=1e-6)
    assert solve.grain_count == 200
    assert solve.pmin_bar == 0.01
    assert solve.pmax_bar == 100.0
    assert solve.me_method is NetworkSolveMethod.modified_strong_collision
    assert len(solve.channel_kinetics) == 1

    # Energy-transfer parameters survived the nested-paren parse.
    assert len(solve.energy_transfer) == 1
    et = solve.energy_transfer[0]
    assert et.alpha0_cm_inv == 175.0
    assert et.t_ref_k == 298.0
    assert et.t_exponent == 0.52
    # The Arkane run declared one energyTransferModel for the whole network,
    # so the ingester deposits exactly that and names no well. It must not
    # expand the value across the (well x collider) cross product to satisfy
    # the old per-pair contract, which made one number look like several
    # determinations.
    assert et.scope == NetworkEnergyTransferScope.network_wide
    assert et.state_key is None
    assert et.collider_species_key is None


def test_fixture_emits_statmech_and_closes_gap() -> None:
    payload, gap = build_network_pdep_payload(FIXTURE_DIR)
    # optical_isomers/external_symmetry are storable -> no gap.
    assert gap.unstorable_fields == []
    # Every reactive species carries a statmech block.
    assert set(gap.species_with_statmech) == {"N2H4", "H2NN", "H2"}

    n2h4 = next(s for s in payload["species"] if s["key"] == "N2H4")
    stm = n2h4["statmech"]
    assert stm["external_symmetry"] == 2
    assert stm["optical_isomers"] == 2
    assert stm["point_group"] == "C2"
    assert stm["freq_scale_factor"]["value"] == 0.986
    # Principal rotational constants (cm^-1) mapped a/b/c in source order.
    assert stm["rotational_constant_a_cm1"] == pytest.approx(4.89)
    assert stm["rotational_constant_b_cm1"] == pytest.approx(0.82)
    assert stm["rotational_constant_c_cm1"] == pytest.approx(0.82)
    # H2 reports a single rotational constant (linear) -> only 'a' populated.
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    h2_stm = h2["statmech"]
    assert h2_stm["rotational_constant_a_cm1"] == pytest.approx(61.08)
    assert "rotational_constant_b_cm1" not in h2_stm
    assert "rotational_constant_c_cm1" not in h2_stm
    # N2H4's hindered rotor -> a torsion referencing its own scan calc.
    assert gap.torsions_emitted == ["N2H4"]
    assert stm["torsions"][0]["source_scan_calculation_key"] == "N2H4_scan"
    # source_calculations reference N2H4's own freq/sp calcs.
    roles = {sc["role"]: sc["calculation_key"] for sc in stm["source_calculations"]}
    assert roles["freq"] == "N2H4_freq"
    assert roles["sp"] == "N2H4_sp"


def test_fixture_artifacts_resolve_local_log_paths() -> None:
    # include_artifacts re-roots the embedded home-dir Log() paths onto the
    # fixture Data/ tree and attaches the trimmed ESS files.
    payload, _gap = build_network_pdep_payload(FIXTURE_DIR, include_artifacts=True)
    n2h4 = next(s for s in payload["species"] if s["key"] == "N2H4")
    sp_calc = next(c for c in n2h4["calculations"] if c["type"] == "sp")
    assert sp_calc["artifacts"], "expected N2H4 sp.out artifact from re-rooted Log() path"
    assert sp_calc["artifacts"][0]["filename"] == "sp.out"


def test_arkane_joules_per_mole_convert_back_to_the_hartree_in_the_log() -> None:
    # Arkane writes J/mol with RMG-Py's E_h (4.35974434e-18 J) and N_A (6.02214179e23): the cN2H2 value of the
    # N2H3 run is its Molpro CCSD(T)-F12a energy times that product.
    from scripts.pdep_ingestion.units import HARTREE_TO_KJ_MOL, j_mol_to_hartree

    assert j_mol_to_hartree(-290175359.6085845) == pytest.approx(-110.521948300355, abs=1e-8)
    from app.chemistry.units import HARTREE_TO_KJ_MOL as APP_HARTREE_TO_KJ_MOL

    assert HARTREE_TO_KJ_MOL == pytest.approx(APP_HARTREE_TO_KJ_MOL, rel=1e-12)


def _fixture_copy(tmp_path: Path) -> Path:
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    return run


def test_a_transition_state_takes_its_multiplicity_from_the_executed_conformer_not_a_default(tmp_path) -> None:
    run = _fixture_copy(tmp_path)
    _rewrite(run / "Data" / "ts1.py", "spinMultiplicity = 1\n", "")
    output = (run / "output.py").read_text()
    head, _, tail = output.partition("label = 'TS1'")
    (run / "output.py").write_text(head + "label = 'TS1'" + tail.replace("spin_multiplicity = 1,", "spin_multiplicity = 2,", 1))
    payload, _gap = build_network_pdep_payload(run)
    assert [ts["multiplicity"] for ts in payload["transition_states"]] == [2]


def test_a_species_takes_the_multiplicity_the_run_executed_and_the_disagreeing_data_file_is_named(tmp_path) -> None:
    run = _fixture_copy(tmp_path)
    output = (run / "output.py").read_text()
    head, _, tail = output.partition("label = 'H2'")
    (run / "output.py").write_text(head + "label = 'H2'" + tail.replace("spin_multiplicity = 1,", "spin_multiplicity = 3,", 1))
    payload, gap = build_network_pdep_payload(run)
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    assert h2["species_entry"]["multiplicity"] == 3
    assert any("H2" in item and "spinMultiplicity" in item and "3" in item for item in gap.followups)


def test_a_multiplicity_stated_nowhere_is_assumed_and_named(tmp_path) -> None:
    run = _fixture_copy(tmp_path)
    _rewrite(run / "Data" / "H2.py", "spinMultiplicity = 1\n", "")
    output = (run / "output.py").read_text()
    head, _, tail = output.partition("label = 'H2'")
    (run / "output.py").write_text(head + "label = 'H2'" + tail.replace("spin_multiplicity = 1,", "", 1))
    payload, gap = build_network_pdep_payload(run)
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    assert h2["species_entry"]["multiplicity"] == 1
    assert any(item.startswith("H2:") and "multiplicity" in item and "assumed" in item for item in gap.followups)


@pytest.mark.parametrize(
    "embedded",
    [
        "/home/user/N2H3_PES/data_CCSDT_F12_Aug/N2H3/sp.out",
        "/home/user/N2H3_PES/Data-CCSDT/N2H3/sp.out",
    ],
)
def test_a_log_path_under_a_named_data_directory_is_rooted_at_the_run_data_directory(tmp_path, embedded) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    (tmp_path / "Data" / "N2H3").mkdir(parents=True)
    log = tmp_path / "Data" / "N2H3" / "sp.out"
    log.write_text("molpro")
    assert resolve_log_path(embedded, tmp_path) == log.resolve()


def test_a_log_path_without_any_data_directory_still_falls_back_to_the_file_name(tmp_path) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    (tmp_path / "Data").mkdir()
    assert resolve_log_path("/home/user/run/N2H3/sp.out", tmp_path) == (tmp_path / "Data" / "sp.out").resolve()


def test_a_named_data_directory_cannot_lead_out_of_the_run_data_directory(tmp_path) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    (tmp_path / "Data").mkdir()
    with pytest.raises(ValueError, match="escapes the run data directory"):
        resolve_log_path("/home/user/data_run/../../../etc/passwd", tmp_path)


def test_the_innermost_data_directory_roots_the_path_whatever_its_spelling(tmp_path) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    (tmp_path / "Data" / "N2H3").mkdir(parents=True)
    log = tmp_path / "Data" / "N2H3" / "sp.out"
    log.write_text("molpro")
    assert resolve_log_path("/home/user/data/PES/data_CCSDT/N2H3/sp.out", tmp_path) == log.resolve()
    assert resolve_log_path("/home/user/data_CCSDT/PES/Data/N2H3/sp.out", tmp_path) == log.resolve()


def test_a_tail_that_is_absolute_cannot_replace_the_run_data_directory(tmp_path) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    (tmp_path / "Data").mkdir()
    with pytest.raises(ValueError, match="escapes the run data directory"):
        resolve_log_path("/home/user/data_t//etc/passwd", tmp_path)


def test_a_symlink_inside_the_data_directory_cannot_lead_out_of_it(tmp_path) -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import resolve_log_path

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sp.out").write_text("not part of the run")
    (tmp_path / "Data").mkdir()
    (tmp_path / "Data" / "N2H3").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="escapes the run data directory"):
        resolve_log_path("/home/user/PES/data_t/N2H3/sp.out", tmp_path)


def test_logs_named_by_a_data_directory_with_a_suffix_are_attached_to_every_calculation(tmp_path) -> None:
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    for data_file in (run / "Data").glob("*.py"):
        data_file.write_text(data_file.read_text().replace("/Data/", "/data_Level_X/"))
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    n2h4 = next(s for s in payload["species"] if s["key"] == "N2H4")
    sp_calc = next(c for c in n2h4["calculations"] if c["type"] == "sp")
    assert [a["kind"] for a in sp_calc["artifacts"]] == ["output_log"]
    assert sp_calc["artifacts"][0]["filename"] == "sp.out"


# ---------------------------------------------------------------------------
# Transition-state IRC logs staged beside the TS's own logs
# ---------------------------------------------------------------------------

_DASHES = " " + "-" * 70 + "\n"
_BANNER = " Gaussian 09:  ES64L-G09RevD.01 24-Apr-2013\n"


def _irc_log(route: str = "ub2plypd3/aug-cc-pvtz", *, banner: str = _BANNER, extra_route: str | None = None) -> str:
    """A trimmed Gaussian IRC log: banner, echoed route, and the closing line."""
    routes = "".join(
        f"{_DASHES} #P irc=(CalcAll, forward, maxpoints=50, stepsize=7) guess=mix {r}\n{_DASHES}"
        for r in [route, *([extra_route] if extra_route else [])]
    )
    return f" Entering Gaussian System, Link 0=/Local/ce_dana/g09/g09\n{banner}{routes} Reaction path calculation complete.\n"


def _staged_irc_run(tmp_path: Path, logs: dict[str, str]) -> Path:
    run = _fixture_copy(tmp_path)
    for name, text in logs.items():
        (run / "Data" / "TS1" / name).write_text(text)
    return run


def _ts1(payload: dict) -> dict:
    return next(ts for ts in payload["transition_states"] if ts["label"] == "TS1")


def _ircs(payload: dict) -> list[dict]:
    return [c for c in _ts1(payload)["calculations"] if c["type"] == "irc"]


def test_an_irc_log_is_attached_at_the_program_and_level_it_states_itself(tmp_path) -> None:
    import hashlib

    log = _irc_log("ub2plypd3/aug-cc-pvtz")
    run = _staged_irc_run(tmp_path, {"irc.out": log})
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    ts = _ts1(payload)
    (irc,) = _ircs(payload)
    freq = next(c for c in ts["calculations"] if c["type"] == "freq")
    assert freq["level_of_theory"] == {"method": "wb97xd", "basis": "def2tzvp"}
    assert irc["key"] == "TS1_irc"
    assert irc["level_of_theory"] == {"method": "b2plypd3", "basis": "aug-cc-pvtz", "spin_treatment": "unrestricted"}
    assert irc["software_release"] == {"name": "Gaussian", "version": "09"}
    assert "geometry_key" not in irc, "the log's start geometry is not parsed, so none is claimed"
    (artifact,) = irc["artifacts"]
    assert (artifact["kind"], artifact["filename"]) == ("output_log", "irc.out")
    assert artifact["sha256"] == hashlib.sha256(log.encode()).hexdigest()
    assert "validation_evidence" not in ts, "a log is not a verdict"
    assert gap.ts_irc_logs == ["TS1/irc.out"]


def test_a_wb97xd_irc_log_beside_a_b2plypd3_frequency_log_is_stored_at_wb97xd(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log("wB97X-D/aug-cc-pVTZ")})
    _rewrite(
        run / "input.py",
        'freq=LevelOfTheory(method="wb97xd", basis="def2tzvp", software="gaussian")',
        'freq=LevelOfTheory(method="b2plypd3", basis="aug-cc-pvtz", software="gaussian")',
    )
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    freq = next(c for c in _ts1(payload)["calculations"] if c["type"] == "freq")
    (irc,) = _ircs(payload)
    assert freq["level_of_theory"] == {"method": "b2plypd3", "basis": "aug-cc-pvtz"}
    assert irc["level_of_theory"] == {"method": "wB97X-D", "basis": "aug-cc-pVTZ"}


def test_a_bare_method_in_an_irc_route_states_no_spin(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log("wb97xd/aug-cc-pvtz")})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    (irc,) = _ircs(payload)
    assert irc["level_of_theory"] == {"method": "wb97xd", "basis": "aug-cc-pvtz"}


@pytest.mark.parametrize(
    ("route_method", "method", "spin"),
    [
        ("ub2plypd3", "b2plypd3", "unrestricted"),
        ("UB3LYP", "B3LYP", "unrestricted"),
        ("rb3lyp", "b3lyp", "restricted"),
        ("rob3lyp", "b3lyp", "restricted_open"),
        ("uhf", "hf", "unrestricted"),
        ("rpbe", "rpbe", None),
        ("revtpss", "revtpss", None),
        ("uxyz12", "uxyz12", None),
    ],
    ids=["u", "u-upper", "r", "ro", "uhf", "rpbe-keeps-its-name", "revtpss-keeps-its-name", "unknown-rest"],
)
def test_a_spin_prefix_on_an_irc_route_method_becomes_spin_treatment(tmp_path, route_method, method, spin) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log(f"{route_method}/aug-cc-pvtz")})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    (irc,) = _ircs(payload)
    expected = {"method": method, "basis": "aug-cc-pvtz"}
    if spin:
        expected["spin_treatment"] = spin
    assert irc["level_of_theory"] == expected


def test_an_irc_route_wrapped_mid_token_at_70_columns_is_read_whole(tmp_path) -> None:
    wrapped = (
        f"{_DASHES} #P irc=(CalcAll, forward, maxpoints=50, stepsize=7) guess=read ub2plyp\n"
        f" d3/aug-cc-pvtz IOp(2/9=2000)\n{_DASHES}"
    )
    log = " Entering Gaussian System, Link 0=/Local/ce_dana/g09/g09\n" + _BANNER + wrapped
    assert len(wrapped.splitlines()[1]) == 71  # the blank column plus 70 of route
    run = _staged_irc_run(tmp_path, {"irc.out": log})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    (irc,) = _ircs(payload)
    assert irc["level_of_theory"] == {"method": "b2plypd3", "basis": "aug-cc-pvtz", "spin_treatment": "unrestricted"}


def test_forward_and_reverse_irc_logs_are_two_irc_calculations_each_at_its_own_level(tmp_path) -> None:
    run = _staged_irc_run(
        tmp_path,
        {"irc_reverse.out": _irc_log("wb97xd/cc-pvtz"), "irc_forward.out": _irc_log("ub2plypd3/aug-cc-pvtz")},
    )
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    assert [(c["artifacts"][0]["filename"], c["level_of_theory"]["method"]) for c in _ircs(payload)] == [
        ("irc_forward.out", "b2plypd3"),
        ("irc_reverse.out", "wb97xd"),
    ]
    assert len({c["key"] for c in _ircs(payload)}) == 2


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("no banner, no route\n", "none recognised"),
        (" O   R   C   A \n  * O   R   C   A *\n", "found orca"),
        (_irc_log(banner=" Entering Gaussian System, Link 0=/g09/g09\n"), "no Gaussian version banner"),
        (_irc_log("ub2plypd3/aug-cc-pvtz").replace("irc=(", "opt=("), "no irc route"),
        (_irc_log("ub2plypd3 aug-cc-pvtz"), "an irc route states no method/basis"),
        (
            _irc_log("ub2plypd3/aug-cc-pvtz", extra_route="ub2plypd3 aug-cc-pvtz"),
            "an irc route states no method/basis",
        ),
        (_irc_log("ub2plypd3/aug-cc-pvtz", extra_route="wb97xd/aug-cc-pvtz"), "different levels"),
    ],
    ids=["unrecognised", "other-program", "no-version", "no-irc-route", "no-method-basis", "one-route-no-level", "two-levels"],
)
def test_an_irc_log_that_does_not_state_its_level_is_left_out_and_named(tmp_path, text, reason) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": text})
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    assert _ircs(payload) == []
    assert gap.ts_irc_logs == []
    (note,) = [f for f in gap.followups if f.startswith("TS1/irc.out: IRC log not attached")]
    assert reason in note


def test_a_log_left_out_does_not_stop_the_next_one_being_attached(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc_a.out": "unreadable\n", "irc_b.out": _irc_log("wb97xd/aug-cc-pvtz")})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    assert [c["artifacts"][0]["filename"] for c in _ircs(payload)] == ["irc_b.out"]


def test_a_file_beside_the_ts_logs_that_is_not_named_irc_is_not_taken_for_one(tmp_path) -> None:
    names = ("scan.out", "circular.out", "irc.chk", "old_irc.out", "irc_old.chk", "my.irc.out")
    run = _staged_irc_run(tmp_path, {name: _irc_log() for name in names})
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    assert _ircs(payload) == []
    assert not [f for f in gap.followups if "IRC" in f]


def test_two_logs_with_the_same_stem_are_two_calculations_with_distinct_keys(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"IRC.out": _irc_log("wb97xd/aug-cc-pvtz"), "irc.log": _irc_log("wb97xd/cc-pvtz")})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    ircs = _ircs(payload)
    assert [c["artifacts"][0]["filename"] for c in ircs] == ["IRC.out", "irc.log"]
    assert [c["key"] for c in ircs] == ["TS1_irc", "TS1_irc_"]


def test_irc_logs_are_attached_only_when_artifacts_are_asked_for(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log()})
    payload, _gap = build_network_pdep_payload(run)
    assert _ircs(payload) == []


def test_an_irc_log_is_not_taken_from_the_data_root_that_every_ts_shares(tmp_path) -> None:
    import shutil

    run = _staged_irc_run(tmp_path, {})
    shutil.copy(run / "Data" / "TS1" / "freq.out", run / "Data" / "freq.out")
    (run / "Data" / "irc.out").write_text(_irc_log())
    ts_file = run / "Data" / "ts1.py"
    ts_file.write_text(ts_file.read_text().replace("/Data/TS1/freq.out", "/Data/freq.out"))
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    assert _ircs(payload) == []
    assert [f for f in gap.followups if f.startswith("TS1: IRC logs not looked for") and "data root" in f]


def test_an_irc_log_is_not_taken_from_a_directory_two_transition_states_share(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log()})
    (run / "Data" / "ts2.py").write_text(
        "frequencies = Log('/home/user/run/Data/TS1/freq.out')\n"
        "geometry = Log('/home/user/run/Data/TS1/freq.out')\n"
        "energy = Log('/home/user/run/Data/TS1/sp.out')\n"
    )
    _rewrite(run / "input.py", "transitionState('TS1', 'Data/ts1.py')\n",
             "transitionState('TS1', 'Data/ts1.py')\ntransitionState('TS2', 'Data/ts2.py')\n")
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    assert _ircs(payload) == []
    assert [f for f in gap.followups if f.startswith("TS1: IRC logs not looked for") and "another transition state" in f]


def test_a_transition_state_with_a_directory_of_its_own_keeps_its_irc_log_beside_another(tmp_path) -> None:
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log()})
    (run / "Data" / "TS2").mkdir()
    (run / "Data" / "ts2.py").write_text("frequencies = Log('/home/user/run/Data/TS2/freq.out')\n")
    _rewrite(run / "input.py", "transitionState('TS1', 'Data/ts1.py')\n",
             "transitionState('TS1', 'Data/ts1.py')\ntransitionState('TS2', 'Data/ts2.py')\n")
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    assert len(_ircs(payload)) == 1


def test_routes_that_differ_only_in_case_are_one_level(tmp_path) -> None:
    log = _irc_log("UB2PLYPD3/aug-cc-pvtz", extra_route="ub2plypd3/AUG-CC-PVTZ")
    run = _staged_irc_run(tmp_path, {"irc.out": log})
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    (irc,) = _ircs(payload)
    assert irc["level_of_theory"] == {"method": "B2PLYPD3", "basis": "aug-cc-pvtz", "spin_treatment": "unrestricted"}


def test_routes_that_differ_in_spin_are_two_levels(tmp_path) -> None:
    log = _irc_log("ub2plypd3/aug-cc-pvtz", extra_route="rb2plypd3/aug-cc-pvtz")
    run = _staged_irc_run(tmp_path, {"irc.out": log})
    payload, gap = build_network_pdep_payload(run, include_artifacts=True)
    assert _ircs(payload) == []
    assert [f for f in gap.followups if "different levels" in f]


def test_an_irc_log_that_is_a_symlink_out_of_the_data_directory_is_refused(tmp_path) -> None:
    run = _fixture_copy(tmp_path)
    outside = tmp_path / "outside.out"
    outside.write_text(_irc_log())
    (run / "Data" / "TS1" / "irc.out").symlink_to(outside)
    with pytest.raises(ValueError, match="escapes the run data directory"):
        build_network_pdep_payload(run, include_artifacts=True)


def test_a_deposit_with_an_irc_log_stores_it_at_its_own_level_and_still_warns_of_no_passing_evidence(
    db_engine, tmp_path, monkeypatch
) -> None:
    from app.db.models.level_of_theory import LevelOfTheory
    from app.db.models.transition_state import TransitionStateValidationEvidence

    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", lambda content, sha256: f"s3://test-bucket/{sha256}"
    )
    run = _staged_irc_run(tmp_path, {"irc.out": _irc_log("ub2plypd3/aug-cc-pvtz")})
    request = build_network_pdep_request(run, include_artifacts=True)
    warnings: list = []
    with _rolled_back_session(db_engine) as session:
        persist_network_pdep_upload(session, request, created_by=None, warnings=warnings)
        session.flush()
        (irc,) = session.scalars(select(Calculation).where(Calculation.type == CalculationType.irc)).all()
        assert irc.transition_state_entry_id is not None
        level = session.get(LevelOfTheory, irc.lot_id)
        assert (level.method, level.basis, level.spin_treatment.value) == ("b2plypd3", "aug-cc-pvtz", "unrestricted")
        (artifact,) = session.scalars(
            select(CalculationArtifact).where(CalculationArtifact.calculation_id == irc.id)
        ).all()
        assert artifact.uri.startswith("s3://test-bucket/")
        assert session.scalars(select(TransitionStateValidationEvidence)).all() == []
    assert "transition_state_missing_irc_evidence" in {w.code for w in warnings}


# ---------------------------------------------------------------------------
# Full pipeline: parse -> persist -> read back
# ---------------------------------------------------------------------------


def test_fixture_full_pipeline_persist_and_read_back(db_engine) -> None:
    request = build_network_pdep_request(FIXTURE_DIR)

    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None)
        session.flush()

        # -- Topology counts --
        states = session.scalars(
            select(NetworkState).where(NetworkState.network_id == network.id)
        ).all()
        assert len(states) == 2
        assert {s.kind.value for s in states} == {"well", "bimolecular"}

        channels = session.scalars(
            select(NetworkChannel).where(NetworkChannel.network_id == network.id)
        ).all()
        assert len(channels) == 1

        rxn_links = session.scalars(
            select(NetworkReaction).where(NetworkReaction.network_id == network.id)
        ).all()
        assert len(rxn_links) == 1

        # -- Species entries of THIS network --
        net_species = session.scalars(
            select(NetworkSpecies).where(NetworkSpecies.network_id == network.id)
        ).all()
        net_se_ids = {ns.species_entry_id for ns in net_species}
        assert len(net_se_ids) == 4  # N2H4, H2NN, H2, nitrogen

        calcs = session.scalars(
            select(Calculation).where(Calculation.species_entry_id.in_(net_se_ids))
        ).all()

        # N2H4 is the species carrying a scan (hindered-rotor) calculation.
        scan_calcs = [c for c in calcs if c.type == CalculationType.scan]
        assert len(scan_calcs) == 1
        n2h4_se_id = scan_calcs[0].species_entry_id

        n2h4_calcs = [c for c in calcs if c.species_entry_id == n2h4_se_id]
        types = sorted(c.type.value for c in n2h4_calcs)
        assert types == ["freq", "opt", "scan", "sp"]

        # -- N2H4 electronic energy (MRCI+Davidson sp) --
        n2h4_sp = next(c for c in n2h4_calcs if c.type == CalculationType.sp)
        sp_res = session.scalars(
            select(CalculationSPResult).where(
                CalculationSPResult.calculation_id == n2h4_sp.id
            )
        ).one()
        assert sp_res.electronic_energy_hartree == pytest.approx(-111.70621, abs=1e-4)

        # -- N2H4 E0 (via ZPE) and frequencies --
        n2h4_freq = next(c for c in n2h4_calcs if c.type == CalculationType.freq)
        freq_res = session.scalars(
            select(CalculationFreqResult).where(
                CalculationFreqResult.calculation_id == n2h4_freq.id
            )
        ).one()
        assert freq_res.n_imag == 0
        assert freq_res.zpe_hartree == pytest.approx(0.0524485, abs=1e-6)

        modes = session.scalars(
            select(CalculationFreqMode).where(
                CalculationFreqMode.calculation_id == n2h4_freq.id
            )
        ).all()
        assert len(modes) == 12  # N2H4 has 3N-6 = 12 vibrational modes
        assert not any(m.is_imaginary for m in modes)
        assert min(m.frequency_cm1 for m in modes) == pytest.approx(459.6)

        # -- TS1: entry with an opt calculation and an imaginary freq mode --
        ts_entries = session.scalars(select(TransitionStateEntry)).all()
        assert len(ts_entries) >= 1
        ts_entry = ts_entries[-1]
        ts_calcs = session.scalars(
            select(Calculation).where(
                Calculation.transition_state_entry_id == ts_entry.id
            )
        ).all()
        ts_types = sorted(c.type.value for c in ts_calcs)
        assert ts_types == ["freq", "opt", "sp"]

        ts_freq = next(c for c in ts_calcs if c.type == CalculationType.freq)
        ts_modes = session.scalars(
            select(CalculationFreqMode).where(
                CalculationFreqMode.calculation_id == ts_freq.id
            )
        ).all()
        imag_modes = [m for m in ts_modes if m.is_imaginary]
        assert len(imag_modes) == 1
        assert imag_modes[0].frequency_cm1 == pytest.approx(-1426.6)

        # -- Channel Chebyshev coefficients + units survive --
        solve = session.scalars(
            select(NetworkSolve).where(NetworkSolve.network_id == network.id)
        ).one()
        nk = session.scalars(
            select(NetworkKinetics).where(NetworkKinetics.solve_id == solve.id)
        ).one()
        assert nk.model_kind.value == "chebyshev"
        assert nk.rate_units.value == "cm3_mol_s"
        assert nk.pressure_units.value == "bar"
        assert nk.temperature_units.value == "kelvin"
        assert nk.stores_log10_k is True
        assert nk.pmin_bar == 0.01
        assert nk.pmax_bar == 100.0

        cheb = session.scalars(
            select(NetworkKineticsChebyshev).where(
                NetworkKineticsChebyshev.network_kinetics_id == nk.id
            )
        ).one()
        assert cheb.n_temperature == 6
        assert cheb.n_pressure == 4
        assert cheb.coefficients == {"coeffs": _EXPECTED_CHEB}

        # -- Energy transfer persisted --
        et_rows = session.scalars(
            select(NetworkSolveEnergyTransfer).where(
                NetworkSolveEnergyTransfer.solve_id == solve.id
            )
        ).all()
        assert len(et_rows) == 1
        assert et_rows[0].alpha0_cm_inv == 175.0

        # -- Statmech round-trips (including optical_isomers) --
        from app.db.models.statmech import (
            Statmech,
            StatmechSourceCalculation,
            StatmechTorsion,
        )

        n2h4_stm = session.scalars(
            select(Statmech).where(Statmech.species_entry_id == n2h4_se_id)
        ).one()
        assert n2h4_stm.external_symmetry == 2
        assert n2h4_stm.optical_isomers == 2
        assert n2h4_stm.point_group == "C2"
        assert n2h4_stm.rotational_constant_a_cm1 == pytest.approx(4.89)
        assert n2h4_stm.rotational_constant_b_cm1 == pytest.approx(0.82)
        assert n2h4_stm.rotational_constant_c_cm1 == pytest.approx(0.82)

        stm_sources = session.scalars(
            select(StatmechSourceCalculation).where(
                StatmechSourceCalculation.statmech_id == n2h4_stm.id
            )
        ).all()
        # freq + sp source calcs, both owned by N2H4.
        assert {s.role.value for s in stm_sources} == {"freq", "sp"}
        for s in stm_sources:
            linked = session.get(Calculation, s.calculation_id)
            assert linked.species_entry_id == n2h4_se_id

        # N2H4 hindered rotor -> torsion linking N2H4's own scan calc.
        torsions = session.scalars(
            select(StatmechTorsion).where(
                StatmechTorsion.statmech_id == n2h4_stm.id
            )
        ).all()
        assert len(torsions) == 1
        assert torsions[0].source_scan_calculation_id is not None
        scan_calc = session.get(
            Calculation, torsions[0].source_scan_calculation_id
        )
        assert scan_calc.type == CalculationType.scan
        assert scan_calc.species_entry_id == n2h4_se_id


def test_fixture_full_pipeline_with_artifacts(db_engine, monkeypatch) -> None:
    written: list[str] = []

    def _fake_store(content: bytes, sha256: str) -> str:
        uri = f"s3://test-bucket/{sha256[:2]}/{sha256}"
        written.append(uri)
        return uri

    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", _fake_store
    )

    request = build_network_pdep_request(FIXTURE_DIR, include_artifacts=True)
    with _rolled_back_session(db_engine) as session:
        persist_network_pdep_upload(session, request, created_by=None)
        session.flush()
        arts = session.scalars(
            select(CalculationArtifact).where(
                CalculationArtifact.uri.like("s3://test-bucket/%")
            )
        ).all()
        # At least the N2H4 sp/freq/scan and TS1 sp/freq trimmed logs.
        assert len(arts) >= 3


# ---------------------------------------------------------------------------
# Provenance is DERIVED from the run, not hardcoded (cross-LOT hardening)
# ---------------------------------------------------------------------------


def test_software_release_derives_from_token() -> None:
    """Declared Arkane software tokens canonicalise to a software_release ref.

    The Gaussian token reproduces the seeded release (name+version), known
    tokens map to their canonical name, an unknown token passes through as the
    name verbatim, and a missing token yields no ref (never an invented
    program).
    """
    assert _software_release("orca") == {"name": "ORCA"}
    assert _software_release("gaussian") == {"name": "Gaussian", "version": "09"}
    assert _software_release("molpro") == {"name": "Molpro"}
    # Case / surrounding whitespace insensitive.
    assert _software_release("  ORCA ") == {"name": "ORCA"}
    # Unknown token -> raw name, no invented program.
    assert _software_release("newprog") == {"name": "newprog"}
    # No declaration -> no ref emitted.
    assert _software_release(None) is None
    assert _software_release("") is None


def test_lot_from_bare_model_chemistry() -> None:
    """A single-LOT ``modelChemistry = LevelOfTheory(...)`` populates BOTH the
    opt/freq and the energy slots (composite ``freq=``/``energy=`` not required)."""
    text = (
        'modelChemistry = LevelOfTheory(method="CCSD(T)-F12", '
        'basis="cc-pVTZ-F12", software="orca")\n'
    )
    inp = parse_input_file(text)
    assert (inp.opt_method, inp.opt_basis, inp.opt_software) == (
        "CCSD(T)-F12",
        "cc-pVTZ-F12",
        "orca",
    )
    # Same LOT covers the single point.
    assert (inp.energy_method, inp.energy_basis, inp.energy_software) == (
        "CCSD(T)-F12",
        "cc-pVTZ-F12",
        "orca",
    )


def test_lot_ignores_commented_block() -> None:
    """A commented-out LOT block above the live declaration is never read: the
    parser must return the LIVE method/software, not the disabled one."""
    text = (
        "# modelChemistry = CompositeLevelOfTheory(\n"
        '#     freq=LevelOfTheory(method="wb97xd", basis="def2tzvp", software="gaussian"),\n'
        '#     energy=LevelOfTheory(method="MRCI+Davidson", basis="aug-cc-pV(T+d)Z", software="molpro"),\n'
        "# )\n"
        'modelChemistry = LevelOfTheory(method="CCSD(T)-F12", basis="cc-pVTZ-F12", software="orca")\n'
    )
    inp = parse_input_file(text)
    # The commented wb97xd / MRCI / gaussian / molpro block must NOT win.
    assert (inp.opt_method, inp.opt_software) == ("CCSD(T)-F12", "orca")
    assert (inp.energy_method, inp.energy_software) == ("CCSD(T)-F12", "orca")


def test_composite_lot_survives_comment_strip() -> None:
    """Comment stripping must not break the live composite ``freq=``/``energy=``
    form (the MRCI run): distinct freq and energy LOTs still parse."""
    text = (
        "#modelChemistry = 'MRCI/cc-pVTZ'\n"
        "modelChemistry = CompositeLevelOfTheory(\n"
        '    freq=LevelOfTheory(method="wb97xd", basis="def2tzvp", software="gaussian"),\n'
        '    energy=LevelOfTheory(method="MRCI+Davidson", basis="aug-cc-pV(T+d)Z", software="molpro"),\n'
        ")\n"
    )
    inp = parse_input_file(text)
    assert (inp.opt_method, inp.opt_software) == ("wb97xd", "gaussian")
    assert (inp.energy_method, inp.energy_software) == ("MRCI+Davidson", "molpro")


def test_yml_species_recognized_by_parser() -> None:
    """``species('X', '.../X.yml', ...)`` is recognised (not silently dropped);
    the ``.yml`` data-file reference is preserved so downstream can name it."""
    text = (
        "species('AA', 'data/AA.py', structure=SMILES('[H][H]'))\n"
        "species('BB', '/home/x/ymal_files/BB.yml', structure=SMILES('[NH2]'))\n"
    )
    inp = parse_input_file(text)
    assert set(inp.species) == {"AA", "BB"}
    assert inp.species["AA"].data_file == "data/AA.py"
    assert inp.species["BB"].data_file is not None
    assert inp.species["BB"].data_file.endswith("BB.yml")


_MIN_CSV_HEADER = (
    "Label,Symmetry Number,Number of optical isomers,Symmetry Group,"
    "Rotational constant (cm-1),"
    '"Calculated Frequencies (unscaled and prior to projection, cm^-1)",'
    "Electronic energy (J/mol),"
    '"E0 (electronic energy + ZPE, J/mol)",'
    "E0 with atom and bond corrections (J/mol),"
    "Atom XYZ coordinates (angstrom),T1 diagnostic,D1 diagnostic\n"
)
_H2_CSV_ROW = (
    "H2,2,1,Dinfh,61.08,4462.3,-3078739.5575972195,-3052786.006271785,"
    '-4637.212477654586,"H    0.0    0.0    0.370025, H    0.0    0.0    -0.370025",,\n'
)


def _write_minimal_run(tmp_path: Path, *, software: str, extra_species: str = "") -> Path:
    """Write a minimal Arkane run dir (input.py / output.py / CSV) for H2."""
    (tmp_path / "input.py").write_text(
        f'modelChemistry = LevelOfTheory(method="CCSD(T)-F12", '
        f'basis="cc-pVTZ-F12", software="{software}")\n'
        "species('H2', 'data/H2.py', structure=SMILES('[H][H]'))\n"
        f"{extra_species}"
    )
    (tmp_path / "output.py").write_text("")  # no conformers / pdep needed here
    (tmp_path / "supporting_information.csv").write_text(
        _MIN_CSV_HEADER + _H2_CSV_ROW
    )
    return tmp_path


def test_calc_software_release_derived_from_declared_run(tmp_path) -> None:
    """The per-calc ``software_release`` comes from the run's DECLARED software,
    not a hardcoded Gaussian/Molpro — an ORCA run yields ORCA on opt/freq/sp."""
    run_dir = _write_minimal_run(tmp_path, software="orca")
    payload, gap = build_network_pdep_payload(run_dir)
    assert "H2" in gap.species_built
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    opt = h2["conformers"][0]["calculation"]
    assert opt["software_release"] == {"name": "ORCA"}
    by_type = {c["type"]: c for c in h2["calculations"]}
    assert by_type["freq"]["software_release"] == {"name": "ORCA"}
    assert by_type["sp"]["software_release"] == {"name": "ORCA"}
    # And the level of theory is the declared one (not the wb97xd/MRCI default).
    assert opt["level_of_theory"]["method"] == "CCSD(T)-F12"
    assert by_type["sp"]["level_of_theory"]["method"] == "CCSD(T)-F12"


def test_yml_species_dropped_is_named_fail_loud(tmp_path) -> None:
    """A reactive ``.yml`` species with no CSV geometry is recorded in the
    GapReport by name and reason (fail-loud) rather than silently vanishing."""
    run_dir = _write_minimal_run(
        tmp_path,
        software="molpro",
        extra_species="species('BB', '/home/x/ymal_files/BB.yml', structure=SMILES('[NH2]'))\n",
    )
    _payload, gap = build_network_pdep_payload(run_dir)
    assert "H2" in gap.species_built
    skipped = dict(gap.species_skipped)
    assert "BB" in skipped
    assert ".yml" in skipped["BB"] or "yml" in skipped["BB"].lower()


# ---------------------------------------------------------------------------
# A single atom is deposited as its single point
# ---------------------------------------------------------------------------


def _run_with_hydrogen_atom(tmp_path: Path, *, energy_j_mol: str = "-1313000.0") -> Path:
    """The hydrazine fixture plus a bare H atom Arkane ran a single point on.

    The atom has an energy and a geometry and no frequencies, which is what an
    Arkane run records for it. It is left out of the network topology: the test
    reads what the builder emits for the species, not whether H belongs to the
    fixture's mini-network.
    """
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    (run / "input.py").write_text(
        (run / "input.py").read_text().replace(
            "transitionState('TS1'",
            "species('H', 'Data/H.py',\n        structure = SMILES('[H]'),\n)\n"
            "transitionState('TS1'",
            1,
        )
    )
    (run / "Data" / "H.py").write_text(
        "bonds = {}\n\nexternalSymmetry = 1\n\nspinMultiplicity = 2\n\nopticalIsomers = 1\n"
    )
    with (run / "supporting_information.csv").open("a") as fh:
        fh.write(f'H,1,1,,,,{energy_j_mol},{energy_j_mol},,"H    0.0    0.0    0.0",,\n')
    return run


def test_hydrogen_atom_is_sent_as_its_single_point_not_a_fabricated_opt(tmp_path) -> None:
    payload, _gap = build_network_pdep_payload(_run_with_hydrogen_atom(tmp_path))
    atom = next(s for s in payload["species"] if s["key"] == "H")
    (conformer,) = atom["conformers"]
    primary = conformer["calculation"]
    # The honest shape: the single point, once, as the primary.
    assert primary["type"] == "sp"
    assert primary["key"] == "H_sp"
    assert primary["sp_electronic_energy_hartree"] == pytest.approx(
        j_mol_to_hartree(-1313000.0)
    )
    assert atom["calculations"] == []
    assert "opt_converged" not in primary
    assert atom["statmech"]["source_calculations"] == [
        {"calculation_key": "H_sp", "role": "sp"}
    ]
    # The polyatomic species keep their opt primary and separate sp.
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    assert h2["conformers"][0]["calculation"]["type"] == "opt"
    assert [c["type"] for c in h2["calculations"]] == ["freq", "sp"]
    # The atom is schema-valid as a species of its own.
    from app.schemas.workflows.network_pdep_upload import NetworkSpeciesIn

    NetworkSpeciesIn.model_validate(atom)


def test_an_atom_whose_energy_is_a_number_is_sent_with_the_single_point_log_its_geometry_names(tmp_path) -> None:
    run = _run_with_hydrogen_atom(tmp_path)
    (run / "Data" / "H").mkdir()
    (run / "Data" / "H" / "sp.out").write_text("molpro single point of H\n")
    (run / "Data" / "H.py").write_text(
        "bonds = {}\n\nexternalSymmetry = 1\n\nspinMultiplicity = 2\n\nopticalIsomers = 1\n\n"
        "energy = -0.4999\n\ngeometry = Log('/home/author/PES/Data/H/sp.out')\n\n"
        "frequencies = Log('/home/author/PES/Data/H/sp.out')\n"
    )
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    atom = next(s for s in payload["species"] if s["key"] == "H")
    (artifact,) = atom["conformers"][0]["calculation"]["artifacts"]
    assert (artifact["kind"], artifact["filename"]) == ("output_log", "sp.out")

    # A molecule with no energy log is not given its geometry log in its place.
    (run / "Data" / "H2").mkdir()
    (run / "Data" / "H2" / "freq.out").write_text("gaussian freq of H2\n")
    (run / "Data" / "H2.py").write_text(
        (run / "Data" / "H2.py").read_text().replace("energy = Log(", "energy = 0.0  # Log(")
    )
    payload, _gap = build_network_pdep_payload(run, include_artifacts=True)
    h2 = next(s for s in payload["species"] if s["key"] == "H2")
    sp_calc = next(c for c in h2["calculations"] if c["type"] == "sp")
    assert not sp_calc.get("artifacts")


def test_atom_without_an_energy_is_skipped_not_given_a_fabricated_opt(tmp_path) -> None:
    """No single point to send means no honest primary: the species is named and dropped."""
    run = _run_with_hydrogen_atom(tmp_path, energy_j_mol="")
    payload, gap = build_network_pdep_payload(run)
    assert "H" not in {s["key"] for s in payload["species"]}
    assert (
        "H",
        "one-atom species with no single-point energy: no honest primary calculation",
    ) in gap.species_skipped


def test_molecule_without_frequencies_keeps_its_opt_primary(tmp_path) -> None:
    """The atom test is the geometry's atom count, not 'no frequencies'."""
    run = _run_with_hydrogen_atom(tmp_path)
    csv_path = run / "supporting_information.csv"
    with csv_path.open("a") as fh:
        fh.write(
            'HF,1,1,,,,-1313000.0,-1313000.0,,"H    0.0    0.0    0.0, F    0.0    0.0    0.92",,\n'
        )
    (run / "Data" / "HF.py").write_text(
        "bonds = {}\n\nexternalSymmetry = 1\n\nspinMultiplicity = 1\n\nopticalIsomers = 1\n"
    )
    (run / "input.py").write_text(
        (run / "input.py").read_text().replace(
            "transitionState('TS1'",
            "species('HF', 'Data/HF.py',\n        structure = SMILES('F'),\n)\n"
            "transitionState('TS1'",
            1,
        )
    )
    payload, _gap = build_network_pdep_payload(run)
    molecule = next(s for s in payload["species"] if s["key"] == "HF")
    assert molecule["conformers"][0]["calculation"]["type"] == "opt"
    assert [c["type"] for c in molecule["calculations"]] == ["sp"]


def test_atom_in_the_network_still_supplies_the_solve_its_energy_and_source(tmp_path) -> None:
    """An atom's sp is its conformer primary, and the solve must still find it.

    The hydrazine fixture's H2 is turned into an atom (its row loses its
    second atom and its frequency). The network topology is not meant to stay
    chemically valid, so the payload is read without validation: what matters
    is that the exit state's energy and the solve's source calculation come
    from the atom's primary single point, not from a species calculation it
    no longer has.
    """
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    csv_path = run / "supporting_information.csv"
    lines = csv_path.read_text().splitlines()
    atom_row = [
        'H2,1,1,,,,-3078739.5575972195,-3052786.006271785,,"H    0.0    0.0    0.0",,'
        if line.startswith("H2,")
        else line
        for line in lines
    ]
    csv_path.write_text("\n".join(atom_row) + "\n")

    payload, _gap = build_network_pdep_payload(run)
    atom = next(s for s in payload["species"] if s["key"] == "H2")
    assert atom["conformers"][0]["calculation"]["key"] == "H2_sp"
    assert atom["calculations"] == []
    solve = payload["solve"]
    assert {"calculation_key": "H2_sp", "role": "well_energy"} in solve["source_calculations"]
    assert len(solve["state_energies"]) == 2


# ---------------------------------------------------------------------------
# One source per participant, and the sum check
# ---------------------------------------------------------------------------


def test_the_two_species_state_cites_every_participants_single_point() -> None:
    """The hydrazine bimolecular state is H2 + H2NN; the well is one species."""
    payload, _gap = build_network_pdep_payload(FIXTURE_DIR)
    by_state = {entry["state_key"]: entry for entry in payload["solve"]["state_energies"]}
    bimolecular = by_state["st_H2_H2NN"]
    assert "source_calculation_key" not in bimolecular
    assert bimolecular["source_calculation_keys"] == [
        {"species_key": "H2", "calculation_key": "H2_sp"},
        {"species_key": "H2NN", "calculation_key": "H2NN_sp"},
    ]
    (well,) = [entry for key, entry in by_state.items() if key != "st_H2_H2NN"]
    assert "source_calculation_keys" not in well and well["source_calculation_key"].endswith("_sp")


def test_the_hydrazine_state_energies_agree_with_the_sum_of_their_stored_sources(db_engine) -> None:
    """Round trip: build, persist, and every state energy is stored as agreeing with its sources.

    The ingester states ``lowest_state`` / ``electronic_only``, so the check that runs here is the
    shared-zero difference between the two states.
    """
    request = build_network_pdep_request(FIXTURE_DIR)
    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None)
        session.flush()
        energies = session.scalars(
            select(NetworkSolveStateEnergy)
            .join(NetworkState, NetworkState.id == NetworkSolveStateEnergy.state_id)
            .where(NetworkState.network_id == network.id)
        ).all()
        assert len(energies) == 2
        assert {(e.source_sum_comparison, e.source_sum_not_compared_reason) for e in energies} == {("agrees", None)}
        sources = session.scalars(
            select(NetworkSolveStateEnergySource)
            .join(NetworkState, NetworkState.id == NetworkSolveStateEnergySource.state_id)
            .where(NetworkState.network_id == network.id)
        ).all()
        assert len(sources) == 2  # H2 and H2NN, both under the bimolecular state
        cited = {session.get(Calculation, s.calculation_id).species_entry_id for s in sources}
        assert cited == {s.species_entry_id for s in sources}
        assert len(cited) == 2


def test_a_hydrazine_state_energy_that_is_off_its_sources_is_refused(db_engine) -> None:
    """The same payload with the bimolecular energy moved by 50 kJ/mol (1 kJ/mol would be rounding)."""
    payload, _gap = build_network_pdep_payload(FIXTURE_DIR)
    bimolecular = next(e for e in payload["solve"]["state_energies"] if e["state_key"] == "st_H2_H2NN")
    bimolecular["energy_kj_mol"] += 50.0
    request = NetworkPDepUploadRequest(**payload)
    with _rolled_back_session(db_engine) as session:
        with pytest.raises(CodedValueError) as raised:
            persist_network_pdep_upload(session, request, created_by=None)
    assert raised.value.code == "network_state_energy_sum_mismatch"


def test_channel_kinds_come_from_the_shared_derivation() -> None:
    """The builder labels each channel with ``derive_channel_kind`` of its states, nothing else."""
    from tckdb_schemas.network_channel_kind import derive_channel_kind

    payload, _gap = build_network_pdep_payload(FIXTURE_DIR)
    state_kind = {s["key"]: s["kind"] for s in payload["states"]}
    assert payload["channels"]
    for channel in payload["channels"]:
        expected = derive_channel_kind(state_kind[channel["source_state_key"]], state_kind[channel["sink_state_key"]])
        assert channel["kind"] == expected.value


def test_an_unmappable_pair_raises_instead_of_defaulting_to_isomerization(monkeypatch) -> None:
    from scripts.pdep_ingestion import builder

    def cannot_map(source, sink):
        raise ValueError("no rule for this pair")

    monkeypatch.setattr(builder, "derive_channel_kind", cannot_map)
    with pytest.raises(ValueError, match="cannot derive a channel kind"):
        build_network_pdep_payload(FIXTURE_DIR)


# ---------------------------------------------------------------------------
# What a run states and the network names
# ---------------------------------------------------------------------------


def test_network_only_skips_a_species_the_network_does_not_name(tmp_path) -> None:
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    (run / "input.py").write_text(
        (run / "input.py").read_text().replace(
            "transitionState('TS1'",
            "species('NH3', 'Data/NH3.py',\n        structure = SMILES('N'),\n)\ntransitionState('TS1'",
            1,
        )
    )
    payload, gap = build_network_pdep_payload(run, network_only=True)
    assert "NH3" not in {s["key"] for s in payload["species"]}
    assert "not part of the network" in dict(gap.species_skipped)["NH3"]
    NetworkPDepUploadRequest.model_validate(payload)

    _, default_gap = build_network_pdep_payload(run)
    assert "not part of the network" not in dict(default_gap.species_skipped)["NH3"]


def test_a_rotor_treatment_without_a_scan_calculation_is_left_unstated(tmp_path) -> None:
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    data = run / "Data" / "N2H4.py"
    data.write_text(data.read_text().replace("rotors = [HinderedRotor(", "#rotors = [HinderedRotor("))

    payload, gap = build_network_pdep_payload(run)
    statmech = next(s for s in payload["species"] if s["key"] == "N2H4")["statmech"]
    assert "torsions" not in statmech
    assert "statmech_treatment" not in statmech
    assert gap.treatment_unstated == ["N2H4"]
    NetworkPDepUploadRequest.model_validate(payload)

    with_scan, scan_gap = build_network_pdep_payload(FIXTURE_DIR)
    stated = next(s for s in with_scan["species"] if s["key"] == "N2H4")["statmech"]
    assert stated["statmech_treatment"] == "rrho_1d" and stated["torsions"]
    assert scan_gap.treatment_unstated == []


# ---------------------------------------------------------------------------
# What the run states about its solve: program, method, collision parameters, resolution
# ---------------------------------------------------------------------------

_RMG_PY_COMMIT = "b53f63bf7826440c1e410e311136fa606167c332"
# R as Arkane multiplies by it: rmgpy/constants.py at RMG-Py 3.2.0, line 78.
_GAS_CONSTANT = 8.314472


def _copied_run(tmp_path: Path) -> Path:
    import shutil

    run = tmp_path / "run"
    shutil.copytree(FIXTURE_DIR, run)
    return run


def _rewrite(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new))


def test_the_log_banner_gives_the_arkane_version_and_the_rmg_py_commit() -> None:
    from scripts.pdep_ingestion.arkane_pdep_parser import parse_arkane_log

    header = parse_arkane_log((FIXTURE_DIR / "arkane.log").read_text())
    assert (header.version, header.rmg_py_commit) == ("3.2.0", _RMG_PY_COMMIT)

    # The RMG-database HEAD that follows is not the program's commit, and a log with no banner states nothing.
    only_database = "The current git HEAD for RMG-database is:\n\tf058b76c0e7b3bf88b216b79d86ef6dd67f104e7\n"
    assert parse_arkane_log(only_database).rmg_py_commit is None
    bare = parse_arkane_log("Loading species N2H4...\n#   Version: 9.9.9   #\n")
    assert (bare.version, bare.rmg_py_commit) == (None, None)


def test_the_solve_names_arkane_with_the_version_its_log_states() -> None:
    payload, gap = build_network_pdep_payload(FIXTURE_DIR)
    assert payload["solve"]["software_release"] == {
        "name": "Arkane",
        "version": "3.2.0",
        "revision": _RMG_PY_COMMIT,
    }
    assert "workflow_tool_release" not in payload["solve"]
    assert payload["workflow_tool_release"] == {"name": "Arkane", "version": "3.2.0", "git_commit": _RMG_PY_COMMIT}
    assert gap.followups == []


def test_a_different_version_in_the_log_is_the_version_deposited(tmp_path) -> None:
    run = _copied_run(tmp_path)
    _rewrite(run / "arkane.log", "Version: 3.2.0", "Version: 3.1.0")
    payload, _gap = build_network_pdep_payload(run)
    assert payload["solve"]["software_release"]["version"] == "3.1.0"
    assert payload["workflow_tool_release"]["version"] == "3.1.0"


@pytest.mark.parametrize("log", ["missing", "no_banner"])
def test_a_run_whose_log_states_no_version_names_no_software_and_is_refused(tmp_path, log) -> None:
    run = _copied_run(tmp_path)
    if log == "missing":
        (run / "arkane.log").unlink()
    else:
        (run / "arkane.log").write_text("Loading species N2H4...\nLoading network hydrazine...\n")

    payload, gap = build_network_pdep_payload(run)
    assert "software_release" not in payload["solve"]
    assert payload["workflow_tool_release"] == {"name": "Arkane"}
    assert any("no Arkane version found" in item for item in gap.followups)
    with pytest.raises(ValidationError) as refused:
        NetworkPDepUploadRequest.model_validate(payload)
    (error,) = refused.value.errors()
    assert error["ctx"]["error"].code == "network_solve_software_missing"


@pytest.mark.parametrize(
    ("written", "token"),
    [
        ("modified strong collision", "modified_strong_collision"),
        ("reservoir state", "reservoir_state"),
        ("chemically-significant eigenvalues", "chemically_significant_eigenvalues"),
        ("simulation least squares", "simulation_least_squares"),
        ("Reservoir State", "reservoir_state"),
    ],
)
def test_each_arkane_method_string_becomes_its_token(tmp_path, written, token) -> None:
    run = _copied_run(tmp_path)
    _rewrite(run / "input.py", "method = 'modified strong collision'", f"method = '{written}'")
    payload, _gap = build_network_pdep_payload(run)
    assert payload["solve"]["me_method"] == token
    assert "note" not in payload["solve"]
    assert NetworkPDepUploadRequest.model_validate(payload).solve.me_method is NetworkSolveMethod(token)


def test_a_method_string_arkane_does_not_have_is_deposited_as_other_with_the_string_in_the_note(tmp_path) -> None:
    run = _copied_run(tmp_path)
    _rewrite(run / "input.py", "method = 'modified strong collision'", "method = 'strong collision'")
    payload, _gap = build_network_pdep_payload(run)
    assert payload["solve"]["me_method"] == "other"
    assert payload["solve"]["note"] == "Arkane pressureDependence method as written in the input: 'strong collision'."
    NetworkPDepUploadRequest.model_validate(payload)


def test_a_run_that_states_no_method_states_none_and_is_refused(tmp_path) -> None:
    run = _copied_run(tmp_path)
    _rewrite(run / "input.py", "    method = 'modified strong collision',\n", "")
    payload, _gap = build_network_pdep_payload(run)
    assert "me_method" not in payload["solve"]
    with pytest.raises(ValidationError) as refused:
        NetworkPDepUploadRequest.model_validate(payload)
    (error,) = refused.value.errors()
    assert error["ctx"]["error"].code == "network_solve_method_missing"


TRANSPORT_SOURCES = Path(__file__).parents[1] / "fixtures" / "pdep" / "hydrazine_mrci_transport_sources.json"

_JASPER_MILLER_2014 = {
    "kind": "article",
    "title": (
        "Lennard-Jones parameters for combustion and chemical kinetics modeling from "
        "full-dimensional intermolecular potentials"
    ),
    "journal": "Combust. Flame",
    "year": 2014,
    "volume": "161",
    "pages": "101",
}
_ONEDMIN = "(OneDMin, N2 as bath gas, DF-MP2/aug-cc-pVDZ potential)"


def _declared_payload():
    from scripts.pdep_ingestion.builder import load_transport_declaration

    return build_network_pdep_payload(FIXTURE_DIR, transport_declaration=load_transport_declaration(TRANSPORT_SOURCES))


def test_without_a_declaration_the_builder_invents_no_origin_and_the_coverage_names_each_species() -> None:
    payload, gap = build_network_pdep_payload(FIXTURE_DIR)
    assert [s["key"] for s in payload["species"] if "transport" in s] == []
    assert "transport_sources" not in payload["solve"]
    assert gap.transport_declared == []
    assert sorted(gap.transport_undeclared) == ["H2", "H2NN", "N2H4", "nitrogen"]
    request = NetworkPDepUploadRequest.model_validate(payload)
    assert request.solve.transport_sources == []


def test_a_declared_species_gets_its_declared_origin_note_and_literature_and_the_inputs_numbers() -> None:
    payload, gap = _declared_payload()
    transport = {s["key"]: s.get("transport") for s in payload["species"]}

    # sigma in angstrom as written; epsilon in J/mol divided by the gas constant.
    assert transport["N2H4"] == {
        "scientific_origin": "computed",
        "sigma_angstrom": 3.62,
        "epsilon_over_k_k": pytest.approx(2866.18 / _GAS_CONSTANT, rel=1e-12),
        "literature": _JASPER_MILLER_2014,
        "note": (
            f"Sigma and epsilon equal the N2H4 entry of the RMG-database transport library OneDMinN2 {_ONEDMIN}; "
            "the input gives sigma to three significant figures (3.62, library 3.617)."
        ),
    }
    # OneDMinN2 states 344.722 K; the input prints J/mol to 0.01, which is 6e-4 K.
    assert transport["N2H4"]["epsilon_over_k_k"] == pytest.approx(344.722, abs=6e-4)
    assert transport["H2NN"] == {
        "scientific_origin": "computed",
        "sigma_angstrom": 3.47,
        "epsilon_over_k_k": pytest.approx(3222.33 / _GAS_CONSTANT, rel=1e-12),
        "literature": _JASPER_MILLER_2014,
        "note": (
            f"Sigma and epsilon equal the H2NN(S) entry of the RMG-database transport library OneDMinN2 {_ONEDMIN}; "
            "the input gives sigma to three significant figures (3.47, library 3.467)."
        ),
    }
    # The bath gas gives epsilon in K and the other TransportData quantities; 0 C*m is 0 D.
    assert transport["nitrogen"] == {
        "scientific_origin": "computed",
        "sigma_angstrom": 3.461,
        "epsilon_over_k_k": 322.846,
        "dipole_debye": 0.0,
        "polarizability_angstrom3": 1.76,
        "rotational_relaxation": 4.0,
        "literature": _JASPER_MILLER_2014,
        "note": (
            f"Sigma and epsilon equal the N2 entry of the RMG-database transport library OneDMinN2 {_ONEDMIN}. "
            "The dipole moment, polarizability and rotational relaxation number in the input are not that entry's "
            "(library: 1.781 D, 0 A^3, 1.0). Comment in the Arkane input: Jasper, ANL"
        ),
    }
    # H2 has no declaration: no block, not cited, named in the coverage.
    assert transport["H2"] is None
    assert sorted(gap.transport_declared) == ["H2NN", "N2H4", "nitrogen"]
    assert gap.transport_undeclared == ["H2"]
    assert payload["solve"]["transport_sources"] == [
        {"species_key": "H2NN"},
        {"species_key": "N2H4"},
        {"species_key": "nitrogen"},
    ]
    assert gap.followups == []
    NetworkPDepUploadRequest.model_validate(payload)


def test_a_declaration_without_note_or_literature_states_only_the_origin(tmp_path) -> None:
    from tckdb_schemas.enums import ScientificOriginKind

    from scripts.pdep_ingestion.builder import TransportDeclaration, load_transport_declaration

    declaration_file = tmp_path / "sources.json"
    declaration_file.write_text('{"N2H4": {"scientific_origin": "experimental"}}')
    payload, gap = build_network_pdep_payload(
        FIXTURE_DIR, transport_declaration=load_transport_declaration(declaration_file)
    )
    block = next(s for s in payload["species"] if s["key"] == "N2H4")["transport"]
    assert block == {
        "scientific_origin": "experimental",
        "sigma_angstrom": 3.62,
        "epsilon_over_k_k": pytest.approx(2866.18 / _GAS_CONSTANT, rel=1e-12),
    }
    assert payload["solve"]["transport_sources"] == [{"species_key": "N2H4"}]
    assert sorted(gap.transport_undeclared) == ["H2", "H2NN", "nitrogen"]
    assert load_transport_declaration(declaration_file) == {"N2H4": TransportDeclaration(ScientificOriginKind.experimental)}


def test_a_declared_label_the_run_does_not_contain_is_an_error(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    declaration_file = tmp_path / "sources.json"
    declaration_file.write_text(
        '{"N2H4": {"scientific_origin": "computed"}, "N2H5": {"scientific_origin": "computed"}}'
    )
    with pytest.raises(ValueError, match=r"names \['N2H5'\], which the Arkane input does not define"):
        build_network_pdep_payload(FIXTURE_DIR, transport_declaration=load_transport_declaration(declaration_file))


def test_a_declaration_for_a_species_whose_input_states_no_parameters_is_reported_not_dropped(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    run = _copied_run(tmp_path)
    _rewrite(
        run / "input.py",
        "        collisionModel = TransportData(sigma=(3.62,'angstrom'), epsilon=(2866.18,'J/mol')),\n",
        "",
    )
    declaration_file = tmp_path / "sources.json"
    declaration_file.write_text('{"N2H4": {"scientific_origin": "computed"}}')
    payload, gap = build_network_pdep_payload(run, transport_declaration=load_transport_declaration(declaration_file))
    assert "transport" not in next(s for s in payload["species"] if s["key"] == "N2H4")
    assert any(item.startswith("transport declaration for N2H4 gave no transport block") for item in gap.followups)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "expected a JSON object mapping species labels"),
        ('{"N2H4": "computed"}', "'N2H4': expected an object"),
        ('{"N2H4": {}}', "scientific_origin must be one of"),
        ('{"N2H4": {"scientific_origin": "measured"}}', "got 'measured'"),
        ('{"N2H4": {"scientific_origin": "computed", "sigma_angstrom": 3.6}}', r"unknown keys \['sigma_angstrom'\]"),
        ('{"N2H4": {"scientific_origin": "computed", "note": "  "}}', "note must be a non-empty string"),
        ('{"N2H4": {"scientific_origin": "computed", "literature": {"journal": "J"}}}', "not a valid literature"),
        ("{not json", "not valid JSON"),
    ],
)
def test_a_malformed_declaration_is_refused_naming_the_label(tmp_path, text, message) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    declaration_file = tmp_path / "sources.json"
    declaration_file.write_text(text)
    with pytest.raises(ValueError, match=message):
        load_transport_declaration(declaration_file)


def test_a_doi_alone_is_an_accepted_literature_fragment(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    declaration_file = tmp_path / "sources.json"
    declaration_file.write_text('{"N2H4": {"scientific_origin": "computed", "literature": {"doi": "10.1000/xyz"}}}')
    assert load_transport_declaration(declaration_file)["N2H4"].literature == {"doi": "10.1000/xyz"}


def test_the_cli_reads_the_declaration_names_the_undeclared_species_and_refuses_an_unknown_label(tmp_path, capsys) -> None:
    from scripts.pdep_ingestion import cli

    assert cli.main([str(FIXTURE_DIR), "--transport-sources", str(TRANSPORT_SOURCES), "--no-validate"]) == 0
    captured = capsys.readouterr()
    assert "transport blocks with a declared origin (3): ['N2H4', 'H2NN', 'nitrogen']" in captured.err
    assert "NO TRANSPORT BLOCK (collision parameters in the input, no origin declared) (1): ['H2']" in captured.err
    assert '"scientific_origin": "computed"' in captured.out

    assert cli.main([str(FIXTURE_DIR), "--no-validate"]) == 0
    err = capsys.readouterr().err
    assert "NO TRANSPORT BLOCK (collision parameters in the input, no origin declared) (4):" in err

    unknown = tmp_path / "unknown.json"
    unknown.write_text('{"N2H5": {"scientific_origin": "computed"}}')
    assert cli.main([str(FIXTURE_DIR), "--transport-sources", str(unknown), "--no-validate"]) == 2
    assert "ERROR: transport declaration names ['N2H5']" in capsys.readouterr().err

    assert cli.main([str(FIXTURE_DIR), "--transport-sources", str(tmp_path / "missing.json")]) == 2
    assert "ERROR:" in capsys.readouterr().err


def test_the_dual_form_build_takes_the_same_declaration() -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    payload, gap = build_dual_form_payload(
        FIXTURE_DIR,
        PLOG_FIXTURE_DIR,
        transport_declaration=load_transport_declaration(TRANSPORT_SOURCES),
    )
    assert payload["solve"]["transport_sources"] == [
        {"species_key": "H2NN"},
        {"species_key": "N2H4"},
        {"species_key": "nitrogen"},
    ]
    assert gap.transport_undeclared == ["H2"]


def test_a_species_with_no_collision_model_gets_no_transport_block_and_no_source(tmp_path) -> None:
    run = _copied_run(tmp_path)
    _rewrite(
        run / "input.py",
        "        collisionModel = TransportData(sigma=(3.62,'angstrom'), epsilon=(2866.18,'J/mol')),\n",
        "",
    )
    from scripts.pdep_ingestion.builder import load_transport_declaration

    payload, gap = build_network_pdep_payload(run, transport_declaration=load_transport_declaration(TRANSPORT_SOURCES))
    assert "transport" not in next(s for s in payload["species"] if s["key"] == "N2H4")
    assert payload["solve"]["transport_sources"] == [{"species_key": "H2NN"}, {"species_key": "nitrogen"}]
    assert "N2H4" not in gap.transport_undeclared
    NetworkPDepUploadRequest.model_validate(payload)


def test_collision_parameters_in_units_the_builder_does_not_convert_are_left_out(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    run = _copied_run(tmp_path)
    _rewrite(run / "input.py", "sigma=(3.62,'angstrom')", "sigma=(3.62,'bohr')")
    payload, gap = build_network_pdep_payload(run, transport_declaration=load_transport_declaration(TRANSPORT_SOURCES))
    assert "transport" not in next(s for s in payload["species"] if s["key"] == "N2H4")
    assert {"species_key": "N2H4"} not in payload["solve"]["transport_sources"]
    assert any("collisionModel of N2H4 not converted" in item for item in gap.followups)


@pytest.mark.parametrize(
    ("line", "protocol"),
    [
        ("    activeJRotor = True,\n", {"version": 1, "resolution": "energy"}),
        ("    activeJRotor = False,\n", {"version": 1, "resolution": "energy_angular_momentum"}),
        ("", None),
        ("    #activeJRotor = True,\n", None),
    ],
)
def test_the_resolution_is_stated_only_where_the_input_sets_the_j_rotor(tmp_path, line, protocol) -> None:
    run = _copied_run(tmp_path)
    _rewrite(run / "input.py", "    activeJRotor = True,\n", line)
    payload, _gap = build_network_pdep_payload(run)
    assert payload["solve"].get("protocol") == protocol
    assert "channel_treatments" not in payload["solve"]


_SOLVE_SETTING_WARNINGS = {
    "network_solve_energy_grid_not_stated",
    "network_solve_lennard_jones_not_linked",
    "network_solve_resolution_not_stated",
    "network_channel_barrierless_treatment_not_stated",
}


_HYDRAZINE_WARNING_CODES = [
    "network_wide_energy_transfer_scope",
    "reaction_atom_map_absent",
    "transition_state_missing_irc_evidence",
]


def _declared_request():
    from scripts.pdep_ingestion.builder import load_transport_declaration

    return build_network_pdep_request(FIXTURE_DIR, transport_declaration=load_transport_declaration(TRANSPORT_SOURCES))


def test_the_hydrazine_deposit_stores_its_solve_settings_and_carries_none_of_the_setting_warnings(db_engine) -> None:
    request = _declared_request()
    warnings: list = []
    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None, warnings=warnings)
        session.flush()
        solve = session.scalars(select(NetworkSolve).where(NetworkSolve.network_id == network.id)).one()

        assert solve.me_method is NetworkSolveMethod.modified_strong_collision
        release = session.get(SoftwareRelease, solve.software_release_id)
        assert (release.software.name, release.version, release.revision) == ("Arkane", "3.2.0", _RMG_PY_COMMIT)
        stated = {k: v for k, v in solve.protocol_declaration.items() if v is not None}
        assert stated == {"version": 1, "resolution": "energy"}
        assert len(solve.bath_gases) == 1

        links = session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all()
        assert len(links) == 3
        records = [session.get(Transport, link.transport_id) for link in links]
        stored = sorted((r.sigma_angstrom, r.epsilon_over_k_k) for r in records)
        assert stored == [
            (3.461, 322.846),
            (3.47, pytest.approx(3222.33 / _GAS_CONSTANT)),
            (3.62, pytest.approx(2866.18 / _GAS_CONSTANT)),
        ]
        assert {r.scientific_origin.value for r in records} == {"computed"}
        literature = {session.get(Literature, r.literature_id).title for r in records}
        assert literature == {_JASPER_MILLER_2014["title"]}

    codes = sorted({warning.code for warning in warnings})
    assert not _SOLVE_SETTING_WARNINGS & set(codes)
    assert codes == _HYDRAZINE_WARNING_CODES


def test_an_undeclared_hydrazine_deposit_links_no_collision_parameters_and_says_so(db_engine) -> None:
    request = build_network_pdep_request(FIXTURE_DIR)
    warnings: list = []
    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None, warnings=warnings)
        session.flush()
        solve = session.scalars(select(NetworkSolve).where(NetworkSolve.network_id == network.id)).one()
        assert session.scalars(select(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve.id)).all() == []
    (not_linked,) = [w for w in warnings if w.code == "network_solve_lennard_jones_not_linked"]
    # The warning concerns the species that collide: the one well and the bath gas.
    assert not_linked.context["species_not_linked"] == 2
    assert sorted(not_linked.context["depositor_supplied"]["species_keys"]) == ["N2H4", "nitrogen"]


def test_the_declared_hydrazine_payload_uploads_through_the_route_with_its_literal_warnings(client, db_session) -> None:
    payload, _gap = _declared_payload()
    response = client.post("/api/v1/uploads/networks/pdep", json=payload)
    assert response.status_code == 201, response.text[:600]
    assert sorted(w["code"] for w in response.json()["warnings"]) == _HYDRAZINE_WARNING_CODES

    stored = {
        t.sigma_angstrom: t
        for t in db_session.scalars(select(Transport).where(Transport.sigma_angstrom.in_([3.461, 3.47, 3.62, 2.92])))
    }
    assert sorted(stored) == [3.461, 3.47, 3.62]
    assert {t.scientific_origin.value for t in stored.values()} == {"computed"}
    assert stored[3.62].note.startswith("Sigma and epsilon equal the N2H4 entry of the RMG-database transport library")


def test_the_undeclared_hydrazine_payload_uploads_through_the_route_and_warns_about_the_unlinked_species(client, db_session) -> None:
    payload, _gap = build_network_pdep_payload(FIXTURE_DIR)
    response = client.post("/api/v1/uploads/networks/pdep", json=payload)
    assert response.status_code == 201, response.text[:600]
    warnings = response.json()["warnings"]
    assert sorted(w["code"] for w in warnings) == sorted(
        [*_HYDRAZINE_WARNING_CODES, "network_solve_lennard_jones_not_linked"]
    )
    assert db_session.scalars(select(Transport)).all() == []


def test_the_hydrazine_deposit_warns_about_each_setting_its_run_does_not_state(tmp_path, db_engine) -> None:
    """With the collision models and the J-rotor keyword taken out of the input, their two warnings come back."""
    run = _copied_run(tmp_path)
    text = (run / "input.py").read_text()
    kept = [
        line for line in text.splitlines(keepends=True)
        if "collisionModel = TransportData(sigma" not in line and "activeJRotor" not in line
    ]
    nitrogen = "".join(kept).replace(
        """    collisionModel = TransportData(shapeIndex=1, epsilon=(322.846,'K'), sigma=(3.461,'angstroms'), dipoleMoment=(0,'C*m'),
    polarizability=(1.76,'angstroms^3'), rotrelaxcollnum=4.0, comment=\"\"\"Jasper, ANL\"\"\"),
""",
        "",
    )
    assert "TransportData" not in nitrogen
    (run / "input.py").write_text(nitrogen)

    request = build_network_pdep_request(run)
    warnings: list = []
    with _rolled_back_session(db_engine) as session:
        persist_network_pdep_upload(session, request, created_by=None, warnings=warnings)
        session.flush()
    codes = {warning.code for warning in warnings}
    assert codes & _SOLVE_SETTING_WARNINGS == {
        "network_solve_lennard_jones_not_linked",
        "network_solve_resolution_not_stated",
    }
    assert codes - _SOLVE_SETTING_WARNINGS == set(_HYDRAZINE_WARNING_CODES)


_ET_NOTE = "by analogy to N3H5, private communication (J. Jasper, Argonne)"
_ET_FIXED_NOTE = "The run declared a single energyTransferModel for the whole network; no per-well value was determined."


def _sources_file(tmp_path: Path, energy_transfer: object | None, *, species: bool = True) -> Path:
    import json

    sources = json.loads(TRANSPORT_SOURCES.read_text()) if species else {}
    if energy_transfer is not None:
        sources["energy_transfer"] = energy_transfer
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(sources))
    return path


def _energy_transfer_payload(path: Path):
    from scripts.pdep_ingestion.builder import load_energy_transfer_declaration, load_transport_declaration

    return build_network_pdep_payload(
        FIXTURE_DIR,
        transport_declaration=load_transport_declaration(path),
        energy_transfer_declaration=load_energy_transfer_declaration(path),
    )


def test_declared_energy_transfer_origin_replaces_the_fixed_note(tmp_path) -> None:
    path = _sources_file(tmp_path, {"scientific_origin": "estimated", "note": _ET_NOTE})
    payload, gap = _energy_transfer_payload(path)
    (entry,) = payload["solve"]["energy_transfer"]
    assert entry["scientific_origin"] == "estimated"
    assert entry["note"] == _ET_NOTE
    assert "literature" not in entry
    assert gap.energy_transfer_origin_declared is True
    request = NetworkPDepUploadRequest.model_validate(payload)
    assert request.solve.energy_transfer[0].scientific_origin.value == "estimated"


def test_declared_energy_transfer_literature_is_carried(tmp_path) -> None:
    fragment = {"kind": "article", "title": "Energy transfer of N3H5", "year": 2020}
    path = _sources_file(tmp_path, {"scientific_origin": "computed", "literature": fragment})
    payload, _ = _energy_transfer_payload(path)
    (entry,) = payload["solve"]["energy_transfer"]
    assert entry["literature"] == fragment
    assert "note" not in entry


def test_load_transport_declaration_ignores_the_energy_transfer_key(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_transport_declaration

    path = _sources_file(tmp_path, {"scientific_origin": "estimated"})
    assert set(load_transport_declaration(path)) == {"N2H4", "H2NN", "H2", "nitrogen"}


@pytest.mark.parametrize(
    "entry",
    [
        {"scientific_origin": "estimated", "alpha0": 175},
        {"scientific_origin": "guessed"},
        {"scientific_origin": "estimated", "note": "  "},
        {"note": _ET_NOTE},
        "estimated",
    ],
)
def test_malformed_energy_transfer_declaration_is_refused(tmp_path, entry) -> None:
    from scripts.pdep_ingestion.builder import load_energy_transfer_declaration

    with pytest.raises(ValueError, match="energy_transfer"):
        load_energy_transfer_declaration(_sources_file(tmp_path, entry))


def test_energy_transfer_declared_for_a_run_without_a_model_is_refused(tmp_path) -> None:
    run = _copied_run(tmp_path)
    text = (run / "input.py").read_text()
    (run / "input.py").write_text(re.sub(r"\n\s*energyTransferModel = SingleExponentialDown\([^\n]*\n", "\n", text))
    path = _sources_file(tmp_path, {"scientific_origin": "estimated"})
    from scripts.pdep_ingestion.builder import load_energy_transfer_declaration

    with pytest.raises(ValueError, match="energy_transfer"):
        build_network_pdep_payload(run, energy_transfer_declaration=load_energy_transfer_declaration(path))


def test_undeclared_energy_transfer_payload_is_unchanged() -> None:
    """Regression guard, green before the change: with no declaration the entry is the fixed note and states no origin."""
    payload, _ = build_network_pdep_payload(FIXTURE_DIR)
    (entry,) = payload["solve"]["energy_transfer"]
    assert entry == {
        "scope": "network_wide",
        "model": "single_exponential_down",
        "alpha0_cm_inv": 175.0,
        "t_exponent": 0.52,
        "t_ref_k": 298.0,
        "note": _ET_FIXED_NOTE,
    }


def test_an_absent_energy_transfer_key_is_no_declaration_and_the_coverage_says_so(tmp_path) -> None:
    from scripts.pdep_ingestion.builder import load_energy_transfer_declaration

    assert load_energy_transfer_declaration(_sources_file(tmp_path, None)) is None
    _, gap = build_network_pdep_payload(FIXTURE_DIR)
    assert gap.energy_transfer_origin_declared is False


def test_declared_energy_transfer_persists_and_still_warns_network_wide(db_engine, tmp_path) -> None:
    path = _sources_file(tmp_path, {"scientific_origin": "estimated", "note": _ET_NOTE})
    payload, _ = _energy_transfer_payload(path)
    request = NetworkPDepUploadRequest.model_validate(payload)
    warnings: list = []
    with _rolled_back_session(db_engine) as session:
        network = persist_network_pdep_upload(session, request, created_by=None, warnings=warnings)
        session.flush()
        solve = session.scalars(select(NetworkSolve).where(NetworkSolve.network_id == network.id)).one()
        row = session.scalars(
            select(NetworkSolveEnergyTransfer).where(NetworkSolveEnergyTransfer.solve_id == solve.id)
        ).one()
        assert row.scientific_origin.value == "estimated"
        assert row.literature_id is None
        assert row.note == _ET_NOTE
    assert "network_wide_energy_transfer_scope" in {w.code for w in warnings}

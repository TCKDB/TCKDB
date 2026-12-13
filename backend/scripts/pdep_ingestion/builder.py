"""Assemble a ``NetworkPDepUploadRequest`` from a parsed Arkane PDep run.

Mirrors the assembly approach of ``scripts/arc_ingestion/builder.py`` (build
plain dicts, then ``model_validate`` into the Pydantic request), but targets
the unified pressure-dependent-network schema instead of the single-reaction
computed-reaction bundle.

Data sourcing (per field):

- Identity (SMILES / multiplicity)        <- ``input.py`` + ``Data/<x>.py``
- Geometry (XYZ)                          <- ``supporting_information.csv``
- SP electronic energy (MRCI+Davidson)    <- CSV ``Electronic energy (J/mol)``
- Freq frequencies + ZPE                  <- CSV (unscaled) + E0-Eelec
- Hindered rotor presence (N2H4)          <- ``output.py`` conformer + ``Data``
- Topology (states / channels / solve)    <- ``input.py`` network/pdep
- Fitted Chebyshev k(T,P) per channel     <- ``output.py`` pdepreaction blocks
- Arkane version and RMG-Py commit        <- ``arkane.log`` banner
- Lennard-Jones parameters per species    <- ``input.py`` ``collisionModel``
- Origin of those parameters              <- the transport-source declaration, when the caller supplies one
- Energy-transfer model                   <- ``input.py`` ``energyTransferModel``
- Origin of that model                    <- the ``energy_transfer`` entry of the same declaration, when supplied
- Master-equation resolution (E or E,J)   <- ``input.py`` ``activeJRotor``

A field the run does not state is left out of the payload, never filled in: with no ``arkane.log`` the solve names
no ``software_release`` and the upload refuses it (``network_solve_software_missing``).

The three parser gotchas are handled here (see ``units.py``):

1. Grain size kcal/mol -> cm^-1 (``kcal_mol_to_cm_inv``).
2. Chebyshev pressure domain: ``output.py`` labels it *bar* (matching
   ``input.py``); ``chem.inp`` prints the same domain in *atm*. We read
   ``output.py`` and take bar directly -- no atm->bar conversion is applied,
   and the Chebyshev coefficients are unit-invariant under that relabelling.
3. ``Log(...)`` paths re-rooted at ``<run_dir>/Data`` (``resolve_log_path``), also when the author's directory is
   named ``data_<tag>``. With ``data_root``, a log or data file not under ``<run_dir>/Data`` is looked for there.
A data file from there whose ``Log()`` paths name another data directory than ``input.py`` does is refused and named in
the follow-ups; the files taken from there are listed in ``GapReport.data_files_from_data_root``.

With ``include_artifacts``, a transition state's ``irc.out`` / ``irc_<tag>.out`` files beside its frequency log are
attached as ``irc`` calculations (``find_irc_logs``), at the program, version, method and basis the log itself
states (``read_irc_log_level``); a log that does not state them is not attached and is named in the gap report.
The calculation is not linked to the transition state's geometry. A log carries no verdict, so no
``validation_evidence`` is written and the upload still warns ``transition_state_missing_irc_evidence``.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from tckdb_schemas.enums import ScientificOriginKind
from tckdb_schemas.frequency_completeness import atom_count_of_xyz
from tckdb_schemas.literature import LiteratureUploadRequest
from tckdb_schemas.network_channel_kind import derive_channel_kind

from scripts.arc_ingestion.arkane_parser import map_a_units

from .arkane_pdep_parser import (
    ArkaneConformer,
    ArkaneLogHeader,
    ChebyshevFit,
    CollisionModel,
    DataFile,
    PlogFit,
    SupportingInfo,
    find_irc_logs,
    named_data_directory,
    parse_all_conformers,
    parse_arkane_log,
    parse_data_file,
    parse_input_file,
    parse_pdep_arrhenius_reactions,
    parse_pdep_reactions_with_skips,
    parse_supporting_information,
    read_irc_log_level,
    resolve_log_path,
)
from .units import (
    HARTREE_TO_KJ_MOL,
    atm_to_bar,
    dipole_to_debye,
    ea_to_kj_mol,
    epsilon_to_kelvin,
    j_mol_to_hartree,
    kcal_mol_to_cm_inv,
    polarizability_to_angstrom3,
    sigma_to_angstrom,
)

# Arkane declares the ESS per level-of-theory as a lowercase token
# (``software="gaussian"``). Canonicalise that token to a software_release ref
# rather than hardcoding one program for the whole run: a cross-LOT run (e.g.
# CCSD(T)-F12 on ORCA) must carry its own declared software, not Gaussian.
#
# Entries reproduce the canonical release each token denotes. The Gaussian
# token carries version "09": absent an explicit version in the LOT
# declaration, that is the release this project's Arkane runs use (and it is
# what the ESS log headers report). Unknown tokens fall back to the raw token
# as the name (still derived from the run, never a fixed program).
_SOFTWARE_REGISTRY: dict[str, dict] = {
    "gaussian": {"name": "Gaussian", "version": "09"},
    "gaussian09": {"name": "Gaussian", "version": "09"},
    "gaussian16": {"name": "Gaussian", "version": "16"},
    "g09": {"name": "Gaussian", "version": "09"},
    "g16": {"name": "Gaussian", "version": "16"},
    "molpro": {"name": "Molpro"},
    "orca": {"name": "ORCA"},
    "qchem": {"name": "Q-Chem"},
    "psi4": {"name": "Psi4"},
    "terachem": {"name": "TeraChem"},
    "cfour": {"name": "CFOUR"},
}

#: Arkane's ``pressureDependence(method=...)`` strings and the ``me_method`` token each one is.
_ARKANE_METHODS: dict[str, str] = {
    "modified strong collision": "modified_strong_collision",
    "reservoir state": "reservoir_state",
    "chemically-significant eigenvalues": "chemically_significant_eigenvalues",
    "simulation least squares": "simulation_least_squares",
}


def _arkane_release(header: ArkaneLogHeader | None) -> dict | None:
    """The ``software_release`` of the Arkane that ran, from its log banner; None when no version is stated.

    The RMG-Py commit goes in ``revision``: Arkane ships inside RMG-Py and has no revision label of its own.
    """
    if header is None or header.version is None:
        return None
    release = {"name": "Arkane", "version": header.version}
    if header.rmg_py_commit:
        release["revision"] = header.rmg_py_commit
    return release


def _arkane_workflow_tool(header: ArkaneLogHeader | None) -> dict:
    """Arkane as the workflow tool of the deposit, with the version and commit its log states."""
    tool: dict = {"name": "Arkane"}
    if header is not None and header.version is not None:
        tool["version"] = header.version
    if header is not None and header.rmg_py_commit:
        tool["git_commit"] = header.rmg_py_commit
    return tool


@dataclass(frozen=True)
class TransportDeclaration:
    """What the person running the ingestion states about where one species' collision parameters come from."""

    scientific_origin: ScientificOriginKind
    note: str | None = None
    literature: dict | None = None


#: The same three statements about the network's energy-transfer model.
EnergyTransferDeclaration = TransportDeclaration

_DECLARATION_KEYS = frozenset({"scientific_origin", "note", "literature"})

#: The top-level key of the declaration file that describes the energy-transfer model, not a species.
ENERGY_TRANSFER_KEY = "energy_transfer"


def _read_declaration_file(path: Path) -> dict:
    path = Path(path)
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path.name}: not valid JSON ({exc})") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name}: expected a JSON object mapping species labels to declarations")
    return raw


def _parse_declaration(entry: object, where: str, numbers_from: str) -> TransportDeclaration:
    """One declaration entry: required ``scientific_origin``, optional ``note`` and ``literature``."""
    if not isinstance(entry, dict):
        raise ValueError(f"{where}: expected an object with scientific_origin, note and literature")
    unknown = sorted(set(entry) - _DECLARATION_KEYS)
    if unknown:
        raise ValueError(
            f"{where}: unknown keys {unknown}; only {sorted(_DECLARATION_KEYS)} are accepted "
            f"({numbers_from} come from the Arkane input)"
        )
    try:
        origin = ScientificOriginKind(entry.get("scientific_origin"))
    except ValueError:
        raise ValueError(
            f"{where}: scientific_origin must be one of {[kind.value for kind in ScientificOriginKind]}, "
            f"got {entry.get('scientific_origin')!r}"
        ) from None
    note = entry.get("note")
    if note is not None and (not isinstance(note, str) or not note.strip()):
        raise ValueError(f"{where}: note must be a non-empty string")
    literature = entry.get("literature")
    if literature is not None:
        try:
            literature = LiteratureUploadRequest.model_validate(literature).model_dump(mode="json", exclude_none=True)
        except ValueError as exc:
            raise ValueError(f"{where}: literature is not a valid literature fragment ({exc})") from exc
    return TransportDeclaration(origin, note.strip() if note else None, literature)


def load_transport_declaration(path: Path) -> dict[str, TransportDeclaration]:
    """Read a transport-source declaration: a JSON object mapping a species label to its origin.

    Each entry has a required ``scientific_origin`` (``computed``, ``experimental`` or ``estimated``), an optional
    ``note`` and an optional ``literature`` fragment (a DOI or ISBN, or ``kind`` and ``title`` with the other
    fields of the upload's literature fragment). Numbers are not accepted: sigma, epsilon and the rest always come
    from the Arkane input. The reserved key ``energy_transfer`` is not a species; see
    :func:`load_energy_transfer_declaration`. Raises ``ValueError`` naming the file and the label on anything else.
    """
    raw = _read_declaration_file(path)
    return {
        label: _parse_declaration(entry, f"{Path(path).name}: {label!r}", "collision parameters")
        for label, entry in raw.items()
        if label != ENERGY_TRANSFER_KEY
    }


def load_energy_transfer_declaration(path: Path) -> EnergyTransferDeclaration | None:
    """Read the origin of the network's energy-transfer model from the ``energy_transfer`` key of the same file.

    The entry has the shape of a species entry. None when the key is absent. Raises ``ValueError`` naming the file
    and ``energy_transfer`` on anything else.
    """
    raw = _read_declaration_file(path)
    if ENERGY_TRANSFER_KEY not in raw:
        return None
    return _parse_declaration(raw[ENERGY_TRANSFER_KEY], f"{Path(path).name}: {ENERGY_TRANSFER_KEY!r}", "energy-transfer parameters")


def _transport_block(
    model: CollisionModel | None,
    declaration: TransportDeclaration | None,
    gap: GapReport,
    label: str,
) -> dict | None:
    """The transport block of one species from its ``collisionModel`` and the caller's declaration of its origin.

    None when the input states no sigma and epsilon, or when no origin was declared for the species: the upload
    schema fills an omitted ``scientific_origin`` with ``computed``, so a block without a declared origin would
    still claim one.
    """
    if model is None or model.sigma is None or model.epsilon is None:
        return None
    if declaration is None:
        gap.transport_undeclared.append(label)
        return None
    try:
        block: dict = {
            "scientific_origin": declaration.scientific_origin.value,
            "sigma_angstrom": sigma_to_angstrom(*model.sigma),
            "epsilon_over_k_k": epsilon_to_kelvin(*model.epsilon),
        }
        if model.dipole_moment is not None:
            block["dipole_debye"] = dipole_to_debye(*model.dipole_moment)
        if model.polarizability is not None:
            block["polarizability_angstrom3"] = polarizability_to_angstrom3(*model.polarizability)
    except ValueError as exc:
        gap.followups.append(f"collisionModel of {label} not converted ({exc}); transport block omitted")
        return None
    if model.rotational_relaxation is not None:
        block["rotational_relaxation"] = model.rotational_relaxation
    if declaration.literature is not None:
        block["literature"] = dict(declaration.literature)
    note = [declaration.note] if declaration.note else []
    if model.comment:
        note.append(f"Comment in the Arkane input: {model.comment.strip()}")
    if note:
        block["note"] = " ".join(note)
    gap.transport_declared.append(label)
    return block


def _spin_multiplicity(label: str, data, conf, gap: GapReport) -> int:
    """The multiplicity Arkane ran with (``output.py``), else the data file's, else 1.

    A data file that disagrees with ``output.py``, and a multiplicity stated in neither, are named in the
    coverage report.
    """
    executed = conf.spin_multiplicity if conf else None
    declared = data.spin_multiplicity if data else None
    if executed and declared and executed != declared:
        gap.followups.append(
            f"{label}: the data file gives spinMultiplicity = {declared}, output.py gives {executed}; "
            f"{executed} used"
        )
    if not (executed or declared):
        gap.followups.append(f"{label}: no spin multiplicity in output.py or the data file; 1 assumed")
    return executed or declared or 1


def _software_release(token: str | None) -> dict | None:
    """Map an Arkane software token to a software_release ref dict.

    Returns ``None`` when no software was declared (so the caller omits the
    optional ``software_release`` rather than inventing a program). A token not
    in the registry is passed through as the release ``name`` verbatim.
    """
    if not token:
        return None
    key = token.strip().lower()
    entry = _SOFTWARE_REGISTRY.get(key)
    if entry is not None:
        return dict(entry)
    return {"name": token.strip()}


@dataclass
class _ParsedRun:
    run_dir: Path
    inp: object
    conformers: dict[str, ArkaneConformer]
    fits: list[ChebyshevFit]
    pdep_skips: list
    csv: dict[str, SupportingInfo]
    data_files: dict[str, DataFile]
    arkane: ArkaneLogHeader | None = None
    data_root: Path | None = None
    data_root_files: list[str] = field(default_factory=list)
    data_root_refused: list[str] = field(default_factory=list)


#: Treatments that claim hindered rotors; a statmech record stating one lists its torsions.
ROTOR_AWARE_TREATMENTS = frozenset({"rrho_1d", "rrho_nd", "rrho_1d_nd"})


@dataclass
class GapReport:
    """What did and did not parse from a run (the deliverable gap trail)."""

    species_built: list[str] = field(default_factory=list)
    species_skipped: list[tuple[str, str]] = field(default_factory=list)
    species_with_statmech: list[str] = field(default_factory=list)
    ts_built: list[str] = field(default_factory=list)
    ts_stub_no_geometry: list[str] = field(default_factory=list)
    ts_irc_logs: list[str] = field(default_factory=list)
    channels_built: int = 0
    channels_well_skipping: list[tuple[str, str]] = field(default_factory=list)
    channels_unmapped: list[tuple[str, str]] = field(default_factory=list)
    channels_duplicate: list[tuple[str, str]] = field(default_factory=list)
    pdep_non_chebyshev: list[tuple[str, str, str]] = field(default_factory=list)
    micro_reactions: int = 0
    torsions_emitted: list[str] = field(default_factory=list)
    treatment_unstated: list[str] = field(default_factory=list)
    unstorable_fields: list[str] = field(default_factory=list)
    transport_declared: list[str] = field(default_factory=list)
    transport_undeclared: list[str] = field(default_factory=list)
    energy_transfer_origin_declared: bool | None = None
    followups: list[str] = field(default_factory=list)
    data_files_from_data_root: list[str] = field(default_factory=list)


def _fit_bounds_bar_kelvin(fit: ChebyshevFit) -> tuple[float, float]:
    """Return (pmin_bar, pmax_bar), honouring the fit's labelled pressure unit.

    Nit (Fable): do not assume bar. ``output.py`` labels this run's Chebyshev
    domain in bar; the generic path must convert atm and reject anything else,
    and must verify the temperature axis is Kelvin.
    """
    if fit.temperature_units not in ("K", "kelvin"):
        raise ValueError(
            f"Chebyshev temperature units must be K, got {fit.temperature_units!r}."
        )
    if fit.pressure_units == "bar":
        return fit.pmin_value, fit.pmax_value
    if fit.pressure_units == "atm":
        return atm_to_bar(fit.pmin_value), atm_to_bar(fit.pmax_value)
    raise ValueError(
        f"Chebyshev pressure units must be bar or atm, got {fit.pressure_units!r}."
    )


def _resolve_data_file(run_dir: Path, data_file: str, data_root: Path | None = None) -> tuple[Path | None, bool]:
    """Resolve a declared species/TS ``Data/<x>.py`` data-file onto disk, and whether it came from ``data_root``.

    Mirrors :func:`resolve_log_path`'s re-rooting idea for the *data-file*
    reference itself: many runs record an absolute author-home path
    (``/home/.../PES.../data/NN.py``) that does not exist on this box. Tried in
    order: the path as given relative to ``run_dir``; the path as an existing
    absolute path; then the basename under ``<run_dir>/Data`` or
    ``<run_dir>/data``, then under ``data_root``. Returns ``None`` when nothing resolves.
    """
    as_given = run_dir / data_file
    if as_given.exists():
        return as_given, False
    absolute = Path(data_file)
    if absolute.is_absolute() and absolute.exists():
        return absolute, False
    base = Path(data_file).name
    for sub in ("Data", "data"):
        candidate = run_dir / sub / base
        if candidate.exists():
            return candidate, False
    if data_root is not None and (candidate := Path(data_root) / base).exists():
        return candidate, True
    return None, False


def _data_directories_disagree(declared: str, data_file: DataFile) -> list[str]:
    """The data directories a file's ``Log()`` paths name that differ from the one the input declared for it."""
    declared_directory = named_data_directory(declared)
    logs = [data_file.energy_log, data_file.geometry_log, data_file.frequencies_log, *data_file.scan_logs]
    named = {named_data_directory(log) for log in logs if log}
    return sorted(name for name in named - {None} if declared_directory is not None and name != declared_directory)


def _load_run(run_dir: Path, data_root: Path | None = None) -> _ParsedRun:
    run_dir = Path(run_dir)
    inp = parse_input_file((run_dir / "input.py").read_text())
    out_text = (run_dir / "output.py").read_text()
    conformers = parse_all_conformers(out_text)
    fits, pdep_skips = parse_pdep_reactions_with_skips(out_text)
    csv_path = run_dir / "supporting_information.csv"
    csv = parse_supporting_information(csv_path) if csv_path.exists() else {}

    # Only ``.py`` data-files carry the regex/Log statmech this parser reads;
    # ``.yml`` (Arkane YAML statmech) references are recognised at the input
    # level but not parsed here (recorded fail-loud in the builder instead).
    # A file taken from ``data_root`` is refused when its Log() paths name a data directory other than the one
    # the input names for it: sibling roots for other levels of theory share file names.
    data_files: dict[str, DataFile] = {}
    from_root: list[str] = []
    refused: list[str] = []
    declared = [(label, sp.data_file) for label, sp in inp.species.items()]
    declared += [(label, ts.data_file) for label, ts in inp.transition_states.items()]
    for label, data_file in declared:
        if not (data_file and data_file.endswith(".py")):
            continue
        p, in_root = _resolve_data_file(run_dir, data_file, data_root)
        if p is None:
            continue
        parsed = parse_data_file(p.read_text())
        if in_root:
            others = _data_directories_disagree(data_file, parsed)
            if others:
                refused.append(
                    f"{label}: data file {p.name} in the data root not used; the input names data directory "
                    f"{named_data_directory(data_file)}, the file's Log() paths name {', '.join(others)}"
                )
                continue
            from_root.append(f"{label}: {p.name}")
        data_files[label] = parsed
    log_path = run_dir / "arkane.log"
    arkane = parse_arkane_log(log_path.read_text(errors="replace")) if log_path.exists() else None
    return _ParsedRun(
        run_dir, inp, conformers, fits, pdep_skips, csv, data_files, arkane, data_root, from_root, refused
    )


def _lot_opt(inp) -> dict:
    return {
        "method": inp.opt_method or "wb97xd",
        "basis": inp.opt_basis or "def2tzvp",
    }


def _lot_energy(inp) -> dict:
    return {
        "method": inp.energy_method or "MRCI+Davidson",
        "basis": inp.energy_basis or "aug-cc-pV(T+d)Z",
    }


def _artifact(path: Path) -> dict | None:
    if not path.exists():
        return None
    content = path.read_bytes()
    return {
        "kind": "output_log",
        "filename": path.name,
        "content_base64": base64.b64encode(content).decode("ascii"),
        "sha256": hashlib.sha256(content).hexdigest(),
        "bytes": len(content),
    }


def _build_statmech(
    inp,
    info: SupportingInfo,
    conf: ArkaneConformer | None,
    scan_key: str | None,
    *,
    freq_key: str | None,
    sp_key: str | None,
) -> dict | None:
    """Build a ``StatmechInBundle`` dict for one reactive species.

    Carries the statistical-mechanics scalars parsed from the CSV/output.py
    (external symmetry, optical isomers, point group, rotor kind, treatment,
    frequency scale factor) and links source calculations owned by THIS
    species. N2H4's hindered rotor is emitted as a torsion referencing the
    species-local ``scan``-type calculation. A rotor-aware treatment
    (:data:`ROTOR_AWARE_TREATMENTS`) is stated only together with its torsions;
    without a scan calculation the treatment is left unstated.
    """
    statmech: dict = {"scientific_origin": "computed"}
    if info.symmetry_number is not None:
        statmech["external_symmetry"] = info.symmetry_number
    if info.optical_isomers is not None:
        statmech["optical_isomers"] = info.optical_isomers
    if info.point_group:
        statmech["point_group"] = info.point_group
    # Principal rotational constants (cm^-1), stored in source-provided order
    # (conventionally descending A >= B >= C). NULLs for absent entries.
    rot = info.rotational_constants_cm_inv or []
    if len(rot) >= 1:
        statmech["rotational_constant_a_cm1"] = rot[0]
    if len(rot) >= 2:
        statmech["rotational_constant_b_cm1"] = rot[1]
    if len(rot) >= 3:
        statmech["rotational_constant_c_cm1"] = rot[2]
    if conf is not None:
        if conf.is_linear is not None:
            statmech["is_linear"] = conf.is_linear
        if conf.rigid_rotor_kind:
            statmech["rigid_rotor_kind"] = conf.rigid_rotor_kind
        if conf.statmech_treatment:
            statmech["statmech_treatment"] = conf.statmech_treatment
    # Arkane statmech uses projected frequencies (external/torsional modes
    # removed from the harmonic list before partition functions).
    statmech["uses_projected_frequencies"] = True

    if inp.freq_scale_factor is not None:
        fsf: dict = {
            "level_of_theory": _lot_opt(inp),
            "scale_kind": "fundamental",
            "value": inp.freq_scale_factor,
        }
        # The scale factor is a property of the geometry/frequency LOT, so it is
        # attributed to that LOT's software (opt/freq software), derived from the
        # run rather than assumed to be Gaussian.
        opt_sw = _software_release(inp.opt_software)
        if opt_sw is not None:
            fsf["software"] = {"name": opt_sw["name"]}
        statmech["freq_scale_factor"] = fsf

    source_calcs: list[dict] = []
    if freq_key:
        source_calcs.append({"calculation_key": freq_key, "role": "freq"})
    if sp_key:
        source_calcs.append({"calculation_key": sp_key, "role": "sp"})
    if source_calcs:
        statmech["source_calculations"] = source_calcs

    # Torsions: one per output.py HinderedRotor, referencing the species's own
    # scan calculation (present only when a scanLog existed in Data/<x>.py).
    if conf and conf.hindered_rotors and scan_key:
        torsions = []
        for i, hr in enumerate(conf.hindered_rotors):
            torsions.append(
                {
                    "torsion_index": i + 1,
                    "symmetry_number": hr.symmetry_number,
                    "treatment_kind": hr.treatment,  # 'hindered_rotor'/'free_rotor'
                    "dimension": 1,
                    "source_scan_calculation_key": scan_key,
                }
            )
        statmech["torsions"] = torsions
    if statmech.get("statmech_treatment") in ROTOR_AWARE_TREATMENTS and not statmech.get("torsions"):
        del statmech["statmech_treatment"]

    # Nothing worth persisting beyond scientific_origin/projected-flag?
    meaningful = any(
        k in statmech
        for k in (
            "external_symmetry",
            "optical_isomers",
            "point_group",
            "rigid_rotor_kind",
            "rotational_constant_a_cm1",
            "source_calculations",
            "torsions",
        )
    )
    return statmech if meaningful else None


def _state_key(labels: list[str]) -> str:
    return "st_" + "_".join(sorted(labels))


def _multiset_key(labels: list[str]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(Counter(labels).items()))


def build_network_pdep_request(
    run_dir: Path,
    *,
    include_artifacts: bool = False,
    transport_declaration: Mapping[str, TransportDeclaration] | None = None,
    energy_transfer_declaration: EnergyTransferDeclaration | None = None,
    data_root: Path | None = None,
):
    """Build a validated ``NetworkPDepUploadRequest`` from an Arkane run dir.

    :param run_dir: The ``Final_MRCI_PDep`` directory (contains ``input.py``,
        ``output.py``, ``supporting_information.csv``, and ``Data/``).
    :param include_artifacts: When True, attach ESS log files (sp.out /
        freq.out) as base64 artifacts on each calculation. Off by default so
        large files (e.g. the 3 MB hindered-rotor ``scan.out``) are not read.
    :param transport_declaration: Origin of each species' collision parameters; see
        :func:`build_network_pdep_payload`.
    :param energy_transfer_declaration: Origin of the energy-transfer model; see
        :func:`build_network_pdep_payload`.
    :param data_root: Directory searched for ``Log()`` files and data files not found under ``<run_dir>/Data``.
    :returns: A ``NetworkPDepUploadRequest`` (schema-validated).
    """
    request_dict, gap = build_network_pdep_payload(
        run_dir,
        include_artifacts=include_artifacts,
        transport_declaration=transport_declaration,
        energy_transfer_declaration=energy_transfer_declaration,
        data_root=data_root,
    )
    # Imported lazily so the parser modules stay importable without the app.
    from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest

    try:
        return NetworkPDepUploadRequest.model_validate(request_dict)
    except ValueError as exc:
        # Fail loud when the network is invalid *because* declared species were
        # dropped (e.g. unresolved ``.yml`` statmech files): name them instead
        # of surfacing the cryptic downstream "species never referenced" error.
        dropped = [f"{label} ({reason})" for label, reason in gap.species_skipped]
        if dropped:
            raise ValueError(
                "Network cannot be built: "
                f"{len(dropped)} declared species were dropped and truncated "
                f"the network -> {dropped}. Resolve or remove them (and any "
                "channels/reactions that reference them). "
                f"Underlying validation error: {exc}"
            ) from exc
        raise


def network_species(inp) -> set[str]:
    """Labels the network names: its isomers, reactant channels, reactions and bath gas."""
    names = set(inp.isomers) | set(inp.bath_gas)
    for channel in inp.reactant_channels:
        names.update(channel)
    for reaction in inp.reactions:
        names.update(reaction.reactants)
        names.update(reaction.products)
    return names


def build_network_pdep_payload(
    run_dir: Path,
    *,
    include_artifacts: bool = False,
    network_only: bool = False,
    transport_declaration: Mapping[str, TransportDeclaration] | None = None,
    energy_transfer_declaration: EnergyTransferDeclaration | None = None,
    data_root: Path | None = None,
) -> tuple[dict, GapReport]:
    """Build the request as a plain dict plus a :class:`GapReport`.

    ``data_root`` is a directory searched for ``Log()`` files and data files not found under
    ``<run_dir>/Data``; it never replaces one that is. It must be a directory.

    With ``network_only``, a species ``input.py`` declares but the network does not name
    (:func:`network_species`) is skipped and listed in ``GapReport.species_skipped``; the request
    refuses a species nothing references.

    ``transport_declaration`` (from :func:`load_transport_declaration`) states the origin of each species'
    collision parameters. A species with parameters in the input and no declaration gets no transport block and
    is listed in ``GapReport.transport_undeclared``; a declared label the input does not define raises
    ``ValueError``.

    ``energy_transfer_declaration`` (from :func:`load_energy_transfer_declaration`) states the origin of the
    network-wide energy-transfer model. Without one the entry states no origin and carries the fixed note; a
    declaration for a run with no energyTransferModel raises ``ValueError``.

    Split out from :func:`build_network_pdep_request` so callers (the CLI and
    tests) can inspect coverage without importing the app / validating.
    """
    if data_root is not None and not Path(data_root).is_dir():
        raise ValueError(f"data root {data_root} is not a directory")
    run = _load_run(run_dir, data_root)
    inp = run.inp
    gap = GapReport(data_files_from_data_root=list(run.data_root_files), followups=list(run.data_root_refused))
    declarations = dict(transport_declaration or {})
    unknown = sorted(set(declarations) - set(inp.species))
    if unknown:
        raise ValueError(
            f"transport declaration names {unknown}, which the Arkane input does not define "
            f"(species in the input: {sorted(inp.species)})"
        )

    if energy_transfer_declaration is not None and not inp.energy_transfer:
        raise ValueError(
            f"an {ENERGY_TRANSFER_KEY} declaration was given but the Arkane input states no energyTransferModel"
        )

    # Per-calc software is derived from the run's declared level(s) of theory,
    # not hardcoded: opt/freq/scan run at the geometry/frequency LOT's software,
    # the single point at the energy LOT's software. For a bare single-LOT run
    # both are the same declared program.
    opt_software = _software_release(inp.opt_software)
    energy_software = _software_release(inp.energy_software)

    # ------------------------------------------------------------------
    # Species (reactive: full evidence; bath gas: identity-only)
    # ------------------------------------------------------------------
    species_payloads: list[dict] = []
    # Track the sp/freq calc keys per species for solve source_calculations.
    species_sp_key: dict[str, str] = {}
    species_freq_key: dict[str, str] = {}

    referenced = network_species(inp)
    for label, sp in inp.species.items():
        if network_only and label not in referenced:
            gap.species_skipped.append(
                (label, "not part of the network: no isomer, reactant channel, reaction or bath gas names it")
            )
            continue
        if not sp.reactive:
            # Bath gas: identity only, referenced by solve.bath_gas.
            if sp.smiles is None:
                gap.species_skipped.append((label, "no SMILES for bath gas"))
                continue
            bath_dict: dict = {
                "key": label,
                "species_entry": {
                    "smiles": sp.smiles,
                    "charge": 0,
                    "multiplicity": sp.spin_multiplicity or 1,
                },
                "label": label,
            }
            bath_transport = _transport_block(sp.collision_model, declarations.get(label), gap, label)
            if bath_transport is not None:
                bath_dict["transport"] = bath_transport
            species_payloads.append(bath_dict)
            gap.species_built.append(label)
            continue

        info = run.csv.get(label)
        data = run.data_files.get(label)
        conf = run.conformers.get(label)
        if info is None or info.xyz_text is None:
            if sp.data_file and sp.data_file.endswith(".yml"):
                # Recognised but not parsed: name it loudly so the truncated
                # network is diagnosable rather than surfacing as a confusing
                # downstream orphan-species schema error.
                reason = (
                    f"YAML statmech data-file {sp.data_file!r} not parsed "
                    "(.yml statmech unsupported); species dropped"
                )
            else:
                reason = "no CSV geometry/scalars"
            gap.species_skipped.append((label, reason))
            continue

        if (
            atom_count_of_xyz(info.xyz_text) == 1
            and info.electronic_energy_j_mol is None
        ):
            # An atom has no optimisation, and without an energy there is no
            # single point to send: fabricating an opt would be dishonest.
            gap.species_skipped.append(
                (
                    label,
                    "one-atom species with no single-point energy: "
                    "no honest primary calculation",
                )
            )
            continue

        mult = _spin_multiplicity(label, data, conf, gap)
        geom_key = f"{label}_geom"
        opt_key = f"{label}_opt"

        opt_calc: dict = {
            "key": opt_key,
            "type": "opt",
            "software_release": opt_software,
            "level_of_theory": _lot_opt(inp),
            "opt_converged": True,
        }
        conformer = {
            "key": f"{label}_conf",
            "geometry": {"key": geom_key, "xyz_text": info.xyz_text},
            "calculation": opt_calc,
        }
        if conf is not None:
            conformer["label"] = conf.label

        calculations: list[dict] = []

        # Freq calc (skip for monoatomic species with no vibrations).
        if info.frequencies_cm_inv:
            zpe_ha = None
            if info.e0_zpe_j_mol is not None and info.electronic_energy_j_mol is not None:
                zpe_ha = j_mol_to_hartree(
                    info.e0_zpe_j_mol - info.electronic_energy_j_mol
                )
            freq_key = f"{label}_freq"
            species_freq_key[label] = freq_key
            freq_calc: dict = {
                "key": freq_key,
                "type": "freq",
                "geometry_key": geom_key,
                "software_release": opt_software,
                "level_of_theory": _lot_opt(inp),
                "freq_n_imag": info.n_imag,
                "freq_frequencies_cm1": info.frequencies_cm_inv,
            }
            if zpe_ha is not None:
                freq_calc["freq_zpe_hartree"] = zpe_ha
            if include_artifacts and data and data.frequencies_log:
                art = _artifact(resolve_log_path(data.frequencies_log, run.run_dir, data_root=run.data_root))
                if art:
                    freq_calc["artifacts"] = [art]
            calculations.append(freq_calc)

        # SP calc (MRCI+Davidson electronic energy).
        if info.electronic_energy_j_mol is not None:
            sp_key = f"{label}_sp"
            species_sp_key[label] = sp_key
            sp_calc: dict = {
                "key": sp_key,
                "type": "sp",
                "geometry_key": geom_key,
                "software_release": energy_software,
                "level_of_theory": _lot_energy(inp),
                "sp_electronic_energy_hartree": j_mol_to_hartree(
                    info.electronic_energy_j_mol
                ),
            }
            # An atom's data file may give its energy as a number; its only job is the single point that
            # the geometry entry names.
            energy_log = data.energy_log if data else None
            if data and energy_log is None and atom_count_of_xyz(info.xyz_text) == 1:
                energy_log = data.geometry_log
            if include_artifacts and energy_log:
                art = _artifact(resolve_log_path(energy_log, run.run_dir, data_root=run.data_root))
                if art:
                    sp_calc["artifacts"] = [art]
            if atom_count_of_xyz(info.xyz_text) == 1:
                # An atom has no geometry to optimise; Arkane ran a single
                # point on it. That single point is its honest conformer
                # primary: send it once, as the primary, and fabricate
                # no optimisation. (An atom with no energy is skipped above.)
                # The primary needs no geometry_key: the conformer's own
                # geometry is the atom.
                sp_calc.pop("geometry_key")
                conformer["calculation"] = sp_calc
            else:
                calculations.append(sp_calc)

        # Hindered-rotor scan calc (N2H4 only, from Data rotors + output.py).
        scan_key: str | None = None
        if data and data.scan_logs:
            scan_key = f"{label}_scan"
            scan_calc: dict = {
                "key": scan_key,
                "type": "scan",
                "geometry_key": geom_key,
                "software_release": opt_software,
                "level_of_theory": _lot_opt(inp),
            }
            if include_artifacts:
                art = _artifact(resolve_log_path(data.scan_logs[0], run.run_dir, data_root=run.data_root))
                if art:
                    scan_calc["artifacts"] = [art]
            calculations.append(scan_calc)

        # Statmech interpretation (`NetworkSpeciesIn.statmech`).
        statmech = _build_statmech(
            inp,
            info,
            conf,
            scan_key,
            freq_key=species_freq_key.get(label),
            sp_key=species_sp_key.get(label),
        )
        if statmech is not None and statmech.get("torsions"):
            gap.torsions_emitted.append(label)
        if conf and conf.statmech_treatment in ROTOR_AWARE_TREATMENTS and not (statmech or {}).get("torsions"):
            gap.treatment_unstated.append(label)

        species_dict: dict = {
            "key": label,
            "species_entry": {
                "smiles": sp.smiles,
                "charge": 0,
                "multiplicity": mult,
            },
            "label": label,
            "conformers": [conformer],
            "calculations": calculations,
        }
        if statmech is not None:
            species_dict["statmech"] = statmech
            gap.species_with_statmech.append(label)
        transport = _transport_block(sp.collision_model, declarations.get(label), gap, label)
        if transport is not None:
            species_dict["transport"] = transport
        species_payloads.append(species_dict)
        gap.species_built.append(label)

    for label in sorted(set(declarations) - set(gap.transport_declared)):
        gap.followups.append(
            f"transport declaration for {label} gave no transport block "
            "(no sigma and epsilon in its collisionModel, not converted, or species not built)"
        )

    built_species = {p["key"] for p in species_payloads}

    # ------------------------------------------------------------------
    # Micro reactions (all 6 elementary steps; TS5/TS6 are stubs)
    # ------------------------------------------------------------------
    micro_reactions: list[dict] = []
    rxn_key_by_index: dict[int, str] = {}
    for i, rxn in enumerate(inp.reactions):
        if not (set(rxn.reactants) <= built_species and set(rxn.products) <= built_species):
            continue
        key = f"rxn{i + 1}"
        rxn_key_by_index[i] = key
        micro_reactions.append(
            {
                "key": key,
                "reactants": [{"species_key": s} for s in rxn.reactants],
                "products": [{"species_key": s} for s in rxn.products],
                "label": rxn.label or None,
            }
        )
    gap.micro_reactions = len(micro_reactions)

    # ------------------------------------------------------------------
    # Transition states (TS1-TS4 full ab-initio; TS5/TS6 -> no TS row)
    # ------------------------------------------------------------------
    transition_states: list[dict] = []
    # TS electronic energies (hartree) and their SP calc keys, needed to build
    # per-path solve barriers on the same energy zero as the state energies.
    ts_sp_hartree: dict[str, float] = {}
    ts_sp_key_by_ts: dict[str, str] = {}
    for i, rxn in enumerate(inp.reactions):
        if i not in rxn_key_by_index:
            continue
        ts_label = rxn.transition_state
        if not ts_label:
            continue
        ts_meta = inp.transition_states.get(ts_label)
        if not (rxn.has_ab_initio_ts and ts_meta and ts_meta.data_file):
            if ts_label:
                gap.ts_stub_no_geometry.append(ts_label)
            continue
        info = run.csv.get(ts_label)
        data = run.data_files.get(ts_label)
        if info is None or info.xyz_text is None:
            gap.ts_stub_no_geometry.append(ts_label)
            continue

        mult = _spin_multiplicity(ts_label, data, run.conformers.get(ts_label), gap)
        geom_key = f"{ts_label}_geom"
        primary = {
            "key": f"{ts_label}_opt",
            "type": "opt",
            "software_release": opt_software,
            "level_of_theory": _lot_opt(inp),
            "opt_converged": True,
        }
        ts_calcs: list[dict] = []
        # Freq (imaginary mode expected).
        imag = next((f for f in info.frequencies_cm_inv if f < 0), None)
        zpe_ha = None
        if info.e0_zpe_j_mol is not None and info.electronic_energy_j_mol is not None:
            zpe_ha = j_mol_to_hartree(
                info.e0_zpe_j_mol - info.electronic_energy_j_mol
            )
        ts_freq_key = f"{ts_label}_freq"
        freq_calc = {
            "key": ts_freq_key,
            "type": "freq",
            "geometry_key": geom_key,
            "software_release": opt_software,
            "level_of_theory": _lot_opt(inp),
            "freq_n_imag": info.n_imag,
            "freq_frequencies_cm1": info.frequencies_cm_inv,
        }
        if imag is not None:
            freq_calc["freq_imag_freq_cm1"] = imag
        if zpe_ha is not None:
            freq_calc["freq_zpe_hartree"] = zpe_ha
        if include_artifacts and data and data.frequencies_log:
            art = _artifact(resolve_log_path(data.frequencies_log, run.run_dir, data_root=run.data_root))
            if art:
                freq_calc["artifacts"] = [art]
        ts_calcs.append(freq_calc)
        # SP (barrier energy).
        ts_sp_key = f"{ts_label}_sp"
        if info.electronic_energy_j_mol is not None:
            sp_calc = {
                "key": ts_sp_key,
                "type": "sp",
                "geometry_key": geom_key,
                "software_release": energy_software,
                "level_of_theory": _lot_energy(inp),
                "sp_electronic_energy_hartree": j_mol_to_hartree(
                    info.electronic_energy_j_mol
                ),
            }
            if include_artifacts and data and data.energy_log:
                art = _artifact(resolve_log_path(data.energy_log, run.run_dir, data_root=run.data_root))
                if art:
                    sp_calc["artifacts"] = [art]
            ts_calcs.append(sp_calc)
        # IRC logs staged beside the TS's own: stored as irc calculations at the level the log states, with no
        # geometry link and no verdict. A log that does not state its level is left out and named.
        if include_artifacts and data and data.frequencies_log:
            others = [
                other.frequencies_log
                for label, other in run.data_files.items()
                if label != ts_label and label in inp.transition_states and other.frequencies_log
            ]
            irc_logs, not_looked = find_irc_logs(
                data.frequencies_log, run.run_dir, other_frequency_logs=others, data_root=run.data_root
            )
            if not_looked:
                gap.followups.append(f"{ts_label}: IRC logs not looked for; {not_looked}")
            irc_keys: set[str] = set()
            for log in irc_logs:
                level, reason = read_irc_log_level(log.read_text(errors="replace"))
                if level is None:
                    gap.followups.append(f"{ts_label}/{log.name}: IRC log not attached; {reason}")
                    continue
                irc_key = f"{ts_label}_{log.stem.lower()}"
                while irc_key in irc_keys:
                    irc_key += "_"
                irc_keys.add(irc_key)
                art = _artifact(log)
                if art:
                    ts_calcs.append(
                        {
                            "key": irc_key,
                            "type": "irc",
                            "software_release": {"name": level.software, "version": level.software_version},
                            "level_of_theory": {
                                "method": level.method,
                                "basis": level.basis,
                                **({"spin_treatment": level.spin_treatment} if level.spin_treatment else {}),
                            },
                            "artifacts": [art],
                        }
                    )
                    gap.ts_irc_logs.append(f"{ts_label}/{log.name}")

        transition_states.append(
            {
                "key": ts_label.lower(),
                "micro_reaction_key": rxn_key_by_index[i],
                "charge": 0,
                "multiplicity": mult,
                "geometry": {"key": geom_key, "xyz_text": info.xyz_text},
                "calculation": primary,
                "calculations": ts_calcs,
                "label": ts_label,
            }
        )
        if info.electronic_energy_j_mol is not None:
            ts_sp_hartree[ts_label.lower()] = j_mol_to_hartree(
                info.electronic_energy_j_mol
            )
            ts_sp_key_by_ts[ts_label.lower()] = ts_sp_key
        gap.ts_built.append(ts_label)

    # ------------------------------------------------------------------
    # States (wells + bimolecular reactant channels)
    # ------------------------------------------------------------------
    states: list[dict] = []
    state_key_by_multiset: dict[tuple, str] = {}
    state_kind: dict[str, str] = {}

    def _add_state(labels: list[str], kind: str) -> str | None:
        if not all(s in built_species for s in labels):
            return None
        key = _state_key(labels)
        ms = _multiset_key(labels)
        if ms in state_key_by_multiset:
            return state_key_by_multiset[ms]
        counts = Counter(labels)
        participants = [
            {"species_key": s, "stoichiometry": c} for s, c in sorted(counts.items())
        ]
        states.append({"key": key, "kind": kind, "participants": participants})
        state_key_by_multiset[ms] = key
        state_kind[key] = kind
        return key

    for iso in inp.isomers:
        _add_state([iso], "well")
    for channel in inp.reactant_channels:
        _add_state(list(channel), "bimolecular")

    def _lookup_state(labels: list[str]) -> str | None:
        return state_key_by_multiset.get(_multiset_key(labels))

    # ------------------------------------------------------------------
    # Solve state energies (computed here because the channel barriers below
    # must be expressed on the SAME declared zero)
    # ------------------------------------------------------------------
    sp_energy_hartree: dict[str, float] = {}
    for species in species_payloads:
        # A single atom's sp is its conformer primary, not a species calculation.
        owned = [
            *(c["calculation"] for c in species.get("conformers", [])),
            *species.get("calculations", []),
        ]
        for calculation in owned:
            value = calculation.get("sp_electronic_energy_hartree")
            if value is not None:
                sp_energy_hartree[species["key"]] = float(value)
                break
    # (state, hartree, [(species_key, single-point key), ...]) -- one source per participant:
    # a state with several species is a sum, and its energy names every term's calculation.
    raw_state_energies: list[tuple[dict, float, list[tuple[str, str]]]] = []
    for state in states:
        hartree = 0.0
        sources: list[tuple[str, str]] = []
        for participant in state["participants"]:
            label = participant["species_key"]
            if label not in sp_energy_hartree or label not in species_sp_key:
                raise ValueError(
                    f"Cannot construct solve state energy for {state['key']!r}: "
                    f"missing SP energy for species {label!r}."
                )
            hartree += participant.get("stoichiometry", 1) * sp_energy_hartree[label]
            sources.append((label, species_sp_key[label]))
        assert sources  # states require at least one participant
        raw_state_energies.append((state, hartree, sources))

    # Arkane's parsed payload gives electronic SP energies. Declare the lowest
    # state as the zero and record that these are NOT silently promoted to
    # ZPE/thermal values.
    zero_hartree = (
        min(value for _state, value, _sources in raw_state_energies)
        if raw_state_energies
        else 0.0
    )
    _CONVENTIONS = {
        "energy_zero_convention": "lowest_state",
        "correction_convention": "electronic_only",
    }
    state_energies = []
    for state, value, sources in raw_state_energies:
        entry = {
            "state_key": state["key"],
            "energy_kj_mol": (value - zero_hartree) * HARTREE_TO_KJ_MOL,
            **_CONVENTIONS,
        }
        if len(sources) == 1:
            # One participant (a well, or 2 A): the single slot covers the whole sum.
            entry["source_calculation_key"] = sources[0][1]
        else:
            entry["source_calculation_keys"] = [
                {"species_key": species, "calculation_key": calculation}
                for species, calculation in sources
            ]
        state_energies.append(entry)
    state_energy_kj_mol = {
        entry["state_key"]: entry["energy_kj_mol"] for entry in state_energies
    }

    # ------------------------------------------------------------------
    # Micro-reaction → state-pair index, used to attribute each macroscopic
    # channel to the elementary step(s) and saddle point(s) that support it.
    # ------------------------------------------------------------------
    rxn_endpoints: dict[str, tuple[str | None, str | None]] = {}
    for rxn_payload in micro_reactions:
        reactant_labels = [p["species_key"] for p in rxn_payload["reactants"]]
        product_labels = [p["species_key"] for p in rxn_payload["products"]]
        rxn_endpoints[rxn_payload["key"]] = (
            _lookup_state(reactant_labels),
            _lookup_state(product_labels),
        )
    ts_keys_by_rxn: dict[str, list[str]] = {}
    for ts_payload in transition_states:
        ts_keys_by_rxn.setdefault(ts_payload["micro_reaction_key"], []).append(
            ts_payload["key"]
        )

    def _paths_for_channel(src: str, snk: str) -> list[dict]:
        """Every elementary step connecting these two states, with its TS.

        A reversible elementary step supports the channel in either
        orientation, so both are matched. A step with no ab-initio saddle
        point yields a barrierless path rather than being dropped: the
        pathway is real even when the geometry is not in this run.
        """
        paths: list[dict] = []
        for rxn_key, (reactant_state, product_state) in rxn_endpoints.items():
            if {reactant_state, product_state} != {src, snk}:
                continue
            ts_keys = ts_keys_by_rxn.get(rxn_key, [])
            if not ts_keys:
                paths.append(
                    {"micro_reaction_key": rxn_key, "transition_state_key": None}
                )
                continue
            for ts_key in ts_keys:
                paths.append(
                    {"micro_reaction_key": rxn_key, "transition_state_key": ts_key}
                )
        return paths

    # Undirected adjacency over the elementary steps that were actually parsed.
    elementary_neighbours: dict[str, set[str]] = {}
    for _rxn_key, (reactant_state, product_state) in rxn_endpoints.items():
        if reactant_state is None or product_state is None:
            continue
        if reactant_state == product_state:
            continue
        elementary_neighbours.setdefault(reactant_state, set()).add(product_state)
        elementary_neighbours.setdefault(product_state, set()).add(reactant_state)

    def _well_skipping_supported(src: str, snk: str) -> bool:
        """Is there a multi-step route from src to snk through energized wells?

        Mirrors ``NetworkPDepUploadRequest.validate_well_skipping_channels``. A
        bimolecular configuration is a reservoir in the master equation — flux
        that reaches one has separated — so only wells may sit *between* the
        endpoints. Without such a route the fit has no topological backing in
        this run and stays unmapped rather than being asserted.
        """
        seen = {src}
        frontier = [src]
        while frontier:
            nxt: list[str] = []
            for node in frontier:
                for neighbour in elementary_neighbours.get(node, ()):
                    if neighbour == snk:
                        return True
                    if neighbour in seen or state_kind.get(neighbour) != "well":
                        continue
                    seen.add(neighbour)
                    nxt.append(neighbour)
            frontier = nxt
        return False

    # ------------------------------------------------------------------
    # Channels + channel_kinetics (one per fitted pdepreaction)
    # ------------------------------------------------------------------
    channels: list[dict] = []
    channel_kinetics: list[dict] = []
    channel_barriers: list[dict] = []
    seen_channel_pairs: set[tuple[str, str]] = set()

    for fit in run.fits:
        src = _lookup_state(fit.reactants)
        snk = _lookup_state(fit.products)
        if src is None or snk is None or src == snk:
            gap.channels_unmapped.append(
                ("+".join(fit.reactants), "+".join(fit.products))
            )
            continue
        pair = (src, snk)
        if pair in seen_channel_pairs:
            gap.channels_duplicate.append(pair)
            continue
        paths = _paths_for_channel(src, snk)
        if not paths:
            # No single elementary step joins these two configurations, yet the
            # master equation produced a phenomenological k(T,P) for them. That
            # is the definition of a chemically-activated / well-skipping
            # channel: the flux runs through one or more energized wells before
            # the products separate. Emit it as such rather than dropping it —
            # dropping it discards exactly the rates that distinguish a PDep
            # treatment from the high-pressure limit. The upload schema
            # re-derives and checks the traversal, so this is a declaration the
            # backend verifies, not one it takes on trust.
            if not _well_skipping_supported(src, snk):
                gap.channels_unmapped.append(
                    ("+".join(fit.reactants), "+".join(fit.products))
                )
                continue
            gap.channels_well_skipping.append(
                ("+".join(fit.reactants), "+".join(fit.products))
            )
        seen_channel_pairs.add(pair)
        pmin_bar, pmax_bar = _fit_bounds_bar_kelvin(fit)  # honours atm/bar; K
        try:
            kind = derive_channel_kind(state_kind[src], state_kind[snk]).value
        except ValueError as exc:
            # Unreachable for the state kinds this script writes; kept so an unmappable pair can never be
            # silently labelled as something else.
            raise ValueError(f"cannot derive a channel kind for {src!r} -> {snk!r}: {exc}") from exc
        channel_key = f"channel_{len(channels) + 1}"
        channels.append(
            {
                "key": channel_key,
                "source_state_key": src,
                "sink_state_key": snk,
                "kind": kind,
                "mechanism": "elementary" if paths else "well_skipping",
                "microreaction_paths": paths,
            }
        )
        # Barriers are oriented by the channel (source → sink) and measured
        # from the same declared zero as the state energies. A barrierless
        # path has no saddle point and therefore carries no barrier row.
        for path in paths:
            ts_key = path["transition_state_key"]
            if ts_key is None:
                continue
            if ts_key not in ts_sp_hartree:
                raise ValueError(
                    f"Cannot construct a channel barrier for TS {ts_key!r}: no "
                    "single-point electronic energy was parsed for it."
                )
            ts_kj_mol = (ts_sp_hartree[ts_key] - zero_hartree) * HARTREE_TO_KJ_MOL
            channel_barriers.append(
                {
                    "channel_key": channel_key,
                    "micro_reaction_key": path["micro_reaction_key"],
                    "transition_state_key": ts_key,
                    "forward_barrier_kj_mol": ts_kj_mol - state_energy_kj_mol[src],
                    "reverse_barrier_kj_mol": ts_kj_mol - state_energy_kj_mol[snk],
                    **_CONVENTIONS,
                    "source_calculation_key": ts_sp_key_by_ts[ts_key],
                }
            )
        channel_kinetics.append(
            {
                "channel_key": channel_key,
                "source_state_key": src,
                "sink_state_key": snk,
                "model_kind": "chebyshev",
                "chebyshev": {
                    "n_temperature": fit.n_temperature,
                    "n_pressure": fit.n_pressure,
                    "coefficients": fit.coefficients,
                },
                "tmin_k": fit.tmin_value,
                "tmax_k": fit.tmax_value,
                "pmin_bar": pmin_bar,
                "pmax_bar": pmax_bar,
                "rate_units": map_a_units(fit.kunits),
                "pressure_units": "bar",  # normalised to bar above
                "temperature_units": "kelvin",
                "stores_log10_k": True,
            }
        )
    gap.channels_built = len(channels)
    for sk in run.pdep_skips:
        gap.pdep_non_chebyshev.append(
            ("+".join(sk.reactants), "+".join(sk.products), sk.reason)
        )

    # ------------------------------------------------------------------
    # Solve
    # ------------------------------------------------------------------
    pd = inp.pressure_dependence
    solve: dict = {
        "tmin_k": pd.tmin_k if pd else 300.0,
        "tmax_k": pd.tmax_k if pd else 2000.0,
        "pmin_bar": pd.pmin_bar if pd else 0.01,
        "pmax_bar": pd.pmax_bar if pd else 100.0,
        "interpolation_model": (pd.interpolation_model if pd else None),
        "channel_kinetics": channel_kinetics,
    }
    # The program that solved the master equation is Arkane; its version is whatever its log states.
    arkane_release = _arkane_release(run.arkane)
    if arkane_release is not None:
        solve["software_release"] = arkane_release
    else:
        gap.followups.append(
            "no Arkane version found (arkane.log missing or without a version banner); "
            "solve.software_release omitted and the upload will refuse the solve"
        )
    if pd and pd.method:
        token = _ARKANE_METHODS.get(pd.method.strip().lower())
        if token is not None:
            solve["me_method"] = token
        else:
            solve["me_method"] = "other"
            solve["note"] = f"Arkane pressureDependence method as written in the input: {pd.method.strip()!r}."
    # With the J rotor active the density of states is a function of E alone; adiabatic, the master equation is
    # resolved in E and J. An input that does not set the keyword states neither.
    if pd and pd.active_j_rotor is not None:
        solve["protocol"] = {
            "version": 1,
            "resolution": "energy" if pd.active_j_rotor else "energy_angular_momentum",
        }
    if pd and pd.grain_size_units == "kcal/mol":
        solve["grain_size_cm_inv"] = kcal_mol_to_cm_inv(pd.grain_size_value)
    elif pd and pd.grain_size_units:
        # Fail-loud: only kcal/mol is convertible here.
        gap.followups.append(
            f"grain size units {pd.grain_size_units!r} not converted "
            f"(only kcal/mol supported); grain_size_cm_inv omitted"
        )
    if pd and pd.grain_count:
        solve["grain_count"] = pd.grain_count

    # Bath gas (only components that were built as species).
    bath = [
        {"species_key": label, "mole_fraction": frac}
        for label, frac in inp.bath_gas.items()
        if label in built_species
    ]
    if bath:
        solve["bath_gas"] = bath

    # Lennard-Jones sources: each species of the solve (a state participant or a bath gas) whose collisionModel
    # became a transport block above (so carries a declared origin). A species without one is left out and the
    # upload warns about it.
    with_transport = {p["key"] for p in species_payloads if "transport" in p}
    in_solve = {part["species_key"] for st in states for part in st["participants"]} | {b["species_key"] for b in bath}
    transport_sources = [{"species_key": key} for key in sorted(with_transport & in_solve)]
    if transport_sources:
        solve["transport_sources"] = transport_sources

    # Arkane declares one energy-transfer model for the network and the master
    # equation applies it to every collisionally-stabilised well. Deposit it as
    # exactly that: one ``network_wide`` entry, not the
    # (well x bath component) cross product, which would copy a single number N
    # times and make the record look as though N values had been determined.
    # The scope token says what the run actually specified, and the upload
    # warns about the limitation instead of the payload fabricating specificity.
    if inp.energy_transfer:
        et = inp.energy_transfer
        entry = {
            "scope": "network_wide",
            "model": et.model,
            "alpha0_cm_inv": et.alpha0_cm_inv,
            "t_exponent": et.t_exponent,
            "t_ref_k": et.t_ref_k,
        }
        if energy_transfer_declaration is None:
            entry["note"] = (
                "The run declared a single energyTransferModel for the "
                "whole network; no per-well value was determined."
            )
        else:
            entry["scientific_origin"] = energy_transfer_declaration.scientific_origin.value
            if energy_transfer_declaration.literature is not None:
                entry["literature"] = dict(energy_transfer_declaration.literature)
            if energy_transfer_declaration.note:
                entry["note"] = energy_transfer_declaration.note
        solve["energy_transfer"] = [entry]
        gap.energy_transfer_origin_declared = energy_transfer_declaration is not None

    # Source calculations: species sp -> well_energy, freq -> well_freq;
    # TS sp -> barrier_energy, freq -> barrier_freq.
    source_calcs: list[dict] = []
    for key in species_sp_key.values():
        source_calcs.append({"calculation_key": key, "role": "well_energy"})
    for key in species_freq_key.values():
        source_calcs.append({"calculation_key": key, "role": "well_freq"})
    for ts in transition_states:
        for calc in ts["calculations"]:
            if calc["type"] == "sp":
                source_calcs.append(
                    {"calculation_key": calc["key"], "role": "barrier_energy"}
                )
            elif calc["type"] == "freq":
                source_calcs.append(
                    {"calculation_key": calc["key"], "role": "barrier_freq"}
                )
    if source_calcs:
        solve["source_calculations"] = source_calcs

    if state_energies:
        solve["state_energies"] = state_energies
    if channel_barriers:
        solve["channel_barriers"] = channel_barriers

    network_name = inp.network_label or "pdep_network"
    request_dict = {
        "name": network_name,
        "description": (
            f"Pressure-dependent network '{network_name}' "
            f"({inp.energy_method or 'ab-initio'}//{inp.opt_method or 'DFT'}), "
            "parsed from an Arkane run by scripts/pdep_ingestion."
        ),
        "workflow_tool_release": _arkane_workflow_tool(run.arkane),
        "species": species_payloads,
        "transition_states": transition_states,
        "micro_reactions": micro_reactions,
        "states": states,
        "channels": channels,
        "solve": solve,
    }
    return request_dict, gap


# ---------------------------------------------------------------------------
# Dual-form build: one network carrying BOTH Chebyshev and PLOG kinetics
# ---------------------------------------------------------------------------


def _plog_pressure_to_bar(value: float, units: str) -> float:
    """Convert a PLOG pressure to bar.

    Unlike Chebyshev, PLOG pressures are physical values (the fit's rate is
    evaluated at these pressures), so an atm label must be converted, not
    relabelled. This run labels them 'bar' -> pass-through.
    """
    if units == "bar":
        return value
    if units == "atm":
        return atm_to_bar(value)
    raise ValueError(f"Unexpected PLOG pressure units {units!r} (expected bar or atm).")


def _plog_channel_kinetics_entry(
    fit: PlogFit, src: str, snk: str, *, channel_key: str
) -> dict:
    """Build one ``model_kind=plog`` channel_kinetics dict from a parsed fit."""
    entries: list[dict] = []
    for e in fit.entries:
        entries.append(
            {
                "pressure_bar": _plog_pressure_to_bar(e.pressure_value, fit.pressure_units),
                "a": e.a_value,
                "a_units": map_a_units(e.a_units),
                "n": e.n,
                "ea_kj_mol": ea_to_kj_mol(e.ea_value, e.ea_units),
            }
        )
    pressures_bar = [en["pressure_bar"] for en in entries]
    # All terms of one PLOG fit share molecularity, hence one rate-unit token.
    # Assert that invariant rather than silently trusting the first entry: a
    # fit whose per-pressure A-units disagree is malformed and must fail loud.
    rate_unit_tokens = {map_a_units(e.a_units) for e in fit.entries}
    if len(rate_unit_tokens) != 1:
        raise ValueError(
            f"PLOG fit {src}->{snk} has inconsistent A-unit tokens across its "
            f"pressure entries: {sorted(rate_unit_tokens)}."
        )
    (rate_units,) = rate_unit_tokens
    entry: dict = {
        "channel_key": channel_key,
        "source_state_key": src,
        "sink_state_key": snk,
        "model_kind": "plog",
        "plog": {"entries": entries},
        "pmin_bar": min(pressures_bar),
        "pmax_bar": max(pressures_bar),
        "rate_units": rate_units,
        "pressure_units": "bar",
    }
    if fit.tmin_value is not None and fit.tmax_value is not None:
        if fit.temperature_units not in ("K", "kelvin", None):
            raise ValueError(
                f"PLOG temperature units must be K, got {fit.temperature_units!r}."
            )
        entry["tmin_k"] = fit.tmin_value
        entry["tmax_k"] = fit.tmax_value
        entry["temperature_units"] = "kelvin"
    return entry


def _validate_species_aliases(
    aliases: Mapping[str, str],
    *,
    cheb_labels: set[str],
    plog_labels: set[str],
) -> None:
    """Reject an alias map that cannot mean what the caller intended.

    An alias merges two species labels, so a wrong one silently attaches a PLOG
    fit to the wrong channel -- the exact failure the topology check exists to
    prevent. Each rule below turns a silent misattachment into an error naming
    the offending label:

    * a target absent from the Chebyshev run is a typo that would otherwise
      surface as a confusing topology mismatch;
    * a source absent from the PLOG run means the caller's assumption about
      that run is wrong (already renamed, or the wrong directory);
    * an identity alias is a no-op and signals confusion about direction;
    * two sources sharing one target would merge two distinct species into one
      state, which no relabelling can justify.
    """
    # Checked first: an identity alias is a caller mistake whatever else is
    # wrong with it, and "this is a no-op" diagnoses it better than the
    # unknown-target error it would otherwise trip on.
    identity = sorted(s for s, t in aliases.items() if s == t)
    if identity:
        raise ValueError(f"species_aliases maps these labels to themselves: {identity}.")
    bad_targets = sorted({t for t in aliases.values() if t not in cheb_labels})
    if bad_targets:
        raise ValueError(
            f"species_aliases targets absent from the Chebyshev run: {bad_targets}. "
            f"Known Chebyshev species labels: {sorted(cheb_labels)}."
        )
    unused = sorted({s for s in aliases if s not in plog_labels})
    if unused:
        raise ValueError(
            f"species_aliases sources absent from the PLOG run: {unused}. "
            f"Known PLOG species labels: {sorted(plog_labels)}."
        )
    collisions = sorted(
        t for t, n in Counter(aliases.values()).items() if n > 1
    )
    if collisions:
        raise ValueError(
            f"species_aliases maps several PLOG labels onto one Chebyshev label: "
            f"{collisions}. That would merge distinct species into one state."
        )


def build_dual_form_payload(
    cheb_run_dir: Path,
    plog_run_dir: Path,
    *,
    include_artifacts: bool = False,
    species_aliases: Mapping[str, str] | None = None,
    transport_declaration: Mapping[str, TransportDeclaration] | None = None,
    energy_transfer_declaration: EnergyTransferDeclaration | None = None,
) -> tuple[dict, GapReport]:
    """Build a dual-form request dict (Chebyshev + PLOG) from two Arkane runs.

    The Chebyshev run is the base: it defines topology (species, states,
    channels), the solve, and the 21 Chebyshev ``channel_kinetics`` entries
    exactly as :func:`build_network_pdep_payload`. The PLOG run is a SECOND
    Arkane fit of the SAME network (only ``interpolationModel`` differs); its
    ``pdepreaction`` / ``PDepArrhenius`` blocks are parsed into PLOG
    ``channel_kinetics`` entries attached to the same channels by
    ``(source_state_key, sink_state_key)``.

    A topology-match check enforces that the two runs are the same network:
    every PLOG fit must map (via the same multiset-of-species -> state-key
    mapping the Chebyshev build uses) to a channel that the Chebyshev build
    produced, and the two channel sets must be identical. Any mismatch raises
    ``ValueError`` rather than silently dropping or misaligning a channel.

    ``species_aliases`` reconciles the case where the two Arkane inputs name the
    same species differently -- the hydrazine network labels isodiazene ``H2NN``
    in its Chebyshev run and ``NH2N`` in its PLOG run while both point at the
    same ``Data/NH2N.py`` and SMILES ``[N-]=[NH2+]``, which leaves 6 of 21
    channels unmapped. Pass ``{"NH2N": "H2NN"}`` (PLOG label -> Chebyshev label)
    instead of hand-editing the run directory, so the build stays reproducible
    from the untouched sources.

    This is a *label* reconciliation only. It asserts that two names denote the
    same species; establishing that they do is the caller's responsibility, and
    :func:`_validate_species_aliases` rejects the maps that cannot be right.
    """
    request_dict, gap = build_network_pdep_payload(
        cheb_run_dir,
        include_artifacts=include_artifacts,
        transport_declaration=transport_declaration,
        energy_transfer_declaration=energy_transfer_declaration,
    )
    solve = request_dict.get("solve")
    if not solve or not solve.get("channel_kinetics"):
        raise ValueError(
            "Chebyshev run produced no solve/channel_kinetics; cannot attach PLOG."
        )
    cheb_kinetics: list[dict] = solve["channel_kinetics"]
    cheb_pairs = {
        (ck["source_state_key"], ck["sink_state_key"]) for ck in cheb_kinetics
    }

    # State lookup keyed by the multiset of participant species labels, rebuilt
    # from the Chebyshev payload's states so PLOG fits attach to the same keys.
    state_lookup: dict[tuple, str] = {}
    cheb_labels: set[str] = set()
    for st in request_dict["states"]:
        labels: list[str] = []
        for p in st["participants"]:
            labels.extend([p["species_key"]] * int(p.get("stoichiometry", 1)))
        cheb_labels.update(labels)
        state_lookup[_multiset_key(labels)] = st["key"]

    plog_fits = parse_pdep_arrhenius_reactions(
        (Path(plog_run_dir) / "output.py").read_text()
    )

    aliases = dict(species_aliases or {})
    if aliases:
        plog_labels = {s for fit in plog_fits for s in fit.reactants + fit.products}
        _validate_species_aliases(
            aliases, cheb_labels=cheb_labels, plog_labels=plog_labels
        )

    def _aliased(labels: list[str]) -> tuple[tuple[str, int], ...]:
        return _multiset_key([aliases.get(label, label) for label in labels])

    plog_kinetics: list[dict] = []
    plog_pairs: set[tuple[str, str]] = set()
    unmapped: list[tuple[str, str]] = []
    for fit in plog_fits:
        src = state_lookup.get(_aliased(fit.reactants))
        snk = state_lookup.get(_aliased(fit.products))
        if src is None or snk is None or src == snk:
            unmapped.append(("+".join(fit.reactants), "+".join(fit.products)))
            continue
        # Duplicate directed-pair guard (mirrors the Chebyshev channel build):
        # two PLOG fits collapsing onto the same (source, sink) would otherwise
        # emit two plog rows for one channel and slip past the set-based
        # topology check below.
        if (src, snk) in plog_pairs:
            gap.channels_duplicate.append((src, snk))
            continue
        plog_pairs.add((src, snk))
        channel_key = next(
            (
                channel["key"]
                for channel in request_dict["channels"]
                if channel["source_state_key"] == src and channel["sink_state_key"] == snk
            ),
            None,
        )
        if channel_key is None:
            continue
        plog_kinetics.append(
            _plog_channel_kinetics_entry(fit, src, snk, channel_key=channel_key)
        )

    # --- Topology-match check: same network or STOP ---
    if unmapped or plog_pairs != cheb_pairs:
        missing_in_plog = cheb_pairs - plog_pairs
        extra_in_plog = plog_pairs - cheb_pairs
        raise ValueError(
            "PLOG run topology does not match the Chebyshev run "
            f"(cheb channels={len(cheb_pairs)}, plog channels={len(plog_pairs)}). "
            f"PLOG fits that did not map to a Chebyshev channel: {unmapped}. "
            f"Chebyshev channels with no PLOG fit: {sorted(missing_in_plog)}. "
            f"PLOG channels absent from Chebyshev: {sorted(extra_in_plog)}. "
            "The two runs must be the same network (same set of "
            "(source, sink) channel pairs)."
        )

    solve["channel_kinetics"] = cheb_kinetics + plog_kinetics
    return request_dict, gap


def build_dual_form_request(
    cheb_run_dir: Path,
    plog_run_dir: Path,
    *,
    include_artifacts: bool = False,
    species_aliases: Mapping[str, str] | None = None,
    transport_declaration: Mapping[str, TransportDeclaration] | None = None,
    energy_transfer_declaration: EnergyTransferDeclaration | None = None,
):
    """Build a validated dual-form ``NetworkPDepUploadRequest`` from two runs.

    See :func:`build_dual_form_payload`, including the ``species_aliases``
    contract. The result carries both a Chebyshev and a PLOG
    ``channel_kinetics`` entry per channel (2N total for N channels) and
    validates against the relaxed
    ``(source_state_key, sink_state_key, model_kind)`` uniqueness rule.
    """
    request_dict, _ = build_dual_form_payload(
        cheb_run_dir,
        plog_run_dir,
        include_artifacts=include_artifacts,
        species_aliases=species_aliases,
        transport_declaration=transport_declaration,
        energy_transfer_declaration=energy_transfer_declaration,
    )
    from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest

    return NetworkPDepUploadRequest.model_validate(request_dict)

"""Species-owned statmech reproducibility, frozen as literals.

Why this file exists
--------------------
A statmech record belongs to a species entry or to a transition-state entry, never both. The
reproducibility rubric is scoped by owner: a TS-owned record is graded on its own evidence, and
species-owned records keep the grade, checks and stored snapshot recorded below, so their stored
assessments keep reading ``current``.

What is frozen
--------------
For each species-owned shape below, ``FROZEN`` holds, as literals captured from the species rubric:

- the grade;
- ``context_json["rubric"]``;
- the ordered ``(name, level, outcome)`` of every check;
- a SHA-256 over the whole stored snapshot, after ids, refs, hashes and timestamps are replaced by ordinals
  (first appearance) so that two runs on two databases give the same digest. Anything else in the snapshot
  (a key added or removed, a value changed, a check's evidence edited) moves the digest.

A change to the snapshot's shape moves the digests: the rubric block and reason tokens (name
plus integer version), the evidence keys of ``upstream_dependency_snapshot``, the convention a
member's relative energy carries (a member with no energy keeps its digest, see
``snapshot_defaults``), and the mapped columns of a level of theory (removing a column removes
its key from every digest; a *removed* column cannot be listed in ``snapshot_defaults``, which
covers added ones), and the mapped columns of a calculation in the same way. Grades and checks do
not change with these. Otherwise these literals are
expected to stay byte-identical when the owner-scoped rubric changes. If one of them changes,
species grading changed: that is the failure this file exists to catch, not a literal to refresh.
"""

from __future__ import annotations

import hashlib
import json
import re

import pytest

from app.db.models.calculation import (
    CalculationArtifact,
    CalculationCompositeResult,
    CalculationCompositeTerm,
    CalculationDependency,
    CalculationFreqMode,
    CalculationFreqResult,
    CalculationInputGeometry,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationParameter,
    CalculationScanCoordinate,
    CalculationScanPoint,
    CalculationScanResult,
    CalculationSPResult,
)
from app.db.models.common import (
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    CalculationDependencyRole,
    CalculationType,
    CompositeAssembly,
    CoordinateUnit,
    ParameterSource,
    ReproducibilityGrade,
    ScanCoordinateKind,
    ScientificOriginKind,
    StatmechCalculationRole,
    StatmechModelScopeKind,
    StatmechModelSourceRole,
    SubmissionRecordType,
)
from app.db.models.geometry import GeometryAtom
from app.db.models.statmech import Statmech
from app.db.models.statmech_declaration import (
    StatmechModelDeclaration,
    StatmechModelMember,
    StatmechModelSource,
)
from app.services.artifact_integrity import record_integrity_observation
from app.services.reproducibility_rubric import evaluate_and_append_reproducibility, evaluate_reproducibility
from tests.services.scientific_read._factories import (
    attach_statmech_electronic_level,
    attach_statmech_source_calculation,
    attach_statmech_torsion,
    make_calculation,
    make_chem_reaction,
    make_geometry,
    make_literature,
    make_lot,
    make_reaction_entry,
    make_software_release,
    make_species,
    make_species_entry,
    make_statmech,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
)
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.test_artifact_integrity import _SessionProxy
from tests.services.test_reproducibility_rubric import _integrity_seam, _MuteStoreProbe

make_statmech = bare_factory(make_statmech)

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_ID_KEY = re.compile(r"(^id$|_id$|^created_by$)")
_ID_LIST_KEY = re.compile(r"_ids$")
_VALUE_KEYS = {
    "public_ref",
    "reference",
    "sha256",
    "inchi_key",
    "doi",
    "uri",
    "lot_hash",
    "geom_hash",
    "content_hash",
    "integrity_event_ref",
}
_AT_KEY = re.compile(r"_at$")
#: Foreign-key names that point at a table under a different name from the one the snapshot nests it under.
_KIND_ALIAS = {
    "lot": "level_of_theory",
    "record": "statmech",
    "member_statmech": "statmech",
    "parent_calculation": "calculation",
    "child_calculation": "calculation",
    "created_by": "user",
    "source_scan_calculation": "calculation",
    # Artifact rows are list items under ``artifacts``; warnings cite an artifact by ``artifact_id``.
    "artifacts": "artifact",
}


class _Ordinals:
    """First-appearance ordinals, numbered separately for each table an id points at.

    Two tables hand out the same integer in one transaction (a statmech and its species entry are both row 1 in an
    empty database and rows 40 and 7 in a busy one), so one shared numbering would make the digest depend on that
    coincidence. Instead the *table* is the kind, and every way the snapshot names a row of that table shares it:
    a foreign key ``calculation_id``, the key of its ``calculation_evidence`` entry, and the ``id`` inside that
    entry's ``columns``. A snapshot in which two rows have swapped places, or in which a foreign key points at a
    different row, therefore numbers differently and digests differently.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[str, object], str] = {}

    def of(self, kind: str, value: object) -> str:
        key = (kind, value)
        if key not in self._seen:
            self._seen[key] = f"<{kind}#{sum(1 for k, _ in self._seen if k == kind) + 1}>"
        return self._seen[key]


def _id_kind(key: str, path: tuple[str, ...]) -> str:
    """The table an id-valued field points at."""
    if key == "id":
        # The primary key of whatever the enclosing object is.
        owner = [part for part in path if part != "columns"]
        if path[:2] == ("target", "columns"):
            return "statmech"
        name = owner[-1] if owner else ""
        return "calculation" if name.startswith("<calculation#") else _KIND_ALIAS.get(name, name)
    stem = key[:-3] if key.endswith("_id") else key[:-4] if key.endswith("_ids") else key
    return _KIND_ALIAS.get(stem, stem)


def _normalise(node, ordinals: _Ordinals, key: str | None = None, path: tuple[str, ...] = ()):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            # ``calculation_evidence`` is a map keyed by calculation id. The key is text (``"5"``) while every
            # other mention of that calculation is the integer 5, so convert before numbering or the two never
            # meet.
            nk = ordinals.of("calculation", int(k)) if key == "calculation_evidence" else k
            out[nk] = _normalise(v, ordinals, nk, path + ((key,) if key else ()))
        return out
    if isinstance(node, list):
        items = [_normalise(v, ordinals, key, path) for v in node]
        # A list of ids is a set of rows, and the snapshot orders it by the ids themselves (as text in places), so
        # its order is a property of how big the numbers are. Sort it on the ordinals instead.
        return sorted(items) if key is not None and _ID_LIST_KEY.search(key) else items
    if node is None or key is None:
        return node
    if _ID_KEY.search(key) or _ID_LIST_KEY.search(key):
        return ordinals.of(_id_kind(key, path), node)
    if key in _VALUE_KEYS:
        return ordinals.of(key, node)
    if _AT_KEY.search(key):
        return "<timestamp>"
    return node


def normalised_digest(context_json: dict) -> str:
    """SHA-256 of the stored snapshot with every database-assigned value replaced by an ordinal."""
    normalised = _normalise(json.loads(json.dumps(context_json, default=str)), _Ordinals())
    return hashlib.sha256(json.dumps(normalised, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Scenarios: every one of these is species-owned
# ---------------------------------------------------------------------------


def _entry(db_session):
    return make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("FROZEN")))


def _calc(db_session, entry, kind: CalculationType, *, user: int):
    lot = make_lot(db_session, method="wb97xd", basis="def2tzvp")
    release = make_software_release(db_session, name="gaussian", version="16")
    calculation = make_calculation(
        db_session,
        type=kind,
        species_entry_id=entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    payload = f"frozen {kind.value} output {calculation.id:012d}".encode()
    db_session.add(
        CalculationArtifact(
            calculation_id=calculation.id,
            kind=ArtifactKind.output_log,
            uri=f"s3://frozen/{kind.value}-{calculation.id}.log",
            sha256=hashlib.sha256(payload).hexdigest(),
            bytes=len(payload),
            filename=f"{kind.value}.log",
            created_by=user,
        )
    )
    if kind is CalculationType.opt:
        db_session.add(
            CalculationOptResult(calculation_id=calculation.id, converged=True, n_steps=7, final_energy_hartree=-40.5)
        )
    elif kind is CalculationType.sp:
        db_session.add(CalculationSPResult(calculation_id=calculation.id, electronic_energy_hartree=-40.6))
    elif kind is CalculationType.freq:
        db_session.add(CalculationFreqResult(calculation_id=calculation.id, n_imag=0, zpe_hartree=0.044))
        db_session.add_all(
            CalculationFreqMode(calculation_id=calculation.id, mode_index=i, frequency_cm1=f, is_imaginary=False)
            for i, f in enumerate((310.0, 1250.5, 3010.2), start=1)
        )
    db_session.flush()
    db_session.refresh(calculation)
    return calculation


def _opt_freq_sp(db_session, entry, statmech, *, user: int) -> dict:
    out = {}
    for kind, role in (
        (CalculationType.opt, StatmechCalculationRole.opt),
        (CalculationType.freq, StatmechCalculationRole.freq),
        (CalculationType.sp, StatmechCalculationRole.sp),
    ):
        out[kind] = _calc(db_session, entry, kind, user=user)
        attach_statmech_source_calculation(db_session, statmech=statmech, calculation=out[kind], role=role)
    return out


def _sparse(db_session, user):
    return make_statmech(
        db_session,
        species_entry=_entry(db_session),
        external_symmetry=None,
        point_group=None,
        is_linear=None,
        statmech_treatment=None,
    )


def _point_group_only(db_session, user):
    """Symmetry carried by the point group alone: one of the two ways ``scientific_context`` can be satisfied."""
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry, external_symmetry=None, point_group="Cs")
    attach_statmech_source_calculation(
        db_session,
        statmech=statmech,
        calculation=_calc(db_session, entry, CalculationType.freq, user=user),
        role=StatmechCalculationRole.freq,
    )
    return statmech


def _external_symmetry_only(db_session, user):
    """Symmetry carried by the external symmetry number alone: the other way."""
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry, external_symmetry=2, point_group=None)
    attach_statmech_source_calculation(
        db_session,
        statmech=statmech,
        calculation=_calc(db_session, entry, CalculationType.freq, user=user),
        role=StatmechCalculationRole.freq,
    )
    return statmech


def _computed_sources(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry, external_symmetry=3, point_group="C3v", is_linear=False)
    _opt_freq_sp(db_session, entry, statmech, user=user)
    attach_statmech_electronic_level(db_session, statmech=statmech, level_index=1, energy_cm1=0.0, degeneracy=2)
    return statmech


def _torsion_scan(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry, external_symmetry=1, point_group="C1", is_linear=False)
    _opt_freq_sp(db_session, entry, statmech, user=user)
    scan = _calc(db_session, entry, CalculationType.scan, user=user)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=scan, role=StatmechCalculationRole.scan
    )
    attach_statmech_torsion(db_session, statmech=statmech, torsion_index=1, source_scan_calculation=scan)
    return statmech


def _experimental_with_literature(db_session, user):
    return make_statmech(
        db_session,
        species_entry=_entry(db_session),
        scientific_origin=ScientificOriginKind.experimental,
        literature_id=make_literature(db_session).id,
    )


def _experimental_without_literature(db_session, user):
    return make_statmech(
        db_session, species_entry=_entry(db_session), scientific_origin=ScientificOriginKind.experimental
    )


def _computed_no_sources(db_session, user):
    return make_statmech(db_session, species_entry=_entry(db_session))


def _with_model_declaration(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    attach_statmech_source_calculation(
        db_session,
        statmech=statmech,
        calculation=_calc(db_session, entry, CalculationType.opt, user=user),
        role=StatmechCalculationRole.opt,
    )
    db_session.add(
        StatmechModelDeclaration(
            statmech_id=statmech.id,
            schema_version=1,
            scope_kind=StatmechModelScopeKind.atom,
            literature_id=make_literature(db_session).id,
            recipe={},
            content_hash=hashlib.sha256(b"frozen-declaration").hexdigest(),
        )
    )
    db_session.flush()
    db_session.refresh(statmech)
    return statmech


def _custody_break_on_source(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calcs = _opt_freq_sp(db_session, entry, statmech, user=user)
    artifact = calcs[CalculationType.freq].artifacts[0]
    record_integrity_observation(
        sha256=artifact.sha256,
        finding=ArtifactIntegrityFinding.digest_mismatch,
        detected_during=ArtifactIntegrityDetectionContext.download,
        observed_sha256="0" * 64,
        artifact_id=artifact.id,
        artifact_recorded_at=artifact.created_at,
        session_factory=_SessionProxy(db_session),
        storage_client=_MuteStoreProbe(),
    )
    return statmech


def _estimated(db_session, user, *, literature: bool):
    return make_statmech(
        db_session,
        species_entry=_entry(db_session),
        scientific_origin=ScientificOriginKind.estimated,
        literature_id=make_literature(db_session).id if literature else None,
    )


def _estimated_with_literature(db_session, user):
    return _estimated(db_session, user, literature=True)


def _estimated_without_literature(db_session, user):
    return _estimated(db_session, user, literature=False)


def _geometry(db_session, shift: float):
    geometry = make_geometry(db_session, natoms=2, xyz_text=f"2\n\nH 0 0 0\nH 0 0 {0.74 + shift}\n")
    db_session.add_all(
        GeometryAtom(geometry_id=geometry.id, atom_index=i, element="H", x=0.0, y=0.0, z=z)
        for i, z in ((1, 0.0), (2, 0.74 + shift))
    )
    db_session.flush()
    return geometry


def _edge(parent, child, role):
    return CalculationDependency(
        parent_calculation_id=parent.id, child_calculation_id=child.id, dependency_role=role
    )


def _dependency_edges(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calcs = _opt_freq_sp(db_session, entry, statmech, user=user)
    opt, freq, sp = (calcs[CalculationType.opt], calcs[CalculationType.freq], calcs[CalculationType.sp])
    db_session.add_all(
        [
            _edge(opt, freq, CalculationDependencyRole.freq_on),
            _edge(opt, sp, CalculationDependencyRole.single_point_on),
        ]
    )
    db_session.flush()
    for calculation in calcs.values():
        db_session.refresh(calculation)
    return statmech


def _scan_with_result(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    scan = _calc(db_session, entry, CalculationType.scan, user=user)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=scan, role=StatmechCalculationRole.scan
    )
    db_session.add_all(
        [
            CalculationScanResult(
                calculation_id=scan.id, dimension=1, is_relaxed=True, zero_energy_reference_hartree=-40.7
            ),
            CalculationScanCoordinate(
                calculation_id=scan.id,
                coordinate_index=1,
                coordinate_kind=ScanCoordinateKind.dihedral,
                atom1_index=1,
                atom2_index=2,
                atom3_index=3,
                atom4_index=4,
                step_count=3,
                step_size=10.0,
                start_value=0.0,
                end_value=20.0,
                value_unit=CoordinateUnit.degree,
            ),
        ]
    )
    db_session.flush()
    for index in (1, 2):
        db_session.add(
            CalculationScanPoint(
                calculation_id=scan.id,
                point_index=index,
                electronic_energy_hartree=-40.7 + 0.001 * index,
                relative_energy_kj_mol=2.6 * index,
                geometry_id=_geometry(db_session, 0.01 * index).id,
            )
        )
    db_session.flush()
    db_session.refresh(scan)
    return statmech


def _composite_source(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    composite = _calc(db_session, entry, CalculationType.composite, user=user)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=composite, role=StatmechCalculationRole.composite
    )
    db_session.add(
        CalculationCompositeResult(
            calculation_id=composite.id,
            assembly=CompositeAssembly.program_run,
            electronic_energy_hartree=-40.9,
            e0_hartree=-40.85,
            recipe_zpe_hartree=0.05,
        )
    )
    db_session.add_all(
        CalculationCompositeTerm(calculation_id=composite.id, term_position=i, value_hartree=v)
        for i, v in enumerate((-40.8, -0.1))
    )
    db_session.flush()
    db_session.refresh(composite)
    return statmech


def _object_missing_break(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calcs = _opt_freq_sp(db_session, entry, statmech, user=user)
    artifact = calcs[CalculationType.sp].artifacts[0]
    record_integrity_observation(
        sha256=artifact.sha256,
        finding=ArtifactIntegrityFinding.object_missing,
        detected_during=ArtifactIntegrityDetectionContext.download,
        expected_bytes=artifact.bytes,
        artifact_id=artifact.id,
        artifact_recorded_at=artifact.created_at,
        session_factory=_SessionProxy(db_session),
        storage_client=_MuteStoreProbe(),
    )
    return statmech


def _declaration_with_members_and_sources(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    member = make_statmech(db_session, species_entry=entry)
    source = _calc(db_session, entry, CalculationType.freq, user=user)
    attach_statmech_source_calculation(db_session, statmech=statmech, calculation=source)
    declaration = StatmechModelDeclaration(
        statmech_id=statmech.id,
        schema_version=1,
        scope_kind=StatmechModelScopeKind.explicit_equilibrium_ensemble,
        literature_id=make_literature(db_session).id,
        recipe={},
        content_hash=hashlib.sha256(b"frozen-declaration-with-members").hexdigest(),
    )
    db_session.add(declaration)
    db_session.flush()
    db_session.add_all(
        [
            StatmechModelMember(
                declaration_id=declaration.id,
                member_key="m1",
                member_statmech_id=member.id,
                counting_multiplicity=1,
                relative_energy_kj_mol=0.0,
                relative_energy_convention="electronic_plus_zpe",
            ),
            StatmechModelSource(
                declaration_id=declaration.id,
                source_key="s1",
                role=StatmechModelSourceRole.geometry,
                calculation_id=source.id,
            ),
        ]
    )
    db_session.flush()
    db_session.refresh(statmech)
    return statmech


def _source_geometries_and_parameters(db_session, user):
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calcs = _opt_freq_sp(db_session, entry, statmech, user=user)
    opt = calcs[CalculationType.opt]
    opt.parameters_json = {"route": "opt=tight", "nproc": 4}
    db_session.add_all(
        [
            CalculationInputGeometry(calculation_id=opt.id, geometry_id=_geometry(db_session, 0.0).id, input_order=1),
            CalculationOutputGeometry(
                calculation_id=opt.id, geometry_id=_geometry(db_session, 0.02).id, output_order=1
            ),
            CalculationParameter(
                calculation_id=opt.id, raw_key="scf_convergence", raw_value="tight", source=ParameterSource.upload
            ),
        ]
    )
    db_session.flush()
    db_session.refresh(opt)
    return statmech


SCENARIOS = {
    "sparse": _sparse,
    "point_group_only": _point_group_only,
    "external_symmetry_only": _external_symmetry_only,
    "computed_opt_freq_sp": _computed_sources,
    "torsion_with_scan": _torsion_scan,
    "experimental_with_literature": _experimental_with_literature,
    "experimental_without_literature": _experimental_without_literature,
    "computed_no_sources": _computed_no_sources,
    "with_model_declaration": _with_model_declaration,
    "custody_break_on_source_artifact": _custody_break_on_source,
    "estimated_with_literature": _estimated_with_literature,
    "estimated_without_literature": _estimated_without_literature,
    "dependency_edges": _dependency_edges,
    "scan_source_with_result": _scan_with_result,
    "composite_source": _composite_source,
    "object_missing_break_on_source_artifact": _object_missing_break,
    "declaration_with_members_and_sources": _declaration_with_members_and_sources,
    "source_geometries_and_parameters": _source_geometries_and_parameters,
}


def _observe(db_session, name: str, user: int) -> dict:
    statmech = SCENARIOS[name](db_session, user)
    assert statmech.species_entry_id is not None and statmech.transition_state_entry_id is None
    result = evaluate_reproducibility(
        db_session, record_type=SubmissionRecordType.statmech, record_id=statmech.id, **_integrity_seam(db_session)
    )
    return {
        "grade": result.grade.value,
        "rubric": result.context_json["rubric"],
        "checks": [[c["name"], c["level"], c["outcome"]] for c in result.context_json["checks"]],
        "digest": normalised_digest(result.context_json),
    }


# ---------------------------------------------------------------------------
# The literals. Captured from the unchanged rubric; the owner-scoped rubric leaves them byte-identical.
# ---------------------------------------------------------------------------

FROZEN: dict[str, dict] = {
    "composite_source": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "8a887aa07786760921cfcb8cbeaf17be3711804940c771dbe17e7914f9fba580",
    },
    "computed_no_sources": {
        "grade": "insufficient",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'missing'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "7ffedf9cf7f260b7da634e97b418446a6868409d9180f2d084504e66c07b18aa",
    },
    "computed_opt_freq_sp": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "8a2c1c96a785bc1e322f25ccf19b08bc3e0c9690050dd1bfdbe974070988b18e",
    },
    "custody_break_on_source_artifact": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'missing'],
        ],
        "digest": "9db2e5f6c76adce8d58cffe48a5add404fcdfbf9280bb7216b911787f0a5f5db",
    },
    "declaration_with_members_and_sources": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "d192ea033b9580029a4b9759fa8f5d0c30a6c81ae09cdd7082c6c47f6c02521d",
    },
    "dependency_edges": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "66f547de2079256cbd3db48ec436c3f3f6ab65099f6a9a2407b9d642bebbef86",
    },
    "estimated_with_literature": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "77ebb13fd7ff59e890c9a236457e6e71f594713d8e0c8eba24f81c968d912405",
    },
    "estimated_without_literature": {
        "grade": "insufficient",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'missing'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "ffe4479e5e458d349cd34d9bad44c0e87068b5e69095b8e9007314f359f3f31b",
    },
    "experimental_with_literature": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "12165f53a83ee2c3c3b802a2f3e5499e9d2262a0299ed98236cbfa6b52957d39",
    },
    "experimental_without_literature": {
        "grade": "insufficient",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'missing'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "c0c5d05e6964aa528380e156db60da0c9c95c8547aef0b2ac9559778532a2a8b",
    },
    "external_symmetry_only": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "d3ff4bff2b1f4e27866fde22de4550e56ed5d61f42dd109708a893e50ff24e98",
    },
    "object_missing_break_on_source_artifact": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'missing'],
        ],
        "digest": "3cf5a597ea81c39aa7a5cfb11d937d7858941c74d2447c64be3a60c86d552c58",
    },
    "point_group_only": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "96f3fe1356d0a6efe1a4149e8088ba335c28149e2cb4b10f3e0e97b9ce91ec81",
    },
    "scan_source_with_result": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "e20d56aa8d4f5194fb1d80d33ac6d961c0ede35ae4bb8a2bdf81db31f61975ec",
    },
    "source_geometries_and_parameters": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "2e14c608b201c14bd2b58e25b9e70db454fdb7b65cefada5e3b5d74c095ee518",
    },
    "sparse": {
        "grade": "insufficient",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'missing'],
            ['source_attribution', 'described', 'missing'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "d047342cd4bf6c06ea25b2808f24de41fef40026a33364bfe109543cfd08a0bb",
    },
    "torsion_with_scan": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "10a91d0d5e95adde5aa96bdd7d2143342e6bb4f2632031b9967566d3f1c0333f",
    },
    "with_model_declaration": {
        "grade": "described",
        "rubric": {'name': 'tckdb_reproducibility', 'version': 1},
        "checks": [
            ['target_identity', 'described', 'passed'],
            ['scientific_context', 'described', 'passed'],
            ['source_attribution', 'described', 'passed'],
            ['record_type_audit_policy', 'auditable', 'missing'],
            ['calculation_metadata', 'auditable', 'missing'],
            ['typed_output_evidence', 'auditable', 'missing'],
            ['verified_output_artifact_bytes', 'auditable', 'missing'],
            ['source_role_preservation', 'auditable', 'missing'],
            ['preserved_input_artifacts', 'rerunnable', 'missing'],
            ['execution_parameter_snapshot', 'rerunnable', 'missing'],
            ['upstream_dependency_snapshot', 'rerunnable', 'missing'],
            ['evidence_warnings_clear', 'rerunnable', 'passed'],
        ],
        "digest": "86b85044d92afb04f78c5f72af28e08a51fadbe7b401ea485224f54dc608b642",
    },
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_the_digest_does_not_depend_on_row_ids(db_session, _api_test_user, name):
    """The same shape built twice, on different row ids, digests the same.

    This is what makes the literals below portable: they must not move with the order tests run in or with how
    far a sequence has advanced.
    """
    first = _observe(db_session, name, _api_test_user)
    second = _observe(db_session, name, _api_test_user)
    assert first == second


def _context(db_session, name: str, user: int) -> dict:
    statmech = SCENARIOS[name](db_session, user)
    return evaluate_reproducibility(
        db_session, record_type=SubmissionRecordType.statmech, record_id=statmech.id, **_integrity_seam(db_session)
    ).context_json


def test_the_new_shapes_reach_the_branches_they_exist_for(db_session, _api_test_user):
    """A shape that quietly stops exercising its branch would freeze nothing. Say what each one reaches."""
    user = _api_test_user

    def evidence(name):
        context = _context(db_session, name, user)
        return context, list(context["calculation_evidence"].values())

    _, calcs = evidence("dependency_edges")
    assert sum(len(c["upstream_dependencies"]) for c in calcs) == 2

    _, calcs = evidence("scan_source_with_result")
    scan = next(c for c in calcs if c["typed_output"]["calculation_type"] == "scan")
    assert scan["typed_output_present"] is True
    assert len(scan["typed_output"]["points"]) == 2 and scan["typed_output"]["coordinates"]

    _, calcs = evidence("composite_source")
    composite = next(c for c in calcs if c["typed_output"]["calculation_type"] == "composite")
    assert composite["typed_output_present"] is True and len(composite["typed_output"]["terms"]) == 2

    _, calcs = evidence("object_missing_break_on_source_artifact")
    assert {a["verification"] for c in calcs for a in c["artifacts"]} >= {"evidence_missing"}

    context, _ = evidence("declaration_with_members_and_sources")
    declaration = context["target"]["relationships"]["model_declaration"]
    assert len(declaration["members"]) == 1 and len(declaration["sources"]) == 1

    _, calcs = evidence("source_geometries_and_parameters")
    opt = next(c for c in calcs if c["typed_output"]["calculation_type"] == "opt")
    assert opt["input_geometries"] and opt["output_geometries"] and opt["parameters"] and opt["parameters_json"]

    for name in ("estimated_with_literature", "estimated_without_literature"):
        context, _ = evidence(name)
        assert context["target"]["columns"]["scientific_origin"] == "estimated"


# ---------------------------------------------------------------------------
# The digest must notice a row being swapped for another row
# ---------------------------------------------------------------------------


def _two_calculation_context(db_session, user) -> dict:
    context = _context(db_session, "computed_opt_freq_sp", user)
    assert len(context["calculation_evidence"]) == 3
    return json.loads(json.dumps(context, default=str))


def _minimal_context() -> dict:
    """Two calculations that differ in nothing but their ids, so no other field can give a swap away."""
    return {
        "source_roles": [{"calculation_id": 11, "role": "opt"}, {"calculation_id": 12, "role": "opt"}],
        "calculation_evidence": {
            "11": {"columns": {"id": 11, "type": "opt", "lot_id": 21}, "level_of_theory": {"id": 21}},
            "12": {"columns": {"id": 12, "type": "opt", "lot_id": 21}, "level_of_theory": {"id": 21}},
        },
    }


def test_probe_exchanging_the_keys_of_two_calculations_evidence_entries_moves_the_digest(db_session, _api_test_user):
    """Entry 11 filed under 12 and entry 12 under 11: each entry's own ``id`` now disagrees with its key."""
    minimal = _minimal_context()
    baseline = normalised_digest(minimal)
    evidence = minimal["calculation_evidence"]
    minimal["calculation_evidence"] = {"12": evidence["11"], "11": evidence["12"]}
    assert normalised_digest(minimal) != baseline

    context = _two_calculation_context(db_session, _api_test_user)
    baseline = normalised_digest(context)
    assert normalised_digest(json.loads(json.dumps(context))) == baseline
    evidence = context["calculation_evidence"]
    first, second = list(evidence)[:2]
    context["calculation_evidence"] = {second: evidence[first], first: evidence[second], **{
        k: v for k, v in evidence.items() if k not in (first, second)
    }}
    assert normalised_digest(context) != baseline


def test_probe_exchanging_the_ids_inside_two_entries_moves_the_digest(db_session, _api_test_user):
    """Each entry stays under its key but now carries the other's ``id``."""
    minimal = _minimal_context()
    baseline = normalised_digest(minimal)
    columns = [entry["columns"] for entry in minimal["calculation_evidence"].values()]
    columns[0]["id"], columns[1]["id"] = columns[1]["id"], columns[0]["id"]
    assert normalised_digest(minimal) != baseline

    context = _two_calculation_context(db_session, _api_test_user)
    baseline = normalised_digest(context)
    evidence = context["calculation_evidence"]
    first, second = list(evidence)[:2]
    evidence[first]["columns"]["id"], evidence[second]["columns"]["id"] = int(second), int(first)
    assert normalised_digest(context) != baseline


def test_probe_a_key_that_names_no_listed_calculation_moves_the_digest():
    minimal = _minimal_context()
    baseline = normalised_digest(minimal)
    evidence = minimal["calculation_evidence"]
    minimal["calculation_evidence"] = {"11": evidence["11"], "13": evidence["12"]}
    assert normalised_digest(minimal) != baseline


def test_probe_pointing_a_foreign_key_at_another_row_moves_the_digest():
    """The same hole one table over: ``lot_id`` must meet the ``id`` of the level of theory it names."""
    minimal = _minimal_context()
    baseline = normalised_digest(minimal)
    minimal["calculation_evidence"]["12"]["columns"]["lot_id"] = 22
    assert normalised_digest(minimal) != baseline



def test_probe_repointing_a_torsions_scan_link_moves_the_digest(db_session, _api_test_user):
    """``source_scan_calculation_id`` must meet the calculation numbering, so naming another calculation shows."""
    context = _context(db_session, "torsion_with_scan", _api_test_user)
    context = json.loads(json.dumps(context, default=str))
    baseline = normalised_digest(context)
    opt_id = next(
        int(key) for key, entry in context["calculation_evidence"].items() if entry["columns"]["type"] == "opt"
    )

    def repoint(node) -> int:
        """Point every mention of the link at the opt calculation; return how many were changed."""
        if isinstance(node, list):
            return sum(repoint(item) for item in node)
        if not isinstance(node, dict):
            return 0
        changed = sum(repoint(value) for value in node.values())
        if node.get("source_scan_calculation_id") not in (None, opt_id):
            node["source_scan_calculation_id"] = opt_id
            changed += 1
        return changed

    assert repoint(context) >= 1
    assert normalised_digest(context) != baseline


def test_probe_repointing_a_warnings_artifact_moves_the_digest(db_session, _api_test_user):
    """A warning's ``artifact_id`` must meet the ``id`` of the artifact row it cites."""
    context = _context(db_session, "custody_break_on_source_artifact", _api_test_user)
    context = json.loads(json.dumps(context, default=str))
    baseline = normalised_digest(context)
    warning = next(w for w in context["warnings"] if "artifact_id" in w["evidence"])
    other = next(
        artifact["id"]
        for entry in context["calculation_evidence"].values()
        for artifact in entry["artifacts"]
        if artifact["id"] != warning["evidence"]["artifact_id"]
    )
    warning["evidence"]["artifact_id"] = other
    assert normalised_digest(context) != baseline


def test_every_scenario_is_frozen():
    """No scenario escapes the freeze, and no literal outlives its scenario."""
    assert SCENARIOS
    assert set(FROZEN) == set(SCENARIOS)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_species_owned_statmech_reproducibility_is_frozen(db_session, _api_test_user, name):
    observed = _observe(db_session, name, _api_test_user)
    assert observed == FROZEN[name]


def test_smoke_a_species_row_appended_now_is_current_and_carries_the_original_rubric_name(client, db_session):
    """Smoke test, and only that: it pins the rubric name and version written on a freshly appended row.

    A row appended by this code reads ``current`` through ``include=assessments`` and says it was graded by
    ``tckdb_reproducibility`` ``v1``. It is not evidence about rows stored earlier: whether those read
    ``current`` is for the owner-scoped rubric's currency tests to prove (they append under the old
    identity and read back).
    """
    statmech = _computed_no_sources(db_session, None)
    row = evaluate_and_append_reproducibility(
        db_session,
        record_type=SubmissionRecordType.statmech,
        record_id=statmech.id,
        **_integrity_seam(db_session),
    )
    assert (row.rubric_name, row.rubric_version) == ("tckdb_reproducibility", 1)
    assert row.context_json["rubric"] == {"name": "tckdb_reproducibility", "version": 1}

    from tests.services.scientific_read._backing import stamp_all_scientific
    from tests.services.scientific_read._factories import stamp_not_reviewed

    stamp_not_reviewed(db_session, SubmissionRecordType.statmech, statmech.id, backed=False)
    stamp_all_scientific(db_session)
    response = client.get(f"/api/v1/scientific/statmech/{statmech.public_ref}", params={"include": "assessments"})
    assert response.status_code == 200, response.text
    reproducibility = response.json()["record"]["assessments"]["reproducibility"]
    assert reproducibility["state"] == "current"
    assert reproducibility["assessment_ref"] == row.public_ref
    assert reproducibility["rubric"] == "tckdb_reproducibility"
    assert reproducibility["rubric_version"] == 1
    assert reproducibility["grade"] == row.grade.value


# ---------------------------------------------------------------------------
# A TS-owned statmech is graded on its own evidence
# ---------------------------------------------------------------------------


def _ts_entry(db_session):
    reactant = make_species(db_session, inchi_key=next_inchi_key("FROZENTS"))
    product = make_species(db_session, inchi_key=next_inchi_key("FROZENTS"))
    reaction = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    reaction_entry = make_reaction_entry(
        db_session,
        reaction=reaction,
        reactant_entries=[make_species_entry(db_session, reactant)],
        product_entries=[make_species_entry(db_session, product)],
    )
    return make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=reaction_entry)
    )


def test_a_ts_owned_statmech_is_graded_on_its_evidence(db_session, _api_test_user):
    """Intended behaviour: complete described-level evidence, graded ``described`` (the ceiling for a product)."""
    ts_entry = _ts_entry(db_session)
    statmech = Statmech(
        transition_state_entry_id=ts_entry.id,
        scientific_origin=ScientificOriginKind.computed,
        external_symmetry=1,
        point_group="C1",
    )
    db_session.add(statmech)
    db_session.flush()
    calculation = make_calculation(
        db_session,
        type=CalculationType.freq,
        transition_state_entry_id=ts_entry.id,
        lot_id=make_lot(db_session).id,
        software_release_id=make_software_release(db_session).id,
    )
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=calculation, role=StatmechCalculationRole.freq
    )
    if statmech.species_entry_id is not None or statmech.transition_state_entry_id is None:
        raise RuntimeError("precondition broken: the record under test is not TS-owned")

    result = evaluate_reproducibility(
        db_session, record_type=SubmissionRecordType.statmech, record_id=statmech.id, **_integrity_seam(db_session)
    )

    outcomes = {check["name"]: check["outcome"] for check in result.context_json["checks"]}
    assert outcomes["scientific_context"] == "passed"
    assert outcomes["source_attribution"] == "passed"
    assert result.grade is ReproducibilityGrade.described

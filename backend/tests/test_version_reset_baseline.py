"""Every TCKDB-owned version is at its expected current value, and no registry is empty.

The versioning programme resets every version TCKDB owns to 1 at the release baseline.
This file fails when a registry is empty (so the parametrization cannot pass vacuously) and when a registered current
version is not the one written out below.

A release that bumps a version has to change ``EXPECTED`` below in the same change, in plain sight of the review. The
five selection manifest formats are at 2: removing the method-preference rules changed the shape of their decision
documents, and a replay of the old shape is refused as an unknown version.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.chemistry.method_families import CLASSIFICATIONS
from app.parser_registry import PARSERS
from app.services import document_formats
from app.services.kinetics_selection.manifest import MANIFEST_FORMATS as KINETICS_FORMATS
from app.services.kinetics_selection.models import ASSESSMENT_SEMANTICS as KINETICS_SEMANTICS
from app.services.machine_review.audit_adapter import PAYLOAD_FORMATS
from app.services.network_selection.manifest import MANIFEST_FORMATS as NETWORK_FORMATS
from app.services.relative_conformer_energy.manifest import MANIFEST_FORMATS as RELATIVE_FORMATS
from app.services.release.manifest import RENDERERS
from app.services.statmech_selection.manifest import ASSESSMENT_SEMANTICS as STATMECH_SEMANTICS
from app.services.statmech_selection.manifest import MANIFEST_FORMATS as STATMECH_FORMATS
from app.services.structure_selection.manifest import MANIFEST_FORMATS as STRUCTURE_FORMATS
from app.services.thermo_selection.models import ASSESSMENT_SEMANTICS as THERMO_SEMANTICS
from app.services.thermo_selection.models import MANIFEST_FORMATS as THERMO_FORMATS
from app.services.trust.rubrics import RUBRICS
from app.versioning import VersionRegistry

#: The version every TCKDB-owned thing is at today, unless ``EXPECTED`` says otherwise.
BASELINE = 1

REGISTRIES: dict[str, Callable[[], VersionRegistry]] = {
    "rubrics": lambda: RUBRICS,
    "document_formats": lambda: document_formats.FORMATS,
    "parsers": lambda: PARSERS,
    "machine_review_payload_formats": lambda: PAYLOAD_FORMATS,
    "release_manifest_renderers": lambda: RENDERERS,
    "thermo_formats": lambda: THERMO_FORMATS,
    "kinetics_formats": lambda: KINETICS_FORMATS,
    "statmech_formats": lambda: STATMECH_FORMATS,
    "structure_formats": lambda: STRUCTURE_FORMATS,
    "network_formats": lambda: NETWORK_FORMATS,
    "relative_energy_formats": lambda: RELATIVE_FORMATS,
    "thermo_semantics": lambda: THERMO_SEMANTICS,
    "kinetics_semantics": lambda: KINETICS_SEMANTICS,
    "statmech_semantics": lambda: STATMECH_SEMANTICS,
    "method_family_classifications": lambda: CLASSIFICATIONS,
}

#: Registries whose current version is not the baseline, and why: the method-preference rules were removed, which
#: changed the decision documents these formats describe. A select request then gained filters and named eligibility
#: defaults: a recorded decision carries them, so the format is at the later version, and the assessment semantics
#: moved because the recorded ``eligible`` flag is the verdict under the request's own settings. The curated evidence rule
#: moved the thermo, kinetics, statmech, structure, network and relative-energy formats to 4: a manifest records the
#: review statuses whose linked evidence its profile withheld, and one recorded before that is refused.
#: The thermo and kinetics formats are at 5: their provenance filters are matched through ONE source
#: calculation and the filter set grew, so a decision recorded under the earlier reading is refused on replay.
#: The structure and relative-energy formats moved to 5: a basin determination records its conformer
#: group's and observation's review statuses apart, so a replay judges the group as a record and the observation as evidence.
#: The method-family classification is at 2: ``gfn2``, ``wb97xd3`` and ``mrci+davidson`` gained a family.
#: The calculation quality tag was removed: the structure and relative-energy formats are at 6, the statmech format at 5
#: and the statmech assessment semantics at 3, and every computed rubric moved up one.
#: The machine-review payload format is at 2: summaries and findings are length-capped and ``retrieval_sources``
#: replaces the RAG flag; a payload stored under format 1 is not read.
#: The kinetics format is at 6: a request names the reactant side by species entry, not a direction.
#: The thermo, kinetics, statmech and network selection formats moved up one: the population records ``reference_tier``.
#: The kinetics format moved up one more: each candidate records the fitted pressure span of each ``multi_plog`` term.
#: The statmech assessment semantics are at 5: a torsion the producer rejected does not make a record rotor-bearing,
#: and a constrained optimisation does not supply the energy of a minimum.
#: The thermo format is at 7: a manifest records the stored ordering the selection applied.
EXPECTED: dict[str, int] = {
    "machine_review_payload_formats": 2,
    "thermo_formats": 7,
    "thermo_semantics": 2,
    "kinetics_formats": 8,
    "kinetics_semantics": 2,
    "statmech_formats": 6,
    "statmech_semantics": 5,
    "structure_formats": 6,
    "network_formats": 5,
    "relative_energy_formats": 6,
    "method_family_classifications": 2,
}

#: Names above the baseline inside a registry whose other names are at it. The transition-state badge lists its
#: qualifying refs in the structure administrative key, whose version 2 changed that order. The native export and the ML
#: export are at 2 because no export picks a record: the native manifest says ``records`` instead of
#: ``collapse`` / ``selection_policy``, and the ML species record carries ``thermos``, a list, where it carried the one
#: thermo it had picked. Both are at 3: a reaction record carries no ``reversible``; each kinetics record states its own.
#: The ML export is at 6 and the dataset release at 3: each record states the ``license`` it is shared under, and each
#: kinetics record states its ``representation_role``. The export is at 7: a mechanism package's manifest maps each
#: record to its licence, and an export counts the reference-tier records it left out. The dataset release is at 3 and
#: keeps version 2 readable (see ``READABLE_NON_CURRENT``). Its version 2 stated a record's seeded reaction family apart
#: from the depositor's text, and a network's ``surface_key``. The rate-vs-thermo rubric is at 3: it skips participants
#: without one shared enthalpy reference and a record that is one term of a summed rate. The review policy is at 2: an
#: approval needs every source the record rests on approved.
#: The thermo outlier rubric is at 2: it groups methods through the shared method grouping. The computed-kinetics
#: rubric is at 3: it checks what a barrierless method needs and does not ask a rate with no saddle point for
#: transition-state evidence.
EXPECTED_REF: dict[tuple[str, str], int] = {
    ("rubrics", "computed_calculation"): 2,
    ("rubrics", "computed_kinetics"): 3,
    ("rubrics", "computed_thermo"): 2,
    ("rubrics", "computed_statmech"): 2,
    ("rubrics", "computed_ts_statmech"): 2,
    ("rubrics", "computed_transport"): 2,
    ("rubrics", "computed_transition_state"): 3,
    ("rubrics", "thermo_kinetics_consistency"): 3,
    ("rubrics", "thermo_outlier_comparison"): 2,
    ("document_formats", "tckdb.export"): 7,
    ("document_formats", "tckdb.ml"): 6,
    ("document_formats", "tckdb.dataset_release"): 5,
    ("document_formats", "record_review"): 2,
    ("release_manifest_renderers", "tckdb.dataset_release"): 5,
}

#: Older versions a registry still holds because a published release was frozen under them: ``(registry, name,
#: version)``. A release cites its manifest format for as long as it stands, and version 2 has no ``license_counts`` or
#: ``notices`` in its ``rights`` block, versions 2 and 3 have no ``reference_tier`` block, and version 4 has no
#: ``review.rests_on`` on its selected record lines. Nothing else is kept.
READABLE_NON_CURRENT: frozenset[tuple[str, str, int]] = frozenset(
    {
        ("document_formats", "tckdb.dataset_release", 2),
        ("document_formats", "tckdb.dataset_release", 3),
        ("document_formats", "tckdb.dataset_release", 4),
        ("release_manifest_renderers", "tckdb.dataset_release", 2),
        ("release_manifest_renderers", "tckdb.dataset_release", 3),
        ("release_manifest_renderers", "tckdb.dataset_release", 4),
    }
)


@pytest.mark.parametrize("name", sorted(REGISTRIES))
def test_every_registered_name_is_at_its_expected_version_and_nothing_is_empty(name: str) -> None:
    registry = REGISTRIES[name]()
    refs = registry.refs()
    assert refs, f"{name} holds nothing: the parametrization would pass vacuously"
    for ref in refs:
        if (name, ref.name, ref.version) in READABLE_NON_CURRENT:
            assert not registry.is_current(ref), (name, ref)
            continue
        expected = EXPECTED_REF.get((name, ref.name), EXPECTED.get(name, BASELINE))
        assert registry.is_current(ref), (name, ref)
        assert ref.version == expected, (name, ref)
        assert registry.current(ref.name).version == expected


def test_the_expected_registries_are_all_covered() -> None:
    assert len(REGISTRIES) == 15

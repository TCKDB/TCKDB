"""Tools the review loop offers the model: read-only, bounded, and limited to what the context pack shows.

``get_record`` returns the pack summary of a record the run offered, so the model can read one the size limit cut
from its context. It refuses every other pair, and a result never holds more than a summary does: no depositor
text and no id beyond ``record_type:record_ref``.

``search_guidance`` searches the guidance index the caller passes in and returns at most five entries, each under a
``source_key``. Entries of kind ``lesson`` come from a second, per-job index and are notes written by curators, not
TCKDB guidance. The registry records every key it delivers; a review may cite only those.

``reference_enthalpy`` compares the thermo records of one offered thermo or species_entry with a single reference
enthalpy from an operator-supplied table, which is used for comparison only. The registry holds no database session, so
the caller passes a provider that opens a short read session per call; the provider returns the status and payload, and
every number in it is computed there, never by the model. A record that is listed only by ``public_ref`` is not an
offered ref and cannot be cited as a finding's ``record_ref``.

TCKDB runs ``reference_enthalpy`` itself before the first model turn, once for each target the caller names in
``reference_enthalpy_targets`` (one per species entry), at most ``REFERENCE_PREFETCH_LIMIT`` of them. The registry builds
the one message that carries the answers (``reference_message``). It offers the tool to the model only when there are
targets beyond that limit, and the tool's instruction line then says it is for the entries not already in that message.
The offer is decided when the registry is built, so ``schemas``, ``instructions`` and ``known_name`` never change during a
run.

``optimization_check`` reads one offered ``opt`` calculation: its step count and convergence, the input-to-output RMSD, the
calculation that produced the input geometry, and a verdict code (``not_converged``, ``large_change``,
``already_optimized_start``, ``ok`` or ``unknown``), all computed by TCKDB in
:mod:`app.services.machine_review.agent.optimization_check`. It is built like ``reference_enthalpy``: TCKDB runs it itself
before the first model turn for the first ``OPTIMIZATION_PREFETCH_LIMIT`` targets (``optimization_message`` carries the
answers) and offers it to the model only for targets beyond that limit.

``ToolRegistry.instructions`` is the short block the agent loop adds to its system message so the model knows which of
these tools this run offers and when to use each. It is built from the same list as ``schemas`` and ``known_name``, so
the words and the offered tools cannot disagree. The single-shot providers never send it.

ASCII only: the tool schemas and instructions are runtime strings under ``app/``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.llm_precheck.schemas import LLMRecordSummary
from app.services.machine_review.agent.guidance import GuidanceEntry, GuidanceIndex
from app.services.machine_review.providers.prompt import compact

#: Largest tool result, in bytes of JSON text.
TOOL_RESULT_MAX_BYTES = 4096

STATUS_OK = "ok"
STATUS_REFUSED = "refused"
STATUS_NOT_AVAILABLE = "not_available"
STATUS_TRUNCATED = "truncated"
STATUS_INVALID_ARGUMENTS = "invalid_arguments"
STATUS_UNKNOWN_TOOL = "unknown_tool"
TOOL_STATUS_CODES = (
    STATUS_OK,
    STATUS_REFUSED,
    STATUS_NOT_AVAILABLE,
    STATUS_TRUNCATED,
    STATUS_INVALID_ARGUMENTS,
    STATUS_UNKNOWN_TOOL,
)

GET_RECORD = "get_record"

_GET_RECORD_DESCRIPTION = (
    "Read the stored summary of one record from offered_record_refs. Use it for a record whose summary is "
    "missing from records. Only pairs listed in offered_record_refs can be read."
)


SEARCH_GUIDANCE = "search_guidance"

#: Most results one search or one up-front guidance message returns.
GUIDANCE_RESULT_LIMIT = 5

#: Most lessons one unfiltered search returns, so TCKDB guidance keeps the remaining slots.
LESSON_RESULT_LIMIT = 3

LESSON_KIND = "lesson"

#: Longest entry text kept in a result, in characters.
GUIDANCE_TEXT_MAX_CHARS = 1000

_SEARCH_GUIDANCE_DESCRIPTION = (
    "Search TCKDB's own guidance: the sentences it shows for deposit warnings, its scientific checks and their "
    "thresholds. Results with kind 'lesson' are notes written by curators, not TCKDB's own guidance; weigh them "
    "as a colleague's advice. Returns up to 5 entries, each with a source_key. List a source_key in "
    "retrieval_sources only if a search returned it."
)

GUIDANCE_PREAMBLE = (
    "TCKDB guidance for the deposit warnings on this submission. List a source_key in retrieval_sources only if "
    "it appears here or in a later search result."
)


REFERENCE_ENTHALPY = "reference_enthalpy"

_REFERENCE_ENTHALPY_DESCRIPTION = (
    "Compare the thermo records of one offered thermo or species_entry with a reference standard enthalpy of "
    "formation at 298.15 K and its stated uncertainty u, from a reference table the operator supplied. Returns one "
    "reference value, to be cited by its source label, and for each thermo record of the species entry its H298, "
    "the difference from the reference in kJ/mol and in units of u, all computed by TCKDB. u is the uncertainty as "
    "the table's source states it; the reference names its kind as uncertainty_kind when the operator set it (ATcT "
    "states 95% confidence limits). A difference_in_u of 1 means the record sits at the edge of that interval; it "
    "is not a number of standard deviations. A record that cannot be "
    "compared is listed with the reason. Records are named by public_ref; a record that carries no record_ref was "
    "not offered, so its public_ref cannot be cited as a finding's record_ref. Returns not_available when the "
    "reference table cannot be read or the species cannot be compared with one row (no row, several rows, a charged "
    "species, or a stereo-specific row)."
)

OPTIMIZATION_CHECK = "optimization_check"

_OPTIMIZATION_CHECK_DESCRIPTION = (
    "Check one offered opt calculation. Returns n_steps and converged as stored, the RMSD in Angstrom between its "
    "input and output geometry (rmsd_angstrom, with rmsd_source saying whether it was stored or computed) and the "
    "threshold above which a change counts as large, the calculation that produced the input geometry when known "
    "(input_from), and a verdict computed by TCKDB: not_converged, large_change, already_optimized_start (very few "
    "steps and almost no change, as when the input was already optimised), ok, or unknown. For unknown, "
    "unknown_because lists what is missing; input_is_output true means the depositor declared the output "
    "itself as the input, so no RMSD was computed. A starting geometry read from the calculation's own file "
    "(input_geometry_source extracted_from_artifact) that equals the output gives an RMSD of 0; after more than two "
    "steps that is unknown with start_equals_output_after_steps, since the stored output is then likely wrong. "
    "The large-change threshold was set for species optimisations: a large change on a transition state "
    "optimisation, which starts from a guess, is not by itself a defect. A value that was never recorded is null. "
    "Only a calculation listed in offered_record_refs can be checked."
)

_INSTRUCTIONS_HEADER = "Tools in this run. Call them before you answer, then give the review with no tool call."

_INSTRUCTION_LINES = {
    GET_RECORD: (
        "- get_record: reads the stored summary of one record from offered_record_refs. Call it only for a record "
        "whose summary is missing from records."
    ),
    SEARCH_GUIDANCE: (
        "- search_guidance: searches TCKDB guidance. Search before you report on a warning or a check. List a "
        "source_key in retrieval_sources only if a search returned it."
    ),
    REFERENCE_ENTHALPY: (
        "- reference_enthalpy: TCKDB already looked up the species entries in its reference comparisons message. "
        "Before you judge any enthalpy of formation of another species entry, call it once for that entry (name any "
        "one of its offered thermo records, or the species_entry when no thermo of it is offered). When it returns "
        "ok, for each record marked comparable name the source label and difference_kj_mol (kJ/mol), and the "
        "difference in u when difference_in_u is not null; for a record that is not comparable give its reason. "
        "When it returns not_available, say nothing about a reference."
    ),
    OPTIMIZATION_CHECK: (
        "- optimization_check: TCKDB already checked the optimisations in its optimisation checks message. Before "
        "you judge the convergence or the geometry change of another opt calculation, call it once for that "
        "calculation. When it returns ok, cite verdict, n_steps, converged and rmsd_angstrom as TCKDB computed them; "
        "for a verdict of unknown, name what unknown_because lists and say nothing more about it. When it returns "
        "not_available, say nothing about that optimisation."
    ),
}

#: Most reference lookups TCKDB makes for the reviewer before its first turn; targets beyond it are left to the tool.
REFERENCE_PREFETCH_LIMIT = 6

#: Reference types the lookup accepts.
_REFERENCE_TARGET_TYPES = frozenset({"thermo", "species_entry"})

REFERENCE_PREAMBLE = (
    "Reference comparisons TCKDB already looked up, one for each species entry listed below, from a reference table "
    "the operator supplied. They are for comparison only, and TCKDB computed every number. For each record marked "
    "comparable, name the source label and difference_kj_mol (kJ/mol), and the difference in u when difference_in_u "
    "is not null. u is the uncertainty as the source states it, so a difference of 1 u is the edge of that interval, "
    "not one standard deviation. For a record that is not comparable, give its reason. Say nothing about a "
    "reference for a record that no reference comparison covers."
)

REFERENCE_NONE_AVAILABLE = (
    f"TCKDB looked up a reference enthalpy for up to {REFERENCE_PREFETCH_LIMIT} species entries of this review and none "
    "is available for them."
    " Say nothing about a reference for a record that no reference comparison covers."
)

#: Most optimisation checks TCKDB makes for the reviewer before its first turn; targets beyond it are left to the tool.
#: An ARC deposit carries one or two optimisations per species or transition state (coarse and fine), so a reaction of
#: three species and a transition state has about eight; each answer is under 600 bytes, so twelve add about 2k tokens.
OPTIMIZATION_PREFETCH_LIMIT = 12

OPTIMIZATION_PREAMBLE = (
    "Optimisation checks TCKDB already ran, one for each opt calculation listed below. TCKDB computed every value and "
    "the verdict from the stored rows. Cite verdict, n_steps, converged and rmsd_angstrom as given; do not recompute "
    "them. For a verdict of unknown, name what unknown_because lists and say nothing more about convergence or "
    "geometry change for that calculation. The large-change threshold was set for species optimisations, so a large "
    "change on a transition state optimisation is not by itself a defect. Say nothing about convergence or geometry "
    "change for an opt calculation that no check covers."
)

OPTIMIZATION_NONE_AVAILABLE = (
    f"TCKDB checked up to {OPTIMIZATION_PREFETCH_LIMIT} opt calculations of this review and no check is available for "
    "them. Say nothing about convergence or geometry change for an opt calculation that no check covers."
)

#: Looks up one pair: ``(record_type, record_ref)`` to ``(status, payload)``, status ``ok`` or ``not_available``.
ReferenceEnthalpyProvider = Callable[[str, str], tuple[str, dict[str, Any]]]

#: Checks one calculation pair the same way; the pair's type is always ``calculation``.
OptimizationCheckProvider = Callable[[str, str], tuple[str, dict[str, Any]]]


class ReferenceEnthalpyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_type: Literal["thermo", "species_entry"]
    record_ref: str = Field(min_length=1, max_length=256)


class OptimizationCheckArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_type: Literal["calculation"]
    record_ref: str = Field(min_length=1, max_length=256)


class GetRecordArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_type: str = Field(min_length=1, max_length=64)
    record_ref: str = Field(min_length=1, max_length=256)


#: Finding-category tokens; a test pins them to the review vocabulary.
FINDING_CATEGORIES = (
    "provenance",
    "units",
    "geometry",
    "kinetics",
    "thermo",
    "statmech",
    "transport",
    "transition_state_validation",
    "calculation_parameters",
    "consistency",
    "schema_gap",
)

FindingCategory = Literal[FINDING_CATEGORIES]


class SearchGuidanceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=200)
    kind: Literal["deposit_warning", "check", "threshold", "lesson"] | None = None
    category: FindingCategory | None = None


@dataclass(frozen=True)
class ToolOutcome:
    status_code: str
    content: str


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _fixed(code: str) -> ToolOutcome:
    return ToolOutcome(code, _dump({"error": code}))


def _fits(value: dict[str, Any]) -> bool:
    return len(_dump(value).encode()) <= TOOL_RESULT_MAX_BYTES


def _value_group(key: str, keys: list[str]) -> str:
    """The key a value belongs with: a unit or qualifier column (``a_units``) shares its number's group (``a``)."""
    if key.startswith("scalar_"):
        return "scalar"
    roots = [other for other in keys if other != key and key.startswith(other + "_")]
    return min(roots, key=len) if roots else key


def _truncate(payload: dict[str, Any]) -> dict[str, Any]:
    """Cut ``payload`` to the byte cap: warnings first, then values a group at a time, then findings.

    A number is dropped together with its unit and qualifier columns, never apart from them.
    """
    payload = dict(payload)
    payload["truncated"] = True
    items = list(payload.get("deposit_warnings", []))
    while items and not _fits({**payload, "deposit_warnings": items}):
        items.pop()
    if items:
        payload["deposit_warnings"] = items
    else:
        payload.pop("deposit_warnings", None)
    values = dict(payload.get("values", {}))
    keys = list(values)
    while values and not _fits({**payload, "values": values}):
        last = _value_group(next(reversed(values)), keys)
        values = {k: v for k, v in values.items() if _value_group(k, keys) != last}
    if values:
        payload["values"] = values
    else:
        payload.pop("values", None)
    items = list(payload.get("deterministic_findings", []))
    while items and not _fits({**payload, "deterministic_findings": items}):
        items.pop()
    if items:
        payload["deterministic_findings"] = items
    else:
        payload.pop("deterministic_findings", None)
    if not _fits(payload):
        payload = {k: payload[k] for k in ("record_type", "record_ref", "truncated") if k in payload}
    return payload


def _truncate_records(payload: dict[str, Any]) -> dict[str, Any]:
    """Cut ``payload['records']`` from the tail to the byte cap; the first record (the reviewed one) is kept while any is.

    The source and reference stay. When not even one record fits, the records go and the count says so.
    """
    payload = dict(payload)
    payload["truncated"] = True
    records = list(payload.get("records", []))
    already = int(payload.get("records_omitted", 0))
    total = len(records)
    while records and not _fits({**payload, "records": records, "records_omitted": already + total - len(records)}):
        records.pop()
    payload["records_omitted"] = already + total - len(records)
    if records:
        payload["records"] = records
    else:
        payload.pop("records", None)
    if not _fits(payload):
        payload = {k: payload[k] for k in ("source", "reference", "truncated", "records_omitted") if k in payload}
    return payload


def _truncate_optimization(payload: dict[str, Any]) -> dict[str, Any]:
    """Cut an optimisation check to the byte cap: the producing calculation goes first, then all but the verdict."""
    payload = dict(payload)
    payload["truncated"] = True
    payload.pop("input_from", None)
    if not _fits(payload):
        payload = {
            k: payload[k]
            for k in ("record_type", "record_ref", "verdict", "unknown_because", "n_steps", "converged", "truncated")
            if k in payload
        }
    return payload


def _cut_text(text: str) -> str:
    """The text cut at the last space within the cap (or hard when that keeps under half), marked with '...'."""
    head = text[: GUIDANCE_TEXT_MAX_CHARS - 3]
    space = head.rfind(" ")
    if space > len(head) // 2:
        head = head[:space].rstrip(",;:.")
    return head + "..."


def _guidance_item(entry: GuidanceEntry) -> dict[str, Any]:
    text = entry.text
    if len(text) > GUIDANCE_TEXT_MAX_CHARS:
        text = _cut_text(text)
    item: dict[str, Any] = {"source_key": entry.source_key, "kind": entry.kind, "title": entry.title, "text": text}
    if entry.codes:
        item["codes"] = list(entry.codes)
    if entry.fields:
        item["fields"] = dict(entry.fields)
    return item


def _guidance_payload(entries: list[GuidanceEntry]) -> tuple[dict[str, Any], bool]:
    """The entries as a result that fits the byte cap, and whether any text or entry was cut to fit."""
    items = [_guidance_item(entry) for entry in entries]
    cut = any(len(entry.text) > GUIDANCE_TEXT_MAX_CHARS for entry in entries)
    while items and not _fits({"results": items}):
        items.pop()
        cut = True
    return {"results": items}, cut


def _tool_schema(name: str) -> dict[str, Any]:
    """The OpenAI schema of one tool, by name."""
    description, properties, required = _TOOL_SCHEMA_PARTS[name]
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


_RECORD_PAIR_PROPERTIES: dict[str, Any] = {"record_type": {"type": "string"}, "record_ref": {"type": "string"}}

_TOOL_SCHEMA_PARTS: dict[str, tuple[str, dict[str, Any], list[str]]] = {
    GET_RECORD: (_GET_RECORD_DESCRIPTION, _RECORD_PAIR_PROPERTIES, ["record_type", "record_ref"]),
    SEARCH_GUIDANCE: (
        _SEARCH_GUIDANCE_DESCRIPTION,
        {
            "query": {"type": "string"},
            "kind": {"type": "string", "enum": ["deposit_warning", "check", "threshold", LESSON_KIND]},
            "category": {"type": "string", "enum": list(FINDING_CATEGORIES)},
        },
        ["query"],
    ),
    REFERENCE_ENTHALPY: (
        _REFERENCE_ENTHALPY_DESCRIPTION,
        {"record_type": {"type": "string", "enum": ["thermo", "species_entry"]}, "record_ref": {"type": "string"}},
        ["record_type", "record_ref"],
    ),
    OPTIMIZATION_CHECK: (
        _OPTIMIZATION_CHECK_DESCRIPTION,
        {"record_type": {"type": "string", "enum": ["calculation"]}, "record_ref": {"type": "string"}},
        ["record_type", "record_ref"],
    ),
}


class ToolRegistry:
    """The tools of one run, bound to the refs it offered, the summaries of its records and its guidance index."""

    def __init__(
        self,
        offered: frozenset[tuple[str, str]],
        summaries: dict[tuple[str, str], LLMRecordSummary],
        *,
        guidance: GuidanceIndex | None = None,
        guidance_seed: tuple[str, ...] = (),
        lessons: GuidanceIndex | None = None,
        reference_enthalpy: ReferenceEnthalpyProvider | None = None,
        reference_enthalpy_targets: Sequence[tuple[str, str]] = (),
        optimization_check: OptimizationCheckProvider | None = None,
        optimization_check_targets: Sequence[tuple[str, str]] = (),
    ) -> None:
        self._offered = offered
        self._summaries = summaries
        self._guidance = guidance
        self._guidance_seed = guidance_seed
        self._lessons = lessons
        self._reference_enthalpy = reference_enthalpy
        self._reference_targets = tuple(
            dict.fromkeys(
                pair for pair in reference_enthalpy_targets if pair in offered and pair[0] in _REFERENCE_TARGET_TYPES
            )
        )
        self._optimization_check = optimization_check
        self._optimization_targets = tuple(
            dict.fromkeys(pair for pair in optimization_check_targets if pair in offered and pair[0] == "calculation")
        )
        self._returned: set[str] = set()

    @property
    def returned_sources(self) -> frozenset[str]:
        """The ``source_key`` values this run delivered to the model."""
        return frozenset(self._returned)

    @property
    def _searchable(self) -> bool:
        return self._guidance is not None or self._lessons is not None

    def _offered_names(self) -> list[str]:
        """The tools this registry offers, in the order ``schemas`` and ``instructions`` list them.

        ``schemas``, ``instructions`` and ``known_name`` all read this one list.
        """
        names = [GET_RECORD]
        if self._searchable:
            names.append(SEARCH_GUIDANCE)
        if self._reference_enthalpy is not None and len(self._reference_targets) > REFERENCE_PREFETCH_LIMIT:
            names.append(REFERENCE_ENTHALPY)
        if self._optimization_check is not None and len(self._optimization_targets) > OPTIMIZATION_PREFETCH_LIMIT:
            names.append(OPTIMIZATION_CHECK)
        return names

    def instructions(self) -> str:
        """A short block naming exactly the offered tools and when to use each, for the agent loop's system message."""
        return "\n".join([_INSTRUCTIONS_HEADER, *(_INSTRUCTION_LINES[name] for name in self._offered_names())])

    def schemas(self) -> list[dict[str, Any]]:
        """The OpenAI ``tools`` list, for the tools ``_offered_names`` gives and in its order."""
        return [_tool_schema(name) for name in self._offered_names()]

    def known_name(self, name: str) -> str | None:
        """``name`` if this registry offers it, else ``None``; only this is safe to store as a name."""
        return name if name in self._offered_names() else None

    def execute(self, name: str, arguments_text: str) -> ToolOutcome:
        if name == SEARCH_GUIDANCE and self._searchable:
            return self._search_guidance(arguments_text)
        if name == REFERENCE_ENTHALPY and self._reference_enthalpy is not None:
            return self._reference(arguments_text)
        if name == OPTIMIZATION_CHECK and self._optimization_check is not None:
            return self._optimization(arguments_text)
        if name != GET_RECORD:
            return _fixed(STATUS_UNKNOWN_TOOL)
        try:
            args = GetRecordArgs.model_validate_json(arguments_text)
        except (ValidationError, ValueError):
            return _fixed(STATUS_INVALID_ARGUMENTS)
        pair = (args.record_type, args.record_ref)
        if pair not in self._offered:
            return _fixed(STATUS_REFUSED)
        summary = self._summaries.get(pair)
        if summary is None:
            return _fixed(STATUS_NOT_AVAILABLE)
        payload = compact(summary.model_dump(mode="json"))
        if _fits(payload):
            return ToolOutcome(STATUS_OK, _dump(payload))
        return ToolOutcome(STATUS_TRUNCATED, _dump(_truncate(payload)))

    def _reference(self, arguments_text: str) -> ToolOutcome:
        try:
            args = ReferenceEnthalpyArgs.model_validate_json(arguments_text)
        except (ValidationError, ValueError):
            return _fixed(STATUS_INVALID_ARGUMENTS)
        if (args.record_type, args.record_ref) not in self._offered:
            return _fixed(STATUS_REFUSED)
        provider = self._reference_enthalpy
        if provider is None:
            return _fixed(STATUS_UNKNOWN_TOOL)
        try:
            status, payload = provider(args.record_type, args.record_ref)
        except Exception:
            return _fixed(STATUS_NOT_AVAILABLE)
        if status != STATUS_OK:
            return ToolOutcome(STATUS_NOT_AVAILABLE, _dump(payload if _fits(payload) else {"error": STATUS_NOT_AVAILABLE}))
        if _fits(payload) and not payload.get("truncated"):
            return ToolOutcome(STATUS_OK, _dump(payload))
        return ToolOutcome(STATUS_TRUNCATED, _dump(_truncate_records(payload)))

    def _optimization(self, arguments_text: str) -> ToolOutcome:
        try:
            args = OptimizationCheckArgs.model_validate_json(arguments_text)
        except (ValidationError, ValueError):
            return _fixed(STATUS_INVALID_ARGUMENTS)
        if (args.record_type, args.record_ref) not in self._offered:
            return _fixed(STATUS_REFUSED)
        provider = self._optimization_check
        if provider is None:
            return _fixed(STATUS_UNKNOWN_TOOL)
        try:
            status, payload = provider(args.record_type, args.record_ref)
        except Exception:
            return _fixed(STATUS_NOT_AVAILABLE)
        if status != STATUS_OK:
            return ToolOutcome(STATUS_NOT_AVAILABLE, _dump(payload if _fits(payload) else {"error": STATUS_NOT_AVAILABLE}))
        if _fits(payload) and not payload.get("truncated"):
            return ToolOutcome(STATUS_OK, _dump(payload))
        return ToolOutcome(STATUS_TRUNCATED, _dump(_truncate_optimization(payload)))

    def _deliver(self, entries: list[GuidanceEntry]) -> ToolOutcome:
        payload, cut = _guidance_payload(entries)
        self._returned.update(item["source_key"] for item in payload["results"])
        return ToolOutcome(STATUS_TRUNCATED if cut else STATUS_OK, _dump(payload))

    def _search_guidance(self, arguments_text: str) -> ToolOutcome:
        try:
            args = SearchGuidanceArgs.model_validate_json(arguments_text)
        except (ValidationError, ValueError):
            return _fixed(STATUS_INVALID_ARGUMENTS)
        limit = GUIDANCE_RESULT_LIMIT
        lessons: list[GuidanceEntry] = []
        if self._lessons is not None and args.kind in (None, LESSON_KIND):
            lessons = self._lessons.search(
                args.query,
                limit=limit if args.kind == LESSON_KIND else LESSON_RESULT_LIMIT,
                category=args.category,
            )
        guided: list[GuidanceEntry] = []
        if self._guidance is not None and args.kind != LESSON_KIND:
            guided = self._guidance.search(
                args.query, kind=args.kind, limit=limit - len(lessons), category=args.category
            )
        return self._deliver([*lessons, *guided])

    def reference_prefetch_arguments(self) -> tuple[str, ...]:
        """The arguments text of each ``reference_enthalpy`` call TCKDB makes before the first turn.

        One per target, the first ``REFERENCE_PREFETCH_LIMIT`` of them; empty without a provider. Run each through
        ``execute`` like a model call and pass the outcomes to ``reference_message``.
        """
        if self._reference_enthalpy is None:
            return ()
        return tuple(
            _dump({"record_type": record_type, "record_ref": record_ref})
            for record_type, record_ref in self._reference_targets[:REFERENCE_PREFETCH_LIMIT]
        )

    def reference_message(self, outcomes: Sequence[ToolOutcome]) -> dict[str, str] | None:
        """The user message carrying the lookups' answers, or ``None`` when there were no lookups.

        Only ``ok`` and ``truncated`` results are shown. When none of them is, the message is the fixed
        ``REFERENCE_NONE_AVAILABLE`` sentence and carries no reason code or source label.
        """
        if not outcomes:
            return None
        answers = [o.content for o in outcomes if o.status_code in (STATUS_OK, STATUS_TRUNCATED)]
        if not answers:
            return {"role": "user", "content": REFERENCE_NONE_AVAILABLE}
        return {"role": "user", "content": "\n".join([REFERENCE_PREAMBLE, *answers])}

    def optimization_prefetch_arguments(self) -> tuple[str, ...]:
        """The arguments text of each ``optimization_check`` call TCKDB makes before the first turn.

        One per target, the first ``OPTIMIZATION_PREFETCH_LIMIT`` of them; empty without a provider. Run each through
        ``execute`` like a model call and pass the outcomes to ``optimization_message``.
        """
        if self._optimization_check is None:
            return ()
        return tuple(
            _dump({"record_type": record_type, "record_ref": record_ref})
            for record_type, record_ref in self._optimization_targets[:OPTIMIZATION_PREFETCH_LIMIT]
        )

    def optimization_message(self, outcomes: Sequence[ToolOutcome]) -> dict[str, str] | None:
        """The user message carrying the checks' answers, or ``None`` when there were no checks.

        Only ``ok`` and ``truncated`` results are shown. When none of them is, the message is the fixed
        ``OPTIMIZATION_NONE_AVAILABLE`` sentence and carries no reason code.
        """
        if not outcomes:
            return None
        answers = [o.content for o in outcomes if o.status_code in (STATUS_OK, STATUS_TRUNCATED)]
        if not answers:
            return {"role": "user", "content": OPTIMIZATION_NONE_AVAILABLE}
        return {"role": "user", "content": "\n".join([OPTIMIZATION_PREAMBLE, *answers])}

    def prefetch_guidance_message(self) -> dict[str, str] | None:
        """A user message with the guidance for the seeded warning codes, for a server that takes no tools."""
        if self._guidance is None or not self._guidance_seed:
            return None
        entries = self._guidance.entries_for_codes(self._guidance_seed, GUIDANCE_RESULT_LIMIT)
        if not entries:
            return None
        outcome = self._deliver(entries)
        return {"role": "user", "content": f"{GUIDANCE_PREAMBLE}\n{outcome.content}"}


__all__ = [
    "GET_RECORD",
    "GUIDANCE_PREAMBLE",
    "LESSON_KIND",
    "LESSON_RESULT_LIMIT",
    "OPTIMIZATION_CHECK",
    "OPTIMIZATION_NONE_AVAILABLE",
    "OPTIMIZATION_PREAMBLE",
    "OPTIMIZATION_PREFETCH_LIMIT",
    "REFERENCE_ENTHALPY",
    "REFERENCE_NONE_AVAILABLE",
    "REFERENCE_PREAMBLE",
    "REFERENCE_PREFETCH_LIMIT",
    "SEARCH_GUIDANCE",
    "TOOL_RESULT_MAX_BYTES",
    "TOOL_STATUS_CODES",
    "GetRecordArgs",
    "OptimizationCheckArgs",
    "OptimizationCheckProvider",
    "ReferenceEnthalpyArgs",
    "ReferenceEnthalpyProvider",
    "SearchGuidanceArgs",
    "ToolOutcome",
    "ToolRegistry",
]

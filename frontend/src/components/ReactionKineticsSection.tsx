import { BarrierlessMarker } from "./BarrierlessMarker"
import { RateTreatmentFact } from "./RateTreatmentFact"
import { RecordLink } from "./RecordLink"
import { calculationWords, recordWords } from "../domain/recordWords"
import type { ReactionFullCalculationEvidence, ReactionKineticsRecord, ReactionTransitionStateInFull } from "../api/reactionEntryApi"
import { formatQuantity } from "../domain/quantityFormat"
import { formatArrheniusValue } from "../domain/kineticsTable"
import { ArrheniusChart } from "./ArrheniusChart"
import { EvidenceChecklist } from "./EvidenceChecklist"
import { ProductLevelsFact } from "./ProductLevels"
import { resolveProductLevels } from "../domain/productLevels"
import { buildCalculationsByRef, buildDependencyEdgesByChildRef, deriveKineticsLevelsFallback } from "../domain/reactionKineticsLevels"
import { softwareLabel, toolReleaseLabel } from "../domain/provenanceFormat"
import { lotLabel } from "../api/scientificSchemas"
import { aUnitsWord, modelKindWord, originWord, tunnellingWord } from "../domain/kineticsWords"
import { OrderNote } from "./OrderNote"
import { RateOrientationFacts } from "./RateOrientationFacts"
import type { EquationParticipantInput } from "../domain/reactionEquation"
import { ReviewChip } from "./ReviewChip"
import { ValueSource } from "./ValueSource"
import { LiteratureCitation } from "./LiteratureCitation"
import { HardFailFlag } from "./TrustAssessment"
import { RecordNumbersContext } from "../hooks/useRecordNumbers"
import { licenceWords } from "../domain/licenceWords"
import { LicenceLabel } from "./LicenceLabel"
import { ReferenceCard } from "./ReferenceTier"
import { RecordEvidenceBlocks } from "./RecordEvidenceBlocks"
import { DepositWarningsPanel } from "./DepositWarningsPanel"
import { warningsForRecord } from "../api/depositWarningsSchema"
import type { ReactionKineticsAssessments } from "../api/reactionKineticsApi"

/** What the supplementary kinetics read gave: still loading, failed, or the answer by kinetics ref. */
export type KineticsEvidence = "loading" | "unavailable" | ReactionKineticsAssessments

function token(value: string): string {
    return value.replaceAll("_", " ")
}

// `evidence_completeness.checklist`'s keys (`backend/app/services/scientific_read/kinetics.py`'s
// own `checklist = {...}` literals) -> the mock's prose labels. A key this
// table has not been taught yet (a future addition) falls back
// to `token(key)`, the same "never block on an unrecognised value" rule
// `aUnitsWord` follows.
const EVIDENCE_LABELS: Record<string, string> = {
    has_source_calculations: "Source calculations",
    has_transition_state_entry: "Transition-state entry",
    has_ts_opt_evidence: "TS opt evidence",
    has_ts_freq_evidence: "TS freq evidence",
    has_ts_sp_evidence: "TS sp evidence",
    has_path_search_or_irc_evidence: "Path search or IRC evidence",
    has_uncertainty: "Uncertainty",
    has_geometry_validation: "Geometry validation",
    has_scf_stability: "SCF stability",
    has_reaction_path_points: "Path points (at least two)",
}

function evidenceLabel(key: string): string {
    return EVIDENCE_LABELS[key] ?? token(key)
}

function WordOrCode({ word, code }: { word: string | null; code: string }) {
    return word ?? <code className="t-preserve-case">{code}</code>
}

function formatUncertainty(u: ReactionKineticsRecord["uncertainty"]): string | null {
    const parts: string[] = []
    if (u.A_uncertainty != null) {
        const kind = u.A_uncertainty_kind
        const symbol = kind === "multiplicative" ? `×/÷ ${u.A_uncertainty}` : `± ${u.A_uncertainty}`
        parts.push(`A ${symbol}${kind ? ` (${kind})` : ""}`)
    }
    if (u.n_uncertainty != null) parts.push(`n ± ${u.n_uncertainty}`)
    if (u.Ea_uncertainty_kj_mol != null) parts.push(`Ea ± ${u.Ea_uncertainty_kj_mol} kJ/mol`)
    return parts.length ? parts.join(" · ") : null
}

/**
 * A software release without a recorded version (this record's own
 * "kinetics fit" software, Arkane, on the live sample entry) must say so,
 * not silently print just the name — mirrors `TransitionStateEntryPage.tsx`'s
 * own `softwareCellText` helper (that page's local copy, not exported;
 * duplicated here rather than reached into a page-scoped file).
 */
function softwareCellText(release: { software: string; version?: string | null } | null | undefined): string | null {
    if (!release) return null
    if (release.version === null || release.version === undefined || release.version === "") {
        return `${release.software} (version not recorded)`
    }
    return softwareLabel(release)
}

export function ReactionKineticsSection({ kinetics, participants, calculations, transitionStates, networksStatus, networkRefs, recordNumbers, evidence = "loading" }: {
    kinetics: ReactionKineticsRecord[]
    /** The entry's participants, both sides: each record's rate is written with them. */
    participants: readonly EquationParticipantInput[]
    /** Trust, reproducibility and deposit warnings for these records, from one supplementary read. */
    evidence?: KineticsEvidence
    /** The page's one "Record N" numbering, by kinetics ref; the list order when absent. */
    recordNumbers?: ReadonlyMap<string, number>
    calculations: ReactionFullCalculationEvidence[] | null | undefined
    transitionStates: ReactionTransitionStateInFull[]
    /** Whether this entry's network membership is known yet, and whether it has any — decides the empty-kinetics wording. */
    networksStatus: "loading" | "empty" | "populated"
    /** Every network that admits this entry, used only when `networksStatus === "populated"`. */
    networkRefs?: string[]
}) {
    if (kinetics.length === 0) {
        if (networksStatus === "populated" && networkRefs && networkRefs.length > 0) {
            return (
                <>
                    <p className="empty-projection">
                        No rate coefficient deposited on this entry; phenomenological k(T,P) for this system is
                        served by {networkRefs.length === 1
                            ? <a href="#network-heading">the network below</a>
                            : <>{networkRefs.length} networks, none preferred over another:{" "}
                                {networkRefs.map((ref, index) => (
                                    <span key={ref}>{index > 0 && ", "}<a href="#network-heading">{`Network ${index + 1}`}</a></span>
                                ))}</>}.
                    </p>
                    <p className="note">
                        A network-only reaction never renders channel kinetics as if they were this entry's own —
                        see the Pressure-dependent network section below for what the network itself serves.
                    </p>
                </>
            )
        }
        return <p className="empty-projection">No rate coefficient has been deposited for this reaction entry.</p>
    }

    const calculationsByRef = buildCalculationsByRef(calculations)
    const dependencyEdgesByChildRef = buildDependencyEdgesByChildRef(transitionStates)
    const numbers = recordNumbers ?? new Map(kinetics.map((record, index) => [record.kinetics_ref, index + 1] as const))

    return (
        <>
            <OrderNote order="Listed approved first, then newest deposited first." />
            <RecordNumbersContext.Provider value={numbers}>
            <div className="kinetics-record-list">
                {kinetics.map((record) => (
                    <KineticsRecordCard
                        key={record.kinetics_ref}
                        record={record}
                        position={numbers.get(record.kinetics_ref) ?? 1}
                        participants={participants}
                        calculationsByRef={calculationsByRef}
                        dependencyEdgesByChildRef={dependencyEdgesByChildRef}
                        evidence={evidence}
                    />
                ))}
            </div>
            </RecordNumbersContext.Provider>
            {/* One combined Arrhenius plot (one panel per A_units ORDER
                FAMILY -- unimolecular/bimolecular/termolecular, so e.g. a
                cm3_mol_s record and an m3_mol_s record share one panel and
                one unit selector; only a genuine dimensional difference,
                like per_s beside cm3_mol_s, still gets two panels)
                spanning every deposited kinetics record, ABOVE its own k(T)
                table equivalent -- both after the per-record cards. A PLOG/
                Chebyshev/falloff/third-body record is listed there by ref
                and reason, never plotted. */}
            <ArrheniusChart kinetics={kinetics} recordNumbers={numbers} />
            {typeof evidence === "object" && (
                <DepositWarningsPanel
                    warnings={{ record_warnings: [], deposit_warnings: evidence.depositWarnings.deposit_warnings }}
                    variant="subsection"
                    headingId="kinetics-deposit-warnings"
                />
            )}
        </>
    )
}

function KineticsRecordCard({ record, position, participants, calculationsByRef, dependencyEdgesByChildRef, evidence }: {
    record: ReactionKineticsRecord
    participants: readonly EquationParticipantInput[]
    evidence: KineticsEvidence
    position: number
    calculationsByRef: ReturnType<typeof buildCalculationsByRef>
    dependencyEdgesByChildRef: ReturnType<typeof buildDependencyEdgesByChildRef>
}) {
    return (
        <div className="card" id={`kinetics-${record.kinetics_ref}`}>
            <h3 className="t-heading-2">{recordWords(position)}{record.barrierless && <BarrierlessMarker />}</h3>
            {record.license && licenceWords(record.license.identifier) && <p className="note"><LicenceLabel license={record.license} /></p>}
            <KineticsRecordBody
                record={record}
                participants={participants}
                calculationsByRef={calculationsByRef}
                dependencyEdgesByChildRef={dependencyEdgesByChildRef}
                evidence={evidence}
            />
        </div>
    )
}

/**
 * A reference-tier kinetics record (`reference_records` of the kinetics list), in the reference block's own card. It has
 * no review status, trust or deposit warnings, no link to the calculations of the entry it sits beside, and no place in
 * the chart or the numbering of the scientific records.
 */
export function ReferenceKineticsCard({ record, position, participants }: {
    record: ReactionKineticsRecord & { reported_as: string; evidence_basis: string }
    position: number
    participants: readonly EquationParticipantInput[]
}) {
    return (
        <ReferenceCard id={`kinetics-reported-${record.kinetics_ref}`} heading={`Reported kinetics value ${position}`} marker={record.barrierless ? <BarrierlessMarker /> : undefined} facts={record} license={record.license}>
            <KineticsRecordBody
                record={record}
                participants={participants}
                calculationsByRef={buildCalculationsByRef(null)}
                dependencyEdgesByChildRef={buildDependencyEdgesByChildRef([])}
                evidence="loading"
                reference
            />
        </ReferenceCard>
    )
}

function KineticsRecordBody({ record, participants, calculationsByRef, dependencyEdgesByChildRef, evidence, reference = false }: {
    record: ReactionKineticsRecord
    participants: readonly EquationParticipantInput[]
    evidence: KineticsEvidence
    calculationsByRef: ReturnType<typeof buildCalculationsByRef>
    dependencyEdgesByChildRef: ReturnType<typeof buildDependencyEdgesByChildRef>
    reference?: boolean
}) {
    // `resolveProductLevels`'s own fallback path expects `source_calculations[]`
    // rows, a shape kinetics records do not carry — so when the server's
    // own `levels` is absent this record uses ITS OWN fallback
    // (`deriveKineticsLevelsFallback`, the dependency-edge walk) rather than the generic
    // `source_calculations` derivation. When `levels` IS present, `resolveProductLevels` is still
    // the one normaliser used everywhere else in the app (missing
    // sub-fields -> `null`, never `undefined`), so it stays the single
    // source of truth for "trust the server's own answer as-is".
    const { levels: resolvedLevels, energyFallbackNote } = record.levels
        ? { levels: resolveProductLevels(record.levels, undefined), energyFallbackNote: null }
        : deriveKineticsLevelsFallback(record.provenance, calculationsByRef, dependencyEdgesByChildRef)

    const uncertaintyText = formatUncertainty(record.uncertainty)
    const evidenceRows = Object.entries(record.evidence_completeness.checklist).map(([key, passed]) => ({
        label: evidenceLabel(key),
        value: passed ? "present" : "absent",
        tone: passed ? ("pill" as const) : ("pill-muted" as const),
    }))

    const tRange = record.temperature_coverage?.record_min_k != null && record.temperature_coverage?.record_max_k != null
        ? `${formatQuantity("thermo_temperature_k", record.temperature_coverage.record_min_k)?.value}–${formatQuantity("thermo_temperature_k", record.temperature_coverage.record_max_k)?.value} K`
        : null

    const unitLabel = aUnitsWord(record.parameters.A_units)
    const recordAnchor = `#kinetics-${record.kinetics_ref}`
    const sourceLevels = [
        { role: "geometry", label: resolvedLevels.geometry ? lotLabel(resolvedLevels.geometry) : "", level: resolvedLevels.geometry ?? undefined },
        { role: "frequency", label: resolvedLevels.frequency ? lotLabel(resolvedLevels.frequency) : "", level: resolvedLevels.frequency ?? undefined },
        { role: "energy", label: resolvedLevels.energy ? lotLabel(resolvedLevels.energy) : "", level: resolvedLevels.energy ?? undefined },
    ]
    const sourceProgram = softwareCellText(record.provenance.primary_software)

    // The SP row is the one that can name a calculation not among this
    // page's own `calculations[]` (a resolver disagreement)
    // — still a REAL, resolvable calc ref in the archive either way,
    // so it stays a link the same as opt/freq above it; `spNote` carries
    // the honesty caveat about where the row's ref came from when it
    // genuinely isn't part of this reaction's own TS graph.
    const spKnown = record.provenance.ts_sp_calculation_ref
        ? calculationsByRef.has(record.provenance.ts_sp_calculation_ref)
        : true
    const spNote = !reference && record.provenance.ts_sp_calculation_ref && !spKnown
        ? "not among the calculations this reaction entry's transition-state graph itself lists"
        : null

    return (
        <>
            <dl className="kv-list">
                <RateOrientationFacts statement={record} participants={participants} />
                <div><dt>Model kind</dt><dd><WordOrCode word={modelKindWord(record.model_kind)} code={record.model_kind} /></dd></div>
                <RateTreatmentFact record={record} />
                <div><dt>Origin</dt><dd><WordOrCode word={originWord(record.scientific_origin)} code={record.scientific_origin} /></dd></div>
                {!reference && <div><dt>Review</dt><dd><ReviewChip status={record.review.status} explain={false} restsOn={record.review.rests_on} /> <HardFailFlag trust={typeof evidence === "object" ? evidence.byKineticsRef.get(record.kinetics_ref)?.trust : null} /></dd></div>}
                {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                {record.parameters.A != null && (
                    <div><dt className="t-preserve-case">A</dt><dd><code className="data">{formatArrheniusValue(record.parameters.A)} {unitLabel}</code></dd></div>
                )}
                {record.parameters.n != null && (
                    <div><dt className="t-preserve-case">n</dt><dd><code className="data">{formatArrheniusValue(record.parameters.n)}</code></dd></div>
                )}
                {record.parameters.T0_k != null && record.parameters.T0_k !== 1 && (
                    // k = A (T/T0)^n exp(-Ea/RT): A means nothing without the T0 it was fitted at.
                    <div><dt className="t-preserve-case">T0</dt><dd><code className="data">{formatArrheniusValue(record.parameters.T0_k)} K</code></dd></div>
                )}
                {record.parameters.Ea_kj_mol != null && (
                    <div><dt className="t-preserve-case">Ea</dt><dd><code className="data">{formatArrheniusValue(record.parameters.Ea_kj_mol)} kJ/mol</code></dd></div>
                )}
                {tRange && <div><dt>Fitted T range</dt><dd><code className="data">{tRange}</code></dd></div>}
                {uncertaintyText && <div><dt>Uncertainty</dt><dd>{uncertaintyText}</dd></div>}
                {record.tunneling_model && <div><dt>Tunnelling model</dt><dd><WordOrCode word={tunnellingWord(record.tunneling_model)} code={record.tunneling_model} /></dd></div>}
                <div><dt>Third body</dt><dd>{record.is_third_body ? "yes" : "no"}</dd></div>
            </dl>

            {/* A SEPARATE `<dl>`, not appended to the facts list above --
                In one shared grid, the auto-flow
                column count let Geometry/Frequencies/Energy split across a
                row boundary with "Software" interleaved into the same row
                as one of them. Each `<dl>` here is its own independent
                grid, so a group can never spill into an unrelated one. */}
            <p className="kinetics-record-source">
                <ValueSource
                    source={{ recordType: "kinetics", ref: record.kinetics_ref, to: reference ? undefined : recordAnchor }}
                    own
                    levels={sourceLevels}
                    programs={sourceProgram ? [sourceProgram] : []}
                />
            </p>

            <dl className="kv-list reaction-product-levels">
                <ProductLevelsFact levels={resolvedLevels} />
            </dl>
            {energyFallbackNote && <p className="note">{energyFallbackNote}</p>}

            <dl className="kv-list">
                {record.provenance.primary_software && (
                    <div><dt>Software</dt><dd>{softwareCellText(record.provenance.primary_software)}</dd></div>
                )}
                {record.provenance.workflow_tool_release && (
                    <div><dt>Workflow tool</dt><dd>{toolReleaseLabel(record.provenance.workflow_tool_release)}</dd></div>
                )}
                {record.provenance.software_release && (
                    <div><dt>Fit software</dt><dd>{softwareCellText(record.provenance.software_release) ?? "not recorded"}</dd></div>
                )}
                <div><dt>Literature</dt><dd>{record.provenance.literature ? <LiteratureCitation literature={record.provenance.literature} /> : <span className="record-identity-absent-inline">not recorded</span>}</dd></div>
            </dl>

            {!reference && (
                <EvidenceChecklist
                    heading={`Evidence completeness — ${record.evidence_completeness.score} of ${record.evidence_completeness.max}`}
                    rows={evidenceRows}
                    note={record.barrierless ? "Transition-state checks do not apply to a rate with no saddle point." : undefined}
                />
            )}

            {record.provenance.network_kinetics_ref && (
                <p className="note">
                    Bridged to pressure-dependent network kinetics.
                </p>
            )}

            {record.barrierless && <p className="note">No transition-state calculations: this rate has no saddle point.</p>}

            {(!record.barrierless || record.provenance.transition_state_entry_ref) && (
                <dl className="kv-list kinetics-own-links">
                    {/* A rate with no saddle point has no transition-state calculation to be missing. */}
                    {!record.barrierless && (
                        <>
                            <div>
                                <dt>TS opt calculation (kinetics' own link)</dt>
                                <dd>
                                    {record.provenance.ts_opt_calculation_ref
                                        ? <RecordLink kind="calculation" to={`/calculations/${record.provenance.ts_opt_calculation_ref}`} label={calculationWords("opt")} />
                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                </dd>
                            </div>
                            <div>
                                <dt>TS freq calculation (kinetics' own link)</dt>
                                <dd>
                                    {record.provenance.ts_freq_calculation_ref
                                        ? <RecordLink kind="calculation" to={`/calculations/${record.provenance.ts_freq_calculation_ref}`} label={calculationWords("freq")} />
                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                </dd>
                            </div>
                            <div>
                                <dt>TS sp calculation (kinetics' own link)</dt>
                                <dd>
                                    {record.provenance.ts_sp_calculation_ref
                                        ? <RecordLink kind="calculation" to={`/calculations/${record.provenance.ts_sp_calculation_ref}`} label={calculationWords("sp")} />
                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                    {spNote && <div className="note">({spNote})</div>}
                                </dd>
                            </div>
                        </>
                    )}
                    {record.provenance.transition_state_entry_ref && (
                        <div>
                            <dt>Transition-state entry used</dt>
                            <dd><RecordLink kind="transition-state" to={`/transition-state-entries/${record.provenance.transition_state_entry_ref}`} label="Transition state" /></dd>
                        </div>
                    )}
                </dl>
            )}

            {!reference && <KineticsRecordEvidence record={record} evidence={evidence} />}
        </>
    )
}

/**
 * Trust, reproducibility and deposit warnings for one kinetics record, from the supplementary read. When that read failed,
 * or did not return this record, one line says so; nothing is borrowed from another record.
 */
function KineticsRecordEvidence({ record, evidence }: { record: ReactionKineticsRecord; evidence: KineticsEvidence }) {
    if (evidence === "loading") return <p className="note" role="status">Loading trust and deposit warnings.</p>
    if (evidence === "unavailable") {
        return <p className="note">Trust, reproducibility and deposit warnings could not be loaded for this record.</p>
    }
    const own = evidence.byKineticsRef.get(record.kinetics_ref)
    if (!own) return <p className="note">Trust, reproducibility and deposit warnings were not returned for this record.</p>
    return (
        <RecordEvidenceBlocks
            trust={own.trust}
            assessments={own.assessments}
            warnings={warningsForRecord(evidence.depositWarnings, record.kinetics_ref)}
            idBase={record.kinetics_ref}
            noun="kinetics record"
            recordRef={record.kinetics_ref}
            showReviewStatus={false}
        />
    )
}

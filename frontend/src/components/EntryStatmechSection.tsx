import { RestsOnLabel } from "./RestsOnLabel"
import { publicPointGroup } from "../domain/publicText"
import { RecordLink } from "./RecordLink"
import { RefsDisclosure } from "./RefsDisclosure"
import { supersessionRefs } from "../domain/supersession"
import { calculationWords, conformerGroupWords, recordWords } from "../domain/recordWords"
import type { ReactNode } from "react"
import { createContext, useContext, useEffect } from "react"
import { RecordNumbersProvider } from "./RecordNumbers"
import { numberedWords, recordOwnerName } from "../domain/recordNumbers"
import { useRecordNumbers } from "../hooks/useRecordNumbers"
import { Link } from "react-router-dom"
import "../conformer-group.css"
import "../entry-science.css"
import {
    loadEntryStatmechReference,
    loadEntryStatmechSection,
    loadStatmechDepositWarnings,
    readStatmechSectionField,
    type StatmechListResponse,
    type StatmechRecord,
    type StatmechSectionToken,
} from "../api/statmechApi"
import type { ConformerProjection } from "../api/speciesEntryApi"
import { conformerLabel, partitionByConformerLink, statmechConformerGroupRefs } from "../domain/conformerEvidence"
import { groupByFingerprint, statmechRecordFingerprint } from "../domain/identicalRecordGroups"
import { frequencyScaleFactorPath } from "../domain/methodsLinks"
import {
    allProductLevelsAgree,
    anyNotation,
    resolveProductLevels,
    type ProductLevels,
} from "../domain/productLevels"
import { softwareLabel, toolReleaseLabel } from "../domain/provenanceFormat"
import { formatQuantity } from "../domain/quantityFormat"
import { deriveStatmechConformer } from "../domain/statmechConformerDerivation"
import { useEntryListSection, type EntryListSectionState } from "../hooks/useEntryListSection"
import { useEntryStatmech } from "../hooks/useEntryStatmech"
import { everyOrThisPage } from "../domain/paging"
import { ListPager } from "./ListPager"
import { hasReferenceNotShown, referenceTierOf, type ListMeta } from "../api/listEnvelope"
import type { PageRequest } from "../domain/paging"
import { ConformerAttributionGroups } from "./ConformerAttributionGroups"
import { Disclosure } from "./Disclosure"
import { LazyRowBody } from "./LazyRowBody"
import { LevelLabel } from "./LevelLabel"
import { ReferenceCard, ReferenceTier } from "./ReferenceTier"
import { SectionHeading } from "./PageSections"
import { HardFailFlag } from "./TrustAssessment"
import { RecordEvidenceBlocks } from "./RecordEvidenceBlocks"
import { DepositWideWarnings } from "./RecordWarningsOnRequest"
import { SettingsBehindValue, SettingsLegend } from "./EffectiveSettings"
import { ProductLevelsFact, ProductLevelsTableCells, ProductLevelsTableHead } from "./ProductLevels"
import { QuantityValue } from "./QuantityValue"
import { RecordStatus } from "./RecordStatus"
import { SectionErrorBoundary } from "./SectionErrorBoundary"
import { SourceCalculationsTable } from "./SourceCalculationsTable"
import { TorsionsTable } from "./StatmechTorsionsTable"
import { SupersessionNotice } from "./SupersessionNotice"
import { TableScroll } from "./TableScroll"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"
import { LicenceLabel } from "./LicenceLabel"
import { LicenceNoticesFor } from "./LicenceNotices"

/**
 * A record's own geometry/frequency/energy levels of theory: the server's
 * additive `levels` field when present, else derived from this record's
 * own `source_calculations[]` roles (`domain/productLevels.ts`) once that
 * entry-scoped include has resolved. `source_calculations` is fetched
 * eagerly for the whole entry (see `StatmechList`'s own effect) — while it
 * is still in flight, this returns `"loading"`, matching
 * `DerivedConformerNote`'s own status handling for the same shared fetch.
 */
function statmechRecordProductLevels(
    record: StatmechRecord,
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>,
): ProductLevels | "loading" | "error" {
    if (record.levels) return resolveProductLevels(record.levels, null)
    if (sourceCalcsState.status === "idle" || sourceCalcsState.status === "loading") return "loading"
    if (sourceCalcsState.status === "error") return "error"
    return resolveProductLevels(null, sourceCalcsState.dataByRef.get(record.statmech.statmech_ref))
}

// ---------------------------------------------------------------------------
// Same entry-scoped-LIST shape as `EntryThermoSection.tsx`, but statmech has
// six real include-gated sections (`source_calculations`/`torsions`/
// `electronic_levels`/`frequencies`/`conformers`/`review`, token `review`
// gating field `review_history`) — see `api/statmechApi.ts` for the
// measured mapping and the live proof the gate is real at the list level.
//
// Each on-demand section below is fetched ONCE PER TOKEN, shared across
// every record on the entry (`useEntryListSection`'s whole point) — opening
// any one record's "Torsions" disclosure loads torsions for every record on
// this entry in one request, because `include=torsions` is a request-time
// choice on the LIST endpoint, not an address for one record. Each
// record's own row still reads only its own key from the resulting map, and
// a record whose own `available_sections.has_torsions` is false is never
// silently painted with another record's data.
// ---------------------------------------------------------------------------

const statusLabel = (status: string) => status.replaceAll("_", " ")
const isoDate = (value?: string | null) => (value ? value.slice(0, 10) : "not recorded")
const boolLabel = (value: boolean | null | undefined) => (value === null || value === undefined ? "not recorded" : value ? "Yes" : "No")

function reviewSummaryText(summary: StatmechListResponse["review_summary"]) {
    const parts: string[] = []
    if (summary.approved) parts.push(`${summary.approved} approved`)
    if (summary.under_review) parts.push(`${summary.under_review} under review`)
    if (summary.not_reviewed) parts.push(`${summary.not_reviewed} not reviewed`)
    if (summary.deprecated) parts.push(`${summary.deprecated} deprecated`)
    if (summary.rejected) parts.push(`${summary.rejected} rejected`)
    return parts.length > 0 ? parts.join(" · ") : "no records"
}

/** The reference-tier statmech records, in a block of their own below the scientific records. */
export function StatmechReferenceTier({ entryRef, response }: { entryRef: string; response: StatmechListResponse }) {
    return (
        <ReferenceTier
            section="statmech"
            label="Reference statmech records"
            tier={referenceTierOf(response)}
            listRef={entryRef}
            load={loadEntryStatmechReference}
            itemsOf={(page) => page.reference_records ?? []}
            noun="reported statmech value"
        >
            {(items, offset) => items.map((item, index) => (
                <ReferenceCard key={item.statmech.statmech_ref} id={`statmech-reported-${item.statmech.statmech_ref}`} heading={`Reported statmech value ${offset + index + 1}`} facts={item} license={item.statmech.license}>
                    <StatmechReferenceBody record={item} />
                </ReferenceCard>
            ))}
        </ReferenceTier>
    )
}

export function EntryStatmechSection({ entryRef, conformer, conformers }: {
    entryRef: string
    conformer?: ConformerProjection | null
    conformers?: ConformerProjection[]
}) {
    const { state, listKey, meta, goTo, linkedNote } = useEntryStatmech(entryRef)
    if (state.status === "ready") {
        return (
            <SectionErrorBoundary
                fallback={(
                    <section className="ledger-section" aria-labelledby="statmech-heading">
                        <SectionHeading id="statmech-heading">Statistical mechanics</SectionHeading>
                        <p className="empty-projection" role="alert">
                            This section could not be displayed. The rest of this entry is unaffected.
                        </p>
                    </section>
                )}
            >
                <StatmechList entryRef={entryRef} listKey={listKey} meta={meta} onPage={goTo} linkedNote={linkedNote} response={state.record} conformer={conformer} conformers={conformers ?? []} />
            </SectionErrorBoundary>
        )
    }
    return (
        <RecordStatus
            state={state}
            ref={entryRef}
            kind="statistical mechanics"
            loadingDetail="Retrieving the deposited statistical-mechanics records for this entry."
        />
    )
}

// The `calculation_settings` include for the whole entry, fetched once (like `source_calculations`) and read by each
// record's own body, so it does not travel through the five components between the list and the body.
const SettingsStateContext = createContext<EntryListSectionState<StatmechRecord["calculation_settings"]>>({ status: "idle" })

function useStatmechSection<T>(entryRef: string, token: StatmechSectionToken) {
    return useEntryListSection<StatmechRecord, T, StatmechSectionToken>(
        entryRef,
        token,
        (ref, tok, signal) => loadEntryStatmechSection(ref, tok, signal),
        (record) => record.statmech.statmech_ref,
        (record) => readStatmechSectionField<T>(record, token),
    )
}

function StatmechList({ entryRef, listKey, meta, onPage, linkedNote, response, conformer, conformers }: {
    entryRef: string
    linkedNote: string | null
    /** Names the page on screen: the on-demand section hooks below key on it, so their data is never read across pages. */
    listKey: string
    meta: ListMeta | null
    onPage: (request: PageRequest) => void
    response: StatmechListResponse
    conformer?: ConformerProjection | null
    conformers: ConformerProjection[]
}) {
    const { records, review_summary: reviewSummary, pagination } = response

    const [sourceCalcsState, openSourceCalcs] = useStatmechSection<StatmechRecord["source_calculations"]>(listKey, "source_calculations")
    const [torsionsState, openTorsions] = useStatmechSection<StatmechRecord["torsions"]>(listKey, "torsions")
    const [electronicLevelsState, openElectronicLevels] = useStatmechSection<StatmechRecord["electronic_levels"]>(listKey, "electronic_levels")
    const [frequenciesState, openFrequencies] = useStatmechSection<StatmechRecord["frequencies"]>(listKey, "frequencies")
    const [conformersState, openConformers] = useStatmechSection<StatmechRecord["conformers"]>(listKey, "conformers")
    const [reviewState, openReview] = useStatmechSection<StatmechRecord["review_history"]>(listKey, "review")
    const [settingsState, openSettings] = useStatmechSection<StatmechRecord["calculation_settings"]>(listKey, "calculation_settings")

    // Unlike the six disclosures below (opened only when a reader expands
    // them), a selected conformer needs this same `conformers` include
    // token up front -- it is the ONE real (not inferred) conformer link
    // this API exposes today, per `domain/conformerEvidence.ts`.
    useEffect(() => {
        if (conformer) openConformers()
    }, [conformer, openConformers])

    // `source_calculations` is fetched eagerly too (not only when the
    // "Source calculations" disclosure is opened) -- every record card now
    // derives its own conformer from this data
    // (`domain/statmechConformerDerivation.ts`), which the card shows by
    // default, not behind a click. One request, shared across every record
    // on the entry, the same tradeoff the `conformers` effect above already
    // makes.
    useEffect(() => {
        openSourceCalcs()
    }, [openSourceCalcs])

    // Frequencies are eager, for the same reason `source_calculations` is:
    // the vibrational-frequency evidence is the CONTENT of a
    // statmech record, not an optional extra. `FrequenciesBlock`
    // (on each card, below) renders this by default, gated per-record
    // by that record's own `available_sections.has_frequencies` -- never a
    // separate global disclosure a reader has to find and open first.
    useEffect(() => {
        openFrequencies()
    }, [openFrequencies])

    // The settings behind each record's geometry, frequency and energy levels qualify the record's numbers, so they
    // are fetched up front too, once for every record on the page.
    useEffect(() => {
        openSettings()
    }, [openSettings])

    return (
        <RecordNumbersProvider refs={records.map((record) => record.statmech.statmech_ref)} offset={pagination.offset}>
        <SettingsStateContext.Provider value={settingsState}>
            <DepositWideWarnings headingId="statmech-deposit-warnings">
            <section className="ledger-section" aria-labelledby="statmech-heading">
                <LicenceNoticesFor response={response} />
                <div className="ledger-heading">
                    <p className="eyebrow">Deposited evidence</p>
                    <SectionHeading id="statmech-heading">Statistical mechanics</SectionHeading>
                    <p>
                        {everyOrThisPage(pagination, "statmech record")}, each shown independently. Multiple
                        deposits are never merged, averaged, or reduced to one preferred value on this page.
                    </p>
                </div>
                <p className="note records-note">
                    {pagination.total} record{pagination.total === 1 ? "" : "s"}
                    {" · review: "}{reviewSummaryText(reviewSummary)}
                </p>
                {meta && !(pagination.total === 0 && hasReferenceNotShown(response)) && <ListPager meta={meta} noun="statistical-mechanics record" onPage={onPage} note={linkedNote} label="Statistical-mechanics records paging" />}
                {records.length === 0 ? (
                    <p className="empty-projection">{hasReferenceNotShown(response) ? "No TCKDB scientific statistical-mechanics records for this entry." : "No statistical-mechanics records are deposited for this entry."}</p>
                ) : conformer ? (
                    <ConformerScopedStatmechRecords
                        conformer={conformer}
                        conformers={conformers}
                        records={records}
                        conformersState={conformersState}
                        sourceCalcsState={sourceCalcsState}
                        frequenciesState={frequenciesState}
                    />
                ) : (
                    renderStatmechRecords(records, conformers, sourceCalcsState, frequenciesState)
                )}
                {settingsState.status === "ready" && [...settingsState.dataByRef.values()].some((block) => (block?.length ?? 0) > 0) && (
                    <SettingsLegend perLevel />
                )}
            </section>
            </DepositWideWarnings>

            <StatmechLazySection
                heading="Source calculations"
                records={records}
                available={records.some((record) => record.available_sections.has_source_calculations)}
                notAvailableText="No source calculations are recorded for any statmech record on this entry."
                state={sourceCalcsState}
                onOpen={openSourceCalcs}
                rowState={(record, data) => arrayRowState(record.available_sections.has_source_calculations, data)}
            >
                {(record, rows) => <SourceCalculationsTable rows={rows} ownerRef={record.statmech.statmech_ref} />}
            </StatmechLazySection>

            <StatmechLazySection
                heading="Torsions"
                records={records}
                available={records.some((record) => record.available_sections.has_torsions)}
                notAvailableText="No torsions are recorded for any statmech record on this entry."
                state={torsionsState}
                onOpen={openTorsions}
                rowState={(record, data) => arrayRowState(record.available_sections.has_torsions, data)}
            >
                {(_record, rows) => <TorsionsTable rows={rows} />}
            </StatmechLazySection>

            <StatmechLazySection
                heading="Electronic levels"
                records={records}
                available={records.some((record) => record.available_sections.has_electronic_levels)}
                notAvailableText="No electronic levels are recorded for any statmech record on this entry."
                state={electronicLevelsState}
                onOpen={openElectronicLevels}
                rowState={(record, data) => arrayRowState(record.available_sections.has_electronic_levels, data)}
            >
                {(_record, rows) => (rows && rows.length > 0 ? (
                    <TableScroll label="Electronic levels" className="table-scroll--compact">
                        <table className="data-table" aria-label="Electronic levels">
                            {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                            <thead><tr><th scope="col">Level</th><th className="t-preserve-case" scope="col">Energy (cm⁻¹)</th><th scope="col">Degeneracy</th></tr></thead>
                            <tbody>
                                {rows.map((row) => (
                                    <tr key={`level-${row.level_index}`}>
                                        <td className="num" data-label="Level">{row.level_index}</td>
                                        <td className="num" data-label="Energy (cm⁻¹)">{row.energy_cm1}</td>
                                        <td className="num" data-label="Degeneracy">{row.degeneracy}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </TableScroll>
                ) : <p className="empty-projection">The archive returned no electronic-level rows.</p>)}
            </StatmechLazySection>

            <ConformerAndReviewSection
                records={records}
                conformersState={conformersState}
                reviewState={reviewState}
                onOpen={() => { openConformers(); openReview() }}
                conformers={conformers}
            />

            <StatmechReferenceTier entryRef={entryRef} response={response} />
        </SettingsStateContext.Provider>
        </RecordNumbersProvider>
    )
}

/** A reference-tier statmech record's own stated facts: no trust, review or deposit-warnings block, and no lazy sections. */
function StatmechReferenceBody({ record }: { record: StatmechRecord }) {
    const core = record.statmech
    return (
        <>
            {record.supersession && <SupersessionNotice kind="statmech" supersession={record.supersession} />}
            <dl className="kv-list">
                <div>
                    <dt>Statmech treatment</dt>
                    <dd>{core.statmech_treatment ? <span className="value-pill">{statusLabel(core.statmech_treatment)}</span> : "not recorded"}</dd>
                </div>
                <div>
                    <dt>Rigid-rotor kind</dt>
                    <dd>{core.rigid_rotor_kind ? <span className="value-pill">{statusLabel(core.rigid_rotor_kind)}</span> : "not recorded"}</dd>
                </div>
                <div><dt>Point group</dt><dd>{core.point_group ? (publicPointGroup(core.point_group) ?? "not shown") : "not recorded"}</dd></div>
                <div><dt>External symmetry</dt><dd>{core.external_symmetry ?? "not recorded"}</dd></div>
                <div><dt>Linear molecule</dt><dd>{boolLabel(core.is_linear)}</dd></div>
                <div><dt>Optical isomers</dt><dd>{core.optical_isomers ?? "not recorded"}</dd></div>
                <div><dt>Deposited</dt><dd>{isoDate(core.created_at)}</dd></div>
            </dl>
            <SubjectLine record={record} />
            <dl className="kv-list">
                <div><dt>Source calculations</dt><dd>{record.evidence_summary.source_calculation_count}</dd></div>
                <div>
                    <dt>Has opt / freq / sp</dt>
                    <dd>
                        {boolLabel(record.evidence_summary.has_opt_calculation)} / {boolLabel(record.evidence_summary.has_freq_calculation)}
                        {" / "}{boolLabel(record.evidence_summary.has_sp_calculation)}
                    </dd>
                </div>
            </dl>
            <p className="note">
                Record software:{" "}
                {softwareLabel(record.software_release) ?? "not recorded"}
                {" · "}Workflow:{" "}
                {toolReleaseLabel(record.workflow_tool_release) ?? "not recorded"}
            </p>
        </>
    )
}

function statmechRecordFallback() {
    return (
        <article className="science-record card" role="alert">
            <p className="empty-projection">
                A statmech record could not be
                displayed. Other records on this page are unaffected.
            </p>
        </article>
    )
}

function renderStatmechRecord(
    record: StatmechRecord,
    conformers: ConformerProjection[],
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>,
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>,
) {
    return (
        <SectionErrorBoundary key={record.statmech.statmech_ref} fallback={statmechRecordFallback()}>
            <StatmechRecordCard record={record} conformers={conformers} sourceCalcsState={sourceCalcsState} frequenciesState={frequenciesState} />
        </SectionErrorBoundary>
    )
}

/**
 * Renders a WHOLE bucket of records at once, grouping it -- LOCALLY, per
 * call -- by scientific content (`groupByFingerprint`/
 * `statmechRecordFingerprint`) rather than mapping one record to one card.
 * Mirrors `EntryThermoSection.tsx`'s `makeThermoGroupedRenderer`: grouping
 * happens per bucket (once for the flat no-conformer-selected list, once
 * per `ConformerAttributionGroups` bucket) so a record traced to a
 * different conformer is never folded into another bucket's
 * identical-values card just because the two report the same numbers.
 */
function renderStatmechRecords(
    records: StatmechRecord[],
    conformers: ConformerProjection[],
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>,
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>,
): ReactNode {
    return groupByFingerprint(records, statmechRecordFingerprint).map((group) => {
        if (group.records.length === 1) {
            return renderStatmechRecord(group.records[0], conformers, sourceCalcsState, frequenciesState)
        }
        const representative = group.records[0]
        return (
            <SectionErrorBoundary key={representative.statmech.statmech_ref} fallback={statmechRecordFallback()}>
                <IdenticalStatmechRecordsCard
                    records={group.records}
                    conformers={conformers}
                    sourceCalcsState={sourceCalcsState}
                    frequenciesState={frequenciesState}
                />
            </SectionErrorBoundary>
        )
    })
}

/**
 * Statmech's REAL conformer link (`include=conformers`, see
 * `domain/conformerEvidence.ts`) has to be fetched before it can be used to
 * partition anything -- but a failed or in-flight refetch of that ONE
 * optional include token must never delete records the list already has in
 * hand. While non-ready, this renders the flat, ungrouped record list
 * (identical to having no conformer selected) with a short status line
 * above it -- never zero records for a count line that says otherwise.
 */
function ConformerScopedStatmechRecords({ conformer, conformers, records, conformersState, sourceCalcsState, frequenciesState }: {
    conformer: ConformerProjection
    conformers: ConformerProjection[]
    records: StatmechRecord[]
    conformersState: EntryListSectionState<StatmechRecord["conformers"]>
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>
}) {
    if (conformersState.status !== "ready") {
        return (
            <>
                <p className="note" role="status">
                    {conformersState.status === "error"
                        ? `${conformersState.message} Showing every record on this page, ungrouped, until the conformer link resolves.`
                        : "Resolving conformer links… showing every record on this page, ungrouped, in the meantime."}
                </p>
                {renderStatmechRecords(records, conformers, sourceCalcsState, frequenciesState)}
            </>
        )
    }
    return (
        <ConformerAttributionGroups
            attribution={partitionByConformerLink(
                records,
                conformers,
                conformer.conformer_group.conformer_group_ref,
                (record) => statmechConformerGroupRefs(conformersState.dataByRef.get(record.statmech.statmech_ref)),
            )}
            selectedLabel={conformerLabel(conformer)}
            renderRecords={(bucketRecords) => renderStatmechRecords(bucketRecords, conformers, sourceCalcsState, frequenciesState)}
            thisConformerNote="Computed against this conformer's own shape, per the archive's own conformer link."
            thisConformerEmptyText="No statmech record is linked to this conformer yet."
            otherConformerNote="Computed against a different conformer's shape than the one selected above."
            noLinkNote="No conformer is linked to this record — shown here regardless of which conformer is selected."
            noLinkEmptyText="No entry-level statmech record is deposited for this entry."
        />
    )
}

function StatmechRecordCard({ record, conformers, sourceCalcsState, frequenciesState }: {
    record: StatmechRecord
    conformers: ConformerProjection[]
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>
}) {
    const core = record.statmech
    const numbers = useRecordNumbers()
    return (
        <article className="science-record card" aria-labelledby={`statmech-heading-${core.statmech_ref}`}>
            <div className="science-record-heading">
                <h3 id={`statmech-heading-${core.statmech_ref}`}>{numberedWords(`${statusLabel(core.scientific_origin)} statmech record`, core.statmech_ref, numbers)}</h3>
                <span className="value-pill value-pill--muted">{statusLabel(core.review.status)}</span>
                <RestsOnLabel restsOn={core.review.rests_on} />
                <LicenceLabel license={core.license} />
                <HardFailFlag trust={record.trust} />
            </div>
            <StatmechRecordBody
                record={record}
                conformers={conformers}
                sourceCalcsState={sourceCalcsState}
                frequenciesState={frequenciesState}
                productLevels={statmechRecordProductLevels(record, sourceCalcsState)}
            />
            <RefsDisclosure refs={[{ label: "Statmech record", value: core.statmech_ref }, ...supersessionRefs(record.supersession)]} />
        </article>
    )
}

/**
 * Everything under a statmech card's own heading -- shared by the normal
 * one-record `StatmechRecordCard` above and `IdenticalStatmechRecordsCard`
 * below (which shows this body ONCE, from a representative record, for a
 * whole group of scientifically-identical deposits).
 *
 * `showRecordEvidence` is `false` only for the group's own shared body
 * (`IdenticalStatmechRecordsCard`): the
 * representative's "Record software: Arkane · Workflow: ARC 1.1.0", its own
 * source-calculation count, and its single freq-calculation ref would read
 * as though they held for the whole group, when records in a group can cite
 * different freq calculations and different
 * software. None of `evidence_summary`, `FrequenciesBlock`, or
 * `software_release`/`workflow_tool_release` participates in
 * `statmechRecordFingerprint` -- they are real per-record facts, not shared
 * ones -- so the group body hides them and `IdenticalStatmechGroupRefs`
 * lists every member's own opt/freq/sp source calculations, frequency
 * calculation, software, and workflow tool per ref instead. Every other
 * caller shows this, unchanged.
 */
function StatmechRecordBody({ record, conformers, sourceCalcsState, frequenciesState, showRecordEvidence = true, productLevels }: {
    record: StatmechRecord
    conformers: ConformerProjection[]
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>
    showRecordEvidence?: boolean
    /** This card's own geometry/frequency/energy levels of theory, resolved
     *  by the CALLER (`StatmechRecordCard`/`IdenticalStatmechRecordsCard`) --
     *  not computed here, because the group's shared body needs a
     *  DIFFERENT answer than "this representative's own levels" (see
     *  `IdenticalStatmechRecordsCard`'s own comment: `null` there means
     *  "the group's members don't all agree, so nothing is shown here"). */
    productLevels: ProductLevels | "loading" | "error" | null
}) {
    const core = record.statmech
    return (
        <>
            {record.supersession && <SupersessionNotice kind="statmech" supersession={record.supersession} />}

            <dl className="kv-list">
                <div>
                    <dt>Statmech treatment</dt>
                    <dd>{core.statmech_treatment ? <span className="value-pill">{statusLabel(core.statmech_treatment)}</span> : "not recorded"}</dd>
                </div>
                <div>
                    <dt>Rigid-rotor kind</dt>
                    <dd>{core.rigid_rotor_kind ? <span className="value-pill">{statusLabel(core.rigid_rotor_kind)}</span> : "not recorded"}</dd>
                </div>
                <div><dt>Point group</dt><dd>{core.point_group ? (publicPointGroup(core.point_group) ?? "not shown") : "not recorded"}</dd></div>
                <div><dt>External symmetry</dt><dd>{core.external_symmetry ?? "not recorded"}</dd></div>
                <div><dt>Linear molecule</dt><dd>{boolLabel(core.is_linear)}</dd></div>
                <div><dt>Optical isomers</dt><dd>{core.optical_isomers ?? "not recorded"}</dd></div>
                {/* `created_at` is excluded from `statmechRecordFingerprint` -- it's a
                    real per-record fact, not a shared one, so the group's shared body
                    (`showRecordEvidence={false}`) omits it rather than printing one
                    member's deposit date as though it held for the whole group. */}
                {showRecordEvidence && <div><dt>Deposited</dt><dd>{isoDate(core.created_at)}</dd></div>}
            </dl>

            <SubjectLine record={record} />
            <DerivedConformerNote record={record} conformers={conformers} sourceCalcsState={sourceCalcsState} />

            {showRecordEvidence && (
                <>
                    <dl className="kv-list">
                        <div><dt>Source calculations</dt><dd>{record.evidence_summary.source_calculation_count}</dd></div>
                        <div>
                            <dt>Has opt / freq / sp</dt>
                            <dd>
                                {boolLabel(record.evidence_summary.has_opt_calculation)} / {boolLabel(record.evidence_summary.has_freq_calculation)}
                                {" / "}{boolLabel(record.evidence_summary.has_sp_calculation)}
                            </dd>
                        </div>
                        <div><dt>SP from optimization</dt><dd>{boolLabel(record.evidence_summary.sp_from_optimization)}</dd></div>
                        <div><dt>Rotor scans</dt><dd>{boolLabel(record.evidence_summary.has_rotor_scans)} ({record.evidence_summary.torsion_count} torsions)</dd></div>
                    </dl>
                    <FrequenciesBlock record={record} state={frequenciesState} />
                    <RecordSettingsBlock record={record} />
                    <p className="note">
                        Record software:{" "}
                        {softwareLabel(record.software_release) ?? "not recorded"}
                        {" · "}Workflow:{" "}
                        {toolReleaseLabel(record.workflow_tool_release) ?? "not recorded"}
                    </p>
                </>
            )}

            <FrequencyScaleFactorDetail
                core={core}
                fsf={record.frequency_scale_factor}
                productLevels={productLevels}
            />

            {/* Trust, reproducibility and warnings are this record's own; the group's shared body leaves them to
                each individual card below. */}
            {showRecordEvidence && <StatmechRecordEvidence record={record} />}
        </>
    )
}

/** Trust and reproducibility from the list; this record's deposit warnings are read from its own route when the reader asks. */
function StatmechRecordEvidence({ record }: { record: StatmechRecord }) {
    const ref = record.statmech.statmech_ref
    return (
        <RecordEvidenceBlocks
            trust={record.trust}
            assessments={record.assessments}
            loadWarnings={{ ref, load: loadStatmechDepositWarnings }}
            idBase={ref}
            noun="statmech record"
            recordRef={ref}
            showReviewStatus={false}
        />
    )
}

/**
 * "Settings behind this value": the grid and SCF convergence of the calculation THIS record links for each level.
 * Read from the entry-wide `calculation_settings` include by this record's own ref, never another record's.
 */
function RecordSettingsBlock({ record }: { record: StatmechRecord }) {
    const state = useContext(SettingsStateContext)
    if (state.status === "idle" || state.status === "loading") {
        return <p className="note">Loading the settings behind this record.</p>
    }
    if (state.status === "error") {
        return <p className="note" role="status">{state.message}</p>
    }
    return (
        <SettingsBehindValue
            block={state.dataByRef.get(record.statmech.statmech_ref) ?? null}
            recordRef={record.statmech.statmech_ref}
        />
    )
}

/**
 * The archive's own frequency evidence for this record, on the card itself
 * and loaded by default. `record.available_sections.has_frequencies`
 * gates this per record -- `false` means genuinely nothing to show, so
 * this renders nothing at all (never a heading over an empty box).
 *
 * The raw per-mode frequency NUMBERS are not on this wire shape at all:
 * `frequencies` (`include=frequencies`) is a POINTER to the source freq
 * calculation(s) plus the resolved scale factor -- see
 * `StatmechFrequenciesSummary`'s own docstring in
 * `backend/app/schemas/reads/scientific_statmech.py` ("Frequencies are not
 * stored on statmech rows -- they live on calc_freq_result of the source
 * freq calculation"). This block surfaces exactly what this record's own
 * wire shape carries -- the source calculation(s) to follow for the
 * numbers -- not a frequency list this endpoint never returns. Any `note`
 * the server attaches is rendered as plain, reader-facing wording
 * (`statmechNoteText` below), never the server's own API-path phrasing --
 * a chemist reading this card should never see an endpoint URL.
 */
function FrequenciesBlock({ record, state }: {
    record: StatmechRecord
    state: EntryListSectionState<StatmechRecord["frequencies"]>
}) {
    if (!record.available_sections.has_frequencies) return null
    const ref = record.statmech.statmech_ref
    if (state.status === "idle" || state.status === "loading") {
        return <p className="note" role="status">Loading frequency source…</p>
    }
    if (state.status === "error") {
        return <p className="note" role="alert">{state.message}</p>
    }
    const summary = state.dataByRef.get(ref)
    if (!summary) {
        return (
            <p className="empty-projection">
                The archive marks this record as having frequency evidence; this view did not return it.
            </p>
        )
    }
    const freqRefs = summary.source_freq_calculation_refs ?? []
    return (
        <section aria-labelledby={`freq-${ref}`}>
            <h4 className="model-block-heading" id={`freq-${ref}`}>Frequencies</h4>
            <dl className="kv-list">
                <div>
                    <dt>Source frequency calculations</dt>
                    <dd>
                        {freqRefs.length > 0
                            ? freqRefs.map((freqRef, index) => (
                                <span key={freqRef}>
                                    {index > 0 && ", "}
                                    <RecordLink kind="calculation" to={`/calculations/${freqRef}`} label={freqRefs.length > 1 ? `${calculationWords("freq")} ${index + 1}` : calculationWords("freq")} />
                                </span>
                            ))
                            : "not recorded"}
                    </dd>
                </div>
            </dl>
            {/* The server's own `note` field carries developer-facing wording
                (an API path to fetch per-mode arrays) meant for a client
                author, not a chemist reading this card -- never rendered
                verbatim. This fixed, reader-facing line says the same thing
                in plain language instead. */}
            {freqRefs.length > 0 && (
                <p className="note">Per-mode frequency values are recorded on the source calculation, not summarized here.</p>
            )}
        </section>
    )
}

// Suffix applied to the group card's own heading id, so it never collides
// with the same representative record's plain `statmech-heading-<ref>` id
// when that record is rendered a second time, unmodified, inside "Show
// all" below.
const STATMECH_GROUP_ID_SUFFIX = "-group"

/**
 * One card for N deposited statmech records that report IDENTICAL
 * scientific content (`domain/identicalRecordGroups.ts`'s
 * `statmechRecordFingerprint`), instead of one full card per record. The shared scientific content
 * renders ONCE, from the group's first record; every member reports the
 * identical body by construction of the fingerprint -- via the same
 * `StatmechRecordBody` a single-record card uses. "Show all" mounts every
 * member's own full, unmodified card on demand.
 *
 * Record-level evidence is NOT part of that shared display:
 * `showRecordEvidence={false}` drops the representative's own source-
 * calculation evidence, frequency-calculation pointer, and record
 * software/workflow tool from the shared body (the live case this fix was
 * written against: seven ethene records citing SEVEN DIFFERENT freq
 * calculations, six with no recorded software and one Arkane -- printing
 * the representative's would attribute them to all seven, which is
 * false), and `IdenticalStatmechGroupRefs` prints every member's own
 * source calculations, frequency calculation, software, and workflow
 * tool, per ref, directly on the card -- never behind "Show all".
 *
 * Level of theory is likewise NOT trusted from the representative alone:
 * geometry/frequency/energy are not part of `statmechRecordFingerprint`
 * (unlike the frequency scale factor's own level of theory, which is), so
 * two group members can share every fingerprinted value while citing
 * different source calculations at different levels. `sharedProductLevels`
 * below checks the real thing across every member
 * (`allProductLevelsAgree`) before showing anything here at all -- `null`
 * when they don't all agree, `"loading"`/`"error"` while any member's own
 * fetch hasn't resolved, and only the representative's (now confirmed
 * shared) levels otherwise. A member whose own levels genuinely differ is
 * never hidden by this -- `IdenticalStatmechGroupRefs` always shows every
 * member's own levels, per ref, regardless of what this shared body decides.
 */
function IdenticalStatmechRecordsCard({ records, conformers, sourceCalcsState, frequenciesState }: {
    records: StatmechRecord[]
    conformers: ConformerProjection[]
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>
}) {
    const representative = records[0]
    const numbers = useRecordNumbers()
    const anchorId = `statmech-heading-${representative.statmech.statmech_ref}${STATMECH_GROUP_ID_SUFFIX}`
    const memberLevels = records.map((member) => statmechRecordProductLevels(member, sourceCalcsState))
    const readyMemberLevels = memberLevels.filter((levels): levels is ProductLevels => levels !== "loading" && levels !== "error")
    const sharedProductLevels: ProductLevels | "loading" | "error" | null = memberLevels.some((levels) => levels === "loading")
        ? "loading"
        : memberLevels.some((levels) => levels === "error")
            ? "error"
            : allProductLevelsAgree(readyMemberLevels)
                ? readyMemberLevels[0]
                : null
    return (
        <article className="science-record identical-record-group card" aria-labelledby={anchorId}>
            <div className="science-record-heading">
                <h3 id={anchorId}>{numberedWords(`${statusLabel(representative.statmech.scientific_origin)} statmech record`, representative.statmech.statmech_ref, numbers)}</h3>
                <span className="value-pill value-pill--muted">{records.length} records with identical values</span>
            </div>
            <p className="note">
                {records.length} deposited records report identical point group, symmetry, and frequency
                scale factor values — shown once below. Each record's own ref and provenance — including
                which source calculations and frequency calculation it cites — is listed per ref in the
                table below, never collapsed into one; every record stays individually reachable, and none
                was merged, averaged, or dropped in favor of another.
            </p>
            <StatmechRecordBody
                record={representative}
                conformers={conformers}
                sourceCalcsState={sourceCalcsState}
                frequenciesState={frequenciesState}
                showRecordEvidence={false}
                productLevels={sharedProductLevels}
            />
            <IdenticalStatmechGroupRefs records={records} sourceCalcsState={sourceCalcsState} frequenciesState={frequenciesState} />
            <Disclosure className="identical-record-group-detail" summary={`Show all ${records.length} records individually`} defaultOpen={records.some((record) => record.trust?.evidence.hard_fail_reason)}>
                {records.map((record) => (
                    <SectionErrorBoundary key={record.statmech.statmech_ref} fallback={statmechRecordFallback()}>
                        <StatmechRecordCard record={record} conformers={conformers} sourceCalcsState={sourceCalcsState} frequenciesState={frequenciesState} />
                    </SectionErrorBoundary>
                ))}
            </Disclosure>
        </article>
    )
}

/**
 * One calculation-ref cell: every ref this record's own source-calculation
 * or frequency evidence names for `role`/`kind`, linked, or "not recorded"
 * once the backing include has resolved and genuinely found none. While
 * the shared, entry-scoped `include` this cell depends on is still
 * loading, this says so rather than falsely reading as "not recorded".
 */
function RecordCalcRefsCell({ refs, type }: { refs: string[] | "loading"; type: string }) {
    if (refs === "loading") return <>loading…</>
    if (refs.length === 0) return <>not recorded</>
    return (
        <>
            {refs.map((ref, index) => (
                <span key={ref}>
                    {index > 0 && ", "}
                    <RecordLink kind="calculation" to={`/calculations/${ref}`} label={refs.length > 1 ? `${calculationWords(type)} ${index + 1}` : calculationWords(type)} />
                </span>
            ))}
        </>
    )
}

function sourceCalcRefsByRole(
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>,
    statmechRef: string,
    role: string,
): string[] | "loading" {
    if (sourceCalcsState.status !== "ready") return "loading"
    return (sourceCalcsState.dataByRef.get(statmechRef) ?? [])
        .filter((calc) => calc.role === role)
        .map((calc) => calc.calculation_ref)
}

function freqCalcRefs(
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>,
    statmechRef: string,
): string[] | "loading" {
    if (frequenciesState.status !== "ready") return "loading"
    return frequenciesState.dataByRef.get(statmechRef)?.source_freq_calculation_refs ?? []
}

/** One row's level-of-theory cells (ALWAYS three -- Geometry/Frequencies/
 *  Energy, never collapsed) in `IdenticalStatmechGroupRefs` --
 *  `"loading…"`/`"—"` placeholders while `statmechRecordProductLevels`
 *  hasn't resolved yet, matching `RecordCalcRefsCell`'s own loading
 *  convention. */
function StatmechLevelsRowCells({ levels, showNotation = false }: { levels: ProductLevels | "loading" | "error"; showNotation?: boolean }) {
    if (levels === "loading" || levels === "error") {
        const text = levels === "loading" ? "loading…" : "—"
        return (
            <>
                {showNotation && <td data-label="Level of theory">{text}</td>}
                <td data-label="Geometry">{text}</td>
                <td data-label="Frequencies">{text}</td>
                <td data-label="Energy">{text}</td>
            </>
        )
    }
    return <ProductLevelsTableCells levels={levels} showNotation={showNotation} />
}

/**
 * Every ref in an identical-values group, with its OWN provenance -- see
 * `EntryThermoSection.tsx`'s `IdenticalThermoGroupRefs` for the identical
 * rule: grouping on scientific content must never collapse provenance
 * that genuinely differs record to record. The opt/freq/sp source
 * calculations come from the entry-scoped `source_calculations` include
 * (`sourceCalcsState`, filtered per record by `role`); the frequency
 * calculation comes from the separate `frequencies` include
 * (`frequenciesState`) -- both are fetched eagerly for the whole entry
 * already (see `StatmechList`), so no extra request is made rendering this
 * table.
 *
 * Level of theory gets its own columns too, per record -- deliberately NOT
 * lifted to the group's shared body the way `IdenticalStatmechRecordsCard`
 * lifts point group/symmetry/scale-factor facts, because geometry/
 * frequency/energy levels are NOT part of `statmechRecordFingerprint`
 * (unlike the scale factor's own level of theory, which is): two records in
 * this same identical-values group can still cite different source
 * calculations at different levels of theory while reporting byte-identical
 * scientific values. ALWAYS three columns (Geometry/Frequencies/Energy),
 * agreeing or not -- see `components/ProductLevels.tsx`'s own header
 * comment.
 */
function IdenticalStatmechGroupRefs({ records, sourceCalcsState, frequenciesState }: {
    records: StatmechRecord[]
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
    frequenciesState: EntryListSectionState<StatmechRecord["frequencies"]>
}) {
    const numbers = useRecordNumbers()
    const headingId = `identical-refs-${records[0].statmech.statmech_ref}`
    const groupOwner = recordOwnerName(records[0].statmech.statmech_ref, numbers)
    const groupRegionLabel = groupOwner ? `Records sharing these identical values, ${groupOwner}` : "Records sharing these identical values"
    const levelsByRecord = records.map((record) => statmechRecordProductLevels(record, sourceCalcsState))
    const readyLevels = levelsByRecord.filter((levels): levels is ProductLevels => levels !== "loading" && levels !== "error")
    const showNotation = anyNotation(readyLevels)
    const LEVEL_COLUMN_COUNT = showNotation ? 4 : 3
    return (
        <section aria-labelledby={headingId}>
            <h4 className="model-block-heading" id={headingId}>Records in this group</h4>
            <TableScroll label={groupRegionLabel} className="table-scroll--compact">
                {/* "Record software" and "Workflow tool" sit in a second row per
                    record (spanning the remaining columns, same `.note` weight
                    as every other secondary provenance line on this page) rather
                    than a 7th/8th column, so the table scrolls, rather than
                    clips, at 680. */}
                <table className="data-table" aria-label="Records sharing these identical values">
                    <thead>
                        <tr>
                            <th scope="col">Record</th>
                            <th scope="col">Review</th>
                            <th scope="col">Licence</th>
                            <ProductLevelsTableHead showNotation={showNotation} />
                            <th scope="col">Opt calc</th>
                            <th scope="col">Freq calc</th>
                            <th scope="col">SP calc</th>
                            {/* Was "Frequencies" until this table gained a SECOND,
                                always-shown "Frequencies" column of its own
                                (`ProductLevelsTableHead`'s frequency level of
                                theory, above) -- two `<th>Frequencies</th>`
                                headers in the same table row is a genuine
                                ambiguity, not just a naming coincidence, so this
                                one (the dedicated frequency CALCULATION refs from
                                the `frequencies` include -- same dt label as the
                                record card's own "Source frequency calculations"
                                row) gets a name that doesn't collide. */}
                            <th scope="col">Source freq calcs</th>
                        </tr>
                    </thead>
                    <tbody>
                        {records.flatMap((record, index) => {
                            const ref = record.statmech.statmech_ref
                            return [
                                <tr key={ref}>
                                    <td data-label="Record">{recordWords(numbers.get(ref) ?? index + 1)}</td>
                                    <td data-label="Review">{statusLabel(record.statmech.review.status)}</td>
                                    <td data-label="Licence"><LicenceLabel license={record.statmech.license} /></td>
                                    <StatmechLevelsRowCells levels={levelsByRecord[index]} showNotation={showNotation} />
                                    <td data-label="Opt calc"><RecordCalcRefsCell type="opt" refs={sourceCalcRefsByRole(sourceCalcsState, ref, "opt")} /></td>
                                    <td data-label="Freq calc"><RecordCalcRefsCell type="freq" refs={sourceCalcRefsByRole(sourceCalcsState, ref, "freq")} /></td>
                                    <td data-label="SP calc"><RecordCalcRefsCell type="sp" refs={sourceCalcRefsByRole(sourceCalcsState, ref, "sp")} /></td>
                                    <td data-label="Source freq calcs"><RecordCalcRefsCell type="freq" refs={freqCalcRefs(frequenciesState, ref)} /></td>
                                </tr>,
                                <tr key={`${ref}-provenance`} className="data-table-provenance-row">
                                    <td colSpan={7 + LEVEL_COLUMN_COUNT}>
                                        Software: {softwareLabel(record.software_release) ?? "not recorded"}
                                        {" · "}Workflow tool: {toolReleaseLabel(record.workflow_tool_release) ?? "not recorded"}
                                    </td>
                                </tr>,
                            ]
                        })}
                    </tbody>
                </table>
            </TableScroll>
        </section>
    )
}

/**
 * The frequency scale factor together with its OWN provenance -- LoT and
 * software (with version), plus the scale kind as a pill and the factor's
 * own ref on its own row, so the scale factor, its level of theory,
 * software (with version) and ref are each legible rather than run
 * together in one sentence.
 *
 * `fsf.software` is the software the scale factor was DERIVED FOR -- a
 * harmonic scale factor is specific to level of theory AND to the
 * electronic-structure code that produced the frequencies it was fit
 * against (same LOT, different program, different factor). This is
 * distinct from `record.software_release` (the "Record software:" line
 * below this block), which is the software attached to the statmech
 * RECORD itself (often the analysis tool, e.g. Arkane) -- the two happen
 * to agree on every row in the archive today, so stacking them
 * undifferentiated would read as one fact where the schema actually
 * carries two. Labelled "Scale factor software" here, opposite "Record
 * software" below, so the two stay visually and textually distinguishable
 * rather than reading as the same fact repeated.
 *
 * The backend keeps `statmech.frequency_scale_factor_value` (the core
 * scalar) and this `frequency_scale_factor` provenance block in sync --
 * "always present when the row has a scale factor" per
 * `ScientificStatmechRecord`'s own docstring -- so this never shows the
 * bare scalar in one place and its LoT/software/kind in another; there is
 * exactly one "Frequency scale factor" row on this card. The `!fsf` branch
 * exists only as a defensive fallback should that invariant ever not hold,
 * not as a second normal path.
 *
 * `productLevels` -- this record's own geometry/frequency/energy levels of
 * theory (`statmechRecordProductLevels`, above) -- renders as the FIRST
 * rows of this SAME `<dl>`, ahead of "Frequency scale factor" itself,
 * deliberately: the scale factor's own "Scale factor level of theory" row
 * a few lines below is frequency evidence, and a reader comparing it
 * against this record's Frequencies level needs the two side by side, not
 * one at the top of the card (next to point group / symmetry -- geometry
 * facts) and the other down here. `null` renders no levels fact at all --
 * the caller's own way of saying nothing safe to show here (see
 * `StatmechRecordBody`'s `productLevels` doc).
 */
function FrequencyScaleFactorDetail({ core, fsf, productLevels }: {
    core: StatmechRecord["statmech"]
    fsf: StatmechRecord["frequency_scale_factor"]
    productLevels: ProductLevels | "loading" | "error" | null
}) {
    const loadingLevels = productLevels === "loading"
    const levels = productLevels === "loading" || productLevels === "error" || productLevels === null ? null : productLevels
    if (!fsf) {
        return (
            <>
                {loadingLevels && <p className="note" role="status">Loading level of theory…</p>}
                <dl className="kv-list">
                    {levels && <ProductLevelsFact levels={levels} />}
                    <div>
                        <dt>Frequency scale factor</dt>
                        <dd><QuantityValue value={formatQuantity("statmech_frequency_scale_factor", core.frequency_scale_factor_value)} /></dd>
                    </div>
                </dl>
            </>
        )
    }
    const fsfSoftwareLabel = fsf.software ? softwareLabel(fsf.software) : null
    const lot = fsf.level_of_theory ? <LevelLabel levelOfTheory={fsf.level_of_theory} program={fsfSoftwareLabel} /> : null
    return (
        <>
            {loadingLevels && <p className="note" role="status">Loading level of theory…</p>}
            <dl className="kv-list">
                {levels && <ProductLevelsFact levels={levels} />}
                <div>
                    <dt>Frequency scale factor</dt>
                    <dd>
                        <QuantityValue value={formatQuantity("statmech_frequency_scale_factor", fsf.value)} />{" "}
                        <span className="value-pill">{statusLabel(fsf.scale_kind)}</span>
                    </dd>
                </div>
                {lot && <div><dt>Scale factor level of theory</dt><dd>{lot}</dd></div>}
                {fsfSoftwareLabel && !fsf.level_of_theory && <div><dt>Scale factor software</dt><dd>{fsfSoftwareLabel}</dd></div>}
                <div><dt>Frequency scale factor page</dt><dd><RecordLink kind="scheme" to={frequencyScaleFactorPath(fsf.frequency_scale_factor_ref)} label="Frequency scale factor" /></dd></div>
            </dl>
        </>
    )
}

/**
 * `statmech` carries no conformer column (entry-scoped, never
 * conformer-scoped) -- this is a READ-TIME DERIVATION from the record's own
 * source calculations, cross-referenced against the entry's loaded
 * conformer projections (`domain/statmechConformerDerivation.ts`), and is
 * labelled as derived rather than as a stored fact for exactly that reason.
 *
 * Answers "which conformer?" for a record that shows no conformer link:
 * the conformer is knowable from those very source calculations. When
 * they disagree this renders that case honestly (naming
 * every conformer involved) rather than picking one, since a silent first-
 * match would be wrong the moment a real archive disagrees.
 */
function DerivedConformerNote({ record, conformers, sourceCalcsState }: {
    record: StatmechRecord
    conformers: ConformerProjection[]
    sourceCalcsState: EntryListSectionState<StatmechRecord["source_calculations"]>
}) {
    // Nothing to derive from -- already stated plainly by the evidence
    // summary's own "Source calculations: 0" row below; no note needed.
    if (record.evidence_summary.source_calculation_count === 0) return null
    if (sourceCalcsState.status === "idle" || sourceCalcsState.status === "loading") {
        return <p className="note" role="status">Deriving the conformer from this record's source calculations…</p>
    }
    if (sourceCalcsState.status === "error") return null

    const sourceCalcs = sourceCalcsState.dataByRef.get(record.statmech.statmech_ref)
    const derived = deriveStatmechConformer(sourceCalcs?.map((calc) => calc.calculation_ref), conformers)

    if (derived.kind === "unresolved") {
        return (
            <p className="note">
                Conformer: this record's source calculations do not trace to any conformer observation loaded for
                this entry.
            </p>
        )
    }
    if (derived.kind === "single") {
        return (
            <p className="note">
                Conformer (derived from source calculations):{" "}
                <Link to={`/conformer-groups/${derived.conformerGroupRef}`}>{derived.label}</Link>
            </p>
        )
    }
    // Disagreement: named individually, never collapsed to "the first one".
    return (
        <p className="note" role="alert">
            Conformer: this record's source calculations span more than one conformer —{" "}
            {derived.conformers.map((entry, index) => (
                <span key={entry.conformerGroupRef}>
                    {index > 0 && ", "}
                    <Link to={`/conformer-groups/${entry.conformerGroupRef}`}>{entry.label}</Link>
                </span>
            ))}
            {" "}— so no single conformer is shown here.
        </p>
    )
}

function SubjectLine({ record }: { record: StatmechRecord }) {
    if (record.species) {
        return (
            <p className="note">
                Species entry: <RecordLink kind="species-entry" to={`/species-entries/${record.species.species_entry_ref}`} label={record.species.canonical_smiles ?? "Species entry"} />
            </p>
        )
    }
    if (record.transition_state) {
        return (
            <p className="note">
                Transition-state entry: <RecordLink kind="transition-state" to={`/transition-state-entries/${record.transition_state.transition_state_entry_ref}`} label="Transition state" />
            </p>
        )
    }
    return null
}

function arrayRowState<T>(hasFlag: boolean, data: T[] | null | undefined): "not-present" | "empty" | "populated" {
    if (!hasFlag) return "not-present"
    if (!data || data.length === 0) return "empty"
    return "populated"
}

function StatmechLazySection<T>({
    heading, records, available, notAvailableText, state, onOpen, rowState, children,
}: {
    heading: string
    records: StatmechRecord[]
    available: boolean
    notAvailableText: string
    state: EntryListSectionState<T>
    onOpen: () => void
    rowState: (record: StatmechRecord, data: T | undefined) => "not-present" | "empty" | "populated"
    children: (record: StatmechRecord, data: T) => ReactNode
}) {
    const numbers = useRecordNumbers()
    const headingId = `section-${heading.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-")}`
    // An entry with no statmech records at all has nothing for six separate
    // "No X are recorded…" sections to say beyond what the eager empty
    // message above already said once. Mirrors `TransportLazySection`.
    if (records.length === 0) return null
    // No record on the entry has this section at all -- `notAvailableText`
    // already names what's missing ("No electronic levels are recorded for
    // any statmech record on this entry."), so a full heading over a
    // dashed empty box repeats that in two places for nothing. Collapses
    // to the one line, unregistered with the ToC (no `SectionHeading`) --
    // there is no destination behind it to jump to.
    if (!available) return <p className="empty-projection">{notAvailableText}</p>
    // Renders through the shared `Disclosure` component, not
    // `SectionHeading` inside `<summary>` (a serif h2 inside a `<summary>`
    // draws the bare UA triangle on top of `.disclosure`'s own chevron once
    // any box style is added around it). A `<summary>` is never a valid ToC destination
    // for a shared, cross-record fetch trigger like this one anyway --
    // "Torsions"/"Electronic levels"/etc. name a REQUEST this page can
    // make, not a section of content that exists until requested -- so
    // this plain-text summary intentionally does not register with the
    // page's table of contents (no `SectionHeading`, no `id` matching a
    // ToC anchor); `headingId` still labels the `<details>` element itself
    // for any caller that needs to target it directly.
    return (
        <Disclosure
            id={headingId}
            className="ledger-section"
            summary={heading}
            onToggle={(open) => { if (open) onOpen() }}
        >
            <p className="note" role="status">
                {state.status === "idle" && "Expand to load this section from the archive."}
                {state.status === "loading" && "Loading…"}
                {state.status === "error" && state.message}
                {state.status === "ready" && `${heading} loaded.`}
            </p>
            {state.status === "ready" && records.map((record) => {
                const ref = record.statmech.statmech_ref
                const data = state.dataByRef.get(ref)
                const status = rowState(record, data)
                return (
                    <div key={ref} className="science-record card">
                        <div className="science-record-heading">
                            {/* The same numbered "<origin> statmech record N" title the record's own card uses. */}
                            <h3>{numberedWords(`${statusLabel(record.statmech.scientific_origin)} statmech record`, ref, numbers)}</h3>
                            <LicenceLabel license={record.statmech.license} />
                        </div>
                        {status === "populated" && data !== undefined
                            ? (
                                <SectionErrorBoundary
                                    fallback={(
                                        <p className="empty-projection" role="alert">
                                            This row could not be displayed. Other records and sections on
                                            this page are unaffected.
                                        </p>
                                    )}
                                >
                                    <TableRegionOwnerContext.Provider value={recordOwnerName(record.statmech.statmech_ref, numbers)}>
                                        <LazyRowBody record={record} data={data} render={children} />
                                    </TableRegionOwnerContext.Provider>
                                </SectionErrorBoundary>
                            )
                            : (
                                <p className="empty-projection">
                                    {status === "not-present"
                                        ? "Not present for this record."
                                        : "The archive marks this record as having recorded evidence here; this view did not return it."}
                                </p>
                            )}
                    </div>
                )
            })}
        </Disclosure>
    )
}

/**
 * One disclosure opens BOTH `conformers`/`review` include tokens
 * together, with one row per record (a table row, not a card per record --
 * "which conformer, what review state" is not evidence compared side by side
 * with the record's own full card above): ref, conformer, review, reviewed at,
 * note. A record can carry more than one conformer-context row or more
 * than one review-history entry (both are arrays on the wire) -- multiple
 * values join with " · " in the same cell rather than each becoming its
 * own row, so "one row per record" holds even for a record with an audit
 * trail of several reviews.
 */
function ConformerAndReviewSection({ records, conformersState, reviewState, onOpen, conformers }: {
    records: StatmechRecord[]
    /** The entry's conformer groups, in the order the page numbers them. */
    conformers: ConformerProjection[]
    conformersState: EntryListSectionState<StatmechRecord["conformers"]>
    reviewState: EntryListSectionState<StatmechRecord["review_history"]>
    onOpen: () => void
}) {
    const numbers = useRecordNumbers()
    if (records.length === 0) return null
    const available = records.some((record) => record.available_sections.has_conformers || record.available_sections.has_review)
    if (!available) {
        return <p className="empty-projection">No conformer context or review history is recorded for any statmech record on this entry.</p>
    }
    // Combined status line: an error on EITHER fetch is reported (never
    // silently dropped by the other one being fine); "ready" only once
    // BOTH are ready, since the table below reads both maps at once.
    const status = conformersState.status === "error"
        ? conformersState
        : reviewState.status === "error"
            ? reviewState
            : conformersState.status === "loading" || reviewState.status === "loading"
                ? { status: "loading" as const }
                : conformersState.status === "ready" && reviewState.status === "ready"
                    ? { status: "ready" as const }
                    : { status: "idle" as const }
    // One number per conformer group for the whole table: its place among the entry's groups, else its first appearance.
    const groupNumbers = new Map(conformers.map((conformer, index) => [conformer.conformer_group.conformer_group_ref, index + 1] as const))
    if (conformersState.status === "ready") {
        for (const record of records) {
            for (const row of conformersState.dataByRef.get(record.statmech.statmech_ref) ?? []) {
                if (!groupNumbers.has(row.conformer_group_ref)) groupNumbers.set(row.conformer_group_ref, groupNumbers.size + 1)
            }
        }
    }
    return (
        <Disclosure
            id="section-conformer-context-review-history"
            className="ledger-section"
            summary="Conformer context & review history"
            onToggle={(open) => { if (open) onOpen() }}
        >
            <p className="note" role="status">
                {status.status === "idle" && "Expand to load this section from the archive."}
                {status.status === "loading" && "Loading…"}
                {status.status === "error" && status.message}
                {status.status === "ready" && "Conformer context & review history loaded."}
            </p>
            {status.status === "ready" && (
                <TableScroll label="Conformer context and review history" className="table-scroll--compact">
                    <table className="data-table" aria-label="Conformer context and review history">
                        <thead>
                            <tr>
                                <th scope="col">Record</th>
                                <th scope="col">Conformer</th>
                                <th scope="col">Review</th>
                                <th scope="col">Reviewed at</th>
                                <th scope="col">Note</th>
                            </tr>
                        </thead>
                        <tbody>
                            {records.map((record, index) => {
                                const ref = record.statmech.statmech_ref
                                const conformerRows = (conformersState.status === "ready" ? conformersState.dataByRef.get(ref) : undefined) ?? []
                                const reviewRows = (reviewState.status === "ready" ? reviewState.dataByRef.get(ref) : undefined) ?? []
                                return (
                                    <tr key={ref}>
                                        <td data-label="Record">{recordWords(numbers.get(ref) ?? index + 1)}</td>
                                        <td data-label="Conformer">
                                            {conformerRows.length > 0
                                                ? conformerRows.map((row, rowIndex) => (
                                                    <span key={row.conformer_group_ref}>
                                                        {rowIndex > 0 && " · "}
                                                        {/* Numbered once for the whole table, in order of first appearance;
                                                            never `row.label` (a depositor's own text). */}
                                                        <RecordLink kind="conformer-group" to={`/conformer-groups/${row.conformer_group_ref}`} label={conformerGroupWords(groupNumbers.get(row.conformer_group_ref))} />
                                                    </span>
                                                ))
                                                : "not recorded"}
                                        </td>
                                        <td data-label="Review">
                                            {reviewRows.length > 0 ? reviewRows.map((row) => statusLabel(row.status)).join(" · ") : "not recorded"}
                                        </td>
                                        <td data-label="Reviewed at">
                                            {reviewRows.length > 0 ? reviewRows.map((row) => isoDate(row.reviewed_at)).join(" · ") : "not recorded"}
                                        </td>
                                        <td data-label="Note">
                                            {reviewRows.length > 0 ? reviewRows.map((row) => row.note ?? "not recorded").join(" · ") : "not recorded"}
                                        </td>
                                    </tr>
                                )
                            })}
                        </tbody>
                    </table>
                </TableScroll>
            )}
        </Disclosure>
    )
}

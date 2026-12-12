import { RestsOnLabel } from "./RestsOnLabel"
import { createContext, useContext, useMemo, type ReactNode } from "react"
import { RecordNumbersProvider } from "./RecordNumbers"
import { numberedWords, numberRefs, recordOwnerName, type RecordNumbering } from "../domain/recordNumbers"
import { useRecordNumbers } from "../hooks/useRecordNumbers"
import { RecordLink } from "./RecordLink"
import { RefsDisclosure } from "./RefsDisclosure"
import { supersessionRefs } from "../domain/supersession"
import { calculationWords, conformerGroupWords, recordWords } from "../domain/recordWords"
import "../conformer-group.css"
import "../entry-science.css"
import type { ConformerProjection } from "../api/speciesEntryApi"
import { loadEntryThermoReference, type ThermoListResponse, type ThermoRecord } from "../api/thermoApi"
import { conformerLabel, partitionByConformerLink, thermoConformerGroupRef } from "../domain/conformerEvidence"
import { groupByFingerprint, thermoRecordFingerprint } from "../domain/identicalRecordGroups"
import {
    allProductLevelsAgree,
    anyNotation,
    type ProductLevels,
} from "../domain/productLevels"
import { softwareLabel, toolReleaseLabel } from "../domain/provenanceFormat"
import { formatQuantity } from "../domain/quantityFormat"
import { useEntryThermo } from "../hooks/useEntryThermo"
import { everyOrThisPage, isPartialWindow } from "../domain/paging"
import { ListPager } from "./ListPager"
import { hasReferenceNotShown, referenceTierOf, type ListMeta } from "../api/listEnvelope"
import type { PageRequest } from "../domain/paging"
import { useRegisteredSection } from "../hooks/usePageSections"
import { ConformerAttributionGroups } from "./ConformerAttributionGroups"
import { Disclosure } from "./Disclosure"
import { SectionHeading } from "./PageSections"
import { thermoRecordProductLevels } from "../domain/entryNumbers"
import { thermoModelKindLabel as modelKindLabel } from "../domain/thermoModelKind"
import { SettingsBehindValue, SettingsLegend } from "./EffectiveSettings"
import { ProductLevelsFact, ProductLevelsTableCells, ProductLevelsTableHead } from "./ProductLevels"
import { QuantityValue, ROUNDED_NOTE } from "./QuantityValue"
import { RecordStatus } from "./RecordStatus"
import { ReferenceCard, ReferenceTier } from "./ReferenceTier"
import { DepositWarningsPanel } from "./DepositWarningsPanel"
import { HardFailFlag } from "./TrustAssessment"
import { RecordEvidenceBlocks } from "./RecordEvidenceBlocks"
import { emptyDepositWarnings, warningsForRecord, type DepositWarnings } from "../api/depositWarningsSchema"
import { SectionErrorBoundary } from "./SectionErrorBoundary"
import { SupersessionNotice } from "./SupersessionNotice"
import { ThermoCpChart } from "./ThermoCpChart"
import { TableScroll } from "./TableScroll"
import { LicenceLabel } from "./LicenceLabel"
import { LicenceNoticesFor } from "./LicenceNotices"

// ---------------------------------------------------------------------------
// The thermo/statmech/transport read surfaces are ENTRY-SCOPED LISTS
// (`GET /species-entries/{id}/thermo` etc.), not `thermo_ref`-addressed
// detail routes — there is no standalone `/thermo/:ref` page in this
// project and this slice does not build one (the API this endpoint serves
// has no matching per-record route to build a page around). This component
// therefore renders every deposited thermo record for the entry, each as
// its own independent card — never flattened into one merged answer, never
// reduced to "the first one" or "the best one". See `api/thermoApi.ts` for
// the measured wire shape and why nothing here is include-gated.
//
// Thermo has a REAL per-record conformer link
// (`provenance.conformer_group_ref`), resolved server-side through the
// same primary calculation already used for `primary_calculation`/
// `level_of_theory`. When a conformer is selected, records partition
// three ways via `partitionByConformerLink` (shared with
// `EntryStatmechSection`): traced to the selected conformer, traced to a
// DIFFERENT named conformer, or carrying no conformer link at all
// (population B — a record with no resolvable primary calculation). A
// binary matched/unmatched split would collapse the middle case into
// "no link", which is false of a record the wire does attribute elsewhere.
// The link is taken from the wire field, never inferred from
// calculation-ref intersection.
// ---------------------------------------------------------------------------

const statusLabel = (status: string) => status.replaceAll("_", " ")

/** The list response's deposit warnings, for each record card to read its own from. */
const ThermoWarningsContext = createContext<DepositWarnings>(emptyDepositWarnings())

export function EntryThermoSection({ entryRef, conformer, conformers }: {
    entryRef: string
    conformer?: ConformerProjection | null
    conformers?: ConformerProjection[]
}) {
    const { state, meta, goTo, linkedNote } = useEntryThermo(entryRef)
    if (state.status === "ready") {
        return (
            <SectionErrorBoundary
                fallback={(
                    <section className="ledger-section" aria-labelledby="thermo-heading">
                        <SectionHeading id="thermo-heading">Thermochemistry</SectionHeading>
                        <p className="empty-projection" role="alert">
                            This section could not be displayed. The rest of this entry is unaffected.
                        </p>
                    </section>
                )}
            >
                <ThermoList entryRef={entryRef} response={state.record} meta={meta} onPage={goTo} linkedNote={linkedNote} conformer={conformer} conformers={conformers ?? []} />
            </SectionErrorBoundary>
        )
    }
    return (
        <RecordStatus
            state={state}
            ref={entryRef}
            kind="thermochemistry"
            loadingDetail="Retrieving the deposited thermochemistry records for this entry."
        />
    )
}

function reviewSummaryText(summary: ThermoListResponse["review_summary"]) {
    const parts: string[] = []
    if (summary.approved) parts.push(`${summary.approved} approved`)
    if (summary.under_review) parts.push(`${summary.under_review} under review`)
    if (summary.not_reviewed) parts.push(`${summary.not_reviewed} not reviewed`)
    if (summary.deprecated) parts.push(`${summary.deprecated} deprecated`)
    if (summary.rejected) parts.push(`${summary.rejected} rejected`)
    return parts.length > 0 ? parts.join(" · ") : "no records"
}

function thermoRecordFallback() {
    return (
        <article className="science-record card" role="alert">
            <p className="empty-projection">
                A thermo record could not be displayed. Other
                records on this page are unaffected.
            </p>
        </article>
    )
}

/**
 * Whether `record` actually carries the model-kind data its own
 * `model_kind` names -- distinct from `model_kind` itself, which is a
 * declared classification that can outlive the data (every one of
 * `NasaBlock`/`Nasa9Block`/`WilhoitBlock`/`PointsBlock` below already
 * renders defensively for exactly this case: a `model_kind` of `"nasa"`
 * with a null `nasa` field). A ToC entry pointing at a record whose model
 * block would just say "No NASA-7 polynomial recorded for this record" is
 * an empty destination -- see `thermoSectionLabels` below, which only
 * registers a record when this is true.
 */
function hasModelKindData(record: ThermoRecord): boolean {
    if (record.model_kind === "nasa") return record.nasa != null
    if (record.model_kind === "nasa9") return (record.nasa9?.length ?? 0) > 0
    if (record.model_kind === "wilhoit") return record.wilhoit != null
    if (record.model_kind === "points") return (record.points?.length ?? 0) > 0
    // "scalar" and any other declared kind: no model block on this page to
    // jump to at all.
    return false
}

/**
 * One ToC label per record that actually has model-kind data, computed
 * once over the FULL, stable-ordered `records` list this entry-scoped
 * list endpoint returned -- not recomputed per render call from whatever
 * order a partitioned (`ConformerAttributionGroups`) or flat
 * (`records.map`) render path happens to visit records in, so the
 * disambiguating index below is deterministic regardless of which path
 * rendered first. A record with no model-kind data maps to `null` (no ToC
 * entry -- "never register a placeholder for an absent model kind").
 *
 * A list of several records numbers each by its position in the list the
 * section shows ("NASA-7 thermo record 2"), the number the card heading and
 * the group table use too; the only record keeps the plain label.
 */
function thermoSectionLabels(records: ThermoRecord[], numbers: RecordNumbering): Map<string, string> {
    return new Map(records.filter(hasModelKindData).map((record) => [record.thermo_ref, numberedWords(`${modelKindLabel(record.model_kind)} thermo record`, record.thermo_ref, numbers)] as const))
}

/** Binds `renderThermoRecord` to one entry's worth of ToC labels (see
 *  `thermoSectionLabels`) so every render path below -- the flat list, and
 *  each `ConformerAttributionGroups` bucket -- registers the same record
 *  under the same label, computed once. */
function makeThermoRecordRenderer(sectionLabels: Map<string, string>) {
    return function renderThermoRecord(record: ThermoRecord) {
        return (
            <SectionErrorBoundary key={record.thermo_ref} fallback={thermoRecordFallback()}>
                <ThermoRecordCard record={record} sectionLabel={sectionLabels.get(record.thermo_ref) ?? null} />
            </SectionErrorBoundary>
        )
    }
}

/**
 * Renders a WHOLE bucket of records at once -- grouping it, locally, by
 * scientific content (`groupByFingerprint`/`thermoRecordFingerprint`) --
 * rather than mapping one record to one card. Grouping happens per call
 * (per `ConformerAttributionGroups` bucket, and once for the flat
 * no-conformer-selected list) so a record traced to a different conformer
 * is never folded into another bucket's identical-values card just because
 * the two report the same numbers -- see `ConformerAttributionGroups.tsx`'s
 * `renderRecords` docstring. `sectionLabels` is looked up against every
 * member of a LOCAL group, not only its first record, so a ToC entry
 * survives even if the record `thermoSectionLabels` chose to
 * label lands in a different position within a differently-grouped bucket.
 */
function makeThermoGroupedRenderer(sectionLabels: Map<string, string>) {
    const renderThermoRecord = makeThermoRecordRenderer(sectionLabels)
    return function renderThermoRecords(records: ThermoRecord[]): ReactNode {
        return groupByFingerprint(records, thermoRecordFingerprint).map((group) => {
            if (group.records.length === 1) return renderThermoRecord(group.records[0])
            const representative = group.records[0]
            const sectionLabel = group.records
                .map((record) => sectionLabels.get(record.thermo_ref))
                .find((label): label is string => label != null) ?? null
            return (
                <SectionErrorBoundary key={representative.thermo_ref} fallback={thermoRecordFallback()}>
                    <IdenticalThermoRecordsCard records={group.records} sectionLabel={sectionLabel} />
                </SectionErrorBoundary>
            )
        })
    }
}

function ThermoList({ entryRef, response, meta, onPage, linkedNote, conformer, conformers }: {
    entryRef: string
    linkedNote: string | null
    response: ThermoListResponse
    meta: ListMeta | null
    onPage: (request: PageRequest) => void
    conformer?: ConformerProjection | null
    conformers: ConformerProjection[]
}) {
    const { records, review_summary: reviewSummary, pagination } = response
    // Computed once, over the full deposited list's GROUP REPRESENTATIVES
    // (see `thermoSectionLabels`'s own docstring for why this must not be
    // recomputed per render path) -- a group of N identical records
    // contributes exactly ONE ToC entry, never N near-duplicate entries
    // ("NASA-7 thermo record 1".."NASA-7 thermo record 7") for content a
    // reader only needs to visit once.
    const representativeRecords = groupByFingerprint(records, thermoRecordFingerprint).map((group) => group.records[0])
    const numbers = useMemo(() => numberRefs(records.map((record) => record.thermo_ref), pagination.offset), [records, pagination.offset])
    const sectionLabels = thermoSectionLabels(representativeRecords, numbers)
    const renderThermoRecords = makeThermoGroupedRenderer(sectionLabels)
    return (
        <RecordNumbersProvider refs={records.map((record) => record.thermo_ref)} offset={pagination.offset}>
        <ThermoWarningsContext.Provider value={{ record_warnings: response.record_warnings, deposit_warnings: response.deposit_warnings }}>
        <section className="ledger-section" aria-labelledby="thermo-heading">
            <LicenceNoticesFor response={response} />
            <div className="ledger-heading">
                <p className="eyebrow">Deposited evidence</p>
                <SectionHeading id="thermo-heading">Thermochemistry</SectionHeading>
                <p>
                    {everyOrThisPage(pagination, "thermo record")}, each shown independently. Multiple deposits
                    are never merged, averaged, or reduced to one preferred value on this page.
                </p>
            </div>
            <p className="note records-note">
                {pagination.total} record{pagination.total === 1 ? "" : "s"}
                {" · review: "}{reviewSummaryText(reviewSummary)}
            </p>
            {meta && !(pagination.total === 0 && hasReferenceNotShown(response)) && <ListPager meta={meta} noun="thermochemistry record" onPage={onPage} note={linkedNote} label="Thermochemistry records paging" />}
            {records.length > 0 && (
                // Driven from EVERY deposited record, not the conformer
                // partition below -- comparing conformers against each other
                // is the whole point (see the module docstring on
                // `ThermoCpChart.tsx`), so this never filters to "this
                // conformer's records" the way the list below does.
                // `conformer` is only ever used here to decide which
                // series gets highlighted, never which are shown.
                <ThermoCpChart
                    records={records}
                    conformers={conformers}
                    selectedConformerGroupRef={conformer?.conformer_group.conformer_group_ref ?? null}
                    partialList={isPartialWindow(pagination)}
                />
            )}
            {records.length === 0 ? (
                <p className="empty-projection">{hasReferenceNotShown(response) ? "No TCKDB scientific thermochemistry records for this entry." : "No thermochemistry records are deposited for this entry."}</p>
            ) : conformer ? (
                <ConformerAttributionGroups
                    attribution={partitionByConformerLink(
                        records,
                        conformers,
                        conformer.conformer_group.conformer_group_ref,
                        // Thermo's link is genuinely single-valued (one
                        // primary calculation, one basin) -- wrapped in a
                        // one-element array for `partitionByConformerLink`'s
                        // set-membership contract, shared with statmech's
                        // genuinely multi-valued link.
                        (record) => {
                            const ref = thermoConformerGroupRef(record)
                            return ref ? [ref] : []
                        },
                    )}
                    selectedLabel={conformerLabel(conformer)}
                    renderRecords={renderThermoRecords}
                    thisConformerNote="Traced to this conformer's own primary calculation."
                    thisConformerEmptyText="No thermo record traces to this conformer yet."
                    otherConformerNote="Traced to a different conformer than the one selected above."
                    noLinkNote="No resolvable primary calculation to trace a conformer through — shown here at entry level, not flagged as missing anything."
                    noLinkEmptyText="No entry-level thermo record is deposited for this entry."
                />
            ) : (
                renderThermoRecords(records)
            )}
            {records.some((record) => (record.calculation_settings?.length ?? 0) > 0) && <SettingsLegend perLevel />}
            <DepositWarningsPanel
                warnings={{ record_warnings: [], deposit_warnings: response.deposit_warnings }}
                variant="subsection"
                headingId="thermo-deposit-warnings"
            />
        </section>
        <ThermoReferenceTier entryRef={entryRef} response={response} />
        </ThermoWarningsContext.Provider>
        </RecordNumbersProvider>
    )
}

/** The reference-tier thermo records, in a block of their own below the scientific records; never numbered, charted or listed with them. */
export function ThermoReferenceTier({ entryRef, response }: { entryRef: string; response: ThermoListResponse }) {
    return (
        <ReferenceTier
            section="thermo"
            label="Reference thermo records"
            tier={referenceTierOf(response)}
            listRef={entryRef}
            load={loadEntryThermoReference}
            itemsOf={(page) => page.reference_records ?? []}
            noun="reported thermo value"
        >
            {(items, offset) => items.map((item, index) => (
                <ReferenceCard key={item.thermo_ref} id={`thermo-reported-${item.thermo_ref}`} heading={`Reported thermo value ${offset + index + 1}`} facts={item} license={item.license}>
                    <ThermoRecordBody record={item} reference />
                </ReferenceCard>
            ))}
        </ReferenceTier>
    )
}

/**
 * `sectionLabel` is `null` for a record with no actual model-kind data
 * (`hasModelKindData` false -- a `model_kind` that outlives its own data,
 * or a kind this page has no ToC-worthy block for at all) and a string
 * otherwise (see `thermoSectionLabels`). `useRegisteredSection` is called
 * UNCONDITIONALLY regardless -- passing `id: null` through it is the
 * sanctioned no-op (see that hook's own docstring) that keeps this a
 * valid, always-in-the-same-order hook call rather than a conditional one.
 */
function ThermoRecordCard({ record, sectionLabel }: { record: ThermoRecord; sectionLabel: string | null }) {
    const numbers = useRecordNumbers()
    useRegisteredSection(sectionLabel ? `thermo-heading-${record.thermo_ref}` : null, sectionLabel ?? "", 2)
    return (
        <article className="science-record card" aria-labelledby={`thermo-heading-${record.thermo_ref}`}>
            <div className="science-record-heading">
                <h3 id={`thermo-heading-${record.thermo_ref}`}>{numberedWords(`${modelKindLabel(record.model_kind)} thermo record`, record.thermo_ref, numbers)}</h3>
                <span className="value-pill value-pill--muted">{statusLabel(record.review.status)}</span>
                <RestsOnLabel restsOn={record.review.rests_on} />
                <LicenceLabel license={record.license} />
                <HardFailFlag trust={record.trust} />
            </div>
            <ThermoRecordBody record={record} />
            <RefsDisclosure refs={[{ label: "Thermo record", value: record.thermo_ref }, ...supersessionRefs(record.supersession)]} />
        </article>
    )
}

/**
 * Everything under a thermo card's own heading -- shared by the normal
 * one-record `ThermoRecordCard` above and `IdenticalThermoRecordsCard`
 * below (which shows this body ONCE, from a representative record, for a
 * whole group of scientifically-identical deposits).
 *
 * "Model kind" is never its own row here: the card's `<h3>` already reads
 * "{kind} thermo record" (`ThermoRecordCard` above, or
 * `IdenticalThermoRecordsCard`'s own heading) -- a `<dd>` repeating the
 * exact word the heading just used is not a second fact.
 *
 * `idSuffix` distinguishes the ids this body mints from the ids the SAME
 * record mints again inside a group's "Show all" disclosure
 * (`IdenticalThermoRecordsCard` renders every member, including the
 * representative, a second time via the plain `ThermoRecordCard` path) --
 * without it, the group's own `coverage-<ref>`/`nasa7-<ref>`/
 * `completeness-<ref>` ids collide with that same representative's ids
 * inside the disclosure, breaking `aria-labelledby` and the ToC anchor
 * (both resolve to whichever DOM node happens to match first). Empty for
 * every normal, non-grouped card.
 *
 * `showProvenance` is `false` only for the group's own shared body
 * (`IdenticalThermoRecordsCard`) -- provenance is the one thing this body
 * is NOT safe to show once for a whole group: the representative's
 * calculation/statmech refs are its own, not the group's (see
 * `IdenticalThermoGroupRefs`, which lists every member's provenance
 * per-ref instead). Every other caller shows it, unchanged.
 */
function ThermoRecordBody({ record, idSuffix = "", showProvenance = true, reference = false }: {
    record: ThermoRecord
    idSuffix?: string
    showProvenance?: boolean
    /** A reference-tier record: no trust, reproducibility or warnings block, which would imply scientific standing. */
    reference?: boolean
}) {
    return (
        <>
            {record.supersession && <SupersessionNotice kind="thermo" supersession={record.supersession} />}

            <dl className="kv-list">
                <div><dt>Scientific origin</dt><dd>{record.scientific_origin}</dd></div>
                <div><dt>H298</dt><dd><QuantityValue value={formatQuantity("thermo_h298_kj_mol", record.h298_kj_mol)} /></dd></div>
                <div>
                    <dt>H298 uncertainty</dt>
                    <dd><QuantityValue value={formatQuantity("thermo_h298_uncertainty_kj_mol", record.h298_uncertainty_kj_mol)} /></dd>
                </div>
                <div><dt>S298</dt><dd><QuantityValue value={formatQuantity("thermo_s298_j_mol_k", record.s298_j_mol_k)} /></dd></div>
                <div>
                    <dt>S298 uncertainty</dt>
                    <dd><QuantityValue value={formatQuantity("thermo_s298_uncertainty_j_mol_k", record.s298_uncertainty_j_mol_k)} /></dd>
                </div>
            </dl>

            <TemperatureCoverageBlock coverage={record.temperature_coverage ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
            <ModelBlock record={record} idSuffix={idSuffix} />
            {!reference && <EvidenceCompletenessBlock completeness={record.evidence_completeness ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />}
            {/* Trust, reproducibility and warnings are this record's own; the group's shared body leaves them to
                each individual card below. */}
            {showProvenance && !reference && <ThermoRecordEvidence record={record} idSuffix={idSuffix} />}
            {showProvenance && (
                <ProvenanceBlock
                    provenance={record.provenance ?? null}
                    productLevels={thermoRecordProductLevels(record)}
                    thermoRef={record.thermo_ref}
                    idSuffix={idSuffix}
                />
            )}
            {/* The calculations are this record's own links, so the group's shared body (which hides provenance for the
                same reason) hides them too. */}
            {showProvenance && (
                <SettingsBehindValue block={record.calculation_settings ?? null} recordRef={record.thermo_ref} idSuffix={idSuffix} />
            )}
            <GroupAdditivityBlock groupAdditivity={record.group_additivity ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
        </>
    )
}

/**
 * Renders exactly the ONE model-kind block this record's own `model_kind`
 * names -- never all four, so a `nasa` (computed) record shows no empty
 * "NASA-9 polynomial", "Wilhoit form" or "Evaluated points" box beneath its
 * NASA-7 table. `model_kind` values this page has no
 * dedicated block for (e.g. `"scalar"`) render nothing here, matching
 * `hasModelKindData`'s own "no ToC-worthy destination" verdict above --
 * still defensive against a declared kind with no matching data (a `nasa`
 * record whose `nasa` field is null still renders `NasaBlock`'s own "No
 * NASA-7 polynomial recorded" line, never silently nothing).
 */
function ModelBlock({ record, idSuffix = "" }: { record: ThermoRecord; idSuffix?: string }) {
    switch (record.model_kind) {
        case "nasa": return <NasaBlock nasa={record.nasa ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
        case "nasa9": return <Nasa9Block nasa9={record.nasa9 ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
        case "wilhoit": return <WilhoitBlock wilhoit={record.wilhoit ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
        case "points": return <PointsBlock points={record.points ?? null} thermoRef={record.thermo_ref} idSuffix={idSuffix} />
        default: return null
    }
}

// Suffix applied to every id the group card's OWN shared body mints, so
// they never collide with the same representative record's ids when it is
// rendered a second time, unmodified, inside "Show all" below (see
// `ThermoRecordBody`'s own docstring).
const GROUP_ID_SUFFIX = "-group"

/**
 * One card for N deposited thermo records that report IDENTICAL scientific
 * content (`domain/identicalRecordGroups.ts`'s `thermoRecordFingerprint`)
 * -- instead of one full card per record. The shared scientific content renders ONCE
 * -- from the group's first record; every member reports the identical
 * body by construction of the fingerprint -- via the same `ThermoRecordBody`
 * a single-record card uses, so nothing about the science itself is a
 * special, second rendering path. "Show all" mounts every member's own
 * full, unmodified card on demand; nothing here replaces a record with a
 * summary, it only collapses a default DISPLAY that would otherwise repeat
 * the same numbers N times.
 *
 * Provenance is NOT part of that shared display: a live case is seven ethene records citing SEVEN DIFFERENT
 * primary/single-point calculations and seven different statmech refs --
 * `showProvenance={false}` below drops the representative's own
 * `ProvenanceBlock` from the shared body (rendering only one record's
 * calculation/statmech refs there would attribute them to all seven, which
 * is false), and `IdenticalThermoGroupRefs` prints every member's own
 * provenance, per ref, directly on the card -- never behind "Show all".
 */
function IdenticalThermoRecordsCard({ records, sectionLabel }: { records: ThermoRecord[]; sectionLabel: string | null }) {
    const representative = records[0]
    const numbers = useRecordNumbers()
    const anchorId = `thermo-heading-${representative.thermo_ref}${GROUP_ID_SUFFIX}`
    const warnings = useContext(ThermoWarningsContext)
    // A hard failure or a warning on any member opens the individual cards, which carry each record's evidence.
    const needsAttention = records.some((record) => record.trust?.evidence.hard_fail_reason
        || warningsForRecord(warnings, record.thermo_ref).record_warnings.some((block) => block.items.length > 0))
    useRegisteredSection(sectionLabel ? anchorId : null, sectionLabel ?? "", 2)
    return (
        <article className="science-record identical-record-group card" aria-labelledby={anchorId}>
            <div className="science-record-heading">
                <h3 id={anchorId}>{numberedWords(`${modelKindLabel(representative.model_kind)} thermo record`, representative.thermo_ref, numbers)}</h3>
                <span className="value-pill value-pill--muted">{records.length} records with identical values</span>
            </div>
            <p className="note">
                {records.length} deposited records report identical H298, S298 and model-form values — shown
                once below. Each record's own ref and provenance — including which calculation and statmech
                record it cites — is listed per ref in the table below, never collapsed into one; every
                record stays individually reachable, and none was merged, averaged, or dropped in favor of
                another.
            </p>
            <ThermoRecordBody record={representative} idSuffix={GROUP_ID_SUFFIX} showProvenance={false} />
            {/* `provenance.level_of_theory` alone is part of the identity
                fingerprint, so every record in this group shares IT -- but
                geometry/frequency/energy (this record's FULL product levels)
                are not, now that a record can use different levels for each.
                `allProductLevelsAgree` checks the real thing directly, over
                every member, rather than trusting the fingerprint to have
                covered a fact it doesn't compare: only when every member's
                own three levels genuinely match every other member's does
                this lift one shared fact here (safe, a chemist reading H298
                needs the LoT beside it); otherwise nothing is shown here and
                each member's own levels are read per ref from the table
                below instead -- never a representative's value presented as
                though it held for records that may not share it. */}
            {allProductLevelsAgree(records.map(thermoRecordProductLevels)) && (
                <dl className="kv-list" aria-label="Shared levels of theory">
                    <ProductLevelsFact levels={thermoRecordProductLevels(representative)} />
                </dl>
            )}
            <IdenticalThermoGroupRefs records={records} />
            <Disclosure className="identical-record-group-detail" summary={`Show all ${records.length} records individually`} defaultOpen={needsAttention}>
                {records.map((record) => (
                    <SectionErrorBoundary key={record.thermo_ref} fallback={thermoRecordFallback()}>
                        <ThermoRecordCard record={record} sectionLabel={null} />
                    </SectionErrorBoundary>
                ))}
            </Disclosure>
        </article>
    )
}

/**
 * Every ref in an identical-values group, with its OWN provenance --
 * "Provenance that differs across identical-value records must still be
 * visible … list it per ref inside the group, never collapse provenance"
 * is the finding's own requirement. The live ethene case this was written
 * against: seven records citing seven different primary/single-point
 * calculations and seven different statmech refs, alongside six saying
 * "Record software: not recorded" and one saying "Arkane" -- every one of
 * those differences gets its own column, its own row, per ref; nothing
 * here is summarized from "the group" or from any one representative.
 *
 * Level of theory joins the same per-record treatment, for the same
 * reason -- see `IdenticalThermoRecordsCard`'s own comment: geometry/
 * frequency/energy are not part of `thermoRecordFingerprint`, so this
 * table is where a group member's genuinely different levels stay visible
 * even when `IdenticalThermoRecordsCard` couldn't safely lift one shared
 * fact above. ALWAYS three columns (Geometry/Frequencies/Energy), agreeing
 * or not -- see `components/ProductLevels.tsx`'s own header comment.
 */
function IdenticalThermoGroupRefs({ records }: { records: ThermoRecord[] }) {
    const numbers = useRecordNumbers()
    const headingId = `identical-refs-${records[0].thermo_ref}`
    const regionLabel = useRegionLabel("Records sharing these identical values", records[0].thermo_ref)
    const levelsByRecord = records.map(thermoRecordProductLevels)
    const showNotation = anyNotation(levelsByRecord)
    return (
        <section aria-labelledby={headingId}>
            <h4 className="model-block-heading" id={headingId}>Records in this group</h4>
            <TableScroll label={regionLabel} className="table-scroll--compact">
                <table className="data-table" aria-label="Records sharing these identical values">
                    <thead>
                        <tr>
                            <th scope="col">Record</th>
                            <th scope="col">Review</th>
                            <th scope="col">Licence</th>
                            <ProductLevelsTableHead showNotation={showNotation} />
                            <th scope="col">Primary calculation</th>
                            <th scope="col">Freq calculation</th>
                            <th scope="col">SP calculation</th>
                            <th scope="col">Statmech</th>
                            <th scope="col">Software</th>
                            <th scope="col">Workflow tool</th>
                        </tr>
                    </thead>
                    <tbody>
                        {records.map((record, index) => {
                            const provenance = record.provenance ?? null
                            const primaryRef = provenance?.primary_calculation?.calculation_ref ?? null
                            return (
                                <tr key={record.thermo_ref}>
                                    <td data-label="Record">{recordWords(numbers.get(record.thermo_ref) ?? index + 1)}</td>
                                    <td data-label="Review">{statusLabel(record.review.status)}</td>
                                    <td data-label="Licence"><LicenceLabel license={record.license} /></td>
                                    <ProductLevelsTableCells levels={levelsByRecord[index]} showNotation={showNotation} />
                                    <td data-label="Primary calculation">
                                        <CalculationRefCell calculationRef={primaryRef} words={calculationWords("opt")} />
                                    </td>
                                    <td data-label="Freq calculation">
                                        <CalculationRefCell calculationRef={provenance?.freq_calculation_ref ?? null} primaryRef={primaryRef} words={calculationWords("freq")} />
                                    </td>
                                    <td data-label="SP calculation">
                                        <CalculationRefCell calculationRef={provenance?.sp_calculation_ref ?? null} primaryRef={primaryRef} words={calculationWords("sp")} />
                                    </td>
                                    <td data-label="Statmech">{provenance?.statmech_ref ? "linked" : "none"}</td>
                                    <td data-label="Software">{softwareLabel(provenance?.software_release) ?? "not recorded"}</td>
                                    <td data-label="Workflow tool">{toolReleaseLabel(provenance?.workflow_tool_release) ?? "not recorded"}</td>
                                </tr>
                            )
                        })}
                    </tbody>
                </table>
            </TableScroll>
        </section>
    )
}

/**
 * One calculation-ref cell in `IdenticalThermoGroupRefs`' table: a link
 * when the ref is present, plain "none" text otherwise (no borrowed ref).
 *
 * `primaryRef`, when passed, is the SAME dedup this table's Primary
 * column always shows in full -- if this cell's own ref equals it, the
 * cell says "same as primary" instead of repeating the identical ref a
 * second time. `sp_calculation_ref` equals `primary_calculation
 * .calculation_ref` when the SP comes from the optimization (a record
 * citing its own opt/sp job for both roles, as
 * `provenanceCalculationRows` below already applies to the single-record
 * provenance block) -- `freq_calculation_ref` never does (a frequency job
 * is structurally a separate calculation run, distinct from the
 * electronic-energy job either role above cites). `primaryRef` is still
 * threaded through the Freq column too, rather than hard-coding "the SP
 * column is the one that collapses": a future record whose freq calc
 * genuinely reuses its primary job must collapse the same way, and a
 * differing case -- true for every sampled Freq cell today -- must never
 * be hidden, only the identical one.
 */
function CalculationRefCell({ calculationRef, primaryRef = null, words }: { calculationRef: string | null; primaryRef?: string | null; words: string }) {
    if (!calculationRef) return <>none</>
    // Plain text, not a link -- like the "none" branch above, this
    // cell has no calculation of its own to point at; the ref is already
    // linked from the Primary column in the same row.
    if (primaryRef && calculationRef === primaryRef) return <>same as primary</>
    return <RecordLink kind="calculation" to={`/calculations/${calculationRef}`} label={words} />
}

/**
 * `record_min_k`/`record_max_k` are a fact of the RECORD -- always shown.
 * `requested_min_k`/`requested_max_k`/`covers_requested_range`/
 * `extrapolation_distance_k` describe the REQUEST that produced this
 * response -- a temperature filter nobody applied on this page (this slice
 * never sends one) is not a fact about the record, and printing
 * "Requested range (K): No temperature filter applied" / "Covers requested
 * range: Yes" / "Extrapolation distance (K): 0" on every card presents
 * query metadata as though it were something the record itself claims.
 * These three rows render only when a range was genuinely requested
 * (either bound non-null); when neither bound is set, they are omitted
 * entirely rather than printed with a "not applicable" stand-in for a
 * question this page never asked.
 */
function TemperatureCoverageBlock({ coverage, thermoRef, idSuffix = "" }: {
    coverage: ThermoRecord["temperature_coverage"] | null
    thermoRef: string
    idSuffix?: string
}) {
    const wasRequested = coverage != null && (coverage.requested_min_k != null || coverage.requested_max_k != null)
    return (
        <section aria-labelledby={`coverage-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`coverage-${thermoRef}${idSuffix}`}>Temperature coverage</h4>
            {coverage ? (
                <dl className="kv-list">
                    <div>
                        <dt>Record range (K)</dt>
                        <dd><QuantityValue value={formatQuantity("thermo_temperature_k", coverage.record_min_k, null)} />–<QuantityValue value={formatQuantity("thermo_temperature_k", coverage.record_max_k, null)} /></dd>
                    </div>
                    {wasRequested && (
                        <>
                            <div>
                                <dt>Requested range (K)</dt>
                                <dd>{coverage.requested_min_k ?? "?"}–{coverage.requested_max_k ?? "?"}</dd>
                            </div>
                            <div><dt>Covers requested range</dt><dd>{coverage.covers_requested_range ? "Yes" : "No"}</dd></div>
                            <div><dt>Extrapolation distance (K)</dt><dd><QuantityValue value={formatQuantity("thermo_temperature_k", coverage.extrapolation_distance_k, null)} /></dd></div>
                        </>
                    )}
                </dl>
            ) : <p className="empty-projection">No temperature coverage computed for this record.</p>}
        </section>
    )
}

/**
 * The name of a record's scrolling table region: the table's name, then the record's number where the section has
 * several. A group's shared body repeats its first record's tables, so it says so.
 */
function useRegionLabel(words: string, thermoRef: string, idSuffix = ""): string {
    const owner = recordOwnerName(thermoRef, useRecordNumbers())
    const shared = idSuffix ? "shared values of the group starting at " : ""
    return owner ? `${words}, ${shared}${owner}` : idSuffix ? `${words}, shared values of the group` : words
}

function NasaBlock({ nasa, thermoRef, idSuffix = "" }: { nasa: ThermoRecord["nasa"] | null; thermoRef: string; idSuffix?: string }) {
    const regionLabel = useRegionLabel("NASA-7 coefficients", thermoRef, idSuffix)
    return (
        <section aria-labelledby={`nasa7-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`nasa7-${thermoRef}${idSuffix}`}>NASA-7 polynomial</h4>
            {nasa ? (
                <>
                    <dl className="kv-list">
                        <div><dt>T low (K)</dt><dd><QuantityValue value={formatQuantity("thermo_temperature_k", nasa.t_low, null)} /></dd></div>
                        <div><dt>T mid (K)</dt><dd><QuantityValue value={formatQuantity("thermo_temperature_k", nasa.t_mid, null)} /></dd></div>
                        <div><dt>T high (K)</dt><dd><QuantityValue value={formatQuantity("thermo_temperature_k", nasa.t_high, null)} /></dd></div>
                    </dl>
                    <TableScroll label={regionLabel}>
                        <table className="data-table" aria-label="NASA-7 coefficients">
                            <thead>
                                <tr>
                                    <th scope="col">Range</th>
                                    {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                                    {Array.from({ length: 7 }, (_, index) => (
                                        <th className="t-preserve-case" scope="col" key={`a${index + 1}`}>a{index + 1}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                <tr>
                                    <td data-label="Range">Low</td>
                                    {(nasa.low_temperature_coefficients ?? []).map((coefficient, index) => (
                                        <td className="num" data-label={`a${index + 1}`} key={`low-${index}`}>{coefficient ?? "not recorded"}</td>
                                    ))}
                                </tr>
                                <tr>
                                    <td data-label="Range">High</td>
                                    {(nasa.high_temperature_coefficients ?? []).map((coefficient, index) => (
                                        <td className="num" data-label={`a${index + 1}`} key={`high-${index}`}>{coefficient ?? "not recorded"}</td>
                                    ))}
                                </tr>
                            </tbody>
                        </table>
                    </TableScroll>
                </>
            ) : <p className="empty-projection">No NASA-7 polynomial recorded for this record.</p>}
        </section>
    )
}

function Nasa9Block({ nasa9, thermoRef, idSuffix = "" }: { nasa9: ThermoRecord["nasa9"] | null; thermoRef: string; idSuffix?: string }) {
    const regionLabel = useRegionLabel("NASA-9 intervals", thermoRef, idSuffix)
    return (
        <section aria-labelledby={`nasa9-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`nasa9-${thermoRef}${idSuffix}`}>NASA-9 polynomial</h4>
            {nasa9 && nasa9.length > 0 ? (
                <TableScroll label={regionLabel}>
                    <table className="data-table" aria-label="NASA-9 intervals">
                        <thead>
                            <tr>
                                <th scope="col">Interval</th>
                                <th scope="col">T min (K)</th>
                                <th scope="col">T max (K)</th>
                                {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                                {Array.from({ length: 9 }, (_, index) => (
                                    <th className="t-preserve-case" scope="col" key={`a${index + 1}`}>a{index + 1}</th>
                                ))}
                            </tr>
                        </thead>
                        <tbody>
                            {nasa9.map((interval) => (
                                <tr key={`nasa9-${thermoRef}-${interval.interval_index}`}>
                                    <td className="num" data-label="Interval">{interval.interval_index}</td>
                                    <td className="num" data-label="T min (K)"><QuantityValue value={formatQuantity("thermo_temperature_k", interval.t_min_k, null)} /></td>
                                    <td className="num" data-label="T max (K)"><QuantityValue value={formatQuantity("thermo_temperature_k", interval.t_max_k, null)} /></td>
                                    <td className="num" data-label="a1">{interval.a1}</td>
                                    <td className="num" data-label="a2">{interval.a2}</td>
                                    <td className="num" data-label="a3">{interval.a3}</td>
                                    <td className="num" data-label="a4">{interval.a4}</td>
                                    <td className="num" data-label="a5">{interval.a5}</td>
                                    <td className="num" data-label="a6">{interval.a6}</td>
                                    <td className="num" data-label="a7">{interval.a7}</td>
                                    <td className="num" data-label="a8">{interval.a8}</td>
                                    <td className="num" data-label="a9">{interval.a9}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </TableScroll>
            ) : <p className="empty-projection">No NASA-9 polynomial recorded for this record.</p>}
        </section>
    )
}

function WilhoitBlock({ wilhoit, thermoRef, idSuffix = "" }: { wilhoit: ThermoRecord["wilhoit"] | null; thermoRef: string; idSuffix?: string }) {
    return (
        <section aria-labelledby={`wilhoit-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`wilhoit-${thermoRef}${idSuffix}`}>Wilhoit form</h4>
            {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
            {wilhoit ? (
                <dl className="kv-list">
                    <div><dt className="t-preserve-case">Cp0 (J/mol·K)</dt><dd>{wilhoit.cp0_j_mol_k}</dd></div>
                    <div><dt className="t-preserve-case">Cp∞ (J/mol·K)</dt><dd>{wilhoit.cp_inf_j_mol_k}</dd></div>
                    <div><dt>B (K)</dt><dd>{wilhoit.b_k}</dd></div>
                    <div><dt className="t-preserve-case">a0 / a1 / a2 / a3</dt><dd>{wilhoit.a0}, {wilhoit.a1}, {wilhoit.a2}, {wilhoit.a3}</dd></div>
                    <div><dt className="t-preserve-case">H0 (kJ/mol)</dt><dd>{wilhoit.h0_kj_mol ?? "not recorded"}</dd></div>
                    <div><dt className="t-preserve-case">S0 (J/mol·K)</dt><dd>{wilhoit.s0_j_mol_k ?? "not recorded"}</dd></div>
                </dl>
            ) : <p className="empty-projection">No Wilhoit fit recorded for this record.</p>}
        </section>
    )
}

/** Whether any number of an evaluated point is shown rounded. */
function pointRounded(point: NonNullable<ThermoRecord["points"]>[number]): boolean {
    return [
        formatQuantity("thermo_temperature_k", point.temperature_k), formatQuantity("thermo_cp_j_mol_k", point.cp_j_mol_k),
        formatQuantity("thermo_point_h_kj_mol", point.h_kj_mol), formatQuantity("thermo_point_s_j_mol_k", point.s_j_mol_k),
        formatQuantity("thermo_point_g_kj_mol", point.g_kj_mol),
    ].some((quantity) => quantity?.full !== undefined)
}

function PointsBlock({ points, thermoRef, idSuffix = "" }: { points: ThermoRecord["points"] | null; thermoRef: string; idSuffix?: string }) {
    const regionLabel = useRegionLabel("Evaluated thermo points", thermoRef, idSuffix)
    return (
        <section aria-labelledby={`points-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`points-${thermoRef}${idSuffix}`}>Evaluated points</h4>
            {points && points.length > 0 ? (
                <Disclosure summary={`${points.length} temperature point${points.length === 1 ? "" : "s"}`}>
                    <TableScroll label={regionLabel} className="table-scroll--compact">
                        <table className="data-table" aria-label="Evaluated thermo points">
                            <thead>
                                <tr>
                                    <th scope="col">T (K)</th>
                                    {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                                    <th className="t-preserve-case" scope="col">Cp (J/mol·K)</th>
                                    <th className="t-preserve-case" scope="col">H (kJ/mol)</th>
                                    <th className="t-preserve-case" scope="col">S (J/mol·K)</th>
                                    <th className="t-preserve-case" scope="col">G (kJ/mol)</th>
                                </tr>
                            </thead>
                            <tbody>
                                {points.map((point, index) => (
                                    <tr key={`${thermoRef}-point-${index}`}>
                                        <td className="num" data-label="T (K)"><QuantityValue value={formatQuantity("thermo_temperature_k", point.temperature_k, null)} /></td>
                                        <td className="num" data-label="Cp (J/mol·K)"><QuantityValue value={formatQuantity("thermo_cp_j_mol_k", point.cp_j_mol_k, null)} /></td>
                                        <td className="num" data-label="H (kJ/mol)"><QuantityValue value={formatQuantity("thermo_point_h_kj_mol", point.h_kj_mol, null)} /></td>
                                        <td className="num" data-label="S (J/mol·K)"><QuantityValue value={formatQuantity("thermo_point_s_j_mol_k", point.s_j_mol_k, null)} /></td>
                                        <td className="num" data-label="G (kJ/mol)"><QuantityValue value={formatQuantity("thermo_point_g_kj_mol", point.g_kj_mol, null)} /></td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </TableScroll>
                    {points.some(pointRounded) && <p className="note">{ROUNDED_NOTE}</p>}
                </Disclosure>
            ) : <p className="empty-projection">No evaluated points recorded for this record.</p>}
        </section>
    )
}

// Real labels, not field names with underscores swapped for spaces --
// "SCF stability check" reads; "scf stability" does not. Any checklist key
// this map hasn't seen yet still renders (a stripped/spaced fallback,
// `evidenceCheckLabel` below) rather than being silently dropped.
const EVIDENCE_CHECK_LABELS: Record<string, string> = {
    has_source_calculations: "source calculations",
    has_statmech_source: "statmech source",
    has_frequency_evidence: "frequency evidence",
    has_sp_or_energy_evidence: "SP or energy evidence",
    has_temperature_dependent_model: "temperature-dependent model",
    has_uncertainty: "uncertainty",
    has_geometry_validation: "geometry validation",
    has_scf_stability: "SCF stability check",
}

function evidenceCheckLabel(key: string): string {
    return EVIDENCE_CHECK_LABELS[key] ?? key.replace(/^has_/, "").replaceAll("_", " ")
}

function ThermoRecordEvidence({ record, idSuffix = "" }: { record: ThermoRecord; idSuffix?: string }) {
    const warnings = useContext(ThermoWarningsContext)
    return (
        <RecordEvidenceBlocks
            trust={record.trust}
            assessments={record.assessments}
            warnings={warningsForRecord(warnings, record.thermo_ref)}
            idBase={`${record.thermo_ref}${idSuffix}`}
            noun="thermo record"
            recordRef={record.thermo_ref}
            showReviewStatus={false}
        />
    )
}

function EvidenceCompletenessBlock({ completeness, thermoRef, idSuffix = "" }: {
    completeness: ThermoRecord["evidence_completeness"] | null
    thermoRef: string
    idSuffix?: string
}) {
    // Consistent with `NasaBlock`/`Nasa9Block`/`WilhoitBlock`/`PointsBlock`:
    // an absent block renders its own heading and an explicit "not
    // recorded" line, never a silently missing section. In practice this
    // field is always present on the wire (`evidence_completeness:
    // EvidenceCompletenessBreakdown`, not `| None`, per
    // `scientific_thermo.py`) — this branch is defensive, not a real
    // absence this client expects to see.
    if (!completeness) {
        return (
            <section aria-labelledby={`completeness-${thermoRef}${idSuffix}`}>
                <h4 className="model-block-heading" id={`completeness-${thermoRef}${idSuffix}`}>Evidence completeness</h4>
                <p className="empty-projection">No evidence-completeness breakdown recorded for this record.</p>
            </section>
        )
    }
    // The score already conveys how many of eight booleans are satisfied;
    // enumerating every "Present" row alongside it repeats that number one
    // check at a time and buries the two checks that matter. Name only
    // what's FALSE by default -- the full checklist stays reachable behind
    // a disclosure, never enumerated by default.
    const missing = Object.entries(completeness.checklist).filter(([, value]) => !value).map(([key]) => key)
    return (
        <section aria-labelledby={`completeness-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`completeness-${thermoRef}${idSuffix}`}>
                Evidence completeness ({completeness.score} / {completeness.max})
            </h4>
            {missing.length === 0 ? (
                <p className="note">Every evidence-completeness check is satisfied.</p>
            ) : (
                <p className="evidence-missing">
                    Missing:{" "}
                    {missing.map((key) => <span key={key} className="value-pill value-pill--muted">{evidenceCheckLabel(key)}</span>)}
                </p>
            )}
            <Disclosure className="evidence-full-checklist" summary={`Full checklist (${Object.keys(completeness.checklist).length})`}>
                <ul className="checklist">
                    {Object.entries(completeness.checklist).map(([key, value]) => (
                        <li key={key}>{value ? "Present" : "Absent"} — {evidenceCheckLabel(key)}</li>
                    ))}
                </ul>
            </Disclosure>
        </section>
    )
}

type CalcRefRow = { labels: string[]; ref: string }

/**
 * Primary/frequency/single-point calculation refs, merged into one row per
 * DISTINCT calculation. An SP-from-optimization record routinely cites the
 * SAME calculation as both its `primary_calculation` and its
 * `sp_calculation_ref` (see `feedback_sp_vs_opt_energy`: "use opt energy as
 * SP when LOTs match") -- printing that one calculation ref under two
 * separate headings reads as though the record cited two different
 * calculations that simply happen to match, not one calculation serving
 * two roles. Each DISTINCT ref gets exactly one row here, labelled with
 * every role it fills, joined "/"; a role whose own ref is `null` keeps
 * its own separate row, stating "none" plainly rather than being
 * folded into a group it was never actually part of.
 */
function provenanceCalculationRows(provenance: NonNullable<ThermoRecord["provenance"]>): { rows: CalcRefRow[]; missing: string[] } {
    const fields: Array<{ label: string; ref: string | null }> = [
        { label: "Primary calculation", ref: provenance.primary_calculation?.calculation_ref ?? null },
        { label: "Frequency calculation", ref: provenance.freq_calculation_ref ?? null },
        { label: "Single-point calculation", ref: provenance.sp_calculation_ref ?? null },
    ]
    const rows: CalcRefRow[] = []
    const missing: string[] = []
    for (const field of fields) {
        if (!field.ref) { missing.push(field.label); continue }
        const existing = rows.find((row) => row.ref === field.ref)
        if (existing) existing.labels.push(field.label)
        else rows.push({ labels: [field.label], ref: field.ref })
    }
    return { rows, missing }
}

function calculationWordsForLabels(labels: readonly string[]): string {
    const text = labels.join(" ").toLowerCase()
    if (text.includes("freq")) return calculationWords("freq")
    if (text.includes("single") || text.includes("sp ")) return calculationWords("sp")
    return "Calculation"
}

function CalculationProvenanceRows({ provenance }: { provenance: NonNullable<ThermoRecord["provenance"]> }) {
    const { rows, missing } = provenanceCalculationRows(provenance)
    return (
        <>
            {rows.map((row) => (
                <div key={row.ref}>
                    <dt>{row.labels.join(" / ")}</dt>
                    <dd><RecordLink kind="calculation" to={`/calculations/${row.ref}`} label={calculationWordsForLabels(row.labels)} /></dd>
                </div>
            ))}
            {missing.map((label) => (
                <div key={label}><dt>{label}</dt><dd>none</dd></div>
            ))}
        </>
    )
}

function ProvenanceBlock({ provenance, productLevels, thermoRef, idSuffix = "" }: {
    provenance: ThermoRecord["provenance"] | null
    productLevels: ProductLevels
    thermoRef: string
    idSuffix?: string
}) {
    // Same consistency rule as `EvidenceCompletenessBlock` above — always
    // present on the wire per `ThermoProvenance` (not `| None`), so this
    // branch is defensive.
    if (!provenance) {
        return (
            <section aria-labelledby={`provenance-${thermoRef}${idSuffix}`}>
                <h4 className="model-block-heading" id={`provenance-${thermoRef}${idSuffix}`}>Provenance</h4>
                <p className="empty-projection">No provenance block recorded for this record.</p>
            </section>
        )
    }
    // `productLevels` renders the levels: ALWAYS three labelled lines
    // (Geometry/Frequencies/Energy), agreeing or not; see
    // `components/ProductLevels.tsx`'s own header comment.
    // "none" = the record links to no calculation and no statmech, so there is
    // nothing these fields could come from. "not recorded" = something
    // is linked but this field on it is NULL.
    const noLinkLabel = !provenance.primary_calculation && !provenance.statmech_ref ? "none" : "not recorded"
    return (
        <section aria-labelledby={`provenance-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`provenance-${thermoRef}${idSuffix}`}>Provenance</h4>
            <dl className="kv-list">
                <ProductLevelsFact levels={productLevels} />
                <div>
                    <dt>Software</dt>
                    <dd>{softwareLabel(provenance.software_release) ?? "not recorded"}</dd>
                </div>
                <div>
                    <dt>Workflow tool</dt>
                    <dd>{toolReleaseLabel(provenance.workflow_tool_release) ?? "not recorded"}</dd>
                </div>
                <CalculationProvenanceRows provenance={provenance} />
                {/* No dedicated statmech detail page exists in this project (see the
                    module docstring), so this stays plain text rather than a dead link. */}
                <div><dt>Statmech</dt><dd>{provenance.statmech_ref ? "linked" : "none"}</dd></div>
                <div>
                    <dt>Conformer</dt>
                    <dd>
                        {provenance.conformer_group_ref
                            ? <RecordLink kind="conformer-group" to={`/conformer-groups/${provenance.conformer_group_ref}`} label={conformerGroupWords()} />
                            : noLinkLabel}
                    </dd>
                </div>
            </dl>
        </section>
    )
}

function GroupAdditivityBlock({ groupAdditivity, thermoRef, idSuffix = "" }: {
    groupAdditivity: ThermoRecord["group_additivity"] | null
    thermoRef: string
    idSuffix?: string
}) {
    const regionLabel = useRegionLabel("Group-additivity components", thermoRef, idSuffix)
    // `group_additivity` genuinely is `null` on the wire for any record
    // that isn't an estimated thermo with an attached GA breakdown. Unlike
    // nasa/nasa9/wilhoit/points -- which are the four possible SHAPES of
    // the one model every thermo record declares via its own `model_kind`,
    // so an empty box for the other three is at least pointing at a real
    // classification the record chose not to use -- group-additivity is a
    // scheme only an estimated record ever has at all. An empty
    // "Group-additivity estimation" box on a `nasa`/computed record (the
    // common case) answers a question that record was never going to
    // answer; this section renders nothing rather than that box.
    if (!groupAdditivity) return null
    return (
        <section aria-labelledby={`ga-${thermoRef}${idSuffix}`}>
            <h4 className="model-block-heading" id={`ga-${thermoRef}${idSuffix}`}>Group-additivity estimation</h4>
            <dl className="kv-list">
                {/* The scheme's name, version and code commit, and each component's group label, are
                    free text a depositor typed: none of them is printed. The scheme is identified by its ref. */}
                <div><dt>Scheme ref</dt><dd>{groupAdditivity.scheme_ref}</dd></div>
            </dl>
            {groupAdditivity.components && groupAdditivity.components.length > 0 && (
                <TableScroll label={regionLabel} className="table-scroll--compact">
                    <table className="data-table" aria-label="Group-additivity components">
                        <thead>
                            <tr>
                                <th scope="col">Group</th>
                                <th scope="col">Kind</th>
                                <th scope="col">Count</th>
                                {/* `.t-preserve-case` keeps these symbols and units in their own case. */}
                                <th className="t-preserve-case" scope="col">H298 contribution (kJ/mol)</th>
                                <th className="t-preserve-case" scope="col">S298 contribution (J/mol·K)</th>
                            </tr>
                        </thead>
                        <tbody>
                            {groupAdditivity.components.map((component, index) => (
                                <tr key={`${thermoRef}-ga-${index}`}>
                                    <td className="num" data-label="Group">{index + 1}</td>
                                    <td data-label="Kind">{component.component_kind}</td>
                                    <td className="num" data-label="Count">{component.count}</td>
                                    <td className="num" data-label="H298 contribution (kJ/mol)">{component.h298_contribution_kj_mol ?? "not recorded"}</td>
                                    <td className="num" data-label="S298 contribution (J/mol·K)">{component.s298_contribution_j_mol_k ?? "not recorded"}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </TableScroll>
            )}
        </section>
    )
}

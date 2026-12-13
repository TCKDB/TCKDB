import type { ReactNode } from "react"
import { RecordLink } from "../components/RecordLink"
import { useParams } from "react-router-dom"
// See `ReactionEntryPage.tsx`'s own import-header comment for why these two
// are imported directly here rather than relied on transitively: this page
// hand-builds its identity-header markup (no `record_entry`-shaped branch
// on the shared `RecordIdentityHeader` component) the same way that page
// does, and `evidence-checklist.css`/`refs-disclosure.css` are each already
// self-imported by the component that needs them.
import "../conformer-group.css"
import "../record-identity-header.css"
import type { NetworkChannel, NetworkFullRecord, ReactionEntryLite } from "../api/networkEntryApi"
import { loadNetworkEntry, loadNetworkFitsReference, loadNetworkFitsReferenceCount, loadNetworkSolvesReference } from "../api/networkEntryApi"
import { Disclosure } from "../components/Disclosure"
import { EvidenceChecklist } from "../components/EvidenceChecklist"
import { QuantityValue } from "../components/QuantityValue"
import { Lede } from "../components/Lede"
import { NetworkKtpHeatmap } from "../components/NetworkKtpHeatmap"
import { NetworkDiagram } from "../components/NetworkDiagram"
import { NetworkMap } from "../components/NetworkMap"
import { NetworkChannelsTable, NetworkStatesTable, ReferenceFitsTable, ReferenceSolvesTable } from "../components/NetworkTables"
import { ReferenceTier } from "../components/ReferenceTier"
import { ReviewChip } from "../components/ReviewChip"
import { PageShell } from "../components/PageShell"
import { DepositWarningsPanel } from "../components/DepositWarningsPanel"
import { RecordMap } from "../components/RelationshipMap"
import { networkNodes } from "../domain/recordMapNodes"
import { SectionHeading } from "../components/PageSections"
import { RecordStatus } from "../components/RecordStatus"
import { CopyButton, RefsDisclosure, type RefEntry } from "../components/RefsDisclosure"
import { ReviewNote } from "../components/ReviewNote"
import { formatQuantity } from "../domain/quantityFormat"
import { computeSpeciesEnergyCoverage, solveEnergySourceSentence, STATE_ENERGY_ORDER_NOTE } from "../domain/networkEnergyCoverage"
import { networkEnergySentence, networkLede } from "../domain/networkLede"
import { reviewPillClass } from "../domain/reviewPillFormat"
import { useScientificRecord } from "../hooks/useScientificRecord"
import { LiteratureCitation } from "../components/LiteratureCitation"
import { useDocumentTitle } from "../hooks/useDocumentTitle"
import { TableScroll } from "../components/TableScroll"
import { LicenceLabel } from "../components/LicenceLabel"
import { LicenceNoticesFor } from "../components/LicenceNotices"
import { licenceWords } from "../domain/licenceWords"
import { writtenEquation } from "../domain/reactionEquation"

/**
 * `/networks/:networkRef` -- identity, the network map and energy levels with their tables, the k(T,P) heat map, reactions, energies,
 * evidence and review.
 */
export default function NetworkEntryPage() {
    const { networkRef = "" } = useParams<{ networkRef: string }>()
    const state = useScientificRecord(networkRef, loadNetworkEntry)

    if (state.status === "ready") return <EntryDetail record={state.record} />
    return (
        <RecordStatus
            state={state}
            ref={networkRef}
            kind="pressure-dependent network"
            loadingDetail="Retrieving the deposited network, its states, channels, solve and reaction membership."
        />
    )
}

function statusLabel(status: string): string {
    return status.replaceAll("_", " ")
}

function formatKjMol(value: number): string {
    return `${value.toFixed(3)} kJ/mol`
}

function softwareText(release: { software: string; version?: string | null } | null): string {
    if (!release) return ""
    return release.version ? `${release.software} ${release.version}` : release.software
}

function EntryDetail({ record }: { record: NetworkFullRecord }) {
    useDocumentTitle("Pressure-dependent network")
    const { network } = record
    const solves = record.solves
    // A fact of "the" solve is stated per solve when there are several, never read off the first one.
    const perSolve = (read: (solve: (typeof solves)[number]) => string | null | undefined): ReactNode => {
        if (solves.length === 0) return <span className="record-identity-absent-inline">not recorded</span>
        if (solves.length === 1) return read(solves[0]) ?? <span className="record-identity-absent-inline">not recorded</span>
        return solves.map((solve, index) => (
            <span key={solve.network_solve_ref}>
                {index > 0 && "; "}{read(solve) ?? "not recorded"} {`(solve ${index + 1} of ${solves.length})`}
            </span>
        ))
    }
    // Every deposited solve is listed; with several, each says which of how many it is (none is preferred).
    const solveRefs: RefEntry[] = record.solves.map((solve, index) => ({
        label: record.solves.length > 1 ? `Network solve ${index + 1} of ${record.solves.length}` : "Network solve",
        value: solve.network_solve_ref,
    }))

    const refs: RefEntry[] = [
        ...solveRefs,
        ...(record.workflow_tool_release?.workflow_tool_release_ref
            ? [{ label: "Workflow tool release", value: record.workflow_tool_release.workflow_tool_release_ref }]
            : []),
    ]

    const energySentence = networkEnergySentence(record.stateEnergies, record.channelBarriers)

    const mapNodes = networkNodes({
        speciesEntryRefs: record.speciesEntryRefs,
        reactionEntryRefs: Object.keys(record.reactionEntries),
        solveCount: solves.length,
    })

    return (
        <section className="conformer-page tse-page">
            <PageShell
                side={<RecordMap selfKind="network" selfLabel="This network" nodes={mapNodes} />}
                identity={(
                    <header className="basin-header">
                        <div className="record-identity-header">
                            <div className="record-identity-kicker-row">
                                <span className="t-kicker record-identity-kicker">Pressure-dependent network</span>
                                <ReviewChip status={network.review.status} />
                            </div>
                            {/* `network.name` and `network.description` are depositor
                                prose and are not printed (house rule): the heading is a
                                TCKDB noun, the network is identified by its ref below. */}
                            <h1 className="t-display-2 record-identity-title">Pressure-dependent network</h1>
                            <Lede>{networkLede({ states: record.evidence_summary.state_count, channels: record.evidence_summary.channel_count, rates: record.evidence_summary.kinetics_count })}</Lede>
                            <div className="record-identity-known">
                                <dl className="kv-list record-identity-facts">
                                    <div>
                                        <dt>Network ref</dt>
                                        <dd className="record-identity-fact-copyable">
                                            <code className="data">{network.network_ref}</code>
                                            <CopyButton value={network.network_ref} label="Network ref" srLabel="value" />
                                        </dd>
                                    </div>
                                    <div>
                                        <dt>Solve temperature range</dt>
                                        <dd>
                                            {network.solve_temperature_min_k != null && network.solve_temperature_max_k != null
                                                ? <code className="data"><QuantityValue value={formatQuantity("thermo_temperature_k", network.solve_temperature_min_k, null)} />–<QuantityValue value={formatQuantity("thermo_temperature_k", network.solve_temperature_max_k, null)} /> K</code>
                                                : <span className="record-identity-absent-inline">not recorded</span>}
                                        </dd>
                                    </div>
                                    <div>
                                        <dt>Solve pressure range</dt>
                                        <dd>
                                            {network.solve_pressure_min_bar != null && network.solve_pressure_max_bar != null
                                                ? <code className="data">{`${network.solve_pressure_min_bar}–${network.solve_pressure_max_bar} bar`}</code>
                                                : <span className="record-identity-absent-inline">not recorded</span>}
                                        </dd>
                                    </div>
                                    <div>
                                        <dt>Licence (solve)</dt>
                                        <dd>
                                            {record.solveLicense && licenceWords(record.solveLicense.identifier)
                                                ? <LicenceLabel license={record.solveLicense} />
                                                : <span className="record-identity-absent-inline">not stated</span>}
                                        </dd>
                                    </div>
                                    <div><dt>ME method</dt><dd>{perSolve((solve) => solve.me_method)}</dd></div>
                                    <div><dt>Interpolation model</dt><dd>{perSolve((solve) => solve.interpolation_model)}</dd></div>
                                    <div><dt>Software (solve)</dt><dd>{record.software_release ? softwareText(record.software_release) : <span className="record-identity-absent-inline">not recorded</span>}</dd></div>
                                    <div><dt>Workflow tool</dt><dd>{record.workflow_tool_release ? softwareText({ software: record.workflow_tool_release.workflow_tool, version: record.workflow_tool_release.version }) : <span className="record-identity-absent-inline">not recorded</span>}</dd></div>
                                    <div><dt>Literature</dt><dd>{record.literature ? <LiteratureCitation literature={record.literature} /> : <span className="record-identity-absent-inline">not recorded</span>}</dd></div>
                                </dl>
                            </div>
                        </div>
                        <RefsDisclosure refs={refs} />
                    </header>
                )}
            >
                <LicenceNoticesFor response={{ license_notices: record.licenseNotices }} />
                <section className="ledger-section" aria-labelledby="map-heading">
                    <SectionHeading id="map-heading">Network map</SectionHeading>
                    <NetworkMap states={record.states} channels={record.channels} channelBarriers={record.channelBarriers} />
                    <SectionHeading id="energy-levels-heading" subsection>Energy levels</SectionHeading>
                    <NetworkDiagram
                        states={record.states}
                        channels={record.channels}
                        stateEnergies={record.stateEnergies}
                        channelBarriers={record.channelBarriers}
                        solveRefs={record.solves.map((solve) => solve.network_solve_ref)}
                        unavailable={record.solveEnergiesUnavailable}
                    />
                    <NetworkStatesTable states={record.states} />
                    <NetworkChannelsTable channels={record.channels} states={record.states} />
                </section>

                <section className="ledger-section" aria-labelledby="ktp-heading">
                    <SectionHeading id="ktp-heading">k(T,P)</SectionHeading>
                    <NetworkKtpHeatmap key={network.network_ref} networkRef={network.network_ref} network={network} channels={record.channels} states={record.states} />
                </section>

                <section className="ledger-section" aria-labelledby="reactions-heading">
                    <SectionHeading id="reactions-heading">Reactions</SectionHeading>
                    <ReactionsSection channels={record.channels} reactionEntries={record.reactionEntries} totalChannels={record.evidence_summary.channel_count} />
                </section>

                <section className="ledger-section" aria-labelledby="energy-heading">
                    <SectionHeading id="energy-heading">Energies</SectionHeading>
                    {energySentence && <p className="t-body section-intro">{energySentence}</p>}
                    <Disclosure summary="Energy coverage">
                        <EnergyCoverageCard record={record} />
                    </Disclosure>
                </section>

                {(record.referenceTier?.not_shown ?? 0) > 0 && (
                    <section className="ledger-section" aria-labelledby="reference-heading">
                        <SectionHeading id="reference-heading">Reported solves and fits</SectionHeading>
                        <NetworkReferenceTier networkRef={network.network_ref} solvesTier={record.referenceTier} />
                    </section>
                )}

                <section className="ledger-section" aria-labelledby="evidence-heading">
                    <SectionHeading id="evidence-heading">Evidence on this network</SectionHeading>
                    <EvidenceChecklist
                        heading="Evidence on this network"
                        rows={[
                            { label: "Participant species", value: record.evidence_summary.species_count ? `${record.evidence_summary.species_count} deposited` : "none deposited", tone: record.evidence_summary.species_count ? "pill" : "pill-muted" },
                            { label: "States", value: record.evidence_summary.state_count ? `${record.evidence_summary.state_count} deposited` : "none deposited", tone: record.evidence_summary.state_count ? "pill" : "pill-muted" },
                            { label: "Channels", value: record.evidence_summary.channel_count ? `${record.evidence_summary.channel_count} deposited` : "none deposited", tone: record.evidence_summary.channel_count ? "pill" : "pill-muted" },
                            {
                                label: "Elementary reactions (microreactions)",
                                value: record.evidence_summary.reaction_count ? `${record.evidence_summary.reaction_count} deposited` : "none deposited",
                                tone: record.evidence_summary.reaction_count ? "pill" : "pill-muted",
                                ...(record.evidence_summary.reaction_count ? { to: "#reactions-heading" } : {}),
                            },
                            { label: "Network solves", value: record.evidence_summary.solve_count ? `${record.evidence_summary.solve_count} deposited` : "none deposited", tone: record.evidence_summary.solve_count ? "pill" : "pill-muted" },
                            { label: "Kinetics fits", value: record.evidence_summary.kinetics_count ? `${record.evidence_summary.kinetics_count} deposited` : "none deposited", tone: record.evidence_summary.kinetics_count ? "pill" : "pill-muted" },
                            { label: "Source calculations", value: record.evidence_summary.source_calculation_count ? `${record.evidence_summary.source_calculation_count} deposited` : "none deposited", tone: record.evidence_summary.source_calculation_count ? "pill" : "pill-muted" },
                            { label: "Chebyshev model", value: record.evidence_summary.has_chebyshev ? "present" : "not deposited", tone: record.evidence_summary.has_chebyshev ? "pill" : "pill-muted" },
                            { label: "PLOG model", value: record.evidence_summary.has_plog ? "present" : "not deposited", tone: record.evidence_summary.has_plog ? "pill" : "pill-muted" },
                            { label: "Point kinetics (single-pressure Arrhenius)", value: record.evidence_summary.has_point_kinetics ? "present" : "none deposited", tone: record.evidence_summary.has_point_kinetics ? "pill" : "pill-muted" },
                        ]}
                        note={`Counts reflect what this network's own record carries today, not an assumption about the underlying chemistry. "None deposited" describes the archive, not the chemistry.`}
                    />
                </section>

                <DepositWarningsPanel
                    warnings={record.depositWarnings}
                    recordRef={network.network_ref}
                    labelForRef={(ref) => (record.solves.some((solve) => solve.network_solve_ref === ref) ? "Network solve" : "Another record")}
                    className="ledger-section"
                />

                <section className="ledger-section" aria-labelledby="review-heading">
                    <SectionHeading id="review-heading">Review</SectionHeading>
                    <EvidenceChecklist
                        heading="Network review"
                        summary={`${record.review_summary.total} joined record${record.review_summary.total === 1 ? "" : "s"}`}
                        rows={[
                            { label: "Approved", value: record.review_summary.approved },
                            { label: "Under review", value: record.review_summary.under_review },
                            { label: "Not reviewed", value: record.review_summary.not_reviewed },
                            { label: "Deprecated", value: record.review_summary.deprecated },
                            { label: "Rejected", value: record.review_summary.rejected },
                            { label: "Total", value: record.review_summary.total },
                        ]}
                        note="This count reflects the network's own review record only. States, channels and kinetics fits carry no independent review status of their own today, so there is nothing further to add."
                    />
                    {/* The curator's stated reason for a status, when one was
                        recorded -- for the network's own review AND, separately,
                        its solve's (a distinct record, `network_solve`, with its
                        own review row). Renders nothing when absent (`ReviewNote`'s
                        own contract); not gated on either record's status. */}
                    <ReviewNote note={network.review.note} label="Network review note" />
                    {solves.map((solve) => (
                        <ReviewNote key={solve.network_solve_ref} note={solve.review.note} label={solves.length > 1 ? `Network solve review note (${solve.network_solve_ref})` : "Network solve review note"} />
                    ))}
                </section>
            </PageShell>
        </section>
    )
}

// ---------------------------------------------------------------------------
// Energy coverage
// ---------------------------------------------------------------------------

function speciesThermoSentence(withThermo: number, total: number): string {
    if (total === 0) {
        return "This network's states name no participant species entries to check for thermochemistry."
    }
    if (withThermo === 0) {
        return `No thermochemistry is deposited: none of the ${total} participant species entries carry a thermo (H298) record.`
    }
    if (withThermo === total) {
        return `Every one of the ${total} participant species entries carries a thermo (H298) record.`
    }
    return `${withThermo} of the ${total} participant species entries carry a thermo (H298) record.`
}

/**
 * The solves and fits left out as reference tier, each with its own count line and block. A reference fit takes its tier
 * from its solve, so the fits are counted (one small read) only when reference solves exist.
 */
function NetworkReferenceTier({ networkRef, solvesTier }: { networkRef: string; solvesTier: NetworkFullRecord["referenceTier"] }) {
    const fitsCount = useScientificRecord(networkRef, loadNetworkFitsReferenceCount)
    return (
        <>
            <ReferenceTier
                section="solves"
                label="Reference network solves"
                caption="Solves"
                tier={solvesTier}
                listRef={networkRef}
                load={loadNetworkSolvesReference}
                itemsOf={(page) => page.reference_records ?? []}
                noun="reported solve"
                heading="Reported solves (not TCKDB scientific record)"
            >
                {(items, offset) => <ReferenceSolvesTable solves={items} offset={offset} />}
            </ReferenceTier>
            <ReferenceTier
                section="fits"
                label="Reference network fits"
                caption="Fits"
                tier={fitsCount.status === "ready" ? fitsCount.record : null}
                listRef={networkRef}
                load={loadNetworkFitsReference}
                itemsOf={(page) => page.reference_records ?? []}
                noun="reported fit"
                heading="Reported fits (not TCKDB scientific record)"
            >
                {(items, offset) => <ReferenceFitsTable fits={items} offset={offset} />}
            </ReferenceTier>
        </>
    )
}

/** Which solve the sentence about solve energies is about: the one solve, or the first of several (named, and not preferred). */
function solveSubject(solveRefs: readonly string[]): string {
    if (solveRefs.length <= 1) return "This network's own solve"
    return `The first of this network's ${solveRefs.length} solves (${solveRefs[0]}; none is preferred)`
}

function solveEnergySentence(solveRefs: readonly string[], stateCovered: number, stateTotal: number, barrierCovered: number, channelTotal: number): string | null {
    if (stateCovered === 0 && barrierCovered === 0) return null
    return `${solveSubject(solveRefs)} carries an energy for ${stateCovered} of ${stateTotal} states and a forward and reverse barrier for ${barrierCovered} of ${channelTotal} channels.`
}

/** The channel's 1-based position in the served list, as the map and the other tables number it. */
function channelNumber(channels: NetworkChannel[], channelKey: string): ReactNode {
    const index = channels.findIndex((channel) => channel.channel_key === channelKey)
    return index < 0 ? <span className="record-identity-absent-inline">not on a listed channel</span> : <code className="data">{index + 1}</code>
}

function EnergyCoverageCard({ record }: { record: NetworkFullRecord }) {
    const speciesCoverage = computeSpeciesEnergyCoverage(record.speciesEntryRefs, record.speciesThermoPresence)
    const stateEnergies = record.stateEnergies ?? []
    const channelBarriers = record.channelBarriers ?? []
    const stateTotal = record.evidence_summary.state_count
    const channelTotal = record.evidence_summary.channel_count
    const solveSentence = solveEnergySentence(record.solves.map((solve) => solve.network_solve_ref), stateEnergies.length, stateTotal, channelBarriers.length, channelTotal)

    const stateLabelByHash = new Map(record.states.map((state) => [state.composition_hash, state.composition.state_label]))
    const solveSource = solveEnergySourceSentence(record.solves.map((solve) => solve.network_solve_ref))
    const sortedStateEnergies = [...stateEnergies].sort((a, b) => a.energy_kj_mol - b.energy_kj_mol)

    return (
        <div id="energy-coverage">
            <p className="t-body" style={{ margin: 0 }}>{speciesThermoSentence(speciesCoverage.withThermo, speciesCoverage.total)}</p>
            {solveSentence && <p className="t-body" style={{ margin: ".6rem 0 0" }}>{solveSentence}</p>}
            {record.solveEnergiesUnavailable && (
                // Read failure, not an absence. Without this the page would
                // render identically to a network that deposited no solve
                // energies at all, which understates the archive -- the same
                // conflation the sentence above exists to prevent.
                <p className="t-body" style={{ margin: ".6rem 0 0" }}>
                    This network has a solve, but its energies could not be read here. That is not a statement that none were deposited.
                </p>
            )}
            {(stateEnergies.length > 0 || channelBarriers.length > 0) && (
                <>
                    {solveSource && <p className="t-body" style={{ margin: "0 0 .6rem" }}>{solveSource}</p>}
                    {stateEnergies.length > 0 && (
                        <>
                            <p className="t-heading-2" style={{ font: "var(--type-heading-2-font)", margin: "0 0 .5rem" }}>{`States — ${stateEnergies.length} of ${stateTotal}`}</p>
                            <p className="note state-energy-order-note">{STATE_ENERGY_ORDER_NOTE}</p>
                            <TableScroll label="Solve-internal state energies">
                                <table className="data-table" aria-label="Solve-internal state energies">
                                    <thead><tr><th scope="col">State</th><th scope="col">Relative energy</th><th scope="col">Source calculation</th></tr></thead>
                                    <tbody>
                                        {sortedStateEnergies.map((row) => (
                                            <tr key={row.state_composition_hash}>
                                                <td data-label="State">{stateLabelByHash.get(row.state_composition_hash) || "unresolved state"}</td>
                                                <td className="num" data-label="Relative energy">{formatKjMol(row.energy_kj_mol)}</td>
                                                <td data-label="Source calculation">
                                                    {row.source_calculation_ref
                                                        ? <RecordLink kind="calculation" to={`/calculations/${row.source_calculation_ref}`} label="Calculation" />
                                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </TableScroll>
                        </>
                    )}
                    {channelBarriers.length > 0 && (
                        <>
                            <p className="t-heading-2" style={{ font: "var(--type-heading-2-font)", margin: "1.1rem 0 .5rem" }}>{`Channel barriers — ${channelBarriers.length} of ${channelTotal}`}</p>
                            <TableScroll label="Solve-internal channel barriers">
                                <table className="data-table" aria-label="Solve-internal channel barriers">
                                    <thead><tr><th scope="col">Channel</th><th scope="col">Forward barrier</th><th scope="col">Reverse barrier</th><th scope="col">Source calculation</th></tr></thead>
                                    <tbody>
                                        {channelBarriers.map((row) => (
                                            <tr key={row.channel_key}>
                                                <td data-label="Channel">{channelNumber(record.channels, row.channel_key)}</td>
                                                <td className="num" data-label="Forward barrier">{formatKjMol(row.forward_barrier_kj_mol)}</td>
                                                <td className="num" data-label="Reverse barrier">{formatKjMol(row.reverse_barrier_kj_mol)}</td>
                                                <td data-label="Source calculation">
                                                    {row.source_calculation_ref
                                                        ? <RecordLink kind="calculation" to={`/calculations/${row.source_calculation_ref}`} label="Calculation" />
                                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </TableScroll>
                        </>
                    )}
                </>
            )}
        </div>
    )
}

// ---------------------------------------------------------------------------
// Reactions
// ---------------------------------------------------------------------------

type ReactionRow = {
    channelKey: string | null
    /** 1-based position in the served channel list -- what the page prints in place of the
     *  depositor-typed `channel_key` (house rule). */
    channelNumber: number
    pathKind: string
    transitionStateEntryRef: string | null
    reactionEntryRef: string
    entry: ReactionEntryLite | undefined
}

function buildReactionRows(channels: NetworkChannel[], reactionEntries: Record<string, ReactionEntryLite>): ReactionRow[] {
    return channels.flatMap((channel, channelIndex) => channel.microreactions.map((micro) => ({
        channelKey: channel.channel_key ?? null,
        channelNumber: channelIndex + 1,
        pathKind: micro.path_kind,
        transitionStateEntryRef: micro.transition_state_entry_ref ?? null,
        reactionEntryRef: micro.reaction_entry_ref,
        entry: reactionEntries[micro.reaction_entry_ref],
    })))
}

function ReactionsSection({ channels, reactionEntries, totalChannels }: {
    channels: NetworkChannel[]
    reactionEntries: Record<string, ReactionEntryLite>
    totalChannels: number
}) {
    const rows = buildReactionRows(channels, reactionEntries)
    const channelsWithReaction = channels.filter((channel) => channel.microreactions.length > 0).length
    const barrierlessCount = rows.filter((row) => row.pathKind === "barrierless").length
    const withoutReaction = totalChannels - channelsWithReaction

    if (rows.length === 0) {
        return <p className="empty-projection">No channel on this network names a deposited elementary reaction.</p>
    }

    return (
        <>
            <p className="t-body section-intro">
                {`${channelsWithReaction} of ${totalChannels} channels name a deposited reaction; ${barrierlessCount} are barrierless.${withoutReaction > 0 ? ` ${withoutReaction} name none.` : ""}`}
            </p>
            <TableScroll label="Reaction entries admitted to this network">
                <table className="data-table" aria-label="Reaction entries admitted to this network">
                    <thead>
                        <tr>
                            <th scope="col">Equation (as deposited)</th>
                            <th scope="col">Channel</th>
                            <th scope="col">Path kind</th>
                            <th scope="col">Transition state</th>
                            <th scope="col">Review</th>
                            <th scope="col">Entry</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((row) => (
                            <tr key={`${row.channelKey ?? "unkeyed"}-${row.reactionEntryRef}`} id={`reaction-row-${row.reactionEntryRef}`}>
                                <td data-label="Equation">
                                    {row.entry ? <code className="data">{writtenEquation(row.entry.equation)}</code> : <span className="record-identity-absent-inline">not recorded</span>}
                                </td>
                                <td data-label="Channel">
                                    <code className="data">{row.channelNumber}</code>
                                </td>
                                <td data-label="Path kind">{statusLabel(row.pathKind)}</td>
                                <td data-label="Transition state">
                                    {row.transitionStateEntryRef
                                        ? <RecordLink kind="transition-state" to={`/transition-state-entries/${row.transitionStateEntryRef}`} label="Transition state" context={`channel ${row.channelNumber}`} />
                                        : <span className="record-identity-absent-inline">{row.pathKind === "barrierless" ? "none — barrierless" : "not recorded"}</span>}
                                </td>
                                <td data-label="Review">
                                    {row.entry
                                        ? <span className={reviewPillClass(row.entry.review.status)}>{statusLabel(row.entry.review.status)}</span>
                                        : <span className="record-identity-absent-inline">not recorded</span>}
                                </td>
                                <td data-label="Entry"><RecordLink kind="reaction-entry" to={`/reaction-entries/${row.reactionEntryRef}`} label="Reaction entry" context={`channel ${row.channelNumber}`} /></td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </TableScroll>
        </>
    )
}

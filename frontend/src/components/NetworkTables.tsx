import { useMemo } from "react"
import { Link } from "react-router-dom"
import type { NetworkChannel, NetworkReferenceFit, NetworkReferenceSolve, NetworkState } from "../api/networkEntryApi"
import { modelKindLabel } from "../domain/networkKtpChartLayout"
import { CHANNELS_TABLE_ID, channelRowId, STATES_TABLE_ID, stateRowId } from "../domain/networkMap"
import { Disclosure } from "./Disclosure"
import { LicenceLabel } from "./LicenceLabel"
import { RefsDisclosure } from "./RefsDisclosure"
import { ReferenceChip } from "./ReferenceTier"
import { listOptions } from "./table/facetOptions"
import type { FacetDef } from "./table/columns"
import { nameColumn, numberColumn, wordsColumn } from "./table/plainColumns"
import { RecordTable } from "./table/RecordTable"
import { useRevealLinkedRow } from "./table/useRevealLinkedRow"

const FACET_IDS = {
    states: ["kind"],
    channels: ["kind", "mechanism", "from", "to", "rate"],
} as const

const stateLabelOf = (state: NetworkState): string => state.composition.state_label || "unnamed state"

const STATE_COLUMNS = [
    nameColumn<NetworkState>("State", stateLabelOf, { value: stateLabelOf }),
    wordsColumn<NetworkState>("Kind", (state) => <span className="value-pill">{state.kind}</span>, { kind: "enum", value: (state) => state.kind }),
    wordsColumn<NetworkState>("Molecules", (state) => (
        <ul className="net-participant-list">
            {state.composition.participants.map((participant, index) => (
                <li key={`${participant.species_entry_ref}-${index}`}>
                    {participant.stoichiometry > 1 ? `${participant.stoichiometry}× ` : ""}
                    <Link to={`/species-entries/${participant.species_entry_ref}`}>
                        <code className="data">{participant.canonical_smiles}</code>
                    </Link>
                </li>
            ))}
        </ul>
    )),
]

const STATE_FACETS: readonly FacetDef<NetworkState>[] = [{
    id: "kind", label: "Kind", chipLabel: "Kind",
    values: (state) => [state.kind],
    options: (states) => listOptions(states.map((state) => [state.kind, state.kind] as const)),
}]

export function NetworkStatesTable({ states }: { states: NetworkState[] }) {
    // The map and the diagram link to a state row by `#state-row-<hash>`, even while the filters hide it.
    const ids = useMemo(() => new Set(states.map((state) => stateRowId(state.composition_hash))), [states])
    const names = useMemo(() => new Map(states.map((state) => [stateRowId(state.composition_hash), stateLabelOf(state)])), [states])
    useRevealLinkedRow("state", FACET_IDS.states, ids, (id) => names.get(id) ?? "the state")
    return (
        <Disclosure summary="States" count={states.length} defaultOpen>
            <RecordTable<NetworkState>
                rows={states}
                columns={STATE_COLUMNS}
                facets={STATE_FACETS}
                rowId={(state) => stateRowId(state.composition_hash)}
                caption="States in this network"
                label="States in this network"
                tableId="state"
                tableDomId={STATES_TABLE_ID}
                complete
                nameOf={stateLabelOf}
                listHeading={4}
            />
        </Disclosure>
    )
}

/** One channel with its position (the number a reader sees and a link names) and the words of its two ends. */
type ChannelRow = { channel: NetworkChannel; index: number; from: string; to: string }

const channelName = (index: number): string => `Channel ${index + 1}`

const rateText = (row: ChannelRow): string => (row.channel.has_kinetics ? "deposited" : "not deposited")

const CHANNEL_COLUMNS = [
    nameColumn<ChannelRow>("Channel", (row) => channelName(row.index), { value: (row) => row.index }),
    wordsColumn<ChannelRow>("Kind", (row) => <span className="value-pill">{row.channel.kind}</span>, { kind: "enum", value: (row) => row.channel.kind }),
    wordsColumn<ChannelRow>("Mechanism", (row) => row.channel.mechanism, { kind: "enum", value: (row) => row.channel.mechanism }),
    wordsColumn<ChannelRow>("From", (row) => row.from, { kind: "enum", value: (row) => row.from }),
    wordsColumn<ChannelRow>("To", (row) => row.to, { kind: "enum", value: (row) => row.to }),
    wordsColumn<ChannelRow>("Rate", (row) => (
        row.channel.has_kinetics
            ? <span className="value-pill">deposited</span>
            : <span className="value-pill value-pill--muted">not deposited</span>
    ), { kind: "enum", value: rateText }),
]

/** A facet over a channel's words; `token` is what the URL holds (the words themselves unless a ref is given). */
const channelFacet = (
    id: string, label: string, text: (row: ChannelRow) => string, token: (row: ChannelRow) => string = text,
): FacetDef<ChannelRow> => ({
    id, label, chipLabel: label,
    values: (row) => [token(row)],
    options: (rows) => listOptions(rows.map((row) => [token(row), text(row)] as const)),
})

const CHANNEL_FACETS: readonly FacetDef<ChannelRow>[] = [
    channelFacet("kind", "Kind", (row) => row.channel.kind),
    channelFacet("mechanism", "Mechanism", (row) => row.channel.mechanism),
    channelFacet("from", "From", (row) => row.from, (row) => row.channel.source_state_composition_hash),
    channelFacet("to", "To", (row) => row.to, (row) => row.channel.sink_state_composition_hash),
    channelFacet("rate", "Rate", rateText),
]

export function NetworkChannelsTable({ channels, states }: { channels: NetworkChannel[]; states: NetworkState[] }) {
    const rows = useMemo<ChannelRow[]>(() => {
        const labelByHash = new Map(states.map((state) => [state.composition_hash, stateLabelOf(state)]))
        return channels.map((channel, index) => ({
            channel, index,
            from: labelByHash.get(channel.source_state_composition_hash) ?? "unresolved state",
            to: labelByHash.get(channel.sink_state_composition_hash) ?? "unresolved state",
        }))
    }, [channels, states])
    // The map, the diagram and the heatmap link to a channel row by `#channel-row-<n>`, even while the filters hide it.
    const ids = useMemo(() => new Set(rows.map((row) => channelRowId(row.index))), [rows])
    useRevealLinkedRow("chan", FACET_IDS.channels, ids, (id) => {
        const row = rows.find((candidate) => channelRowId(candidate.index) === id)
        return row ? channelName(row.index).toLowerCase() : "the channel"
    })
    return (
        <Disclosure summary="Channels" count={channels.length} defaultOpen>
            <RecordTable<ChannelRow>
                rows={rows}
                columns={CHANNEL_COLUMNS}
                facets={CHANNEL_FACETS}
                rowId={(row) => channelRowId(row.index)}
                caption="Channels in this network"
                label="Channels in this network"
                tableId="chan"
                tableDomId={CHANNELS_TABLE_ID}
                complete
                nameOf={(row) => channelName(row.index).toLowerCase()}
                listHeading={4}
            />
        </Disclosure>
    )
}

const rangeText = (min: number | null | undefined, max: number | null | undefined, unit: string) =>
    min != null && max != null ? `${min}–${max} ${unit}` : "not recorded"

type SolveRow = { item: NetworkReferenceSolve; index: number }

const SOLVE_COLUMNS = [
    nameColumn<SolveRow>("Solve", (row) => `Reported solve ${row.index + 1}`),
    wordsColumn<SolveRow>("Tier", (row) => <ReferenceChip reportedAs={row.item.reported_as} evidenceBasis={row.item.evidence_basis} />),
    wordsColumn<SolveRow>("ME method", (row) => row.item.network_solve.me_method ?? "not recorded", { id: "me-method" }),
    wordsColumn<SolveRow>("Interpolation model", (row) => row.item.network_solve.interpolation_model ?? "not recorded", { id: "interpolation" }),
    wordsColumn<SolveRow>("Temperature", (row) => <code className="data">{rangeText(row.item.network_solve.tmin_k, row.item.network_solve.tmax_k, "K")}</code>),
    wordsColumn<SolveRow>("Pressure", (row) => <code className="data">{rangeText(row.item.network_solve.pmin_bar, row.item.network_solve.pmax_bar, "bar")}</code>),
    numberColumn<SolveRow>("Fits", (row) => row.item.evidence_summary?.kinetics_count ?? "not recorded", { filter: false }),
    wordsColumn<SolveRow>("Licence", (row) => <LicenceLabel license={row.item.network_solve.license} />),
]

type FitRow = { item: NetworkReferenceFit; index: number }

const FIT_COLUMNS = [
    nameColumn<FitRow>("Fit", (row) => `Reported fit ${row.index + 1}`),
    wordsColumn<FitRow>("Model", (row) => `${modelKindLabel(row.item.network_kinetics.model_kind)}${row.item.network_kinetics.chebyshev_shape ? ` (${row.item.network_kinetics.chebyshev_shape})` : ""}`),
    wordsColumn<FitRow>("Tier", (row) => <ReferenceChip reportedAs={row.item.reported_as} evidenceBasis={row.item.evidence_basis} />),
    wordsColumn<FitRow>("Temperature", (row) => <code className="data">{rangeText(row.item.network_kinetics.tmin_k, row.item.network_kinetics.tmax_k, "K")}</code>),
    wordsColumn<FitRow>("Pressure", (row) => <code className="data">{rangeText(row.item.network_kinetics.pmin_bar, row.item.network_kinetics.pmax_bar, "bar")}</code>),
    wordsColumn<FitRow>("Licence", (row) => <LicenceLabel license={row.item.network_kinetics.license} />),
]

/** The network's reference-tier solves, each tagged as reported and carrying no review status. `offset` numbers the rows across pages. */
export function ReferenceSolvesTable({ solves, offset = 0 }: { solves: NetworkReferenceSolve[]; offset?: number }) {
    return (
        <>
            <RecordTable<SolveRow>
                rows={solves.map((item, index) => ({ item, index: offset + index }))}
                columns={SOLVE_COLUMNS}
                rowId={(row) => `reported-solve-${row.index}`}
                caption="Reported network solves"
                label="Reported network solves"
                nameOf={(row) => `Reported solve ${row.index + 1}`}
                listHeading={4}
            />
            <RefsDisclosure refs={solves.map((item, index) => ({ label: `Reported solve ${offset + index + 1}`, value: item.network_solve.network_solve_ref }))} />
        </>
    )
}

/** The network's reference-tier fits; the solve each belongs to is named in the refs list under the table. */
export function ReferenceFitsTable({ fits, offset = 0 }: { fits: NetworkReferenceFit[]; offset?: number }) {
    return (
        <>
            <RecordTable<FitRow>
                rows={fits.map((item, index) => ({ item, index: offset + index }))}
                columns={FIT_COLUMNS}
                rowId={(row) => `reported-fit-${row.index}`}
                caption="Reported network fits"
                label="Reported network fits"
                nameOf={(row) => `Reported fit ${row.index + 1}`}
                listHeading={4}
            />
            <RefsDisclosure refs={fits.flatMap((item, index) => [
                { label: `Reported fit ${offset + index + 1}`, value: item.network_kinetics.network_kinetics_ref },
                { label: `Solve of reported fit ${offset + index + 1}`, value: item.network_solve.network_solve_ref },
            ])} />
        </>
    )
}

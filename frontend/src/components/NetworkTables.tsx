import { Link } from "react-router-dom"
import type { NetworkChannel, NetworkReferenceFit, NetworkReferenceSolve, NetworkState } from "../api/networkEntryApi"
import { modelKindLabel } from "../domain/networkKtpChartLayout"
import { channelRowId, stateRowId } from "../domain/networkMap"
import { Disclosure } from "./Disclosure"
import { ReferenceChip } from "./ReferenceTier"

export function NetworkStatesTable({ states }: { states: NetworkState[] }) {
    return (
        <Disclosure summary="States" count={states.length} defaultOpen>
            <div className="table-scroll">
                <table className="data-table" aria-label="States in this network">
                    <thead>
                        <tr>
                            <th scope="col">State</th>
                            <th scope="col">Kind</th>
                            <th scope="col">Molecules</th>
                        </tr>
                    </thead>
                    <tbody>
                        {states.map((state) => (
                            <tr key={state.composition_hash} id={stateRowId(state.composition_hash)} data-composition-hash={state.composition_hash}>
                                <td data-label="State">{state.composition.state_label || "unnamed state"}</td>
                                <td data-label="Kind"><span className="value-pill">{state.kind}</span></td>
                                <td data-label="Molecules">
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
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </Disclosure>
    )
}

export function NetworkChannelsTable({ channels, states }: { channels: NetworkChannel[]; states: NetworkState[] }) {
    const stateLabelByHash = new Map(states.map((state) => [state.composition_hash, state.composition.state_label || "unnamed state"]))

    return (
        <Disclosure summary="Channels" count={channels.length} defaultOpen>
            <div className="table-scroll">
                <table className="data-table" aria-label="Channels in this network">
                    <thead>
                        <tr>
                            <th scope="col">Channel</th>
                            <th scope="col">Kind</th>
                            <th scope="col">Mechanism</th>
                            <th scope="col">From</th>
                            <th scope="col">To</th>
                            <th scope="col">Rate</th>
                        </tr>
                    </thead>
                    <tbody>
                        {channels.map((channel, index) => (
                            <tr key={`${channel.channel_key ?? "unkeyed"}-${index}`} id={channelRowId(index)}>
                                <td data-label="Channel"><code className="data">{index + 1}</code></td>
                                <td data-label="Kind"><span className="value-pill">{channel.kind}</span></td>
                                <td data-label="Mechanism">{channel.mechanism}</td>
                                <td data-label="From">{stateLabelByHash.get(channel.source_state_composition_hash) ?? "unresolved state"}</td>
                                <td data-label="To">{stateLabelByHash.get(channel.sink_state_composition_hash) ?? "unresolved state"}</td>
                                <td data-label="Rate">
                                    {channel.has_kinetics
                                        ? <span className="value-pill">deposited</span>
                                        : <span className="value-pill value-pill--muted">not deposited</span>}
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </Disclosure>
    )
}

const rangeText = (min: number | null | undefined, max: number | null | undefined, unit: string) =>
    min != null && max != null ? `${min}–${max} ${unit}` : "not recorded"

/** The network's reference-tier solves, each tagged as reported and carrying no review status. */
export function ReferenceSolvesTable({ solves }: { solves: NetworkReferenceSolve[] }) {
    return (
        <div className="table-scroll">
            <table className="data-table" aria-label="Reported network solves">
                <thead>
                    <tr>
                        <th scope="col">Solve</th>
                        <th scope="col">Tier</th>
                        <th scope="col">ME method</th>
                        <th scope="col">Interpolation model</th>
                        <th scope="col">Temperature</th>
                        <th scope="col">Pressure</th>
                        <th scope="col">Fits</th>
                    </tr>
                </thead>
                <tbody>
                    {solves.map((item) => {
                        const solve = item.network_solve
                        return (
                            <tr key={solve.network_solve_ref}>
                                <td data-label="Solve"><code className="data">{solve.network_solve_ref}</code></td>
                                <td data-label="Tier"><ReferenceChip reportedAs={item.reported_as} evidenceBasis={item.evidence_basis} /></td>
                                <td data-label="ME method">{solve.me_method ?? "not recorded"}</td>
                                <td data-label="Interpolation model">{solve.interpolation_model ?? "not recorded"}</td>
                                <td data-label="Temperature"><code className="data">{rangeText(solve.tmin_k, solve.tmax_k, "K")}</code></td>
                                <td data-label="Pressure"><code className="data">{rangeText(solve.pmin_bar, solve.pmax_bar, "bar")}</code></td>
                                <td data-label="Fits">{item.evidence_summary?.kinetics_count ?? "not recorded"}</td>
                            </tr>
                        )
                    })}
                </tbody>
            </table>
        </div>
    )
}

/** The network's reference-tier fits, each naming the (reference) solve it belongs to. */
export function ReferenceFitsTable({ fits }: { fits: NetworkReferenceFit[] }) {
    return (
        <div className="table-scroll">
            <table className="data-table" aria-label="Reported network fits">
                <thead>
                    <tr>
                        <th scope="col">Model</th>
                        <th scope="col">Tier</th>
                        <th scope="col">Solve</th>
                        <th scope="col">Temperature</th>
                        <th scope="col">Pressure</th>
                    </tr>
                </thead>
                <tbody>
                    {fits.map((item) => {
                        const fit = item.network_kinetics
                        return (
                            <tr key={fit.network_kinetics_ref}>
                                <td data-label="Model">{modelKindLabel(fit.model_kind)}{fit.chebyshev_shape ? ` (${fit.chebyshev_shape})` : ""}</td>
                                <td data-label="Tier"><ReferenceChip reportedAs={item.reported_as} evidenceBasis={item.evidence_basis} /></td>
                                <td data-label="Solve"><code className="data">{item.network_solve.network_solve_ref}</code></td>
                                <td data-label="Temperature"><code className="data">{rangeText(fit.tmin_k, fit.tmax_k, "K")}</code></td>
                                <td data-label="Pressure"><code className="data">{rangeText(fit.pmin_bar, fit.pmax_bar, "bar")}</code></td>
                            </tr>
                        )
                    })}
                </tbody>
            </table>
        </div>
    )
}

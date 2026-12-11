import { Link } from "react-router-dom"
import "../entry-numbers.css"
import type { EntryNetwork } from "../api/entryNetworksApi"
import { ENTRY_NETWORKS_SECTION } from "../domain/neighbourNodes"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { useEntryNetworks } from "../hooks/useEntryNetworks"
import { Formula } from "./Formula"
import { SectionHeading } from "./PageSections"
import { ReviewChip } from "./ReviewChip"

const count = (value: number, one: string, many: string) => `${value} ${value === 1 ? one : many}`

/** The formula of a surface key ("H4N2.q0") and its charge when it is not neutral; `null` when the key has no formula. */
function surfaceFormula(surfaceKey: string | null): { formula: string; charge: string | null } | null {
    if (!surfaceKey) return null
    const [formula, charge] = surfaceKey.split(".q")
    if (!formula) return null
    return { formula, charge: charge && charge !== "0" ? charge : null }
}

function NetworkItem({ network }: { network: EntryNetwork }) {
    const face = surfaceFormula(network.surfaceKey)
    return (
        <li className="entry-versions-item">
            <p className="entry-versions-title">
                <Link to={`/networks/${network.networkRef}`}>
                    Network{face && <> <Formula value={face.formula} />{face.charge && <sup>{face.charge}</sup>}</>}
                </Link>
            </p>
            <p className="entry-versions-meta"><code className="data">{network.networkRef}</code></p>
            <p className="entry-versions-meta">
                {count(network.species, "species", "species")}, {count(network.reactions, "reaction", "reactions")},{" "}
                {count(network.channels, "channel", "channels")}, {count(network.solves, "solve", "solves")}
            </p>
            <p className="entry-versions-meta"><ReviewChip status={network.review} explain={false} /></p>
        </li>
    )
}

/** The pressure-dependent networks this entry is part of, each linking to its page. Nothing when the entry is in none. */
export function EntryNetworks({ entryRef }: { entryRef: string }) {
    const state = useEntryNetworks(entryRef)
    if (state.status === "ready" && state.networks.length === 0) return null
    return (
        <section className="entry-versions" aria-labelledby={ENTRY_NETWORKS_SECTION}>
            <SectionHeading id={ENTRY_NETWORKS_SECTION}>Networks</SectionHeading>
            {state.status === "loading" && <p className="note" role="status" aria-busy="true">Loading the networks…</p>}
            {state.status === "failed" && <p className="note" role="alert">The networks this entry is part of could not be loaded.</p>}
            {state.status === "rate-limited" && (
                <p className="note" role="alert">
                    The networks this entry is part of could not be loaded: the archive is receiving too many requests right now.
                    {" "}Wait {formatWaitSeconds(state.retryAfterSeconds)} and reload the page.
                </p>
            )}
            {state.status === "ready" && (
                <>
                    <p className="note">
                        {state.total === 1 ? "This entry is part of 1 pressure-dependent network." : `This entry is part of ${state.total} pressure-dependent networks.`}
                        {state.total > state.networks.length && ` Showing ${state.networks.length} of ${state.total}.`}
                    </p>
                    <ul className="entry-versions-list">
                        {state.networks.map((network) => <NetworkItem key={network.networkRef} network={network} />)}
                    </ul>
                </>
            )}
        </section>
    )
}

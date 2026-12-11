import { Link } from "react-router-dom"
import "../entry-numbers.css"
import type { EntryNetwork } from "../api/entryNetworksApi"
import { ionChargeMark } from "../domain/chemistryFormat"
import { ENTRY_NETWORKS_SECTION } from "../domain/neighbourNodes"
import { parseSurfaceKey } from "../domain/networkSurfaceKey"
import { formatWaitSeconds } from "../domain/rateLimitFormat"
import { useEntryNetworks } from "../hooks/useEntryNetworks"
import { Formula } from "./Formula"
import { SectionHeading } from "./PageSections"
import { ReviewChip } from "./ReviewChip"

const count = (value: number, one: string, many: string) => `${value} ${value === 1 ? one : many}`

/** The network's name: its formula and ion charge from the archive's surface key, or the key as served when it is not one this build reads. */
function NetworkFace({ surfaceKey }: { surfaceKey: string | null }) {
    if (!surfaceKey) return null
    const parsed = parseSurfaceKey(surfaceKey)
    if (!parsed) return <> <code className="data">{surfaceKey}</code></>
    const mark = ionChargeMark(parsed.charge)
    return <> <Formula value={parsed.formula} />{mark && <sup>{mark}</sup>}</>
}

function NetworkItem({ network }: { network: EntryNetwork }) {
    return (
        <li className="entry-versions-item">
            <p className="entry-versions-title">
                <Link to={`/networks/${encodeURIComponent(network.networkRef)}`}>
                    Network<NetworkFace surfaceKey={network.surfaceKey} />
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

/**
 * The pressure-dependent networks this entry is part of, each linking to its page. Nothing while the read is out and
 * nothing when the entry is in none, so the page never shows the heading and then takes it away; a failed read says so.
 */
export function EntryNetworks({ entryRef }: { entryRef: string }) {
    const state = useEntryNetworks(entryRef)
    if (state.status === "loading" || (state.status === "ready" && state.networks.length === 0)) return null
    return (
        <section className="entry-versions" aria-labelledby={ENTRY_NETWORKS_SECTION}>
            <SectionHeading id={ENTRY_NETWORKS_SECTION}>Networks</SectionHeading>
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

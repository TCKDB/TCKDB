import "../record-blocks.css"
import { SourceRef } from "./SourceRef"
import { furtherDownChain, notApprovedBreakdown, sourceStatusWords } from "../domain/restsOnWording"
import type { RestsOn } from "../types/restsOn"

/**
 * What a product record rests on, beside its review status.
 *
 * Nothing when every required source is approved. "A source was withdrawn" when a required source is rejected or
 * deprecated, naming the sources that withdraw it. Otherwise a quieter line saying how many required sources are
 * not approved yet. Worded from counts, kinds, refs and statuses only.
 */
export function RestsOnLabel({ restsOn }: { restsOn: RestsOn | null | undefined }) {
    if (!restsOn) return null
    if (restsOn.sources_withdrawn) {
        return (
            <div className="rests-on rests-on--withdrawn" data-rests-on="withdrawn">
                <span className="rests-on-headline">A source was withdrawn</span>
                {restsOn.withdrawn_roots.length > 0 && (
                    <ul className="rests-on-sources">
                        {restsOn.withdrawn_roots.map((root) => (
                            <li key={`${root.kind}:${root.ref}`}>
                                <SourceRef type={root.kind} refValue={root.ref} />
                                {" · "}
                                <span>{sourceStatusWords(root.status)}</span>
                                {furtherDownChain(root) && <span>{" · further down the chain"}</span>}
                            </li>
                        ))}
                    </ul>
                )}
            </div>
        )
    }
    if (restsOn.not_approved_required > 0) {
        const count = restsOn.not_approved_required
        const breakdown = notApprovedBreakdown(restsOn)
        return (
            <div className="rests-on rests-on--unapproved" data-rests-on="unapproved">
                <span className="rests-on-headline">
                    {`Rests on ${count} ${count === 1 ? "source" : "sources"} not yet approved${breakdown !== "" ? ` (${breakdown})` : ""}`}
                </span>
            </div>
        )
    }
    return null
}

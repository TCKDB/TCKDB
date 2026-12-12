import "../admin.css"
import { SourceRef } from "./SourceRef"
import { requiredSourcesRefusal, sourceStatusWords, waitingOnWords } from "../domain/restsOnWording"

/** A marker that a record waits on `count` sources that are not approved. */
export function WaitingOnMarker({ count }: { count: number }) {
    return <span className="waiting-marker">{waitingOnWords(count)}</span>
}

/**
 * Why an approval was refused because the sources the record rests on are not approved: each source by type, ref,
 * what the record needs it for and its status, with the number of distinct sources it waits on.
 * Worded from the refusal's context only; the server's `detail` is never shown.
 */
export function RequiredSourcesRefusal({ context }: { context: Record<string, unknown> | undefined }) {
    const { count, sources } = requiredSourcesRefusal(context)
    return (
        <div className="required-sources-refusal">
            <p className="required-sources-head">
                <strong>Approval refused</strong> <WaitingOnMarker count={count} />
            </p>
            <p className="required-sources-lede">Approve the sources first, or leave this record unapproved.</p>
            {sources.length > 0 && (
                <ul className="required-sources-list">
                    {sources.map((source) => (
                        <li key={`${source.type}:${source.ref}`}>
                            <SourceRef type={source.type} refValue={source.ref} />
                            {" · "}
                            {sourceStatusWords(source.status)}
                            {source.roles.length > 0 && <>{" · needed for "}{source.roles.join(", ")}</>}
                        </li>
                    ))}
                </ul>
            )}
        </div>
    )
}

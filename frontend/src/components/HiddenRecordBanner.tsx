import type { HiddenStatus } from "../api/hiddenByDefaultFallback"
import { hiddenStatusWords, READER_HIDDEN_RECORD, READER_REVIEW_STATUS } from "../domain/readerWording"
import "../hidden-record-banner.css"

type Props =
    | { variant: "record"; status: string; note?: string | null }
    | { variant: "overview"; kind: "molecule" | "reaction"; statuses: readonly HiddenStatus[] }

/**
 * Says that the page opened a record the default lists leave out. A record carries its own status and the curator's note;
 * a molecule or reaction has no status of its own, so its banner names the statuses its entries were hidden for.
 * Carries no heading level: the page's h1 stays the one.
 */
export function HiddenRecordBanner(props: Props) {
    if (props.variant === "overview") {
        return (
            <div className="hidden-record-banner" role="note">
                <p className="hidden-record-banner-title">{READER_HIDDEN_RECORD.overviewTitle(props.kind, hiddenStatusWords(props.statuses))}</p>
                <p>{READER_HIDDEN_RECORD.overviewBody}</p>
            </div>
        )
    }
    return (
        <div className="hidden-record-banner" role="note">
            <p className="hidden-record-banner-title">{READER_HIDDEN_RECORD.recordTitle(props.status)}</p>
            {READER_REVIEW_STATUS[props.status] && <p>{READER_REVIEW_STATUS[props.status]}</p>}
            {props.note && <p className="hidden-record-banner-note">{READER_HIDDEN_RECORD.curatorNote}: {props.note}</p>}
            <p>{READER_HIDDEN_RECORD.leftOut}</p>
        </div>
    )
}

import "../record-blocks.css"
import { reviewWord } from "../domain/reviewWords"
import { Term } from "./Term"
import { RestsOnLabel } from "./RestsOnLabel"
import type { RestsOn } from "../types/restsOn"

/**
 * Review status as a word beside a mark: filled for approved, outline for every other status.
 * The word always carries the meaning; the mark is decoration. `restsOn` adds, after the chip, what the record rests on.
 */
export function ReviewChip({ status, explain = true, restsOn }: { status: string; explain?: boolean; restsOn?: RestsOn | null }) {
    const tone = status === "approved" ? "approved" : status === "under_review" ? "pending" : "plain"
    const chip = (
        <span className="review-chip-wrap">
            <span className={`review-chip review-chip--${tone}`} data-status={status}>
                <svg className="review-chip-mark" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
                    <circle cx="5" cy="5" r="3.6" fill={status === "approved" ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.5" />
                </svg>
                {reviewWord(status)}
            </span>
            {explain && <Term term="review-status">What review status means</Term>}
        </span>
    )
    if (!restsOn) return chip
    return (
        <>
            {chip}
            <RestsOnLabel restsOn={restsOn} />
        </>
    )
}

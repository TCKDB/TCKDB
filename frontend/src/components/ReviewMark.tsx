import "../record-blocks.css"
import { reviewMarkShape, reviewWord, type ReviewMarkShape } from "../domain/reviewWords"

/** Each shape's class, written out so a search for the class finds its consumer. */
const SHAPE_CLASS: Readonly<Record<ReviewMarkShape, string>> = {
    approved: "review-mark--approved",
    under_review: "review-mark--under_review",
    not_reviewed: "review-mark--not_reviewed",
    rejected: "review-mark--rejected",
    deprecated: "review-mark--deprecated",
    unknown: "review-mark--unknown",
}

/** The drawing alone; its colour is `currentColor` and the check or cross is cut out in the surface colour. */
export function ReviewMarkGlyph({ status }: { status: string }) {
    const shape: ReviewMarkShape = reviewMarkShape(status)
    return (
        <svg className={`review-mark-glyph ${SHAPE_CLASS[shape]}`} viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
            {shape === "approved" && (
                <>
                    <circle className="review-mark-fill" cx="6" cy="6" r="5" fill="currentColor" stroke="currentColor" strokeWidth="1.5" />
                    <path className="review-mark-cut" d="M3.6 6.2l1.8 1.8 3.2-3.8" fill="none" stroke="var(--surface)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </>
            )}
            {shape === "under_review" && (
                <>
                    <path className="review-mark-fill" d="M6 1a5 5 0 0 0 0 10z" fill="currentColor" />
                    <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                </>
            )}
            {shape === "not_reviewed" && <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" />}
            {shape === "rejected" && (
                <>
                    <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                    <path d="M4 4l4 4M8 4l-4 4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </>
            )}
            {shape === "deprecated" && (
                <>
                    <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" />
                    <path d="M2.8 9.2L9.2 2.8" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                </>
            )}
            {shape === "unknown" && <circle cx="6" cy="6" r="5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="2.2 1.6" />}
        </svg>
    )
}

/** Review status as a mark alone, for a row too tight for the word; the word stays as hidden text and a title. */
export function ReviewMark({ status }: { status: string }) {
    const word = reviewWord(status)
    return (
        <span className={`review-mark ${SHAPE_CLASS[reviewMarkShape(status)]}`} data-status={status} data-shape={reviewMarkShape(status)} title={word}>
            <ReviewMarkGlyph status={status} />
            <span className="record-table-visually-hidden">Review status: {word}</span>
        </span>
    )
}

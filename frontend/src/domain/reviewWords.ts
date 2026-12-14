const KNOWN: Readonly<Record<string, string>> = {
    not_reviewed: "not reviewed",
    under_review: "under review",
    approved: "approved",
    rejected: "rejected",
    deprecated: "deprecated",
}

/** The status as a plain word; a status this build does not know is still shown, spelled out. */
export function reviewWord(status: string): string {
    return KNOWN[status] ?? status.replaceAll("_", " ")
}

export type ReviewMarkShape = "approved" | "under_review" | "not_reviewed" | "rejected" | "deprecated" | "unknown"

/** The drawing a status gets as a mark: one shape per known status, and one more for a status this build does not know. */
export function reviewMarkShape(status: string): ReviewMarkShape {
    return status in KNOWN ? (status as ReviewMarkShape) : "unknown"
}

/** The known statuses in the order a legend lists them. */
export const REVIEW_LEGEND_ORDER: readonly string[] = ["approved", "under_review", "not_reviewed", "rejected", "deprecated"]

/** The statuses present, known ones in legend order, then the others by their word. */
export function legendStatuses(statuses: Iterable<string>): string[] {
    const present = [...new Set(statuses)]
    const known = REVIEW_LEGEND_ORDER.filter((status) => present.includes(status))
    const others = present.filter((status) => !REVIEW_LEGEND_ORDER.includes(status)).sort((a, b) => reviewWord(a).localeCompare(reviewWord(b)))
    return [...known, ...others]
}

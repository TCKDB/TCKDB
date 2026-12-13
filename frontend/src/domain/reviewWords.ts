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

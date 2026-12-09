import type { SetupServer } from "msw/node"
import { useLocation } from "react-router-dom"

/** `request.reference_tier` as the scientific list routes echo it. */
export function referenceTierEcho(notShown: number, counted: "records" | "entries" = "records") {
    return { not_shown: notShown, include_with: "include_reference=true", counted, mode: "offset" }
}

/** `reference_pagination` for one window of the reference list. */
export function referencePagination(offset: number, limit: number, returned: number, total: number) {
    return { offset, limit, returned, total, mode: "offset", next_cursor: null }
}

/** The label a reference item carries beside the route's own record fields. */
export function referenceFacts(reportedAs = "experimental", evidenceBasis = "none") {
    return { tier: "reference", reported_as: reportedAs, evidence_basis: evidenceBasis }
}

/** Every request the mock server sees from now on; stop with `server.events.removeAllListeners()` in `afterEach`. */
export function recordRequests(server: SetupServer): URL[] {
    const seen: URL[] = []
    server.events.on("request:start", ({ request }) => { seen.push(new URL(request.url)) })
    return seen
}

export const withSwitch = (urls: URL[]) => urls.filter((url) => url.searchParams.get("include_reference") === "true")

/** Reads the reference window a request names, defaulting as the route does. */
export function referenceWindow(url: URL): { offset: number; limit: number } {
    return {
        offset: Number(url.searchParams.get("reference_offset") ?? 0),
        limit: Number(url.searchParams.get("reference_limit") ?? 50),
    }
}

/** Shows the router's current query string, so a test can read what a toggle wrote to the URL. */
export function LocationProbe() {
    const location = useLocation()
    return <output data-testid="location-search">{location.search}</output>
}

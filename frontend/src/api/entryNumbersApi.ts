import { hasReferenceNotShown, type HiddenByDefault, type ListRequestEcho, type OrderEcho, type Pagination } from "./listEnvelope"
import { mergeLicenseNotices, type LicenseNotices } from "./licenseSchema"
import { dedupedFetch, type Subscription } from "./requestCache"
import { ScientificApiError } from "./scientificTransport"
import { loadEntryStatmech, type StatmechRecord } from "./statmechApi"
import { loadEntryThermo, type ThermoRecord } from "./thermoApi"
import { loadEntryTransportWithSources, type TransportRecord } from "./transportApi"
import { LATER_PAGE_LIMIT, MAX_RECORDS } from "../domain/entryNumbers"
import { nextPageRequest, pagedRef, type PageRequest } from "../domain/paging"

/** Every record of one list the cap allowed, and what the archive said about the list. */
export type AllPages<T> = {
    records: T[]
    total: number
    /** True when the list is longer than the cap: `records` holds only the first ones. */
    capped: boolean
    sort: OrderEcho | null
    hiddenByDefault: HiddenByDefault | null
    /** True when the list's first page says the reference-tier wall left records out. */
    referenceNotShown: boolean
    /** Notice text by key, from every page walked. */
    licenseNotices: LicenseNotices
}

export type Page<T> = { records: T[]; pagination: Pagination; request?: ListRequestEcho | null; license_notices?: LicenseNotices | null }
export type Loader<T> = (ref: string, signal?: AbortSignal, onRateLimited?: (retryAfterSeconds: number) => void) => Promise<Page<T>>

/** What a walk hands back to its caller so it can show a wait, stop early and let go of its requests. */
export type WalkControl = {
    onWaiting: (retryAfterSeconds: number) => void
    subscriptions: Subscription<unknown>[]
    /** True once the caller has gone; checked before each page is asked for. */
    abandoned: () => boolean
}

/**
 * Walks one list. The first page is asked for by the plain ref, exactly as the tabs ask (unless a first-page limit is given), so a page a tab already holds
 * is not fetched twice. Later pages ask for `LATER_PAGE_LIMIT` records at a time, or for the first page's own window
 * when the server refuses that size, so 1000 records cost 1 + 5 requests.
 */
export async function walk<T>(listRef: string, load: Loader<T>, control: WalkControl, firstPageLimit?: number): Promise<AllPages<T>> {
    const records: T[] = []
    let request: PageRequest | null = firstPageLimit === undefined ? null : { offset: 0, limit: firstPageLimit }
    let first: Page<T> | null = null
    let total = 0
    let notices: LicenseNotices = {}
    let limit = LATER_PAGE_LIMIT
    do {
        if (control.abandoned()) throw new DOMException("The numbers were no longer wanted.", "AbortError")
        const key: string = request ? pagedRef(listRef, request) : listRef
        const subscription = dedupedFetch(load, key, (signal, onRateLimited) => load(key, signal, onRateLimited))
        control.subscriptions.push(subscription as Subscription<unknown>)
        subscription.onWaiting(control.onWaiting)
        let page: Page<T>
        try {
            page = await subscription.promise
        } catch (error) {
            const ownLimit = first?.pagination.limit
            if (request && ownLimit !== undefined && limit !== ownLimit && error instanceof ScientificApiError && error.status === 422) {
                limit = ownLimit
                request = { offset: request.offset, limit: Math.min(limit, MAX_RECORDS - records.length) }
                continue
            }
            throw error
        }
        first ??= page
        notices = mergeLicenseNotices(notices, page.license_notices)
        records.push(...page.records)
        total = page.pagination.total
        const next = nextPageRequest(page.pagination)
        request = next && firstPageLimit === undefined ? { offset: next.offset, limit: Math.min(limit, MAX_RECORDS - records.length) } : null
    } while (request && records.length < MAX_RECORDS)
    return {
        records,
        total,
        capped: firstPageLimit === undefined ? request !== null : total > records.length,
        sort: first?.request?.sort ?? null,
        hiddenByDefault: first?.request?.hidden_by_default ?? null,
        referenceNotShown: first ? hasReferenceNotShown(first) : false,
        licenseNotices: notices,
    }
}

export type EntryNumbers = {
    thermo: AllPages<ThermoRecord>
    statmech: AllPages<StatmechRecord>
    transport: AllPages<TransportRecord>
}

/** Records of each list a preview reads. */
export const PREVIEW_ROWS = 2

async function loadLists(entryRef: string, control: WalkControl, firstPageLimit?: number): Promise<EntryNumbers> {
    const [thermo, statmech, transport] = await Promise.all([
        walk(entryRef, loadEntryThermo, control, firstPageLimit),
        walk(entryRef, loadEntryStatmech, control, firstPageLimit),
        walk(entryRef, loadEntryTransportWithSources, control, firstPageLimit),
    ])
    return { thermo, statmech, transport }
}

/** Every thermo, statmech and transport record of one species entry, each list walked up to the cap. */
export function loadEntryNumbers(entryRef: string, control: WalkControl): Promise<EntryNumbers> {
    return loadLists(entryRef, control)
}

/** The first `PREVIEW_ROWS` records of each list; `total` still says how many exist. */
export function loadEntryNumbersPreview(entryRef: string, control: WalkControl): Promise<EntryNumbers> {
    return loadLists(entryRef, control, PREVIEW_ROWS)
}

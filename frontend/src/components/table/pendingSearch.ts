/**
 * The query string a write should start from. A write navigates with the search it saw at render time, and several
 * writes can land before the router has rendered the first one, so a later write would erase an earlier one. Each
 * write records its result here; the next write starts from it until the router has rendered it (`settleSearch`),
 * however many turns that takes, with a backstop so a write that is never rendered does not linger.
 */
const BACKSTOP_MS = 1000
let pending: { from: string; to: string } | null = null
let timer: ReturnType<typeof setTimeout> | null = null

function forget() {
    pending = null
    if (timer !== null) clearTimeout(timer)
    timer = null
}

/** The search to build a write from, given the search the caller rendered with. */
export function baseSearch(rendered: string): string {
    if (pending && rendered === pending.to) forget()
    return pending && rendered === pending.from ? pending.to : rendered
}

/** Drops the record once the router has rendered what it led to, so a later visit to the old address is not rewritten. */
export function settleSearch(rendered: string): void {
    if (pending && rendered === pending.to) forget()
}

/** Forgets any record, so a test starts clean. */
export function forgetPendingSearch(): void {
    forget()
}

/** Remembers that a write turned `from` into `to`, so a write in the same turn builds on it. */
export function recordSearch(from: string, to: string): void {
    forget()
    if (from === to) return
    pending = { from, to }
    timer = setTimeout(forget, BACKSTOP_MS)
}

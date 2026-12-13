/**
 * The query string a write should start from. A write navigates with the search it saw at render time, and several
 * writes can land before the router has rendered the first one, so a later write would erase an earlier one. Each
 * write records its result here; the next write in the same turn starts from it, and the record is dropped once the
 * router has caught up or the turn has ended.
 */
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

/** Remembers that a write turned `from` into `to`, so a write in the same turn builds on it. */
export function recordSearch(from: string, to: string): void {
    forget()
    if (from === to) return
    pending = { from, to }
    timer = setTimeout(forget, 0)
}

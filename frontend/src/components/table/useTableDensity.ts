import { useCallback, useSyncExternalStore } from "react"

export type Density = "comfortable" | "compact"

export const DENSITY_KEY = "tckdb.table-density"

const listeners = new Set<() => void>()
let fallback: Density = "comfortable"
// Set once a save failed: from then on this page view's own choice outranks what storage still holds.
let unsaved = false

function read(): Density {
    if (unsaved) return fallback
    try {
        const stored = window.localStorage.getItem(DENSITY_KEY)
        if (stored === "compact" || stored === "comfortable") return stored
    } catch {
        // Storage can be blocked or absent; the density then lasts for this page view only.
    }
    return fallback
}

function write(density: Density): void {
    try {
        window.localStorage.setItem(DENSITY_KEY, density)
        unsaved = false
    } catch {
        // Not saved; `fallback` keeps it for this page view.
        fallback = density
        unsaved = true
    }
    for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
    listeners.add(listener)
    window.addEventListener("storage", listener)
    return () => {
        listeners.delete(listener)
        window.removeEventListener("storage", listener)
    }
}

/** The reader's table density, the same for every table and kept in the browser, never in the address. */
export function useTableDensity(): [Density, (density: Density) => void] {
    const density = useSyncExternalStore(subscribe, read, () => "comfortable" as Density)
    const set = useCallback((next: Density) => write(next), [])
    return [density, set]
}

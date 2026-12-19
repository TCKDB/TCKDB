import { vi } from "vitest"

/** Makes the phone width of a record table (`max-width: 40rem`) match, or not; `resetMatchMedia` removes it again. */
export function matchNarrow(narrow: boolean) {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: narrow && query === "(max-width: 40rem)",
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
        addListener: () => {},
        removeListener: () => {},
        dispatchEvent: () => false,
        onchange: null,
    })) as unknown as typeof window.matchMedia
}

export function resetMatchMedia() {
    delete (window as { matchMedia?: unknown }).matchMedia
}

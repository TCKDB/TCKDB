import { useState } from "react"
import type { FacetOption } from "./FacetMenu"
import type { FacetView } from "./FilterBar"

/**
 * Which options a facet's panel lists. An option with no record under the other filters is listed only while ticked,
 * but what a panel listed when it opened is what it keeps listing while it is open, so the box that had focus is not
 * removed from under the reader. `pin` records the options of the facets a panel opens with.
 */
export function usePinnedOptions() {
    const [pinned, setPinned] = useState<ReadonlySet<string>>(new Set())
    const listed = (facet: FacetView): FacetOption[] => facet.options.filter((option) => option.count > 0 || option.ticked || pinned.has(`${facet.id}:${option.id}`))
    const pin = (shown: readonly FacetView[]) => setPinned(new Set(shown.flatMap((facet) => facet.options
        .filter((option) => option.count > 0 || option.ticked).map((option) => `${facet.id}:${option.id}`))))
    return { listed, pin }
}

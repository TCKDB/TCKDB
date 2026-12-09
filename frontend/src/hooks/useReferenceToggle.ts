import { useCallback } from "react"
import { useSearchParams } from "react-router-dom"

/**
 * Whether one section's reference block is open, kept in the URL as a repeated `?reference=<section>` flag so a link
 * shares it. A toggle replaces the history entry and keeps every other parameter.
 */
export function useReferenceToggle(section: string): { expanded: boolean; toggle: () => void } {
    const [searchParams, setSearchParams] = useSearchParams()
    const expanded = searchParams.getAll("reference").includes(section)
    const toggle = useCallback(() => {
        setSearchParams((current) => {
            const next = new URLSearchParams(current)
            const open = next.getAll("reference")
            next.delete("reference")
            const kept = open.includes(section) ? open.filter((item) => item !== section) : [...open, section]
            for (const item of kept) next.append("reference", item)
            return next
        }, { replace: true })
    }, [section, setSearchParams])
    return { expanded, toggle }
}

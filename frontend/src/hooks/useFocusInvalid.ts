import { useCallback, useEffect, useState } from "react"
import type { RefObject } from "react"

const CONTROL = 'input[aria-invalid="true"], select[aria-invalid="true"], textarea[aria-invalid="true"]'
/** A group of radios or checkboxes is marked invalid as a whole; its first choice takes the focus. */
const GROUP = 'fieldset[aria-invalid="true"] input'

/**
 * After a submit the archive or the page refused, puts focus on the first control marked invalid, so a screen
 * reader reads its label and the error it points at with `aria-describedby`. Call the returned function when
 * the errors are set; focus moves once they are rendered.
 */
export function useFocusInvalid(container: RefObject<HTMLElement | null>): () => void {
    const [requests, setRequests] = useState(0)
    useEffect(() => {
        if (requests === 0) return
        const root = container.current
        const target = root?.querySelector<HTMLElement>(CONTROL) ?? root?.querySelector<HTMLElement>(GROUP)
        target?.focus()
    }, [requests, container])
    return useCallback(() => setRequests((n) => n + 1), [])
}

import { useId } from "react"
import type { WithoutDataEcho } from "../api/listEnvelope"
import { withoutDataLineText } from "../domain/paging"
import "../reference-tier.css"

/**
 * The count of species entries holding no data that the listing left out, with a Show / Hide button. The switch lives
 * in the page URL, so `shown` and `onToggle` come from the page. Nothing renders when none were counted.
 */
export function WithoutDataLine({ echo, shown, onToggle }: { echo: WithoutDataEcho | null; shown: boolean; onToggle: () => void }) {
    const textId = useId()
    const text = echo ? withoutDataLineText(echo.not_shown, shown) : null
    if (!text) return null
    return (
        <div className="reference-count" role="group" aria-label="Entries with no data">
            <p id={textId} aria-live="polite">{text}</p>
            <button type="button" aria-expanded={shown} aria-describedby={textId} onClick={onToggle}>
                {shown ? "Hide" : "Show"}
            </button>
        </div>
    )
}

import { Disclosure } from "./Disclosure"
import type { ParsedToolJson } from "../domain/machineReviewToolSteps"

/**
 * One stored payload as formatted JSON in a disclosure that starts closed. Text that is not complete JSON (arguments
 * cut at the storage limit) is shown as it was stored.
 */
export function JsonDisclosure({ summary, label, parsed }: { summary: string; label: string; parsed: ParsedToolJson }) {
    const text = parsed.ok ? JSON.stringify(parsed.value, null, 2) : parsed.raw
    return (
        <Disclosure summary={summary}>
            {!parsed.ok && <p className="admin-hint">Stored text that is not complete JSON, shown as stored.</p>}
            <pre className="json-block" tabIndex={0} role="region" aria-label={label}>{text}</pre>
        </Disclosure>
    )
}

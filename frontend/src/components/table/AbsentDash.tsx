/** A value the record does not state: a muted dash, and the words for a screen reader. */
export function AbsentDash() {
    return (
        <>
            <span className="record-table-absent-dash" aria-hidden="true">–</span>
            <span className="record-table-visually-hidden">Not recorded</span>
        </>
    )
}

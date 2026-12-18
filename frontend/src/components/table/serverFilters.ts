import { familyToken, type MethodSummary } from "../../domain/methodSummary"
import { NONE_VALUE } from "./columns"

/** What the mapping reads of a row: the levels and programs it names. */
export type FilterableRow = { method: MethodSummary }

/** What was asked of the server, and what the browser keeps doing. Facet ids, in the order of the toolbar. */
export type ServerFilters = {
    /** Query parameters, each exactly what the facet says. */
    params: Record<string, string>
    /** The facets the parameters stand for. */
    sent: string[]
    /** The facets with something ticked that the server cannot be asked; the browser applies them to the rows that come back. */
    keptLocal: string[]
}

/** The floor a ticked set of statuses is exactly: the server's order approved, under review, not reviewed. */
const FLOORS: readonly { floor: string; statuses: readonly string[] }[] = [
    { floor: "approved", statuses: ["approved"] },
    { floor: "under_review", statuses: ["approved", "under_review"] },
    { floor: "not_reviewed", statuses: ["approved", "under_review", "not_reviewed"] },
]

function floorOf(ticked: readonly string[]): string | null {
    const set = new Set(ticked)
    return FLOORS.find((entry) => entry.statuses.length === set.size && entry.statuses.every((status) => set.has(status)))?.floor ?? null
}

/**
 * The ref of the one level a family token stands for among the loaded rows; null when it stands for several or none.
 * The token leaves spin out, so it can stand for a second ref among records that were not loaded: the check covers the
 * loaded sample only, and the server then answers for the ref it was given.
 */
function levelRef(token: string, rows: readonly FilterableRow[]): string | null {
    const refs = new Set<string>()
    for (const row of rows) {
        for (const role of row.method.roles) {
            if (familyToken(role.level) === token && role.level.level_of_theory_ref) refs.add(role.level.level_of_theory_ref)
        }
    }
    return refs.size === 1 ? [...refs][0] : null
}

/** Whether a loaded row names this program (`tool`: workflow tool) by that name; a token from an older link names none. */
const named = (rows: readonly FilterableRow[], token: string, which: "program" | "tool"): boolean =>
    rows.some((row) => (which === "tool"
        ? row.method.tool?.name === token
        : row.method.roles.some((role) => role.program?.name === token)))

/**
 * The query parameters that ask the server exactly the question the table's filters ask of a complete list.
 *
 * A facet is sent only when its parameter means the same: a status set that is a floor, one level whose loaded rows
 * share one ref, one program, one workflow tool. The server wants one source calculation to match every provenance
 * parameter at once, while the table ANDs its facets over a record's roles, so at most one of level, program and tool
 * is sent (the first, in that order); the others are left to the table over the rows that come back. A parameter the
 * endpoint does not take (`accepts`) is never sent. The statmech program (`fitting`) is the program that fitted the
 * record, not the one that ran a source calculation, so it is never sent.
 */
export function serverFilterParams(
    filters: Readonly<Record<string, readonly string[]>>,
    rows: readonly FilterableRow[],
    accepts: ReadonlySet<string>,
): ServerFilters {
    const params: Record<string, string> = {}
    const sent: string[] = []
    const ticked = (id: string) => filters[id] ?? []

    const status = ticked("status")
    if (status.length > 0 && accepts.has("min_review_status")) {
        const floor = floorOf(status)
        if (floor) { params.min_review_status = floor; sent.push("status") }
    }

    let provenance = false
    const send = (facet: string, name: string, value: string | null) => {
        if (provenance || value === null || !accepts.has(name)) return
        params[name] = value
        sent.push(facet)
        provenance = true
    }
    const level = ticked("level")
    send("level", "level_of_theory_ref", level.length === 1 ? levelRef(level[0], rows) : null)
    const program = ticked("program")
    send("program", "software", program.length === 1 && named(rows, program[0], "program") ? program[0] : null)
    const tool = ticked("tool")
    send("tool", "workflow_tool", tool.length === 1 && tool[0] !== NONE_VALUE && named(rows, tool[0], "tool") ? tool[0] : null)

    const keptLocal = Object.keys(filters).filter((id) => ticked(id).length > 0 && !sent.includes(id))
    return { params, sent, keptLocal }
}

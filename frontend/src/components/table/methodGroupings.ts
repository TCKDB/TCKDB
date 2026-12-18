import type { LevelKey, Qualifier } from "../../domain/levelLabel"
import { inlineQualifiers, levelKey, levelLine } from "../../domain/levelLabel"
import {
    displayLevel, fullProgram, methodLineParts, NO_LEVEL_TEXT, programLine, shortLine,
    type MethodSummary, type Program,
} from "../../domain/methodSummary"
import { reviewWord } from "../../domain/reviewWords"
import type { GroupingDef } from "./columns"
import type { MethodRow } from "./numberFacets"

/**
 * The group-bys every record table with a method offers: the whole method line, the energy level, the method in any
 * basis, the programs, the workflow tool and the review status. `inline` names the qualifiers that tell two levels of
 * the table apart; `labelOf` prints a program.
 */
export function methodGroupings<R extends MethodRow>(
    rows: readonly R[],
    inline: ReadonlyMap<LevelKey, Qualifier[]>,
    labelOf: (program: Program) => string,
): GroupingDef<R>[] {
    const energyLevel = (row: R) => row.method.roles.find((item) => item.role === "energy")?.level ?? null
    const line = (summary: MethodSummary) => shortLine(summary, inline)
    return [
        {
            id: "level", label: "Level of theory",
            key: (row) => methodLineParts(row.method).map((part) => (part.type === "text" ? part.text : levelKey(part.level))).join(""),
            heading: (members) => line(members[0].method),
        },
        {
            id: "energy", label: "Energy level",
            key: (row) => { const level = energyLevel(row); return level ? levelKey(level) : NO_LEVEL_TEXT },
            heading: (members) => { const level = energyLevel(members[0]); return level ? levelLine(displayLevel(level), inlineQualifiers(rows.flatMap((row) => row.method.roles.map((item) => displayLevel(item.level))))) : NO_LEVEL_TEXT },
        },
        {
            id: "method", label: "Method, any basis",
            key: (row) => { const level = energyLevel(row); return level ? displayLevel(level).method.trim().toLowerCase() : NO_LEVEL_TEXT },
            heading: (members) => { const level = energyLevel(members[0]); return level ? displayLevel(level).method : NO_LEVEL_TEXT },
        },
        {
            id: "programs", label: "Programs",
            key: (row) => programLine(row.method, labelOf),
            heading: (members) => programLine(members[0].method, labelOf) || "No program recorded",
        },
        {
            id: "tool", label: "Workflow tool",
            key: (row) => (row.method.tool ? fullProgram(row.method.tool) : ""),
            heading: (members) => (members[0].method.tool ? labelOf(members[0].method.tool) : "No workflow tool recorded"),
        },
        {
            id: "status", label: "Review status",
            key: (row) => row.review,
            heading: (members) => reviewWord(members[0].review),
        },
    ]
}

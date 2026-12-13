import type { NumberRow } from "../../domain/entryNumbers"
import { displayLevel, structurePrograms, type MethodRole } from "../../domain/methodSummary"
import { inlineQualifiers, levelKey, levelLine } from "../../domain/levelLabel"
import { reviewWord } from "../../domain/reviewWords"
import { NONE_VALUE, type FacetDef } from "./columns"

const LEVEL_ROLES = [
    { id: "energy", label: "energy" },
    { id: "geometry", label: "geometry" },
    { id: "frequency", label: "frequency" },
    { id: "any", label: "any role" },
] as const

const PROGRAM_ROLES = [
    { id: "any", label: "any" },
    { id: "energy", label: "energy" },
    { id: "geometry", label: "geometry and frequencies" },
    { id: "fitting", label: "fitting" },
] as const

const rolesOf = (row: NumberRow, role: string): MethodRole[] => row.method.roles.filter((item) => role === "any" || item.role === role)

const ROLE_NOUN: Readonly<Record<string, string>> = { energy: "Energy", geometry: "Geometry", frequency: "Frequency", fitting: "Fitting" }

const status: FacetDef<NumberRow> = {
    id: "status",
    label: "Status",
    chipLabel: () => "Status",
    values: (row) => [row.review],
    labels: (rows) => new Map(rows.map((row) => [row.review, reviewWord(row.review)])),
}

const level: FacetDef<NumberRow> = {
    id: "level",
    label: "Level of theory",
    roles: LEVEL_ROLES,
    defaultRole: "energy",
    chipLabel: (role) => (role === "any" ? "Level" : `${ROLE_NOUN[role]} level`),
    values: (row, role) => [...new Set(rolesOf(row, role).map((item) => levelKey(item.level)))],
    // Every role's levels are named, so a level ticked under one role stays readable after the role changes.
    labels: (rows) => {
        const levels = rows.flatMap((row) => rolesOf(row, "any").map((item) => item.level))
        const inline = inlineQualifiers(levels.map(displayLevel))
        return new Map(levels.map((level) => [levelKey(level), levelLine(displayLevel(level), inline)]))
    },
}

const program: FacetDef<NumberRow> = {
    id: "program",
    label: "Program",
    roles: PROGRAM_ROLES,
    defaultRole: "any",
    chipLabel: (role) => (role === "any" ? "Program" : `${ROLE_NOUN[role]} program`),
    values: (row, role) => {
        const chosen = role === "fitting" ? [row.method.fitting]
            : role === "any" ? [...structurePrograms(row.method), row.method.fitting]
            : row.method.roles.filter((item) => (role === "geometry" ? item.role !== "energy" : item.role === role)).map((item) => item.program)
        return [...new Set(chosen.flatMap((entry) => (entry ? [entry.name] : [])))]
    },
    labels: (rows, role) => new Map(rows.flatMap((row) => program.values(row, role)).map((name) => [name, name])),
}

const tool: FacetDef<NumberRow> = {
    id: "tool",
    label: "Workflow tool",
    chipLabel: () => "Workflow tool",
    values: (row) => [row.method.tool?.name ?? NONE_VALUE],
    labels: (rows) => new Map(rows.map((row) => {
        const name = row.method.tool?.name
        return name ? [name, name] : [NONE_VALUE, "none recorded"]
    })),
}

/** The filters above a table of numbers, in the order the toolbar lists them. */
export const NUMBER_FACETS: readonly FacetDef<NumberRow>[] = [status, level, program, tool]

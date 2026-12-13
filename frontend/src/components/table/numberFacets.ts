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

/** A transport record's calculations have roles of their own (dipole, single point), so its level has one choice. */
const ANY_LEVEL_ROLE = [{ id: "any", label: "any role" }] as const

const PROGRAM_ROLES = [
    { id: "any", label: "any" },
    { id: "energy", label: "energy" },
    { id: "geometry", label: "geometry and frequencies" },
    { id: "fitting", label: "fitting" },
] as const

const ANY_OR_FITTING = [
    { id: "any", label: "any" },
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

function levelFacet(roles: FacetDef<NumberRow>["roles"], defaultRole: string): FacetDef<NumberRow> {
    return {
        id: "level",
        label: "Level of theory",
        roles,
        defaultRole,
        chipLabel: (role) => (role === "any" ? "Level" : `${ROLE_NOUN[role]} level`),
        values: (row, role) => [...new Set(rolesOf(row, role).map((item) => levelKey(item.level)))],
        // Every role's levels are named, so a level ticked under one role stays readable after the role changes.
        labels: (rows) => {
            const levels = rows.flatMap((row) => rolesOf(row, "any").map((item) => item.level))
            const inline = inlineQualifiers(levels.map(displayLevel))
            return new Map(levels.map((level) => [levelKey(level), levelLine(displayLevel(level), inline)]))
        },
    }
}

function programFacet(roles: FacetDef<NumberRow>["roles"]): FacetDef<NumberRow> {
    const facet: FacetDef<NumberRow> = {
        id: "program",
        label: "Program",
        roles,
        defaultRole: "any",
        chipLabel: (role) => (role === "any" ? "Program" : `${ROLE_NOUN[role]} program`),
        values: (row, role) => {
            const chosen = role === "fitting" ? [row.method.fitting]
                : role === "any" ? [...structurePrograms(row.method), row.method.fitting]
                : row.method.roles.filter((item) => (role === "geometry" ? item.role !== "energy" : item.role === role)).map((item) => item.program)
            return [...new Set(chosen.flatMap((entry) => (entry ? [entry.name] : [])))]
        },
        labels: (rows, role) => new Map(rows.flatMap((row) => facet.values(row, role)).map((name) => [name, name])),
    }
    return facet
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

/** A filter on a stored code (a phase, a model form): the URL keeps the code, the menu shows its wording. */
function codeFacet(id: string, valueId: string, label: string): FacetDef<NumberRow> {
    const value = (row: NumberRow) => row.values.find((candidate) => candidate.id === valueId)
    return {
        id,
        label,
        chipLabel: () => label,
        more: true,
        values: (row) => {
            const code = value(row)?.code
            return code ? [code] : []
        },
        labels: (rows) => new Map(rows.flatMap((row) => {
            const found = value(row)
            return found?.code && found.value ? [[found.code, found.value] as [string, string]] : []
        })),
    }
}

const phase = codeFacet("phase", "phase", "Phase")
const model = codeFacet("model", "model", "Form of the model")
const treatment = codeFacet("treatment", "treatment", "Treatment")
const rotor = codeFacet("rotor", "rotor", "Rigid-rotor kind")

const levelAll = levelFacet(LEVEL_ROLES, "energy")
const programAll = programFacet(PROGRAM_ROLES)

/** The filters above each kind's table, in the order the toolbar lists them; the enum filters sit under "More filters". */
export const THERMO_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, programAll, tool, phase, model]
export const STATMECH_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, programAll, tool, treatment, rotor]
export const TRANSPORT_FACETS: readonly FacetDef<NumberRow>[] = [status, levelFacet(ANY_LEVEL_ROLE, "any"), programFacet(ANY_OR_FITTING), tool]

export const FACETS_BY_KIND = { thermo: THERMO_FACETS, statmech: STATMECH_FACETS, transport: TRANSPORT_FACETS } as const

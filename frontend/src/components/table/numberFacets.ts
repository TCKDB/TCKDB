import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { NumberRow } from "../../domain/entryNumbers"
import { displayLevel, versionOptionLabel, versionToken, type Program } from "../../domain/methodSummary"
import { baseLabel, inlineQualifiers, levelKey, levelLine, qualifierSignature, type LevelFields } from "../../domain/levelLabel"
import { reviewWord } from "../../domain/reviewWords"
import { NONE_VALUE, type FacetDef } from "./columns"
import { listOptions } from "./facetOptions"

/** The step a role is listed under: a stage keeps its name, a transport calculation's role becomes a slug. */
const stepOf = (role: string): string => role.trim().toLowerCase().replaceAll(/\s+/g, "-")

/** What a link written when options named a step meant by each program role. */
const LEGACY_PROGRAM_STEPS: Readonly<Record<string, readonly string[]>> = {
    energy: ["energy"], geometry: ["geometry", "frequency"],
}

const programKey = (program: Program): string => program.ref ?? (program.version ? `${program.name}:${program.version}` : program.name)

/** A level as every step and spin treatment shares it: the catalogue spelling and its qualifiers, with no spin and no ref. */
const levelFamily = (level: LevelOfTheory): LevelFields => ({ ...displayLevel(level), spin_treatment: null, level_of_theory_ref: undefined })

/** The URL token of a level's family; the level filter lists one option per token. */
export const familyToken = (level: LevelOfTheory): string => {
    const family = levelFamily(level)
    return [baseLabel(family), qualifierSignature(family)].filter(Boolean).join("|")
}

/** A link written when options named a step carried the value and the step joined by a dot. */
const oldPairToken = (value: string, step: string): string => `${value}.${step}`

type ProgramEntry = { program: Program; step: string }

/** The programs that ran a record's calculations, with the step each ran in. */
const essEntries = (row: NumberRow): ProgramEntry[] =>
    row.method.roles.flatMap((item) => (item.program ? [{ program: item.program, step: stepOf(item.role) }] : []))

/** The program that built the record from those calculations. */
const fittingEntries = (row: NumberRow): ProgramEntry[] => (row.method.fitting ? [{ program: row.method.fitting, step: "fitting" }] : [])

const unique = (tokens: readonly string[]): string[] => [...new Set(tokens)]

const status: FacetDef<NumberRow> = {
    id: "status",
    label: "Status",
    chipLabel: "Status",
    values: (row) => [row.review],
    options: (rows) => listOptions(rows.map((row) => [row.review, reviewWord(row.review)] as const)),
}

/** `legacyRole`: the role an old link's level was read under when it named none. */
function levelFacet(legacyRole: string): FacetDef<NumberRow> {
    return {
        id: "level",
        label: "Level of theory",
        chipLabel: "Level of theory",
        values: (row) => unique(row.method.roles.map((item) => familyToken(item.level))),
        options: (rows) => {
            const levels = rows.flatMap((row) => row.method.roles.map((item) => item.level))
            const inline = inlineQualifiers(levels.map(levelFamily))
            return listOptions(levels.map((level) => [familyToken(level), levelLine(levelFamily(level), inline)] as const))
        },
        legacy: (rows, value, role) => {
            const asked = role ?? legacyRole
            const items = rows.flatMap((row) => row.method.roles)
            const stepped = items.filter((item) => oldPairToken(levelKey(item.level), stepOf(item.role)) === value)
            const matched = stepped.length > 0 ? stepped : items.filter((item) => levelKey(item.level) === value && (asked === "any" || stepOf(item.role) === asked))
            return unique(matched.map((item) => familyToken(item.level)))
        },
    }
}

const nameOptions = (entries: readonly ProgramEntry[]) => listOptions(entries.map((entry) => [entry.program.name, entry.program.name] as const))

/**
 * Names for a value from an older link, among `entries`: the value and step joined by a dot, a release key, or a bare
 * name; `steps` are the steps a bare name was read under, null for any.
 */
function legacyNames(entries: readonly ProgramEntry[], value: string, steps: readonly string[] | null): string[] {
    const stepped = entries.filter((entry) => oldPairToken(programKey(entry.program), entry.step) === value)
    const keyed = entries.filter((entry) => programKey(entry.program) === value)
    const named = entries.filter((entry) => entry.program.name === value && (steps === null || steps.includes(entry.step)))
    const matched = stepped.length > 0 ? stepped : keyed.length > 0 ? keyed : named
    return unique(matched.map((entry) => entry.program.name))
}

/** The steps an older link's program role meant; null for any. */
const stepsOfRole = (role: string | null): readonly string[] | null => (role === null || role === "any" ? null : (LEGACY_PROGRAM_STEPS[role] ?? []))

const program: FacetDef<NumberRow> = {
    id: "program",
    label: "Electronic structure program",
    chipLabel: "Electronic structure program",
    values: (row) => unique(essEntries(row).map((entry) => entry.program.name)),
    options: (rows) => nameOptions(rows.flatMap(essEntries)),
    legacy: (rows, value, role) => legacyNames(rows.flatMap(essEntries), value, stepsOfRole(role)),
}

const fitting: FacetDef<NumberRow> = {
    id: "fitting",
    label: "Statmech program",
    chipLabel: "Statmech program",
    values: (row) => fittingEntries(row).map((entry) => entry.program.name),
    options: (rows) => nameOptions(rows.flatMap(fittingEntries)),
    legacy: (rows, value, role) => legacyNames(rows.flatMap(fittingEntries), value, role === null || role === "any" || role === "fitting" ? null : []),
    adopts: "program",
    hideEmpty: true,
}

const programsOf = (row: NumberRow): Program[] => [...essEntries(row), ...fittingEntries(row)].map((entry) => entry.program)

/** One option per program name and version, over every program a record names, whichever role it had. */
const version: FacetDef<NumberRow> = {
    id: "version",
    label: "Program version",
    chipLabel: "Program version",
    more: true,
    values: (row) => unique(programsOf(row).map(versionToken)),
    options: (rows) => listOptions(rows.flatMap(programsOf).map((entry) => [versionToken(entry), versionOptionLabel(entry)] as const)),
    within: (rows, filters) => {
        const names = new Set([...(filters.program ?? []), ...(filters.fitting ?? [])])
        if (names.size === 0) return null
        return new Set(rows.flatMap(programsOf).filter((entry) => names.has(entry.name)).map(versionToken))
    },
}

const tool: FacetDef<NumberRow> = {
    id: "tool",
    label: "Workflow tool",
    chipLabel: "Workflow tool",
    values: (row) => [row.method.tool?.name ?? NONE_VALUE],
    options: (rows) => listOptions(rows.map((row) => {
        const name = row.method.tool?.name
        return name ? [name, name] as const : [NONE_VALUE, "none recorded"] as const
    })),
}

/** A filter on a stored code (a phase, a model form): the URL keeps the code, the menu shows its wording. */
function codeFacet(id: string, valueId: string, label: string): FacetDef<NumberRow> {
    const value = (row: NumberRow) => row.values.find((candidate) => candidate.id === valueId)
    return {
        id,
        label,
        chipLabel: label,
        more: true,
        values: (row) => {
            const code = value(row)?.code
            return code ? [code] : []
        },
        options: (rows) => listOptions(rows.flatMap((row) => {
            const found = value(row)
            return found?.code && found.value ? [[found.code, found.value] as const] : []
        })),
    }
}

const phase = codeFacet("phase", "phase", "Phase")
const model = codeFacet("model", "model", "Form of the model")
const treatment = codeFacet("treatment", "treatment", "Treatment")
const rotor = codeFacet("rotor", "rotor", "Rigid-rotor kind")

/** A transport record's calculations have roles of their own (dipole, single point), so an old level link meant any of them. */
const levelAll = levelFacet("energy")
const levelTransport = levelFacet("any")

/** The filters above each kind's table, in the order the toolbar lists them; the enum filters sit under "More filters". */
export const THERMO_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, program, fitting, tool, version, phase, model]
export const STATMECH_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, program, fitting, tool, version, treatment, rotor]
export const TRANSPORT_FACETS: readonly FacetDef<NumberRow>[] = [status, levelTransport, program, fitting, tool, version]

export const FACETS_BY_KIND = { thermo: THERMO_FACETS, statmech: STATMECH_FACETS, transport: TRANSPORT_FACETS } as const

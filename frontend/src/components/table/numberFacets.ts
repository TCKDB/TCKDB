import type { LevelOfTheory } from "../../api/scientificSchemas"
import type { NumberRow } from "../../domain/entryNumbers"
import { displayLevel, programLabeler, type Program } from "../../domain/methodSummary"
import { baseLabel, inlineQualifiers, levelKey, levelLine, qualifierSignature, type LevelFields } from "../../domain/levelLabel"
import { reviewWord } from "../../domain/reviewWords"
import { NONE_VALUE, type FacetDef } from "./columns"
import { listOptions } from "./facetOptions"

/** The step a role is listed under: a stage keeps its name, a transport calculation's role becomes a slug. */
const stepOf = (role: string): string => role.trim().toLowerCase().replaceAll(/\s+/g, "-")

/** What a link written when options named a step meant by each program role. */
const LEGACY_PROGRAM_STEPS: Readonly<Record<string, readonly string[]>> = {
    energy: ["energy"], geometry: ["geometry", "frequency"], fitting: ["fitting"],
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

/** A program with the step it ran in: each role's program, then the program that fitted the record. */
const programEntries = (row: NumberRow): { program: Program; step: string }[] => [
    ...row.method.roles.flatMap((item) => (item.program ? [{ program: item.program, step: stepOf(item.role) }] : [])),
    ...(row.method.fitting ? [{ program: row.method.fitting, step: "fitting" }] : []),
]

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

const program: FacetDef<NumberRow> = {
    id: "program",
    label: "Program",
    chipLabel: "Program",
    values: (row) => unique(programEntries(row).map((entry) => programKey(entry.program))),
    options: (rows) => {
        const label = programLabeler(rows.map((row) => row.method))
        return listOptions(rows.flatMap(programEntries).map((entry) => [programKey(entry.program), label(entry.program)] as const))
    },
    legacy: (rows, value, role) => {
        const entries = rows.flatMap(programEntries)
        const stepped = entries.filter((entry) => oldPairToken(programKey(entry.program), entry.step) === value)
        const steps = role === null || role === "any" ? null : (LEGACY_PROGRAM_STEPS[role] ?? [])
        const matched = stepped.length > 0 ? stepped : entries.filter((entry) => entry.program.name === value && (steps === null || steps.includes(entry.step)))
        return unique(matched.map((entry) => programKey(entry.program)))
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
export const THERMO_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, program, tool, phase, model]
export const STATMECH_FACETS: readonly FacetDef<NumberRow>[] = [status, levelAll, program, tool, treatment, rotor]
export const TRANSPORT_FACETS: readonly FacetDef<NumberRow>[] = [status, levelTransport, program, tool]

export const FACETS_BY_KIND = { thermo: THERMO_FACETS, statmech: STATMECH_FACETS, transport: TRANSPORT_FACETS } as const

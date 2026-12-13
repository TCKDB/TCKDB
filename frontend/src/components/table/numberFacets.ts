import type { NumberRow } from "../../domain/entryNumbers"
import { displayLevel, programLabeler, type Program } from "../../domain/methodSummary"
import { inlineQualifiers, levelKey, levelLine } from "../../domain/levelLabel"
import { reviewWord } from "../../domain/reviewWords"
import { NONE_VALUE, type FacetDef } from "./columns"
import { buildPairOptions, listOptions, pairToken, type Pair } from "./facetOptions"

/** The step a role is listed under: a stage keeps its name, a transport calculation's role becomes a slug. */
const stepOf = (role: string): string => role.trim().toLowerCase().replaceAll(/\s+/g, "-")

/** What a link written before options paired a value with a step meant by each program role. */
const LEGACY_PROGRAM_STEPS: Readonly<Record<string, readonly string[]>> = {
    energy: ["energy"], geometry: ["geometry", "frequency"], fitting: ["fitting"],
}

const programKey = (program: Program): string => program.ref ?? (program.version ? `${program.name}:${program.version}` : program.name)

const levelPairs = (row: NumberRow): Pair[] => row.method.roles.map((item) => ({ value: levelKey(item.level), step: stepOf(item.role) }))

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
        values: (row) => unique(levelPairs(row).map((pair) => pairToken(pair.value, pair.step))),
        options: (rows) => {
            const levels = rows.flatMap((row) => row.method.roles.map((item) => item.level))
            const inline = inlineQualifiers(levels.map(displayLevel))
            const names = new Map(levels.map((level) => [levelKey(level), levelLine(displayLevel(level), inline)]))
            return buildPairOptions(rows, levelPairs, { value: (id) => names.get(id) ?? id })
        },
        legacy: (rows, value, role) => {
            const asked = role ?? legacyRole
            return unique(rows.flatMap(levelPairs)
                .filter((pair) => pair.value === value && (asked === "any" || pair.step === asked))
                .map((pair) => pairToken(pair.value, pair.step)))
        },
    }
}

const program: FacetDef<NumberRow> = {
    id: "program",
    label: "Program",
    chipLabel: "Program",
    values: (row) => unique(programEntries(row).map((entry) => pairToken(programKey(entry.program), entry.step))),
    options: (rows) => {
        const label = programLabeler(rows.map((row) => row.method))
        const names = new Map(rows.flatMap(programEntries).map((entry) => [programKey(entry.program), label(entry.program)]))
        return buildPairOptions(rows, (row) => programEntries(row).map((entry) => ({ value: programKey(entry.program), step: entry.step })), { value: (id) => names.get(id) ?? id })
    },
    legacy: (rows, value, role) => {
        const steps = role === null || role === "any" ? null : (LEGACY_PROGRAM_STEPS[role] ?? [])
        return unique(rows.flatMap(programEntries)
            .filter((entry) => entry.program.name === value && (steps === null || steps.includes(entry.step)))
            .map((entry) => pairToken(programKey(entry.program), entry.step)))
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

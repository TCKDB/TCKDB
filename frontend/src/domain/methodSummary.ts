import type { ReactionFullCalculationEvidence, ReactionKineticsRecord } from "../api/reactionEntryApi"
import type { LevelOfTheory } from "../api/scientificSchemas"
import type { StatmechRecord } from "../api/statmechApi"
import type { ThermoRecord } from "../api/thermoApi"
import type { TransportRecord } from "../api/transportApi"
import { baseLabel, inlineQualifiers, levelKey, levelLine, qualifierSignature, type LevelFields, type LevelKey, type Qualifier } from "./levelLabel"
import type { ProductLevels } from "./productLevels"
import { typeLabel } from "./calculationTypeFormat"
import type { DependencyEdgeInfo } from "./reactionKineticsLevels"
import { words } from "./provenanceFormat"

/** What a record's method is made of: each stage's level with the program that ran it, never one flat list. */

export type Program = { name: string; version: string | null; ref: string | null }

export type MethodRole = {
    /** `energy`, `geometry` or `frequency`; for transport the role word of the source calculation. */
    role: string
    level: LevelOfTheory
    program: Program | null
    /** `not_on_record`: the record names no program for this role; nothing is filled in from another role. */
    programState: "recorded" | "not_on_record"
    calculationRef: string | null
    calculationType: string | null
    /** The level is the record's primary level, put in because the calculation it cites is not among the known ones. */
    standsIn?: boolean
}

export type MethodSummary = {
    roles: MethodRole[]
    /** The program that fitted the record (Arkane, MESS, ...), never an electronic-structure program. */
    fitting: Program | null
    tool: Program | null
    composite: { name: string; ref: string } | null
    /** One provenance level stands in for every stage. */
    levelsFromProvenance: boolean
    energySource: string | null
    /** The program that ran a calculation with no recorded level: it has no role to hang on, but is still named. */
    unleveled?: Program | null
    /** `stages`: energy, geometry and frequency. `calculations`: one role per source calculation. */
    style: "stages" | "calculations" | "calculation"
}

export const NO_LEVEL_TEXT = "No level of theory recorded"

const STAGE_ROLES = ["energy", "geometry", "frequency"] as const
/** The source-calculation role that supplies each stage. */
const CALCULATION_ROLE: Readonly<Record<string, string>> = { energy: "sp", geometry: "opt", frequency: "freq" }

type Wire = Record<string, unknown>

function isWire(value: unknown): value is Wire {
    return typeof value === "object" && value !== null
}

function text(value: unknown): string | null {
    return typeof value === "string" && value.trim() !== "" ? value : null
}

/** A program from a software or workflow-tool release object; null for anything else. */
export function programOf(release: unknown): Program | null {
    if (!isWire(release)) return null
    const name = text(release.software) ?? text(release.workflow_tool)
    if (!name) return null
    return { name, version: text(release.version), ref: text(release.software_release_ref) ?? text(release.workflow_tool_release_ref) }
}

type RoleCalculation = { ref: string | null; type: string | null; program: Program | null }

/** The calculation each stage links, from `calculation_settings`, else the source calculations, else the record's own refs. */
function calculationsByRole(record: {
    calculation_settings?: readonly { role: string; calculation_ref?: string | null; calculation_type?: string | null }[] | null
    source_calculations?: readonly { role: string; calculation_ref?: string | null; calculation_type?: string | null; software_release?: unknown }[] | null
}, fallbackRefs: Partial<Record<string, string | null | undefined>> = {}): Map<string, RoleCalculation> {
    const out = new Map<string, RoleCalculation>()
    for (const role of STAGE_ROLES) {
        const setting = (record.calculation_settings ?? []).find((candidate) => candidate.role === role && candidate.calculation_ref)
        const source = (record.source_calculations ?? []).find((candidate) => candidate.role === CALCULATION_ROLE[role])
        const ref = setting?.calculation_ref ?? source?.calculation_ref ?? fallbackRefs[role] ?? null
        out.set(role, { ref, type: setting?.calculation_type ?? (source ? (text((source as Wire).calculation_type) ?? CALCULATION_ROLE[role]) : null), program: programOf(source?.software_release) })
    }
    return out
}

/** The per-role program the server sends on `levels` (`geometry_software_release`, ...), read from the raw wire object. */
function wireProgram(levels: unknown, role: string): Program | null {
    return isWire(levels) ? programOf(levels[`${role}_software_release`]) : null
}

function stageRoles(levels: ProductLevels, rawLevels: unknown, calculations: Map<string, RoleCalculation>, primary: { ref: string | null; program: Program | null } | null): MethodRole[] {
    const out: MethodRole[] = []
    for (const role of STAGE_ROLES) {
        const level = levels[role]
        if (!level) continue
        const calculation = calculations.get(role)
        const program = wireProgram(rawLevels, role)
            ?? calculation?.program
            ?? (primary && primary.ref && primary.ref === calculation?.ref ? primary.program : null)
        out.push({
            role, level, program, programState: program ? "recorded" : "not_on_record",
            calculationRef: calculation?.ref ?? null, calculationType: calculation?.type ?? null,
        })
    }
    return out
}

function compositeOf(roles: readonly MethodRole[]): MethodSummary["composite"] {
    const scheme = roles.find((item) => item.role === "energy")?.level.composite_scheme
    return scheme ? { name: scheme.name, ref: scheme.composite_scheme_ref } : null
}

export function thermoMethod(record: ThermoRecord, levels: ProductLevels, levelsFromProvenance: boolean): MethodSummary {
    const provenance = record.provenance
    const calculations = calculationsByRole(record, { energy: provenance?.sp_calculation_ref, frequency: provenance?.freq_calculation_ref })
    const primary = provenance?.primary_calculation
    const roles = stageRoles(levels, record.levels, calculations, primary ? { ref: primary.calculation_ref ?? null, program: programOf(primary.software) } : null)
    return {
        roles, fitting: programOf(provenance?.software_release), tool: programOf(provenance?.workflow_tool_release),
        composite: compositeOf(roles), levelsFromProvenance, energySource: levels.energy_source ?? null, style: "stages",
    }
}

export function statmechMethod(record: StatmechRecord, levels: ProductLevels): MethodSummary {
    const roles = stageRoles(levels, record.levels, calculationsByRole(record as Parameters<typeof calculationsByRole>[0]), null)
    return {
        roles, fitting: programOf(record.software_release), tool: programOf(record.workflow_tool_release),
        composite: compositeOf(roles), levelsFromProvenance: false, energySource: levels.energy_source ?? null, style: "stages",
    }
}

export function transportMethod(record: TransportRecord): MethodSummary {
    const roles: MethodRole[] = []
    for (const calculation of record.source_calculations ?? []) {
        const level = calculation.level_of_theory
        if (!level) continue
        const role = words(calculation.role) ?? calculation.role
        if (roles.some((existing) => existing.role === role && baseLabel(existing.level) === baseLabel(level))) continue
        const program = programOf(calculation.software_release)
        roles.push({
            role, level, program, programState: program ? "recorded" : "not_on_record",
            calculationRef: calculation.calculation_ref ?? null, calculationType: text((calculation as Wire).calculation_type),
        })
    }
    return {
        roles, fitting: programOf(record.software_release), tool: programOf(record.workflow_tool_release),
        composite: null, levelsFromProvenance: false, energySource: null, style: "calculations",
    }
}

// ---------------------------------------------------------------------------
// One calculation
// ---------------------------------------------------------------------------

/**
 * The method of one calculation: its level and the program that ran it, as one role named for the kind of calculation.
 * The workflow tool is a column of its own, so the summary holds none; nothing fitted a calculation.
 */
export function calculationMethod({ ref, type, level, programName, programVersion }: {
    ref: string | null
    type: string
    level: LevelOfTheory | null
    programName: string | null
    programVersion: string | null
}): MethodSummary {
    const program: Program | null = programName ? { name: programName, version: programVersion, ref: null } : null
    return {
        roles: level ? [{ role: typeLabel(type), level, program, programState: program ? "recorded" : "not_on_record", calculationRef: ref, calculationType: type }] : [],
        unleveled: level ? null : program,
        fitting: null, tool: null, composite: null, levelsFromProvenance: false, energySource: null, style: "calculation",
    }
}

/** The method of a calculation a record lists (a source calculation, an observation's calculation) from its wire row. */
export function calculationMethodFromWire(row: {
    calculation_ref?: string | null
    calculation_type?: string | null
    type?: string | null
    level_of_theory?: LevelOfTheory | null
    software_release?: unknown
    /** Not part of the summary: the workflow tool has a column of its own. */
    workflow_tool_release?: unknown
}): MethodSummary {
    const program = programOf(row.software_release)
    return calculationMethod({
        ref: row.calculation_ref ?? null, type: row.calculation_type ?? row.type ?? "", level: row.level_of_theory ?? null,
        programName: program?.name ?? null, programVersion: program?.version ?? null,
    })
}

// ---------------------------------------------------------------------------
// Names and the level line
// ---------------------------------------------------------------------------

/** The fields a level is printed from: a composite recipe's name stands for the level; catalogue names win over the stored spelling. */
export function displayLevel(level: LevelOfTheory): LevelFields {
    const scheme = level.composite_scheme
    if (scheme) return { ...level, method: scheme.name, basis: null }
    const methodName = text((level as Wire).method_name)
    const basisName = text((level as Wire).basis_name)
    if (!methodName && !basisName) return level
    return { ...level, method: methodName ?? level.method, basis: basisName ?? level.basis }
}

const sameSpelling = (a: string, b: string): boolean => a.replace(/\s+/g, "").toLowerCase() === b.replace(/\s+/g, "").toLowerCase()

/** The spelling the level is stored under, as it was deposited. */
export const storedSpelling = (level: LevelOfTheory): string => (level.basis ? `${level.method}/${level.basis}` : level.method)

/** The name the level is stored under, shown when it differs from the printed one by more than letter case and spacing. */
export function depositedAs(level: LevelOfTheory): string | null {
    const stored = storedSpelling(level)
    return sameSpelling(baseLabel(displayLevel(level)), stored) ? null : stored
}

/** A level as every step and spin treatment shares it: the catalogue spelling and its qualifiers, with no spin and no ref. */
export const levelFamily = (level: LevelOfTheory): LevelFields => ({ ...displayLevel(level), spin_treatment: null, level_of_theory_ref: undefined })

/** The URL token of a level's family; a level filter lists one option per token. */
export const familyToken = (level: LevelOfTheory): string => {
    const family = levelFamily(level)
    return [baseLabel(family), qualifierSignature(family)].filter(Boolean).join("|")
}

export type LinePart =
    | { type: "level"; level: LevelOfTheory; shown: LevelFields }
    | { type: "text"; text: string }

const sameMethodAndBasis = (a: LevelOfTheory, b: LevelOfTheory) =>
    a.method.trim().toLowerCase() === b.method.trim().toLowerCase() && (a.basis ?? "").trim().toLowerCase() === (b.basis ?? "").trim().toLowerCase()

function levelPart(level: LevelOfTheory): LinePart {
    return { type: "level", level, shown: displayLevel(level) }
}

/**
 * Line 1 of the method cell as parts. Energy first, then ` // geometry` only when the geometry level differs, then
 * `(freq: ...)` only when the frequency level differs from the geometry in method or basis. When a stage is missing, or
 * the calculations are not stages, each distinct level is followed by the roles it played.
 */
export function methodLineParts(summary: MethodSummary): LinePart[] {
    const roles = summary.roles
    if (roles.length === 0) return [{ type: "text", text: NO_LEVEL_TEXT }]
    if (summary.style === "calculation") return [levelPart(roles[0].level)]
    const byRole = (name: string) => roles.find((item) => item.role === name)?.level ?? null
    const energy = byRole("energy")
    const geometry = byRole("geometry")
    const frequency = byRole("frequency")
    if (summary.style === "stages" && energy && geometry && frequency) {
        const parts: LinePart[] = [levelPart(energy)]
        if (levelKey(geometry) !== levelKey(energy)) parts.push({ type: "text", text: " // " }, levelPart(geometry))
        if (summary.levelsFromProvenance) parts.push({ type: "text", text: " (stage not recorded)" })
        else if (!sameMethodAndBasis(frequency, geometry)) parts.push({ type: "text", text: " (freq: " }, levelPart(frequency), { type: "text", text: ")" })
        if (roles.some((item) => item.standsIn)) parts.push({ type: "text", text: " (energy level stands in)" })
        return parts
    }
    const distinct: { level: LevelOfTheory; roles: string[] }[] = []
    for (const item of roles) {
        const found = distinct.find((candidate) => levelKey(candidate.level) === levelKey(item.level))
        if (found) found.roles.push(item.role)
        else distinct.push({ level: item.level, roles: [item.role] })
    }
    const parts: LinePart[] = []
    distinct.forEach((entry, index) => {
        if (index > 0) parts.push({ type: "text", text: " · " })
        parts.push(levelPart(entry.level), { type: "text", text: ` (${entry.roles.join(", ")})` })
    })
    if (roles.some((item) => item.standsIn)) parts.push({ type: "text", text: " (energy level stands in)" })
    return parts
}

/** Line 1 as plain text; `inline` names the qualifiers that tell two levels of one table apart. */
export function shortLine(summary: MethodSummary, inline: ReadonlyMap<LevelKey, Qualifier[]> = new Map()): string {
    return methodLineParts(summary).map((part) => (part.type === "text" ? part.text : levelLine(part.shown, inline))).join("")
}

/** The qualifiers to print inline for every level of these summaries. */
export function inlineForSummaries(summaries: readonly MethodSummary[]): Map<LevelKey, Qualifier[]> {
    return inlineQualifiers(summaries.flatMap((summary) => summary.roles.map((item) => displayLevel(item.level))))
}

// ---------------------------------------------------------------------------
// Programs
// ---------------------------------------------------------------------------

/** A version without the program's own name in front of it. */
function bareVersion(program: Program): string | null {
    const version = program.version?.trim()
    if (!version) return null
    return version.toLowerCase().startsWith(program.name.toLowerCase()) ? version.slice(program.name.length).trim() || null : version
}

function major(version: string): string | null {
    return /^(\d+)/.exec(version)?.[1] ?? null
}

/** `6`, `6.0` and `6.0.0` are one version. */
function normalised(version: string): string {
    return version.replace(/(\.0+)+$/, "")
}

/** The parts of a version, split on dots; `6.0` and `6` read alike because a missing part counts as 0. */
function parts(version: string): string[] {
    return normalised(version).split(".")
}

/** `version` up to the first part that tells it apart from every other version in `others`, at least the major. */
function shortest(version: string, others: ReadonlySet<string>): string {
    const mine = parts(version)
    let keep = 1
    for (const other of others) {
        const theirs = parts(other)
        if (theirs.join(".") === mine.join(".")) continue
        let at = 0
        while (at < Math.max(mine.length, theirs.length) && (mine[at] ?? "0") === (theirs[at] ?? "0")) at += 1
        keep = Math.max(keep, at + 1)
    }
    return Array.from({ length: keep }, (_, index) => mine[index] ?? "0").join(".")
}

/**
 * A function printing a program's name and major version. Where two programs of one name and major in `summaries`
 * differ inside that major, those print the version up to the first part that differs, so no two different programs
 * read alike in one table.
 */
export function programLabeler(summaries: readonly MethodSummary[]): (program: Program) => string {
    const seen = new Map<string, Set<string>>()
    const key = (program: Program, version: string) => `${program.name}\u0000${major(version)}`
    for (const summary of summaries) {
        for (const program of programsOfSummary(summary)) {
            const version = bareVersion(program)
            if (!version || major(version) === null) continue
            const bucket = seen.get(key(program, version)) ?? new Set<string>()
            bucket.add(normalised(version))
            seen.set(key(program, version), bucket)
        }
    }
    return (program) => {
        const version = bareVersion(program)
        if (!version) return program.name
        const first = major(version)
        if (first === null) return `${program.name} ${version}`
        const bucket = seen.get(key(program, version))
        return `${program.name} ${bucket && bucket.size > 1 ? shortest(version, bucket) : first}`
    }
}

/**
 * What a program-version filter keeps in the link and shows: the name and the version without the name in front or
 * trailing zero parts, so `6.0.0` and `6` are one. A release with no version is the bare name.
 */
export function versionToken(program: Program): string {
    const version = versionOf(program)
    return version ? `${program.name} ${version}` : program.name
}

/** A program's version without its name in front or trailing zero parts; null when the release has none. */
export function versionOf(program: Program): string | null {
    const version = bareVersion(program)
    return version ? normalised(version) : null
}

/** The words of a program-version option: the token, or the words saying the release has no version. */
export function versionOptionLabel(program: Program): string {
    return versionOf(program) ? versionToken(program) : `${program.name} (version not recorded)`
}

function programsOfSummary(summary: MethodSummary): Program[] {
    return [...summary.roles.flatMap((item) => (item.program ? [item.program] : [])), ...(summary.unleveled ? [summary.unleveled] : []), ...(summary.fitting ? [summary.fitting] : []), ...(summary.tool ? [summary.tool] : [])]
}

/** A program with its full version, or the words saying the record leaves the version out. */
export function fullProgram(program: Program): string {
    if (!program.version) return `${program.name} (version not recorded)`
    return program.version.toLowerCase().startsWith(program.name.toLowerCase()) ? program.version : `${program.name} ${program.version}`
}

const programId = (program: Program) => `${program.name}\u0000${program.version ?? ""}`

/** The electronic-structure programs in role order, once each. */
export function structurePrograms(summary: MethodSummary): Program[] {
    const out: Program[] = []
    for (const item of summary.roles) {
        if (item.program && !out.some((existing) => programId(existing) === programId(item.program as Program))) out.push(item.program)
    }
    if (summary.unleveled && !out.some((existing) => programId(existing) === programId(summary.unleveled as Program))) out.push(summary.unleveled)
    return out
}

/** Line 2 as the two halves around the separator: the programs that ran the levels, then the program that fitted and the tool. */
export function programSegments(summary: MethodSummary, label: (program: Program) => string): { structure: string[]; rest: string[] } {
    return {
        structure: structurePrograms(summary).map(label),
        rest: [summary.fitting, summary.tool].flatMap((program) => (program ? [label(program)] : [])),
    }
}

export function programLine(summary: MethodSummary, label: (program: Program) => string): string {
    const { structure, rest } = programSegments(summary, label)
    const head = structure.join(" · ")
    if (rest.length === 0) return head
    return head ? `${head} │ ${rest.join(" · ")}` : `│ ${rest.join(" · ")}`
}

// ---------------------------------------------------------------------------
// Identity
// ---------------------------------------------------------------------------

const fingerprintProgram = (program: Program | null) => (program ? [program.name, program.version ?? null] : null)

/**
 * What makes two method summaries the same method: per role the level (its ref, else method, basis and every
 * qualifier), the program with its full version and whether the record names one; then the fitting program, the
 * workflow tool, the composite recipe and where the levels came from. Calculation refs are left out: they say which
 * job, not which method. Versions are never shortened, so `ORCA 6.0.0` and `ORCA 6.1.0` differ.
 */
export function methodFingerprint(summary: MethodSummary): string {
    return JSON.stringify({
        roles: summary.roles.map((item) => [item.role, levelKey(item.level), fingerprintProgram(item.program), item.programState, item.standsIn ?? false]),
        unleveled: fingerprintProgram(summary.unleveled ?? null),
        fitting: fingerprintProgram(summary.fitting),
        tool: fingerprintProgram(summary.tool),
        composite: summary.composite ? [summary.composite.name, summary.composite.ref] : null,
        fromProvenance: summary.levelsFromProvenance,
        energySource: summary.energySource,
        style: summary.style,
    })
}

// ---------------------------------------------------------------------------
// Kinetics
// ---------------------------------------------------------------------------

/**
 * The method of a rate record. Each stage takes its program from the record's own per-stage release on `levels`, else
 * from the calculation that stage cites (the single point for the energy, the frequency job for the frequencies, and for
 * the geometry the optimisation the cited frequency or single-point job ran on). The record's primary software names no
 * stage and is never attached to one. The fitting program and the workflow tool are the record's own.
 *
 * A rate with no saddle point has no stage levels; its sampling level and its correction level stand as roles of their
 * own, drawn as calculations. They are the record's levels, not another record's.
 */
export function kineticsMethod(
    record: Pick<ReactionKineticsRecord, "levels" | "provenance" | "barrierless">,
    levels: ProductLevels,
    calculationsByRef: ReadonlyMap<string, ReactionFullCalculationEvidence>,
    dependencyEdgesByChildRef: ReadonlyMap<string, DependencyEdgeInfo>,
    /** The energy level is the record's primary level, put in for a single point that is not among the calculations. */
    energyStandsIn = false,
): MethodSummary {
    const provenance = record.provenance
    const optimisation = (childRef: string | null | undefined, edgeRole: string): string | null => {
        const edge = childRef ? dependencyEdgesByChildRef.get(childRef) : undefined
        return edge && edge.role === edgeRole && calculationsByRef.get(edge.parentCalculationRef)?.calculation_type === "opt" ? edge.parentCalculationRef : null
    }
    const refs: Record<string, string | null> = {
        energy: provenance.ts_sp_calculation_ref ?? null,
        frequency: provenance.ts_freq_calculation_ref ?? null,
        geometry: provenance.ts_opt_calculation_ref
            ?? optimisation(provenance.ts_freq_calculation_ref, "freq_on")
            ?? optimisation(provenance.ts_sp_calculation_ref, "single_point_on"),
    }
    const stages: MethodRole[] = []
    for (const stage of STAGE_ROLES) {
        const level = levels[stage]
        if (!level) continue
        const ref = refs[stage]
        const evidence = ref ? calculationsByRef.get(ref) : undefined
        const program = wireProgram(record.levels, stage) ?? programOf(evidence?.software)
        stages.push({
            role: stage, level, program, programState: program ? "recorded" : "not_on_record",
            calculationRef: ref, calculationType: evidence?.calculation_type ?? CALCULATION_ROLE[stage],
            ...(stage === "energy" && energyStandsIn && { standsIn: true }),
        })
    }
    const sampled: MethodRole[] = stages.length > 0 ? [] : [
        ["sampling", record.barrierless?.sampling_level_of_theory],
        ["correction", record.barrierless?.correction_level_of_theory],
    ].flatMap(([name, level]) => (level ? [{
        role: name as string, level: level as LevelOfTheory, program: null, programState: "not_on_record" as const, calculationRef: null, calculationType: null,
    }] : []))
    const roles = stages.length > 0 ? stages : sampled
    return {
        roles, fitting: programOf(provenance.software_release), tool: programOf(provenance.workflow_tool_release),
        composite: compositeOf(roles), levelsFromProvenance: false, energySource: levels.energy_source ?? null,
        style: stages.length > 0 ? "stages" : "calculations",
    }
}

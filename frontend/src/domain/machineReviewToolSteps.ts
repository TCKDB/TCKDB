import { z } from "zod"
import type { AdminJobEvent } from "../types/machineReviewJob"

/**
 * The tool steps of a machine-review job, as an admin reads them: a call paired with its result, and the two
 * payloads parsed for display.
 *
 * A call's `arguments` and a result's `output` are JSON *text*, not objects, and the arguments can be cut
 * mid-string when long, so every parse here has a raw-text fallback and none throws.
 */

export type ToolStep = {
    /** The tool's name, from the stored payload or else the step's own tool name. */
    name: string
    call: AdminJobEvent | null
    result: AdminJobEvent | null
}

export type TimelineItem = { kind: "event"; event: AdminJobEvent } | { kind: "tool"; step: ToolStep }

function payloadName(event: AdminJobEvent): string | null {
    const name = event.detail?.name
    return typeof name === "string" && name !== "" ? name : null
}

function eventToolName(event: AdminJobEvent): string {
    return payloadName(event) ?? event.tool_name ?? "unknown tool"
}

/**
 * The events in order, with each tool call and the first later result of the same tool as one step at the call's place.
 * A call whose result never arrived stays a step; a result with no call is a step of its own.
 */
export function timeline(events: readonly AdminJobEvent[]): TimelineItem[] {
    const items: TimelineItem[] = []
    const unanswered: ToolStep[] = []
    for (const event of events) {
        if (event.kind === "tool_call") {
            const step: ToolStep = { name: eventToolName(event), call: event, result: null }
            unanswered.push(step)
            items.push({ kind: "tool", step })
        } else if (event.kind === "tool_result") {
            const name = eventToolName(event)
            const at = unanswered.findIndex((s) => s.name === name)
            if (at >= 0) {
                unanswered[at].result = event
                unanswered.splice(at, 1)
            } else {
                items.push({ kind: "tool", step: { name, call: null, result: event } })
            }
        } else {
            items.push({ kind: "event", event })
        }
    }
    return items
}

export type ParsedToolJson = { ok: true; value: unknown } | { ok: false; raw: string }

/** A stored payload value as JSON, or its raw text when it is not complete JSON. `null` when nothing was stored. */
export function parseToolJson(text: unknown): ParsedToolJson | null {
    if (text === undefined || text === null) return null
    if (typeof text !== "string") return { ok: true, value: text }
    try {
        return { ok: true, value: JSON.parse(text) as unknown }
    } catch {
        return { ok: false, raw: text }
    }
}

const NumberOrNull = z.number().nullable().default(null)

const ReferenceSchema = z.object({
    dfh_298k_kj_mol: z.number(),
    uncertainty_kj_mol: NumberOrNull,
    uncertainty_exact: z.boolean().default(false),
    uncertainty_kind: z.string().nullable().default(null),
    temperature_k: NumberOrNull,
    phase: z.string().nullable().default(null),
    row_qualifier: z.string().nullable().default(null),
})

const RecordLineSchema = z.object({
    public_ref: z.string(),
    comparable: z.boolean(),
    representation: z.string().nullable().default(null),
    h298_kj_mol: NumberOrNull,
    difference_kj_mol: NumberOrNull,
    difference_in_u: NumberOrNull,
    u_reason: z.string().nullable().default(null),
    reviewed: z.boolean().default(false),
    reason: z.string().nullable().default(null),
})
export type ReferenceRecordLine = z.infer<typeof RecordLineSchema>

const OkSchema = z.object({
    source: z.string(),
    reference: ReferenceSchema,
    records: z.array(RecordLineSchema).default([]),
    records_omitted: z.number().int().default(0),
})

export type ParsedReferenceEnthalpy =
    | { kind: "ok"; source: string; reference: z.infer<typeof ReferenceSchema>; records: ReferenceRecordLine[]; omitted: number }
    | { kind: "not_available"; reason: string }
    | { kind: "error"; code: string }

/** The reference_enthalpy tool's result in the shapes it emits, or `null` for anything else (shown as JSON then). */
export function parseReferenceEnthalpy(value: unknown): ParsedReferenceEnthalpy | null {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return null
    const record = value as Record<string, unknown>
    if (typeof record.error === "string") {
        if (record.error === "not_available" && typeof record.reason === "string") {
            return { kind: "not_available", reason: record.reason }
        }
        return { kind: "error", code: record.error }
    }
    const ok = OkSchema.safeParse(value)
    if (!ok.success) return null
    const { source, reference, records, records_omitted } = ok.data
    return { kind: "ok", source, reference, records, omitted: records_omitted }
}

const InputFromSchema = z.object({
    public_ref: z.string(),
    type: z.string().nullable().default(null),
    level: z.string().nullable().default(null),
    same_level: z.boolean().nullable().default(null),
    link: z.string().nullable().default(null),
})
export type OptimizationInputFrom = z.infer<typeof InputFromSchema>

const OptimizationOkSchema = z.object({
    verdict: z.string(),
    unknown_because: z.array(z.string()).default([]),
    n_steps: z.number().nullable().default(null),
    converged: z.boolean().nullable().default(null),
    rmsd_angstrom: NumberOrNull,
    rmsd_source: z.string().nullable().default(null),
    input_is_output: z.boolean().default(false),
    large_change_threshold_angstrom: NumberOrNull,
    threshold_source: z.string().nullable().default(null),
    input_geometry_source: z.string().nullable().default(null),
    input_from: InputFromSchema.nullable().default(null),
    truncated: z.boolean().default(false),
})
export type OptimizationCheck = z.infer<typeof OptimizationOkSchema>

export type ParsedOptimizationCheck =
    | { kind: "ok"; check: OptimizationCheck }
    | { kind: "not_available"; reason: string }
    | { kind: "error"; code: string }

/** The optimization_check tool's result in the shapes it emits, or `null` for anything else (shown as JSON then). */
export function parseOptimizationCheck(value: unknown): ParsedOptimizationCheck | null {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return null
    const record = value as Record<string, unknown>
    if (typeof record.error === "string") {
        if (record.error === "not_available" && typeof record.reason === "string") {
            return { kind: "not_available", reason: record.reason }
        }
        return { kind: "error", code: record.error }
    }
    const ok = OptimizationOkSchema.safeParse(value)
    return ok.success ? { kind: "ok", check: ok.data } : null
}

/** A token such as `no_reference_row` as words. */
export function tokenWords(token: string): string {
    return token.replace(/_/g, " ")
}

export function formatKjMol(value: number): string {
    return value.toFixed(2)
}

/** Two decimals with an explicit sign on a non-zero value. */
export function formatSigned(value: number): string {
    const text = value.toFixed(2)
    return value > 0 && Number(text) > 0 ? `+${text}` : text
}

export function formatU(value: number): string {
    return formatSigned(value)
}

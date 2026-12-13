import type { ReviewQueueRecord } from "../types/recordReview"
import { tokenWords } from "./apiVocabulary"

/**
 * Words for the signals a curator reviews at scale: the scientific checks on a record, a submission's approval sample
 * and a record's review events. A token this build does not know reads as words, never as the bare code, so a value a
 * newer server sends is still legible.
 */

const CHECK_NAMES: Record<string, string> = {
    gibbs_self_consistency: "Gibbs energy identity",
    thermo_outlier_comparison: "Formation enthalpy against the entry's other values",
    formation_0k_298k_consistency: "0 K and 298 K formation enthalpies",
    kinetics_outlier_comparison: "Rate coefficient against the entry's other rates",
    isotope_identity_consistency: "Isotope identity",
    wide_basin_consistency: "Conformer basin width",
}

/** The name of a scientific check, by the runner name the server sends. */
export function checkNameWords(check: string): string {
    return CHECK_NAMES[check] ?? `Scientific check: ${tokenWords(check)}`
}

const OUTCOMES: Record<string, string> = {
    passed: "passed",
    finding: "found a disagreement",
    not_judged: "not judged (outside what it checks)",
    not_run: "not run",
}

export function checkOutcomeWords(outcome: string): string {
    return OUTCOMES[outcome] ?? tokenWords(outcome)
}

const REASONS: Record<string, string> = {
    full_review: "every record must be checked",
    flagged: "flagged",
    sampled: "in the fixed sample",
}

/** Why an approval needs a record checked. */
export function sampleReasonWords(reason: string): string {
    return REASONS[reason] ?? tokenWords(reason)
}

const RULES: Record<string, string> = {
    full_review: "Every record",
    flagged_and_sample: "Flagged records and a fixed sample",
}

export function sampleRuleWords(rule: string): string {
    return RULES[rule] ?? tokenWords(rule)
}

const EVENTS: Record<string, string> = {
    created: "Review row created",
    status_change: "Status changed",
    basis_change: "Evidence basis changed",
    checked: "Marked checked",
}

export function eventKindWords(kind: string): string {
    return EVENTS[kind] ?? tokenWords(kind)
}

export type ApprovalRuleFacts = {
    rule: string
    full_review_below: number
    sample_floor: number
    reviewable_count: number
    flagged_count: number
    unflagged_count: number
    sample_size: number
}

/**
 * The rule an approval is held to, in a sentence built from the counts and thresholds the server sent. Nothing here
 * assumes a threshold: a server that changes one changes the sentence.
 */
export function approvalRuleSentence(facts: ApprovalRuleFacts): string {
    if (facts.rule === "full_review") {
        return (
            `This submission has ${facts.reviewable_count} reviewable record${facts.reviewable_count === 1 ? "" : "s"}, ` +
            `fewer than ${facts.full_review_below}, so every record must be checked before it can be approved.`
        )
    }
    return (
        `This submission has ${facts.reviewable_count} reviewable records, ${facts.full_review_below} or more: ` +
        `${facts.flagged_count} flagged and ${facts.unflagged_count} unflagged. Every flagged record must be checked, ` +
        `and so must a fixed sample of ${facts.sample_size} of the unflagged ones ` +
        `(never fewer than ${facts.sample_floor}, unless fewer are unflagged).`
    )
}

const SKIPPED: Record<string, string> = {
    evidence_basis_not_approvable: "not backed by calculations with output files",
    evidence_gaps_open: "leaves a field unstated that approval needs",
    required_sources_not_approved: "waits on sources that are not approved",
}

/** Why an approval left a record as it was. */
export function skippedReasonWords(reason: string): string {
    return SKIPPED[reason] ?? tokenWords(reason)
}

/** The refusal of a curator who deposited the record, in words. */
export const SELF_CHECK_WORDS =
    "You deposited this record, so another curator or admin must check it."

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** The counts of what is worth a look, in words. A passed check or one that was not judged is not counted. */
export function signalCounts(record: ReviewQueueRecord): string[] {
    const findings = record.scientific_checks.filter((c) => c.outcome === "finding").length
    return [
        record.deposit_warnings.length > 0 ? plural(record.deposit_warnings.length, "deposit warning", "deposit warnings") : "",
        findings > 0 ? `${plural(findings, "check", "checks")} found a disagreement` : "",
        record.evidence_gaps.length > 0 ? plural(record.evidence_gaps.length, "evidence gap", "evidence gaps") : "",
    ].filter((part) => part !== "")
}

/** The submission states an approval can act on. */
export const APPROVABLE_SUBMISSION_STATUSES: readonly string[] = ["pending", "precheck_passed", "auto_flagged"]

/** Why a submission in this state cannot be approved, in words. */
export function notApprovableWords(status: string): string {
    if (status === "approved") return "This submission was approved before approval samples were stored, so no sample is recorded for it."
    if (status === "rejected") return "This submission was rejected, so it cannot be approved."
    return `This submission is ${tokenWords(status)}, so it cannot be approved.`
}

/** The status named in the server's refusal of an approval from a state it cannot be approved from, or null for any other message. */
export function notApprovableStatusIn(message: string): string | null {
    return /not in an approvable state \(current status: ([a-z_]+)\)/.exec(message)?.[1] ?? null
}

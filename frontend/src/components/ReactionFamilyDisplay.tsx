import type { ReactionFamilyDisplayData } from "../api/reactionFamilyDerivationSchema"
import type { ReactNode } from "react"
import { DepositorNote } from "./DepositorNote"
import { Term } from "./Term"

/** The family text a depositor gave that is not one of TCKDB's reaction families, with its note. */
export type DepositorFamily = { reaction_family: string; reaction_family_source_note?: string | null }

/**
 * A mark that stands beside a value and explains it, with the site's own explanation control (`Term`): a button the
 * keyboard reaches and a screen reader names, whose explanation floats over the page, so opening or closing it never
 * moves the mark or anything around it.
 */
function ExplainedMark({ glyph, label, children }: { glyph: string; label: string; children: string }) {
    return (
        <span className="family-explained">
            <Term label={label} note={children} floating>{glyph}</Term>
        </span>
    )
}

/** Text with a mark after it. The last word and the mark are kept together, so the mark never wraps onto a line of its own. */
function WithMark({ text, className, whole = false, children }: { text: string; className?: string; whole?: boolean; children: ReactNode }) {
    if (whole) return <span className="family-tail"><span className={className}>{text}</span>{children}</span>
    const cut = text.lastIndexOf(" ") + 1
    return (
        <>
            {text.slice(0, cut)}
            <span className="family-tail">{text.slice(cut)}{children}</span>
        </>
    )
}

/** What the asterisk says about a derived family. TCKDB's own wording is used only when every family listed is TCKDB's. */
function derivedText(display: ReactionFamilyDisplayData): string {
    const several = display.families.length > 1
    if (display.families.some((item) => item.origin !== "tckdb")) {
        return several
            ? "The structures of this reaction fit more than one family, so all are listed. TCKDB does not choose between them. The depositor did not state a family."
            : "TCKDB derived this family from the structures of this reaction because the depositor did not state one."
    }
    const derived = several
        ? "The structures of this reaction fit more than one of TCKDB's own families, so all are listed. TCKDB does not choose between them. The depositor did not state a family."
        : "TCKDB's own family, derived from the structures of this reaction because the depositor did not state one."
    const open = display.inconclusive_families.map((item) => item.display_name)
    if (open.length === 0) return `${derived} None of the RMG families TCKDB checks fits.`
    const [checks, kind, verdict] = open.length === 1
        ? ["check", "an RMG family", "it is"]
        : ["checks", "RMG families", "they are"]
    return `${derived} The ${checks} for ${open.join(", ")}, ${kind}, could not be completed, so ${verdict} not ruled out.`
}

function absenceText(display: ReactionFamilyDisplayData): string {
    switch (display.reason) {
        case "no_family_fits": {
            const checked = display.checked_family_count
            const none = checked != null ? `None of the ${checked} families TCKDB checks fits the structures of this reaction.` : "None of the families TCKDB checks fits the structures of this reaction."
            const open = display.inconclusive_families.map((item) => item.display_name)
            if (open.length === 0) return none
            const [checks, families] = open.length === 1 ? ["check", "that family is"] : ["checks", "those families are"]
            return `${none} The ${checks} for ${open.join(", ")} could not be completed, so ${families} not ruled out.`
        }
        case "structures_missing":
            return "TCKDB could not look for a family: a participant of this reaction has no structure."
        case "structures_unreadable":
            return "TCKDB could not look for a family: the structures could not be read as one electronic state."
        default:
            return "TCKDB has not derived a family for this reaction yet, and the depositor did not state one."
    }
}

/**
 * The family a reaction row shows, in one place for every surface that shows one. The names are the server's own
 * (`display_name`); nothing here rewrites an identifier.
 *
 * - The depositor declared a TCKDB family: that family, no mark. One outside TCKDB's list is quoted and marked as theirs;
 *   `prefix` names the field where no label sits beside the value.
 * - The depositor stated none and the structures fit: the family, or all of them joined with "or" when several fit,
 *   and an asterisk saying TCKDB derived it. TCKDB does not choose between several.
 * - Otherwise the absent marker, with the reason behind a button.
 *
 * `family` and `familyDisplayName` are the declared family a response served beside `family_display`; they are used
 * when the response carries no `family_display`.
 */
export function ReactionFamilyDisplay({ display, family, familyDisplayName, depositorSupplied, prefix = "", absent = "not recorded" }: {
    display?: ReactionFamilyDisplayData | null
    family?: string | null
    familyDisplayName?: string | null
    depositorSupplied: DepositorFamily | null | undefined
    prefix?: string
    absent?: string
}) {
    const declared = display?.source === "declared" ? display.families[0]?.display_name : family ? (familyDisplayName ?? family) : undefined
    if (declared) return <>{declared}</>
    if (depositorSupplied) {
        return (
            <span className="depositor-stated">
                {prefix ? `${prefix} stated by the depositor: ` : "Stated by the depositor: "}
                <q>{depositorSupplied.reaction_family}</q>
            </span>
        )
    }
    if (display?.source === "derived" && display.families.length > 0) {
        const several = display.families.length > 1
        const names = display.families.map((item) => item.display_name).join(" or ")
        return (
            <span className="derived-family">
                <WithMark text={names}>
                    <ExplainedMark glyph="*" label={several ? `Why ${names} are listed` : `Why ${names} is marked`}>
                        {derivedText(display)}
                    </ExplainedMark>
                </WithMark>
            </span>
        )
    }
    if (display?.source === "none" && display.reason) {
        return (
            <span className="derived-family">
                <WithMark text={absent} className="absent" whole>
                    <ExplainedMark glyph="?" label="Why no family is shown for this reaction">{absenceText(display)}</ExplainedMark>
                </WithMark>
            </span>
        )
    }
    return <span className="absent">{absent}</span>
}

/** The depositor's family and its source note, quoted in full under a label that says whose words they are. */
export function ReactionFamilyNote({ depositorSupplied }: { depositorSupplied: DepositorFamily | null | undefined }) {
    if (!depositorSupplied) return null
    const lines = [{ label: "Family", text: depositorSupplied.reaction_family }]
    if (depositorSupplied.reaction_family_source_note) lines.push({ label: "Source note", text: depositorSupplied.reaction_family_source_note })
    return (
        <DepositorNote
            inline
            label="Family stated by the depositor"
            lines={lines}
            origin="Typed by the person who deposited this entry. It is not one of TCKDB's reaction families."
        />
    )
}

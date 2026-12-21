import { words } from "../domain/provenanceFormat"
import { DepositorNote } from "./DepositorNote"

/** The family text a depositor gave that is not one of TCKDB's reaction families, with its note. */
export type DepositorFamily = { reaction_family: string; reaction_family_source_note?: string | null }

/**
 * A reaction entry's family as one inline value. A TCKDB family is shown in TCKDB's words. A family the depositor
 * stated that is not one of TCKDB's is quoted and marked as theirs; `prefix` names the field where no label sits
 * beside the value. "not recorded" is said only when the entry states neither.
 */
export function ReactionFamilyValue({ family, depositorSupplied, prefix = "", absent = "not recorded" }: {
    family: string | null | undefined
    depositorSupplied: DepositorFamily | null | undefined
    prefix?: string
    absent?: string
}) {
    if (family) return <>{words(family)}</>
    if (depositorSupplied) {
        return (
            <span className="depositor-stated">
                {prefix ? `${prefix} stated by the depositor: ` : "Stated by the depositor: "}
                <q>{depositorSupplied.reaction_family}</q>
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

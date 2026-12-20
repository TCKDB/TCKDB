import type { ReactionFamilyDerivation } from "../api/reactionFamilyDerivationSchema"
import { words } from "../domain/provenanceFormat"

const ROUTE_WORDS = { atom_map: "atom map", product_match: "product match" } as const

/** One derived family as a short phrase: the family, then how it was found, and "reversed" when the reaction runs the other way. */
export function derivedFamilyPhrase(match: ReactionFamilyDerivation["matches"][number]): string {
    const notes: string[] = [ROUTE_WORDS[match.route]]
    if (match.direction === "reverse") notes.push("reversed")
    return `${words(match.family)} (${notes.join(", ")})`
}

/** The families a reaction's structures fit, as the server derives them, in a line that sits beside the declared family. */
export function DerivedReactionFamilies({ derivation }: { derivation: ReactionFamilyDerivation | null | undefined }) {
    if (!derivation) return null
    if (derivation.status === "structures_missing") return <span className="absent">Families not derived: a participant has no structure.</span>
    if (derivation.status === "structures_unreadable") return <span className="absent">Families not derived: the structures could not be read as one electronic state.</span>
    const byFamily = new Map<string, ReactionFamilyDerivation["matches"]>()
    for (const match of derivation.matches) byFamily.set(match.family, [...(byFamily.get(match.family) ?? []), match])
    const phrases = [...byFamily.values()].map((matches) => {
        const routes = [...new Set(matches.map((match) => ROUTE_WORDS[match.route]))]
        const reversed = matches.every((match) => match.direction === "reverse")
        return `${words(matches[0].family)} (${[...routes, ...(reversed ? ["reversed"] : [])].join(" and ")})`
    })
    const inconclusive = derivation.inconclusive_families.map((item) => words(item.family))
    return (
        <span className="derived-families">
            {phrases.length > 0 ? <>Derived from the structures: {phrases.join("; ")}.</> : <span className="absent">No family derived from the structures.</span>}
            {inconclusive.length > 0 && <> Search limit reached for {inconclusive.join(", ")}.</>}
            {derivation.declared_family_check === "not_checked" && <> The declared family is not one the derivation checks.</>}
            {derivation.warnings.map((warning) => <span key={warning.code} className="derived-families-warning"> {warning.message}</span>)}
        </span>
    )
}

import type { ReactionFamilyDerivation } from "../api/reactionFamilyDerivationSchema"

const ROUTE_WORDS = { atom_map: "atom map", product_match: "product match" } as const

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
        const own = matches[0].origin === "tckdb" ? "TCKDB family, " : ""
        return `${matches[0].display_name} (${own}${[...routes, ...(reversed ? ["reversed"] : [])].join(" and ")})`
    })
    const inconclusive = derivation.inconclusive_families.map((item) => item.display_name)
    return (
        <span className="derived-families">
            {phrases.length > 0 ? <>Derived from the structures: {phrases.join("; ")}.</> : <span className="absent">No family derived from the structures.</span>}
            {inconclusive.length > 0 && <> Check not completed for {inconclusive.join(", ")}, so not ruled out.</>}
            {derivation.declared_family_check === "not_checked" && <> The declared family is not one the derivation checks.</>}
            {derivation.warnings.map((warning) => <span key={warning.code} className="derived-families-warning"> {warning.message}</span>)}
        </span>
    )
}

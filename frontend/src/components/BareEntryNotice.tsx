import { Link } from "react-router-dom"
import { loadEntryReactions } from "../api/entryReactionsApi"
import { namedInText } from "../domain/bareEntry"
import { versionWords } from "../domain/recordWords"
import { useLoaded } from "../hooks/useLoaded"
import { ReactionEquation } from "./ReactionEquation"

/**
 * Says once that no data was deposited for an entry and links the reaction entries that name it. Shown only for an
 * entry proven bare; the reaction read is the entry's own, and a failed one leaves the first sentence alone.
 */
export function BareEntryNotice({ entryRef, smiles }: { entryRef: string; smiles: string }) {
    const state = useLoaded(loadEntryReactions, entryRef)
    const named = state.status === "ready" ? state.data : null
    const more = named ? named.total - named.reactions.length : 0
    return (
        <section className="note empty-projection bare-entry-notice" aria-label="No data deposited">
            <p>
                <span>No data has been deposited for this molecule.</span>
                {named && named.total > 0 && <> <span>{namedInText(named.total)}</span></>}
            </p>
            {named && named.reactions.length > 0 && (
                <ul className="bare-entry-reactions">
                    {named.reactions.map((reaction) => (
                        <li key={reaction.reactionEntryRef}>
                            <Link to={`/reaction-entries/${reaction.reactionEntryRef}`}>
                                <ReactionEquation reactants={reaction.reactants} products={reaction.products} linkParticipants={false} />
                                {reaction.depositPosition !== null && <span className="bare-entry-version"> · {versionWords(reaction.depositPosition)}</span>}
                            </Link>
                        </li>
                    ))}
                    {more > 0 && (
                        <li>
                            and {more} more.{" "}
                            <Link to={`/reactions?reactant_smiles=${encodeURIComponent(smiles)}&orientation=any`}>All reactions of this molecule</Link>
                        </li>
                    )}
                </ul>
            )}
        </section>
    )
}

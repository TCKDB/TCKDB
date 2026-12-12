import { Link } from "react-router-dom"
import { recordRoute } from "../domain/recordRoute"
import { sourceTypeWords } from "../domain/restsOnWording"

/** A source named by its type in words and its public ref, linked where the type has a page. */
export function SourceRef({ type, refValue }: { type: string; refValue: string | null }) {
    const route = recordRoute(type, refValue)
    return (
        <>
            <span className="source-ref-type">{sourceTypeWords(type)}</span>{" "}
            {refValue === null ? (
                <span className="admin-absent">not named</span>
            ) : route ? (
                <Link className="data" to={route}>{refValue}</Link>
            ) : (
                <code className="data">{refValue}</code>
            )}
        </>
    )
}

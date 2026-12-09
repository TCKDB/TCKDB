import { Fragment } from "react"
import { formulaTokens } from "../domain/chemistryFormat"

/**
 * A molecular formula with element counts set as subscripts -- e.g. "H2O"
 * renders as H, then a subscript 2, then O. Ported behaviour, not ported
 * code, from `backend/app/api/landing.py`'s `formulaNode`: see
 * `../domain/chemistryFormat.ts` for why the port is by rule rather than by
 * file.
 *
 * A string that does not parse as element-symbol/count pairs (or does not
 * round-trip back to itself once parsed) renders exactly as it arrived,
 * with no subscripts -- guessing at chemistry is worse than plain text.
 */
export function Formula({ value }: { value: string }) {
    const tokens = formulaTokens(value)
    if (!tokens) return <>{value}</>
    return <>{tokens.map((token, index) => (
        <Fragment key={index}>
            {token.element}
            {token.count && <sub>{token.count}</sub>}
        </Fragment>
    ))}</>
}

/**
 * How a molecule is named: its canonical SMILES, in a data run (`code.data`, never uppercased -- see
 * `text-transform-scientific-guard.test.ts`). The formula is a field of the molecule page, never a name. With no
 * SMILES it renders nothing; each caller says its own words.
 */
export function SpeciesFace({ smiles }: { smiles?: string | null }) {
    if (!smiles) return null
    return <code className="data species-face-smiles" title={smiles}>{smiles}</code>
}

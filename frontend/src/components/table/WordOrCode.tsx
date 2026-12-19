/** A word for a stored code, or the code itself in monospace when the archive has no word for it. */
export function WordOrCode({ word, code }: { word: string | null; code: string }) {
    return word ?? <code className="t-preserve-case">{code}</code>
}

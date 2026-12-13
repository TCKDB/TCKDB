/** A bound as the reader reads it: the stored number divided into the display unit, to six figures. */
export const toDisplay = (stored: number | undefined, scale: number): string => (stored === undefined ? "" : String(Number((stored / scale).toPrecision(6))))

/** What the reader typed as a stored number; undefined for nothing, null for text that is not a number. */
export function toStored(text: string, scale: number): number | undefined | null {
    const trimmed = text.trim().replace("−", "-")
    if (trimmed === "") return undefined
    if (!/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(trimmed)) return null
    return Number((Number(trimmed) * scale).toPrecision(10))
}

/** The key as the archive writes it: a Hill formula of element counts, then `.q` and the integer charge. It carries no isotope labels. */
const SURFACE_KEY = /^((?:[A-Z][a-z]?(?:[1-9][0-9]*)?)+)\.q(0|-?[1-9][0-9]*)$/

/** The formula and charge of a network's surface key; `null` for text that is not one of the archive's keys. */
export function parseSurfaceKey(key: string): { formula: string; charge: number } | null {
    const match = SURFACE_KEY.exec(key)
    return match ? { formula: match[1], charge: Number(match[2]) } : null
}

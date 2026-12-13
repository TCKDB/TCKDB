/** How the rows of a table are laid out under a grouping and a collapse of identical rows; pure, so it is tested alone. */

/** One line of the layout: a row, or several rows that are identical and shown as one until opened. */
export type LayoutItem<R> = { kind: "row"; row: R } | { kind: "same"; rows: R[] }

export type LayoutGroup<R> = {
    /** The group's key; null when the table is not grouped. */
    key: string | null
    /** Every shown row of the group, in the order given. */
    rows: R[]
    items: LayoutItem<R>[]
}

function collapse<R>(rows: readonly R[], identity: ((row: R) => string) | null): LayoutItem<R>[] {
    if (!identity) return rows.map((row) => ({ kind: "row", row }))
    const members = new Map<string, R[]>()
    for (const row of rows) members.set(identity(row), [...(members.get(identity(row)) ?? []), row])
    const placed = new Set<string>()
    const items: LayoutItem<R>[] = []
    for (const row of rows) {
        const key = identity(row)
        if (placed.has(key)) continue
        placed.add(key)
        const same = members.get(key) as R[]
        items.push(same.length > 1 ? { kind: "same", rows: same } : { kind: "row", row })
    }
    return items
}

/**
 * Groups come out in the order their first record has in the archive's list (`archiveIndex`), whatever the sort of
 * `shown`; rows inside a group keep the order they are given in. With an `identity`, rows of one group that share it
 * become one `same` item at the place of its first member. Never a ranking: no group is placed by its values.
 */
export function layoutRows<R>(
    shown: readonly R[],
    archiveIndex: (row: R) => number,
    groupKey: ((row: R) => string) | null,
    identity: ((row: R) => string) | null,
): LayoutGroup<R>[] {
    if (!groupKey) return [{ key: null, rows: [...shown], items: collapse(shown, identity) }]
    const byKey = new Map<string, R[]>()
    for (const row of shown) byKey.set(groupKey(row), [...(byKey.get(groupKey(row)) ?? []), row])
    const first = (rows: R[]) => Math.min(...rows.map(archiveIndex))
    return [...byKey]
        .sort(([, a], [, b]) => first(a) - first(b))
        .map(([key, rows]) => ({ key, rows, items: collapse(rows, identity) }))
}

/** The smallest and largest value a column holds, and how many rows state one and how many do not. Never a mean. */
export function columnRange<R>(rows: readonly R[], value: (row: R) => number | null): { min: number | null; max: number | null; present: number; absent: number } {
    const numbers = rows.map(value).filter((entry): entry is number => entry !== null && Number.isFinite(entry))
    return {
        min: numbers.length > 0 ? Math.min(...numbers) : null,
        max: numbers.length > 0 ? Math.max(...numbers) : null,
        present: numbers.length,
        absent: rows.length - numbers.length,
    }
}

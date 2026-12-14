import type { ShapeRow } from "./conformerGallery"

/** Each calculation's place in the display order: the order the calculations are first met on this shape, listed ones before extra energies. It ranks; it is never printed. */
export type CalculationOrder = ReadonlyMap<string, number>

export function calculationOrder(rows: readonly ShapeRow[]): CalculationOrder {
    const order = new Map<string, number>()
    const meet = (ref: string) => { if (!order.has(ref)) order.set(ref, order.size + 1) }
    // The calculations each observation lists come first, so an energy that an energy read adds later never moves them.
    for (const row of rows) {
        for (const calculation of row.foundBy) meet(calculation.ref)
        for (const energy of row.energies) if (!energy.extra) meet(energy.ref)
    }
    for (const row of rows) for (const energy of row.energies) if (energy.extra) meet(energy.ref)
    return order
}

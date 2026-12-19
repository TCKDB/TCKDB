/** The text of each cell under one header of a table, top row first. */
export function cellsUnder(table: HTMLElement, header: string): (string | null)[] {
    const at = Array.from(table.querySelectorAll("thead th")).findIndex((th) => th.textContent?.trim() === header)
    return Array.from(table.querySelectorAll("tbody tr")).map((row) => row.children[at]?.textContent ?? null)
}

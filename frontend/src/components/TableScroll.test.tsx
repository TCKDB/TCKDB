import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { TableScroll } from "./TableScroll"
import { TableRegionOwnerContext } from "./tableRegionOwnerContext"

afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
})

function stubOverflow(scrollWidth: number, clientWidth: number) {
    class Observer {
        private callback: () => void
        constructor(callback: () => void) { this.callback = callback }
        observe() { this.callback() }
        disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", Observer)
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(scrollWidth)
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(clientWidth)
}

function table() {
    return <table><tbody><tr><td>cell</td></tr></tbody></table>
}

describe("TableScroll", () => {
    beforeEach(() => stubOverflow(900, 300))

    it("is a keyboard-focusable region named for its table while it overflows", () => {
        render(<TableScroll label="Channels in this network">{table()}</TableScroll>)
        const region = screen.getByRole("region", { name: "Channels in this network" })
        expect(region).toHaveAttribute("tabindex", "0")
        expect(region).toHaveClass("table-scroll")
    })

    it("keeps its extra class", () => {
        render(<TableScroll label="Values" className="table-scroll--compact">{table()}</TableScroll>)
        expect(screen.getByRole("region", { name: "Values" })).toHaveClass("table-scroll", "table-scroll--compact")
    })

    it("is a plain wrapper while it does not overflow", () => {
        stubOverflow(300, 300)
        const { container } = render(<TableScroll label="Values">{table()}</TableScroll>)
        const wrapper = container.firstElementChild!
        expect(wrapper).toHaveClass("table-scroll")
        expect(wrapper).not.toHaveAttribute("tabindex")
        expect(wrapper).not.toHaveAttribute("role")
        expect(wrapper).not.toHaveAttribute("aria-label")
        expect(screen.queryByRole("region")).toBeNull()
    })

    it("stays focusable without overflow when told to", () => {
        stubOverflow(300, 300)
        render(<TableScroll label="Values" always>{table()}</TableScroll>)
        expect(screen.getByRole("region", { name: "Values" })).toHaveAttribute("tabindex", "0")
    })

    it("names its region for the record it belongs to, so the regions of several records differ", () => {
        render(
            <>
                <TableRegionOwnerContext.Provider value="record 1"><TableScroll label="Torsions">{table()}</TableScroll></TableRegionOwnerContext.Provider>
                <TableRegionOwnerContext.Provider value="record 2"><TableScroll label="Torsions">{table()}</TableScroll></TableRegionOwnerContext.Provider>
            </>,
        )
        expect(screen.getByRole("region", { name: "Torsions, record 1" })).toBeInTheDocument()
        expect(screen.getByRole("region", { name: "Torsions, record 2" })).toBeInTheDocument()
    })
})

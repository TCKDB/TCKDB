import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { ViewerStage } from "./ViewerStage"
import { PageShell } from "./PageShell"

// Counts how often the mocked library is first loaded. The module cache lasts for the whole file, so this
// is the only test here: any other test that opened the viewer would already have loaded it.
const loaded = vi.hoisted(() => ({ count: 0 }))
vi.mock("3dmol", () => {
    loaded.count += 1
    return {}
})

vi.mock("./GeometryViewer", () => ({
    GeometryViewer: ({ formula }: { formula: string }) => <div data-testid={`live-${formula}`} />,
}))

const ATOMS = [
    { atom_index: 1, element: "C", x: 0, y: 0, z: 0 },
    { atom_index: 2, element: "H", x: 0, y: 0, z: 1.09 },
]

afterEach(cleanup)

describe("ViewerStage preload", () => {
    it("preloads the 3D library on hover, before the button is pressed", async () => {
        const user = userEvent.setup()
        render(<MemoryRouter><PageShell><ViewerStage atoms={ATOMS} formula="CH" xyzText={null} /></PageShell></MemoryRouter>)
        expect(loaded.count).toBe(0)
        await user.hover(screen.getByRole("button", { name: "Show in 3D" }))
        await waitFor(() => expect(loaded.count).toBe(1))
        expect(screen.queryByTestId("live-CH")).toBeNull()
    })
})

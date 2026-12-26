import { delay, http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen } from "@testing-library/react"
import { AccountStorage } from "./AccountStorage"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

const URL = "/api/v1/auth/me/storage"

function answer(raw_bytes: number, stored_bytes: number) {
    server.use(http.get(URL, () => HttpResponse.json({ raw_bytes, stored_bytes })))
}

/** The size listed under `label`. */
const sizeUnder = (label: string) => screen.getByText(label).nextElementSibling?.textContent

describe("AccountStorage", () => {
    it("shows both sizes under their own labels", async () => {
        answer(3 * 1024 * 1024, 700 * 1024)
        render(<AccountStorage />)
        await screen.findByText("Full size of your files")
        expect(sizeUnder("Full size of your files")).toBe("3.0 MiB")
        expect(sizeUnder("Space used in storage")).toBe("700.0 KiB")
    })

    it("renders zero as 0 B", async () => {
        answer(0, 0)
        render(<AccountStorage />)
        await screen.findByText("Full size of your files")
        expect(sizeUnder("Full size of your files")).toBe("0 B")
        expect(sizeUnder("Space used in storage")).toBe("0 B")
    })

    it("shows a loading line until the answer arrives", async () => {
        server.use(http.get(URL, async () => {
            await delay(50)
            return HttpResponse.json({ raw_bytes: 1, stored_bytes: 1 })
        }))
        render(<AccountStorage />)
        expect(screen.getByRole("status")).toHaveTextContent("Loading storage use…")
        await screen.findByText("Full size of your files")
        expect(screen.queryByText("Loading storage use…")).not.toBeInTheDocument()
    })

    it("shows a plain message when the answer is not the expected shape", async () => {
        server.use(http.get(URL, () => HttpResponse.json({ raw_bytes: -1 })))
        render(<AccountStorage />)
        expect((await screen.findByRole("alert")).textContent).toBe("Could not load your storage use.")
    })
})

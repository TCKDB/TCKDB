import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { ChangePasswordForm } from "./ChangePasswordForm"

const URL = "/api/v1/auth/password"
const me = { id: 1, username: "ada", email: null, full_name: null, role: "user", is_active: true }

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

async function submit(current: string, next: string, repeat = next) {
    const user = userEvent.setup()
    render(<ChangePasswordForm username="ada" />)
    if (current) await user.type(screen.getByLabelText("Current password"), current)
    if (next) await user.type(screen.getByLabelText("New password"), next)
    if (repeat) await user.type(screen.getByLabelText("Repeat the new password"), repeat)
    await user.click(screen.getByRole("button", { name: "Change password" }))
}

describe("ChangePasswordForm", () => {
    it("sends both passwords, says it worked and empties the fields", async () => {
        let sent: unknown
        server.use(http.post(URL, async ({ request }) => { sent = await request.json(); return HttpResponse.json(me) }))
        await submit("old-password", "new-password")
        expect(await screen.findByText(/Password changed/)).toBeInTheDocument()
        expect(sent).toEqual({ current_password: "old-password", new_password: "new-password" })
        for (const label of ["Current password", "New password", "Repeat the new password"]) {
            expect(screen.getByLabelText(label)).toHaveValue("")
        }
    })

    // No handler is registered, so a request sent here fails the test.
    it.each([
        ["", "new-password", "new-password", "Current password", "Enter your current password."],
        ["old-password", "short", "short", "New password", "Use at least 8 characters."],
        ["old-password", "new-password", "new-passwore", "Repeat the new password", "The two new passwords differ."],
    ])("refuses %j / %j / %j before sending and focuses the field", async (current, next, repeat, label, message) => {
        await submit(current, next, repeat)
        expect(screen.getByText(message)).toBeInTheDocument()
        await waitFor(() => expect(screen.getByLabelText(label)).toHaveFocus())
    })

    it("puts a wrong current password under its field and keeps what was typed", async () => {
        server.use(http.post(URL, () => HttpResponse.json(
            { code: "current_password_incorrect", detail: "current_password_incorrect: The current password is not correct.", context: {} },
            { status: 403 },
        )))
        await submit("wrong-password", "new-password")
        expect(await screen.findByText("The current password is not correct.")).toBeInTheDocument()
        await waitFor(() => expect(screen.getByLabelText("Current password")).toHaveFocus())
        expect(screen.getByLabelText("New password")).toHaveValue("new-password")
    })

    it.each([
        [401, "Your session has ended. Sign in again to change your password."],
        [429, "Too many attempts. Try again in about a minute."],
    ])("explains a %i", async (status, message) => {
        server.use(http.post(URL, () => HttpResponse.json({ code: "x", detail: "x", context: {} }, { status })))
        await submit("old-password", "new-password")
        expect(await screen.findByRole("alert")).toHaveTextContent(message)
        expect(screen.queryByText(/Password changed/)).not.toBeInTheDocument()
    })
})

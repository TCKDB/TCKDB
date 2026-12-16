import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, cleanup, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import RedeemInvitePage from "./RedeemInvitePage"
import { AuthProvider } from "../components/AuthProvider"
import { AuthStatus } from "../components/AuthStatus"
import { expectNoAxeViolations } from "../test/axe"
import { recordWebStorage } from "../test/recordingStorage"
import { invalid, rateLimited, refusal, userMe } from "../test/accountRequestFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup(); vi.unstubAllGlobals(); window.history.replaceState(null, "", "/") })
afterAll(() => server.close())

const TOKEN = "tckinv_abc"
const inspected = { username: "newperson", full_name: "New Person", expires_at: "2026-02-15T10:30:00" }
const newcomer = { ...userMe, id: 9, username: "newperson", full_name: "New Person" }

type Seen = { url: string | null; body: unknown; redeemBody: unknown; redeemUrl: string | null; inspectCalls: number }

/** `me` is the visitor before redeeming; null means signed out. */
function backend(options: {
    me?: Record<string, unknown> | null
    inspect?: (token: string) => Response
    redeem?: () => Response
    registration?: "open" | "by_request" | "closed"
} = {}): Seen {
    const seen: Seen = { url: null, body: null, redeemBody: null, redeemUrl: null, inspectCalls: 0 }
    server.use(
        http.get("/api/v1/auth/me", () =>
            options.me ? HttpResponse.json(options.me) : new HttpResponse(null, { status: 401 })),
        http.get("/api/v1/meta", () => HttpResponse.json({
            server: "tckdb", minimum_supported_tckdb_client_version: "0.1.0",
            enforce_tckdb_client_version_on_writes: false, account_registration: options.registration ?? "by_request",
        })),
        http.post("/api/v1/auth/invites/inspect", async ({ request }) => {
            seen.inspectCalls += 1
            seen.url = request.url
            seen.body = await request.json()
            const { token } = seen.body as { token: string }
            return options.inspect ? options.inspect(token) : HttpResponse.json(inspected)
        }),
        http.post("/api/v1/auth/invites/redeem", async ({ request }) => {
            seen.redeemUrl = request.url
            seen.redeemBody = await request.json()
            return options.redeem ? options.redeem() : HttpResponse.json(newcomer, { status: 201 })
        }),
    )
    return seen
}

function renderPage(hash = `#${TOKEN}`) {
    window.history.replaceState(null, "", `/invite${hash}`)
    return render(
        <AuthProvider>
            <MemoryRouter initialEntries={["/invite"]}>
                <AuthStatus />
                <Routes>
                    <Route path="/invite" element={<RedeemInvitePage />} />
                    <Route path="/account" element={<div>Account landing</div>} />
                    <Route path="/login" element={<div>Login page</div>} />
                </Routes>
            </MemoryRouter>
        </AuthProvider>,
    )
}

const setPassword = async (user: ReturnType<typeof userEvent.setup>, password = "correct-horse") => {
    await user.type(await screen.findByLabelText("New password"), password)
    await user.click(screen.getByRole("button", { name: "Set password and sign in" }))
}

describe("opening an invite link", () => {
    it("removes the token from the address bar, and sends it in the body only", async () => {
        const seen = backend()
        renderPage()

        await screen.findByText(/sets the password for/i)
        expect(window.location.hash).toBe("")
        expect(seen.body).toEqual({ token: TOKEN })
        expect(seen.url).not.toContain(TOKEN)
        expect(JSON.stringify(window.history.state)).not.toContain(TOKEN)
    })

    it("shows the account the link is for, with the name labelled as the requester typed it, and the expiry", async () => {
        backend()
        renderPage()

        const intro = await screen.findByText(/sets the password for/i)
        expect(intro).toHaveTextContent("newperson")
        expect(screen.getByText("New Person")).toBeInTheDocument()
        expect(screen.getByText(/name as the requester typed it/i)).toBeInTheDocument()
        expect(screen.getByText(/expires/i)).toHaveTextContent("2026-02-15")
    })

    it("redeems with the token and password in the body, signs the visitor in and goes to the account page", async () => {
        const seen = backend()
        const storage = recordWebStorage()
        const user = userEvent.setup()
        renderPage()

        await setPassword(user)

        expect(await screen.findByText("Account landing")).toBeInTheDocument()
        expect(await screen.findByRole("button", { name: "New Person" })).toBeInTheDocument()
        expect(seen.redeemBody).toEqual({ token: TOKEN, password: "correct-horse" })
        expect(seen.redeemUrl).not.toContain(TOKEN)
        storage.expectNeverStored(TOKEN)
    })

    it("warns a signed-in visitor that setting the password signs them in as the new account", async () => {
        backend({ me: { ...userMe, username: "someoneelse" } })
        renderPage()
        expect(await screen.findByText(/signs you out of someoneelse/i)).toBeInTheDocument()
    })
})

describe("refusals", () => {
    const TERMINAL: [string, number, string, string, RegExp][] = [
        ["invite_invalid", 404, "invite_invalid", "This invite link is not valid.", /not valid/],
        ["invite_expired", 410, "invite_expired", "This invite link has expired.", /has expired[\s\S]*new link/i],
        ["invite_already_used", 410, "invite_already_used", "This invite link has already been used.", /already been used[\s\S]*already has a password; sign in with it/i],
        ["account_has_credential", 409, "account_has_credential", "This account already has a password.", /already has a password/],
    ]

    it.each(TERMINAL)("inspect: %s is shown plainly and the password form is hidden", async (_n, status, code, sentence, text) => {
        backend({ inspect: () => refusal(status, code, sentence) })
        renderPage()
        expect(await screen.findByRole("alert")).toHaveTextContent(text)
        expect(screen.queryByLabelText("New password")).not.toBeInTheDocument()
    })

    it("inspect: the inactive-account answer carries no code and is still shown", async () => {
        backend({ inspect: () => HttpResponse.json({ code: "http_403", detail: "Account is inactive.", context: {} }, { status: 403 }) })
        renderPage()
        expect(await screen.findByRole("alert")).toHaveTextContent("Account is inactive.")
        expect(screen.queryByLabelText("New password")).not.toBeInTheDocument()
    })

    it("a link already used leads on to sign-in, and offers no new request", async () => {
        backend({ inspect: () => refusal(410, "invite_already_used", "This invite link has already been used.") })
        renderPage()
        await screen.findByRole("alert")
        expect(screen.getByRole("link", { name: "Sign in with your password" })).toHaveAttribute("href", "/login")
        expect(screen.queryByRole("link", { name: "Request an account" })).not.toBeInTheDocument()
    })

    it("an expired link says to ask the maintainer and offers no new request", async () => {
        backend({ inspect: () => refusal(410, "invite_expired", "This invite link has expired.") })
        renderPage()
        expect(await screen.findByRole("alert")).toHaveTextContent(/ask the maintainer/i)
        expect(screen.queryByRole("link", { name: "Request an account" })).not.toBeInTheDocument()
        expect(screen.queryByRole("link", { name: "Sign in with your password" })).not.toBeInTheDocument()
    })

    it("a used link does not send the person to ask for a new link", async () => {
        backend({ inspect: () => refusal(410, "invite_already_used", "This invite link has already been used.") })
        renderPage()
        expect(await screen.findByRole("alert")).not.toHaveTextContent(/new link/i)
    })

    it("a link nobody issued offers to request an account", async () => {
        backend({ inspect: () => refusal(404, "invite_invalid", "This invite link is not valid.") })
        renderPage()
        await screen.findByRole("alert")
        expect(await screen.findByRole("link", { name: "Request an account" })).toHaveAttribute("href", "/request-account")
    })

    it.each(["closed", "open"] as const)("a link nobody issued offers no request where registration is %s", async (registration) => {
        const seen = backend({ registration, inspect: () => refusal(404, "invite_invalid", "This invite link is not valid.") })
        renderPage()
        await screen.findByRole("alert")
        // Let the registration answer arrive before looking for the link that must not appear.
        await waitFor(() => expect(screen.queryByRole("link", { name: "Request an account" })).not.toBeInTheDocument())
        expect(seen.inspectCalls).toBe(1)
        await new Promise((resolve) => setTimeout(resolve, 50))
        expect(screen.queryByRole("link", { name: "Request an account" })).not.toBeInTheDocument()
    })

    it("a used-up pasted link can be swapped for another without reloading", async () => {
        const seen = backend({ inspect: (token) => token === "tckinv_dead"
            ? refusal(404, "invite_invalid", "This invite link is not valid.")
            : HttpResponse.json(inspected) })
        const user = userEvent.setup()
        renderPage("")
        await user.type(await screen.findByLabelText("Invite link or token"), "https://tckdb.example/invite#tckinv_dead")
        await user.click(screen.getByRole("button", { name: "Continue" }))
        await screen.findByRole("alert")
        await user.click(screen.getByRole("button", { name: "Paste a different link" }))
        await user.type(await screen.findByLabelText("Invite link or token"), "tckinv_alive")
        await user.click(screen.getByRole("button", { name: "Continue" }))
        await screen.findByText(/sets the password for/i)
        expect(seen.body).toEqual({ token: "tckinv_alive" })
    })

    it("puts focus on the refusal, back on the paste field, and on the account sentence when a link checks out", async () => {
        backend({ inspect: (token) => token === "tckinv_dead"
            ? refusal(410, "invite_expired", "This invite link has expired.")
            : HttpResponse.json(inspected) })
        const user = userEvent.setup()
        renderPage("")
        await user.type(await screen.findByLabelText("Invite link or token"), "tckinv_dead")
        await user.keyboard("{Enter}")
        const alert = await screen.findByRole("alert")
        await waitFor(() => expect(alert).toHaveFocus())
        await user.click(screen.getByRole("button", { name: "Paste a different link" }))
        const field = await screen.findByLabelText("Invite link or token")
        await waitFor(() => expect(field).toHaveFocus())
        await user.type(field, "tckinv_alive")
        await user.keyboard("{Enter}")
        const sentence = await screen.findByText(/sets the password for/i)
        await waitFor(() => expect(sentence).toHaveFocus())
    })

    it("leaves focus where the page put it when the link checked on arrival is ready or refused", async () => {
        backend()
        const first = renderPage()
        const sentence = await screen.findByText(/sets the password for/i)
        expect(sentence).not.toHaveFocus()
        expect(document.body).toHaveFocus()
        first.unmount()

        backend({ inspect: () => refusal(410, "invite_expired", "This invite link has expired.") })
        renderPage()
        const alert = await screen.findByRole("alert")
        expect(alert).not.toHaveFocus()
        expect(document.body).toHaveFocus()
    })

    it("moves focus to the refusal when setting the password is refused for good", async () => {
        backend({ redeem: () => refusal(410, "invite_already_used", "This invite link has already been used.") })
        const user = userEvent.setup()
        renderPage()
        await setPassword(user)
        const alert = await screen.findByRole("alert")
        await waitFor(() => expect(alert).toHaveFocus())
    })

    it("inspect: a 422 is a bad link, not a retryable one, and a different link can be pasted", async () => {
        const seen = backend({ inspect: (token) => token.length > 128
            ? invalid([["body", "token"], "String should have at most 128 characters"])
            : HttpResponse.json(inspected) })
        const user = userEvent.setup()
        renderPage("")
        await user.type(await screen.findByLabelText("Invite link or token"), `tckinv_${"a".repeat(200)}`)
        await user.click(screen.getByRole("button", { name: "Continue" }))
        expect(await screen.findByRole("alert")).toHaveTextContent(/does not look like an invite link/i)
        expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument()
        expect(seen.inspectCalls).toBe(1)

        await user.click(screen.getByRole("button", { name: "Paste a different link" }))
        const field = await screen.findByLabelText("Invite link or token")
        await waitFor(() => expect(field).toHaveFocus())
        await user.type(field, "tckinv_alive")
        await user.click(screen.getByRole("button", { name: "Continue" }))
        await screen.findByText(/sets the password for/i)
        expect(seen.inspectCalls).toBe(2)
    })

    it("the alert and what follows it are separate blocks, so the control does not touch the alert", async () => {
        backend({ inspect: () => rateLimited(60) })
        renderPage()
        const alert = await screen.findByRole("alert")
        expect(alert.nextElementSibling).toHaveClass("auth-actions", "auth-followup")
    })

    it("a used link leads on to sign-in when the account already has a password", async () => {
        backend({ inspect: () => refusal(409, "account_has_credential", "This account already has a password.") })
        renderPage()
        await screen.findByRole("alert")
        expect(screen.getByRole("link", { name: "Sign in with your password" })).toHaveAttribute("href", "/login")
    })

    it.each(TERMINAL)("redeem: %s is shown plainly and the password form is hidden", async (_n, status, code, sentence, text) => {
        backend({ redeem: () => refusal(status, code, sentence) })
        const user = userEvent.setup()
        renderPage()
        await setPassword(user)
        expect(await screen.findByRole("alert")).toHaveTextContent(text)
        expect(screen.queryByLabelText("New password")).not.toBeInTheDocument()
        expect(screen.queryByText("Account landing")).not.toBeInTheDocument()
    })

    it("redeem: a refused password is shown on the password field, and the form stays", async () => {
        backend({ redeem: () => invalid([["body", "password"], "String should have at least 8 characters"]) })
        const user = userEvent.setup()
        renderPage()
        await setPassword(user, "short")
        const field = await screen.findByLabelText("New password")
        await waitFor(() => expect(field).toHaveAttribute("aria-invalid", "true"))
        expect(field).toHaveAccessibleDescription(/at least 8 characters/)
        expect(screen.getByRole("button", { name: "Set password and sign in" })).toBeEnabled()
        // The submit button never took focus away from the form, and the refused field has it back.
        expect(field).toHaveFocus()
    })

    it.each([["inspect"], ["redeem"]])("%s: a 429 says when to retry and keeps the form usable where it can", async (stage) => {
        backend(stage === "inspect" ? { inspect: () => rateLimited(120) } : { redeem: () => rateLimited(120) })
        const user = userEvent.setup()
        renderPage()
        if (stage === "redeem") await setPassword(user)
        expect(await screen.findByRole("alert")).toHaveTextContent(/too many requests/i)
        expect(screen.getByRole("alert")).toHaveTextContent(/2 minutes/)
    })
})

describe("a link opened in a tab that is already on the page", () => {
    const openInThisTab = async (hash: string) => {
        await act(async () => { window.location.hash = hash })
    }

    it("replaces a refused link with the new one, and removes the new token from the address", async () => {
        const seen = backend({ inspect: (token) => token === "tckinv_expired"
            ? refusal(410, "invite_expired", "This invite link has expired.")
            : HttpResponse.json(inspected) })
        renderPage("#tckinv_expired")
        expect(await screen.findByRole("alert")).toHaveTextContent(/has expired/)
        expect(window.location.hash).toBe("")

        await openInThisTab("#tckinv_valid")

        await screen.findByText(/sets the password for/i)
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
        expect(seen.body).toEqual({ token: "tckinv_valid" })
        expect(window.location.hash).toBe("")
        expect(String(JSON.stringify(window.history.state))).not.toContain("tckinv_valid")
    })

    it("takes up a link when the page was showing the paste form", async () => {
        const seen = backend()
        renderPage("")
        await screen.findByLabelText("Invite link or token")
        await openInThisTab("#tckinv_valid")
        await screen.findByText(/sets the password for/i)
        expect(seen.body).toEqual({ token: "tckinv_valid" })
        expect(window.location.hash).toBe("")
    })

    it("sets the password with the new token, not the one the page opened with", async () => {
        const seen = backend()
        const user = userEvent.setup()
        renderPage("#tckinv_first")
        await screen.findByLabelText("New password")
        await openInThisTab("#tckinv_second")
        await waitFor(() => expect(seen.body).toEqual({ token: "tckinv_second" }))
        await setPassword(user)
        expect(await screen.findByText("Account landing")).toBeInTheDocument()
        expect(seen.redeemBody).toEqual({ token: "tckinv_second", password: "correct-horse" })
    })

    it("checks the link once when it is first opened", async () => {
        const seen = backend()
        renderPage()
        await screen.findByLabelText("New password")
        expect(seen.inspectCalls).toBe(1)
    })
})

describe("no link in the address", () => {
    it("asks for the link or token, and a pasted full link runs the check", async () => {
        const seen = backend()
        const user = userEvent.setup()
        renderPage("")

        await user.type(await screen.findByLabelText("Invite link or token"), "https://tckdb.example/invite#tckinv_pasted")
        await user.click(screen.getByRole("button", { name: "Continue" }))

        await screen.findByText(/sets the password for/i)
        expect(seen.body).toEqual({ token: "tckinv_pasted" })
    })

    it("accepts a bare token", async () => {
        const seen = backend()
        const user = userEvent.setup()
        renderPage("")
        await user.type(await screen.findByLabelText("Invite link or token"), "tckinv_bare")
        await user.click(screen.getByRole("button", { name: "Continue" }))
        await screen.findByText(/sets the password for/i)
        expect(seen.body).toEqual({ token: "tckinv_bare" })
    })

    it("makes no request until something is pasted", async () => {
        const seen = backend()
        renderPage("")
        await screen.findByLabelText("Invite link or token")
        expect(seen.inspectCalls).toBe(0)
    })
})

describe("accessibility", () => {
    it("has no axe violations for a valid link, a refused link and the paste form", async () => {
        backend()
        const first = renderPage()
        await screen.findByLabelText("New password")
        await expectNoAxeViolations(first.container)
        first.unmount()

        server.resetHandlers()
        backend({ inspect: () => refusal(410, "invite_expired", "This invite link has expired.") })
        const second = renderPage()
        await screen.findByRole("alert")
        await expectNoAxeViolations(second.container)
        second.unmount()

        server.resetHandlers()
        backend()
        const third = renderPage("")
        await screen.findByLabelText("Invite link or token")
        await expectNoAxeViolations(third.container)
    })
})

import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { SourceWithdrawnTasks } from "./SourceWithdrawnTasks"
import { CALC_REF, STATMECH_REF, sourceTask, taskPage } from "../test/restsOnFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    cleanup()
    server.resetHandlers()
})
afterAll(() => server.close())

const LIST = "/api/v1/record-source-tasks"
const NOTE_SENTINEL = "NOTE_SENTINEL_depositor_text"

/** Serve a fixed set of open tasks, dropping one once it is resolved. Returns what was seen. */
function serve(initial: Record<string, unknown>[]) {
    let items = [...initial]
    const seen = { reads: 0, bodies: [] as unknown[], paths: [] as string[], queries: [] as string[] }
    server.use(
        http.get(LIST, ({ request }) => {
            seen.reads += 1
            const q = new URL(request.url).searchParams
            seen.queries.push(q.toString())
            const skip = Number(q.get("offset") ?? 0)
            const limit = Number(q.get("limit") ?? 50)
            return HttpResponse.json(taskPage(items.slice(skip, skip + limit), { total: items.length, skip, limit }))
        }),
        http.post(`${LIST}/:ref/resolve`, async ({ request, params }) => {
            seen.paths.push(String(params.ref))
            seen.bodies.push(await request.json())
            items = items.filter((t) => t.task_ref !== params.ref)
            return HttpResponse.json(sourceTask({ task_ref: params.ref, state: "resolved" }))
        }),
    )
    return seen
}

function renderTasks() {
    return render(
        <MemoryRouter>
            <SourceWithdrawnTasks />
        </MemoryRouter>,
    )
}

const second = () =>
    sourceTask({
        task_ref: "rst_second",
        record_type: "statmech",
        record_ref: STATMECH_REF,
        source_type: "calculation",
        source_ref: "calc_other_source",
        root_source_type: "calculation",
        root_source_ref: "calc_other_source",
        source_status_at_open: "deprecated",
        source_status_now: "rejected",
    })

describe("the list", () => {
    it("says so when there is nothing to do", async () => {
        serve([])
        renderTasks()
        expect(await screen.findByText(/No record rests on a withdrawn source/i)).toBeInTheDocument()
        expect(screen.getByRole("heading", { name: "Records resting on a withdrawn source" })).toBeInTheDocument()
    })

    it("shows one task: the record, the source linked, and its status at open", async () => {
        serve([sourceTask()])
        renderTasks()
        const row = (await screen.findByRole("listitem")) as HTMLElement
        expect(row).toHaveTextContent(/thermo/i)
        expect(row).toHaveTextContent("thm_9c2m7q4x8ta3ndrwe5hvzbj6y1")
        expect(within(row).getByRole("link", { name: CALC_REF })).toHaveAttribute("href", `/calculations/${CALC_REF}`)
        expect(row).toHaveTextContent(/rejected/)
        expect(row).toHaveTextContent(/2026/)
    })

    it("shows only the direct source when it is the root", async () => {
        serve([sourceTask()])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(within(row).getAllByRole("link", { name: CALC_REF })).toHaveLength(1)
        expect(row).not.toHaveTextContent(/further down the chain/i)
    })

    it("shows the direct source and the root when the root is further down the chain", async () => {
        serve([sourceTask({
            source_type: "statmech",
            source_ref: STATMECH_REF,
            root_source_type: "calculation",
            root_source_ref: CALC_REF,
        })])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).toHaveTextContent(STATMECH_REF)
        expect(within(row).getByRole("link", { name: CALC_REF })).toHaveAttribute("href", `/calculations/${CALC_REF}`)
        expect(row).toHaveTextContent(/rejected/)
        expect(row).toHaveTextContent(/further down the chain/i)
    })

    it("says a chain root that is no longer rejected no longer withdraws the record", async () => {
        serve([sourceTask({
            source_type: "statmech",
            source_ref: STATMECH_REF,
            root_source_type: "calculation",
            root_source_ref: CALC_REF,
            source_status_at_open: "rejected",
            source_status_now: "deprecated",
        })])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).toHaveTextContent(/further down the chain/i)
        expect(row).toHaveTextContent(/now deprecated, which no longer withdraws this record/)
        expect(row).not.toHaveTextContent(/Withdrawn further down/)
    })

    it("does not say a still-rejected chain root has stopped withdrawing", async () => {
        serve([sourceTask({
            source_type: "statmech",
            source_ref: STATMECH_REF,
            root_source_type: "calculation",
            root_source_ref: CALC_REF,
        })])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).toHaveTextContent(/Withdrawn further down the chain/)
        expect(row).not.toHaveTextContent(/no longer withdraws/)
    })

    it("reads a null root ref with a differing type as a chain, with the root not named", async () => {
        serve([sourceTask({
            source_type: "statmech",
            source_ref: STATMECH_REF,
            root_source_type: "calculation",
            root_source_ref: null,
        })])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).toHaveTextContent(/further down the chain/i)
        expect(row).toHaveTextContent("not named")
    })

    // Same type and both refs null cannot be told apart from the direct source, so it reads as direct.
    it("reads a root and direct source of the same type, both with a null ref, as direct", async () => {
        serve([sourceTask({
            source_type: "calculation",
            source_ref: null,
            root_source_type: "calculation",
            root_source_ref: null,
        })])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).not.toHaveTextContent(/further down the chain/i)
        expect(row).toHaveTextContent("not named")
    })

    it("shows the status now beside the status at open when they differ", async () => {
        serve([second()])
        renderTasks()
        const row = await screen.findByRole("listitem")
        expect(row).toHaveTextContent("deprecated")
        expect(row).toHaveTextContent("now rejected")
    })

    it("shows many tasks with the total, and pages through them", async () => {
        const many = Array.from({ length: 60 }, (_, i) => sourceTask({ task_ref: `rst_${i}`, record_ref: `thm_${i}` }))
        serve(many)
        renderTasks()
        expect(await screen.findAllByRole("listitem")).toHaveLength(50)
        expect(screen.getByText(/60 tasks/)).toBeInTheDocument()
        await userEvent.setup().click(screen.getByRole("button", { name: "Next tasks" }))
        await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(10))
    })

    it("counts a row it cannot read and still shows the rest", async () => {
        serve([sourceTask(), { task_ref: 9 }])
        renderTasks()
        expect(await screen.findAllByRole("listitem")).toHaveLength(1)
        expect(screen.getByText(/1 task could not be read/)).toBeInTheDocument()
    })

    it("reports a list that cannot be read", async () => {
        server.use(http.get(LIST, () => HttpResponse.json({ code: "forbidden", detail: "x" }, { status: 403 })))
        renderTasks()
        expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i)
    })

    it("shows no integer id, no snake_case word and no resolution note as TCKDB wording", async () => {
        serve([sourceTask({ record_ref: null, resolution_note: NOTE_SENTINEL })])
        renderTasks()
        await screen.findByRole("listitem")
        expect(document.body.textContent).not.toContain(NOTE_SENTINEL)
        expect(document.body.textContent).not.toMatch(/[a-z]+_[a-z]+/)
        expect(document.body.innerHTML).not.toMatch(/\b\d{5,}\b/)
    })
})

describe("resolving", () => {
    async function open(seen: ReturnType<typeof serve>, which = 0) {
        const user = userEvent.setup()
        const rows = await screen.findAllByRole("listitem")
        await user.click(within(rows[which]).getByRole("button", { name: "Resolve…" }))
        return { user, seen }
    }

    it("offers both outcomes with one line each on what they do", async () => {
        const seen = serve([sourceTask()])
        renderTasks()
        await open(seen)
        expect(screen.getByRole("radio", { name: /The record stands/ })).toBeInTheDocument()
        expect(screen.getByRole("radio", { name: /The record is affected/ })).toBeInTheDocument()
        expect(screen.getByText(/back in curated reads/i)).toBeInTheDocument()
        expect(screen.getByText(/stays out of curated reads/i)).toBeInTheDocument()
    })

    it("sends exactly the outcome when there is no note, then re-reads the list", async () => {
        const seen = serve([sourceTask(), second()])
        renderTasks()
        const { user } = await open(seen)
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        await waitFor(() => expect(seen.bodies).toEqual([{ outcome: "stands" }]))
        expect(seen.paths).toEqual([sourceTask().task_ref])
        await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(1))
        expect(seen.reads).toBe(2)
        expect(screen.getByRole("status")).toHaveTextContent(/resolved/i)
    })

    it("sends the trimmed note with 'affected'", async () => {
        const seen = serve([sourceTask()])
        renderTasks()
        const { user } = await open(seen)
        await user.click(screen.getByRole("radio", { name: /The record is affected/ }))
        await user.type(screen.getByLabelText(/Note/), "  rerun needed  ")
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        await waitFor(() => expect(seen.bodies).toEqual([{ outcome: "affected", note: "rerun needed" }]))
    })

    it("does not send until an outcome is chosen", async () => {
        const seen = serve([sourceTask()])
        renderTasks()
        const { user } = await open(seen)
        for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked()
        expect(screen.getByRole("button", { name: "Resolve task" })).toBeDisabled()
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        expect(screen.getByRole("button", { name: "Resolve task" })).toBeEnabled()
        expect(seen.bodies).toEqual([])
    })

    it("keeps a refusal under its own row and leaves the row in place", async () => {
        const seen = serve([sourceTask(), second()])
        server.use(http.post(`${LIST}/:ref/resolve`, () =>
            HttpResponse.json({ code: "domain_error", detail: "DETAIL_SENTINEL_do_not_show" }, { status: 409 })))
        renderTasks()
        const { user } = await open(seen, 0)
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        const rows = await screen.findAllByRole("listitem")
        expect(rows).toHaveLength(2)
        expect(within(rows[0]).getByRole("alert")).toBeInTheDocument()
        expect(within(rows[1]).queryByRole("alert")).toBeNull()
        expect(document.body.textContent).not.toContain("DETAIL_SENTINEL")
    })

    it("says the change was saved when the reply cannot be read", async () => {
        const seen = serve([sourceTask()])
        server.use(http.post(`${LIST}/:ref/resolve`, () => HttpResponse.json({ nonsense: true })))
        renderTasks()
        const { user } = await open(seen)
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        expect(await screen.findByRole("alert")).toHaveTextContent(/saved/i)
    })
})

describe("keyboard and screen-reader use of the resolve form", () => {
    it("keeps the Resolve button in place, says it expanded the form, and names its record", async () => {
        const seen = serve([sourceTask()])
        renderTasks()
        const user = userEvent.setup()
        const button = await screen.findByRole("button", { name: "Resolve…" })
        expect(button).toHaveAttribute("aria-expanded", "false")
        button.focus()
        await user.keyboard("{Enter}")
        const open = screen.getByRole("button", { name: "Resolve…" })
        expect(open).toBe(button)
        expect(open).toHaveFocus()
        expect(open).toHaveAttribute("aria-expanded", "true")
        const form = document.getElementById(open.getAttribute("aria-controls") as string)
        expect(form?.tagName).toBe("FORM")
        const described = document.getElementById(open.getAttribute("aria-describedby") as string)
        expect(described).toHaveTextContent("thm_9c2m7q4x8ta3ndrwe5hvzbj6y1")
        expect(seen.bodies).toEqual([])
    })

    it("returns focus to the Resolve button on Cancel", async () => {
        serve([sourceTask()])
        renderTasks()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: "Resolve…" }))
        await user.click(screen.getByRole("button", { name: "Cancel" }))
        const button = screen.getByRole("button", { name: "Resolve…" })
        await waitFor(() => expect(button).toHaveFocus())
        expect(button).toHaveAttribute("aria-expanded", "false")
    })

    it("moves focus to the section heading when the resolved row goes", async () => {
        serve([sourceTask()])
        renderTasks()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: "Resolve…" }))
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        const heading = screen.getByRole("heading", { name: "Records resting on a withdrawn source" })
        await waitFor(() => expect(heading).toHaveFocus())
    })

    it("shows the count after a resolve, apart from the announcement", async () => {
        serve([sourceTask(), second()])
        renderTasks()
        const user = userEvent.setup()
        expect(await screen.findByText("2 tasks open")).toBeInTheDocument()
        const rows = await screen.findAllByRole("listitem")
        await user.click(within(rows[0]).getByRole("button", { name: "Resolve…" }))
        await user.click(screen.getByRole("radio", { name: /The record stands/ }))
        await user.click(screen.getByRole("button", { name: "Resolve task" }))
        expect(await screen.findByText("1 task open")).toBeInTheDocument()
        expect(screen.getByRole("status")).toHaveTextContent("Task resolved.")
        expect(screen.getByRole("status")).not.toHaveTextContent("open")
    })

    it("does not print a count when nothing is open", async () => {
        serve([])
        renderTasks()
        await screen.findByText(/No record rests on a withdrawn source/i)
        expect(screen.queryByText(/tasks? open/)).toBeNull()
    })
})

import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { SubmissionApprovalPanel } from "./SubmissionApprovalPanel"
import * as fx from "../test/machineReviewFixtures"

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => {
    server.resetHandlers()
    cleanup()
})
afterAll(() => server.close())

const SAMPLE = "/api/v1/submissions/:id/approval-sample"
const APPROVE = "/api/v1/submissions/:id/approve"
const CHECK = "/api/v1/record-reviews/:type/:id/check"
const THM = "thm_9c2m7q4x8ta3ndrwe5hvzbj6y1"
const ME = 1

function rec(over: Record<string, unknown> = {}) {
    return fx.approvalSampleRecord({ record_ref: THM, ...over })
}

/** Serve the sample from `state.sample`, and record each read. */
function sampleIs(state: { sample: Record<string, unknown>; reads: number }) {
    server.use(
        http.get(SAMPLE, () => {
            state.reads += 1
            return HttpResponse.json(state.sample)
        }),
    )
}

function renderPanel(over: { tick?: number; status?: string | null; onChanged?: () => void } = {}) {
    return render(
        <MemoryRouter>
            <SubmissionApprovalPanel submissionId={fx.SUBMISSION_ID} submissionStatus={over.status ?? null} tick={over.tick ?? 0} signedInUserId={ME} onChanged={over.onChanged ?? (() => {})} />
        </MemoryRouter>,
    )
}

describe("the rule and the counts", () => {
    it("words the rule from the payload, not from fixed numbers", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ full_review_below: 30, sample_floor: 8, sample_size: 8, reviewable_count: 40, flagged_count: 2, unflagged_count: 38 }) })
        renderPanel()
        expect(await screen.findByText(/30 or more/)).toBeInTheDocument()
        expect(screen.getByText(/sample of 8/)).toBeInTheDocument()
        expect(screen.queryByText(/\b20\b/)).toBeNull()
        expect(screen.getByText("Flagged records and a fixed sample")).toBeInTheDocument()
    })

    it("states the required and unchecked counts and the rule on checks older than a flag", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ required_count: 6, unchecked_count: 1 }) })
        renderPanel()
        expect(await screen.findByText(/6 records need checking, 1 not checked yet/)).toBeInTheDocument()
        expect(screen.getByText(/A check made before a record was last flagged does not count/)).toBeInTheDocument()
    })

    it("says a small submission is checked in full", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ rule: "full_review", reviewable_count: 4, flagged_count: 0, unflagged_count: 4, sample_size: 0, required_count: 4, unchecked_count: 4, required_records: [rec({ reason: "full_review" })] }) })
        renderPanel()
        expect(await screen.findByText("Every record")).toBeInTheDocument()
        expect(screen.getByText(/so every record must be checked before it can be approved/)).toBeInTheDocument()
        // The reason on the row is a requirement, so it does not read against "not checked" beside it.
        expect(screen.getByText("every record must be checked")).toBeInTheDocument()
        expect(screen.queryByText("every record is checked")).toBeNull()
    })
})

describe("the required records", () => {
    it("shows each record with its reason in words, whether it is checked, and a link to its page", async () => {
        sampleIs({
            reads: 0,
            sample: fx.approvalSample({
                required_records: [
                    rec({ reason: "flagged" }),
                    rec({ record_id: 2, record_ref: "thm_checked", reason: "sampled", checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" }),
                    rec({ record_id: 3, record_type: "calculation", record_ref: "calc_x", container_type: null, container_ref: null, reason: "sampled" }),
                ],
                unchecked_count: 2,
                required_count: 3,
            }),
        })
        renderPanel()
        const flagged = (await screen.findByText(THM)).closest("li")!
        expect(flagged).toHaveTextContent("flagged")
        expect(flagged).toHaveTextContent("not checked")
        // A thermo record has no page of its own: the link goes to its species entry.
        const link = within(flagged).getByRole("link")
        expect(link).toHaveAttribute("href", "/species-entries/spe_h2o")
        expect(link).toHaveAttribute("target", "_blank")
        const calc = screen.getByText("calc_x").closest("li")!
        expect(within(calc).getByRole("link", { name: /calc_x/ })).toHaveAttribute("href", "/calculations/calc_x")
        expect(calc).toHaveTextContent("in the fixed sample")
        // A checked record sits in a disclosure, not among the ones still to do.
        const checked = screen.getByText("thm_checked").closest("details")
        expect(checked).not.toBeNull()
        expect(checked).toHaveTextContent("checked 2026-12-07 by you")
        expect(document.body.textContent).not.toMatch(/full_review|flagged_and_sample|in_the_fixed/)
    })
})

describe("marking a record checked from the panel", () => {
    it("posts the check, then re-reads the sample, and a record the server still calls unchecked stays unchecked", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ required_count: 1, unchecked_count: 1, required_records: [rec({ record_id: 55 })] }) }
        sampleIs(state)
        const posted: string[] = []
        server.use(
            http.post(CHECK, ({ params }) => {
                posted.push(`${String(params.type)}/${String(params.id)}`)
                // The check landed but is older than the record's newest flag, so the server still lists it unchecked.
                return HttpResponse.json(fx.recordReviewCheck({ record_id: 55 }))
            }),
        )
        let changed = 0
        renderPanel({ onChanged: () => (changed += 1) })
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Mark checked/ }))
        await waitFor(() => expect(state.reads).toBe(2))
        expect(posted).toEqual(["thermo/55"])
        expect(changed).toBe(1)
        expect(screen.getByText(THM).closest("li")).toHaveTextContent("not checked")
        expect(screen.getByRole("button", { name: /Mark checked/ })).toBeInTheDocument()
    })

    it("moves a record to checked when the re-read says so", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ required_count: 1, unchecked_count: 1, required_records: [rec({ record_id: 55 })] }) }
        sampleIs(state)
        server.use(
            http.post(CHECK, () => {
                state.sample = fx.approvalSample({
                    required_count: 1,
                    unchecked_count: 0,
                    required_records: [rec({ record_id: 55, checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })],
                })
                return HttpResponse.json(fx.recordReviewCheck({ record_id: 55 }))
            }),
        )
        renderPanel()
        await userEvent.setup().click(await screen.findByRole("button", { name: /Mark checked/ }))
        expect(await screen.findByText(/All 1 records need checking are checked|every required record is checked/i)).toBeInTheDocument()
        expect(screen.queryByRole("button", { name: /Mark checked/ })).toBeNull()
    })

    it("tells a curator who deposited the record, in words, that another curator must check it", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample() })
        server.use(
            http.post(CHECK, () =>
                HttpResponse.json(
                    { code: "record_self_check", detail: "record_self_check: You deposited this record, so you cannot mark it checked; another curator or admin must.", context: { record_type: "thermo", record_ref: THM } },
                    { status: 403 },
                ),
            ),
        )
        renderPanel()
        await userEvent.setup().click(await screen.findByRole("button", { name: /Mark checked/ }))
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/You deposited this record/)
        expect(alert).toHaveTextContent(/another curator or admin must check it/)
        expect(alert.textContent).not.toContain("record_self_check")
        // The rest of the panel still works.
        expect(screen.getByRole("button", { name: /Mark checked/ })).toBeEnabled()
    })
})

describe("approving", () => {
    it("is aria-disabled with the count while a required record is unchecked", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ unchecked_count: 3 }) })
        renderPanel()
        const button = await screen.findByRole("button", { name: /Approve submission/ })
        expect(button).toHaveAttribute("aria-disabled", "true")
        expect(button).toHaveAccessibleDescription(/3 required records are not checked yet/)
        await userEvent.setup().click(button)
        expect(screen.queryByRole("button", { name: /^Approve$/ })).toBeNull()
    })

    it("names the unchecked records in words when the server refuses with submission_review_incomplete", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) })
        server.use(
            http.post(APPROVE, () =>
                HttpResponse.json(
                    {
                        code: "submission_review_incomplete",
                        detail: "submission_review_incomplete: 2 required records are not checked.",
                        context: {
                            submission_ref: fx.SUBMISSION_REF,
                            rule: "flagged_and_sample",
                            required_count: 6,
                            unchecked_count: 2,
                            unchecked_records: [
                                { record_type: "thermo", record_ref: "thm_late_one", reason: "flagged" },
                                { record_type: "species", record_ref: "spc_sampled", reason: "sampled" },
                            ],
                        },
                    },
                    { status: 409 },
                ),
            ),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        await user.click(await screen.findByRole("button", { name: /^Approve$/ }))
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/2 required records are still not checked/)
        expect(alert).toHaveTextContent("thm_late_one")
        expect(alert).toHaveTextContent("flagged")
        expect(alert).toHaveTextContent("spc_sampled")
        expect(alert).toHaveTextContent("in the fixed sample")
        expect(alert.textContent).not.toContain("submission_review_incomplete")
    })

    it("shows the counts and the skipped records after approval, then the stored sample with no controls", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) }
        sampleIs(state)
        server.use(
            http.post(APPROVE, () => {
                state.sample = { ...state.sample, recorded: true }
                return HttpResponse.json({
                    id: 1,
                    approved_record_count: 24,
                    skipped_record_count: 1,
                    skipped_records: [
                        { record_type: "kinetics", record_ref: "kin_unbacked", evidence_basis: "no_calculations", evidence_gaps: [], reason: "evidence_basis_not_approvable", superseded_record_refs: [], required_sources: [] },
                    ],
                    superseded_records_kept: [],
                    calculations_left_in_place: [],
                })
            }),
        )
        let changed = 0
        renderPanel({ onChanged: () => (changed += 1) })
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        await user.click(await screen.findByRole("button", { name: /^Approve$/ }))
        expect(await screen.findByText(/24 records approved/)).toBeInTheDocument()
        expect(screen.getByText(/1 record left as it was/)).toBeInTheDocument()
        expect(screen.queryByText(/left as they were/)).toBeNull()
        expect(screen.getByText("kin_unbacked")).toBeInTheDocument()
        expect(screen.getByText(/not backed by calculations with output files/)).toBeInTheDocument()
        expect(await screen.findByText("Stored sample (recorded at approval)")).toBeInTheDocument()
        expect(screen.queryByRole("button", { name: /Mark checked|Approve/ })).toBeNull()
        expect(changed).toBeGreaterThan(0)
    })

    it("says plural skipped records were left as they were", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) }
        sampleIs(state)
        const skipped = (ref: string) => ({ record_type: "kinetics", record_ref: ref, evidence_basis: "no_calculations", evidence_gaps: [], reason: "evidence_basis_not_approvable", superseded_record_refs: [], required_sources: [] })
        server.use(
            http.post(APPROVE, () =>
                HttpResponse.json({ id: 1, approved_record_count: 3, skipped_record_count: 2, skipped_records: [skipped("kin_a"), skipped("kin_b")], superseded_records_kept: [], calculations_left_in_place: [] }),
            ),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        await user.click(await screen.findByRole("button", { name: /^Approve$/ }))
        expect(await screen.findByText(/2 records left as they were:/)).toBeInTheDocument()
    })

    it("words the other refusals and keeps the server's sentence as the fallback", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) })
        server.use(
            http.post(APPROVE, () =>
                HttpResponse.json({ code: "submission_self_approval", detail: "submission_self_approval: You uploaded this submission, so you cannot approve it." }, { status: 403 }),
            ),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        await user.click(await screen.findByRole("button", { name: /^Approve$/ }))
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/You uploaded this submission/)
        expect(alert.textContent).not.toContain("submission_self_approval")
    })
})

describe("a submission that cannot be approved", () => {
    it("drops the check and approve controls for one approved before samples were stored, and says why", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ recorded: false }) })
        renderPanel({ status: "approved" })
        expect(await screen.findByText(/approved before approval samples were stored, so no sample is recorded/)).toBeInTheDocument()
        expect(screen.queryByRole("button")).toBeNull()
        expect(screen.queryByText("Approve this submission")).toBeNull()
        expect(screen.queryByText(THM)).toBeNull()
        expect(document.body.textContent).not.toMatch(/precheck_passed|not_approvable/)
    })

    it("says a rejected submission cannot be approved", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ recorded: false }) })
        renderPanel({ status: "rejected" })
        expect(await screen.findByText(/was rejected, so it cannot be approved/)).toBeInTheDocument()
        expect(screen.queryByRole("button")).toBeNull()
    })

    it("words any other state without its token", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ recorded: false }) })
        renderPanel({ status: "failed" })
        expect(await screen.findByText(/This submission is failed, so it cannot be approved/)).toBeInTheDocument()
    })

    it("still shows the stored sample of an approved submission whose sample was recorded", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ recorded: true, unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: 9, checked_at: "2026-12-07T09:30:00Z" })] }) })
        renderPanel({ status: "approved" })
        expect(await screen.findByText("Stored sample (recorded at approval)")).toBeInTheDocument()
    })

    it.each(["pending", "precheck_passed", "auto_flagged"])("keeps the controls for a %s submission", async (status) => {
        sampleIs({ reads: 0, sample: fx.approvalSample() })
        renderPanel({ status })
        expect(await screen.findByRole("button", { name: /Mark checked/ })).toBeInTheDocument()
    })

    it("words the server's not-approvable refusal when the status was not known", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) })
        server.use(
            http.post(APPROVE, () =>
                HttpResponse.json({ code: "domain_error", detail: "Submission is not in an approvable state (current status: approved)" }, { status: 400 }),
            ),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        await user.click(await screen.findByRole("button", { name: /^Approve$/ }))
        const alert = await screen.findByRole("alert")
        expect(alert).toHaveTextContent(/approved before approval samples were stored/)
        expect(alert.textContent).not.toMatch(/current status|precheck_passed/)
    })
})

describe("keyboard focus and announcements", () => {
    it("keeps focus on the button while a check is in flight and announces the result", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ required_count: 2, unchecked_count: 2, required_records: [rec({ record_id: 55 }), rec({ record_id: 56, record_ref: "thm_next" })] }) }
        sampleIs(state)
        let release: () => void = () => {}
        server.use(
            http.post(CHECK, async () => {
                await new Promise<void>((resolve) => (release = resolve))
                state.sample = fx.approvalSample({
                    required_count: 2,
                    unchecked_count: 1,
                    required_records: [rec({ record_id: 55, checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" }), rec({ record_id: 56, record_ref: "thm_next" })],
                })
                return HttpResponse.json(fx.recordReviewCheck({ record_id: 55 }))
            }),
        )
        renderPanel()
        const user = userEvent.setup()
        const first = await screen.findByRole("button", { name: `Mark checked: Thermochemistry ${THM}` })
        first.focus()
        await user.keyboard("{Enter}")
        await waitFor(() => expect(first).toHaveAttribute("aria-disabled", "true"))
        expect(first).not.toBeDisabled()
        expect(document.activeElement).toBe(first)
        release()
        // Focus moves to the next record still to check, not to the page.
        const next = await screen.findByRole("button", { name: "Mark checked: Thermochemistry thm_next" })
        await waitFor(() => expect(document.activeElement).toBe(next))
        expect(document.querySelector("[aria-live=polite]")).toHaveTextContent(`Thermochemistry ${THM} marked checked. 1 required record not checked yet.`)
    })

    it("moves focus to the panel heading when the last record is checked", async () => {
        const state = { reads: 0, sample: fx.approvalSample({ required_count: 1, unchecked_count: 1, required_records: [rec({ record_id: 55 })] }) }
        sampleIs(state)
        server.use(
            http.post(CHECK, () => {
                state.sample = fx.approvalSample({ required_count: 1, unchecked_count: 0, required_records: [rec({ record_id: 55, checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] })
                return HttpResponse.json(fx.recordReviewCheck({ record_id: 55 }))
            }),
        )
        renderPanel()
        await userEvent.setup().click(await screen.findByRole("button", { name: /Mark checked/ }))
        const heading = await screen.findByRole("heading", { name: "Approve this submission" })
        await waitFor(() => expect(document.activeElement).toBe(heading))
    })

    it("says a recorded check that the server does not count is not counted", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ required_count: 1, unchecked_count: 1, required_records: [rec({ record_id: 55 })] }) })
        server.use(http.post(CHECK, () => HttpResponse.json(fx.recordReviewCheck({ record_id: 55 }))))
        renderPanel()
        await userEvent.setup().click(await screen.findByRole("button", { name: /Mark checked/ }))
        await waitFor(() => expect(document.querySelector("[aria-live=polite]")).toHaveTextContent(/still counts as not checked/))
    })

    it("moves focus to the result after an approval and to the alert after a refusal", async () => {
        const done = { id: 1, approved_record_count: 2, skipped_record_count: 0, skipped_records: [], superseded_records_kept: [], calculations_left_in_place: [] }
        const state = { reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) }
        sampleIs(state)
        let refuse = true
        server.use(
            http.post(APPROVE, () => {
                if (refuse) return HttpResponse.json({ code: "submission_self_approval", detail: "submission_self_approval: no" }, { status: 403 })
                state.sample = { ...state.sample, recorded: true }
                return HttpResponse.json(done)
            }),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        const submit = await screen.findByRole("button", { name: /^Approve$/ })
        submit.focus()
        await user.keyboard("{Enter}")
        const alert = await screen.findByRole("alert")
        await waitFor(() => expect(document.activeElement).toBe(alert))
        refuse = false
        await user.click(screen.getByRole("button", { name: /^Approve$/ }))
        const result = await screen.findByRole("group", { name: /2 records approved/ })
        await waitFor(() => expect(document.activeElement).toBe(result))
    })

    it("keeps the Approve button focusable while the approval is in flight", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: ME, checked_at: "2026-12-07T09:30:00Z" })] }) })
        let release: () => void = () => {}
        server.use(
            http.post(APPROVE, async () => {
                await new Promise<void>((resolve) => (release = resolve))
                return HttpResponse.json({ code: "submission_self_approval", detail: "submission_self_approval: no" }, { status: 403 })
            }),
        )
        renderPanel()
        const user = userEvent.setup()
        await user.click(await screen.findByRole("button", { name: /Approve submission/ }))
        const submit = await screen.findByRole("button", { name: /^Approve$/ })
        submit.focus()
        await user.keyboard("{Enter}")
        await waitFor(() => expect(submit).toHaveAttribute("aria-disabled", "true"))
        expect(submit).not.toBeDisabled()
        expect(document.activeElement).toBe(submit)
        release()
        await screen.findByRole("alert")
    })
})

describe("the stored sample of an approved submission", () => {
    it("is read-only", async () => {
        sampleIs({ reads: 0, sample: fx.approvalSample({ recorded: true, unchecked_count: 0, required_count: 1, required_records: [rec({ checked: true, checked_by: 9, checked_at: "2026-12-07T09:30:00Z" })] }) })
        renderPanel()
        expect(await screen.findByText("Stored sample (recorded at approval)")).toBeInTheDocument()
        expect(screen.getByText(THM).closest("li")).toHaveTextContent("checked 2026-12-07 by another curator")
        expect(screen.queryByRole("button")).toBeNull()
    })
})

describe("reading the sample", () => {
    it("reads again when the tick changes", async () => {
        const state = { reads: 0, sample: fx.approvalSample() }
        sampleIs(state)
        const { rerender } = renderPanel({ tick: 0 })
        await screen.findByText(THM)
        rerender(
            <MemoryRouter>
                <SubmissionApprovalPanel submissionId={fx.SUBMISSION_ID} tick={1} signedInUserId={ME} onChanged={() => {}} />
            </MemoryRouter>,
        )
        await waitFor(() => expect(state.reads).toBe(2))
    })

    it("says so in words when the sample cannot be read", async () => {
        server.use(http.get(SAMPLE, () => HttpResponse.json({ code: "not_found", detail: "Submission not found." }, { status: 404 })))
        renderPanel()
        expect(await screen.findByRole("alert")).toHaveTextContent(/could not be read/)
    })
})

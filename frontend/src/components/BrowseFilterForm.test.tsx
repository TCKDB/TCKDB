import { useState } from "react"
import { http, HttpResponse } from "msw"
import { setupServer } from "msw/node"
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { BROWSE_KINDS, EMPTY_BROWSE_FILTERS } from "../api/browseApi"
import type { BrowseFilters, BrowseKind } from "../api/browseApi"
import { BrowseFilterForm } from "./BrowseFilterForm"

/**
 * `BrowseFilterForm`'s six vocabulary-backed PROVENANCE fields (Method,
 * Basis, Software, Software version, Workflow tool, Workflow tool version
 * -- `ProvenanceFields`, mounted for EVERY `kind`), the transition-state-
 * only `EvidenceFields` (Status + a collapsed "Show only entries with..."
 * checkbox row for the seven `has_*` flags), and the transition-state-only
 * `TransitionStateFindabilityFields` (SMILES + Family). Fixtures mirror the
 * archive's real vocabulary, not invented
 * values: Gaussian genuinely has two version strings that look like
 * duplicates and are not (`"16"` vs `"Gaussian 16, Revision C.02"`, a
 * parsed output banner deposited into the version column),
 * Arkane genuinely appears in both the software and workflow-tool lists,
 * and ORCA/Molpro/Arkane genuinely have zero recorded versions
 * (`software_release.version` is NULL for all three).
 */

const METHODS = [
    { value: "CCSD(T)-F12", count: 12 },
    { value: "MRCI+Davidson", count: 8 },
    { value: "b3lyp", count: 5 },
    { value: "wb97xd", count: 3 },
]
const BASIS_SETS = [
    { value: "def2tzvp", count: 9 },
    { value: "aug-cc-pV(T+d)Z", count: 4 },
    { value: "cc-pVTZ-F12", count: 2 },
]
const SOFTWARE = [
    { value: "Arkane", count: 1 },
    { value: "Gaussian", count: 1 },
    { value: "Molpro", count: 1 },
    { value: "ORCA", count: 1 },
]
const WORKFLOW_TOOLS = [
    { value: "ARC", count: 1 },
    { value: "Arkane", count: 1 },
]
const GAUSSIAN_VERSIONS = [
    { value: "09", count: 4 },
    { value: "16", count: 11 },
    { value: "Gaussian 16, Revision C.02", count: 2 },
]
// Mirrors the live archive's shape (measured): `/meta/reaction-families`
// lists the FULL seeded vocabulary, most of it unused (count: 0), each
// with a `display_name` distinct from a naive `token(value)` rendering
// (`"R_Addition_MultipleBond"` -> `"Radical Addition Multiple Bond"`, not
// `"R Addition MultipleBond"`).
const REACTION_FAMILIES = [
    { value: "R_Addition_MultipleBond", display_name: "Radical Addition Multiple Bond", count: 5 },
    { value: "H_Abstraction", display_name: "Hydrogen Abstraction", count: 3 },
    { value: "Never_Used_Family", display_name: "Never Used Family", count: 0 },
]

type MetaOptions = {
    methodsStatus?: number
    captureSoftwareVersionUrls?: URL[]
    captureWorkflowToolVersionUrls?: URL[]
    captureSoftwareUrls?: URL[]
    captureWorkflowToolUrls?: URL[]
    versionsByParent?: Record<string, { value: string; count: number }[]>
}

function metaHandlers(options: MetaOptions = {}) {
    const versionsByParent = options.versionsByParent ?? { Gaussian: GAUSSIAN_VERSIONS }
    return [
        http.get("/api/v1/scientific/meta/methods", () => {
            if (options.methodsStatus) return HttpResponse.json({ detail: "archive unavailable" }, { status: options.methodsStatus })
            return HttpResponse.json({ results: METHODS })
        }),
        http.get("/api/v1/scientific/meta/basis-sets", () => HttpResponse.json({ results: BASIS_SETS })),
        http.get("/api/v1/scientific/meta/software", ({ request }) => {
            options.captureSoftwareUrls?.push(new URL(request.url))
            return HttpResponse.json({ results: SOFTWARE })
        }),
        http.get("/api/v1/scientific/meta/workflow-tools", ({ request }) => {
            options.captureWorkflowToolUrls?.push(new URL(request.url))
            return HttpResponse.json({ results: WORKFLOW_TOOLS })
        }),
        http.get("/api/v1/scientific/meta/software-versions", ({ request }) => {
            const url = new URL(request.url)
            options.captureSoftwareVersionUrls?.push(url)
            const software = url.searchParams.get("software")
            if (!software) return HttpResponse.json({ code: "missing_version_parent", detail: "software is required" }, { status: 422 })
            return HttpResponse.json({ results: versionsByParent[software] ?? [] })
        }),
        http.get("/api/v1/scientific/meta/workflow-tool-versions", ({ request }) => {
            const url = new URL(request.url)
            options.captureWorkflowToolVersionUrls?.push(url)
            const workflowTool = url.searchParams.get("workflow_tool")
            if (!workflowTool) return HttpResponse.json({ code: "missing_version_parent", detail: "workflow_tool is required" }, { status: 422 })
            return HttpResponse.json({ results: versionsByParent[workflowTool] ?? [] })
        }),
        // `TransitionStateFindabilityFields`' Family select fetches this on
        // every mount for kind="transition_state" -- present in every
        // `metaHandlers()` call (not just TS-specific tests) so a species/
        // vdw-kind test that happens to switch kinds mid-test never hits
        // `onUnhandledRequest: "error"`.
        http.get("/api/v1/scientific/meta/reaction-families", () => HttpResponse.json({ results: REACTION_FAMILIES })),
    ]
}

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: "error" }))
afterEach(() => { server.resetHandlers(); cleanup() })
afterAll(() => server.close())

/**
 * A controlled wrapper -- `BrowseFilterForm` is a pure controlled
 * component, so a real state owner is needed for a selection to actually
 * stick and for a version field to actually clear. Also surfaces the raw
 * `softwareVersion`/`workflowToolVersion` STATE via a `data-testid`
 * readout: a native `<select>` silently falls back to displaying no
 * selection when its `value` prop no longer matches any of its current
 * `<option>`s, which would make a DOM-only assertion on the select's
 * value pass even if the underlying filter value was never actually
 * cleared -- exactly the bug this form must not have (a stale
 * `software_version` surviving a `software` change and reaching the
 * outgoing browse query). Reading
 * the state directly, not just what the browser happens to render,
 * is what makes that mutation actually fail a test.
 *
 * `kind` defaults to "transition_state" to keep every EXISTING test in
 * this file (written against the six provenance fields plus the
 * transition-state-only Status/`has_*` fields) unchanged; tests that care
 * about a different kind pass it explicitly.
 */
function Wrapper({ kind = "transition_state" }: { kind?: BrowseKind }) {
    const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
    return <>
        <BrowseFilterForm filters={filters} kind={kind} onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
        <output data-software-version={filters.softwareVersion} data-testid="debug-filters" data-workflow-tool-version={filters.workflowToolVersion} />
    </>
}

function renderForm(kind?: BrowseKind) {
    render(<Wrapper kind={kind} />)
}

describe("no vocabulary option renders a count", () => {
    // The endpoints DO return a `count`, and it means different things per
    // endpoint -- structurally always 1 for software/workflow-tool (both
    // carry `UniqueConstraint("name")`), a real tally for methods/basis.
    // A number beside an option reads as a record count either way, so a
    // figure whose meaning changes between two adjacent dropdowns is worse
    // than no figure. This asserts across EVERY vocabulary select, not one:
    // a per-field flag is exactly how the inconsistency arose.
    it("renders bare values in every select, never a trailing (n)", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        for (const label of ["Method", "Basis", "Software", "Workflow tool"]) {
            // Each vocabulary arrives in its own response.
            await waitFor(() => expect(screen.getByLabelText(label).querySelectorAll("option").length).toBeGreaterThan(1))
            const texts = [...screen.getByLabelText(label).querySelectorAll("option")].map((o) => o.textContent ?? "")
            for (const text of texts) expect(text).not.toMatch(/\s\(\d+\)$/)
        }
    })
})

describe("each vocabulary select is populated from ITS OWN endpoint", () => {
    it("Method reads /meta/methods, not any other endpoint's values", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        const options = [...screen.getByLabelText("Method").querySelectorAll("option")].map((o) => o.textContent)
        expect(options).toEqual(["Any", "CCSD(T)-F12", "MRCI+Davidson", "b3lyp", "wb97xd"])
    })

    it("Basis reads /meta/basis-sets, not Method's values", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Basis").querySelectorAll("option")).toHaveLength(BASIS_SETS.length + 1))
        const options = [...screen.getByLabelText("Basis").querySelectorAll("option")].map((o) => o.textContent)
        expect(options).toEqual(["Any", "def2tzvp", "aug-cc-pV(T+d)Z", "cc-pVTZ-F12"])
    })

    it("Software reads /meta/software, not /meta/workflow-tools -- a select showing the right SHAPE of label while reading the wrong vocabulary is the exact failure this guards against", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        const options = [...screen.getByLabelText("Software").querySelectorAll("option")].map((o) => o.textContent)
        expect(options).toEqual(["Any", "Arkane", "Gaussian", "Molpro", "ORCA"])
    })

    it("Workflow tool reads /meta/workflow-tools, not /meta/software", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Workflow tool").querySelectorAll("option")).toHaveLength(WORKFLOW_TOOLS.length + 1))
        const options = [...screen.getByLabelText("Workflow tool").querySelectorAll("option")].map((o) => o.textContent)
        expect(options).toEqual(["Any", "ARC", "Arkane"])
    })

    it("MUTATION CHECK: 'Arkane' appears in BOTH the Software and Workflow tool selects -- the archive genuinely lists it in both", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        await waitFor(() => expect(screen.getByLabelText("Workflow tool").querySelectorAll("option")).toHaveLength(WORKFLOW_TOOLS.length + 1))
        const softwareValues = [...screen.getByLabelText("Software").querySelectorAll("option")].map((o) => (o as HTMLOptionElement).value)
        const workflowValues = [...screen.getByLabelText("Workflow tool").querySelectorAll("option")].map((o) => (o as HTMLOptionElement).value)
        expect(softwareValues).toContain("Arkane")
        expect(workflowValues).toContain("Arkane")
    })
})

describe("count is never rendered for Software or Workflow tool (structurally always 1 -- UniqueConstraint(name))", () => {
    it("Software options carry no '(1)' suffix", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        for (const option of screen.getByLabelText("Software").querySelectorAll("option")) expect(option.textContent).not.toMatch(/\(\d+\)/)
    })

    it("Workflow tool options carry no '(1)' suffix", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Workflow tool").querySelectorAll("option")).toHaveLength(WORKFLOW_TOOLS.length + 1))
        for (const option of screen.getByLabelText("Workflow tool").querySelectorAll("option")) expect(option.textContent).not.toMatch(/\(\d+\)/)
    })
})

describe("Gaussian's two version strings are DISTINCT options, never collapsed", () => {
    it("'16' and 'Gaussian 16, Revision C.02' both render as separate, unmodified options", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        await user.selectOptions(screen.getByLabelText("Software"), "Gaussian")
        await waitFor(() => expect(screen.getByLabelText("Software version").querySelectorAll("option")).toHaveLength(GAUSSIAN_VERSIONS.length + 1))
        const options = [...screen.getByLabelText("Software version").querySelectorAll("option")].map((o) => (o as HTMLOptionElement).value)
        expect(options).toContain("16")
        expect(options).toContain("Gaussian 16, Revision C.02")
        expect(new Set(options).size).toBe(options.length) // no accidental dedupe collision
    })
})

describe("changing the parent select refetches the version vocabulary AND clears the stale value", () => {
    it("Gaussian -> pick '16' -> switch to ORCA: version select clears, and the refetch carries software=ORCA", async () => {
        const user = userEvent.setup()
        const softwareVersionUrls: URL[] = []
        // ORCA ALSO happens to list a "16" version here -- deliberately, so
        // that once ORCA's own vocabulary finishes loading, "16" is once
        // again a valid <option>. If the stale value were never actually
        // cleared from state (only hidden while the select was briefly
        // disabled during the refetch), it would silently reappear here as
        // ORCA's own selection the moment loading finishes -- a DOM check
        // taken only immediately after the switch would miss that, because
        // the select shows no options at all while `loading` regardless of
        // whether the underlying value was cleared.
        server.use(...metaHandlers({ captureSoftwareVersionUrls: softwareVersionUrls, versionsByParent: { Gaussian: GAUSSIAN_VERSIONS, ORCA: [{ value: "16", count: 7 }] } }))
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))

        await user.selectOptions(screen.getByLabelText("Software"), "Gaussian")
        await waitFor(() => expect(screen.getByLabelText("Software version")).toBeEnabled())
        await user.selectOptions(screen.getByLabelText("Software version"), "16")
        expect(screen.getByLabelText("Software version")).toHaveValue("16")
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-software-version", "16")

        await user.selectOptions(screen.getByLabelText("Software"), "ORCA")

        // Cleared immediately in STATE (not just visually hidden by the
        // select being disabled while loading).
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-software-version", "")
        await waitFor(() => expect(softwareVersionUrls.at(-1)?.searchParams.get("software")).toBe("ORCA"))
        expect(softwareVersionUrls.some((url) => url.searchParams.get("software") === "Gaussian")).toBe(true)

        // ORCA's OWN vocabulary finishes loading (it also has a "16") --
        // the field must stay on "Any", not silently resurrect the stale
        // Gaussian selection just because the string happens to match.
        await waitFor(() => expect(screen.getByLabelText("Software version")).toBeEnabled())
        expect(screen.getByLabelText("Software version")).toHaveValue("")
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-software-version", "")
    })

    it("mirrors for Workflow tool / Workflow tool version", async () => {
        const user = userEvent.setup()
        const workflowToolVersionUrls: URL[] = []
        // Arkane ALSO lists "1.2.0" -- same reasoning as the Software case above.
        server.use(...metaHandlers({ captureWorkflowToolVersionUrls: workflowToolVersionUrls, versionsByParent: { ARC: [{ value: "1.2.0", count: 3 }], Arkane: [{ value: "1.2.0", count: 1 }] } }))
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Workflow tool").querySelectorAll("option")).toHaveLength(WORKFLOW_TOOLS.length + 1))

        await user.selectOptions(screen.getByLabelText("Workflow tool"), "ARC")
        await waitFor(() => expect(screen.getByLabelText("Workflow tool version")).toBeEnabled())
        await user.selectOptions(screen.getByLabelText("Workflow tool version"), "1.2.0")
        expect(screen.getByLabelText("Workflow tool version")).toHaveValue("1.2.0")
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-workflow-tool-version", "1.2.0")

        await user.selectOptions(screen.getByLabelText("Workflow tool"), "Arkane")
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-workflow-tool-version", "")
        await waitFor(() => expect(workflowToolVersionUrls.at(-1)?.searchParams.get("workflow_tool")).toBe("Arkane"))

        await waitFor(() => expect(screen.getByLabelText("Workflow tool version")).toBeEnabled())
        expect(screen.getByLabelText("Workflow tool version")).toHaveValue("")
        expect(screen.getByTestId("debug-filters")).toHaveAttribute("data-workflow-tool-version", "")
    })
})

describe("the version select's three states render DISTINCT copy", () => {
    it("no parent chosen: disabled, with 'choose a parent first' copy -- not the loading or empty-versions copy", async () => {
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        expect(screen.getByLabelText("Software version")).toBeDisabled()
        expect(screen.getByText("Choose a software first.")).toBeVisible()
        expect(screen.queryByText("Loading versions…")).not.toBeInTheDocument()
        expect(screen.queryByText(/No versions recorded/)).not.toBeInTheDocument()
    })

    it("loading: disabled, with 'Loading versions…' copy, distinct from the no-parent and empty-versions copy", async () => {
        const user = userEvent.setup()
        let resolveVersions: ((response: Response) => void) | undefined
        server.use(
            // Registered FIRST so it wins over `metaHandlers()`'s own
            // software-versions handler below -- msw matches in
            // registration order, and the base handler would otherwise
            // resolve immediately and skip straight past "loading".
            http.get("/api/v1/scientific/meta/software-versions", () => new Promise((resolve) => {
                resolveVersions = resolve
            })),
            ...metaHandlers(),
        )
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        await user.selectOptions(screen.getByLabelText("Software"), "Gaussian")

        await waitFor(() => expect(screen.getByText("Loading versions…")).toBeVisible())
        expect(screen.getByLabelText("Software version")).toBeDisabled()
        expect(screen.queryByText("Choose a software first.")).not.toBeInTheDocument()
        expect(screen.queryByText(/No versions recorded/)).not.toBeInTheDocument()

        await waitFor(() => expect(resolveVersions).toBeDefined())
        resolveVersions?.(HttpResponse.json({ results: GAUSSIAN_VERSIONS }))
        await waitFor(() => expect(screen.getByLabelText("Software version")).toBeEnabled())
    })

    it("parent chosen but no versions recorded (ORCA): distinct 'no versions recorded for ORCA' copy, select enabled with only 'Any'", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers({ versionsByParent: { ORCA: [] } }))
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        await user.selectOptions(screen.getByLabelText("Software"), "ORCA")
        expect(await screen.findByText("No versions recorded for ORCA.")).toBeVisible()
        expect(screen.getByLabelText("Software version")).toBeEnabled()
        expect(screen.getByLabelText("Software version").querySelectorAll("option")).toHaveLength(1) // "Any" only
        expect(screen.queryByText("Choose a software first.")).not.toBeInTheDocument()
        expect(screen.queryByText("Loading versions…")).not.toBeInTheDocument()
    })
})

describe("'Any' clears a filter value with no lingering selection", () => {
    it("Method: pick b3lyp, then Any -- the field value goes back to empty", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        await user.selectOptions(screen.getByLabelText("Method"), "b3lyp")
        expect(screen.getByLabelText("Method")).toHaveValue("b3lyp")
        await user.selectOptions(screen.getByLabelText("Method"), "")
        expect(screen.getByLabelText("Method")).toHaveValue("")
    })

    it("Software version: pick '16', then Any -- clears without needing a parent change", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        renderForm()
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
        await user.selectOptions(screen.getByLabelText("Software"), "Gaussian")
        await waitFor(() => expect(screen.getByLabelText("Software version")).toBeEnabled())
        await user.selectOptions(screen.getByLabelText("Software version"), "16")
        expect(screen.getByLabelText("Software version")).toHaveValue("16")
        await user.selectOptions(screen.getByLabelText("Software version"), "")
        expect(screen.getByLabelText("Software version")).toHaveValue("")
    })
})

describe("a failed vocabulary fetch degrades ONE select without breaking the others", () => {
    it("Method fetch fails (500): Method shows 'could not load' copy and stays unselectable-but-present, while Basis/Software still populate normally", async () => {
        server.use(...metaHandlers({ methodsStatus: 500 }))
        renderForm()
        await waitFor(() => expect(screen.getByText("Could not load method list.")).toBeVisible())
        expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(1) // "Any" only, never crashes into zero options
        await waitFor(() => expect(screen.getByLabelText("Basis").querySelectorAll("option")).toHaveLength(BASIS_SETS.length + 1))
        await waitFor(() => expect(screen.getByLabelText("Software").querySelectorAll("option")).toHaveLength(SOFTWARE.length + 1))
    })
})

const PROVENANCE_LABELS = ["Method", "Basis", "Software", "Software version", "Workflow tool", "Workflow tool version"]
// The seven `has_*` selects collapsed into one checkbox row: each checkbox's own accessible name is now just the
// evidence kind ("optimization", not "Has optimization") -- the "Show only
// entries with..." legend supplies the "Has"/"show only" framing instead
// of repeating it seven times. `Status` is unaffected (still its own
// select).
const EVIDENCE_ONLY_LABELS = [
    "Status", "optimization", "frequency", "single point", "IRC",
    "path search", "geometry validation", "SCF stability",
]
// The TS-only findability fields added alongside the evidence checkboxes:
// `/transition-states/browse` now narrows by the reaction's
// participant structure and its family, even though a transition state
// still has no formula/elements axis of its own.
const FINDABILITY_ONLY_LABELS = ["SMILES", "Family"]

// The six provenance selects render for EVERY browse kind:
// `/species/browse` accepts all six, so hiding them on
// "species"/"vdw" hid a real capability. This asserts PER KIND, not once,
// because a bug here is exactly the kind that a single-kind assertion
// (as `describe`s above all render with kind="transition_state") cannot
// see: rendering correctly for TS while staying broken for the other two
// would pass a suite that only ever mounts with TS.
//
// "reaction" is EXCLUDED from this loop, not silently swept in by
// iterating `BROWSE_KINDS` -- `/reactions/browse` accepts none of charge,
// multiplicity, or the six provenance params (see
// `buildReactionBrowseQuery`'s own comment), so showing these selects for
// that kind would be the exact "looks active while doing nothing" failure
// this whole describe block exists to rule OUT for the other three kinds.
// See the "reaction" describe block below for that kind's own inverse
// assertion.
describe("the six provenance selects render on EVERY browse kind that accepts them (species/vdw/transition_state)", () => {
    for (const kind of BROWSE_KINDS.filter((value) => value !== "reaction")) {
        it(`kind="${kind}": all six provenance selects are present`, async () => {
            server.use(...metaHandlers())
            renderForm(kind)
            await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
            for (const label of PROVENANCE_LABELS) expect(screen.getByLabelText(label)).toBeInTheDocument()
        })
    }
})

// The inverse claim: Status and the seven `has_*` evidence flags are
// TRANSITION-STATE ONLY -- `/species/browse` accepts none of them, so if
// they rendered for "species"/"vdw" a filled-in value would be silently
// dropped on the way to the request rather than doing anything. Asserted
// as an ABSENCE on the two kinds that must not have them, not just a
// presence check on transition_state: a component
// that renders both sections unconditionally would still pass any test
// that only checks transition_state.
describe("Status and the has_* evidence fields render ONLY on transition state", () => {
    it('kind="species": none of the evidence-only or findability-only fields are present', async () => {
        server.use(...metaHandlers())
        renderForm("species")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        for (const label of EVIDENCE_ONLY_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
        for (const label of FINDABILITY_ONLY_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
    })

    it('kind="vdw": none of the evidence-only or findability-only fields are present', async () => {
        server.use(...metaHandlers())
        renderForm("vdw")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        for (const label of EVIDENCE_ONLY_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
        for (const label of FINDABILITY_ONLY_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
    })

    it('kind="transition_state": every evidence-only AND findability-only field IS present', async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        for (const label of EVIDENCE_ONLY_LABELS) expect(screen.getByLabelText(label)).toBeInTheDocument()
        for (const label of FINDABILITY_ONLY_LABELS) expect(screen.getByLabelText(label)).toBeInTheDocument()
    })
})

// Item 4: the seven `has_*` selects (19 controls total on the old row)
// collapsed into one "Show only entries with..." checkbox group. Checked
// as behavior, not just presence -- ticking a box must reach `onChange`
// with the SAME `has_*` field the old select used, valued "true" (never
// "false": the collapsed control only offers the positive half of the
// old tri-state).
describe("the evidence checkboxes collapse the seven has_* selects into one row", () => {
    it("ticking 'optimization' patches hasOpt to \"true\"; unticking patches it back to \"\"", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="transition_state" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-has-opt={filters.hasOpt} data-testid="debug-has-opt" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))

        const checkbox = screen.getByLabelText("optimization")
        expect(checkbox).not.toBeChecked()
        expect(screen.getByTestId("debug-has-opt")).toHaveAttribute("data-has-opt", "")

        await user.click(checkbox)
        expect(checkbox).toBeChecked()
        expect(screen.getByTestId("debug-has-opt")).toHaveAttribute("data-has-opt", "true")

        await user.click(checkbox)
        expect(checkbox).not.toBeChecked()
        expect(screen.getByTestId("debug-has-opt")).toHaveAttribute("data-has-opt", "")
    })

    it("the seven checkboxes sit under one 'Show only entries with…' group, not seven separate selects", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        expect(screen.getByText("Show only entries with…")).toBeInTheDocument()
        // Every "has_*" flag is a checkbox now, not a <select> offering Yes/No/Any.
        for (const label of ["optimization", "frequency", "single point", "IRC", "path search", "geometry validation", "SCF stability"]) {
            expect(screen.getByLabelText(label).tagName).toBe("INPUT")
            expect(screen.getByLabelText(label)).toHaveAttribute("type", "checkbox")
        }
    })
})

// `record_kind` scoping: Software and
// Workflow tool narrow their /meta/* fetch to the calculation-owner scope
// that matches the browse `kind` -- "species" for BOTH "species" and
// "vdw" (a van der Waals complex is a species_entry row, so it has no
// separate CalculationRecordKind value), "transition_state" for
// "transition_state". Method and Basis carry NO such parameter, since
// `/meta/methods`/`/meta/basis-sets` do not accept one.
describe("Software/Workflow tool scope their vocabulary fetch by record_kind; Method/Basis do not", () => {
    it('kind="species" sends record_kind=species on /meta/software and /meta/workflow-tools', async () => {
        const softwareUrls: URL[] = []
        const workflowToolUrls: URL[] = []
        server.use(...metaHandlers({ captureSoftwareUrls: softwareUrls, captureWorkflowToolUrls: workflowToolUrls }))
        renderForm("species")
        await waitFor(() => expect(softwareUrls).toHaveLength(1))
        await waitFor(() => expect(workflowToolUrls).toHaveLength(1))
        expect(softwareUrls[0]?.searchParams.get("record_kind")).toBe("species")
        expect(workflowToolUrls[0]?.searchParams.get("record_kind")).toBe("species")
    })

    it('kind="vdw" ALSO sends record_kind=species -- a vdW complex has no CalculationRecordKind of its own', async () => {
        const softwareUrls: URL[] = []
        server.use(...metaHandlers({ captureSoftwareUrls: softwareUrls }))
        renderForm("vdw")
        await waitFor(() => expect(softwareUrls).toHaveLength(1))
        expect(softwareUrls[0]?.searchParams.get("record_kind")).toBe("species")
    })

    it('kind="transition_state" sends record_kind=transition_state', async () => {
        const softwareUrls: URL[] = []
        const workflowToolUrls: URL[] = []
        server.use(...metaHandlers({ captureSoftwareUrls: softwareUrls, captureWorkflowToolUrls: workflowToolUrls }))
        renderForm("transition_state")
        await waitFor(() => expect(softwareUrls).toHaveLength(1))
        await waitFor(() => expect(workflowToolUrls).toHaveLength(1))
        expect(softwareUrls[0]?.searchParams.get("record_kind")).toBe("transition_state")
        expect(workflowToolUrls[0]?.searchParams.get("record_kind")).toBe("transition_state")
    })

    it("Method and Basis carry no record_kind param on any kind -- /meta/methods and /meta/basis-sets accept none", async () => {
        let methodsUrl: URL | undefined
        let basisUrl: URL | undefined
        server.use(
            http.get("/api/v1/scientific/meta/methods", ({ request }) => {
                methodsUrl = new URL(request.url)
                return HttpResponse.json({ results: METHODS })
            }),
            http.get("/api/v1/scientific/meta/basis-sets", ({ request }) => {
                basisUrl = new URL(request.url)
                return HttpResponse.json({ results: BASIS_SETS })
            }),
            ...metaHandlers(),
        )
        renderForm("species")
        await waitFor(() => expect(methodsUrl).toBeDefined())
        await waitFor(() => expect(basisUrl).toBeDefined())
        expect(methodsUrl?.searchParams.has("record_kind")).toBe(false)
        expect(basisUrl?.searchParams.has("record_kind")).toBe(false)
    })

    it("switching from species to transition_state refetches Software with the new record_kind", async () => {
        const user = userEvent.setup()
        const softwareUrls: URL[] = []
        server.use(...metaHandlers({ captureSoftwareUrls: softwareUrls }))
        function SwitchableWrapper() {
            const [kind, setKind] = useState<BrowseKind>("species")
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <button onClick={() => setKind("transition_state")} type="button">go TS</button>
                <BrowseFilterForm filters={filters} kind={kind} onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
            </>
        }
        render(<SwitchableWrapper />)
        await waitFor(() => expect(softwareUrls).toHaveLength(1))
        expect(softwareUrls[0]?.searchParams.get("record_kind")).toBe("species")

        await user.click(screen.getByRole("button", { name: "go TS" }))
        await waitFor(() => expect(softwareUrls).toHaveLength(2))
        expect(softwareUrls[1]?.searchParams.get("record_kind")).toBe("transition_state")
    })
})

// ---------------------------------------------------------------------------
// Structure filter fields (query_smiles / query_smarts / mode /
// similarity_threshold), folded into the composition section. Species/vdW only, mirroring the rest of
// CompositionFields.
// ---------------------------------------------------------------------------

describe("structure search fields render on species/vdw, not on transition_state", () => {
    it('kind="species": Structure field, mode select and SMARTS checkbox are present', async () => {
        server.use(...metaHandlers())
        renderForm("species")
        expect(await screen.findByLabelText("Structure (SMILES)")).toBeInTheDocument()
        expect(screen.getByLabelText("Structure search mode")).toBeInTheDocument()
        expect(screen.getByLabelText("Treat structure as SMARTS")).toBeInTheDocument()
    })

    it('kind="vdw": also present -- the same composition section as species', async () => {
        server.use(...metaHandlers())
        renderForm("vdw")
        expect(await screen.findByLabelText("Structure (SMILES)")).toBeInTheDocument()
    })

    it('kind="transition_state": the SPECIES structure engine (mode/SMARTS/similarity) is absent, but a TS-specific SMILES + Family pair now renders instead', async () => {
        // `/transition-states/browse` accepts `participant_smiles`/`family`, but the
        // species/vdW structure-SEARCH ENGINE (substructure/similarity/
        // exact mode, SMARTS) does not apply to a transition state, which
        // has no molecular graph of its own -- only the exact-match
        // participant filter does, through the reaction it connects.
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        expect(screen.queryByLabelText("Structure (SMILES)")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Structure search mode")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Treat structure as SMARTS")).not.toBeInTheDocument()
        // The rest of CompositionFields (Formula, Elements, ...) is gated on
        // the SAME `kind !== "transition_state"` conditional as the
        // structure controls -- a transition state has no stored species
        // formula to match against, so neither section should render.
        expect(screen.queryByLabelText("Formula")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Elements")).not.toBeInTheDocument()
        // The TS-specific replacement IS present.
        expect(screen.getByLabelText("SMILES")).toBeInTheDocument()
        expect(screen.getByLabelText("Family")).toBeInTheDocument()
    })
})

describe("Family select: only used families, readable labels", () => {
    it.each(["transition_state", "reaction"] as const)("marks a family TCKDB defines in the %s options and leaves RMG's as they are", async (kind) => {
        server.use(...metaHandlers())
        server.use(http.get("/api/v1/scientific/meta/reaction-families", () => HttpResponse.json({ results: [
            { value: "H_Abstraction", display_name: "Hydrogen Abstraction", origin: "rmg", count: 3 },
            { value: "TCKDB_1,2_H2_elimination", display_name: "1,2-Elimination of H2", origin: "tckdb", count: 0, derived_count: 1 },
        ] })))
        renderForm(kind)
        const family = await screen.findByLabelText("Family") as HTMLSelectElement
        await waitFor(() => expect([...family.querySelectorAll("option")].map((o) => o.textContent))
            .toEqual(["Any", "Hydrogen Abstraction", "1,2-Elimination of H2 (TCKDB)"]))
    })

    it("lists only families with count > 0, using display_name rather than a naive underscore-to-space rendering", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))

        const family = screen.getByLabelText("Family") as HTMLSelectElement
        await waitFor(() => expect(family.querySelectorAll("option")).toHaveLength(3)) // Any + 2 used families

        const optionTexts = [...family.querySelectorAll("option")].map((o) => o.textContent)
        expect(optionTexts).toEqual(["Any", "Radical Addition Multiple Bond", "Hydrogen Abstraction"])
        // The zero-count family never appears, and the mangled
        // underscore-substitution rendering ("R Addition MultipleBond")
        // is gone.
        expect(screen.queryByText("Never Used Family")).not.toBeInTheDocument()
        expect(screen.queryByText("R Addition MultipleBond")).not.toBeInTheDocument()
    })

    it("lists a family no entry states but TCKDB derived for some entry, and still hides one with neither", async () => {
        server.use(http.get("/api/v1/scientific/meta/reaction-families", () => HttpResponse.json({ results: [
            { value: "R_Addition_MultipleBond", display_name: "Radical Addition Multiple Bond", count: 0, declared_count: 0, derived_count: 2 },
            { value: "H_Abstraction", display_name: "Hydrogen Abstraction", count: 3, declared_count: 3, derived_count: 0 },
            { value: "Never_Used_Family", display_name: "Never Used Family", count: 0, declared_count: 0, derived_count: 0 },
        ] })), ...metaHandlers())
        renderForm("reaction")
        const family = screen.getByLabelText("Family") as HTMLSelectElement
        await waitFor(() => expect(family.querySelectorAll("option")).toHaveLength(3))
        expect([...family.querySelectorAll("option")].map((o) => o.textContent)).toEqual(["Any", "Radical Addition Multiple Bond", "Hydrogen Abstraction"])
    })

    it("selecting a family by its display_name sends the underlying value on the wire", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="transition_state" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-family={filters.family} data-testid="debug-family" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))

        await user.selectOptions(screen.getByLabelText("Family"), "Radical Addition Multiple Bond")
        expect(screen.getByTestId("debug-family")).toHaveAttribute("data-family", "R_Addition_MultipleBond")
    })
})

describe("SMILES field: a short label with its scope explained on demand", () => {
    const SCOPE = "Matches either the reactant or the product side of the reaction."

    it("is labelled SMILES, with the scope in a note that stays closed until asked for", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        expect(screen.getByLabelText("SMILES")).toBeInTheDocument()
        const note = screen.getByText(SCOPE)
        expect(note).toHaveAttribute("data-open", "false")
        expect(screen.getByRole("button", { name: "About SMILES" })).toHaveAttribute("aria-describedby", note.id)
        expect(screen.getByLabelText("SMILES")).toHaveAttribute("aria-describedby", note.id)
    })

    it("hovering the mark opens the note", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        const mark = screen.getByRole("button", { name: "About SMILES" })
        const note = screen.getByText(SCOPE)
        fireEvent.mouseEnter(mark)
        expect(note).toHaveAttribute("data-open", "true")
    })

    it("moving off the mark closes the note again", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        const mark = screen.getByRole("button", { name: "About SMILES" })
        const note = screen.getByText(SCOPE)
        fireEvent.mouseEnter(mark)
        fireEvent.mouseLeave(mark)
        await waitFor(() => expect(note).toHaveAttribute("data-open", "false"))
    })

    it("a tap on the mark opens the note, with no hover first", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        const note = screen.getByText(SCOPE)
        await user.click(screen.getByRole("button", { name: "About SMILES" }))
        expect(note).toHaveAttribute("data-open", "true")
    })

    it("keyboard focus on the mark opens the note", async () => {
        server.use(...metaHandlers())
        renderForm("transition_state")
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
        const note = screen.getByText(SCOPE)
        fireEvent.focus(screen.getByRole("button", { name: "About SMILES" }))
        expect(note).toHaveAttribute("data-open", "true")
    })
})

// ---------------------------------------------------------------------------
// Field order: structure and formula lead the grid.
// CompositionFields (Formula, Structure, Elements, Element match, Min/Max
// heavy atoms, Electronic state) now renders FIRST, ahead of Charge,
// Multiplicity, review status, and the two include-* checkboxes, which in
// turn precede the six provenance selects. A membership check (every field
// is present) cannot catch a reordering -- only asserting the actual
// sequence can.
// ---------------------------------------------------------------------------

describe("structure and formula controls lead the filter grid", () => {
    it('kind="species": the structure controls lead, then Formula, then Charge, review status and the provenance selects', async () => {
        server.use(...metaHandlers())
        const { container } = render(<Wrapper kind="species" />)
        await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))

        const labels = [...container.querySelectorAll("label")].map((el) => el.textContent)
        expect(labels).toEqual([
            "Structure (SMILES)",
            "Treat structure as SMARTS",
            "Structure search mode",
            "Formula",
            "Elements",
            "Element match",
            "Min heavy atoms",
            "Max heavy atoms",
            "Electronic state",
            "Charge",
            "Multiplicity",
            "Minimum review status",
            "Include rejected",
            "Include deprecated",
            "Method",
            "Basis",
            "Software",
            "Software version",
            "Workflow tool",
            "Workflow tool version",
        ])
    })
})

describe("structure search mode gates its dependent controls", () => {
    it("the SMARTS checkbox is present only under mode=substructure; similarity threshold only under mode=similarity", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        renderForm("species")
        await screen.findByLabelText("Structure (SMILES)")

        // Default mode is substructure: SMARTS toggle present, threshold absent.
        expect(screen.getByLabelText("Treat structure as SMARTS")).toBeInTheDocument()
        expect(screen.queryByLabelText("Similarity threshold")).not.toBeInTheDocument()

        await user.selectOptions(screen.getByLabelText("Structure search mode"), "similarity")
        expect(screen.queryByLabelText("Treat structure as SMARTS")).not.toBeInTheDocument()
        expect(screen.getByLabelText("Similarity threshold")).toBeInTheDocument()

        await user.selectOptions(screen.getByLabelText("Structure search mode"), "exact")
        expect(screen.queryByLabelText("Treat structure as SMARTS")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Similarity threshold")).not.toBeInTheDocument()
    })

    it("checking SMARTS then switching away from substructure clears the toggle -- never carries a SMARTS query into a mode that rejects it", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="species" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-query-is-smarts={String(filters.queryIsSmarts)} data-testid="debug-structure" />
            </>
        }
        render(<Wrapper />)
        await screen.findByLabelText("Structure (SMILES)")

        await user.click(screen.getByLabelText("Treat structure as SMARTS"))
        expect(screen.getByTestId("debug-structure")).toHaveAttribute("data-query-is-smarts", "true")

        await user.selectOptions(screen.getByLabelText("Structure search mode"), "similarity")
        expect(screen.getByTestId("debug-structure")).toHaveAttribute("data-query-is-smarts", "false")

        // Switching back to substructure shows an UNCHECKED toggle -- the
        // clear was real state, not just a hidden control remembering a
        // stale checked value.
        await user.selectOptions(screen.getByLabelText("Structure search mode"), "substructure")
        expect(screen.getByLabelText("Treat structure as SMARTS")).not.toBeChecked()
    })
})

// ---------------------------------------------------------------------------
// The "reaction" browse kind's own findability/evidence fields.
// `/reactions/browse` has NO charge/multiplicity/
// composition/provenance axis, so this kind's field set looks nothing like
// the other three -- Reactant structures, Product structures, Family
// (shared vocabulary with the TS kind), and a two-flag "Show only entries
// with..." row (kinetics / a transition state).
// ---------------------------------------------------------------------------

const REACTION_ONLY_LABELS = ["Reactant structures", "Product structures"]
const REACTION_EVIDENCE_LABELS = ["kinetics", "a transition state"]

describe("reaction kind: its own findability and evidence fields render, the other kinds' do not", () => {
    it('kind="reaction": Reactant structures, Product structures, Family, and the two evidence checkboxes are present', async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        for (const label of REACTION_ONLY_LABELS) expect(screen.getByLabelText(label)).toBeInTheDocument()
        expect(screen.getByLabelText("Family")).toBeInTheDocument()
        for (const label of REACTION_EVIDENCE_LABELS) expect(screen.getByLabelText(label)).toBeInTheDocument()
    })

    it('kind="reaction": Charge, Multiplicity, and all six provenance selects are ABSENT -- the endpoint accepts none of them', async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        expect(screen.queryByLabelText("Charge")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Multiplicity")).not.toBeInTheDocument()
        for (const label of PROVENANCE_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
    })

    it('kind="reaction": the species composition fields and the TS-only SMILES/evidence fields are ABSENT', async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        expect(screen.queryByLabelText("Formula")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Elements")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("Structure (SMILES)")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("SMILES")).not.toBeInTheDocument() // TS's merged participant-SMILES field, distinct label from the reaction kind's two structure fields
        expect(screen.queryByLabelText("Status")).not.toBeInTheDocument()
        expect(screen.queryByLabelText("optimization")).not.toBeInTheDocument() // TS's seven has_* checks
    })

    it('kind="reaction": Minimum review status, Include rejected, Include deprecated -- the three SHARED fields it does accept -- are present', async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        expect(screen.getByLabelText("Minimum review status")).toBeInTheDocument()
        expect(screen.getByLabelText("Include rejected")).toBeInTheDocument()
        expect(screen.getByLabelText("Include deprecated")).toBeInTheDocument()
    })

    it('kind="species"/"vdw"/"transition_state": none of the reaction kind\'s two structure fields, or the reaction evidence checks render', async () => {
        for (const kind of ["species", "vdw", "transition_state"] as const) {
            server.use(...metaHandlers())
            renderForm(kind)
            await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
            for (const label of REACTION_ONLY_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
            for (const label of REACTION_EVIDENCE_LABELS) expect(screen.queryByLabelText(label)).not.toBeInTheDocument()
            cleanup()
        }
    })
})

describe("reaction kind: the Family select reuses the SAME vocabulary as the transition-state kind", () => {
    it("lists only used families with readable display_name labels, exactly like the TS kind's own Family select", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        const family = await screen.findByLabelText("Family") as HTMLSelectElement
        await waitFor(() => expect(family.querySelectorAll("option")).toHaveLength(3))
        const optionTexts = [...family.querySelectorAll("option")].map((o) => o.textContent)
        expect(optionTexts).toEqual(["Any", "Radical Addition Multiple Bond", "Hydrogen Abstraction"])
        expect(screen.queryByText("Never Used Family")).not.toBeInTheDocument()
    })

    it("selecting a family by its display_name patches the underlying value", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="reaction" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-family={filters.family} data-testid="debug-family" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        await user.selectOptions(screen.getByLabelText("Family"), "Hydrogen Abstraction")
        expect(screen.getByTestId("debug-family")).toHaveAttribute("data-family", "H_Abstraction")
    })
})

describe("reaction kind: the two structure fields are independent, and the evidence checks patch their own field", () => {
    it("typing into the first structure field does not touch the second, and vice versa", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="reaction" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-product={filters.productSmiles} data-reactant={filters.reactantSmiles} data-testid="debug-smiles" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        await user.type(screen.getByLabelText("Reactant structures"), "CCO")
        expect(screen.getByTestId("debug-smiles")).toHaveAttribute("data-reactant", "CCO")
        expect(screen.getByTestId("debug-smiles")).toHaveAttribute("data-product", "")
        await user.type(screen.getByLabelText("Product structures"), "CC=O")
        expect(screen.getByTestId("debug-smiles")).toHaveAttribute("data-product", "CC=O")
        expect(screen.getByTestId("debug-smiles")).toHaveAttribute("data-reactant", "CCO") // unchanged by the product field
    })

    it("ticking 'kinetics' patches hasKinetics to \"true\" without touching hasTransitionState; unticking clears it back to \"\"", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="reaction" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-has-kinetics={filters.hasKinetics} data-has-ts={filters.hasTransitionState} data-testid="debug-evidence" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))

        const checkbox = screen.getByLabelText("kinetics")
        await user.click(checkbox)
        expect(screen.getByTestId("debug-evidence")).toHaveAttribute("data-has-kinetics", "true")
        expect(screen.getByTestId("debug-evidence")).toHaveAttribute("data-has-ts", "")

        await user.click(checkbox)
        expect(screen.getByTestId("debug-evidence")).toHaveAttribute("data-has-kinetics", "")
    })
})

// ---------------------------------------------------------------------------
// The reaction browse endpoint's `orientation`
// param defaults to `as_queried` server-side. This form must offer the
// honest choice (match the named sides, or match either orientation) and
// its own untouched default must agree with a bare API call -- i.e. it
// must NOT send `orientation` at all until the reader opts in.
// ---------------------------------------------------------------------------

describe("reaction kind: the orientation control defaults to the backend's own default and opts into either-orientation matching explicitly", () => {
    it('renders "Also match entries written the other way round", unchecked by default', async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        expect(screen.getByLabelText("Also match entries written the other way round")).not.toBeChecked()
    })

    it('an untouched form patches nothing -- EMPTY_BROWSE_FILTERS.orientation is "", the same "let the backend default" value the checkbox reads as unchecked', () => {
        expect(EMPTY_BROWSE_FILTERS.orientation).toBe("")
    })

    it("checking the control patches orientation to \"any\"; unchecking it patches orientation back to \"\"", async () => {
        const user = userEvent.setup()
        server.use(...metaHandlers())
        function Wrapper() {
            const [filters, setFilters] = useState<BrowseFilters>(EMPTY_BROWSE_FILTERS)
            return <>
                <BrowseFilterForm filters={filters} kind="reaction" onChange={(patch) => setFilters((current) => ({ ...current, ...patch }))} />
                <output data-direction={filters.orientation} data-testid="debug-direction" />
            </>
        }
        render(<Wrapper />)
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))

        const checkbox = screen.getByLabelText("Also match entries written the other way round")
        await user.click(checkbox)
        expect(screen.getByTestId("debug-direction")).toHaveAttribute("data-direction", "any")
        expect(checkbox).toBeChecked()

        await user.click(checkbox)
        expect(screen.getByTestId("debug-direction")).toHaveAttribute("data-direction", "")
        expect(checkbox).not.toBeChecked()
    })

    it('kind="species"/"vdw"/"transition_state": the orientation control does not render -- /species/browse and /transition-states/browse have no such param', async () => {
        for (const kind of ["species", "vdw", "transition_state"] as const) {
            server.use(...metaHandlers())
            renderForm(kind)
            await waitFor(() => expect(screen.getByLabelText("Method").querySelectorAll("option")).toHaveLength(METHODS.length + 1))
            expect(screen.queryByLabelText("Also match entries written the other way round")).not.toBeInTheDocument()
            cleanup()
        }
    })
})

describe("Reactant and product structures: the matching rules sit in notes opened on demand", () => {
    it("both notes are present but closed until asked for", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))

        const reactantNote = screen.getByText(/every one of them must sit together on the SAME side/)
        const productNote = screen.getByText(/every one of them must sit together on the side OPPOSITE/)
        expect(reactantNote).toHaveAttribute("data-open", "false")
        expect(productNote).toHaveAttribute("data-open", "false")

        expect(document.querySelectorAll(".browse-filter-hint")).toHaveLength(0)
    })

    it("the Reactant structures hint states comma separation, same-side grouping, the as-written default, the other-way-round control, and that an unheld SMILES empties the result", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        const note = screen.getByText(/every one of them must sit together on the SAME side/)
        expect(note.textContent).toMatch(/Comma-separated/)
        expect(note.textContent).toMatch(/SAME side/)
        expect(note.textContent).toMatch(/left side of an entry as it is written by default/)
        expect(note.textContent).toMatch(/Also match entries written the other way round/)
        expect(note.textContent).toMatch(/on the right side too/)
        expect(note.textContent).not.toMatch(/reverse direction/)
        expect(note.textContent).toMatch(/does not hold empties the result/)
        expect(note.textContent).not.toContain("--")
    })

    it("the Product structures hint states comma separation, opposite-side grouping, and the as-written default", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        const note = screen.getByText(/every one of them must sit together on the side OPPOSITE/)
        expect(note.textContent).toMatch(/Comma-separated/)
        expect(note.textContent).toMatch(/OPPOSITE/)
        expect(note.textContent).toMatch(/right side of an entry as it is written by default/)
        expect(note.textContent).toMatch(/Also match entries written the other way round/)
        expect(note.textContent).not.toContain("--")
    })

    it("focusing the Reactant structures mark opens its note and not the product one", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        const reactantNote = screen.getByText(/every one of them must sit together on the SAME side/)
        const productNote = screen.getByText(/every one of them must sit together on the side OPPOSITE/)

        fireEvent.focus(screen.getByRole("button", { name: "About Reactant structures" }))
        expect(reactantNote).toHaveAttribute("data-open", "true")
        expect(productNote).toHaveAttribute("data-open", "false")
        fireEvent.blur(screen.getByRole("button", { name: "About Reactant structures" }))
        fireEvent.focus(screen.getByRole("button", { name: "About Product structures" }))
        expect(productNote).toHaveAttribute("data-open", "true")
        await waitFor(() => expect(reactantNote).toHaveAttribute("data-open", "false"))
    })

    it("each mark points at its own note", async () => {
        server.use(...metaHandlers())
        renderForm("reaction")
        await waitFor(() => expect(screen.getByLabelText("Family").querySelectorAll("option")).toHaveLength(3))
        const reactantNote = screen.getByText(/every one of them must sit together on the SAME side/)
        const productNote = screen.getByText(/every one of them must sit together on the side OPPOSITE/)
        expect(screen.getByRole("button", { name: "About Reactant structures" })).toHaveAttribute("aria-describedby", reactantNote.id)
        expect(screen.getByRole("button", { name: "About Product structures" })).toHaveAttribute("aria-describedby", productNote.id)
        expect(reactantNote.id).not.toBe(productNote.id)
    })
})

describe("the Formula field's note and error", () => {
    function renderFormula(props: { formulaNote?: string | null; formulaError?: string | null }) {
        server.use(...metaHandlers())
        render(<BrowseFilterForm filters={EMPTY_BROWSE_FILTERS} formulaError={props.formulaError} formulaNote={props.formulaNote} kind="species" onChange={() => {}} />)
        return screen.getByLabelText("Formula")
    }

    it("states the formula searched for, and describes the input with it", () => {
        const input = renderFormula({ formulaNote: "CH4O" })
        const note = screen.getByText(/Searched for/)
        expect(note).toHaveTextContent("Searched for CH4O")
        expect(input.getAttribute("aria-describedby")).toContain(note.id)
        expect(input).not.toHaveAttribute("aria-invalid")
    })

    it("shows the refusal as an alert under the input and marks the input invalid", () => {
        const input = renderFormula({ formulaError: "Not a molecular formula." })
        const error = screen.getByRole("alert")
        expect(error).toHaveTextContent("Not a molecular formula.")
        expect(input).toHaveAttribute("aria-invalid", "true")
        expect(input.getAttribute("aria-describedby")).toContain(error.id)
    })

    it("shows neither without a note or an error", () => {
        const input = renderFormula({})
        expect(screen.queryByText(/Searched for/)).not.toBeInTheDocument()
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
        expect(input).not.toHaveAttribute("aria-invalid")
    })
})

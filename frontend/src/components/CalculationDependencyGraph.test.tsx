import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { cleanup, render, screen, waitFor, within } from "@testing-library/react"
import axe from "axe-core"
import { MemoryRouter } from "react-router-dom"
import type { CalculationDependency } from "../api/calculationApi"
import { buildDependencyGraphModel, CENTRE_H, CENTRE_PAD_TOP, centreContentHeight, computeNarrowLayout, computeWideLayout } from "../domain/dependencyGraphLayout"
import { DEPENDENCY_ROLE_WORDING, dependencyEdgeLabel } from "../domain/dependencyWording"
import { installAxeCanvasStub, labelContentMismatches } from "../test/axeCanvas"
import { CalculationDependencyGraph, type CentreSubject } from "./CalculationDependencyGraph"

afterEach(cleanup)

/**
 * The graph form of the Related-calculations section
 * -- see `CalculationDependencyGraph.tsx`'s own
 * docstring for the layout/accessibility design this exercises.
 *
 * `window.matchMedia` is not implemented by jsdom (confirmed against this
 * app's existing convention, `GeometryViewer.test.tsx`'s
 * `installFakeMatchMedia` helper, needed for the SAME reason) -- every
 * test here therefore renders the WIDE layout, the component's documented
 * fallback. The narrow (<=680px) layout is verified visually, with a real
 * browser, in the PR's own screenshots.
 */
function renderGraph(
    dependencies: CalculationDependency[],
    ownRef = "calc_own_ref",
    ownType = "opt",
    centreLinked?: boolean,
    centreSubject?: CentreSubject | null,
) {
    return render(
        <MemoryRouter>
            <CalculationDependencyGraph
                dependencies={dependencies}
                ownRef={ownRef}
                ownType={ownType}
                centreLinked={centreLinked}
                centreSubject={centreSubject}
            />
        </MemoryRouter>,
    )
}

/** Case, punctuation and spacing do not count when a name is compared with the text it labels (the same reduction axe makes). */
function normalised(text: string): string {
    return text.toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, "").replace(/\s+/g, " ").trim()
}

/** The graph's SVG: a named group, since it holds links of its own. */
function graphSvg(): HTMLElement {
    return screen.getByRole("group", { name: /Dependency graph for this calculation/ })
}

describe("CalculationDependencyGraph — zero dependencies", () => {
    it("renders no SVG (and nothing else) when given an empty dependencies array", () => {
        const { container } = renderGraph([])
        expect(container.querySelector("svg")).toBeNull()
        expect(container.firstChild).toBeNull()
    })
})

describe("CalculationDependencyGraph — nodes", () => {
    it("renders one node per distinct ref, plus the centre node, never duplicating a ref seen twice", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
            // A second edge to the SAME parent, under a different role --
            // must still be exactly one node for calc_opt_parent.
            { role: "arkane_source", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_child_one" },
            { role: "single_point_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_child_two" },
        ])

        // Centre + 1 distinct parent + 2 distinct children = 4 nodes.
        expect(screen.getByTestId("dep-node-centre-calc_own_ref")).toBeInTheDocument()
        expect(screen.getByTestId("dep-node-parent-calc_opt_parent")).toBeInTheDocument()
        expect(screen.getByTestId("dep-node-child-calc_child_one")).toBeInTheDocument()
        expect(screen.getByTestId("dep-node-child-calc_child_two")).toBeInTheDocument()
        expect(document.querySelectorAll("[data-testid^='dep-node-']")).toHaveLength(4)
    })

    it("shows words alone (no type pill, no ref) on a parent/child node -- the payload never carries the other calculation's type", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ])
        const parentNode = screen.getByTestId("dep-node-parent-calc_opt_parent")
        expect(within(parentNode).getByText("Parent calculation")).toBeInTheDocument()
        expect(within(parentNode).queryByText("calc_opt_parent")).toBeNull()
        // No pill-styled text node on a satellite -- only the centre node
        // gets `.dep-graph-node-pill-text`.
        expect(parentNode.querySelector(".dep-graph-node-pill-text")).toBeNull()
    })

    it("shows a type pill and 'This calculation' on the centre node -- the one node whose type IS known", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "freq")
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).getByText("Frequency")).toBeInTheDocument()
        expect(within(centreNode).getByText("This calculation")).toBeInTheDocument()
        expect(within(centreNode).queryByText("calc_own_ref")).toBeNull()
    })

    it("hides the centre node's text from assistive tech when the centre is not a link", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "freq", false)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).getByText("This calculation").closest("[aria-hidden='true']")).not.toBeNull()
    })

    it("links every parent/child node to /calculations/<ref>", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_child_one" },
        ])
        const parentLink = within(screen.getByTestId("dep-node-parent-calc_opt_parent")).getByRole("link")
        expect(parentLink).toHaveAttribute("href", "/calculations/calc_opt_parent")
        const childLink = within(screen.getByTestId("dep-node-child-calc_child_one")).getByRole("link")
        expect(childLink).toHaveAttribute("href", "/calculations/calc_child_one")
    })

    it("does not render the centre node as a link -- it is the page already being viewed", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ])
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).queryByRole("link")).toBeNull()
    })
})

// `centreLinked` -- the opt-in `ReactionTransitionStatesSection.tsx` uses,
// since ITS centre node (the TS's own `ts_opt`) is NOT the page the reader
// is on, unlike `CalculationDetailPage.tsx`. The default-false case is
// already covered by the "does not render the centre node as a link" test
// above: flip the default to `true` and that
// exact test goes red, catching a regression on `CalculationDetailPage`'s
// own call site, which never passes this prop at all).
describe("CalculationDependencyGraph — centreLinked opt-in", () => {
    it("links the centre node to /calculations/<ref> when centreLinked is true", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", true)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const link = within(centreNode).getByRole("link")
        expect(link).toHaveAttribute("href", "/calculations/calc_own_ref")
    })

    it("names the linked centre node from its visible text, pill first and the words under it after, without the ref", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", true)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const link = within(centreNode).getByRole("link")
        expect(link).toHaveAccessibleName("Optimisation, this calculation")
        expect(link.getAttribute("aria-label")).not.toContain("calc_own_ref")
    })

    it("starts every link's accessible name with the text it shows", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_freq_child" },
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_freq_child_2" },
        ], "calc_own_ref", "opt", true, SUBJECT)
        const links = within(graphSvg()).getAllByRole("link")
        expect(links.length).toBeGreaterThanOrEqual(5)
        for (const link of links) {
            const shown = normalised([...link.querySelectorAll("text")].map((node) => node.textContent ?? "").join(" "))
            expect(shown).not.toBe("")
            expect(normalised(link.getAttribute("aria-label") ?? "").startsWith(shown), `${shown} / ${link.getAttribute("aria-label")}`).toBe(true)
        }
    })

    it("has no label-content-name-mismatch finding, with or without the subject row", async () => {
        const restore = installAxeCanvasStub()
        try {
            for (const subject of [null, SUBJECT]) {
                const { container, unmount } = renderGraph([
                    { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
                    { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_freq_child" },
                ], "calc_own_ref", "opt", true, subject)
                expect(await labelContentMismatches(container)).toEqual([])
                unmount()
            }
        } finally {
            restore()
        }
    })

    it("still shows no link when centreLinked is explicitly false", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", false)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).queryByRole("link")).toBeNull()
    })
})

// The reaction-entry page's graph: `centreSubject` puts the answer to "what is this
// calculation of?" ON the node itself.
const SUBJECT: CentreSubject = { label: "Transition state", ref: "tse_own1", href: "/transition-state-entries/tse_own1" }

describe("CalculationDependencyGraph — centreSubject opt-in", () => {
    it("renders no subject row at all by default -- CalculationDetailPage's own graph must never show one", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ])
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).queryByTestId("dep-node-subject-calc_own_ref")).toBeNull()
    })

    it("renders the subject's visible label and links it to its own href, separately from the calc link", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", true, SUBJECT)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const subjectLink = within(centreNode).getByTestId("dep-node-subject-calc_own_ref")
        expect(subjectLink).toHaveTextContent("Transition state")
        expect(subjectLink).toHaveAttribute("href", "/transition-state-entries/tse_own1")
        // The accessible name is the words alone; the ref is not folded in.
        expect(subjectLink).toHaveAccessibleName("Transition state")
        // A SEPARATE link from the calc link -- an SVG <a> cannot nest
        // inside another, and clicking each must go to a different place.
        const calcLink = within(centreNode).getByRole("link", { name: "Optimisation, this calculation" })
        expect(calcLink).not.toBe(subjectLink)
        expect(calcLink).toHaveAttribute("href", "/calculations/calc_own_ref")
        expect(within(centreNode).getAllByRole("link")).toHaveLength(2)
    })

    it("still renders the subject row even when centreLinked is false -- the two props are independent", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", false, SUBJECT)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        expect(within(centreNode).getByTestId("dep-node-subject-calc_own_ref")).toBeInTheDocument()
        // No calc link this time -- only the subject's own.
        expect(within(centreNode).getAllByRole("link")).toHaveLength(1)
    })

    it("grows the centre node's own content-block height to fit the subject row", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt", true, SUBJECT)
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const nodeRect = centreNode.querySelector(".dep-graph-node-rect")!
        expect(Number(nodeRect.getAttribute("height"))).toBe(centreContentHeight(true))
        expect(centreContentHeight(true)).toBeGreaterThan(CENTRE_H)
    })

    it("keeps the pill and ref rows at their pre-subject-row geometry when there IS no subject (no regression on CalculationDetailPage's own graph)", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "opt")
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const nodeRect = centreNode.querySelector(".dep-graph-node-rect")!
        expect(Number(nodeRect.getAttribute("height"))).toBe(centreContentHeight(false))
        expect(centreContentHeight(false)).toBe(CENTRE_H)
    })

    // No text overflow / no collision with an edge label at a narrow
    // layout width -- a real subject ("Transition state") plus a
    // realistic ~29-char calc ref, forced narrow so the subject row's own
    // width contribution is exercised too.
    it("does not push the narrow layout's node rect width narrower than the subject text needs", () => {
        const model = buildDependencyGraphModel("calc_own_ref_abcdefghijklmnopqrstuv", "opt", [
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref_abcdefghijklmnopqrstuv", child_calculation_ref: "calc_child0abcdefghijklmnopqrstuvwx" },
        ], "Transition state")
        const narrow = computeNarrowLayout(model)
        const centre = narrow.nodes.find((n) => n.tier === "centre")!
        // The subject label at this graph's own small-text estimate must
        // fit inside the node's own width with room to spare (the
        // dominant width driver here is the long calc ref, not the short
        // subject label, but this guards the estimate never regresses to
        // ignoring the subject entirely).
        expect(centre.width).toBeGreaterThanOrEqual("Transition state".length * 7.6 + 12)
    })
})

describe("CalculationDependencyGraph — edges point parent -> child", () => {
    it("a parent-tier edge (the other calc IS the parent) runs from the other calc's ref to ownRef", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ])
        const path = screen.getByTestId("dep-edge-path-calc_opt_parent-calc_own_ref-optimized_from")
        expect(path).toHaveAttribute("data-from", "calc_opt_parent")
        expect(path).toHaveAttribute("data-to", "calc_own_ref")
        // The arrowhead sits at the path's destination end (marker-end),
        // never marker-start -- so it always points toward the child.
        expect(path).toHaveAttribute("marker-end")
        expect(path).not.toHaveAttribute("marker-start")
    })

    it("a child-tier edge (the other calc IS the child) runs from ownRef to the other calc's ref", () => {
        renderGraph([
            { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_child_one" },
        ])
        const path = screen.getByTestId("dep-edge-path-calc_own_ref-calc_child_one-freq_on")
        expect(path).toHaveAttribute("data-from", "calc_own_ref")
        expect(path).toHaveAttribute("data-to", "calc_child_one")
    })
})

describe("CalculationDependencyGraph — paint order (every path before every label)", () => {
    it("renders every <path> before any edge-label <g>, so a later edge's line can never paint over an earlier edge's label", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_p1", child_calculation_ref: "calc_own_ref" },
            { role: "freq_on", direction: "child", parent_calculation_ref: "calc_p2", child_calculation_ref: "calc_own_ref" },
            { role: "single_point_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_c1" },
        ])
        const svg = graphSvg()
        const children = Array.from(svg.children)
        const lastPathIndex = children.map((el) => el.tagName.toLowerCase()).lastIndexOf("path")
        const firstLabelIndex = children.findIndex((el) => el.getAttribute("data-testid")?.startsWith("dep-edge-label-"))
        expect(lastPathIndex).toBeGreaterThan(-1)
        expect(firstLabelIndex).toBeGreaterThan(-1)
        expect(lastPathIndex).toBeLessThan(firstLabelIndex)
    })
})

// These assert against `dependencyEdgeLabel`/`DEPENDENCY_ROLE_WORDING`
// themselves (structural: the rendered label IS whatever the table says) --
// the LITERAL words are pinned separately, in `domain/dependencyWording
// .test.ts`, so a wording change shows up there as a real diff instead of
// silently staying green here.
describe("CalculationDependencyGraph — edge labels reuse the sentence-list wording", () => {
    it.each(Object.keys(DEPENDENCY_ROLE_WORDING))("labels a %s edge with dependencyEdgeLabel's own word, not a re-derived one", (role) => {
        renderGraph([
            { role, direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_child_one" },
        ])
        const label = screen.getByTestId(`dep-edge-label-calc_own_ref-calc_child_one-${role}`)
        expect(within(label).getByText(dependencyEdgeLabel(role))).toBeInTheDocument()
    })

    it("falls back to the raw (spaced) role token for a role with no bespoke wording, same as the sentence list", () => {
        // All seven CalculationDependencyRole values are bespoke in the
        // `dependencyWording.ts` -- only a role
        // this backend enum has not shipped yet exercises the fallback.
        renderGraph([
            { role: "some_future_role", direction: "child", parent_calculation_ref: "calc_scan_owner", child_calculation_ref: "calc_own_ref" },
        ])
        const label = screen.getByTestId("dep-edge-label-calc_scan_owner-calc_own_ref-some_future_role")
        expect(within(label).getByText("some future role")).toBeInTheDocument()
    })
})

describe("CalculationDependencyGraph — centre node type pill", () => {
    it("draws a real pill (a background rect) behind the centre node's type text, not bare text", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_opt_parent", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref", "freq")
        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref")
        const pillBg = centreNode.querySelector(".dep-graph-node-pill-bg")
        expect(pillBg).not.toBeNull()
        expect(pillBg?.tagName.toLowerCase()).toBe("rect")
    })
})

describe("CalculationDependencyGraph — accessibility", () => {
    const ONE_PARENT_ONE_CHILD: CalculationDependency[] = [
        { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_p1", child_calculation_ref: "calc_own_ref" },
        { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_c1" },
    ]

    it("holds links without being an img, so axe finds no nested interactive content", async () => {
        const { container } = renderGraph(ONE_PARENT_ONE_CHILD, "calc_own_ref", "opt", true)
        expect(container.querySelectorAll("svg a").length).toBeGreaterThan(0)
        const result = await axe.run(container, { runOnly: ["nested-interactive"] })
        expect(result.violations.map((v) => v.id)).toEqual([])
    })

    it("hides the edge labels from assistive tech, since the sentence list says the same", () => {
        renderGraph(ONE_PARENT_ONE_CHILD)
        for (const label of screen.getAllByTestId(/^dep-edge-label-/)) expect(label).toHaveAttribute("aria-hidden", "true")
    })

    it("keeps the node links named and focusable", () => {
        renderGraph(ONE_PARENT_ONE_CHILD)
        const links = within(graphSvg()).getAllByRole("link")
        expect(links.length).toBeGreaterThanOrEqual(2)
        for (const link of links) expect(link).toHaveAccessibleName()
    })

    it("gives the SVG role=group and an aria-label counting parents and children", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_p1", child_calculation_ref: "calc_own_ref" },
            { role: "freq_on", direction: "child", parent_calculation_ref: "calc_p2", child_calculation_ref: "calc_own_ref" },
            { role: "single_point_on", direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: "calc_c1" },
        ])
        const svg = graphSvg()
        expect(svg.tagName.toLowerCase()).toBe("svg")
        expect(svg).toHaveAttribute("aria-label", expect.stringContaining("2 parents, 1 child"))
    })

    it("counts a single parent/child in the singular", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_p1", child_calculation_ref: "calc_own_ref" },
        ])
        expect(graphSvg()).toHaveAttribute("aria-label", expect.stringContaining("1 parent"))
        expect(graphSvg().getAttribute("aria-label")).not.toMatch(/child/)
    })

    it("keeps the sentence list in the DOM as the SVG's text equivalent, with dependencyWording.ts's exact wording", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_htgb7s5nakuw52eqhcxpvilpoq", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref")
        const list = screen.getByRole("list", { name: "Dependency edges, as text" })
        const item = within(list).getByRole("listitem")
        expect(item.textContent).toBe(
            "This is the fine optimisation; its starting geometry came from Parent calculation",
        )
        expect(item.textContent).not.toContain("calc_htgb7s5nakuw52eqhcxpvilpoq")
        expect(within(list).getByRole("link", { name: "Calculation: Parent calculation" })).toHaveAttribute(
            "href", "/calculations/calc_htgb7s5nakuw52eqhcxpvilpoq",
        )
    })

    it("gives a graph node a DIFFERENT accessible name than the sentence-list link for the same ref, so page-wide role queries never collide", () => {
        renderGraph([
            { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_htgb7s5nakuw52eqhcxpvilpoq", child_calculation_ref: "calc_own_ref" },
        ], "calc_own_ref")
        // Exactly one link named by the record link's noun and words (the sentence list).
        expect(screen.getAllByRole("link", { name: "Calculation: Parent calculation" })).toHaveLength(1)
        // The graph node's own link carries a DIFFERENT accessible name.
        const nodeLink = within(screen.getByTestId("dep-node-parent-calc_htgb7s5nakuw52eqhcxpvilpoq")).getByRole("link")
        expect(nodeLink).toHaveAccessibleName("Parent calculation")
        expect(nodeLink).not.toHaveAccessibleName("Calculation: Parent calculation")
    })
})

/**
 * jsdom has no `ResizeObserver` at all, so proving the responsive switch
 * itself works -- not just that the component degrades honestly without
 * one -- needs a fake one installed for just this block, mirroring
 * `GeometryViewer.test.tsx`'s own `installFakeMatchMedia`/
 * `FakeResizeObserver` convention (see that file's "zero-size container"
 * describe block). Nothing else in this file exercises this branch: a
 * stubbed always-wide default (no `ResizeObserver`, matching every other
 * test above) and a `computeNarrowLayout` that silently returned the wide
 * layout would BOTH stay green against every other test in this file --
 * this block is what actually exercises the ResizeObserver/measured-
 * width branch `CalculationDependencyGraph.tsx` itself gates on.
 */
describe("CalculationDependencyGraph — responsive layout via ResizeObserver", () => {
    class FakeResizeObserver {
        static instances: FakeResizeObserver[] = []
        callback: ResizeObserverCallback
        constructor(callback: ResizeObserverCallback) {
            this.callback = callback
            FakeResizeObserver.instances.push(this)
        }
        observe() { /* no-op: the test triggers resizes manually */ }
        unobserve() { /* no-op */ }
        disconnect() { /* no-op */ }
        trigger(width: number) {
            this.callback([{ contentRect: { width } } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver)
        }
    }

    let originalResizeObserver: typeof ResizeObserver | undefined

    beforeEach(() => {
        FakeResizeObserver.instances = []
        originalResizeObserver = (globalThis as { ResizeObserver?: typeof ResizeObserver }).ResizeObserver
        ;(globalThis as { ResizeObserver?: unknown }).ResizeObserver = FakeResizeObserver
    })

    afterEach(() => {
        (globalThis as { ResizeObserver?: unknown }).ResizeObserver = originalResizeObserver
    })

    const DEPENDENCIES: CalculationDependency[] = [
        { role: "optimized_from", direction: "child", parent_calculation_ref: "calc_parent0abcdefghijklmnopqrstuvwx", child_calculation_ref: "calc_own_ref_abcdefghijklmnopqrstuv" },
        { role: "freq_on", direction: "parent", parent_calculation_ref: "calc_own_ref_abcdefghijklmnopqrstuv", child_calculation_ref: "calc_child0abcdefghijklmnopqrstuvwx" },
        { role: "single_point_on", direction: "parent", parent_calculation_ref: "calc_own_ref_abcdefghijklmnopqrstuv", child_calculation_ref: "calc_child1abcdefghijklmnopqrstuvwx" },
    ]

    function expectedLayouts() {
        const model = buildDependencyGraphModel("calc_own_ref_abcdefghijklmnopqrstuv", "opt", DEPENDENCIES)
        return { wide: computeWideLayout(model), narrow: computeNarrowLayout(model) }
    }

    it("renders the wide layout before any measurement arrives (the documented fallback)", () => {
        renderGraph(DEPENDENCIES, "calc_own_ref_abcdefghijklmnopqrstuv")
        const { wide } = expectedLayouts()
        expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${wide.width} ${wide.height}`)
    })

    it("switches to the narrow layout once the measured container is narrower than the wide layout's own width", async () => {
        renderGraph(DEPENDENCIES, "calc_own_ref_abcdefghijklmnopqrstuv")
        await waitFor(() => expect(FakeResizeObserver.instances).toHaveLength(1))
        const { wide, narrow } = expectedLayouts()

        FakeResizeObserver.instances[0].trigger(wide.width - 50)

        await waitFor(() => {
            expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${narrow.width} ${narrow.height}`)
        })
    })

    it("stays on the wide layout when the measured container is at least as wide as the wide layout's own width", async () => {
        renderGraph(DEPENDENCIES, "calc_own_ref_abcdefghijklmnopqrstuv")
        await waitFor(() => expect(FakeResizeObserver.instances).toHaveLength(1))
        const { wide } = expectedLayouts()

        FakeResizeObserver.instances[0].trigger(wide.width + 50)

        await waitFor(() => {
            expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${wide.width} ${wide.height}`)
        })
    })

    it("switches back to wide if a later measurement widens past the wide layout's own width again", async () => {
        renderGraph(DEPENDENCIES, "calc_own_ref_abcdefghijklmnopqrstuv")
        await waitFor(() => expect(FakeResizeObserver.instances).toHaveLength(1))
        const { wide, narrow } = expectedLayouts()

        FakeResizeObserver.instances[0].trigger(wide.width - 50)
        await waitFor(() => {
            expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${narrow.width} ${narrow.height}`)
        })

        FakeResizeObserver.instances[0].trigger(wide.width + 50)
        await waitFor(() => {
            expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${wide.width} ${wide.height}`)
        })
    })

    // With only a `maxWidth` cap (no floor), the ACTIVE
    // layout would scale itself down via CSS
    // `width: 100%` on a container narrower than ITS OWN width. `minWidth`
    // pinned to the same value as `maxWidth` is what holds the floor: at
    // ANY container width, the rendered SVG's own inline style -- not
    // just its `viewBox` -- must stay fixed at the active layout's own
    // computed width.
    it("holds the text-size floor at narrow viewport widths (400px, 600px) -- the SVG's own min/max width never shrinks below the active layout's width", async () => {
        renderGraph(DEPENDENCIES, "calc_own_ref_abcdefghijklmnopqrstuv")
        await waitFor(() => expect(FakeResizeObserver.instances).toHaveLength(1))
        const { wide, narrow } = expectedLayouts()

        for (const containerWidth of [400, 600]) {
            FakeResizeObserver.instances[0].trigger(containerWidth)
            const expected = containerWidth < wide.width ? narrow : wide
            await waitFor(() => {
                const svg = graphSvg()
                expect(svg).toHaveAttribute("viewBox", `0 0 ${expected.width} ${expected.height}`)
                expect(svg.style.minWidth).toBe(`${expected.width}px`)
                expect(svg.style.maxWidth).toBe(`${expected.width}px`)
            })
        }
    })

    // A fixed `pillY = top + 10` would pin the pill+ref content
    // block to the TOP of a grown centre box regardless of how much the
    // box had grown to fit staggered lane entries. `contentTop = top + (node.height - CENTRE_H) /
    // 2` re-centres the block; this reads the ACTUAL rendered `<rect>`/
    // `<text>` y-attributes (not a re-derivation of that same formula) to
    // confirm the component really applies it, for every lane count this
    // module is tested against (1-4).
    it.each([1, 2, 3, 4])("centres the pill+ref content block in a grown centre node -- top and bottom margins equal within 1px (lane count %i)", async (laneCount) => {
        const deps: CalculationDependency[] = Array.from({ length: laneCount }, (_, i) => ({
            role: "freq_on", direction: "parent",
            parent_calculation_ref: "calc_own_ref_abcdefghijklmnopqrstuv", child_calculation_ref: `calc_child${i}abcdefghijklmnopqrstuvwx`,
        }))
        renderGraph(deps, "calc_own_ref_abcdefghijklmnopqrstuv")
        await waitFor(() => expect(FakeResizeObserver.instances).toHaveLength(1))
        const model = buildDependencyGraphModel("calc_own_ref_abcdefghijklmnopqrstuv", "opt", deps)
        const narrow = computeNarrowLayout(model)
        const wide = computeWideLayout(model)

        // Force the narrow layout, which is the one that grows the centre
        // node past `CENTRE_H` for 2+ lanes (`centreHeightFor`).
        FakeResizeObserver.instances[0].trigger(wide.width - 50)
        await waitFor(() => {
            expect(graphSvg()).toHaveAttribute("viewBox", `0 0 ${narrow.width} ${narrow.height}`)
        })

        const centreNode = screen.getByTestId("dep-node-centre-calc_own_ref_abcdefghijklmnopqrstuv")
        const nodeRect = centreNode.querySelector(".dep-graph-node-rect")!
        const pillRect = centreNode.querySelector(".dep-graph-node-pill-bg")!

        const nodeTop = Number(nodeRect.getAttribute("y"))
        const nodeHeight = Number(nodeRect.getAttribute("height"))
        const nodeBottom = nodeTop + nodeHeight
        const pillTop = Number(pillRect.getAttribute("y"))
        // The content block's own height is fixed at `CENTRE_H`
        // regardless of the node's height; `CENTRE_PAD_TOP` is the
        // (fixed) gap from the content block's own top to the pill --
        // both independently exported by `dependencyGraphLayout.ts`, not
        // re-derived from `pillTop` here.
        const contentTop = pillTop - CENTRE_PAD_TOP
        const contentBottom = contentTop + CENTRE_H

        const topMargin = contentTop - nodeTop
        const bottomMargin = nodeBottom - contentBottom
        expect(
            Math.abs(topMargin - bottomMargin),
            `lane count ${laneCount}: topMargin=${topMargin}px, bottomMargin=${bottomMargin}px, node height=${nodeHeight}px`,
        ).toBeLessThanOrEqual(1)
    })
})

describe("CalculationDependencyGraph — label anchor", () => {
    it("hugs the end of the label box nearest its own line (text-anchor and x)", () => {
        const deps: CalculationDependency[] = ["freq_on", "irc_start", "single_point_on"].map((role, i) => ({
            role, direction: "parent", parent_calculation_ref: "calc_own_ref", child_calculation_ref: `calc_child_${i}`,
        }))
        renderGraph(deps)
        const layout = computeWideLayout(buildDependencyGraphModel("calc_own_ref", "opt", deps))
        const anchors = new Set(layout.edges.map((e) => e.labelAnchor))
        expect(anchors).toContain("end")
        expect(anchors).toContain("start")
        for (const edge of layout.edges) {
            const text = screen.getByTestId(`dep-edge-label-${edge.fromRef}-${edge.toRef}-${edge.role}`).querySelector("text")!
            const expectedX = edge.labelAnchor === "end" ? edge.labelX + edge.labelWidth / 2 : edge.labelX - edge.labelWidth / 2
            expect(text.getAttribute("text-anchor")).toBe(edge.labelAnchor)
            expect(Number(text.getAttribute("x"))).toBeCloseTo(expectedX)
        }
    })
})

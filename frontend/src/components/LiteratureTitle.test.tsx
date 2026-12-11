import { afterEach, describe, expect, it } from "vitest"
import { cleanup, render } from "@testing-library/react"
import { LiteratureCitation } from "./LiteratureCitation"
import { LiteratureTitle } from "./LiteratureTitle"
import { CatalogueReference } from "./CatalogueReference"

afterEach(cleanup)

const N2H3 = "Pressure-dependent kinetic analysis of the N<sub>2</sub>H<sub>3</sub> potential energy surface"

function html(node: React.ReactElement): { container: HTMLElement } {
    return render(<div data-testid="host">{node}</div>)
}

describe("LiteratureTitle", () => {
    it("renders the allow-listed tags as real elements", () => {
        const { container } = html(<LiteratureTitle title="a <sub>2</sub> <sup>3</sup> <i>i</i> <b>b</b> <sc>sc</sc>" />)
        expect(container.querySelectorAll("sub")).toHaveLength(1)
        expect(container.querySelectorAll("sup")).toHaveLength(1)
        expect(container.querySelectorAll("i")).toHaveLength(1)
        expect(container.querySelectorAll("b")).toHaveLength(1)
        expect(container.querySelector(".literature-title-sc")?.textContent).toBe("sc")
        expect(container.textContent).toBe("a 2 3 i b sc")
    })

    it("carries its own small-caps style, so no page has to import it", () => {
        const { container } = html(<LiteratureTitle title="<sc>Ab</sc> initio" />)
        const sc = container.querySelector(".literature-title-sc") as HTMLElement
        expect(getComputedStyle(sc).fontVariant).toBe("small-caps")
    })

    it("renders a <script> as text, never as an element", () => {
        const { container } = html(<LiteratureTitle title="Kinetics <script>window.__pwned = 1</script>" />)
        expect(container.querySelector("script")).toBeNull()
        expect(container.textContent).toBe("Kinetics <script>window.__pwned = 1</script>")
        expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined()
    })

    it("renders an <img onerror> as text, never as an element", () => {
        const { container } = html(<LiteratureTitle title={'Kinetics <img src=x onerror="window.__pwned = 1">'} />)
        expect(container.querySelector("img")).toBeNull()
        expect(container.innerHTML).not.toMatch(/<img/i)
        expect(container.textContent).toBe('Kinetics <img src=x onerror="window.__pwned = 1">')
    })

    it("renders an allowed tag carrying an attribute as text", () => {
        const { container } = html(<LiteratureTitle title={'H<sub onmouseover="x()">2</sub>'} />)
        expect(container.querySelector("sub")).toBeNull()
        expect(container.textContent).toBe('H<sub onmouseover="x()">2</sub>')
    })

    it("decodes an entity as text and does not turn an encoded tag into an element", () => {
        const { container } = html(<LiteratureTitle title={"A &amp; B &lt;sub&gt;2&lt;/sub&gt;"} />)
        expect(container.querySelector("sub")).toBeNull()
        expect(container.textContent).toBe("A & B <sub>2</sub>")
    })
})

describe("the title in a citation", () => {
    it("shows subscripts in LiteratureCitation for a registry title", () => {
        const { container } = html(
            <LiteratureCitation literature={{ literature_ref: "lit_x", title: N2H3, title_source: "resolved_metadata", year: 2025, doi: "10.1039/d4cp03837a" }} />,
        )
        expect(container.querySelectorAll("sub")).toHaveLength(2)
        expect(container.textContent).toBe(
            "Pressure-dependent kinetic analysis of the N2H3 potential energy surface (2025) · doi:10.1039/d4cp03837a",
        )
    })

    it("shows subscripts in a catalogue reference when the title is asked for", () => {
        const { container } = html(
            <CatalogueReference
                withTitle
                reference={{ literature_ref: "lit_x", authors: [], title: N2H3, title_source: "resolved_metadata", doi: "10.1039/d4cp03837a" } as never}
            />,
        )
        expect(container.querySelectorAll(".catalogue-reference-title sub")).toHaveLength(2)
    })

    it("never shows a depositor-typed title, markup or not", () => {
        const { container } = html(
            <LiteratureCitation literature={{ literature_ref: "lit_x", title: "<script>x</script><sub>typed</sub>", title_source: "depositor_supplied" }} />,
        )
        expect(container.textContent).not.toContain("typed")
        expect(container.querySelector("sub")).toBeNull()
    })
})

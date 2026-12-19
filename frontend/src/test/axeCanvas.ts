import axe from "axe-core"

/**
 * axe's label-content-name-mismatch rule asks a canvas whether the visible text is an icon ligature. jsdom has no 2D
 * canvas context, so without help the rule throws on its first match and comes back "incomplete" whether the link is
 * right or wrong. This gives the canvas the few calls the rule makes, so it can settle. Call the returned function to
 * put jsdom back.
 */
export function installAxeCanvasStub(): () => void {
    const original = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function getContext(this: HTMLCanvasElement) {
        return {
            canvas: this,
            font: "",
            measureText: (text: string) => ({ width: 30 * text.length }),
            fillText() {},
            clearRect() {},
            getImageData: (_x: number, _y: number, w: number, h: number) => ({ data: new Uint8ClampedArray(Math.max(4, Math.ceil(w) * Math.ceil(h) * 4)).fill(1) }),
        }
    } as unknown as typeof HTMLCanvasElement.prototype.getContext
    return () => {
        HTMLCanvasElement.prototype.getContext = original
    }
}

/**
 * The nodes axe's label-content-name-mismatch rule reports under `container`, as html strings: both violations and
 * "incomplete" ones, since an unsettled node is not a pass. Needs `installAxeCanvasStub()` to give real answers.
 */
export async function labelContentMismatches(container: HTMLElement): Promise<string[]> {
    const result = await axe.run(container, { runOnly: { type: "rule", values: ["label-content-name-mismatch"] }, rules: { "label-content-name-mismatch": { enabled: true } } })
    return [...result.violations, ...result.incomplete].flatMap((rule) => rule.nodes.map((node) => node.html))
}

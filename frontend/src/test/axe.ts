import axe from "axe-core"
import { expect } from "vitest"

/**
 * Runs axe over `container` and fails with the rule ids and the offending nodes.
 *
 * `region` and `color-contrast` are off: the first asks for page landmarks a component test does not render (the
 * shell supplies them), and jsdom computes no colours, so the second can say nothing here.
 */
export async function expectNoAxeViolations(container: HTMLElement) {
    const result = await axe.run(container, {
        rules: { region: { enabled: false }, "color-contrast": { enabled: false } },
    })
    expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.html).join(" | ")}`)).toEqual([])
}

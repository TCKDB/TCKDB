/**
 * The short marker of a rate with no saddle point, the same on the reaction page, the compare page and the home example.
 * A plain statement of how the rate was obtained: not a status, not a quality. It starts with a space so a heading
 * it follows reads "Record 1 Barrierless" to assistive technology, not "Record 1Barrierless".
 */
export function BarrierlessMarker() {
    return (
        <>
            {" "}
            <span className="value-pill barrierless-marker">Barrierless</span>
        </>
    )
}

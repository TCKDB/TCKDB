import { modelKindWord, pressureContextWord, rateTreatmentWord, startingUpper, tunnellingWord } from "../../domain/kineticsWords"
import type { KineticsRow } from "../../domain/kineticsTable"
import { NONE_VALUE, type FacetDef } from "./columns"
import { listOptions } from "./facetOptions"
import { fittingFacet, levelFacet, programFacet, statusFacet, toolFacet, versionFacet } from "./numberFacets"

const codeWords = (code: string) => code.replaceAll("_", " ")

const modelKind: FacetDef<KineticsRow> = {
    id: "model",
    label: "Model kind",
    chipLabel: "Model kind",
    values: (row) => [row.record.model_kind],
    options: (rows) => listOptions(rows.map((row) => [row.record.model_kind, modelKindWord(row.record.model_kind) ?? codeWords(row.record.model_kind)] as const)),
}

/** What the record says about pressure; a record that states none is the option "not stated". */
const pressure: FacetDef<KineticsRow> = {
    id: "pressure",
    label: "Pressure",
    chipLabel: "Pressure",
    values: (row) => [row.pressure.context ?? NONE_VALUE],
    options: (rows) => listOptions(rows.map((row) => {
        const code = row.pressure.context
        return code ? [code, pressureContextWord(code) ?? codeWords(code)] as const : [NONE_VALUE, "not stated"] as const
    })),
}

const TS_WORDS = "Through a transition state"

const treatment: FacetDef<KineticsRow> = {
    id: "treatment",
    label: "Rate treatment",
    chipLabel: "Rate treatment",
    more: true,
    values: (row) => [row.treatment],
    options: (rows) => listOptions(rows.map((row) => [row.treatment, row.treatment === "ts" ? TS_WORDS : `Barrierless: ${rateTreatmentWord(row.treatment) ?? codeWords(row.treatment)}`] as const)),
}

const tunnelling: FacetDef<KineticsRow> = {
    id: "tunnelling",
    label: "Tunnelling",
    chipLabel: "Tunnelling",
    more: true,
    values: (row) => [row.record.tunneling_model ?? NONE_VALUE],
    options: (rows) => listOptions(rows.map((row) => {
        const code = row.record.tunneling_model
        return code ? [code, startingUpper(tunnellingWord(code)) ?? startingUpper(codeWords(code))] as const : [NONE_VALUE, "not stated"] as const
    })),
}

/** The filters above the rate table, in the order the toolbar lists them; rate treatment, tunnelling and program version sit under "More filters". */
export const KINETICS_FACETS: readonly FacetDef<KineticsRow>[] = [
    statusFacet, modelKind, levelFacet("energy"), programFacet, fittingFacet("Fit program"), toolFacet, versionFacet, pressure, treatment, tunnelling,
]

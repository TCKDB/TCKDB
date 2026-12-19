import type { CorrectionTerm } from "../api/methodsApi"
import { publicChemistryKey } from "../domain/publicText"
import { ENERGY_DISPLAY_UNITS, energyUnitLabel, type EnergyDisplayUnit } from "../domain/energyUnits"
import { useId } from "react"
import { RecordTable } from "./table/RecordTable"
import { nameColumn, numberColumn } from "./table/plainColumns"

/**
 * The one rendering of an energy-correction scheme's own parameter table --
 * shared by `LevelOfTheoryPage` (the LOT record page's inline "Correction
 * schemes" section) and
 * `CorrectionSchemePage` (the standalone scheme page), so an atom or
 * bond table cannot silently diverge in shape between the two places it
 * renders.
 *
 * Kind-dispatched on `correction_kind` (`"atom"` / `"bond"` / `"component"`
 * -- the three child tables `EnergyCorrectionTermSummary` uniformly
 * projects, see that schema's own docstring): an atom-keyed scheme
 * (`atom_energy`, 8 rows on the live archive) renders one Element/Value
 * table; a bond-keyed scheme (`bac_petersson`, 45 rows) renders one
 * Bond/Value table; a component-keyed scheme (`bac_melius`, not yet
 * deposited anywhere) renders ONE table split into its own
 * `component_kind` groups (`atom_corr`/`bond_corr_length`/
 * `bond_corr_neighbor`/`mol_corr`), each its own `<h3>` sub-heading, since
 * the four sub-types are not comparable rows of one flat table.
 *
 * Every row renders — never summarised, truncated, or paginated.
 */
export function CorrectionSchemeTable({ corrections, units }: {
    corrections: CorrectionTerm[]
    units?: string | null
}) {
    const unitLabel = formatUnits(units)
    const atomRows = corrections.filter((row) => row.correction_kind === "atom")
    const bondRows = corrections.filter((row) => row.correction_kind === "bond")
    const componentRows = corrections.filter((row) => row.correction_kind === "component")

    return (
        <>
            {atomRows.length > 0 && (
                <div className="correction-component-group">
                    <h3 className="t-heading-2">Element corrections</h3>
                    <ParamTable heading="Element" caption="Element correction parameters" rows={atomRows} unitLabel={unitLabel} />
                </div>
            )}
            {bondRows.length > 0 && (
                <div className="correction-component-group">
                    <h3 className="t-heading-2">Bond corrections</h3>
                    <ParamTable heading="Bond" caption="Bond correction parameters" rows={bondRows} unitLabel={unitLabel} />
                </div>
            )}
            {componentRows.length > 0 && <ComponentParamTables rows={componentRows} unitLabel={unitLabel} />}
        </>
    )
}

function formatUnits(units?: string | null): string | null {
    if (!units) return null
    if ((ENERGY_DISPLAY_UNITS as readonly string[]).includes(units)) return energyUnitLabel(units as EnergyDisplayUnit)
    // An unrecognised units string (a future `EnergyUnit` member this
    // client doesn't have a specific label for yet) is still shown, not
    // silently dropped -- see `api/scientificSchemas.ts`'s productLevels
    // `energy_source` for the same "unrecognised but still real" rule.
    return units
}

/** A parameter table of one scheme: the target and its value. Row ids carry the table's own prefix, so two schemes on a page do not share one. */
function ParamTable({ heading, caption, rows, unitLabel }: { heading: string; caption: string; rows: CorrectionTerm[]; unitLabel: string | null }) {
    const prefix = useId().replaceAll(":", "")
    // Ids are by position: a target is the depositor's own text and stays out of attributes.
    const position = new Map(rows.map((row, index) => [row, index]))
    const columns = [
        nameColumn<CorrectionTerm>(heading, (row) => <span className="data">{publicChemistryKey(row.target)}</span>, { id: "target" }),
        numberColumn<CorrectionTerm>("Value", (row) => row.value, { id: "value", unit: unitLabel }),
    ]
    return (
        <RecordTable<CorrectionTerm>
            rows={rows}
            columns={columns}
            rowId={(row) => `${prefix}-${position.get(row)}`}
            caption={caption}
            label={`${caption} table`}
            nameOf={(row) => publicChemistryKey(row.target)}
            listHeading={4}
        />
    )
}

const COMPONENT_KIND_LABELS: Record<string, string> = {
    atom_corr: "Atom correction",
    bond_corr_length: "Bond correction (length)",
    bond_corr_neighbor: "Bond correction (neighbor)",
    mol_corr: "Molecule correction",
}

function ComponentParamTables({ rows, unitLabel }: { rows: CorrectionTerm[]; unitLabel: string | null }) {
    const byKind = new Map<string, CorrectionTerm[]>()
    for (const row of rows) {
        const kind = row.component_kind ?? "unspecified"
        const group = byKind.get(kind) ?? []
        group.push(row)
        byKind.set(kind, group)
    }
    return (
        <>
            {[...byKind.entries()].map(([kind, kindRows]) => (
                <div key={kind} className="correction-component-group">
                    <h3 className="t-heading-2">{COMPONENT_KIND_LABELS[kind] ?? kind.replaceAll("_", " ")}</h3>
                    <ParamTable heading="Target" caption={`${COMPONENT_KIND_LABELS[kind] ?? kind} correction parameters`} rows={kindRows} unitLabel={unitLabel} />
                </div>
            ))}
        </>
    )
}

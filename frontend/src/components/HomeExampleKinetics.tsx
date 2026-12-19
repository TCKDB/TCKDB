import { Link } from "react-router-dom"
import "../data-table.css"
import "../entry-numbers.css"
import { PREVIEW_ROWS } from "../api/entryNumbersApi"
import type { ReactionKineticsRecord } from "../api/reactionEntryApi"
import { lotLabel } from "../api/scientificSchemas"
import { levelParts } from "../domain/entryNumbers"
import { formatArrheniusValue } from "../domain/kineticsTable"
import { aUnitsWord, modelKindWord } from "../domain/kineticsWords"
import { formatQuantity } from "../domain/quantityFormat"
import { resolveProductLevels } from "../domain/productLevels"
import { softwareLabel } from "../domain/provenanceFormat"
import { BarrierlessMarker } from "./BarrierlessMarker"
import { LevelLabel } from "./LevelLabel"
import { LiteratureCitation } from "./LiteratureCitation"
import { SectionHeading } from "./PageSections"
import { ReviewChip } from "./ReviewChip"
import { nameColumn, wordsColumn } from "./table/plainColumns"
import { RecordTable } from "./table/RecordTable"

const ABSENT = <span className="entry-numbers-absent">Not recorded</span>

/** The rate as the reaction page lists it: A, n and Ea of one (modified) Arrhenius term; a form with no single term is named, not written out. */
function RateExpression({ record }: { record: ReactionKineticsRecord }) {
    const { A, n, Ea_kj_mol: ea, A_units: units } = record.parameters
    if (A == null) {
        const word = modelKindWord(record.model_kind)
        return word ? <>{word}</> : <code className="t-preserve-case">{record.model_kind}</code>
    }
    return (
        <>
            <span className="t-preserve-case">A = <code className="data">{formatArrheniusValue(A)}{units ? ` ${aUnitsWord(units)}` : ""}</code></span>
            {n != null && <><br /><span className="t-preserve-case">n = <code className="data">{formatArrheniusValue(n)}</code></span></>}
            {ea != null && <><br /><span className="t-preserve-case">Ea = <code className="data">{formatArrheniusValue(ea)} kJ/mol</code></span></>}
        </>
    )
}

function temperatureRange(record: ReactionKineticsRecord): string | null {
    const low = record.temperature_coverage?.record_min_k
    const high = record.temperature_coverage?.record_max_k
    if (low == null || high == null) return null
    return `${formatQuantity("thermo_temperature_k", low)?.value}–${formatQuantity("thermo_temperature_k", high)?.value} K`
}

function Levels({ record }: { record: ReactionKineticsRecord }) {
    // The record's own levels only; a record that states none is not filled in from the transition state.
    const levels = record.levels ? resolveProductLevels(record.levels, undefined) : null
    const stages = levels
        ? (["geometry", "frequency", "energy"] as const).flatMap((role) => (levels[role] ? [{ role, label: lotLabel(levels[role]), level: levels[role] }] : []))
        : []
    const parts = levelParts(stages)
    if (parts.length === 0) return ABSENT
    return (
        <>
            {parts.map((part) => (
                <span key={part.label} className="entry-numbers-source-level">
                    {part.level ? <LevelLabel levelOfTheory={part.level} /> : <span className="t-preserve-case">{part.label}</span>}
                    {parts.length > 1 && <span className="entry-numbers-roles"> ({part.roles.join(", ")})</span>}
                </span>
            ))}
        </>
    )
}

function Source({ record }: { record: ReactionKineticsRecord }) {
    const program = softwareLabel(record.provenance.primary_software)
    const { literature } = record.provenance
    if (!program && !literature) return ABSENT
    return (
        <>
            {program && <span className="entry-numbers-programs t-preserve-case">{program}</span>}
            {literature && <span className="entry-numbers-source-level"><LiteratureCitation literature={literature} /></span>}
        </>
    )
}

type IndexedRecord = { record: ReactionKineticsRecord; index: number }

const columnsFor = (path: string) => [
    nameColumn<IndexedRecord>("Record", ({ record, index }) => (
        <>
            <span className="entry-numbers-record">
                <Link to={`${path}#kinetics-${record.kinetics_ref}`}>{`Record ${index + 1}`}</Link>
                {record.barrierless && <BarrierlessMarker />}
            </span>
            <span className="entry-numbers-review"><ReviewChip status={record.review.status} explain={false} /></span>
        </>
    )),
    wordsColumn<IndexedRecord>("Rate expression", ({ record }) => <RateExpression record={record} />, { id: "rate" }),
    wordsColumn<IndexedRecord>("Fitted T range", ({ record }) => temperatureRange(record) ?? ABSENT, { id: "range" }),
    wordsColumn<IndexedRecord>("Level of theory", ({ record }) => <Levels record={record} />, { id: "level" }),
    wordsColumn<IndexedRecord>("Source", ({ record }) => <Source record={record} />),
]

/**
 * The first kinetics records of the example reaction entry with the columns the reaction page gives each record: the
 * rate, the fitted temperature range, the level of theory, the source and the review status. The rest are on the entry's page.
 */
export function HomeExampleKinetics({ kinetics, path }: { kinetics: readonly ReactionKineticsRecord[]; path: string }) {
    const shown = kinetics.slice(0, PREVIEW_ROWS)
    return (
        <section className="entry-numbers" aria-labelledby="home-example-numbers">
            <SectionHeading id="home-example-numbers" subsection>Numbers for this entry</SectionHeading>
            {kinetics.length === 0 ? (
                <p className="empty-projection">No rate coefficient has been deposited for this reaction entry.</p>
            ) : (
                <>
                    {kinetics.length > shown.length && (
                        <p className="note">Showing the first {shown.length} of {kinetics.length.toLocaleString("en-US")} records. <Link to={path}>All records on the reaction page</Link></p>
                    )}
                    <RecordTable<IndexedRecord>
                        rows={shown.map((record, index) => ({ record, index }))}
                        columns={columnsFor(path)}
                        rowId={(row) => `home-kinetics-${row.index}`}
                        caption="Numbers for this entry, one row per record"
                        label="Table of numbers, kinetics"
                        nameOf={(row) => `Record ${row.index + 1}`}
                        listHeading={3}
                    />
                </>
            )}
        </section>
    )
}

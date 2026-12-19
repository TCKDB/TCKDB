import { Link } from "react-router-dom"
import type { CatalogueCard } from "../../api/catalogueApi"
import type { LevelOfTheoryRecord } from "../../api/methodsApi"
import type { VocabEntry } from "../../api/vocabApi"
import { cardFamilyText, cataloguePath } from "../../domain/methodCatalogue"
import { levelOfTheoryPath } from "../../domain/methodsLinks"
import { words } from "../../domain/provenanceFormat"
import { CompositeSchemeLink } from "../CompositeSchemeLink"
import { LevelLabel } from "../LevelLabel"
import type { FacetDef, RecordColumn } from "./columns"
import { listOptions } from "./facetOptions"
import { nameColumn, numberColumn, wordsColumn } from "./plainColumns"

/** An entry is in use when a level of theory or a calculation names it. */
const inUse = (card: CatalogueCard): boolean => card.usage.level_usage_count + card.usage.calculation_usage_count > 0

/** The columns of a method or basis-set catalogue: name (linking to the entry), full name, family, and what uses it. */
export const catalogueColumns = (familyHeading: string): RecordColumn<CatalogueCard>[] => [
    nameColumn<CatalogueCard>("Name", (card) => <Link to={cataloguePath(card)}>{card.short_name}</Link>, { value: (card) => card.short_name }),
    wordsColumn<CatalogueCard>("Full name", (card) => card.full_name, { id: "full-name", value: (card) => card.full_name }),
    wordsColumn<CatalogueCard>(familyHeading, (card) => cardFamilyText(card), { id: "family", kind: "enum", value: (card) => cardFamilyText(card) }),
    numberColumn<CatalogueCard>("Levels", (card) => card.usage.level_usage_count, { value: (card) => card.usage.level_usage_count }),
    numberColumn<CatalogueCard>("Calculations", (card) => card.usage.calculation_usage_count, { value: (card) => card.usage.calculation_usage_count }),
]

/** The filters above a catalogue: its family, and whether anything uses the entry. */
export const catalogueFacets: readonly FacetDef<CatalogueCard>[] = [
    {
        id: "family", label: "Family", chipLabel: "Family",
        values: (card) => [cardFamilyText(card)],
        options: (cards) => listOptions(cards.map((card) => [cardFamilyText(card), cardFamilyText(card)] as const)),
    },
    {
        id: "use", label: "Use", chipLabel: "Use",
        values: (card) => [inUse(card) ? "in-use" : "not-in-use"],
        options: (cards) => listOptions(cards.map((card) => (inUse(card) ? ["in-use", "in use"] : ["not-in-use", "not in use"]) as readonly [string, string])),
    },
]

/** A software or workflow-tool list: the name and how many calculations used it. */
export const vocabColumns = (nameLabel: string): RecordColumn<VocabEntry>[] => [
    nameColumn<VocabEntry>(nameLabel, (row) => row.display_name ?? words(row.value), { id: "name", value: (row) => row.display_name ?? words(row.value) }),
    numberColumn<VocabEntry>("Calculations", (row) => row.count, { value: (row) => row.count }),
]

const NOT_RECORDED = "not recorded"
const NO_DISPERSION_TEXT = "none"
const NO_SOLVENT_TEXT = "gas phase"

/** The levels of theory of one server page, in the server's order. */
export const levelOfTheoryColumns: RecordColumn<LevelOfTheoryRecord>[] = [
    nameColumn<LevelOfTheoryRecord>("Level of theory", (record) => (
        <>
            <LevelLabel levelOfTheory={record.level_of_theory} />
            {record.level_of_theory.composite_scheme && (
                <div className="note"><CompositeSchemeLink scheme={record.level_of_theory.composite_scheme} /></div>
            )}
        </>
    ), { id: "level" }),
    wordsColumn<LevelOfTheoryRecord>("Core treatment", (record) => (record.level_of_theory.core_treatment ? words(record.level_of_theory.core_treatment) : NOT_RECORDED), { id: "core" }),
    wordsColumn<LevelOfTheoryRecord>("Spin treatment", (record) => (record.level_of_theory.spin_treatment ? words(record.level_of_theory.spin_treatment) : NOT_RECORDED), { id: "spin" }),
    numberColumn<LevelOfTheoryRecord>("Calculations", (record) => (
        <Link to={`${levelOfTheoryPath(record.level_of_theory.level_of_theory_ref)}#lot-usage-heading`}>{record.evidence_summary.calculation_usage_count}</Link>
    )),
    wordsColumn<LevelOfTheoryRecord>("Dispersion", (record) => record.level_of_theory.dispersion ?? NO_DISPERSION_TEXT),
    wordsColumn<LevelOfTheoryRecord>("Solvent", (record) => record.level_of_theory.solvent ?? NO_SOLVENT_TEXT),
]

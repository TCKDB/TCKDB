import { Link } from "react-router-dom"
import { typeLabel } from "../../domain/calculationTypeFormat"
import { qualifiersOf } from "../../domain/levelLabel"
import { depositedAs, displayLevel, fullProgram, type MethodRole, type MethodSummary, type Program } from "../../domain/methodSummary"
import { LevelLabel } from "../LevelLabel"

const ROLE_WORDS: Readonly<Record<string, string>> = { energy: "Energy", geometry: "Geometry", frequency: "Frequencies" }

function roleWords(role: string): string {
    return ROLE_WORDS[role] ?? `${role.charAt(0).toUpperCase()}${role.slice(1)}`
}

function ProgramCell({ item }: { item: MethodRole }) {
    if (!item.program) return <span className="record-table-absent">program not on this record</span>
    return <span className="t-preserve-case">{fullProgram(item.program)}</span>
}

function FromCell({ item }: { item: MethodRole }) {
    if (item.standsIn) return <span className="record-table-absent">the record&apos;s primary level; its single point is not among the calculations of this page</span>
    if (!item.calculationRef) return <span className="record-table-absent">not on this record</span>
    const kind = item.calculationType ? `${typeLabel(item.calculationType)} calculation` : "Calculation"
    return <Link to={`/calculations/${encodeURIComponent(item.calculationRef)}`}>{kind}</Link>
}

/**
 * Where each stage's level and program come from, one row per role, then the program that fitted the record and the
 * workflow tool. A program is shown only against the role the record ties it to.
 */
export function MethodDetails({ summary, recordName }: { summary: MethodSummary; recordName: string }) {
    const label = (program: Program | null) => (program ? fullProgram(program) : null)
    const fitting = label(summary.fitting)
    const tool = label(summary.tool)
    return (
        <div className="method-details" role="group" aria-label={`Method of ${recordName}`}>
            {summary.roles.length === 0
                ? (
                    <>
                        <p className="note">No level of theory is recorded for this record.</p>
                        {summary.unleveled && <p className="method-details-line">Program <span className="t-preserve-case">{fullProgram(summary.unleveled)}</span>.</p>}
                    </>
                )
                : (
                    <table className="method-details-table">
                        <caption className="entry-numbers-caption">Method of {recordName}, by role</caption>
                        <thead>
                            <tr>
                                <th scope="col">Role</th>
                                <th scope="col">Level</th>
                                <th scope="col">Qualifiers</th>
                                <th scope="col">Program</th>
                                <th scope="col">From</th>
                            </tr>
                        </thead>
                        <tbody>
                            {summary.roles.map((item, index) => {
                                const shown = displayLevel(item.level)
                                const stored = depositedAs(item.level)
                                const qualifiers = qualifiersOf(item.level)
                                return (
                                    <tr key={`${item.role}-${index}`}>
                                        <th scope="row">{roleWords(item.role)}</th>
                                        <td>
                                            <LevelLabel levelOfTheory={shown} plain />
                                            {stored && <span className="method-details-stored"> deposited as <code className="t-preserve-case">{stored}</code></span>}
                                        </td>
                                        <td className="t-preserve-case">
                                            {qualifiers.length === 0 ? <span className="record-table-absent">none stated</span> : qualifiers.map((piece) => `${piece.name} ${piece.value}`).join(" · ")}
                                        </td>
                                        <td><ProgramCell item={item} /></td>
                                        <td><FromCell item={item} /></td>
                                    </tr>
                                )
                            })}
                        </tbody>
                    </table>
                )}
            {summary.style !== "calculation" && (
                <p className="method-details-line">
                        {fitting ? <>Fitted with <span className="t-preserve-case">{fitting}</span>.</> : "Fitting program not recorded."}{" "}
                    {tool ? <>Workflow tool <span className="t-preserve-case">{tool}</span>.</> : "Workflow tool not recorded."}
                </p>
            )}
        </div>
    )
}

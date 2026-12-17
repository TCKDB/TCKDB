import { Link } from "react-router-dom"
import { NewTabNote } from "./RecordLocationCell"
import { TableScroll } from "./TableScroll"
import { recordRoute } from "../domain/recordRoute"
import {
    formatKjMol,
    formatSigned,
    formatU,
    tokenWords,
    type ParsedReferenceEnthalpy,
    type ReferenceRecordLine,
} from "../domain/machineReviewToolSteps"
import type { RecordLocationRead } from "../types/machineReviewJob"

type Locations = Record<string, RecordLocationRead>

/** Where a thermo record is read: its species entry's thermo tab, at the record's own heading. */
function thermoHref(ref: string, locations: Locations): string | null {
    const location = locations[ref]
    if (location === undefined || location.container_type !== "species_entry") return null
    const entry = recordRoute("species_entry", location.container_ref)
    return entry === null ? null : `${entry}/thermo#thermo-heading-${ref}`
}

function RecordRef({ line, locations }: { line: ReferenceRecordLine; locations: Locations }) {
    const href = thermoHref(line.public_ref, locations)
    return (
        <>
            {href === null ? (
                <span className="data">{line.public_ref}</span>
            ) : (
                <Link to={href} className="data" target="_blank" rel="noopener noreferrer">
                    {line.public_ref}
                    <NewTabNote />
                </Link>
            )}
            {line.reviewed && <> <strong>record under review</strong></>}
        </>
    )
}

function uReasonWords(reason: string): string {
    return reason === "reference_uncertainty_exact" ? "n/a (reference exact)" : `n/a (${tokenWords(reason)})`
}

function RecordRow({ line, locations }: { line: ReferenceRecordLine; locations: Locations }) {
    const ref = <RecordRef line={line} locations={locations} />
    if (!line.comparable) {
        return (
            <tr>
                <td>{ref}</td>
                <td colSpan={3}>not compared: {tokenWords(line.reason ?? "no reason given")}</td>
            </tr>
        )
    }
    return (
        <tr>
            <td>{ref}</td>
            <td className="num">{line.h298_kj_mol === null ? "" : formatKjMol(line.h298_kj_mol)}</td>
            <td className="num">{line.difference_kj_mol === null ? "" : formatSigned(line.difference_kj_mol)}</td>
            <td className="num">
                {line.difference_in_u !== null
                    ? formatU(line.difference_in_u)
                    : line.u_reason !== null
                      ? uReasonWords(line.u_reason)
                      : ""}
            </td>
        </tr>
    )
}

const ERROR_SENTENCES: Record<string, string> = {
    refused: "The reference enthalpy call was refused (the record was not offered to the reviewer).",
    invalid_arguments: "The arguments of the reference enthalpy call were not understood.",
    unknown_tool: "The reference enthalpy tool was not recognised.",
    not_available: "The reference enthalpy tool had no value.",
}

function errorSentence(code: string): string {
    return ERROR_SENTENCES[code] ?? `The reference enthalpy call returned an error (${tokenWords(code)}).`
}

/**
 * What the reference_enthalpy tool returned for one run: the single reference value it cited, and each thermo record's
 * H298 and difference from it. Shown to an administrator inside that run's own record; the reference table itself is
 * never read here.
 */
export function ReferenceEnthalpyResult({ result, locations }: { result: ParsedReferenceEnthalpy; locations: Locations }) {
    if (result.kind === "not_available") {
        return <p>The reference enthalpy tool had no value for this record: {tokenWords(result.reason)}.</p>
    }
    if (result.kind === "error") {
        return <p>{errorSentence(result.code)}</p>
    }
    const { reference } = result
    const uncertain = !reference.uncertainty_exact && reference.uncertainty_kj_mol !== null
    return (
        <div className="reference-enthalpy-result">
            <p>
                Reference value <strong>{formatKjMol(reference.dfh_298k_kj_mol)} kJ/mol</strong>
                {reference.temperature_k !== null && <> at {reference.temperature_k} K</>}
                {reference.phase !== null && <>, {reference.phase} phase</>}
                {uncertain ? (
                    <>
                        , ± {formatKjMol(reference.uncertainty_kj_mol as number)} kJ/mol
                        {reference.uncertainty_kind !== null && <> ({reference.uncertainty_kind})</>}
                    </>
                ) : (
                    <>, exact (no uncertainty stated)</>
                )}
                {reference.row_qualifier !== null && <>, row {reference.row_qualifier}</>}
            </p>
            <p>Source: {result.source}</p>
            <TableScroll label="reference enthalpy comparison">
                <table className="data-table" aria-label="reference enthalpy comparison">
                    <thead>
                        <tr>
                            <th scope="col">Thermo record</th>
                            <th scope="col" className="num">H298 (kJ/mol)</th>
                            <th scope="col" className="num">Difference (kJ/mol)</th>
                            <th scope="col" className="num">Difference (units of u)</th>
                        </tr>
                    </thead>
                    <tbody>
                        {result.records.length === 0 && (
                            <tr>
                                <td colSpan={4}>{result.omitted > 0 ? "no records fit" : "no thermo records to compare"}</td>
                            </tr>
                        )}
                        {result.records.map((line, i) => (
                            <RecordRow key={`${line.public_ref}:${i}`} line={line} locations={locations} />
                        ))}
                    </tbody>
                </table>
            </TableScroll>
            {uncertain && <p className="admin-hint">u is the reference&apos;s stated uncertainty, ± {formatKjMol(reference.uncertainty_kj_mol as number)} kJ/mol.</p>}
            {result.omitted > 0 && <p className="admin-hint">{result.omitted} more records were left out of this result.</p>}
        </div>
    )
}

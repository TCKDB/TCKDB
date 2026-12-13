import type { FacetRole } from "./columns"

export type FacetOption = { value: string; label: string; count: number }

/**
 * The panel of one facet: the role it is read under (when it has roles) and a checkbox per value present in the
 * table, each with how many records have it under the other active filters. Ticking two values keeps records with either.
 */
export function FacetMenu({ id, label, roles, role, options, selected, emptyNote, onRole, onToggle }: {
    id: string
    label: string
    roles?: readonly FacetRole[]
    role: string
    options: readonly FacetOption[]
    selected: readonly string[]
    emptyNote?: string
    onRole: (role: string) => void
    onToggle: (value: string, checked: boolean) => void
}) {
    return (
        <div id={id} className="facet-panel" role="group" aria-label={`${label} filter`}>
            {roles && roles.length > 1 && (
                <fieldset className="facet-roles">
                    <legend>{label} as used for</legend>
                    {roles.map((candidate) => (
                        <label key={candidate.id} className="facet-choice">
                            <input type="radio" name={`${id}-role`} checked={role === candidate.id} onChange={() => onRole(candidate.id)} />
                            {candidate.label}
                        </label>
                    ))}
                </fieldset>
            )}
            <fieldset className="facet-values">
                <legend>{label}</legend>
                {options.length === 0
                    ? <p className="note">{emptyNote ?? "No values to filter on."}</p>
                    : options.map((option) => (
                        <label key={option.value} className="facet-choice">
                            <input type="checkbox" checked={selected.includes(option.value)} onChange={(event) => onToggle(option.value, event.target.checked)} />
                            <span className="facet-choice-label t-preserve-case">{option.label} ({option.count})</span>
                        </label>
                    ))}
            </fieldset>
        </div>
    )
}

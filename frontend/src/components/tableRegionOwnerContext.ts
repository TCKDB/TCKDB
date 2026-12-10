import { createContext } from "react"

/** The record a table belongs to, appended to its region's name so that the regions of several records differ. */
export const TableRegionOwnerContext = createContext<string | null>(null)

import { createContext, useContext, useEffect } from "react"
import type { LicenseNotices } from "../api/licenseSchema"

export type RegisterLicenceNotices = (notices: LicenseNotices) => () => void

export const RegisterContext = createContext<RegisterLicenceNotices | null>(null)
export const NoticesContext = createContext<LicenseNotices>({})

/** Asks the page to show these notices while the calling component is mounted. A no-op outside a provider. */
export function useRegisterLicenceNotices(notices: LicenseNotices | null | undefined): void {
    const register = useContext(RegisterContext)
    const signature = JSON.stringify(notices ?? {})
    useEffect(() => {
        if (!register) return
        return register(JSON.parse(signature) as LicenseNotices)
    }, [register, signature])
}

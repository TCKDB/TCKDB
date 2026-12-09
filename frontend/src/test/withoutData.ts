/** `request.without_data` as the species browse echoes it. */
export function withoutDataEcho(notShown: number) {
    return { not_shown: notShown, include_with: "include_without_data=true", counted: "entries" }
}

/** The requests that carry the switch. */
export const withoutDataSwitch = (urls: URL[]) => urls.filter((url) => url.searchParams.get("include_without_data") === "true")

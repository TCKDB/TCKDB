import { useLocation } from "react-router-dom"

/** Shows the router's current query string, so a test can read what a toggle wrote to the URL. */
export function LocationProbe() {
    const location = useLocation()
    return <output data-testid="location-search">{location.search}</output>
}

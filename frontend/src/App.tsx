import { lazy, Suspense } from "react"
import { BrowserRouter, Route, Routes, useParams } from "react-router-dom"
import { AppShell } from "./components/AppShell"
import { AuthProvider } from "./components/AuthProvider"
import { LoadingPage } from "./components/LoadingPage"
import { BROWSE_KIND_PATHS } from "./api/browseApi"
import { isEntrySection, LEGACY_ENTRY_SECTION_ALIASES } from "./domain/speciesEntrySections"

const AccountPage = lazy(() => import("./pages/AccountPage"))
const AccountRequestsPage = lazy(() => import("./pages/AccountRequestsPage"))
const AdminPage = lazy(() => import("./pages/AdminPage"))
const ArchiveHomePage = lazy(() => import("./pages/ArchiveHomePage"))
const BrowsePage = lazy(() => import("./pages/BrowsePage"))
const CalculationDetailPage = lazy(() => import("./pages/CalculationDetailPage"))
const ConformerGroupPage = lazy(() => import("./pages/ConformerGroupPage"))
const ConformerObservationPage = lazy(() => import("./pages/ConformerObservationPage"))
const CorrectionSchemePage = lazy(() => import("./pages/CorrectionSchemePage"))
const CompositeSchemePage = lazy(() => import("./pages/CompositeSchemePage"))
const MachineReviewInspectionPage = lazy(() => import("./pages/MachineReviewInspectionPage"))
const MachineReviewJobPage = lazy(() => import("./pages/MachineReviewJobPage"))
const MethodCataloguePage = lazy(() => import("./pages/MethodCataloguePage"))
const CuratorQueuePage = lazy(() => import("./pages/CuratorQueuePage"))
const GuidePage = lazy(() => import("./pages/GuidePage"))
const FrequencyScaleFactorPage = lazy(() => import("./pages/FrequencyScaleFactorPage"))
const GeometryDetailPage = lazy(() => import("./pages/GeometryDetailPage"))
const LevelOfTheoryPage = lazy(() => import("./pages/LevelOfTheoryPage"))
const LoginPage = lazy(() => import("./pages/LoginPage"))
const MethodsIndexPage = lazy(() => import("./pages/MethodsIndexPage"))
const NetworkEntryPage = lazy(() => import("./pages/NetworkEntryPage"))
const NotFoundPage = lazy(() => import("./pages/NotFoundPage"))
const ReactionEntryPage = lazy(() => import("./pages/ReactionEntryPage"))
const RedeemInvitePage = lazy(() => import("./pages/RedeemInvitePage"))
const RequestAccountPage = lazy(() => import("./pages/RequestAccountPage"))
const ReactionOverviewPage = lazy(() => import("./pages/ReactionOverviewPage"))
const ReviewQueuePage = lazy(() => import("./pages/ReviewQueuePage"))
const SpeciesEntryPage = lazy(() => import("./pages/SpeciesEntryPage"))
const SpeciesOverviewPage = lazy(() => import("./pages/SpeciesOverviewPage"))
const SpeciesComparePage = lazy(() => import("./pages/SpeciesComparePage"))
const ReactionComparePage = lazy(() => import("./pages/ReactionComparePage"))
const TransitionStateEntryPage = lazy(() => import("./pages/TransitionStateEntryPage"))

function App() {
  return (
    <AuthProvider>
    <BrowserRouter>
      <Suspense fallback={<main><LoadingPage /></main>}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<ArchiveHomePage />} />
            {/* Every browse kind renders the SAME `BrowsePage`, at its own
                path -- built from `BROWSE_KIND_PATHS` rather
                than four literal path strings so this table and
                `browseKindForPath`'s reverse lookup (which `BrowsePage`
                itself uses to fix its kind from the route) cannot drift
                apart. `BrowsePage` is the exact same component reference at
                all four paths, which matters beyond DRY: React Router
                reconciles the ONE matched route's `element` like any other
                subtree (see `SpeciesEntrySectionRoute`'s doc comment below
                for the general rule) -- same type at the same position
                (the `AppShell` `Outlet`'s one child slot) keeps the
                component instance, so navigating between kinds via
                `BrowseKindSelector` carries filter state across without any
                type-identity remount. `/species` doubles as the legacy
                `?kind=` redirect target (`BrowsePage`'s own effect) since
                it is the one path every pre-existing browse link used. */}
            <Route path={BROWSE_KIND_PATHS.species} element={<BrowsePage />} />
            <Route path="/species/:speciesRef" element={<SpeciesOverviewPage />} />
            <Route path="/species/:speciesRef/compare" element={<SpeciesComparePage />} />
            <Route path="/reactions/:reactionRef/compare" element={<ReactionComparePage />} />
            {/* Both the sectionless and `:section` routes render the SAME
                element type, `SpeciesEntrySectionRoute` -- this is not
                cosmetic. React Router matches a Route by *config entry*,
                and `<Routes>` reconciles the matched `element` like any
                other React subtree: same type at the same position keeps
                the component instance (and its state) across a navigation;
                a different type unmounts the old instance and mounts a
                fresh one. Before this fix, the sectionless route above
                rendered `<SpeciesEntryPage />` directly while the `:section`
                route below rendered the DIFFERENT `<SpeciesEntrySectionRoute
                />` wrapper -- so the very first tab click (which moves the
                URL from `/species-entries/:entryRef` to
                `/species-entries/:entryRef/:section`) forced a full
                unmount+remount of `SpeciesEntryPage`, throwing away
                `useSpeciesEntry`'s already-loaded state and refiring its
                three requests (entry, conformers, single-point energies)
                from scratch -- visible to the user as the whole page
                reloading, even though it never left the SPA. Every
                SUBSEQUENT tab click stays within the `:section` route (same
                element type both sides), so it never remounted -- matching
                the reported "first click reloads, later clicks don't".
                Sharing one element type here means neither route ever
                remounts `SpeciesEntryPage` on its own account again; a
                real re-fetch now only happens when `entryRef` itself
                changes. `dedupedFetch` (`api/requestCache.ts`,
                `hooks/useSpeciesEntry.ts`) is the second layer, covering
                the case that DOES still remount the page (browser
                Back/forward across an unrelated page in between). */}
            <Route path="/species-entries/:entryRef" element={<SpeciesEntrySectionRoute />} />
            {/* The `:section` param is kept as a real route param -- not
                flattened into literal per-tab routes -- because
                `SpeciesEntryPage` itself reads it via `useParams` to pick
                the active tab and to canonicalize the legacy `/calculations`
                alias to the default tab's own path (its own effect names
                that alias case by name). Flattening the param away would
                leave every literal-segment route with no `:section` to
                read, so the page could no longer tell `/sp` from `/thermo`
                from the default -- every tab would silently render Geometry
                regardless of the URL, the silent-Geometry-tab bug,
                just moved one level down instead of fixed.
                `SpeciesEntrySectionRoute` below is the gate for that bug
                actually asks for: an unrecognized segment (a stale link, a
                mistyped guess like `/single-point`) renders the not-found
                page instead of reaching `SpeciesEntryPage` at all, while a
                recognized section OR the `calculations` alias still reaches
                it so its own canonicalization effect can run. */}
            <Route path="/species-entries/:entryRef/:section" element={<SpeciesEntrySectionRoute />} />
            <Route path="/conformer-groups/:groupRef" element={<ConformerGroupPage />} />
            <Route path="/conformer-observations/:observationRef" element={<ConformerObservationPage />} />
            <Route path="/calculations/:calculationRef" element={<CalculationDetailPage />} />
            <Route path="/geometries/:geometryRef" element={<GeometryDetailPage />} />
            <Route path={BROWSE_KIND_PATHS.vdw} element={<BrowsePage />} />
            <Route path={BROWSE_KIND_PATHS.transition_state} element={<BrowsePage />} />
            <Route path="/transition-state-entries/:entryRef" element={<TransitionStateEntryPage />} />
            <Route path="/reaction-entries/:entryRef" element={<ReactionEntryPage />} />
            {/* The reaction browse: the SAME `BrowsePage` every
                other kind uses. */}
            <Route path={BROWSE_KIND_PATHS.reaction} element={<BrowsePage />} />
            <Route path="/reactions/:reactionRef" element={<ReactionOverviewPage />} />
            {/* The record page a `net_...` ref links to
                (`NetworkSection` on `ReactionEntryPage.tsx` links here). */}
            <Route path="/networks/:networkRef" element={<NetworkEntryPage />} />
            {/* The methods index, with three
                more routes below it: `/methods/:lotRef` is the real
                level-of-theory record page;
                `/methods/schemes/:ecsRef` and
                `/methods/frequency-scale-factors/:fsfRef` are the thin
                anchor pages for an energy-correction-scheme ref and a
                frequency-scale-factor ref. No ordering hazard between
                `/methods/:lotRef` and the two three-segment routes below
                it -- `/methods/schemes/ecs_…` has one more path segment
                than `/methods/:lotRef` can ever match, so React Router's
                ranked matching (specificity, not declaration order) sends
                it to the right route regardless of which is listed first;
                listed in this order only because it reads best next to
                the index above it. */}
            <Route path="/methods" element={<MethodsIndexPage />} />
            <Route path="/methods/schemes/:ecsRef" element={<CorrectionSchemePage />} />
            {/* The composite recipe a level of theory is bound to. */}
            <Route path="/methods/composite-schemes/:schemeRef" element={<CompositeSchemePage />} />
            <Route path="/methods/frequency-scale-factors/:fsfRef" element={<FrequencyScaleFactorPage />} />
            <Route path="/methods/method/:key" element={<MethodCataloguePage kind="method" />} />
            <Route path="/methods/basis/:key" element={<MethodCataloguePage kind="basis" />} />
            <Route path="/methods/:lotRef" element={<LevelOfTheoryPage />} />
            {/* Both render inside the same `AppShell` every public page
                does -- signing in/managing keys is an ordinary part of
                this site, not a separate admin shell. `LoginPage`
                gates nothing itself (it just redirects away once
                `useAuth()` reports signed-in); `AccountPage` is the one
                page that DOES require a session, and redirects
                to `/login` on its own when there isn't one -- see its own
                component for why that is not "gating an existing page"
                (it is a brand-new one). */}
            <Route path="/guide" element={<GuidePage />} />
            <Route path="/login" element={<LoginPage />} />
            <Route path="/account" element={<AccountPage />} />
            {/* Both are public: a requester has no account yet, and an invite link is how one gets a password. */}
            <Route path="/request-account" element={<RequestAccountPage />} />
            <Route path="/invite" element={<RedeemInvitePage />} />
            {/* Role-gated inside the page, not by the router: the component
                has to distinguish "still probing /auth/me", "signed out",
                "archive unreachable" and "signed in without the role", and a
                router-level guard collapses the last two into one redirect. */}
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/admin/account-requests" element={<AccountRequestsPage />} />
            <Route path="/admin/curator-queue" element={<CuratorQueuePage />} />
            <Route path="/admin/machine-review-inspection" element={<MachineReviewInspectionPage />} />
            <Route path="/admin/machine-review-jobs/:jobId" element={<MachineReviewJobPage />} />
            <Route path="/review-queue" element={<ReviewQueuePage />} />
            <Route path="*" element={<NotFoundPage />} />
          </Route>
        </Routes>
      </Suspense>
    </BrowserRouter>
    </AuthProvider>
  )
}

// Gate for the one route where "unrecognized" has two different answers.
// `calculations` is a legacy alias (listed in `LEGACY_ENTRY_SECTION_ALIASES`) that
// `SpeciesEntryPage` itself knows how to redirect to the default tab
// (see its own effect); every OTHER unrecognized segment -- a mistyped
// guess like `/single-point`, never a URL this app served -- would be a
// silent Geometry tab, so it gets the not-found page instead.
function SpeciesEntrySectionRoute() {
  const { section } = useParams<{ section?: string }>()
  if (section !== undefined && !isEntrySection(section) && !LEGACY_ENTRY_SECTION_ALIASES.has(section)) {
    return <NotFoundPage />
  }
  return <SpeciesEntryPage />
}

export default App

import { ChevronLeft } from 'lucide-react'
import { Link, NavLink, Outlet, useParams } from 'react-router-dom'
import { CaseSummaryStrip } from '@/components/CaseSummaryStrip'
import { SyntheticBanner } from '@/components/SyntheticBanner'
import { UserMenu } from '@/components/UserMenu'
import { Wordmark } from '@/components/Wordmark'
import { CaseContext } from '@/lib/caseContext'
import { humanise, istDateTime } from '@/lib/format'
import { useCases, useDocuments } from '@/lib/queries'
import { CASE_STEPS, CASE_TABS } from './tabs'

function TabLink({ path, label }: { path: string; label: string }) {
  return (
    <NavLink
      to={path}
      className={({ isActive }) =>
        `relative whitespace-nowrap px-2.5 pt-1.5 pb-2.5 text-[13px] transition-colors ${
          isActive
            ? 'font-medium text-white after:absolute after:inset-x-2.5 after:bottom-0 after:h-0.5 after:bg-saffron'
            : 'text-white/70 hover:text-white'
        }`
      }
    >
      {label}
    </NavLink>
  )
}

export function CaseLayout() {
  const { slug = '' } = useParams()
  const cases = useCases()
  const kase = cases.data?.find((c) => c.slug === slug) ?? null
  const docs = useDocuments(kase?.id ?? 0)
  const synthetic = kase !== null && (docs.data ?? []).some((d) => d.is_synthetic)

  if (cases.isLoading) return <p className="p-8 text-sm text-slate">Loading case…</p>
  if (cases.isError)
    return (
      <p role="alert" className="p-8 text-sm text-vermilion">
        The case could not be loaded: {(cases.error as Error).message}
      </p>
    )
  if (!kase)
    return (
      <div className="p-8 text-sm">
        <p className="text-ink">There is no case called “{slug}”.</p>
        <Link to="/cases" className="mt-2 inline-block text-brand underline">
          Back to all cases
        </Link>
      </div>
    )

  return (
    <CaseContext.Provider value={kase}>
      <div className="flex h-svh flex-col bg-mist">
        <header className="bg-brand text-white">
          <div className="flex items-center gap-5 px-5 pt-3 pb-2">
            <Link
              to="/cases"
              className="flex items-center gap-1 rounded-sm text-sage hover:text-white"
              aria-label="All cases"
            >
              <ChevronLeft className="size-4" />
              <Wordmark />
            </Link>
            <span aria-hidden className="h-8 w-px bg-white/20" />
            <div className="min-w-0 flex-1">
              <h1 className="truncate font-heading text-[1.25rem] leading-tight">{kase.issuer_name}</h1>
              <p className="text-xs text-sage">
                {kase.issue_profile === 'sme' ? 'SME' : 'Mainboard'} IPO ·{' '}
                {humanise(kase.lifecycle_stage).toLowerCase()} · as of {istDateTime(kase.as_of)}
              </p>
            </div>
            <div className="hidden text-right text-xs leading-tight sm:block">
              <p className="text-sage">Latest version</p>
              <p className="figure text-sm text-white" data-testid="latest-version">
                {kase.latest_version === null
                  ? 'None yet'
                  : `v${kase.latest_version} · ${humanise(kase.latest_state ?? 'draft')}`}
              </p>
            </div>
            <UserMenu />
          </div>
          <nav aria-label="Case sections" className="flex items-end gap-1 overflow-x-auto px-3">
            {CASE_TABS.filter((t) => t.step === 0).map((t) => (
              <TabLink key={t.path} path={t.path} label={t.label} />
            ))}
            {CASE_STEPS.map((s) => (
              <div key={s.step} className="flex items-end border-l border-white/15 pl-2" role="group" aria-label={`Step ${s.step}: ${s.label}`}>
                <span aria-hidden className="mb-2.5 mr-1 inline-flex size-4 items-center justify-center rounded-full bg-white/15 text-[10px] text-white">
                  {s.step}
                </span>
                {CASE_TABS.filter((t) => t.step === s.step).map((t) => (
                  <TabLink key={t.path} path={t.path} label={t.label} />
                ))}
              </div>
            ))}
          </nav>
        </header>
        <CaseSummaryStrip kase={kase} />
        {synthetic && <SyntheticBanner detail="this case uses synthetic policy and exposure data" />}
        <main className="min-h-0 flex-1 overflow-auto bg-mist">
          {/* Keyed by case, so no page state (a what-if result, a selection) survives a switch. */}
          <Outlet key={slug} />
        </main>
      </div>
    </CaseContext.Provider>
  )
}

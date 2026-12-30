import { Link } from 'react-router-dom'
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { MaskedValue, isMasked } from '@/components/MaskedValue'
import { StatusBadge } from '@/components/StatusBadge'
import { ApiError } from '@/lib/api'
import { useAuth } from '@/lib/auth'
import { downloadOutputFile } from '@/lib/download'
import { withUnit } from '@/lib/format'
import { latestVersion, useOutputs, usePolicy } from '@/lib/queries'
import type { CaseListItem, PolicyReport, Unit } from '@/lib/types'

/** The conclusion in plain words, with what it asks of the reader. */
const VERDICT: Record<string, { label: string; help: string }> = {
  CLEAR: { label: 'Within policy', help: 'Every applicable policy test passes at the proposed application.' },
  BREACH: { label: 'Policy breach', help: 'At least one policy test fails at the proposed application.' },
  BLOCKED: {
    label: 'Blocked',
    help: 'A test needs a person, or an open item stops a conclusion. See the reasons on Policy & sizing.',
  },
}

const COUNT_ORDER: Array<[string, string]> = [
  ['PASS', 'pass'],
  ['CONDITIONAL', 'conditional'],
  ['MANUAL_REVIEW', 'review'],
  ['FAIL', 'fail'],
]

/** "14 pass · 1 conditional · 0 fail": a tally of the statuses the server returned. */
function ruleTally(report: PolicyReport): string {
  const n: Record<string, number> = {}
  for (const r of report.results) n[r.status] = (n[r.status] ?? 0) + 1
  return COUNT_ORDER.filter(([k]) => n[k] || k === 'FAIL')
    .map(([k, word]) => `${n[k] ?? 0} ${word}`)
    .join(' · ')
}

/** A metric that could not be computed is stored as "Not available – <reasons>", and those
 * reasons can name raw field ids. The note shows the same condition as "Not disclosed in RHP",
 * so the strip uses that wording and does not add a currency unit around a sentence. */
const UNAVAILABLE = /^(Not available|Blocked)\b/

function Figure({ label, value, unit }: { label: string; value: string | null | undefined; unit: Unit }) {
  const unavailable = value != null && UNAVAILABLE.test(value.trim())
  return (
    <div className="min-w-0">
      <dt className="text-[11px] tracking-wide text-slate uppercase">{label}</dt>
      <dd className="figure mt-0.5 text-[15px] font-medium text-ink">
        {value == null ? '—' : isMasked(value) ? <MaskedValue /> : unavailable ? 'Not disclosed in RHP' : withUnit(value, unit)}
      </dd>
    </div>
  )
}

/** The case at a glance, above every tab: issuer and issue type, the policy verdict, the
 * proposal's size and expected allotment, the rule tally, and the next action. Every figure is
 * a server display string; the strip only counts statuses. */
export function CaseSummaryStrip({ kase }: { kase: CaseListItem }) {
  const policy = usePolicy(kase.slug)
  const outputs = useOutputs(kase.slug)
  const { can } = useAuth()
  const [error, setError] = useState<string | null>(null)
  const p = policy.data
  const latest = latestVersion(outputs.data)
  const notePdf = latest?.files.find((f) => /^IC_Note_v\d+\.pdf$/.test(f)) ?? null
  const noAnalysis = policy.error instanceof ApiError && policy.error.status === 404
  const m = p?.sizing?.metrics ?? {}
  const verdict = p ? (VERDICT[p.conclusion] ?? { label: p.conclusion, help: '' }) : null

  return (
    <section
      aria-label="Case summary"
      className="border-b border-hairline bg-white px-5 py-3"
    >
      <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
        <div className="min-w-0">
          <p className="text-[11px] tracking-wide text-slate uppercase">Issue</p>
          <p className="mt-0.5 flex items-center gap-2 text-[15px] font-medium text-ink">
            {kase.issue_profile === 'sme' ? 'SME IPO' : 'Mainboard IPO'}
          </p>
        </div>
        <div className="min-w-0" title={verdict?.help}>
          <p className="text-[11px] tracking-wide text-slate uppercase">Policy verdict</p>
          <div className="mt-0.5 flex items-center gap-2" data-testid="verdict">
            {verdict && p ? (
              <>
                <StatusBadge status={p.conclusion} label={verdict.label} />
                {p.provisional && <span className="text-xs text-amber">rules not signed off</span>}
              </>
            ) : (
              <span className="text-sm text-slate">{noAnalysis ? 'Not analysed yet' : '—'}</span>
            )}
          </div>
        </div>
        {p && (
          <dl className="flex flex-wrap items-start gap-x-8 gap-y-3">
            <Figure label="Proposed application" value={m.application_amount?.display ?? p.bid_amount} unit="INR_crore" />
            <Figure label="Expected allotment" value={m.expected_allotment_amount?.display} unit="INR_crore" />
            <Figure label="Bank holding after allotment" value={m.bank_holding_pct?.display} unit="percent" />
            <div className="min-w-0">
              <dt className="text-[11px] tracking-wide text-slate uppercase">Policy tests</dt>
              <dd className="figure mt-0.5 text-[13px] text-ink" data-testid="rule-tally">
                {ruleTally(p)}
              </dd>
            </div>
          </dl>
        )}
        <div className="ml-auto flex items-center gap-2">
          {notePdf && latest && (
            <Button
              type="button"
              variant="cta"
              size="sm"
              onClick={() => {
                setError(null)
                downloadOutputFile(kase.slug, latest.version, notePdf).catch((e: Error) => setError(e.message))
              }}
            >
              Download IC note (v{latest.version})
            </Button>
          )}
          {can('run') && (
            <Button asChild variant="outline" size="sm">
              <Link to={`/cases/${encodeURIComponent(kase.slug)}/outputs`}>Regenerate</Link>
            </Button>
          )}
        </div>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-xs text-vermilion">
          The note could not be downloaded: {error}
        </p>
      )}
    </section>
  )
}

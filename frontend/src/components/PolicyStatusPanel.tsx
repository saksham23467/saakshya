import { MaskedValue, isMasked } from '@/components/MaskedValue'
import { useCase } from '@/lib/caseContext'
import { usePolicyStatus } from '@/lib/queries'
import type { PolicyStatusWord } from '@/lib/types'

const TONE: Record<PolicyStatusWord, string> = {
  PASS: 'bg-jade',
  FAIL: 'bg-vermilion',
  CONDITIONAL: 'bg-amber',
  MANUAL_REVIEW: 'bg-amber',
}

const WORDS: Record<PolicyStatusWord, string> = {
  PASS: 'Pass',
  FAIL: 'Fail',
  CONDITIONAL: 'Conditional',
  MANUAL_REVIEW: 'Manual review',
}

export function PolicyStatusPill({ status }: { status: PolicyStatusWord }) {
  return (
    <span className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-medium text-white ${TONE[status] ?? 'bg-slate'}`}>
      {WORDS[status] ?? status}
    </span>
  )
}

function Cell({ value }: { value: string | null }) {
  if (isMasked(value)) return <MaskedValue />
  return <>{value ?? '—'}</>
}

/** Overall policy status, the status once manual-review items are cleared, and every rule
 * with its clause, threshold and actual value. */
export function PolicyStatusPanel() {
  const { slug } = useCase()
  const q = usePolicyStatus(slug)
  if (q.isLoading) return <p className="text-sm text-slate">Loading the policy status…</p>
  if (q.isError || !q.data)
    return (
      <p role="alert" className="text-sm text-vermilion">
        The policy status could not be loaded{q.error ? `: ${(q.error as Error).message}` : ''}
      </p>
    )
  const d = q.data
  return (
    <section aria-label="Policy status" className="grid gap-3 rounded-xl bg-white p-5 shadow-card">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <div className="flex items-center gap-2">
          <span className="text-xs tracking-wide text-slate uppercase">Overall</span>
          <span data-testid="policy-overall">
            <PolicyStatusPill status={d.overall} />
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-xs tracking-wide text-slate uppercase">If unblocked</span>
          <span data-testid="policy-if-unblocked">
            <PolicyStatusPill status={d.if_unblocked} />
          </span>
        </div>
        <span className="text-xs text-slate">
          Engine conclusion: {d.engine_conclusion} · {d.counts.PASS} pass · {d.counts.FAIL} fail ·{' '}
          {d.counts.CONDITIONAL} conditional · {d.counts.MANUAL_REVIEW} manual review
        </span>
      </div>
      {d.manual_review_rules.length > 0 && (
        <p className="text-xs text-slate">
          “If unblocked” is the overall status once a reviewer clears {d.manual_review_rules.join(', ')}
          {d.open_hard_blocks.length > 0 && ' and the open hard-block exceptions'}. Until then the overall
          status stays Manual review.
        </p>
      )}
      {d.open_hard_blocks.length > 0 && (
        <p className="text-xs text-slate">{d.open_hard_blocks.length} open hard-block exception(s).</p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]" aria-label="Policy rules">
          <thead className="text-left text-xs text-slate">
            <tr>
              <th className="px-2 py-1 font-medium">Rule</th>
              <th className="px-2 py-1 font-medium">Clause</th>
              <th className="px-2 py-1 font-medium">Threshold</th>
              <th className="px-2 py-1 font-medium">Actual</th>
              <th className="px-2 py-1 font-medium">Status</th>
            </tr>
          </thead>
          <tbody>
            {d.rules.map((r) => (
              <tr key={r.rule_id} className="border-t border-border align-top">
                <td className="px-2 py-1.5">
                  <span className="font-mono text-[11px] text-slate">{r.rule_id}</span>
                  <br />
                  {r.title}
                </td>
                <td className="px-2 py-1.5 text-xs" title={r.clause_text ?? undefined}>
                  {r.clause ?? '—'}
                </td>
                <td className="px-2 py-1.5 font-mono text-[12px]">
                  {r.comparator} <Cell value={r.threshold} />
                </td>
                <td className="px-2 py-1.5 font-mono text-[12px]">
                  <Cell value={r.actual} />
                </td>
                <td className="px-2 py-1.5">
                  <PolicyStatusPill status={r.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

import { useState } from 'react'
import type { FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { Textarea } from '@/components/ui/textarea'
import { useAuth } from '@/lib/auth'
import { useCase } from '@/lib/caseContext'
import { istDateTime } from '@/lib/format'
import { useDocuments, useReviewOverride, useReviewOverrides, useReviewRevert } from '@/lib/queries'
import type { Scale } from '@/lib/types'

const err = (e: unknown) => (e instanceof Error ? e.message : String(e))

/** Override a field with reviewer name and reason, or revert an override. Each action is
 * audited, recalculates metrics and policy, and renders a new output version. */
export function ReviewVersionsPanel() {
  const kase = useCase()
  const { slug } = kase
  const { user, can } = useAuth()
  const docs = useDocuments(kase.id)
  const log = useReviewOverrides(slug)
  const override = useReviewOverride(slug)
  const revert = useReviewRevert(slug)
  const [field, setField] = useState('')
  const [period, setPeriod] = useState('')
  const [value, setValue] = useState('')
  const [scale, setScale] = useState<Scale>('none')
  const [docId, setDocId] = useState('')
  const [page, setPage] = useState('')
  const [quote, setQuote] = useState('')
  const [reviewer, setReviewer] = useState(user?.username ?? '')
  const [reason, setReason] = useState('')
  const [revertReason, setRevertReason] = useState<Record<number, string>>({})

  if (!can('review')) return null

  function submit(e: FormEvent) {
    e.preventDefault()
    override.mutate({
      field_id: field.trim(),
      period: period.trim() || null,
      action: 'correct',
      value: value.trim(),
      scale,
      document_id: Number(docId),
      page_no: Number(page),
      quote: quote.trim(),
      reviewer: reviewer.trim(),
      reason: reason.trim(),
    })
  }

  const ready =
    field.trim() && value.trim() && docId && page && quote.trim() && reviewer.trim() && reason.trim()

  return (
    <section aria-label="Reviewer override and revert" className="grid gap-4 rounded-xl bg-white p-5 shadow-card">
      <div>
        <h3 className="font-heading text-[1.1rem] text-ink">Reviewer override &amp; revert</h3>
        <p className="text-sm text-slate">
          An override or revert needs your name and a reason. It is written to the audit log, metrics
          and policy are recalculated, and a new version is rendered. Earlier versions are kept.
        </p>
      </div>
      <form onSubmit={submit} className="grid gap-3 md:grid-cols-4" aria-label="Override a field">
        <div className="grid gap-1">
          <Label htmlFor="rv-field" className="text-xs text-slate">Field id</Label>
          <Input id="rv-field" value={field} onChange={(e) => setField(e.target.value)} placeholder="financial.pat" />
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-period" className="text-xs text-slate">Period (blank if none)</Label>
          <Input id="rv-period" value={period} onChange={(e) => setPeriod(e.target.value)} placeholder="FY2026" />
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-value" className="text-xs text-slate">New value</Label>
          <Input id="rv-value" value={value} onChange={(e) => setValue(e.target.value)} />
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-scale" className="text-xs text-slate">Scale in the quote</Label>
          <NativeSelect id="rv-scale" size="sm" value={scale} onChange={(e) => setScale(e.target.value as Scale)}>
            {(['none', 'thousand', 'lakh', 'million', 'crore'] as Scale[]).map((s) => (
              <NativeSelectOption key={s} value={s}>{s}</NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-doc" className="text-xs text-slate">Source document</Label>
          <NativeSelect id="rv-doc" size="sm" value={docId} onChange={(e) => setDocId(e.target.value)}>
            <NativeSelectOption value="">Choose…</NativeSelectOption>
            {(docs.data ?? []).map((d) => (
              <NativeSelectOption key={d.id} value={String(d.id)}>{d.file_name}</NativeSelectOption>
            ))}
          </NativeSelect>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-page" className="text-xs text-slate">Page</Label>
          <Input id="rv-page" inputMode="numeric" value={page} onChange={(e) => setPage(e.target.value)} />
        </div>
        <div className="grid gap-1 md:col-span-2">
          <Label htmlFor="rv-quote" className="text-xs text-slate">Exact quote on that page</Label>
          <Input id="rv-quote" value={quote} onChange={(e) => setQuote(e.target.value)} />
        </div>
        <div className="grid gap-1">
          <Label htmlFor="rv-reviewer" className="text-xs text-slate">Reviewer name</Label>
          <Input id="rv-reviewer" value={reviewer} onChange={(e) => setReviewer(e.target.value)} />
        </div>
        <div className="grid gap-1 md:col-span-3">
          <Label htmlFor="rv-reason" className="text-xs text-slate">Reason</Label>
          <Textarea id="rv-reason" rows={1} value={reason} onChange={(e) => setReason(e.target.value)} />
        </div>
        <div className="md:col-span-4">
          <Button type="submit" disabled={!ready || override.isPending}>
            {override.isPending ? 'Recalculating…' : 'Override, recalculate & new version'}
          </Button>
        </div>
        {override.isError && (
          <p role="alert" className="text-sm text-vermilion md:col-span-4">{err(override.error)}</p>
        )}
        {override.isSuccess && (
          <p role="status" className="text-sm text-jade md:col-span-4">
            Override #{override.data.override_id} saved; v{override.data.version} rendered from analysis{' '}
            {override.data.analysis_id}. Compare it below.
          </p>
        )}
      </form>

      <div className="overflow-x-auto">
        <table className="w-full text-[13px]" aria-label="Overrides">
          <thead className="text-left text-xs text-slate">
            <tr>
              <th className="px-2 py-1 font-medium">#</th>
              <th className="px-2 py-1 font-medium">Field</th>
              <th className="px-2 py-1 font-medium">Action</th>
              <th className="px-2 py-1 font-medium">Value</th>
              <th className="px-2 py-1 font-medium">Reviewer</th>
              <th className="px-2 py-1 font-medium">Reason</th>
              <th className="px-2 py-1 font-medium">State</th>
              <th className="px-2 py-1 font-medium">Revert</th>
            </tr>
          </thead>
          <tbody>
            {(log.data ?? []).map((o) => (
              <tr key={o.id} className="border-t border-border align-top">
                <td className="px-2 py-1.5">{o.id}</td>
                <td className="px-2 py-1.5 font-mono text-[12px]">{o.field_id}{o.period ? `@${o.period}` : ''}</td>
                <td className="px-2 py-1.5">{o.action}</td>
                <td className="px-2 py-1.5">{o.replaced_value ?? '—'} → {o.value ?? '—'}</td>
                <td className="px-2 py-1.5">{o.actor}<br /><span className="text-xs text-slate">{istDateTime(o.created_at)}</span></td>
                <td className="px-2 py-1.5">{o.reason}</td>
                <td className="px-2 py-1.5">
                  {o.reverted ? `reverted by ${o.reverted_by}` : o.in_force ? 'in force' : 'superseded'}
                </td>
                <td className="px-2 py-1.5">
                  {o.in_force && (
                    <div className="flex items-center gap-1">
                      <Input
                        aria-label={`Reason to revert override ${o.id}`}
                        className="h-7 w-40"
                        value={revertReason[o.id] ?? ''}
                        onChange={(e) => setRevertReason({ ...revertReason, [o.id]: e.target.value })}
                      />
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={!(revertReason[o.id] ?? '').trim() || revert.isPending}
                        onClick={() =>
                          revert.mutate({
                            override_id: o.id,
                            reviewer: user?.username ?? '',
                            reason: (revertReason[o.id] ?? '').trim(),
                          })
                        }
                      >
                        Revert
                      </Button>
                    </div>
                  )}
                </td>
              </tr>
            ))}
            {(log.data ?? []).length === 0 && (
              <tr><td colSpan={8} className="px-2 py-2 text-slate">No overrides yet.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {revert.isError && <p role="alert" className="text-sm text-vermilion">{err(revert.error)}</p>}
      {revert.isSuccess && (
        <p role="status" className="text-sm text-jade">
          Override #{revert.data.reverted_override_id} reverted; v{revert.data.version} rendered.
        </p>
      )}
    </section>
  )
}

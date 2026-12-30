import { ChevronDown, ChevronRight, ShieldAlert, ShieldCheck } from 'lucide-react'
import { Fragment, useState } from 'react'
import { FileDownload } from '@/components/FileDownload'
import { Button } from '@/components/ui/button'
import { useCase } from '@/lib/caseContext'
import { istDateTime } from '@/lib/format'
import { latestVersion, useAudit, useAuditVerify, useOutputs, useTamperTest } from '@/lib/queries'
import type { AuditEvent, AuditVerify, ChainBreak } from '@/lib/types'

const PAGE = 50

function Json({ title, value }: { title: string; value: unknown }) {
  return (
    <div className="min-w-0">
      <p className="text-xs font-medium text-slate">{title}</p>
      <pre className="mt-1 max-h-64 overflow-auto rounded-sm bg-white p-2 font-mono text-[11px] leading-4 text-ink ring-1 ring-border">
        {value === null || value === undefined ? '—' : JSON.stringify(value, null, 2)}
      </pre>
    </div>
  )
}

function EventRow({ e }: { e: AuditEvent }) {
  const [open, setOpen] = useState(false)
  return (
    <Fragment>
      <tr className="border-t border-border align-top">
        <td className="px-2 py-1.5">
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            aria-label={`${open ? 'Hide' : 'Show'} details of event ${e.id}`}
            className="rounded-sm p-0.5 text-slate hover:text-ink"
          >
            {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </button>
        </td>
        <td className="px-2 py-1.5 text-slate">#{e.id}</td>
        <td className="px-2 py-1.5 whitespace-nowrap">{istDateTime(e.ts)}</td>
        <td className="px-2 py-1.5">{e.actor}</td>
        <td className="px-2 py-1.5 font-mono text-[12px]">{e.action}</td>
        <td className="px-2 py-1.5 break-all">
          <span className="text-slate">{e.entity_type}</span> {e.entity_id}
        </td>
        <td className="px-2 py-1.5">{e.reason ?? <span className="text-slate">—</span>}</td>
      </tr>
      {open && (
        <tr className="bg-mist/60">
          <td />
          <td colSpan={6} className="px-2 py-2">
            <div className="grid grid-cols-2 gap-3">
              <Json title="Before" value={e.before} />
              <Json title="After" value={e.after} />
            </div>
            <p className="mt-2 break-all font-mono text-[10px] text-slate">
              prev {e.prev_hash} · hash {e.hash}
            </p>
          </td>
        </tr>
      )}
    </Fragment>
  )
}


function idRange(ids: number[]): string {
  if (ids.length === 0) return ''
  return ids.length === 1 ? `#${ids[0]}` : `#${ids[0]}–#${ids[ids.length - 1]}`
}

const BREAK_WORDS: Record<ChainBreak['kind'], string> = {
  missing_predecessor: 'events before it were removed',
  altered: 'its content was altered',
  unlinked: 'its link and its content are both wrong',
}

function BreakList({ breaks }: { breaks: ChainBreak[] }) {
  if (breaks.length === 0) return null
  return (
    <ul className="grid gap-1 text-left text-xs" aria-label="Chain breaks">
      {breaks.map((b) => (
        <li key={b.event_id} className="rounded-md bg-mist/70 px-2 py-1 text-ink">
          Event #{b.event_id} <span className="font-mono">{b.action}</span>: {BREAK_WORDS[b.kind]}
          {b.missing_ids.length > 0 && <> (missing {idRange(b.missing_ids)})</>}
          {b.kind !== 'missing_predecessor' ? (
            <span className="ml-1 text-vermilion">· tampering: an altered event is never excused</span>
          ) : b.covered_by !== null ? (
            <span className="ml-1 text-jade">· documented by re-anchor #{b.covered_by}</span>
          ) : (
            <span className="ml-1 text-vermilion">· not documented</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function VerifyResult({ v }: { v: AuditVerify }) {
  const reanchored = v.ok && v.status === 'reanchored'
  const tone = !v.ok ? 'bg-vermilion' : reanchored ? 'bg-amber' : 'bg-jade'
  return (
    <div className="grid justify-items-end gap-2">
      <p
        role="status"
        className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 font-heading text-[1.05rem] text-white shadow-card ${tone}`}
      >
        {v.ok
          ? reanchored
            ? `Chain OK (re-anchored) — ${v.checked} events checked`
            : `Chain OK — ${v.checked} events checked`
          : `Broken at event #${v.first_bad_event_id}`}
      </p>
      {v.head_hash && (
        <p className="break-all font-mono text-[10px] text-slate">
          {v.total ?? v.checked} events in the global chain · head {v.head_hash}
        </p>
      )}
      {v.breaks && v.breaks.length > 0 && <BreakList breaks={v.breaks} />}
      {v.reanchors && v.reanchors.length > 0 && (
        <ul className="grid gap-1 text-left text-xs text-slate" aria-label="Re-anchors">
          {v.reanchors.map((r) => (
            <li key={r.event_id}>
              Re-anchor #{r.event_id} by {r.actor}: covers event(s) {r.covers.map((c) => `#${c}`).join(', ')}
              {!r.valid && <span className="text-vermilion"> · invalid: {r.problem}</span>}
              {r.reason && <> · “{r.reason}”</>}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function TamperPanel() {
  const { slug } = useCase()
  const tamper = useTamperTest(slug)
  const t = tamper.data
  return (
    <section aria-label="Tamper test" className="rounded-xl bg-white p-5 shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="font-heading text-[1.1rem] text-ink">Tamper test</h3>
          <p className="text-sm text-slate">
            Copies the database to a scratch file, edits one event’s reason there, and verifies the
            copy. The real audit log is only read.
          </p>
        </div>
        <Button type="button" variant="outline" onClick={() => tamper.mutate()} disabled={tamper.isPending}>
          <ShieldAlert aria-hidden="true" />
          {tamper.isPending ? 'Testing…' : 'Tamper test'}
        </Button>
      </div>
      {tamper.isError && (
        <p role="alert" className="mt-2 text-sm text-vermilion">
          {(tamper.error as Error).message}
        </p>
      )}
      {t && (
        <div className="mt-3 grid gap-2 text-sm" data-testid="tamper-result">
          <p className={t.tamper_found_at_event_id === t.target_event_id ? 'text-jade' : 'text-vermilion'}>
            Edited event #{t.target_event_id} in the scratch copy (reason{' '}
            {t.edit.before === null ? 'empty' : `“${t.edit.before}”`} → “{t.edit.after}”).{' '}
            {t.tamper_found_at_event_id !== null
              ? `Detected at event #${t.tamper_found_at_event_id}.`
              : 'Not detected.'}
          </p>
          <BreakList breaks={t.scratch_after.breaks ?? []} />
          <p className="text-xs text-slate">
            Real audit log {t.live_unchanged ? 'unchanged' : 'CHANGED'} · scratch copy deleted after the test.
          </p>
        </div>
      )}
    </section>
  )
}

export function AuditPage() {
  const { slug } = useCase()
  const [offset, setOffset] = useState(0)
  const events = useAudit(slug, offset, PAGE)
  const verify = useAuditVerify(slug)
  const outputs = useOutputs(slug)
  const latest = latestVersion(outputs.data)
  const exports = latest ? latest.files.filter((f) => /^Audit_v\d+\.(csv|json)$/.test(f)) : []
  const rows = events.data ?? []

  return (
    <div className="mx-auto grid max-w-7xl gap-5 p-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="font-heading text-[1.35rem] text-ink">Audit trail</h2>
          <p className="text-sm text-slate">
            Every state change, hash-chained. Each event’s hash covers the one before it.
          </p>
        </div>
        <div className="grid justify-items-end gap-2">
          <Button type="button" onClick={() => verify.mutate()} disabled={verify.isPending}>
            <ShieldCheck aria-hidden="true" />
            Verify chain
          </Button>
          {verify.data && <VerifyResult v={verify.data} />}
          {verify.isError && (
            <p role="alert" className="text-sm text-vermilion">
              {(verify.error as Error).message}
            </p>
          )}
        </div>
      </div>
      <TamperPanel />
      {latest && exports.length > 0 && (
        <div className="flex items-center gap-2 text-sm">
          <span className="text-slate">Exports of v{latest.version}:</span>
          <FileDownload version={latest.version} names={exports} />
        </div>
      )}
      {events.isError ? (
        <p role="alert" className="text-sm text-vermilion">
          The audit log could not be loaded: {(events.error as Error).message}
        </p>
      ) : events.isLoading ? (
        <p className="text-sm text-slate">Loading the audit log…</p>
      ) : (
        <div className="rounded-xl bg-white p-2 shadow-card">
        <table className="w-full table-fixed text-[13px]">
          <thead className="text-left text-xs text-slate">
            <tr>
              <th className="w-8" />
              <th className="w-14 px-2 py-1.5 font-medium">#</th>
              <th className="w-44 px-2 py-1.5 font-medium">Time (IST)</th>
              <th className="w-36 px-2 py-1.5 font-medium">Actor</th>
              <th className="w-48 px-2 py-1.5 font-medium">Action</th>
              <th className="px-2 py-1.5 font-medium">Entity</th>
              <th className="px-2 py-1.5 font-medium">Reason</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <EventRow key={e.id} e={e} />
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={7} className="px-2 py-3 text-slate">
                  No events on this page.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </div>
      )}
      <div className="flex items-center gap-2">
        <Button type="button" variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
          Previous
        </Button>
        <Button type="button" variant="outline" size="sm" disabled={rows.length < PAGE} onClick={() => setOffset(offset + PAGE)}>
          Next
        </Button>
        <span className="text-xs text-slate">
          {rows.length > 0 ? `Events #${rows[0].id}–#${rows[rows.length - 1].id}` : ''}
        </span>
      </div>
    </div>
  )
}

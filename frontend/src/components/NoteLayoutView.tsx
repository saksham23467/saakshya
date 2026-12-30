import { FileSpreadsheet, Info } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { MaskedValue, isMasked } from '@/components/MaskedValue'
import type {
  NoteLayout,
  NoteLayoutCell,
  NoteLayoutRow,
  NoteLayoutSection,
  NoteLayoutSource,
  NoteLayoutTable,
  NoteLayoutTile,
} from '@/lib/types'

/** The source a clicked citation opens: a document page, plus the fact whose highlight to draw. */
export interface SourceTarget {
  documentId: number
  pageNo: number
  label: string
  fieldId: string | null
  period: string | null
}

/** "field:financial.pat@FY2026" → { fieldId, period }. */
export function parseFactRef(ref: string | null): { fieldId: string; period: string | null } | null {
  if (!ref || !ref.startsWith('field:')) return null
  const body = ref.slice('field:'.length)
  const at = body.indexOf('@')
  return at < 0 ? { fieldId: body, period: null } : { fieldId: body.slice(0, at), period: body.slice(at + 1) }
}

const TAG_LABEL: Record<string, string> = {
  EXTRACTED: 'Extracted from a filing',
  CALCULATED: 'Calculated by Saakshya',
  AI_NARRATIVE: 'AI-written commentary',
  TEMPLATE: 'Template text',
  IC: 'For the committee',
  EXCEPTION: 'Exception',
}

const TAG_DOT: Record<string, string> = {
  EXTRACTED: 'bg-extracted',
  CALCULATED: 'bg-calculated',
  AI_NARRATIVE: 'bg-narrative',
  TEMPLATE: 'bg-slate',
  IC: 'bg-slate',
  EXCEPTION: 'bg-amber',
}

/** Pairs each citation with its [document, page] ref by index, as the line view does. */
function sourceCitations(src: NoteLayoutSource): Array<{ text: string; ref: [number, number] | null }> {
  const parallel = src.refs.length === src.citations.length
  return src.citations.map((text, i) => ({ text, ref: parallel ? (src.refs[i] ?? null) : null }))
}

function ReviewDot({ reviews = [] }: { reviews?: string[] }) {
  const label = reviews.length ? `Under review: ${reviews.join(', ')}` : 'Under review'
  return (
    <span
      className="ml-1.5 inline-block size-2 shrink-0 rounded-full bg-amber align-middle ring-2 ring-amber/20"
      title={label}
      aria-label={label}
      role="img"
      data-testid="review-dot"
    />
  )
}

/** A small, quiet provenance chip for one row. Opens a popover with the type and sources. */
function SourceChip({
  row,
  slug,
  onOpen,
}: {
  row: NoteLayoutRow
  slug: string
  onOpen: (s: SourceTarget) => void
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!open) return
    const onDoc = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDoc)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])
  const tags = [...new Set(row.sources.map((s) => s.tag))]
  const primary = tags[0] ?? (row.kind === 'narrative' ? 'AI_NARRATIVE' : 'EXTRACTED')
  const summary = row.sources
    .flatMap((s) => [`${TAG_LABEL[s.tag] ?? s.tag}`, ...s.citations])
    .join(' · ')
  return (
    <span ref={box} className="relative inline-flex" data-testid="source-chip">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`Source: ${summary || TAG_LABEL[primary] || primary}`}
        title={summary || TAG_LABEL[primary] || primary}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex size-5 items-center justify-center rounded-full text-slate/70 ring-1 ring-hairline hover:bg-brand-tint hover:text-brand"
      >
        <span className={`size-1.5 rounded-full ${TAG_DOT[primary] ?? 'bg-slate'}`} aria-hidden />
      </button>
      {open && (
        <span
          role="dialog"
          aria-label="Source details"
          className="absolute top-6 right-0 z-20 block w-72 rounded-lg bg-white p-3 text-left font-sans text-[12px] leading-5 text-ink shadow-lg ring-1 ring-hairline"
        >
          {row.sources.length === 0 && <span className="block text-slate">Derived for this note from the verified figures.</span>}
          {row.sources.map((s, i) => {
            const fact = parseFactRef(s.fact_ref)
            return (
              <span key={i} className="block [&+&]:mt-2 [&+&]:border-t [&+&]:border-hairline [&+&]:pt-2">
                <span className="flex items-center gap-1.5 font-medium">
                  <span className={`size-1.5 rounded-full ${TAG_DOT[s.tag] ?? 'bg-slate'}`} aria-hidden />
                  {TAG_LABEL[s.tag] ?? s.tag}
                  {s.review && <span className="ml-auto text-[11px] font-medium text-amber">Under review</span>}
                </span>
                {s.label && <span className="block text-slate">{s.label}</span>}
                {s.citations.length > 0 && (
                  <span className="mt-1 flex flex-wrap gap-1">
                    {sourceCitations(s).map(({ text, ref }, j) =>
                      ref ? (
                        <button
                          key={`${text}-${j}`}
                          type="button"
                          className="rounded-full bg-brand-tint px-2 py-px text-[11px] text-brand hover:bg-saffron/20"
                          onClick={() => {
                            setOpen(false)
                            onOpen({
                              documentId: ref[0],
                              pageNo: ref[1],
                              label: text,
                              fieldId: fact?.fieldId ?? null,
                              period: fact?.period ?? null,
                            })
                          }}
                        >
                          {text}
                        </button>
                      ) : (
                        <span key={`${text}-${j}`} className="rounded-full bg-mist px-2 py-px text-[11px] text-slate">
                          {text}
                        </span>
                      ),
                    )}
                  </span>
                )}
                {fact && (
                  <Link
                    className="mt-1 inline-block text-[11px] text-brand underline"
                    to={`/cases/${encodeURIComponent(slug)}/fields?field=${encodeURIComponent(fact.fieldId)}${
                      fact.period ? `&period=${encodeURIComponent(fact.period)}` : ''
                    }`}
                  >
                    Open in Fields
                  </Link>
                )}
                {s.fact_ref?.startsWith('metric:') && (
                  <Link
                    className="mt-1 inline-block text-[11px] text-brand underline"
                    to={`/cases/${encodeURIComponent(slug)}/metrics`}
                  >
                    Open in Calculations
                  </Link>
                )}
              </span>
            )
          })}
        </span>
      )}
    </span>
  )
}

function CellText({ cell }: { cell: NoteLayoutCell }) {
  if (isMasked(cell.text)) return <MaskedValue />
  return <>{cell.text}</>
}

const STATUS_TONE: Record<string, string> = {
  PASS: 'bg-jade/10 text-jade ring-jade/30',
  FAIL: 'bg-vermilion/10 text-vermilion ring-vermilion/30',
  BREACH: 'bg-vermilion/10 text-vermilion ring-vermilion/30',
  CONDITIONAL: 'bg-exception-fill text-amber ring-amber/30',
  REVIEW: 'bg-exception-fill text-amber ring-amber/30',
  MANUAL_REVIEW: 'bg-exception-fill text-amber ring-amber/30',
  N_A: 'bg-mist text-slate ring-hairline',
  'N/A': 'bg-mist text-slate ring-hairline',
  NOT_APPLICABLE: 'bg-mist text-slate ring-hairline',
}

function StatusPill({ text }: { text: string }) {
  const key = text.trim().split(/\s/)[0] ?? ''
  const tone = STATUS_TONE[key]
  if (!tone) return <>{text}</>
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${tone}`}>{text.replace(/_/g, ' ')}</span>
}

function isNumericText(text: string): boolean {
  return /^[\s\-−+₹]*[\d,.]+\s*(%|x|Cr|crore)?\s*$/.test(text)
}

function NoteTable({
  table,
  showSources,
  slug,
  onOpen,
}: {
  table: NoteLayoutTable
  showSources: boolean
  slug: string
  onOpen: (s: SourceTarget) => void
}) {
  if (table.pointer) {
    const row = table.rows[0]
    const text = row.cells.map((c) => c.text).filter(Boolean)
    const [label, ...rest] = text
    const body = rest.join(' ')
    const m = /^(.*?)(Full table: IPO Working, sheet [^.]+\.)\s*$/.exec(body)
    return (
      <p className="flex items-start gap-2 rounded-lg bg-mist/70 px-4 py-2.5 text-[13px] leading-6 text-slate" data-testid="sheet-pointer">
        <FileSpreadsheet className="mt-1 size-3.5 shrink-0 text-slate/70" aria-hidden />
        <span>
          {rest.length > 0 && <span className="font-medium text-ink/70">{label}: </span>}
          {m ? (
            <>
              {m[1]}
              <span className="whitespace-nowrap text-brand/80">{m[2]}</span>
            </>
          ) : (
            body || label
          )}
          {row.review && <ReviewDot />}
        </span>
      </p>
    )
  }
  const headers = table.headers
  const cols = Math.max(headers.length, ...table.rows.map((r) => r.cells.length))
  const numeric = new Set(table.numeric_cols)
  const total = table.widths?.reduce((a, b) => a + b, 0) ?? 0
  const committee = headers[0] === 'Decision item' || headers[0] === 'Role'
  return (
    <figure className="m-0">
      {table.title && (
        <figcaption className="mb-2 text-[14px] font-semibold text-brand">
          {table.title.replace(/\s*\(under review\)\s*$/i, '')}
          {/\(under review\)\s*$/i.test(table.title) && <ReviewDot />}
        </figcaption>
      )}
      <div className="overflow-x-auto rounded-lg ring-1 ring-hairline">
        <table className="w-full border-collapse text-[13.5px] leading-6">
          {table.widths && total > 0 && (
            <colgroup>
              {table.widths.map((w, i) => (
                <col key={i} style={{ width: `${(w / total) * 100}%` }} />
              ))}
              {showSources && <col style={{ width: '2.25rem' }} />}
            </colgroup>
          )}
          {headers.length > 0 && (
            <thead>
              <tr className="bg-brand text-white">
                {headers.map((h, i) => (
                  <th
                    key={i}
                    scope="col"
                    className={`px-4 py-2.5 text-left align-bottom text-[12px] font-semibold tracking-wide whitespace-nowrap ${
                      numeric.has(i) ? 'text-right' : ''
                    }`}
                  >
                    {h}
                  </th>
                ))}
                {showSources && <th scope="col" className="w-9 px-2 py-2.5"><span className="sr-only">Source</span></th>}
              </tr>
            </thead>
          )}
          <tbody>
            {table.rows.map((row, ri) => {
              const issuer = row.kind === 'issuer' || row.kind === 'average'
              return (
                <tr
                  key={ri}
                  data-exception={row.kind === 'exception' ? 'true' : 'false'}
                  className={`border-t border-hairline align-top ${
                    issuer ? 'bg-brand-tint/70 font-medium' : ri % 2 === 1 ? 'bg-mist/60' : 'bg-white'
                  } ${row.kind === 'exception' ? 'bg-exception-fill/50' : ''} ${row.kind === 'grey' ? 'text-slate' : ''}`}
                >
                  {Array.from({ length: cols }, (_, ci) => {
                    const cell = row.cells[ci] ?? { text: '', review: false, reviews: [] }
                    const right = numeric.has(ci) || (numeric.size === 0 && ci > 0 && isNumericText(cell.text))
                    const label = ci === 0 && cols > 1
                    const blank =
                      committee && !cell.text.trim() && (headers[0] === 'Role' ? ci >= 2 : ci === 1)
                    return (
                      <td
                        key={ci}
                        className={`px-4 py-2.5 ${right ? 'text-right tabular-nums whitespace-nowrap' : 'text-left'} ${
                          label ? 'font-medium text-ink' : 'text-ink/90'
                        } ${row.kind === 'narrative' ? 'border-l-2 border-l-narrative' : ''}`}
                      >
                        {table.status_col === ci ? (
                          <StatusPill text={cell.text} />
                        ) : blank ? (
                          <span className="mt-3 block h-5 w-48 border-b border-ink/40" aria-label="Left blank for the committee" />
                        ) : (
                          <CellText cell={cell} />
                        )}
                        {cell.review && <ReviewDot reviews={cell.reviews} />}
                      </td>
                    )
                  })}
                  {showSources && (
                    <td className="w-9 px-2 py-2.5 text-right">
                      <SourceChip row={row} slug={slug} onOpen={onOpen} />
                    </td>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </figure>
  )
}

function SectionCard({
  section,
  showSources,
  slug,
  onOpen,
}: {
  section: NoteLayoutSection
  showSources: boolean
  slug: string
  onOpen: (s: SourceTarget) => void
}) {
  return (
    <section
      id={`note-section-${section.number}`}
      aria-labelledby={`note-heading-${section.number}`}
      className="relative scroll-mt-4 rounded-xl bg-white px-7 py-6 shadow-card"
    >
      <div className="mb-5 flex items-center gap-3 border-b border-hairline pb-3">
        <span
          aria-hidden
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-full bg-brand-tint text-[13px] font-semibold text-brand tabular-nums"
        >
          {section.number}
        </span>
        <h3 id={`note-heading-${section.number}`} className="flex-1 text-[1.2rem] font-semibold tracking-tight text-ink">
          {section.name}
        </h3>
        {section.narrative_status === 'fallback' && (
          <span className="rounded-full bg-exception-fill px-2 py-0.5 text-[11px] font-medium text-amber">Reviewer to draft</span>
        )}
      </div>
      {section.tables.length === 0 ? (
        <p className="text-[14px] italic text-slate">Nothing in this section.</p>
      ) : (
        <div className="grid gap-5">
          {section.tables.map((t, i) => (
            <NoteTable key={i} table={t} showSources={showSources} slug={slug} onOpen={onOpen} />
          ))}
        </div>
      )}
    </section>
  )
}

function verdictTone(value: string): string {
  const v = value.toLowerCase()
  if (v.includes('caution') || v.includes('review')) return 'bg-exception-fill text-amber ring-amber/30'
  if (v.includes('favourable') || v.includes('positive') || v.includes('support')) return 'bg-jade/10 text-jade ring-jade/30'
  return 'bg-brand-tint text-brand ring-brand/20'
}

function policyShort(value: string): { head: string; rest: string | null } {
  const m = /^Policy screen:\s*([A-Z_]+)\s*(\(([^)]*)\))?/.exec(value)
  if (!m) return { head: value, rest: null }
  return { head: m[1].replace(/_/g, ' '), rest: m[3] ?? null }
}

function Tile({ tile }: { tile: NoteLayoutTile }) {
  const masked = isMasked(tile.value)
  return (
    <div className="min-w-0 rounded-xl bg-white px-4 py-3.5 shadow-card" data-testid={`tile-${tile.id}`}>
      <p className="text-[11px] font-medium tracking-wide text-slate uppercase">{tile.label}</p>
      <div className="mt-1.5 text-[1.05rem] leading-6 font-semibold text-ink">
        {masked ? (
          <MaskedValue />
        ) : tile.id === 'verdict' ? (
          <span className={`inline-flex rounded-full px-2.5 py-0.5 text-[13px] ring-1 ${verdictTone(tile.value)}`}>{tile.value}</span>
        ) : tile.id === 'policy' ? (
          (() => {
            const p = policyShort(tile.value)
            return (
              <span title={tile.value} className="flex flex-wrap items-center gap-1.5">
                <span
                  className={`inline-flex rounded-full px-2.5 py-0.5 text-[13px] ring-1 ${
                    p.head === 'BLOCKED' || p.head === 'BREACH'
                      ? 'bg-vermilion/10 text-vermilion ring-vermilion/30'
                      : 'bg-jade/10 text-jade ring-jade/30'
                  }`}
                >
                  {p.head}
                </span>
                {p.rest && <span className="text-[11px] font-normal text-amber">{p.rest}</span>}
              </span>
            )
          })()
        ) : (
          <span className="tabular-nums">{tile.value}</span>
        )}
      </div>
      {tile.detail && <p className="mt-1.5 text-[12px] leading-5 text-slate">{tile.detail}</p>}
    </div>
  )
}

export function NoteLayoutView({
  layout,
  slug,
  showSources,
  onOpen,
}: {
  layout: NoteLayout
  slug: string
  showSources: boolean
  onOpen: (s: SourceTarget) => void
}) {
  return (
    <article aria-label={`IC note v${layout.version}`} className="mx-auto grid max-w-[72rem] gap-6">
      <header className="rounded-xl bg-white px-8 pt-8 pb-7 shadow-card">
        {layout.synthetic && (
          <p
            role="note"
            className="mb-5 rounded-md bg-exception-fill px-3 py-1.5 text-center text-xs font-semibold text-exception-text"
          >
            {layout.banner ?? 'SYNTHETIC – FOR PROTOTYPE – contains fictional bank data'}
          </p>
        )}
        <p className="text-xs text-slate">{layout.header}</p>
        <h2 className="mt-2 text-[2rem] leading-tight font-semibold tracking-tight text-brand">Investment Committee note</h2>
        <p className="mt-1 text-[1.05rem] text-ink/80">
          Initial Public Offer of {layout.case_name} · version {layout.version}
        </p>
        <p className="mt-4 inline-flex items-start gap-2 rounded-md bg-mist px-3 py-1.5 text-[13.5px] text-ink" data-testid="note-conclusion">
          <Info className="mt-0.5 size-3.5 shrink-0 text-slate" aria-hidden />
          {layout.conclusion_line}
        </p>
      </header>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5" aria-label="Key figures at a glance">
        {layout.tiles.map((t) => (
          <Tile key={t.id} tile={t} />
        ))}
      </div>
      <nav aria-label="Note sections" className="flex flex-wrap gap-1.5 rounded-xl bg-white px-4 py-3 shadow-card">
        {layout.sections.map((s) => (
          <a
            key={s.number}
            href={`#note-section-${s.number}`}
            onClick={(e) => {
              if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
              const target = document.getElementById(`note-section-${s.number}`)
              const scroller = target?.closest<HTMLElement>('[data-note-scroll]')
              if (!target || !scroller) return
              e.preventDefault()
              const margin = parseFloat(window.getComputedStyle(target).scrollMarginTop) || 0
              const top = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop - margin
              const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
              scroller.scrollTo({ top: Math.max(0, top), behavior: reduce ? 'auto' : 'smooth' })
            }}
            className="rounded-full px-2.5 py-1 text-[12px] text-slate ring-1 ring-hairline hover:bg-brand-tint hover:text-brand"
          >
            <span className="mr-1 tabular-nums text-brand/70">{s.number}</span>
            {s.name}
          </a>
        ))}
      </nav>
      {layout.sections.map((s) => (
        <SectionCard key={s.name} section={s} showSources={showSources} slug={slug} onOpen={onOpen} />
      ))}
      <footer className="flex flex-wrap justify-between gap-2 px-2 text-[12px] text-slate">
        <span>Prepared by Saakshya. Every figure cites its page; turn on “Show sources” to see them.</span>
        <span className="flex gap-3">
          <span className="inline-flex items-center gap-1"><span className="size-1.5 rounded-full bg-extracted" />Extracted</span>
          <span className="inline-flex items-center gap-1"><span className="size-1.5 rounded-full bg-calculated" />Calculated</span>
          <span className="inline-flex items-center gap-1"><span className="size-1.5 rounded-full bg-narrative" />AI narrative</span>
          <span className="inline-flex items-center gap-1"><span className="size-2 rounded-full bg-amber" />Under review</span>
        </span>
      </footer>
    </article>
  )
}

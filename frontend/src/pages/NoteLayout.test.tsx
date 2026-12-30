import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { PdfPaneProps } from '@/components/PdfPane'
import { apiFetch } from '@/lib/api'
import type { NoteLayout, OutputVersion } from '@/lib/types'
import { renderCaseTab } from '@/test/render'
import { NotePage } from './NotePage'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  apiFetch: vi.fn(),
}))
vi.mock('@/components/PdfPane', () => ({
  PdfPane: (p: PdfPaneProps) => <div data-testid="pdf-pane" data-doc={p.documentId} data-page={p.pageNo} />,
}))
const mocked = vi.mocked(apiFetch)

const cell = (text: string, review = false) => ({ text, review, reviews: [] })
const layout: NoteLayout = {
  case_name: 'Tonbo Imaging India Limited', as_of: '2026-10-14T12:30:00Z', as_of_display: '14 Oct 2026 18:00 IST',
  stage: 'bidding', analysis_id: 'a3', version: 3, synthetic: true,
  banner: 'SYNTHETIC – FOR PROTOTYPE – contains fictional bank data',
  header: 'Tonbo Imaging India Limited · Draft v3', conclusion_line: 'Policy screen: BLOCKED (provisional – rules not signed off)',
  tiles: [
    { id: 'verdict', label: 'Overall view', value: 'Needs caution', detail: null },
    { id: 'issue_size', label: 'Issue size at the cap price', value: '₹852.09 Cr', detail: null },
    { id: 'pe', label: 'P/E at cap vs peer median', value: '78.83x vs 83.92x', detail: null },
    { id: 'anchor', label: 'Anchor share of the issue', value: '29.97%', detail: null },
    { id: 'policy', label: 'Policy status', value: 'Policy screen: BLOCKED (provisional – rules not signed off)', detail: null },
  ],
  sections: [
    {
      name: 'Executive Summary', number: 1, narrative_status: null,
      tables: [{
        title: 'Key figures', headers: ['Key figure', 'Value', 'Basis'], numeric_cols: [1], status_col: null,
        widths: null, kv: false, pointer: false,
        rows: [
          { cells: [cell('Issue size at the cap price'), cell('₹852.09 Cr'), cell('Computed')], kind: '', review: false,
            sources: [{ tag: 'CALCULATED', label: 'Issue size', citations: ['Saakshya calculation'], refs: [null],
                        fact_ref: null, fact_refs: [], review: false, reviews: [] }] },
          { cells: [cell('Cap price a share'), cell('₹700.00', true), cell('RHP / filing')], kind: '', review: true,
            sources: [{ tag: 'EXTRACTED', label: 'Cap price', citations: ['RHP p.89'], refs: [[1, 89]],
                        fact_ref: 'field:issue.price_band_upper', fact_refs: [], review: true, reviews: [] }] },
        ],
      }],
    },
    {
      name: 'Recommendation', number: 2, narrative_status: null,
      tables: [{
        title: null, headers: ['Decision item', 'Details / IC entry', 'Basis'], numeric_cols: [], status_col: null,
        widths: null, kv: true, pointer: false,
        rows: [{ cells: [cell('IC decision (apply / do not apply): to be recorded by the Investment Committee'), cell(''), cell('IC to fill')],
                 kind: '', review: false, sources: [] }],
      }],
    },
  ],
}
const outputs: OutputVersion[] = [
  { version: 3, analysis_id: 'a3', provider: 'none', created_at: '2026-12-11T06:00:00Z', state: 'draft', files: [] },
]

describe('NotePage structured layout', () => {
  beforeEach(() => {
    localStorage.clear()
    mocked.mockReset()
    mocked.mockImplementation(async (path: string) => {
      if (path === '/cases/tonbo/outputs') return outputs
      if (path === '/cases/tonbo/outputs/3/note/layout') return layout
      throw new Error(`unexpected ${path}`)
    })
  })

  it('renders the note as numbered section cards with tables and key-figure tiles', async () => {
    renderCaseTab(<NotePage />)
    const article = await screen.findByRole('article', { name: 'IC note v3' })
    expect(within(article).getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Executive Summary', 'Recommendation',
    ])
    expect(within(article).getAllByRole('table')).toHaveLength(2)
    expect(screen.getByTestId('tile-verdict')).toHaveTextContent('Needs caution')
    expect(screen.getByTestId('tile-pe')).toHaveTextContent('78.83x vs 83.92x')
    expect(screen.getByTestId('tile-policy')).toHaveTextContent('BLOCKED')
    expect(within(article).getByText(/SYNTHETIC/)).toBeInTheDocument()
    expect(document.querySelector('[data-slot="note-chat"]')).not.toBeNull()
  })

  it('keeps provenance quiet until Show sources is turned on, and marks review with a dot', async () => {
    renderCaseTab(<NotePage />)
    await screen.findByRole('article', { name: 'IC note v3' })
    expect(screen.queryByTestId('source-chip')).not.toBeInTheDocument()
    expect(screen.queryByText('[EXTRACTED]')).not.toBeInTheDocument()
    expect(screen.getByTestId('review-dot')).toHaveAttribute('aria-label', 'Under review')
    await userEvent.click(screen.getByRole('switch', { name: 'Show sources' }))
    expect(screen.getAllByTestId('source-chip')).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: /^Source: .*RHP p\.89/ }))
    expect(screen.getByRole('link', { name: 'Open in Fields' })).toHaveAttribute(
      'href', '/cases/tonbo/fields?field=issue.price_band_upper')
    await userEvent.click(await screen.findByRole('button', { name: 'RHP p.89' }))
    const pane = await screen.findByTestId('pdf-pane')
    expect(pane).toHaveAttribute('data-page', '89')
  })

  it('leaves the committee decision blank', async () => {
    renderCaseTab(<NotePage />)
    await screen.findByRole('article', { name: 'IC note v3' })
    expect(screen.getByLabelText('Left blank for the committee')).toBeEmptyDOMElement()
  })

  it('contains absolute content in the note scroller and jumps within it', async () => {
    renderCaseTab(<NotePage />)
    await screen.findByRole('article', { name: 'IC note v3' })
    const section = document.getElementById('note-section-2') as HTMLElement
    const scroller = section.closest<HTMLElement>('[data-note-scroll]') as HTMLElement
    expect(scroller).not.toBeNull()
    expect(scroller).toHaveClass('relative', 'overflow-y-auto')
    expect(section).toHaveClass('scroll-mt-4')
    const scrollTo = vi.fn()
    scroller.scrollTo = scrollTo
    await userEvent.click(within(screen.getByRole('navigation', { name: 'Note sections' })).getByRole('link', { name: /Recommendation/ }))
    expect(scrollTo).toHaveBeenCalledTimes(1)
    await userEvent.click(screen.getByRole('button', { name: 'Ask the IC note' }))
    const chat = screen.getByRole('complementary', { name: 'Ask the IC note' })
    expect(chat.querySelector('[data-chat-scroll]')).toHaveClass('overflow-y-auto', 'overscroll-contain')
  })

})

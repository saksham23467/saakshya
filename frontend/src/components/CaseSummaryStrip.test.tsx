import { screen, within } from '@testing-library/react'
import { apiFetch } from '@/lib/api'
import type { OutputVersion, PolicyReport, RuleResult } from '@/lib/types'
import { TONBO, renderCaseTab } from '@/test/render'
import { CaseSummaryStrip } from './CaseSummaryStrip'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  apiFetch: vi.fn(),
}))
const mocked = vi.mocked(apiFetch)
const M = 'Masked – DCM-only'

const rule = (rule_id: string, status: RuleResult['status']): RuleResult => ({
  rule_id, title: rule_id, status, measure_display: null, threshold: null, comparator: '<=',
  reasons: [], inputs: [], near_limit: false,
})
const sizing = (amount: string, allot: string, holding: string) => ({
  oversubscription: '25',
  metrics: {
    application_amount: { display: amount, status: 'OK', unit: 'INR_crore' },
    expected_allotment_amount: { display: allot, status: 'OK', unit: 'INR_crore' },
    bank_holding_pct: { display: holding, status: 'OK', unit: 'percent' },
  },
})
const policy: PolicyReport = {
  results: [rule('A', 'PASS'), rule('B', 'PASS'), rule('C', 'CONDITIONAL')],
  conclusion: 'BLOCKED', provisional: true, reasons: [], interim_loss: null,
  bid_amount: '595', sizing: sizing('595.00', '23.80', '0.59'),
}
const version: OutputVersion = {
  version: 7, analysis_id: 'a7', provider: 'replay', created_at: '2026-12-20T06:00:00Z', state: 'draft',
  files: ['IC_Note_v7.pdf', 'IPO_Working_v7.xlsx'],
}

function serve(report: PolicyReport, outputs: OutputVersion[] = [version]) {
  mocked.mockReset()
  mocked.mockImplementation(async (path: string) => {
    if (path === '/cases/tonbo/policy') return report
    if (path === '/cases/tonbo/outputs') return outputs
    throw new Error(`unexpected ${path}`)
  })
}

describe('CaseSummaryStrip', () => {
  it('shows the verdict, the proposal figures as sent, the rule tally and the note download', async () => {
    serve(policy)
    renderCaseTab(<CaseSummaryStrip kase={TONBO} />)
    const strip = await screen.findByRole('region', { name: 'Case summary' })
    expect(await within(strip).findByText('Blocked')).toBeInTheDocument()
    expect(strip).toHaveTextContent('rules not signed off')
    expect(strip).toHaveTextContent('Mainboard IPO')
    expect(within(strip).getByText('₹ 595.00 crore')).toBeInTheDocument()
    expect(within(strip).getByText('₹ 23.80 crore')).toBeInTheDocument()
    expect(within(strip).getByText('0.59%')).toBeInTheDocument()
    expect(within(strip).getByTestId('rule-tally')).toHaveTextContent('2 pass · 1 conditional · 0 fail')
    expect(await within(strip).findByRole('button', { name: 'Download IC note (v7)' })).toBeInTheDocument()
    expect(within(strip).getByRole('link', { name: 'Regenerate' })).toHaveAttribute('href', '/cases/tonbo/outputs')
  })

  it('masks the proposal for a viewer and offers no regenerate', async () => {
    serve({ ...policy, bid_amount: M, sizing: sizing(M, M, M) })
    renderCaseTab(<CaseSummaryStrip kase={TONBO} />, 'viewer')
    const strip = await screen.findByRole('region', { name: 'Case summary' })
    expect(await within(strip).findAllByText(M)).toHaveLength(3)
    expect(within(strip).queryByText(/595/)).not.toBeInTheDocument()
    expect(within(strip).queryByRole('link', { name: 'Regenerate' })).not.toBeInTheDocument()
  })

  it('shows an unavailable application as not disclosed, without a currency unit or field ids', async () => {
    const raw = 'Not available – field:issue.price_band_upper missing; field:issue.bid_lot missing; field:issue.price_band_upper missing'
    serve({ ...policy, sizing: sizing(raw, 'Not available – no oversubscription assumption', raw) })
    renderCaseTab(<CaseSummaryStrip kase={TONBO} />, 'reviewer')
    const strip = await screen.findByRole('region', { name: 'Case summary' })
    expect(await within(strip).findAllByText('Not disclosed in RHP')).toHaveLength(3)
    expect(strip).not.toHaveTextContent('field:')
    expect(strip).not.toHaveTextContent('Not available')
    expect(strip).not.toHaveTextContent('₹ Not disclosed')
    expect(strip).not.toHaveTextContent('crore')
  })
})

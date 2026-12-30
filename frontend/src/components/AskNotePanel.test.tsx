import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { apiFetch } from '@/lib/api'
import { renderCaseTab } from '@/test/render'
import { AskNotePanel } from './AskNotePanel'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  apiFetch: vi.fn(),
}))
const mocked = vi.mocked(apiFetch)

describe('AskNotePanel', () => {
  beforeEach(() => mocked.mockReset())

  it('asks a suggested question and shows the answer with a clickable citation', async () => {
    mocked.mockResolvedValue({
      answer: 'The promoters are Ankit Kumar, Arvind Kondangi Lakshmikumar and Cecilia D’Souza.',
      refused: false,
      version: 10,
      citations: [{
        row_id: 'R15', section: 'Executive Summary', row: 'Promoters', page: 1, source: 'RHP p.1',
        quote: 'OUR PROMOTERS: ANKIT KUMAR', document_id: 1, value: 'Ankit Kumar, ...',
      }],
    })
    renderCaseTab(<AskNotePanel slug="tonbo" version={10} onClose={() => {}} />)
    await userEvent.click(screen.getByRole('button', { name: 'Who are the promoters?' }))
    await screen.findByText(/The promoters are Ankit Kumar/)
    expect(mocked).toHaveBeenCalledWith(
      '/cases/tonbo/outputs/10/ask',
      expect.objectContaining({ method: 'POST' }),
    )
    const chip = screen.getByRole('button', { name: 'Executive Summary · Promoters · p.1' })
    expect(screen.queryByText(/OUR PROMOTERS/)).not.toBeInTheDocument()
    await userEvent.click(chip)
    expect(screen.getByText(/OUR PROMOTERS: ANKIT KUMAR/)).toBeInTheDocument()
    expect(screen.getByText(/Source: RHP p.1 \(page 1\)/)).toBeInTheDocument()
  })

  it('shows a refusal and sends typed questions with history', async () => {
    mocked
      .mockResolvedValueOnce({ answer: '₹852.09 Cr', refused: false, version: 10, citations: [] })
      .mockResolvedValueOnce({ answer: 'That is not in the IC note.', refused: true, version: 10, citations: [] })
    renderCaseTab(<AskNotePanel slug="tonbo" version={10} onClose={() => {}} />)
    const input = screen.getByLabelText('Question about the IC note')
    await userEvent.type(input, 'What is the issue size?{Enter}')
    await screen.findByText('₹852.09 Cr')
    await userEvent.type(input, 'What is the grey market premium?{Enter}')
    await screen.findByText('That is not in the IC note.')
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2))
    const body = JSON.parse((mocked.mock.calls[1][1] as RequestInit).body as string)
    expect(body.question).toBe('What is the grey market premium?')
    expect(body.history).toEqual([
      { role: 'user', content: 'What is the issue size?' },
      { role: 'assistant', content: '₹852.09 Cr' },
    ])
  })

  it('sends earlier questions with a follow-up, trimming very long answers to the API limit', async () => {
    const long = 'Not disclosed in RHP: ' + 'x'.repeat(2500)
    mocked
      .mockResolvedValueOnce({ answer: long, refused: false, version: 10, citations: [] })
      .mockResolvedValueOnce({ answer: long, refused: false, version: 10, citations: [] })
    renderCaseTab(<AskNotePanel slug="tonbo" version={10} onClose={() => {}} />)
    const input = screen.getByLabelText('Question about the IC note')
    await userEvent.type(input, 'what all things are missing{Enter}')
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(1))
    await screen.findByText(/Not disclosed in RHP:/)
    await userEvent.type(input, 'yes{Enter}')
    await waitFor(() => expect(mocked).toHaveBeenCalledTimes(2))
    const first = JSON.parse((mocked.mock.calls[0][1] as RequestInit).body as string)
    const second = JSON.parse((mocked.mock.calls[1][1] as RequestInit).body as string)
    expect(first.history).toEqual([])
    expect(second.question).toBe('yes')
    expect(second.history).toEqual([
      { role: 'user', content: 'what all things are missing' },
      { role: 'assistant', content: long.slice(0, 2000) },
    ])
  })

})

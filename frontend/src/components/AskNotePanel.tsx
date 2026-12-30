import { MessageCircleQuestion, Send, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { apiFetch } from '@/lib/api'

export interface AskCitation {
  row_id: string
  section: string
  row: string
  page: number | null
  source: string | null
  quote: string | null
  document_id: number | null
  value: string | null
}

export interface AskResponse {
  answer: string
  citations: AskCitation[]
  refused: boolean
  version: number
  usage?: { input_tokens: number; output_tokens: number; cost_usd: string; latency_ms: number; model: string }
}

interface Turn {
  role: 'user' | 'assistant'
  content: string
  citations?: AskCitation[]
  refused?: boolean
  error?: boolean
}

export const SUGGESTED_QUESTIONS = [
  'What is the issue size?',
  'Who are the promoters?',
  'What is the price band?',
  'What are the peer P/E ratios?',
  'Who are the anchor investors?',
  'Why is debt/equity 0.24?',
]

/** Side panel on the IC note tab: questions are answered from this note version only. */
export function AskNotePanel({ slug, version, onClose }: { slug: string; version: number; onClose: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [openCite, setOpenCite] = useState<string | null>(null)
  const messages = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLInputElement>(null)

  useEffect(() => {
    box.current?.focus()
  }, [])
  // Scroll only the chat's own message list, never the note or the page behind it.
  useEffect(() => {
    const el = messages.current
    if (!el) return
    const items = el.querySelectorAll<HTMLElement>('ol > li')
    const last = items[items.length - 1]
    const previous = items[items.length - 2]
    if (!busy && last && previous && last.offsetHeight > el.clientHeight * 0.7) {
      // A long answer should start at the question, not at its end.
      el.scrollTop += previous.getBoundingClientRect().top - el.getBoundingClientRect().top - 12
    } else {
      el.scrollTop = el.scrollHeight
    }
  }, [turns, busy])

  async function send(q: string) {
    const question = q.trim()
    if (!question || busy) return
    const history = turns
      .filter((t) => !t.error)
      .slice(-6)
      .map((t) => ({ role: t.role, content: t.content.slice(0, 2000) }))
    setTurns((t) => [...t, { role: 'user', content: question }])
    setInput('')
    setBusy(true)
    try {
      const res = await apiFetch<AskResponse>(
        '/cases/' + encodeURIComponent(slug) + '/outputs/' + version + '/ask',
        { method: 'POST', body: JSON.stringify({ question, history }) },
      )
      setTurns((t) => [...t, { role: 'assistant', content: res.answer, citations: res.citations, refused: res.refused }])
    } catch (e) {
      setTurns((t) => [...t, { role: 'assistant', content: (e as Error).message, error: true }])
    } finally {
      setBusy(false)
    }
  }

  return (
    <aside
      role="complementary"
      aria-label="Ask the IC note"
      className="relative flex h-full min-h-0 min-w-0 flex-col overflow-hidden border-l border-hairline bg-white"
    >
      <div className="flex shrink-0 items-center justify-between gap-3 bg-brand px-4 py-2.5 text-white">
        <div className="min-w-0">
          <h2 className="font-heading text-[1rem]">Ask the IC note</h2>
          <p className="truncate text-xs text-sage">Answers come only from IC note v{version}, with its sources.</p>
        </div>
        <button type="button" onClick={onClose} className="rounded-sm p-1 text-sage hover:text-white" aria-label="Close chat">
          <X className="size-4" />
        </button>
      </div>

      <div ref={messages} data-chat-scroll className="relative min-h-0 flex-1 overflow-y-auto overscroll-contain p-4" aria-live="polite">
        {turns.length === 0 && (
          <div>
            <p className="text-[13px] text-slate">
              Ask about anything in this note. If it is not in the note, the answer will say so.
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {SUGGESTED_QUESTIONS.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => send(q)}
                  className="rounded-full bg-tint px-2.5 py-1 text-[12px] text-ink ring-1 ring-saffron/50 hover:bg-saffron/30"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        )}
        <ol className="grid gap-3">
          {turns.map((t, i) => (
            <li key={i} className={t.role === 'user' ? 'flex justify-end' : 'flex justify-start'}>
              <div
                className={
                  t.role === 'user'
                    ? 'max-w-[85%] rounded-lg bg-brand px-3 py-2 text-[13px] text-white'
                    : 'max-w-[92%] rounded-lg bg-mist px-3 py-2 text-[13px] text-ink ' +
                      (t.error ? 'text-vermilion' : '') + (t.refused ? ' italic text-slate' : '')
                }
              >
                <p className="whitespace-pre-wrap break-words">{t.content}</p>
                {t.citations && t.citations.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {t.citations.map((c) => {
                      const key = i + ':' + c.row_id
                      const label = c.section + ' · ' + c.row + (c.page !== null ? ' · p.' + c.page : '')
                      return (
                        <button
                          key={key}
                          type="button"
                          aria-expanded={openCite === key}
                          onClick={() => setOpenCite(openCite === key ? null : key)}
                          className="rounded-full bg-tint px-2 py-px text-[11px] text-ink ring-1 ring-saffron/50 hover:bg-saffron/30"
                        >
                          {label}
                        </button>
                      )
                    })}
                  </div>
                )}
                {t.citations?.map((c) => {
                  const key = i + ':' + c.row_id
                  if (openCite !== key) return null
                  return (
                    <div key={key + ':d'} className="mt-2 rounded-md border border-hairline bg-white px-3 py-2 text-[12px]">
                      <p className="font-medium text-ink">
                        {c.section} › {c.row}
                      </p>
                      {c.value && <p className="mt-1 text-ink/80">{c.value}</p>}
                      <p className="mt-1 text-slate">
                        Source: {c.source ?? 'IC note'}
                        {c.page !== null ? ' (page ' + c.page + ')' : ''}
                      </p>
                      {c.quote && <blockquote className="mt-1 border-l-2 border-saffron pl-2 italic text-slate">“{c.quote}”</blockquote>}
                    </div>
                  )
                })}
              </div>
            </li>
          ))}
          {busy && <li className="text-[12px] text-slate">Looking in the IC note…</li>}
        </ol>
      </div>

      <form
        className="flex items-center gap-2 border-t border-hairline p-3"
        onSubmit={(e) => {
          e.preventDefault()
          void send(input)
        }}
      >
        <input
          ref={box}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          maxLength={1000}
          placeholder="Ask a question about this IC note"
          aria-label="Question about the IC note"
          className="min-w-0 flex-1 rounded-md border border-hairline px-3 py-1.5 text-[13px] text-ink outline-none focus:ring-2 focus:ring-saffron/50"
        />
        <button
          type="submit"
          disabled={busy || !input.trim()}
          aria-label="Send question"
          className="inline-flex items-center gap-1 rounded-md bg-brand px-3 py-1.5 text-[13px] text-white disabled:opacity-50"
        >
          <Send className="size-3.5" /> Ask
        </button>
      </form>
    </aside>
  )
}

export function AskNoteButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-md bg-brand px-3 py-1.5 text-[13px] text-white hover:opacity-90"
    >
      <MessageCircleQuestion className="size-4" /> Ask the IC note
    </button>
  )
}

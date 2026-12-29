import { useEffect, useRef, useState } from 'react'
import { api } from '../shared/api'
import { useT } from '../shared/i18n'
import { useToast } from '../shared/toast'
import { openDoc } from '../shared/docs'
import { Mascot } from '../shared/Mascot'
import type { ChatReply, Pending, Source } from '../shared/types'

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
const cut = (t: string, n: number) => { let o = ''; for (const c of t) { if (o.length + c.length > n) break; o += c } return o }  // by code point

/** First line becomes the ticket summary; the whole thing stays within the 1500-character support limit. */
export function reportMsg(q: string, a: string) {
  q = cut(q || '', 300)
  const pre = `Wrong answer: ${cut(q.replace(/\s+/g, ' '), 100)}\n\nQuestion: ${q}\nAnswer: `, room = 1500 - pre.length
  return pre + (a.length > room ? cut(a, room - 1) + '…' : a)
}

const WORDS = ['Pondering', 'Cogitating', 'Brewing', 'Noodling', 'Untangling', 'Conjuring', 'Crunching', 'Simmering', 'Spelunking', 'Percolating',
  'Wrangling', 'Ruminating', 'Tinkering', 'Decoding', 'Hatching', 'Whittling', 'Marinating', 'Rummaging', 'Scheming', 'Sleuthing', 'Moseying',
  'Fiddling', 'Mulling', 'Divining', 'Puzzling', 'Brainstorming', 'Computing', 'Pottering']  // English only, on purpose

export function Thinking({ t0, mascot }: { t0: number; mascot?: string | null }) {
  const t = useT()
  const [s, setS] = useState(0)
  const [w, setW] = useState(() => Math.floor(Math.random() * WORDS.length))
  useEffect(() => { const id = setInterval(() => setS((performance.now() - t0) / 1000), 250); return () => clearInterval(id) }, [t0])
  useEffect(() => {
    const id = setInterval(() => setW(i => (i + 1 + Math.floor(Math.random() * (WORDS.length - 1))) % WORDS.length), 2200)  // never the same twice
    return () => clearInterval(id)
  }, [])
  return (
    <div className="thinking" aria-label="Assistant is working">
      {mascot ? <Mascot id={mascot} size={56} mood="think" /> : <span className="dots" aria-hidden="true"><span /><span /><span /></span>}
      <span><span className="status">{WORDS[w]}…</span><span className="secs"> {s > 2 ? `${Math.floor(s)}s` : ''}</span>
        {s > 15 && <small className="secs" style={{ display: 'block' }}>{t('almost')}</small>}</span>
    </div>
  )
}

/** Smooth reveal of an already-checked reply (the server never streams unchecked text). */
export function Reveal({ text, animate, onDone }: { text: string; animate: boolean; onDone?: () => void }) {
  const [n, setN] = useState(animate && !reduced && text.length >= 12 ? 0 : text.length)
  const done = useRef(onDone)
  useEffect(() => {
    if (n >= text.length) { done.current?.(); return }
    const total = Math.min(900, Math.max(180, text.length * 3)), start = performance.now()
    let raf = 0
    const step = (now: number) => {
      const k = Math.ceil(text.length * Math.min(1, (now - start) / total))
      setN(k)
      if (k < text.length) raf = requestAnimationFrame(step)
    }
    raf = requestAnimationFrame(step)
    return () => cancelAnimationFrame(raf)
  }, [text])
  useEffect(() => { if (n >= text.length) done.current?.() }, [n, text.length])
  return <div className={'text' + (n < text.length ? ' caret' : '')}>{text.slice(0, n)}</div>
}

export function SupportButton({ label, message, category, tip, conv }: { label: string; message: string; category: string; tip?: string; conv: number | null }) {
  const t = useT()
  const [state, setState] = useState<{ busy?: boolean; done?: string; err?: string }>({})
  const go = async () => {
    setState({ busy: true })
    try {
      const r = await api<{ message: string }>('/support', { body: { category, message, conversation_id: conv } })
      setState({ done: r.message })
      window.dispatchEvent(new Event('tickets-changed'))
    } catch (e) { setState({ err: (e as Error).message }) }
  }
  if (state.done) return <span className="done">{state.done}</span>
  return (
    <span>
      <button className={category === 'bug' ? 'icon' : 'primary'} type="button" title={tip} disabled={state.busy} onClick={go}>
        {state.busy ? t('sending') : label}
      </button>
      {state.err && <span className="done" role="alert"> {state.err}</span>}
    </span>
  )
}

export function ConfirmCard({ p }: { p: Pending }) {
  const t = useT()
  const [result, setResult] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const decide = async (ok: boolean) => {
    setBusy(true)
    try {
      if (ok) {
        const r = await api<{ status: string; result: string }>(`/actions/${p.id}/confirm`, { body: {} })
        setResult(r.status === 'EXECUTED' ? t('done') + r.result : t('notdone') + r.result)
        window.dispatchEvent(new Event('tickets-changed'))
      } else {
        await api(`/actions/${p.id}/reject`, { body: {} })
        setResult(t('discarded'))
      }
    } catch (e) { setResult((e as Error).message === 'expired' ? t('expired') : (e as Error).message) }
  }
  return (
    <div className="card">
      <div className="label">{t('draft')}</div>
      <div>{p.summary}</div>
      <div className="row">
        {result ? <span className="done">{result}</span> : <>
          <button className="primary" type="button" disabled={busy} onClick={() => decide(true)}>{busy ? t('confirming') : t('confirm')}</button>
          <button className="ghost" type="button" disabled={busy} onClick={() => decide(false)}>{t('discard')}</button>
        </>}
      </div>
    </div>
  )
}

function pathLabel(t: ReturnType<typeof useT>, j: Pick<ChatReply, 'path' | 'tools'>, secs: string | null) {
  const names = (j.tools || []).map(x => x.replace(/_/g, ' ')).join(', ')
  const s = secs ? ` · ${secs}s` : ''
  switch (j.path) {
    case 'quick': return t('p_quick')
    case 'precheck': return t('p_safety')
    case 'busy': return t('p_busy')
    case 'locked': return t('p_locked')
    case 'facts': return t('p_facts') + names + s
    case 'history': return names ? t('p_looked') + names : ''
    default: return (names ? t('p_looked') + names : t('p_model')) + s
  }
}

export function Meta({ j, text, secs, question, conv }: {
  j: Pick<ChatReply, 'message_id' | 'path' | 'tools'> & { rating?: number | null }; text: string; secs: string | null; question: string; conv: number | null
}) {
  const t = useT()
  const toast = useToast()
  const [rating, setRating] = useState(j.rating ?? 0)
  const [shown, setShown] = useState(false)
  useEffect(() => { const id = requestAnimationFrame(() => setShown(true)); return () => cancelAnimationFrame(id) }, [])
  const rate = async (v: number) => {
    const next = rating === v ? 0 : v
    setRating(next)
    try { await api(`/messages/${j.message_id}/rating`, { body: { rating: next } }); if (next) toast(t('thanks_fb')) }
    catch { setRating(rating); toast("Couldn't save that") }
  }
  return (
    <div className={'meta' + (shown ? ' show' : '')}>
      <span className="tag">{pathLabel(t, j, secs)}</span>
      <button className="icon" type="button" aria-label={t('copy')} title={t('copy')} onClick={async () => {
        try { await navigator.clipboard.writeText(text); toast(t('copied')) } catch { toast('Copy failed') }
      }}><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ display: 'block' }}><rect x="9" y="9" width="12" height="12" rx="2" /><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" /></svg></button>
      <button className="icon" type="button" aria-label="Helpful" title="Helpful" aria-pressed={rating === 1} onClick={() => rate(1)}><Thumb /></button>
      <button className="icon" type="button" aria-label="Not helpful" title="Not helpful" aria-pressed={rating === -1} onClick={() => rate(-1)}><Thumb down /></button>
      {j.path !== 'precheck' && <SupportButton label={t('report')} message={reportMsg(question, text)} category="bug" tip={t('report_tip')} conv={conv} />}
    </div>
  )
}

/** Thumb icon (Feather-style stroke), flipped for "not helpful". */
function Thumb({ down }: { down?: boolean }) {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ display: 'block', transform: down ? 'scaleY(-1)' : undefined }}>
      <path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3" />
    </svg>
  )
}

/** The documents an answer cites, as [n] chips that open the document at that page. */
export function Sources({ list }: { list: Source[] }) {
  const toast = useToast()
  if (!list.length) return null
  return (
    <div className="sources" aria-label="Sources">
      {list.map(s => (
        <button key={s.n} className="source" type="button" title={`Open ${s.title}${s.page ? `, page ${s.page}` : ''}`}
          onClick={() => openDoc(s.doc_id, s.page).catch(e => toast((e as Error).message))}>
          <b>[{s.n}]</b> {s.title}{s.page ? ` · p.${s.page}` : ''}
        </button>
      ))}
    </div>
  )
}

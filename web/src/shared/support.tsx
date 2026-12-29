// Ticket pieces shared by the user app (My requests) and the support desk.
import { useState } from 'react'
import { useT } from './i18n'
import { useApi } from './session'
import { ago } from './time'
import { useToast } from './toast'
import type { Role, Ticket, TicketDetail, TicketStatus } from './types'

export const STATUS: Record<TicketStatus, string> = { open: 'Open', waiting_on_user: 'Reply waiting', resolved: 'Resolved' }

const CANNED: [string, string][] = [
  ['Looking into it', "Thanks for flagging this. We're looking into it and will update you here shortly."],
  ['Need more details', 'Could you share a few more details (what you were doing, and what you expected to happen)? That will help us fix it faster.'],
  ['Resolved, please confirm', "We've made a change that should fix this. Please try again and let us know if it still isn't working."],
]

export function TicketRow({ t, role, onOpen, current, fresh }: { t: Ticket; role: Role; onOpen: (id: number) => void; current?: boolean; fresh?: boolean }) {
  const t_ = useT()
  const ops = role === 'ops'
  const bits = [t.category_label, t.subject, t.mine ? null : `${t.requester} (${t.requester_role})`,
    ops ? t.college : null, ops ? (t.desk ? 'support desk' : 'with faculty') : null, 'updated ' + ago(t.updated_ts)]
  return (
    <button className={'trow' + (t.unread ? ' unread' : '')} type="button" aria-current={current || undefined} onClick={() => onOpen(t.id)}>
      <div className="top">
        <strong>#{t.id} {t.summary}</strong>
        {fresh && <span className="pill new">new</span>}
        {t.overdue && <span className="pill open">{t_('overdue')}</span>}
        <span className={'pill ' + t.status}>{STATUS[t.status]}</span>
      </div>
      <div className="sub">{bits.filter(Boolean).join(' · ')}</div>
    </button>
  )
}

export function ArticleForm({ question, answer, collegeId }: { question: string; answer: string; collegeId: number }) {
  const toast = useToast()
  const api = useApi()
  const [q, setQ] = useState(question)
  const [a, setA] = useState(answer)
  const [role, setRole] = useState('all')
  const [saved, setSaved] = useState(false)
  const save = async () => {
    try {
      await api('/ops/articles', { body: { question: q, answer: a, role, college_id: collegeId } })
      toast('Saved. The assistant will use it from now on.')
      setSaved(true)
    } catch (e) { toast((e as Error).message) }
  }
  return (
    <details className="panel" style={{ marginTop: 12 }}>
      <summary>Turn this into a help article so the assistant answers it next time</summary>
      <input className="field" value={q} maxLength={200} aria-label="Question" onChange={e => setQ(e.target.value)} />
      <textarea className="field" rows={3} maxLength={1500} aria-label="Answer" value={a} onChange={e => setA(e.target.value)} />
      <select className="field" aria-label="Who it's for" value={role} onChange={e => setRole(e.target.value)}>
        {['all', 'student', 'parent', 'faculty', 'admin'].map(r => <option key={r} value={r}>{r === 'all' ? 'Everyone' : r}</option>)}
      </select>
      <button className="ghost" type="button" disabled={saved} onClick={save}>Save as help article</button>
    </details>
  )
}

/** One request with its messages, reply box, status buttons and (for staff) assignment and internal notes. */
export function TicketThread({ d, role, onChange }: { d: TicketDetail; role: Role; onChange: () => void }) {
  const t_ = useT()
  const toast = useToast()
  const api = useApi()
  const t = d.ticket, staff = d.can_note
  const draftKey = 'reply-draft:' + t.id
  const [body, setBody_] = useState(() => { try { return localStorage.getItem(draftKey) ?? '' } catch { return '' } })
  const setBody = (v: string) => { setBody_(v); try { v ? localStorage.setItem(draftKey, v) : localStorage.removeItem(draftKey) } catch { /* private mode */ } }
  const [internal, setInternal] = useState(false)
  const [busy, setBusy] = useState(false)
  const act = async (path: string, payload: unknown, done: string) => {
    setBusy(true)
    let ok = false
    try { await api(`/tickets/${t.id}/${path}`, { body: payload }); toast(done); onChange(); ok = true }
    catch (e) { toast((e as Error).message) }
    setBusy(false)
    return ok
  }
  const next = (staff ? (['open', 'waiting_on_user', 'resolved'] as TicketStatus[]) : t.status !== 'resolved' ? ['resolved' as TicketStatus] : [])
    .filter(x => x !== t.status)
  const lastStaff = d.messages.filter(m => m.staff && !m.internal).map(m => m.body).pop() ?? ''
  return (
    <>
      <div className="thead"><strong>#{t.id} {t.summary}</strong>{t.overdue && <span className="pill open">{t_('overdue')}</span>}<span className={'pill ' + t.status}>{STATUS[t.status]}</span></div>
      <div className="secs">{[t.category_label, t.subject, `${t.requester} (${t.requester_role})`, 'opened ' + ago(t.created_ts)].filter(Boolean).join(' · ')}</div>
      {d.assignees?.length ? (
        <label className="secs">Assigned to{' '}
          <select className="field" aria-label="Assigned to" disabled={busy} value={t.assignee_id ?? ''}
            onChange={e => act('assign', { assignee_id: e.target.value === '' ? null : +e.target.value }, 'Assigned')}>
            <option value="">Support desk</option>
            {(d.assignees ?? []).map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
      ) : null}
      {d.messages.map((m, i) => (
        <div key={i} className={'tmsg' + (m.staff ? ' staff' : '') + (m.internal ? ' internal' : '')}>
          <div className="who">{m.author}{m.internal ? ' · internal note' : m.staff ? ' · support' : ''} · {ago(m.ts)}</div>
          {m.body}
        </div>
      ))}
      {d.transcript?.length ? (
        <details>
          <summary>Chat that led to this request ({d.transcript.length} messages; opening it is logged)</summary>
          {d.transcript.map((m, i) => (
            <div key={i} className={'tmsg' + (m.role === 'assistant' ? ' staff' : '')}><div className="who">{m.role}</div>{m.content}</div>
          ))}
        </details>
      ) : null}
      {staff && (
        <select className="field" aria-label="Canned reply" value="" onChange={e => e.target.value && setBody((body ? body + '\n' : '') + e.target.value)}>
          <option value="">Canned reply…</option>
          {CANNED.map(([l, x]) => <option key={l} value={x}>{l}</option>)}
        </select>
      )}
      <textarea className="field" rows={3} maxLength={2000} aria-label="Reply" value={body} onChange={e => setBody(e.target.value)}
        placeholder={staff ? 'Reply to the requester…' : t_('reply')} />
      <div className="actions">
        <button className="primary" type="button" disabled={busy || !body.trim()}
          onClick={() => act('messages', { body, internal: staff && internal }, 'Sent').then(ok => ok && setBody(''))}>
          {busy ? t_('sending') : t_('send')}
        </button>
        {staff && (
          <label style={{ fontSize: 13.5, color: 'var(--muted)' }}>
            <input type="checkbox" checked={internal} onChange={e => setInternal(e.target.checked)} /> Internal note (the requester can't see it)
          </label>
        )}
        {next.map(x => (
          <button key={x} className="ghost" type="button" disabled={busy} onClick={() => act('status', { status: x }, 'Updated')}>
            {x === 'resolved' ? (staff ? 'Mark resolved' : t_('solved')) : 'Mark ' + STATUS[x].toLowerCase()}
          </button>
        ))}
      </div>
      {role === 'ops' && <ArticleForm key={t.id + ':' + lastStaff} question={t.summary} answer={lastStaff} collegeId={t.college_id} />}
    </>
  )
}

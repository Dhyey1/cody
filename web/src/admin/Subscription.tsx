// /admin/subscription: which features the college has (read-only) and a form to ask for changes.
import { useQuery } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api } from '../shared/api'
import { useToast } from '../shared/toast'
import type { Subscription as Data } from '../shared/types'

export default function Subscription() {
  const toast = useToast()
  const q = useQuery({ queryKey: ['subscription'], queryFn: () => api<Data>('/subscription') })
  const [feature, setFeature] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true)
    try {
      const r = await api<{ ticket_id: number }>('/subscription/request', { body: { feature: feature || null, note: note.trim() } })
      toast(`Request sent. Ticket #${r.ticket_id}`)
      setFeature(''); setNote('')
    } catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  const d = q.data
  return <>
    <div className="panel">
      <h2>Subscription{d ? ` · ${d.college.name}` : ''}</h2>
      {q.error ? <p className="secs" style={{ color: 'var(--danger)' }}>{(q.error as Error).message} <button className="ghost" type="button" onClick={() => q.refetch()}>Retry</button></p>
        : !d ? <div className="skeleton" />
        : !d.features.length ? <p className="secs">No features listed yet.</p>
        : <div style={{ overflowX: 'auto' }}><table><tbody>{d.features.map(f => (
          <tr key={f.key}><td>{f.label}</td><td><span className={'pill ' + (f.enabled ? 'waiting_on_user' : '')}>{f.enabled ? 'On' : 'Off'}</span></td></tr>
        ))}</tbody></table></div>}
    </div>
    <div className="panel">
      <h2>Request a feature or change</h2>
      <form onSubmit={submit}>
        <label className="secs">About
          <select className="field" value={feature} onChange={e => setFeature(e.target.value)}>
            <option value="">Something else</option>
            {d?.features.map(f => <option key={f.key} value={f.key}>{f.label}</option>)}
          </select>
        </label>
        <label className="secs">What do you need?
          <textarea className="field" rows={4} maxLength={500} required value={note} onChange={e => setNote(e.target.value)} />
        </label>
        <div className="actions">
          <span className="secs">{note.length} / 500</span>
          <button className="primary" type="submit" disabled={busy || !note.trim()}>{busy ? 'Sending…' : 'Send request'}</button>
        </div>
      </form>
    </div>
  </>
}

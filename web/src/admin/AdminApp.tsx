// /admin: the college admin portal. Signs in with the normal college account (admins only).
// First page: the college's documents (knowledge base). People, academics and insights join it in Phase 5.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { Link, Navigate, NavLink, Route, Routes } from 'react-router-dom'
import Academics from './Academics'
import Insights from './Insights'
import People from './People'
import Subscription from './Subscription'
import { api, type Area } from '../shared/api'
import { Masthead } from '../shared/Masthead'
import { openDoc } from '../shared/docs'
import { AppSignIn, AreaContext, useSession } from '../shared/session'
import { ago } from '../shared/time'
import { useToast } from '../shared/toast'
import type { KbDoc, KbHit, Me } from '../shared/types'

const AUDIENCES = [['all', 'Everyone'], ['students', 'Students'], ['parents', 'Parents'], ['faculty', 'Faculty']] as const
const STATUS_LABEL: Record<KbDoc['status'], string> = { queued: 'Waiting', processing: 'Reading…', ready: 'Ready', failed: 'Failed' }
const size = (b: number) => b < 1048576 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1048576).toFixed(1)} MB`
const day = (ts: number | null) => ts ? new Date(ts * 1000).toISOString().slice(0, 10) : ''

export default function AdminApp() {
  const s = useSession('app')
  if (!s.ready) return null
  if (!s.me) return <AreaContext.Provider value="app"><AppSignIn onIn={s.signedIn} /></AreaContext.Provider>
  if (s.me.role !== 'admin') return <Navigate to="/app" replace />
  return (
    <AreaContext.Provider value="app">
      <div className="ua">
        <header>
          <Masthead tag="college admin" to="/app" />
          <span className="secs">{s.me.name}</span>
          <Link className="ghost" to="/app">Assistant</Link>
          <button className="ghost" onClick={s.signOut}>Sign out</button>
        </header>
        <div className="app noside">
          <main id="scroller"><div className="col wide">
            <div className="tabs"><NavLink className="ghost" to="/admin/documents">College documents</NavLink><NavLink className="ghost" to="/admin/people">People</NavLink><NavLink className="ghost" to="/admin/academics">Classes &amp; timetable</NavLink><NavLink className="ghost" to="/admin/insights">Insights</NavLink><NavLink className="ghost" to="/admin/subscription">Subscription</NavLink></div>
            <Routes>
              <Route path="documents" element={<Documents me={s.me} area="app" />} />
              <Route path="people" element={<People />} />
              <Route path="academics" element={<Academics />} />
              <Route path="insights" element={<Insights />} />
              <Route path="subscription" element={<Subscription />} />
              <Route path="*" element={<Navigate to="/admin/documents" replace />} />
            </Routes>
          </div></main>
        </div>
      </div>
    </AreaContext.Provider>
  )
}

/** Upload, watch processing, open, re-index, expire and delete the college's documents; test a question. */
export function Documents({ me, area, collegeId }: { me: Me; area: Area; collegeId?: number }) {
  const qc = useQueryClient()
  const toast = useToast()
  const qs = collegeId ? `?college_id=${collegeId}` : ''
  const docs = useQuery({
    queryKey: ['kb', area, collegeId],
    queryFn: () => api<KbDoc[]>('/kb/docs' + qs, { area }),
    refetchInterval: q => (q.state.data ?? []).some(d => d.status === 'queued' || d.status === 'processing') ? 2000 : false,
  })
  const reload = () => qc.invalidateQueries({ queryKey: ['kb', area, collegeId] })
  const [confirming, setConfirming] = useState<number | null>(null)
  const act = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast(done); reload() } catch (e) { toast((e as Error).message) }
  }

  return <>
    <div className="panel">
      <h2>College documents</h2>
      <p className="secs" style={{ marginTop: -4 }}>
        Handbooks, circulars, fee rules, exam and attendance rules, hostel, scholarships. The assistant answers from these and
        cites them; people only ever see documents meant for them. {me.role === 'admin' && 'Text PDFs, Word, text or Markdown, up to 15 MB.'}
      </p>
      <Upload area={area} collegeId={collegeId} onDone={reload} />
    </div>

    <div className="panel">
      <h2>{docs.data ? `${docs.data.length} document${docs.data.length === 1 ? '' : 's'}` : 'Documents'}</h2>
      {docs.error ? <p className="secs">{(docs.error as Error).message}</p> : !docs.data ? <div className="skeleton" />
        : !docs.data.length ? <p className="secs">Nothing yet. Upload the student handbook first: it answers the most questions.</p> : (
          <table>
            <thead><tr><th>Title</th><th>For</th><th>Status</th><th>Size</th><th>Valid until</th><th>Added</th><th /></tr></thead>
            <tbody>{docs.data.map(d => (
              <tr key={d.id}>
                <td><strong>{d.title}</strong><div className="secs">{d.filename}</div></td>
                <td><select className="field" style={{ margin: 0, padding: '4px 6px' }} aria-label={`Who can see ${d.title}`} value={d.audience}
                  onChange={e => act(() => api(`/kb/docs/${d.id}`, { method: 'PATCH', body: { audience: e.target.value }, area }), 'Saved')}>
                  {AUDIENCES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select></td>
                <td>
                  <span className={'pill ' + (d.status === 'ready' ? 'waiting_on_user' : d.status === 'failed' ? 'open' : '')}>{STATUS_LABEL[d.status]}</span>
                  {d.status === 'ready' && <div className="secs">{d.pages ? `${d.pages} pages · ` : ''}{d.chunks} passages</div>}
                  {d.error && <div className="secs" style={{ color: 'var(--danger)', maxWidth: 260 }}>{d.error}</div>}
                </td>
                <td className="secs">{size(d.size)}</td>
                <td><input className="field" style={{ margin: 0, padding: '4px 6px' }} type="date" aria-label={`${d.title} valid until`}
                  value={day(d.valid_until)} onChange={e => act(() => api(`/kb/docs/${d.id}`, { method: 'PATCH', body: { valid_until: e.target.value }, area }), 'Saved')} /></td>
                <td className="secs">{ago(d.created_ts)}</td>
                <td><div className="actions" style={{ flexWrap: 'nowrap' }}>
                  <button className="ghost" type="button" onClick={() => openDoc(d.id, null, area).catch(e => toast((e as Error).message))}>Open</button>
                  {(d.status === 'failed' || d.status === 'ready') &&
                    <button className="ghost" type="button" onClick={() => act(() => api(`/kb/docs/${d.id}/reindex`, { body: {}, area }), 'Reading it again')}>Re-read</button>}
                  {confirming === d.id
                    ? <button className="ghost" type="button" style={{ color: 'var(--danger)' }}
                        onClick={() => { setConfirming(null); act(() => api(`/kb/docs/${d.id}`, { method: 'DELETE', area }), 'Deleted') }}>Delete for good</button>
                    : <button className="ghost" type="button" onClick={() => { setConfirming(d.id); setTimeout(() => setConfirming(null), 4000) }}>Delete</button>}
                </div></td>
              </tr>
            ))}</tbody>
          </table>
        )}
    </div>

    <TestQuestion area={area} collegeId={collegeId} />
  </>
}

function Upload({ area, collegeId, onDone }: { area: Area; collegeId?: number; onDone: () => void }) {
  const toast = useToast()
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState('')
  const [audience, setAudience] = useState('all')
  const [until, setUntil] = useState('')
  const [busy, setBusy] = useState(false)
  const [key, setKey] = useState(0)  // remounts the file input to clear it
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!file) return
    const form = new FormData()
    form.append('file', file); form.append('title', title); form.append('audience', audience); form.append('valid_until', until)
    if (collegeId) form.append('college_id', String(collegeId))
    setBusy(true)
    try {
      await api('/kb/docs', { body: form, area })
      toast('Uploaded. Reading it now…')
      setFile(null); setTitle(''); setUntil(''); setKey(k => k + 1); onDone()
    } catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  return (
    <form onSubmit={submit} className="kb-upload">
      <input key={key} className="field" type="file" accept=".pdf,.docx,.txt,.md" aria-label="Document" required
        onChange={e => { const f = e.target.files?.[0] ?? null; setFile(f); if (f && !title) setTitle(f.name.replace(/\.[^.]+$/, '')) }} />
      <input className="field" placeholder="Title, e.g. Student handbook 2026" aria-label="Title" maxLength={200} value={title} onChange={e => setTitle(e.target.value)} />
      <label className="secs">Who can see it
        <select className="field" value={audience} onChange={e => setAudience(e.target.value)}>
          {AUDIENCES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      <label className="secs">Valid until (optional)
        <input className="field" type="date" value={until} onChange={e => setUntil(e.target.value)} />
      </label>
      <button className="primary" type="submit" disabled={busy || !file}>{busy ? 'Uploading…' : 'Upload'}</button>
    </form>
  )
}

function TestQuestion({ area, collegeId }: { area: Area; collegeId?: number }) {
  const [query, setQuery] = useState('')
  const [role, setRole] = useState('student')
  const [hits, setHits] = useState<KbHit[] | null>(null)
  const [err, setErr] = useState('')
  const run = async (e: FormEvent) => {
    e.preventDefault(); setErr('')
    try { setHits(await api<KbHit[]>('/kb/test', { body: { query, as_role: role, college_id: collegeId }, area })) }
    catch (x) { setErr((x as Error).message) }
  }
  return (
    <div className="panel">
      <h2>Test a question</h2>
      <p className="secs" style={{ marginTop: -4 }}>See which passages the assistant would find, as a student, parent or faculty member would see them.</p>
      <form onSubmit={run} className="actions">
        <input className="field" style={{ flex: 1, minWidth: 220 }} placeholder="e.g. how much is the hostel fee?" aria-label="Question"
          value={query} onChange={e => setQuery(e.target.value)} required minLength={2} />
        <select className="field" style={{ width: 'auto' }} aria-label="Ask as" value={role} onChange={e => setRole(e.target.value)}>
          {['student', 'parent', 'faculty', 'admin'].map(r => <option key={r} value={r}>as {r}</option>)}
        </select>
        <button className="primary" type="submit">Search</button>
      </form>
      {err && <p className="secs" style={{ color: 'var(--danger)' }}>{err}</p>}
      {hits && (hits.length ? hits.map((h, i) => (
        <div key={i} className="tmsg">
          <div className="who">[{i + 1}] {h.title}{h.page ? ` · page ${h.page}` : ''} · match {Math.round(h.similarity * 100)}%{h.word_match ? ' · words match' : ''}</div>
          {h.text.length > 500 ? h.text.slice(0, 500) + '…' : h.text}
        </div>
      )) : <p className="secs">Nothing relevant: the assistant would say it doesn't know and offer a support request. Upload a document that covers it.</p>)}
    </div>
  )
}

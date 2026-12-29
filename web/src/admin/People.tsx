// /admin/people: invite, bulk-import (CSV with a dry-run check), enable/disable, parent-student links.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { api } from '../shared/api'
import { useToast } from '../shared/toast'
import { useClasses } from './Academics'
import type { ImportResult, ParentLink, People as PeopleList, Person } from '../shared/types'

const ROLES = ['student', 'parent', 'faculty'] as const  // admins are not created here, by policy
const fld = { margin: 0, padding: '4px 6px' }
const failed = (r: unknown) => ((r as { mail_failed?: unknown[] } | null)?.mail_failed?.length ? 'Saved, but the email could not be sent' : '')
const err = { color: 'var(--danger)' }

export default function People() {
  const qc = useQueryClient()
  const toast = useToast()
  const [q, setQ] = useState('')
  const [role, setRole] = useState('')
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState<number | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  const ask = (id: number | null) => { clearTimeout(timer.current); setConfirming(id); if (id !== null) timer.current = setTimeout(() => setConfirming(null), 4000) }
  const params = new URLSearchParams(Object.entries({ role, status, q: q.trim() }).filter(([, v]) => v)).toString()
  const people = useQuery({ queryKey: ['people', params], queryFn: () => api<PeopleList>('/people' + (params ? '?' + params : '')) })
  const list = people.data?.items
  const reload = () => qc.invalidateQueries({ queryKey: ['people'] })
  const act = async (_p: Person, fn: () => Promise<unknown>, done: string) => {
    if (busy) return
    setBusy(true)
    try { toast(failed(await fn()) || done); reload() } catch (e) { toast((e as Error).message) }
    setBusy(false)
  }
  const patch = (p: Person, body: object, done: string) => act(p, () => api(`/people/${p.id}`, { method: 'PATCH', body }), done)

  return <>
    <Invite onDone={reload} />
    <Import onDone={reload} />
    <div className="panel">
      <h2>{list ? `${list.length}${people.data?.truncated ? '+' : ''} ${list.length === 1 ? 'person' : 'people'}` : 'People'}</h2>
      <div className="actions" style={{ marginBottom: 10 }}>
        <input className="field" style={{ flex: 1, minWidth: 200, margin: 0 }} type="search" placeholder="Search name or email" aria-label="Search people" value={q} onChange={e => setQ(e.target.value)} />
        <select className="field" style={{ width: 'auto', margin: 0 }} aria-label="Filter by role" value={role} onChange={e => setRole(e.target.value)}>
          <option value="">All roles</option>{ROLES.map(r => <option key={r} value={r}>{r}</option>)}
        </select>
        <select className="field" style={{ width: 'auto', margin: 0 }} aria-label="Filter by status" value={status} onChange={e => setStatus(e.target.value)}>
          <option value="">Any status</option><option value="active">Active</option><option value="invited">Invited</option><option value="disabled">Disabled</option>
        </select>
      </div>
      {people.error ? <p className="secs" style={err}>{(people.error as Error).message}</p> : !list ? <div className="skeleton" />
        : !list.length ? <p className="secs">No one matches. Invite someone above.</p> : (
          <div style={{ overflowX: 'auto' }}><table>
            <thead><tr><th>Name</th><th>Role</th><th>Class</th><th>Status</th><th /></tr></thead>
            <tbody>{list.map(p => (
              <tr key={p.id}>
                <td><strong>{p.name}</strong><div className="secs">{p.email}</div></td>
                <td>{p.role === 'admin' ? 'admin' : <select className="field" style={fld} aria-label={`Role of ${p.name}`} value={p.role} disabled={busy || p.role === 'student'}
                  onChange={e => patch(p, { role: e.target.value }, 'Saved')}>
                  {ROLES.map(r => <option key={r} value={r}>{r}</option>)}
                </select>}</td>
                <td className="secs">{[p.class_name, p.roll].filter(Boolean).join(' · ')}</td>
                <td><span className={'pill ' + (p.status === 'active' ? 'waiting_on_user' : 'open')}>{p.status}</span></td>
                <td><div className="actions" style={{ flexWrap: 'nowrap' }}>
                  {p.status === 'invited' && <button className="ghost" type="button" disabled={busy} onClick={() => act(p, () => api(`/people/${p.id}/resend`, { body: {} }), 'Invite sent')}>Resend invite</button>}
                  {p.status === 'disabled'
                  ? <button className="ghost" type="button" disabled={busy} onClick={() => patch(p, { status: 'active' }, 'Enabled')}>Enable</button>
                  : confirming === p.id
                    ? <button className="ghost" type="button" disabled={busy} style={err}
                        onClick={() => { ask(null); patch(p, { status: 'disabled' }, 'Disabled') }}>Disable for sure</button>
                    : <button className="ghost" type="button" disabled={busy} onClick={() => ask(p.id)}>Disable</button>}
                </div></td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
      {people.data?.truncated && <p className="secs">First 200 shown. Narrow your search.</p>}
    </div>
    <Links />
  </>
}

function Invite({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [f, setF] = useState({ name: '', email: '', role: 'student', class_id: '', roll: '' })
  const [busy, setBusy] = useState(false)
  const classes = useClasses()
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true)
    const body: Record<string, unknown> = { name: f.name, email: f.email, role: f.role }
    if (f.role === 'student') { if (f.class_id) body.class_id = Number(f.class_id); if (f.roll) body.roll = f.roll }
    try { toast(failed(await api('/people/invite', { body })) || 'Invited'); setF({ ...f, name: '', email: '', roll: '' }); onDone() }
    catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  return (
    <div className="panel">
      <h2>Invite someone</h2>
      <form onSubmit={submit} className="actions">
        <input className="field" style={{ margin: 0 }} placeholder="Name" aria-label="Name" required maxLength={120} value={f.name} onChange={set('name')} />
        <input className="field" style={{ margin: 0 }} type="email" placeholder="Email" aria-label="Email" required value={f.email} onChange={set('email')} />
        <select className="field" style={{ width: 'auto', margin: 0 }} aria-label="Role" value={f.role} onChange={set('role')}>
          {ROLES.map(r => <option key={r} value={r}>{r}</option>)}
        </select>
        {f.role === 'student' && <>
          <select className="field" style={{ width: 'auto', margin: 0 }} aria-label="Class" required value={f.class_id} onChange={set('class_id')}>
            <option value="" disabled>Class</option>{classes.data?.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <input className="field" style={{ margin: 0, width: 100 }} placeholder="Roll" aria-label="Roll" maxLength={40} value={f.roll} onChange={set('roll')} />
        </>}
        <button className="primary" type="submit" disabled={busy}>{busy ? 'Inviting…' : 'Invite'}</button>
      </form>
    </div>
  )
}

function Import({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [csv, setCsv] = useState('')
  const [res, setRes] = useState<ImportResult | null>(null)
  const [checked, setChecked] = useState(false)  // true only while `csv` is exactly what the clean dry run saw
  const [busy, setBusy] = useState(false)
  const cur = useRef('')  // latest csv, so a slow Check for older text is ignored
  const edit = (v: string) => { cur.current = v; setCsv(v); setChecked(false); setRes(null) }
  const run = async (dry: boolean) => {
    setBusy(true)
    try {
      const r = await api<ImportResult>(`/people/import?dry_run=${dry}`, { body: { csv } })
      if (cur.current !== csv) return setBusy(false)
      setRes(r)
      if (dry) setChecked(r.rows.every(x => x.ok))
      else { toast(`Imported ${r.created}` + (r.mail_failed?.length ? `. Invite email failed for: ${r.mail_failed.join(', ')}` : '')); setChecked(false); onDone() }
    } catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  const bad = res?.rows.filter(r => !r.ok) ?? []
  return (
    <div className="panel">
      <h2>Import from CSV</h2>
      <p className="secs" style={{ marginTop: -4 }}>Header row: name,email,role,class,roll. Check first; Import unlocks when every row is fine.</p>
      <input className="field" type="file" accept=".csv,text/csv" aria-label="CSV file"
        onChange={async e => { const f = e.target.files?.[0]; if (f) edit(await f.text()) }} />
      <textarea className="field" rows={5} placeholder="name,email,role,class,roll" aria-label="CSV text" value={csv} onChange={e => edit(e.target.value)} />
      <div className="actions">
        <button className="ghost" type="button" disabled={busy || !csv.trim()} onClick={() => run(true)}>Check</button>
        <button className="primary" type="button" disabled={busy || !checked} onClick={() => run(false)}>Import</button>
        {res && checked && <span className="secs">{res.rows.length} rows OK</span>}
      </div>
      {bad.length > 0 && (
        <table style={{ marginTop: 10 }}>
          <thead><tr><th>Line</th><th>Problem</th></tr></thead>
          <tbody>{bad.map(r => <tr key={r.line}><td>{r.line}</td><td style={err}>{r.error}</td></tr>)}</tbody>
        </table>
      )}
    </div>
  )
}

function Links() {
  const qc = useQueryClient()
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const links = useQuery({ queryKey: ['people-links'], queryFn: () => api<ParentLink[]>('/people/links') })
  const toggle = async (l: ParentLink) => {
    setBusy(true)
    try { await api(`/people/links/${l.parent_id}/${l.student_id}`, { body: { verified: !l.verified } }); toast('Saved'); qc.invalidateQueries({ queryKey: ['people-links'] }) }
    catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  return (
    <div className="panel">
      <h2>Parent links</h2>
      {links.error ? <p className="secs" style={err}>{(links.error as Error).message}</p> : !links.data ? <div className="skeleton" />
        : !links.data.length ? <p className="secs">No parent is linked to a student yet.</p> : (
          <table>
            <thead><tr><th>Parent</th><th>Student</th><th>Status</th><th /></tr></thead>
            <tbody>{links.data.map(l => (
              <tr key={`${l.parent_id}-${l.student_id}`}>
                <td>{l.parent_name}</td>
                <td>{l.student_name}{l.roll && <span className="secs"> · {l.roll}</span>}</td>
                <td><span className={'pill ' + (l.verified ? 'waiting_on_user' : 'open')}>{l.verified ? 'Verified' : 'Unverified'}</span></td>
                <td><button className="ghost" type="button" disabled={busy} onClick={() => toggle(l)}>{l.verified ? 'Unverify' : 'Verify'}</button></td>
              </tr>
            ))}</tbody>
          </table>
        )}
    </div>
  )
}

// /admin/academics: classes, subjects (with faculty), and CSV import of subjects / timetable with a dry-run check.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { api } from '../shared/api'
import { useToast } from '../shared/toast'
import type { Class, ImportResult, Subject } from '../shared/types'

const err = { color: 'var(--danger)' }
const KINDS = { subjects: 'class,subject,faculty_email', timetable: 'class,weekday,slot,subject' } as const
type Kind = keyof typeof KINDS

export const useClasses = () => useQuery({ queryKey: ['classes'], queryFn: () => api<Class[]>('/academics/classes') })

export default function Academics() {
  const qc = useQueryClient()
  const classes = useClasses()
  const [classId, setClassId] = useState('')
  const subjects = useQuery({ queryKey: ['subjects', classId], queryFn: () => api<Subject[]>('/academics/subjects' + (classId ? `?class_id=${classId}` : '')) })
  const reload = () => { qc.invalidateQueries({ queryKey: ['classes'] }); qc.invalidateQueries({ queryKey: ['subjects'] }) }
  const list = subjects.data
  return <>
    <div className="panel">
      <h2>Classes</h2>
      <AddClass onDone={reload} />
      {classes.error ? <p className="secs" style={err}>{(classes.error as Error).message}</p> : !classes.data ? <div className="skeleton" />
        : !classes.data.length ? <p className="secs">No classes yet. Add the first one above.</p> : (
          <table>
            <thead><tr><th>Class</th><th>Students</th></tr></thead>
            <tbody>{classes.data.map(c => <tr key={c.id}><td><strong>{c.name}</strong></td><td className="secs">{c.student_count}</td></tr>)}</tbody>
          </table>
        )}
    </div>
    <Import onDone={reload} />
    <div className="panel">
      <h2>{list ? `${list.length} subject${list.length === 1 ? '' : 's'}` : 'Subjects'}</h2>
      <select className="field" style={{ width: 'auto', margin: '0 0 10px' }} aria-label="Filter by class" value={classId} onChange={e => setClassId(e.target.value)}>
        <option value="">All classes</option>{classes.data?.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
      </select>
      {subjects.error ? <p className="secs" style={err}>{(subjects.error as Error).message}</p> : !list ? <div className="skeleton" />
        : !list.length ? <p className="secs">No subjects. Import them above.</p> : (
          <div style={{ overflowX: 'auto' }}><table>
            <thead><tr><th>Class</th><th>Subject</th><th>Faculty</th></tr></thead>
            <tbody>{list.map(s => <tr key={s.id}><td>{s.class_name}</td><td><strong>{s.name}</strong></td><td className="secs">{s.faculty_name ?? 'Unassigned'}</td></tr>)}</tbody>
          </table></div>
        )}
    </div>
  </>
}

function AddClass({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (busy) return
    setBusy(true)
    try { await api('/academics/classes', { body: { name: name.trim() } }); toast('Class added'); setName(''); onDone() }
    catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  return (
    <form onSubmit={submit} className="actions" style={{ marginBottom: 10 }}>
      <input className="field" style={{ margin: 0 }} placeholder="e.g. BSc CS Year 1" aria-label="New class name" required maxLength={80} value={name} onChange={e => setName(e.target.value)} />
      <button className="primary" type="submit" disabled={busy || !name.trim()}>{busy ? 'Adding…' : 'Add class'}</button>
    </form>
  )
}

function Import({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [kind, setKind] = useState<Kind>('subjects')
  const [csv, setCsv] = useState('')
  const [res, setRes] = useState<ImportResult | null>(null)
  const [checked, setChecked] = useState(false)  // true only while kind+csv are exactly what the clean dry run saw
  const [dry, setDry] = useState(true)  // res came from a dry run
  const [busy, setBusy] = useState(false)
  const cur = useRef('')  // latest kind+csv, so a slow response for older input is ignored
  const reset = (k: Kind, v: string) => { cur.current = k + '\n' + v; setKind(k); setCsv(v); setChecked(false); setRes(null) }
  const run = async (dry: boolean) => {
    if (busy) return
    const sent = kind + '\n' + csv
    setBusy(true)
    try {
      const r = await api<ImportResult>(`/academics/import?kind=${kind}&dry_run=${dry}`, { body: { csv } })
      if (cur.current !== sent) return setBusy(false)
      setRes(r); setDry(dry)
      if (dry) setChecked(r.rows.every(x => x.ok))
      else { toast(`Imported: ${r.created} new, ${r.updated ?? 0} updated`); setChecked(false); onDone() }
    } catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  const bad = res?.rows.filter(r => !r.ok) ?? []
  return (
    <div className="panel">
      <h2>Import from CSV</h2>
      <div className="actions" style={{ marginBottom: 8 }}>
        <select className="field" style={{ width: 'auto', margin: 0 }} aria-label="What to import" value={kind} onChange={e => reset(e.target.value as Kind, csv)}>
          <option value="subjects">Subjects and faculty</option><option value="timetable">Timetable</option>
        </select>
        <span className="secs">Header row: {KINDS[kind]}.{kind === 'timetable' && ' weekday is 0=Mon ... 6=Sun, or Mon..Sun.'} Check first; Import unlocks when every row is fine.</span>
      </div>
      <input className="field" type="file" accept=".csv,text/csv" aria-label="CSV file"
        onChange={async e => { const f = e.target.files?.[0]; if (f) reset(kind, await f.text()) }} />
      <textarea className="field" rows={5} placeholder={KINDS[kind]} aria-label="CSV text" value={csv} onChange={e => reset(kind, e.target.value)} />
      <div className="actions">
        <button className="ghost" type="button" disabled={busy || !csv.trim()} onClick={() => run(true)}>{busy && !checked ? 'Working…' : 'Check'}</button>
        <button className="primary" type="button" disabled={busy || !checked} onClick={() => run(false)}>Import</button>
        {res && <span className="secs">{dry ? `${checked ? res.rows.length + ' rows OK. ' : ''}Would create ${res.created}, update ${res.updated ?? 0}` : `Created ${res.created}, updated ${res.updated ?? 0}`}</span>}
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

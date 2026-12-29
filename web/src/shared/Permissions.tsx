// Feature permissions screen, shared by the support desk and the platform console.
// A user gets a feature only if their college subscribes to it AND it isn't switched off for them (plus role rules).
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useContext, useState } from 'react'
import { Dialog } from './kit'
import './permissions.css'
import { AreaContext, useApi } from './session'
import { useToast } from './toast'

type State = 'on' | 'off' | 'college' | 'n/a'
interface Matrix {
  features: { key: string; label: string; tools: string[] }[]
  colleges: { id: number; name: string; features: Record<string, boolean> }[]
}
interface UserRights { id: number; name: string; role: string; email: string | null; features: Record<string, State> }

interface Change { path: string; feature: string; enabled: boolean; who: string }
const GLYPH: Record<State, string> = { on: '✓', off: '✕', college: '🔒', 'n/a': '·' }
const WHAT: Record<State, string> = { on: 'on', off: 'switched off for this user', college: 'college not subscribed', 'n/a': 'not used by this role' }
const cellClass = (s: State) => 'pm-cell ' + (s === 'n/a' ? 'na' : s)

export default function Permissions() {
  const realm = useContext(AreaContext)
  const api = useApi()
  const toast = useToast()
  const qc = useQueryClient()
  const [collegeId, setCollegeId] = useState<number | null>(null)
  const [role, setRole] = useState('')
  const [query, setQuery] = useState('')
  const [staged, setStaged] = useState<Record<string, Change>>({})
  const [review, setReview] = useState(false)
  const [saving, setSaving] = useState(false)

  const matrix = useQuery({ queryKey: ['permissions', realm], queryFn: () => api<Matrix>('/permissions') })
  const college = matrix.data?.colleges.find(c => c.id === collegeId) ?? matrix.data?.colleges[0]
  const users = useQuery({
    queryKey: ['permissions', realm, 'users', college?.id],
    queryFn: () => api<UserRights[]>(`/permissions/colleges/${college!.id}/users`),
    enabled: !!college,
  })

  if (matrix.error) return <div className="pm-empty">Couldn't load permissions: {(matrix.error as Error).message}</div>
  if (!matrix.data || !college) return <div className="pm-empty">Loading permissions…</div>
  const label = Object.fromEntries(matrix.data.features.map(f => [f.key, f.label]))

  // Clicks are staged; nothing is saved until the diff is confirmed. Clicking a staged item again undoes it.
  const stage = (id: string, c: Change) => setStaged(m => { const n = { ...m }; if (id in n) delete n[id]; else n[id] = c; return n })
  const save = async () => {
    setSaving(true)
    let failed = ''
    const left = { ...staged }
    for (const [id, c] of Object.entries(staged)) {
      try { await api(c.path, { body: { feature: c.feature, enabled: c.enabled } }); delete left[id] } catch (e) { failed = (e as Error).message }
    }
    setStaged(left); setSaving(false)
    toast(failed ? `Some changes failed: ${failed}` : `Saved ${Object.keys(staged).length} change${Object.keys(staged).length === 1 ? '' : 's'}`)
    if (!failed) setReview(false)
    await qc.invalidateQueries({ queryKey: ['permissions', realm] })
  }
  const count = Object.keys(staged).length

  const subscribed = matrix.data.features.filter(f => college.features[f.key]).length
  const list = (users.data ?? []).filter(u => (!role || u.role === role) &&
    (!query || `${u.name} ${u.email ?? ''} ${u.id}`.toLowerCase().includes(query.toLowerCase())))

  return (
    <div>
      <div className="pm-head">
        <h2>Feature permissions</h2>
        <p>A user gets a feature only if their college subscribes to it and it isn't switched off for them. Enforced in code:
          for a locked feature the assistant sends a lock message, never an answer, even when the data exists.</p>
      </div>
      {count > 0 && (
        <div className="pm-bar" role="status">
          <span>{count} unsaved change{count === 1 ? '' : 's'}</span>
          <span className="pm-row">
            <button className="pm-btn" type="button" onClick={() => setStaged({})}>Discard</button>
            <button className="pm-btn" type="button" aria-pressed="true" onClick={() => setReview(true)}>Review and save</button>
          </span>
        </div>
      )}
      <div className="pm-row" style={{ marginBottom: 14 }}>
        {matrix.data.colleges.map(c => (
          <button key={c.id} className="pm-btn" type="button" aria-pressed={c.id === college.id} onClick={() => setCollegeId(c.id)}>{c.name}</button>
        ))}
      </div>

      <section className="pm-box">
        <h3>{college.name}: subscription</h3>
        <div className="pm-sub">{subscribed} of {matrix.data.features.length} features subscribed. Click a feature to stage a change for the whole college; review before saving.</div>
        <div className="pm-feats">
          {matrix.data.features.map(f => {
            const id = `c${college.id}:${f.key}`, was = college.features[f.key], on = id in staged ? staged[id].enabled : was
            return (
              <button key={f.key} className={'pm-feat' + (on ? ' on' : '')} type="button" aria-pressed={on} title={f.tools.join(', ')}
                disabled={saving} aria-label={`${f.label}: ${on ? 'subscribed' : 'not subscribed'}. Click to ${on ? 'unsubscribe' : 'subscribe'}.`}
                onClick={() => stage(id, { path: `/permissions/colleges/${college.id}`, feature: f.key, enabled: !was, who: college.name })}>
                {f.label}<small>{on ? '✓ Subscribed' : '🔒 Not subscribed'}{id in staged ? ' · unsaved' : ''}</small>
              </button>
            )
          })}
        </div>
      </section>

      <section className="pm-box">
        <h3>Users and their rights</h3>
        <div className="pm-sub">Click ✓ or ✕ to stage a change for one person; review before saving. 🔒 needs the college subscription first.</div>
        <div className="pm-row">
          <select className="pm-field" aria-label="Filter by role" value={role} onChange={e => setRole(e.target.value)}>
            {[['', 'All roles'], ['admin', 'Admins'], ['faculty', 'Faculty'], ['student', 'Students'], ['parent', 'Parents']]
              .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <input className="pm-field" type="search" placeholder="Search name, email or id" aria-label="Search users"
            value={query} onChange={e => setQuery(e.target.value)} />
        </div>
        <div className="pm-legend">
          {(Object.keys(GLYPH) as State[]).map(k => (
            <span key={k}><span className={cellClass(k)} style={{ display: 'inline-grid', placeItems: 'center' }}>{GLYPH[k]}</span> {WHAT[k]}</span>
          ))}
        </div>
        {!users.data ? <div className="pm-empty">Loading users…</div> : !list.length ? <div className="pm-empty">No users match.</div> : (
          <div className="pm-scroll">
            <table className="pm-table">
              <thead><tr><th>User ({list.length})</th>{matrix.data.features.map(f => <th key={f.key} title={f.label}>{f.label}</th>)}</tr></thead>
              <tbody>
                {list.map(u => (
                  <tr key={u.id}>
                    <td className="pm-who"><span>{u.name}</span><span className="pm-role">{u.role}</span><small>#{u.id} · {u.email ?? ''}</small></td>
                    {matrix.data!.features.map(f => {
                      const id = `u${u.id}:${f.key}`, was = u.features[f.key], st: State = id in staged ? (staged[id].enabled ? 'on' : 'off') : was
                      const editable = was === 'on' || was === 'off'
                      return (
                        <td key={f.key}>
                          <button className={cellClass(st) + (id in staged ? ' staged' : '')} type="button" disabled={!editable || saving}
                            title={`${f.label}: ${WHAT[st]}`} aria-label={`${f.label} for ${u.name}: ${WHAT[st]}`}
                            onClick={() => stage(id, { path: `/permissions/users/${u.id}`, feature: f.key, enabled: was === 'off', who: u.name })}>{GLYPH[st]}</button>
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {review && (
        <Dialog title="Review changes" onClose={() => setReview(false)}>
          <h2>Review {count} change{count === 1 ? '' : 's'}</h2>
          <ul>{Object.entries(staged).map(([id, c]) => (
            <li key={id}>{c.who}: {label[c.feature]} <b>{c.enabled ? 'off → on' : 'on → off'}</b></li>
          ))}</ul>
          <div className="kit-row">
            <button className="kit-btn" type="button" onClick={() => setReview(false)}>Back</button>
            <button className="kit-btn primary" type="button" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Confirm and save'}</button>
          </div>
        </Dialog>
      )}
    </div>
  )
}

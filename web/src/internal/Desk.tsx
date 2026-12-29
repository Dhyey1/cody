// Internal team: the support desk (inbox, unanswered questions, colleges, permissions).
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Live, Overlays, useKeys, useLive } from '../shared/kit'
import Permissions from '../shared/Permissions'
import { useApi } from '../shared/session'
import { ArticleForm, TicketRow, TicketThread } from '../shared/support'
import { useToast } from '../shared/toast'
import type { Me, OpsOverview, Ticket, TicketDetail } from '../shared/types'

type Tab = 'inbox' | 'unanswered' | 'colleges' | 'permissions'
const TABS: [Tab, string][] = [['inbox', 'Support inbox'], ['unanswered', 'Unanswered questions'], ['colleges', 'Colleges'], ['permissions', 'Permissions']]
const FILTERS: [string, string][] = [['open', 'Open'], ['waiting_on_user', 'Waiting on user'], ['resolved', 'Resolved'], ['', 'All']]

export default function Desk({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  return (
    <div className="ua">
      <header>
        <div className="brand"><i aria-hidden="true" />campus-agent <span className="secs" style={{ marginLeft: 6 }}>support desk</span></div>
        <span className="secs">{me.name} · {me.staff_role}</span>
        {(me.staff_role === 'engineer' || me.staff_role === 'owner') && <Link className="ghost" to="/internal/console">Platform console</Link>}
        <button className="ghost" onClick={onSignOut}>Sign out</button>
      </header>
      <div className="app noside">
        <main id="scroller"><div className="col wide"><DeskBody /></div></main>
      </div>
    </div>
  )
}

function DeskBody() {
  const toast = useToast()
  const api = useApi()
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab>('inbox')
  const [filter, setFilter] = useState('open')
  const [openId, setOpenId] = useState<number | null>(null)
  const [mine, setMine] = useState(false)
  const [late, setLate] = useState(false)
  const [college, setCollege] = useState('')
  const [q, setQ] = useState('')
  const [cur, setCur] = useState(0)
  const [viewed, setViewed] = useState<Set<number>>(new Set())
  const search = useRef<HTMLInputElement>(null)
  const live = useLive(30000)
  // "new" = changed since the last time the desk was closed (first visit: nothing is new)
  const [since] = useState(() => { try { const v = localStorage.getItem('desk-seen'); return v ? +v : Infinity } catch { return Infinity } })
  useEffect(() => {
    const save = () => { try { localStorage.setItem('desk-seen', String(Date.now() / 1000)) } catch { /* private mode */ } }
    addEventListener('pagehide', save)
    return () => { removeEventListener('pagehide', save); save() }
  }, [])
  const overview = useQuery({ queryKey: ['ops-overview'], queryFn: () => api<OpsOverview>('/ops/overview'), enabled: tab !== 'permissions', refetchInterval: live.every })
  const tickets = useQuery({ queryKey: ['desk-tickets', filter], queryFn: () => api<Ticket[]>('/tickets' + (filter ? `?status=${filter}` : '')), enabled: tab === 'inbox', refetchInterval: live.every })
  const detail = useQuery({ queryKey: ['desk-ticket', openId], queryFn: () => api<TicketDetail>(`/tickets/${openId}`), enabled: !!openId, refetchInterval: live.every })
  const refresh = () => qc.invalidateQueries({ predicate: q => ['desk-tickets', 'desk-ticket', 'ops-overview'].includes(q.queryKey[0] as string) })
  const needle = q.trim().toLowerCase()
  const list = (tickets.data ?? []).filter(t => (!mine || t.assigned_to_me) && (!late || t.overdue) && (!college || t.college === college) &&
    (!needle || `${t.summary} ${t.subject ?? ''} ${t.requester} ${t.college ?? ''} ${t.category_label}`.toLowerCase().includes(needle)))
  const at = Math.min(cur, Math.max(list.length - 1, 0))
  useEffect(() => { document.querySelector('.trow[aria-current="true"]')?.scrollIntoView({ block: 'nearest' }) }, [at, list.length])
  const open = (id: number) => { setOpenId(id); setViewed(v => new Set(v).add(id)) }
  const resolve = async () => {
    if (tab !== 'inbox' || !openId || detail.data?.ticket.status === 'resolved') return
    try { await api(`/tickets/${openId}/status`, { body: { status: 'resolved' } }); toast('Updated'); refresh() } catch (e) { toast((e as Error).message) }
  }
  useKeys({
    j: () => setCur(Math.min(at + 1, list.length - 1)), k: () => setCur(Math.max(at - 1, 0)),
    Enter: () => list[at] && open(list[at].id), e: resolve,
    '/': () => search.current?.focus(),
    r: () => document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Reply"]')?.focus(), R: refresh,
  })

  const o = overview.data, m = o?.support
  const stats = m && (
    <div className="stats">
      {([[m.open, 'open'], [m.waiting_on_user, 'waiting on user'], [m.new_7d, 'new this week'],
        [m.median_first_response_min == null ? '–' : m.median_first_response_min + ' min', 'median first reply'],
        [m.solved_without_a_person_pct == null ? '–' : m.solved_without_a_person_pct + '%', 'chats solved without a person']] as [string | number, string][])
        .map(([v, l]) => <div key={l} className="stat"><b>{v}</b><span>{l}</span></div>)}
    </div>
  )
  const switchCollege = async (id: number, body: object) => {
    try { await api(`/ops/colleges/${id}`, { body }); toast('Saved'); refresh() } catch (e) { toast((e as Error).message) }
  }

  const items = [
    ...TABS.map(([k, l]) => ({ label: l, hint: 'tab', run: () => setTab(k) })),
    ...(o?.colleges ?? []).map(c => ({ label: c.name, hint: 'college: filter inbox', run: () => { setCollege(c.name); setTab('inbox') } })),
    ...(tickets.data ?? []).map(t => ({ label: `#${t.id} ${t.summary}`, hint: t.college, run: () => { setTab('inbox'); open(t.id) } })),
  ]
  const retry = (e: unknown, f: () => unknown) => <p className="secs" role="alert">Couldn't load: {(e as Error).message} <button className="ghost" type="button" onClick={() => f()}>Retry</button></p>

  return <>
    <Overlays items={items} keys={[['j / k', 'Next / previous request'], ['Enter', 'Open request'], ['e', 'Resolve open request'], ['/', 'Search requests'], ['r', 'Reply'], ['Shift+R', 'Refresh']]} />
    {tab !== 'permissions' && (
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
        <Live live={live} at={Math.max(overview.dataUpdatedAt, tickets.dataUpdatedAt)} busy={overview.isFetching || tickets.isFetching} onRefresh={refresh} />
      </div>
    )}
    <div className="tabs">
      {TABS.map(([k, l]) => <button key={k} className="ghost" type="button" aria-pressed={tab === k} onClick={() => setTab(k)}>{l}</button>)}
    </div>
    {tab === 'permissions' ? <Permissions /> : !o ? (overview.error ? retry(overview.error, overview.refetch) : <div className="skeleton" />) : <>
      {stats}
      {tab === 'inbox' && <>
        <div className="tabs">
          {FILTERS.map(([k, l]) => <button key={k} className="ghost" type="button" aria-pressed={filter === k} onClick={() => setFilter(k)}>{l}</button>)}
        </div>
        <div className="tabs">
          <button className="ghost" type="button" aria-pressed={mine} onClick={() => setMine(!mine)}>Mine</button>
          <button className="ghost" type="button" aria-pressed={late} onClick={() => setLate(!late)}>Overdue</button>
          {college && <button className="ghost" type="button" aria-label={`Clear college filter ${college}`} onClick={() => setCollege('')}>{college} ✕</button>}
        </div>
        <input ref={search} className="field" type="search" aria-label="Search requests" placeholder="Search subject, requester or college   ( / )" value={q} onChange={e => setQ(e.target.value)} />
        <div className="split">
          <div className="tlist">
            {tickets.error ? retry(tickets.error, tickets.refetch) : tickets.isLoading ? <div className="skeleton" /> : null}
            {list.map((t, i) => <TicketRow key={t.id} t={t} role="ops" onOpen={open} current={i === at} fresh={t.updated_ts > since && !viewed.has(t.id)} />)}
            {tickets.data && !list.length && <p className="secs">{tickets.data.length ? 'No request matches these filters.' : 'Nothing here.'}</p>}
          </div>
          <div className="panel">
            {detail.data && openId ? <TicketThread key={openId} d={detail.data} role="ops" onChange={refresh} />
              : detail.error && openId ? retry(detail.error, detail.refetch)
              : openId && detail.isLoading ? <div className="skeleton" />
              : <p className="secs">{list.length ? 'Pick a request on the left. Keys: j / k, Enter, e to resolve, ? for all.' : 'Nothing here.'}</p>}
          </div>
        </div>
      </>}
      {tab === 'unanswered' && (
        <div className="panel">
          <h2>Questions the assistant couldn't answer</h2>
          <p className="secs">Write the answer once and the assistant uses it from then on.</p>
          {o.unanswered.length ? o.unanswered.map((u, i) => (
            <div key={i} style={{ marginTop: 12 }}><div>[{u.role}] {u.question}</div><ArticleForm question={u.question} answer="" collegeId={u.college_id} /></div>
          )) : <p>None yet.</p>}
        </div>
      )}
      {tab === 'colleges' && (
        <div className="panel">
          <h2>Colleges · model {o.model}</h2>
          <table>
            <thead><tr>{['College', 'Assistant', 'Exam lock', 'Msgs 7d', '👍', '👎'].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{o.colleges.map(c => (
              <tr key={c.id}>
                <td><button className="ghost" type="button" title="Show this college's requests" onClick={() => { setCollege(c.name); setTab('inbox') }}>{c.name}</button></td>
                <td><button className="ghost" type="button" onClick={() => switchCollege(c.id, { ai_enabled: !c.ai_enabled })}>{c.ai_enabled ? 'On' : 'Off'}</button></td>
                <td><button className="ghost" type="button" onClick={() => switchCollege(c.id, { exam_lock_minutes: c.exam_locked ? 0 : 60 })}>{c.exam_locked ? 'Locked · unlock' : 'Lock 60 min'}</button></td>
                <td>{c.messages_7d}</td><td>{c.thumbs_up}</td><td>{c.thumbs_down}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </>}
  </>
}

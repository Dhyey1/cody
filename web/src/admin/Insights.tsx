// /admin/insights: usage, feedback, top tools, unanswered questions and support-desk health for 7/30/90 days.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../shared/api'
import { ago } from '../shared/time'
import type { Insights as Data } from '../shared/types'

const mins = (m: number | null) => m == null ? 'n/a' : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1)} h`

export default function Insights() {
  const [days, setDays] = useState(30)
  const q = useQuery({ queryKey: ['insights', days], queryFn: () => api<Data>(`/insights?days=${days}`), placeholderData: keepPreviousData })
  const d = q.data
  const up = d?.messages.thumbs_up, down = d?.messages.thumbs_down
  const votes = (up ?? 0) + (down ?? 0)  // null = too few votes
  return <>
    <div className="panel">
      <h2>Insights</h2>
      <select className="field" style={{ width: 'auto', margin: '0 0 10px' }} aria-label="Time range" value={days} onChange={e => setDays(+e.target.value)}>
        {[7, 30, 90].map(n => <option key={n} value={n}>Last {n} days</option>)}
      </select>
      {q.error ? <p className="secs" style={{ color: 'var(--danger)' }}>{(q.error as Error).message} <button className="ghost" type="button" onClick={() => q.refetch()}>Retry</button></p>
        : !d ? <div className="skeleton" />
        : !d.messages.total && !d.tickets.open && !d.tickets.resolved && !d.tickets.waiting_on_user ? <p className="secs">No activity in this period yet.</p> : <>
          <div className="stats">
            <div className="stat"><b>{d.users.active} / {d.users.total}</b><span>Active users</span></div>
            <div className="stat"><b>{d.messages.total}</b><span>Messages</span></div>
            <div className="stat">{up == null || down == null || !votes ? <><b>n/a</b><span>too few votes</span></> : <><b>{Math.round(up / votes * 100)}%</b><span>helpful {up} · not {down}</span></>}</div>
            <div className="stat"><b>{d.tickets.open}</b><span>Open tickets · all time</span></div>
            <div className="stat"><b>{mins(d.tickets.median_first_response_min)}</b><span>Median first response · {d.days} days</span></div>
            <div className="stat"><b style={d.tickets.over_sla ? { color: 'var(--danger)' } : undefined}>{d.tickets.over_sla}</b><span>Over SLA · all time</span></div>
          </div>
          <h3>Messages per day</h3>
          <Bars rows={d.per_day} />
        </>}
    </div>
    {d && <>
      <div className="panel">
        <h2>Top tools</h2>
        {d.top_tools.length ? <div style={{ overflowX: 'auto' }}><table><thead><tr><th>Tool</th><th>Uses</th></tr></thead>
          <tbody>{d.top_tools.map(t => <tr key={t.tool}><td>{t.tool}</td><td className="secs">{t.count}</td></tr>)}</tbody></table></div>
          : <p className="secs">No tools used in this period.</p>}
      </div>
      <div className="panel">
        <h2>Unanswered questions</h2>
        <p className="secs" style={{ marginTop: -4 }}>Questions the assistant couldn't answer, asked 2+ times</p>
        {d.unanswered.length ? <div style={{ overflowX: 'auto' }}><table><thead><tr><th>Question</th><th>Times</th><th>Last seen</th></tr></thead>
          <tbody>{d.unanswered.map((u, i) => <tr key={i}><td>{u.text}</td><td className="secs">{u.count}</td><td className="secs">{ago(u.last_ts)}</td></tr>)}</tbody></table></div>
          : <p className="secs">Nothing unanswered. Every question found an answer.</p>}
      </div>
    </>}
  </>
}

/** Per-day bars: SVG stretches, axis labels are HTML so they stay 12px at any width. Hover title per bar. */
function Bars({ rows }: { rows: Data['per_day'] }) {
  if (!rows.length) return <p className="secs">No days to show.</p>
  const max = Math.max(1, ...rows.map(r => r.messages)), W = 600, H = 110, step = W / rows.length
  const lab = { fontSize: 12, color: 'var(--muted)' }
  return <div role="img" aria-label={`Messages per day, peak ${max}`}>
    <div style={{ display: 'flex', gap: 6 }}>
      <div style={{ ...lab, display: 'flex', flexDirection: 'column', justifyContent: 'space-between', textAlign: 'right', minWidth: 24 }}><span>{max}</span><span>0</span></div>
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" style={{ flex: 1, minWidth: 0, height: H, borderBottom: '1px solid var(--line)' }}>
        {rows.map((r, i) => { const h = r.messages / max * (H - 4); return <rect key={r.date} x={i * step + 1} width={Math.max(1, step - 2)} y={H - h} height={h} fill="var(--accent)">
          <title>{r.date}: {r.messages} message{r.messages === 1 ? '' : 's'}</title></rect> })}
      </svg>
    </div>
    <div style={{ ...lab, display: 'flex', justifyContent: 'space-between', paddingLeft: 30 }}><span>{rows[0].date.slice(5)}</span><span>{rows[rows.length - 1].date.slice(5)}</span></div>
  </div>
}

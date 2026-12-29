// Internal team: the platform console (health, APIs, logs, permissions, model, jobs). Engineers and owners only.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent, type ReactNode } from 'react'
import { Link, NavLink, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { api } from '../shared/api'
import '../shared/console.css'
import { Dialog, Live, Overlays, Spark, useKeys, useLive } from '../shared/kit'
import Permissions from '../shared/Permissions'
import { useToast } from '../shared/toast'
import type { Me } from '../shared/types'

const capi = <T,>(path: string, body?: unknown) => api<T>('/console' + path, { body, area: 'staff' })

const fmtBytes = (b?: number) => b == null ? '–' : b < 1024 ? b + ' B' : b < 1048576 ? (b / 1024).toFixed(1) + ' KB'
  : b < 1073741824 ? (b / 1048576).toFixed(1) + ' MB' : (b / 1073741824).toFixed(1) + ' GB'
const fmtMs = (m?: number | null) => m == null ? '–' : m >= 1000 ? (m / 1000).toFixed(2) + ' s' : Math.round(m) + ' ms'
const fmtDur = (s: number) => { const d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60)
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m ${s % 60}s` }
const ago = (ts?: number | null) => { if (!ts) return '–'; const s = Math.max(0, Date.now() / 1000 - ts)
  return s < 60 ? Math.round(s) + 's ago' : s < 3600 ? Math.round(s / 60) + 'm ago' : s < 86400 ? Math.round(s / 3600) + 'h ago' : Math.round(s / 86400) + 'd ago' }
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString()

interface LLMConfig { base_url: string; model: string; temperature: number; max_tokens: number; turn_timeout: number; api_key_set: boolean }
interface Breaker { open: boolean; open_for_s: number; recent_failures: number }
interface Health {
  status: 'ok' | 'degraded'
  app: { uptime_s: number; pid: number; python: string; host: string; os: string; requests: number; errors_5xx: number }
  db: { path: string; size_bytes: number; ping_ms: number; journal_mode: string; rows: Record<string, number>; disk_free_bytes: number; disk_total_bytes: number }
  llm: { reachable: boolean; ms: number; models?: string[]; model_available?: boolean; error?: string; breaker: Breaker; config: LLMConfig }
}
interface ApiRow { method: string; path: string; name: string; auth: string; doc: string; count: number; errors_4xx: number; errors_5xx: number; p50_ms: number | null; p95_ms: number | null; last_ts: number | null }
interface Call { ts: number; ms: number; ok: boolean; model: string; error?: string; tool_calls?: number; prompt_tokens?: number | null; completion_tokens?: number | null }
interface LLMStatus { config: LLMConfig; breaker: Breaker; calls: Call[]; summary: { calls: number; failed: number; p50_ms: number | null; p95_ms: number | null; completion_tokens: number } }

interface ReqLog { ts: number; method: string; path: string; status: number; ms: number }
interface AuditLog { ts: number; user_id: number | null; college_id: number | null; role: string | null; action: string; detail: string; allowed: number }
const useLogs = (every: number | false) => useQuery({ queryKey: ['console', 'logs'], refetchInterval: every,
  queryFn: () => capi<{ requests: ReqLog[]; audit: AuditLog[] }>('/logs') })
const pct = (a: number[], p: number) => a.length ? [...a].sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(p * a.length))] : null

const NAV: [string, [string, string, string][]][] = [
  ['Monitor', [['overview', '◉', 'Overview'], ['apis', '⇄', 'APIs'], ['logs', '≡', 'Logs']]],
  ['Configure', [['permissions', '⚿', 'Permissions'], ['model', '✦', 'Model'], ['jobs', '⏱', 'Jobs']]],
]

export default function Console({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  if (me.staff_role !== 'engineer' && me.staff_role !== 'owner') return (
    <div className="cs"><div className="login"><form>
      <div className="logo" aria-hidden="true">PC</div>
      <h1>Platform console</h1>
      <p>The console is for engineers and owners. You're signed in as {me.name} ({me.staff_role}).</p>
      <Link className="btn primary" to="/internal/desk" style={{ display: 'block', textAlign: 'center', textDecoration: 'none' }}>Go to the support desk</Link>
    </form></div></div>
  )
  return <Shell me={me} onSignOut={onSignOut} />
}

function Shell({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const refresh = () => qc.invalidateQueries({ queryKey: ['console'] })
  useKeys({ r: refresh, '/': () => document.querySelector<HTMLInputElement>('.cs main input[type=search]')?.focus() })
  const items = [...NAV.flatMap(([, xs]) => xs).map(([id, , label]) => ({ label, hint: 'section', run: () => nav(`/internal/console/${id}`) })),
    { label: 'Support desk', hint: 'page', run: () => nav('/internal/desk') }]
  return (
    <div className="cs" style={{ height: '100dvh' }}>
      <Overlays items={items} keys={[['r', 'Refresh this page'], ['/', 'Focus the search box']]} />
      <div className="shell">
        <TopBar me={me} onOut={onSignOut} />
        <nav aria-label="Console sections">
          {NAV.map(([group, items]) => <div key={group} style={{ display: 'contents' }}>
            <h2>{group}</h2>
            {items.map(([id, icon, label]) => (
              <NavLink key={id} to={`/internal/console/${id}`}><span aria-hidden="true">{icon}</span>{label}</NavLink>
            ))}
          </div>)}
        </nav>
        <main>
          <Routes>
            <Route index element={<Navigate to="overview" replace />} />
            <Route path="overview" element={<Overview />} />
            <Route path="apis" element={<Apis />} />
            <Route path="logs" element={<Logs />} />
            <Route path="permissions" element={<Permissions />} />
            <Route path="model" element={<Model />} />
            <Route path="jobs" element={<Jobs />} />
          </Routes>
        </main>
      </div>
    </div>
  )
}

function TopBar({ me, onOut }: { me: Me; onOut: () => void }) {
  const h = useQuery({ queryKey: ['console', 'health'], queryFn: () => capi<Health>('/health'), refetchInterval: 10000 })
  const status = h.data?.status
  return (
    <div className="top">
      <div className="brand"><div className="logo" aria-hidden="true">PC</div>campus-agent <small>platform console</small></div>
      <span className="muted" style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 13 }}>
        <i className={'dot ' + (status ?? (h.error ? 'degraded' : ''))} />
        {status === 'ok' ? 'All systems normal' : status === 'degraded' ? 'Degraded' : h.error ? 'Unreachable' : '…'}
      </span>
      <Link to="/internal/desk" className="toplink">Support desk</Link>
      <span className="muted" style={{ fontSize: 13 }}>{me.name}</span>
      <button type="button" onClick={onOut}>Sign out</button>
    </div>
  )
}

const Head = ({ title, sub, children }: { title: string; sub: string; children?: ReactNode }) => (
  <div className="pagehead"><div className="grow"><h1>{title}</h1><p>{sub}</p></div>{children}</div>
)
const Card = ({ k, v, s, children }: { k: string; v: ReactNode; s?: ReactNode; children?: ReactNode }) => (
  <div className="card"><div className="k">{k}</div><div className="v">{v}</div>{s && <div className="s">{s}</div>}{children}</div>
)
const Panel = ({ title, tools, children }: { title: string; tools?: ReactNode; children: ReactNode }) => (
  <section className="panel"><header><h2>{title}</h2>{tools}</header>{children}</section>
)
type Key = string | number | null
/** `keys` (one row of sort values per row) makes the headers sortable; `onRow` makes rows clickable. */
function Table({ cols, rows, keys, onRow, empty = 'Nothing yet.' }: { cols: [string, boolean?][]; rows: ReactNode[][]; keys?: Key[][]; onRow?: (i: number) => void; empty?: string }) {
  const [sort, setSort] = useState<{ c: number; d: 1 | -1 } | null>(null)
  if (!rows.length) return <div className="empty">{empty}</div>
  const order = rows.map((_, i) => i)
  if (keys && sort) order.sort((a, b) => {
    const x = keys[a][sort.c], y = keys[b][sort.c]
    return x == null || y == null ? (x == null ? 1 : 0) - (y == null ? 1 : 0) : (x < y ? -1 : x > y ? 1 : 0) * sort.d
  })
  return (
    <div className="flush"><table>
      <thead><tr>{cols.map(([l, n], j) => (
        <th key={l} className={n ? 'num' : undefined} aria-sort={sort?.c === j ? (sort.d > 0 ? 'ascending' : 'descending') : undefined}>
          {keys ? <button type="button" onClick={() => setSort(sort?.c === j ? { c: j, d: sort.d > 0 ? -1 : 1 } : { c: j, d: 1 })}>{l}{sort?.c === j ? (sort.d > 0 ? ' ▲' : ' ▼') : ''}</button> : l}
        </th>))}</tr></thead>
      <tbody>{order.map(i => (
        <tr key={i} tabIndex={onRow ? 0 : undefined} onClick={onRow && (() => onRow(i))} onKeyDown={onRow && (e => { if (e.key === 'Enter') onRow(i) })}>
          {rows[i].map((c, j) => <td key={j} className={cols[j][1] ? 'num' : undefined}>{c}</td>)}
        </tr>))}</tbody>
    </table></div>
  )
}
const Loading = ({ q }: { q: { error: Error | null; refetch: () => unknown } }) => q.error
  ? <div className="banner degraded" role="alert">Couldn't load: <span>{q.error.message}</span><button className="btn" type="button" onClick={() => q.refetch()}>Retry</button></div>
  : <div className="empty">Loading…</div>

function Overview() {
  const live = useLive(10000)
  const q = useQuery({ queryKey: ['console', 'health'], queryFn: () => capi<Health>('/health'), refetchInterval: live.every })
  const lg = useLogs(live.every)
  const j = q.data
  if (!j) return <Loading q={q} />
  const m = j.llm, b = m.breaker, used = 1 - j.db.disk_free_bytes / j.db.disk_total_bytes
  return <>
    <Head title="Overview" sub="Live health of the app, database and model server. Refreshes every 10 s.">
      <Live cls="btn" live={live} at={q.dataUpdatedAt} busy={q.isFetching} onRefresh={() => { q.refetch(); lg.refetch() }} />
    </Head>
    <div className={'banner ' + j.status}>{j.status === 'ok' ? '●  Operational' : '▲  Degraded'}
      <span>{j.status === 'ok' ? 'Model reachable and the circuit breaker is closed.'
        : !m.reachable ? `Model server not reachable at ${m.config.base_url}. Quick replies and the support desk still work.`
        : `Circuit breaker open for ${b.open_for_s}s after repeated model failures.`}</span>
    </div>
    <div className="cards">
      <Card k="Uptime" v={fmtDur(j.app.uptime_s)} s={`pid ${j.app.pid} · Python ${j.app.python}`} />
      <Card k="Requests" v={j.app.requests.toLocaleString()} s={`${j.app.errors_5xx} server errors since start`} />
      <Card k="Model" v={m.reachable ? fmtMs(m.ms) : 'down'} s={m.reachable ? (m.model_available ? `${m.config.model} loaded` : `${m.config.model} not on server`) : m.error} />
      <Card k="Circuit breaker" v={b.open ? 'Open' : 'Closed'} s={b.open ? `retry in ${b.open_for_s}s` : `${b.recent_failures} recent failures`} />
      <Card k="Database" v={fmtBytes(j.db.size_bytes)} s={`ping ${fmtMs(j.db.ping_ms)} · ${j.db.journal_mode}`} />
      <Card k="Disk" v={fmtBytes(j.db.disk_free_bytes) + ' free'} s={`${(used * 100).toFixed(0)}% of ${fmtBytes(j.db.disk_total_bytes)} used`}>
        <div className="bar"><i style={{ width: `${(used * 100).toFixed(1)}%` }} /></div>
      </Card>
    </div>
    {lg.data && <Traffic reqs={lg.data.requests} />}
    <div className="two">
      <Panel title="Model server" tools={<Link className="btn" to="/internal/console/model" style={{ textDecoration: 'none' }}>Configure</Link>}>
        <div className="body"><div className="form">
          <label>Endpoint</label><code>{m.config.base_url}</code>
          <label>Model</label><code>{m.config.model}</code>
          <label>Temperature</label><span>{m.config.temperature}</span>
          <label>Max tokens</label><span>{m.config.max_tokens}</span>
          <label>Turn timeout</label><span>{m.config.turn_timeout} s</span>
          <label>On server</label><span className="muted">{m.models?.length ? m.models.join(', ') : '–'}</span>
        </div></div>
      </Panel>
      <Panel title="Database tables" tools={<span className="faint mono" style={{ fontSize: 11.5, overflowWrap: 'anywhere' }}>{j.db.path}</span>}>
        <Table cols={[['Table'], ['Rows', true]]} keys={Object.entries(j.db.rows)} rows={Object.entries(j.db.rows).map(([t, n]) => [<code>{t}</code>, n.toLocaleString()])} />
      </Panel>
    </div>
    <Panel title="Host"><div className="body muted">{j.app.host} · {j.app.os}</div></Panel>
  </>
}

/** Request rate, error rate and latency from the last 200 requests in /logs. */
function Traffic({ reqs }: { reqs: ReqLog[] }) {
  const now = Date.now() / 1000
  const win = reqs.filter(r => r.ts > now - 1800).sort((a, b) => a.ts - b.ts)
  const perMin = Array.from({ length: 30 }, (_, i) => win.filter(r => Math.floor((now - r.ts) / 60) === 29 - i).length)
  const errs = win.filter(r => r.status >= 500).length
  const ms = win.map(r => r.ms)
  return (
    <div className="cards">
      <Card k="Requests / min" v={(win.filter(r => r.ts > now - 300).length / 5).toFixed(1)} s={`${win.length} in the last 30 min`}><Spark v={perMin} label="Requests per minute, last 30 minutes" /></Card>
      <Card k="Error rate" v={win.length ? (100 * errs / win.length).toFixed(1) + '%' : '–'} s={`${errs} server errors (5xx)`} />
      <Card k="Latency p50" v={fmtMs(pct(ms, .5))} s={`p95 ${fmtMs(pct(ms, .95))}`}><Spark v={ms.slice(-60)} label="Latency of the last requests" /></Card>
    </div>
  )
}

function Apis() {
  const q = useQuery({ queryKey: ['console', 'apis'], queryFn: () => capi<ApiRow[]>('/apis') })
  const [f, setF] = useState('')
  if (!q.data) return <Loading q={q} />
  const list = q.data.filter(r => !f || `${r.method} ${r.path} ${r.auth} ${r.name}`.toLowerCase().includes(f.toLowerCase()))
  return <>
    <Head title="APIs" sub="Every HTTP endpoint, who may call it, and its traffic since the server started.">
      <input className="field" style={{ width: 260 }} type="search" placeholder="Filter by path, auth or method" aria-label="Filter APIs" value={f} onChange={e => setF(e.target.value)} />
      <button className="btn" type="button" onClick={() => q.refetch()}>Refresh</button>
    </Head>
    <Panel title={`${list.length} endpoints`}>
      <Table keys={list.map(r => [r.method, r.path, r.auth, r.count, r.errors_4xx, r.errors_5xx, r.p50_ms, r.p95_ms, r.last_ts])}
        cols={[['Method'], ['Path'], ['Auth'], ['Calls', true], ['4xx', true], ['5xx', true], ['p50', true], ['p95', true], ['Last call', true]]}
        rows={list.map(r => [
          <span className={'pill ' + r.method}>{r.method}</span>,
          <div><code>{r.path}</code>{r.doc && <div className="faint" style={{ fontSize: 12 }}>{r.doc}</div>}</div>,
          <span className="pill">{r.auth}</span>, r.count.toLocaleString(),
          r.errors_4xx ? <span style={{ color: 'var(--warn)' }}>{r.errors_4xx}</span> : '0',
          r.errors_5xx ? <span style={{ color: 'var(--danger)', fontWeight: 600 }}>{r.errors_5xx}</span> : '0',
          fmtMs(r.p50_ms), fmtMs(r.p95_ms), ago(r.last_ts)])} />
    </Panel>
  </>
}

function Logs() {
  const toast = useToast()
  const live = useLive(5000)
  const q = useLogs(live.every)
  const [errorsOnly, setErrorsOnly] = useState(false)
  const [cls, setCls] = useState('')
  const [f, setF] = useState('')
  const [sel, setSel] = useState<object | null>(null)
  if (!q.data) return <Loading q={q} />
  const status = (c: number) => <span className={'pill ' + (c >= 500 ? 'bad' : c >= 400 ? 'mid' : 'ok')}>{c}</span>
  const n = f.trim().toLowerCase()
  const reqs = q.data.requests.filter(r => (!errorsOnly || r.status >= 400) && (!cls || String(r.status)[0] === cls) && (!n || r.path.toLowerCase().includes(n)))
  const audit = q.data.audit.filter(a => !n || `${a.action} ${a.detail}`.toLowerCase().includes(n))
  const copy = () => navigator.clipboard.writeText(JSON.stringify(sel, null, 2)).then(() => toast('Copied'), () => toast("Couldn't copy"))
  return <>
    <Head title="Logs" sub="Last 200 requests (path and status only, no bodies) and the last 200 audit entries. Live tail refreshes every 5 s.">
      <input className="field" style={{ width: 220 }} type="search" placeholder="Filter by path or action" aria-label="Filter logs" value={f} onChange={e => setF(e.target.value)} />
      <select className="field" style={{ width: 120 }} aria-label="Status class" value={cls} onChange={e => setCls(e.target.value)}>
        <option value="">Any status</option>{['2', '3', '4', '5'].map(c => <option key={c} value={c}>{c}xx</option>)}
      </select>
      <Live cls="btn" live={live} at={q.dataUpdatedAt} busy={q.isFetching} onRefresh={() => q.refetch()} />
    </Head>
    <Panel title="Requests" tools={<div className="row">
      <button className="btn" type="button" aria-pressed={!errorsOnly} onClick={() => setErrorsOnly(false)}>All</button>
      <button className="btn" type="button" aria-pressed={errorsOnly} onClick={() => setErrorsOnly(true)}>Errors only</button>
    </div>}>
      <Table cols={[['Time'], ['Method'], ['Path'], ['Status'], ['Latency', true]]} empty="No requests match." onRow={i => setSel(reqs[i])}
        keys={reqs.map(r => [r.ts, r.method, r.path, r.status, r.ms])}
        rows={reqs.map(r => [clock(r.ts), <span className={'pill ' + r.method}>{r.method}</span>, <code>{r.path}</code>, status(r.status), fmtMs(r.ms)])} />
    </Panel>
    <Panel title="Audit log">
      <Table cols={[['When'], ['Who'], ['Action'], ['Detail'], ['Allowed']]} empty="No audit entries match." onRow={i => setSel(audit[i])}
        rows={audit.map(a => [ago(a.ts),
          a.role ? `${a.role}${a.user_id ? ' #' + a.user_id : ''}${a.college_id ? ' · college ' + a.college_id : ''}` : '–',
          <code>{a.action}</code>, <span className="muted">{a.detail}</span>,
          a.allowed ? <span className="pill ok">yes</span> : <span className="pill bad">denied</span>])} />
    </Panel>
    {sel && <Dialog title="Log entry" onClose={() => setSel(null)}>
      <h2>Log entry</h2>
      <pre>{JSON.stringify(sel, null, 2)}</pre>
      <div className="kit-row"><button className="kit-btn" type="button" onClick={copy}>Copy JSON</button><button className="kit-btn primary" type="button" onClick={() => setSel(null)}>Close</button></div>
    </Dialog>}
  </>
}

function Model() {
  const toast = useToast()
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['console', 'llm'], queryFn: () => capi<LLMStatus>('/llm') })
  const health = useQuery({ queryKey: ['console', 'health'], queryFn: () => capi<Health>('/health') })
  if (!q.data) return <Loading q={q} />
  const reload = () => qc.invalidateQueries({ queryKey: ['console'] })
  const { summary: s, breaker: b } = q.data
  return <>
    <Head title="Model" sub="The LLM connection the assistant, translations and digests use. Changes apply immediately and survive restarts." />
    <div className="cards">
      <Card k="Calls" v={s.calls} s="last 200 kept" />
      <Card k="Failed" v={s.failed} s={s.calls ? `${Math.round(100 * s.failed / s.calls)}% of calls` : undefined} />
      <Card k="Latency p50" v={fmtMs(s.p50_ms)} s={`p95 ${fmtMs(s.p95_ms)}`} />
      <Card k="Tokens out" v={s.completion_tokens.toLocaleString()} s="recent calls" />
      <Card k="Circuit breaker" v={b.open ? 'Open' : 'Closed'} s={b.open ? `skipping the model for ${b.open_for_s}s` : `${b.recent_failures} recent failures`}>
        {(b.open || b.recent_failures > 0) && <button className="btn" type="button" style={{ marginTop: 6 }}
          onClick={async () => { try { await capi('/llm/breaker', {}); toast('Breaker reset'); reload() } catch (e) { toast((e as Error).message) } }}>Reset</button>}
      </Card>
    </div>
    <div className="two">
      <Panel title="Connection & generation"><Settings key={JSON.stringify(q.data.config)} c={q.data.config} models={health.data?.llm.models ?? []} onSaved={reload} /></Panel>
      <Panel title="Playground"><Playground /></Panel>
    </div>
    <Panel title="Recent calls">
      <Table keys={q.data.calls.map(x => [x.ts, x.model, x.ok ? 'ok' : x.error ?? 'error', x.ms, x.prompt_tokens ?? null, x.completion_tokens ?? null])}
        cols={[['Time'], ['Model'], ['Result'], ['Latency', true], ['Tokens in', true], ['Tokens out', true]]} empty="No model calls since the server started."
        rows={q.data.calls.map(x => [clock(x.ts), <code>{x.model}</code>,
          x.ok ? <span className="pill ok">{x.tool_calls ? `ok · ${x.tool_calls} tool calls` : 'ok'}</span>
            : <span className="pill bad" title={x.error}>{x.error?.split(':')[0]}</span>,
          fmtMs(x.ms), x.prompt_tokens ?? '–', x.completion_tokens ?? '–'])} />
    </Panel>
  </>
}

function Settings({ c, models, onSaved }: { c: LLMConfig; models: string[]; onSaved: () => void }) {
  const toast = useToast()
  const [v, setV] = useState({ base_url: c.base_url, model: c.model, api_key: '', temperature: c.temperature, max_tokens: c.max_tokens, turn_timeout: c.turn_timeout })
  const [busy, setBusy] = useState(false)
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value })
  const save = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true)
    const { api_key, ...rest } = v
    const body = { ...rest, temperature: +v.temperature, max_tokens: +v.max_tokens, turn_timeout: +v.turn_timeout, ...(api_key ? { api_key } : {}) }
    try { await capi('/llm', body); toast('Saved. New chats use these settings now.'); onSaved() } catch (x) { toast((x as Error).message) }
    setBusy(false)
  }
  return (
    <form className="body" onSubmit={save}>
      <div className="form">
        <label htmlFor="f_url">Endpoint</label><input id="f_url" className="field mono" value={v.base_url} onChange={set('base_url')} />
        <div className="hint">OpenAI-compatible base URL: Ollama, vLLM or any self-hosted server</div>
        <label htmlFor="f_model">Model</label><input id="f_model" className="field mono" list="models" value={v.model} onChange={set('model')} />
        <datalist id="models">{models.map(m => <option key={m} value={m} />)}</datalist>
        <label htmlFor="f_key">API key</label>
        <input id="f_key" className="field mono" type="password" autoComplete="off" value={v.api_key} onChange={set('api_key')}
          placeholder={c.api_key_set ? '•••••••• (set, leave blank to keep)' : 'none'} />
        <label htmlFor="f_temp">Temperature</label>
        <div className="range">
          <input type="range" min={0} max={2} step={0.05} aria-label="Temperature slider" value={v.temperature} onChange={set('temperature')} />
          <input id="f_temp" className="field" type="number" min={0} max={2} step={0.05} value={v.temperature} onChange={set('temperature')} />
        </div>
        <div className="hint">0 = same answer every time (recommended: grounded answers). Higher = more varied wording.</div>
        <label htmlFor="f_max">Max tokens</label><input id="f_max" className="field" type="number" min={16} max={8192} value={v.max_tokens} onChange={set('max_tokens')} />
        <label htmlFor="f_to">Turn timeout (s)</label><input id="f_to" className="field" type="number" min={5} max={600} value={v.turn_timeout} onChange={set('turn_timeout')} />
        <div className="hint">Total time one chat turn may spend on the model. ~20 s on a GPU, ~120 s on a laptop CPU.</div>
      </div>
      <div className="row" style={{ marginTop: 16 }}>
        <button className="btn primary" type="submit" disabled={busy}>Save settings</button>
        <button className="btn" type="button" onClick={async () => { try { await capi('/llm/reset', {}); toast('Back to the env-var defaults'); onSaved() } catch (e) { toast((e as Error).message) } }}>Reset to defaults</button>
      </div>
    </form>
  )
}

function Playground() {
  const [sys, setSys] = useState('')
  const [prompt, setPrompt] = useState('')
  const [busy, setBusy] = useState(false)
  const [out, setOut] = useState<{ ok: boolean; content?: string; error?: string; ms: number; model?: string; usage?: { prompt_tokens?: number; completion_tokens?: number } } | null>(null)
  const run = async (e: FormEvent) => {
    e.preventDefault()
    if (!prompt.trim()) return
    setBusy(true); setOut(null)
    try { setOut(await capi('/llm/test', { prompt, system: sys })) } catch (x) { setOut({ ok: false, error: (x as Error).message, ms: 0 }) }
    setBusy(false)
  }
  return (
    <form className="body" onSubmit={run}>
      <textarea className="field" placeholder="System prompt (optional)" rows={2} aria-label="System prompt" style={{ minHeight: 52 }} value={sys} onChange={e => setSys(e.target.value)} />
      <textarea className="field" placeholder="Ask the model something…" aria-label="Prompt" value={prompt} onChange={e => setPrompt(e.target.value)} />
      <div className="row"><button className="btn primary" type="submit" disabled={busy}>{busy ? 'Running…' : 'Run'}</button></div>
      <div className={'out' + (out ? '' : ' faint')}>
        {!out ? (busy ? 'Running…' : "The reply appears here, with timing and token use. Uses the saved settings; never trips the users' circuit breaker.") : <>
          {out.ok ? out.content || '(empty reply)' : <span style={{ color: 'var(--danger)' }}>Failed: {out.error}</span>}
          <div className="faint" style={{ fontSize: 12, marginTop: 8 }}>
            {[fmtMs(out.ms), out.model, out.usage?.prompt_tokens != null ? `${out.usage.prompt_tokens} in / ${out.usage.completion_tokens} out tokens` : null].filter(Boolean).join(' · ')}
          </div>
        </>}
      </div>
    </form>
  )
}

const JOBS: [string, string, string, boolean?][] = [
  ['digest', 'Parent digests', 'Weekly facts-only summary for every verified parent, translated when the model is up. Number = digests written.'],
  ['report', 'Accreditation drafts', 'Evidence draft per college, assembled by code from live data. Number = colleges.'],
  ['purge', 'Retention purge', 'Deletes chats and unanswered questions older than 90 days, audit entries older than 1 year. Number = messages deleted.', true],
]

function Jobs() {
  return <>
    <Head title="Jobs" sub="The night jobs, normally run by cron or Task Scheduler. Run one now; every run is audited." />
    <div className="cards" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))' }}>
      {JOBS.map(([id, title, desc, risky]) => <JobCard key={id} id={id} title={title} desc={desc} risky={!!risky} />)}
    </div>
  </>
}

function JobCard({ id, title, desc, risky }: { id: string; title: string; desc: string; risky: boolean }) {
  const toast = useToast()
  const [armed, setArmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [out, setOut] = useState('')
  const run = async () => {
    if (risky && !armed) { setArmed(true); setTimeout(() => setArmed(false), 4000); return }
    setArmed(false); setBusy(true)
    try { const r = await capi<{ result: number; ms: number }>(`/jobs/${id}`, {}); setOut(`Done: ${r.result} in ${fmtMs(r.ms)}`); toast(`${title}: done`) }
    catch (e) { setOut((e as Error).message); toast((e as Error).message) }
    setBusy(false)
  }
  return (
    <div className="card">
      <div style={{ fontWeight: 600 }}>{title}</div>
      <div className="s" style={{ marginTop: 4 }}>{desc}</div>
      <button className={'btn ' + (risky ? 'danger' : 'primary')} type="button" style={{ marginTop: 12 }} disabled={busy} onClick={run}>
        {busy ? 'Running…' : armed ? 'Click again to delete old data' : 'Run now'}
      </button>
      <div className="s">{out}</div>
    </div>
  )
}

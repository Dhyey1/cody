// Shared by the desk and console: live refresh, hotkeys, command palette + shortcut sheet, sparkline.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import './kit.css'

/** Keys fire only when not typing, no modifier, and no dialog open. */
export function useKeys(map: Record<string, () => void>) {
  const ref = useRef(map)
  ref.current = map
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable || document.querySelector('dialog[open]')) return
      if (e.key === 'Enter' && /^(BUTTON|A|SUMMARY)$/.test(t.tagName)) return
      const f = ref.current[e.key]
      if (f) { e.preventDefault(); f() }
    }
    addEventListener('keydown', on)
    return () => removeEventListener('keydown', on)
  }, [])
}

/** Auto-refresh state: pass `refetchInterval: live.every` to queries, render <Live>. */
export const useLive = (ms: number) => {
  const [paused, setPaused] = useState(false)
  return { paused, toggle: () => setPaused(p => !p), every: paused ? false as const : ms }
}

export function Live({ live, at, busy, onRefresh, cls = 'ghost' }: { live: ReturnType<typeof useLive>; at: number; busy?: boolean; onRefresh: () => void; cls?: string }) {
  const [, tick] = useState(0)
  useEffect(() => { const i = setInterval(() => tick(n => n + 1), 1000); return () => clearInterval(i) }, [])
  const s = at ? Math.max(0, Math.round((Date.now() - at) / 1000)) : 0
  return (
    <div className="kit-live">
      <span aria-hidden="true">{at ? `updated ${s}s ago` : '…'}{live.paused ? ' · paused' : ''}</span>
      <span className="kit-sr" role="status" aria-live="polite">{at ? 'Updated ' + new Date(at).toLocaleTimeString() : ''}</span>
      <button className={cls} type="button" aria-pressed={live.paused} onClick={live.toggle}>{live.paused ? 'Resume' : 'Pause'}</button>
      <button className={cls} type="button" disabled={busy} onClick={onRefresh}>Refresh</button>
    </div>
  )
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const r = useRef<HTMLDialogElement>(null)
  useEffect(() => { r.current?.showModal() }, [])
  return <dialog ref={r} className="kit-dlg" aria-label={title} onClose={onClose} onClick={e => e.target === r.current && onClose()}>{children}</dialog>
}

export interface Item { label: string; hint?: string; run: () => void }

/** Ctrl/Cmd+K palette and the `?` shortcut sheet. `keys` = page-specific [key, what] pairs. */
export function Overlays({ items, keys }: { items: Item[]; keys: [string, string][] }) {
  const [mode, setMode] = useState<'' | 'k' | '?'>('')
  const [q, setQ] = useState('')
  const [i, setI] = useState(0)
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setQ(''); setI(0); setMode('k') } }
    addEventListener('keydown', on)
    return () => removeEventListener('keydown', on)
  }, [])
  useKeys({ '?': () => setMode('?') })
  const hits = items.filter(x => `${x.label} ${x.hint ?? ''}`.toLowerCase().includes(q.toLowerCase())).slice(0, 30)
  const go = (x?: Item) => { if (x) { setMode(''); x.run() } }
  if (mode === 'k') return (
    <Dialog title="Command palette" onClose={() => setMode('')}>
      <input autoFocus role="combobox" aria-expanded="true" aria-controls="kit-list" aria-label="Jump to" placeholder="Jump to a tab, college or request…" value={q}
        onChange={e => { setQ(e.target.value); setI(0) }}
        onKeyDown={e => { if (e.key === 'ArrowDown') { e.preventDefault(); setI(Math.min(i + 1, hits.length - 1)) } else if (e.key === 'ArrowUp') { e.preventDefault(); setI(Math.max(i - 1, 0)) } else if (e.key === 'Enter') go(hits[i]) }} />
      <ul id="kit-list" role="listbox" aria-label="Results">
        {hits.map((x, n) => <li key={n}><button type="button" role="option" aria-selected={n === i} onClick={() => go(x)}><span>{x.label}</span><small>{x.hint}</small></button></li>)}
        {!hits.length && <li><small>No match.</small></li>}
      </ul>
    </Dialog>
  )
  if (mode === '?') return (
    <Dialog title="Keyboard shortcuts" onClose={() => setMode('')}>
      <h2>Keyboard shortcuts</h2>
      <dl>{([['Ctrl/Cmd + K', 'Command palette'], ['?', 'This sheet'], ...keys] as [string, string][]).map(([k, w]) => <div key={k} style={{ display: 'contents' }}><dt><kbd>{k}</kbd></dt><dd>{w}</dd></div>)}</dl>
    </Dialog>
  )
  return null
}

/** Tiny inline-SVG line. */
export function Spark({ v, label }: { v: number[]; label: string }) {
  if (v.length < 2) return null
  const max = Math.max(...v, 1), pts = v.map((y, x) => `${(x / (v.length - 1) * 100).toFixed(1)},${(26 - y / max * 24).toFixed(1)}`).join(' ')
  return <svg className="kit-spark" viewBox="0 0 100 28" preserveAspectRatio="none" role="img" aria-label={label}><polyline points={pts} /></svg>
}

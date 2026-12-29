import { useEffect, useRef, useState } from 'react'
import type { Me } from './types'
import './mascot.css'

// glb: true = /mascots/<id>.glb exists and big renders are a draggable 3D model; no auto-detect, add the flag when you drop the file
export const MASCOTS: { id: string; label: string; nick: string; glb?: true }[] = [
  { id: 'redpanda', label: 'Scientist', nick: 'Curie', glb: true }, { id: 'wolf', label: 'Coder', nick: 'Ada', glb: true }, { id: 'bunny', label: 'Doctor', nick: 'Salk', glb: true },
  { id: 'fox', label: 'Inventor', nick: 'Edison', glb: true }, { id: 'panda', label: 'Graduate', nick: 'Newton', glb: true }, { id: 'cat', label: 'Astronaut', nick: 'Nova', glb: true },
  { id: 'duck', label: 'Artist', nick: 'Vinci', glb: true }, { id: 'schoolbunny', label: 'Scholar', nick: 'Sage', glb: true },
]
const nick = (m: string | null) => MASCOTS.find(x => x.id === m)?.nick ?? 'Curie'

/** The student's own character. m is null until chosen (and always for non-students); n is its nickname. */
export function useCody(me: Me) {
  // ponytail: per-device localStorage; move to a users column if it should follow the student across devices
  const key = `cody:${me.id}`
  const [c, setC] = useState<{ m: string | null; n: string }>(() => {
    try {
      const j = JSON.parse(localStorage.getItem(key) ?? '')
      if (me.role === 'student' && MASCOTS.some(x => x.id === j.m)) return { m: j.m, n: String(j.n || nick(j.m)).slice(0, 20) }
    } catch { /* nothing saved */ }
    return { m: null, n: nick(null) }
  })
  const set = (m: string, n: string) => {
    const v = { m, n: n.trim().slice(0, 20) || nick(m) }
    localStorage.setItem(key, JSON.stringify(v)); setC(v)
  }
  const clear = () => { localStorage.removeItem(key); setC({ m: null, n: nick(null) }) }
  return { ...c, set, clear }
}

/** Pseudo-3D mascot: idle bob, ground shadow, and with tilt it turns toward the pointer. */
export function Mascot({ id, size, mood = 'idle', tilt }: { id: string; size: number; mood?: 'idle' | 'wave' | 'think'; tilt?: boolean }) {
  const el = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    if (!tilt || matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const look = (e: PointerEvent) => {
      const b = el.current, r = b?.getBoundingClientRect()
      if (!b || !r) return
      const k = (d: number) => Math.max(-1, Math.min(1, d / 400))
      b.style.setProperty('--ry', `${k(e.clientX - r.left - r.width / 2) * 25}deg`)
      b.style.setProperty('--rx', `${k(e.clientY - r.top - r.height / 2) * -15}deg`)
    }
    window.addEventListener('pointermove', look)
    return () => window.removeEventListener('pointermove', look)
  }, [tilt])
  const m = MASCOTS.find(x => x.id === id)
  const [bad, setBad] = useState(false)  // GLB failed to load: fall back to the PNG
  const d3 = !!m?.glb && size >= 140 && !bad  // small sizes stay PNG: one WebGL context per mascot is too many
  useEffect(() => { if (d3) void import('@google/model-viewer') }, [d3])
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches
  const flags = calm ? {} : { 'auto-rotate': '', autoplay: '' }
  return (
    <span ref={el} className={`mascot ${mood}`} style={{ height: size }}>
      {d3 ? <ModelView id={id} label={m.label} size={size} flags={flags} onError={() => setBad(true)} /> : <img src={`/mascots/${id}.png`} alt="" style={{ height: size }} draggable={false} />}
    </span>
  )
}

function ModelView({ id, label, size, flags, onError }: { id: string; label: string; size: number; flags: object; onError: () => void }) {
  const mv = useRef<HTMLElement>(null)
  useEffect(() => {
    const e = mv.current
    e?.addEventListener('error', onError)
    return () => e?.removeEventListener('error', onError)
  }, [onError])
  return <model-viewer ref={mv} src={`/mascots/${id}.glb`} poster={`/mascots/${id}.png`} alt={label} camera-controls="" disable-zoom="" disable-pan=""
    interaction-prompt="none" shadow-intensity="1" exposure="1" loading="lazy" reveal="auto" {...flags} style={{ width: size * 0.8, height: size }} />
}

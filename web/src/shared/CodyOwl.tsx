import { useEffect, useId, useRef } from 'react'

// Cody's mark: the Owl of Minerva (wisdom; the Bavarian Illuminati's seal), gold on blue.
// Shaded for depth, and it follows the cursor: pupils look at it, the body leans toward it.
const GOLD = '#D4AF37', GOLDH = '#F5D76E', BLUE = '#16357A', INK = '#0B1226'
const st = { stroke: INK, strokeWidth: 1.8, strokeLinejoin: 'round' as const }
const REDUCED = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches

export function CodyOwl({ size = 24 }: { size?: number }) {
  const id = useId().replace(/:/g, '')
  const box = useRef<HTMLSpanElement>(null)
  const eyes = useRef<SVGGElement>(null)
  const head = useRef<SVGGElement>(null)

  useEffect(() => {
    if (REDUCED) return
    let raf = 0
    const move = (e: PointerEvent) => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const el = box.current
        if (!el) return
        const r = el.getBoundingClientRect()
        const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height / 2)
        const d = Math.hypot(dx, dy) || 1
        const k = Math.min(1, d / 160)                 // the further the cursor, the fuller the glance
        const ux = (dx / d) * k, uy = (dy / d) * k
        el.style.transform = `perspective(260px) rotateY(${ux * 16}deg) rotateX(${-uy * 14}deg)`
        eyes.current?.setAttribute('transform', `translate(${ux * 4.2} ${uy * 3.6})`)
        head.current?.setAttribute('transform', `translate(${ux * 1.6} ${uy * 1.2})`)
      })
    }
    addEventListener('pointermove', move, { passive: true })
    return () => { removeEventListener('pointermove', move); cancelAnimationFrame(raf) }
  }, [])

  const u = (n: string) => `url(#${id}${n})`
  return (
    <span ref={box} aria-hidden="true" style={{ display: 'inline-block', flex: 'none', width: size, height: size, transition: 'transform .12s ease-out', willChange: 'transform' }}>
      <svg className="owl" viewBox="-5 -7 110 112" width={size} height={size} style={{ display: 'block', overflow: 'visible', filter: size >= 40 ? 'drop-shadow(0 6px 5px rgba(0,0,0,.45))' : undefined }}>
        <defs>
          <radialGradient id={id + 'd'} cx=".35" cy=".28" r=".95"><stop offset="0" stopColor="#2f5fc4" /><stop offset=".6" stopColor={BLUE} /><stop offset="1" stopColor="#0A1A45" /></radialGradient>
          <radialGradient id={id + 'b'} cx=".34" cy=".25" r=".95"><stop offset="0" stopColor="#FFF0A8" /><stop offset=".4" stopColor={GOLD} /><stop offset="1" stopColor="#8A6A12" /></radialGradient>
          <radialGradient id={id + 'w'} cx=".4" cy=".35" r=".8"><stop offset="0" stopColor="#fff" /><stop offset="1" stopColor="#C9D2E8" /></radialGradient>
          <radialGradient id={id + 'p'} cx=".35" cy=".3" r=".9"><stop offset="0" stopColor="#3a4a7a" /><stop offset="1" stopColor={INK} /></radialGradient>
          <linearGradient id={id + 'k'} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#fff" stopOpacity=".5" /><stop offset=".5" stopColor="#fff" stopOpacity="0" /></linearGradient>
        </defs>
        <circle cx="50" cy="48" r="54" fill={u('d')} />
        <circle cx="50" cy="48" r="54" fill="none" stroke={GOLD} strokeWidth="2" />
        <path d="M8 84q21-8 42 0 21-8 42 0v6q-21-8-42 0-21-8-42 0z" fill={GOLDH} {...st} />
        <g ref={head}>
          <path d="M24 30 22 10 38 22zM76 30 78 10 62 22z" fill={u('b')} {...st} />
          <path d="M50 14c-17 0-27 12-27 28 0 14 5 28 10 38h34c5-10 10-24 10-38 0-16-10-28-27-28z" fill={u('b')} {...st} />
          {[0, 1, 2, 3].flatMap(r => [0, 1, 2].map(c => {
            const x = 38 + c * 12 + (r % 2 ? 6 : 0), y = 58 + r * 8
            return <path key={r * 3 + c} d={`M${x - 5} ${y}q5 7 10 0`} fill="none" stroke={INK} strokeOpacity=".75" strokeWidth="1.4" strokeLinecap="round" />
          }))}
          <path d="M24 46q-9 18 4 34M76 46q9 18-4 34" fill="none" stroke={INK} strokeWidth="2" strokeLinecap="round" />
          <path d="M50 14c-17 0-27 12-27 28 0 8 1.500 16 4 23C26 40 34 22 50 20z" fill={u('k')} />
          <circle cx="38" cy="38" r="11" fill={u('w')} {...st} />
          <circle cx="62" cy="38" r="11" fill={u('w')} {...st} />
          <g ref={eyes}>
            <circle cx="38" cy="38" r="5.500" fill={u('p')} /><circle cx="62" cy="38" r="5.500" fill={u('p')} />
            <circle cx="40" cy="36" r="1.700" fill="#fff" /><circle cx="64" cy="36" r="1.700" fill="#fff" />
          </g>
          <path d="M46 46h8l-4 9z" fill={GOLDH} {...st} />
        </g>
      </svg>
    </span>
  )
}

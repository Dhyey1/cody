// Which sign-in area a screen belongs to, and the sign-in screens themselves.
import { createContext, useContext, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, auth, refresh, type Area } from './api'
import { Masthead } from './Masthead'
import type { DemoUser, Me } from './types'

export const AreaContext = createContext<Area>('app')

/** api() bound to the area of the screen it's used on. */
export function useApi() {
  const area = useContext(AreaContext)
  return <T = unknown,>(path: string, opts: Parameters<typeof api>[1] = {}) => api<T>(path, { area, ...opts })
}

/** On load: try the refresh cookie; then keep `me` in sync with sign-in and sign-out. */
export function useSession(area: Area) {
  const [me, setMe] = useState<Me | null>(null)
  const [ready, setReady] = useState(false)
  const load = async () => setMe(await api<Me>('/me', { area }))
  useEffect(() => {
    refresh(area).then(ok => ok ? load() : null).catch(() => setMe(null)).finally(() => setReady(true))
    const out = (e: Event) => { if ((e as CustomEvent).detail === area) setMe(null) }
    window.addEventListener('signed-out', out)
    return () => window.removeEventListener('signed-out', out)
  }, [area])
  return {
    me, ready,
    signedIn: async (j: { access_token?: string; token?: string }) => { auth.accept(area, j); await load() },
    signOut: async () => { await auth.signOut(area); setMe(null) },
  }
}

const Card = ({ title, sub, staff, children }: { title: string; sub?: ReactNode; staff?: boolean; children: ReactNode }) => (
  <div className={'auth' + (staff ? ' cs' : '')}><div className="auth-card">
    <Masthead tag={staff ? 'staff' : undefined} />
    <h1>{title}</h1>{sub && <p className="secs">{sub}</p>}
    {children}
  </div></div>
)

function useForm() {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [note, setNote] = useState('')
  const run = (fn: () => Promise<void>) => async (e?: FormEvent) => {
    e?.preventDefault()
    setBusy(true); setErr(''); setNote('')
    try { await fn() } catch (x) { setErr((x as Error).message) }
    setBusy(false)
  }
  return { busy, err, note, setNote, run }
}

const Status = ({ err, note }: { err: string; note: string }) =>
  <div className={'auth-msg' + (err ? ' err' : '')} role={err ? 'alert' : 'status'}>{err || note}</div>

/** Students, parents, faculty, college admins: password, or a code by email. */
export function AppSignIn({ onIn }: { onIn: (j: { access_token?: string; token?: string }) => Promise<void> }) {
  const [mode, setMode] = useState<'password' | 'code' | 'forgot'>('password')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [sent, setSent] = useState(false)
  const [demo, setDemo] = useState<DemoUser[]>([])
  const f = useForm()
  useEffect(() => { api<DemoUser[]>('/demo-users').then(setDemo).catch(() => {}) }, [])

  const signIn = f.run(async () => onIn(await api('/auth/login', { body: { email, password, area: 'app' } })))
  const sendCode = f.run(async () => { await api('/auth/otp/request', { body: { email } }); setSent(true); f.setNote('Check your email for a 6-digit code.') })
  const useCode = f.run(async () => onIn(await api('/auth/otp/verify', { body: { email, code } })))
  const forgot = f.run(async () => { f.setNote((await api<{ message: string }>('/auth/forgot', { body: { email } })).message) })
  const switchTo = (m: typeof mode) => () => { setMode(m); setSent(false); f.setNote('') }

  return (
    <Card title={mode === 'forgot' ? 'Reset your password' : 'Sign in'} sub="Your college's assistant: attendance, assignments, notices and help.">
      <form onSubmit={mode === 'password' ? signIn : mode === 'forgot' ? forgot : sent ? useCode : sendCode}>
        <label className="sr" htmlFor="email">Email</label>
        <input id="email" className="field" type="email" autoComplete="username" placeholder="College email" required
          value={email} onChange={e => setEmail(e.target.value)} autoFocus />
        {mode === 'password' && <>
          <label className="sr" htmlFor="password">Password</label>
          <input id="password" className="field" type="password" autoComplete="current-password" placeholder="Password" required
            value={password} onChange={e => setPassword(e.target.value)} />
        </>}
        {mode === 'code' && sent && <>
          <label className="sr" htmlFor="code">Code</label>
          <input id="code" className="field" inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" maxLength={6}
            placeholder="6-digit code" required value={code} onChange={e => setCode(e.target.value.replace(/\D/g, ''))} />
        </>}
        <Status err={f.err} note={f.note} />
        <button className="primary wide" type="submit" disabled={f.busy}>
          {mode === 'password' ? 'Sign in' : mode === 'forgot' ? 'Email me a reset link' : sent ? 'Sign in with code' : 'Email me a code'}
        </button>
      </form>
      <div className="auth-links">
        {mode !== 'password' && <button className="link" type="button" onClick={switchTo('password')}>Use my password</button>}
        {mode !== 'code' && <button className="link" type="button" onClick={switchTo('code')}>Email me a sign-in code</button>}
        {mode !== 'forgot' && <button className="link" type="button" onClick={switchTo('forgot')}>Forgot password?</button>}
      </div>
      {demo.length > 0 && (
        <details className="auth-demo">
          <summary>Demo accounts</summary>
          <p className="secs">Demo mode is on: pick anyone, no password. Never enabled in production.</p>
          {demo.filter(u => u.role !== 'ops').map(u => (
            <button key={u.id} className="ghost" type="button" onClick={f.run(async () => onIn(await api('/login', { body: { user_id: u.id } })))}>
              {u.name} <small>· {u.role} · {u.college}</small>
            </button>
          ))}
        </details>
      )}
    </Card>
  )
}

/** The internal team: password, then a code from an authenticator app (set up on the first sign-in). */
export function StaffSignIn({ onIn }: { onIn: (j: { access_token?: string; token?: string }) => Promise<void> }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [step, setStep] = useState<{ mfa: 'code' | 'setup'; mfa_token: string; secret?: string; otpauth_uri?: string } | null>(null)
  const [demo, setDemo] = useState<DemoUser[]>([])
  const f = useForm()
  useEffect(() => { api<DemoUser[]>('/demo-users').then(setDemo).catch(() => {}) }, [])

  const first = f.run(async () => {
    const j = await api<{ mfa: 'code' | 'setup'; mfa_token: string; secret?: string; otpauth_uri?: string }>(
      '/auth/login', { body: { email, password, area: 'staff' } })
    setStep(j)
  })
  const second = f.run(async () => onIn(await api('/auth/mfa', { body: { mfa_token: step!.mfa_token, code } })))

  if (step) return (
    <Card staff title={step.mfa === 'setup' ? 'Set up two-step sign-in' : 'Enter your code'}
      sub={step.mfa === 'setup' ? 'Staff accounts need an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…).'
        : 'Open your authenticator app and enter the 6-digit code for Cody.'}>
      {step.mfa === 'setup' && (
        <ol className="auth-steps">
          <li>In your authenticator app, add an account and choose <b>enter a setup key</b>.</li>
          <li>Account: <code>{email}</code>, key: <code className="key">{step.secret?.match(/.{1,4}/g)?.join(' ')}</code> (time-based).</li>
          <li>Or on this device: <a href={step.otpauth_uri}>open in authenticator app</a>.</li>
          <li>Enter the 6-digit code it shows.</li>
        </ol>
      )}
      <form onSubmit={second}>
        <label className="sr" htmlFor="code">Code</label>
        <input id="code" className="field" inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" maxLength={6} autoFocus
          placeholder="6-digit code" required value={code} onChange={e => setCode(e.target.value.replace(/\D/g, ''))} />
        <Status err={f.err} note={f.note} />
        <button className="primary wide" type="submit" disabled={f.busy}>Verify</button>
      </form>
      <div className="auth-links"><button className="link" type="button" onClick={() => { setStep(null); setCode('') }}>Start again</button></div>
    </Card>
  )
  return (
    <Card staff title="Staff sign-in" sub={<>Support desk and platform console. College users sign in on the <Link to="/app">app</Link>.</>}>
      <form onSubmit={first}>
        <label className="sr" htmlFor="email">Email</label>
        <input id="email" className="field" type="email" autoComplete="username" placeholder="Work email" required autoFocus
          value={email} onChange={e => setEmail(e.target.value)} />
        <label className="sr" htmlFor="password">Password</label>
        <input id="password" className="field" type="password" autoComplete="current-password" placeholder="Password" required
          value={password} onChange={e => setPassword(e.target.value)} />
        <Status err={f.err} note={f.note} />
        <button className="primary wide" type="submit" disabled={f.busy}>Continue</button>
      </form>
      {demo.some(u => u.role === 'ops') && (
        <details className="auth-demo">
          <summary>Demo accounts</summary>
          <p className="secs">Demo mode skips the password and two-step sign-in. Never enabled in production.</p>
          {demo.filter(u => u.role === 'ops').map(u => (
            <button key={u.id} className="ghost" type="button" onClick={f.run(async () => onIn(await api('/login', { body: { user_id: u.id } })))}>
              {u.name} <small>· platform staff</small>
            </button>
          ))}
        </details>
      )}
    </Card>
  )
}

/** Finish an invite or a reset link: /app/set-password?token=… or /internal/set-password?token=… */
export function SetPassword({ area }: { area: Area }) {
  const [params] = useSearchParams()
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [done, setDone] = useState(false)
  const f = useForm()
  const home = area === 'staff' ? '/internal' : '/app'
  const save = f.run(async () => {
    if (pw !== pw2) throw new Error("The two passwords don't match.")
    await api('/auth/set-password', { body: { token: params.get('token') ?? '', password: pw } })
    setDone(true)
  })
  if (done) return <Card staff={area === 'staff'} title="Password set" sub="You can sign in now. Any other signed-in devices were signed out."><Link className="primary wide" to={home}>Sign in</Link></Card>
  return (
    <Card staff={area === 'staff'} title="Choose a password" sub="At least 10 characters. A few unrelated words work well.">
      <form onSubmit={save}>
        <input className="field" type="password" autoComplete="new-password" placeholder="New password" aria-label="New password"
          required minLength={10} value={pw} onChange={e => setPw(e.target.value)} autoFocus />
        <input className="field" type="password" autoComplete="new-password" placeholder="Same password again" aria-label="Repeat the password"
          required value={pw2} onChange={e => setPw2(e.target.value)} />
        <Status err={f.err} note={f.note} />
        <button className="primary wide" type="submit" disabled={f.busy}>Set password</button>
      </form>
    </Card>
  )
}

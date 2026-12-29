// Students, parents, faculty and college admins: the assistant, chat history, support requests.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useContext, useEffect, useRef, useState, type ComponentProps, type FormEvent, type ReactNode } from 'react'
import { Link, Route, Routes } from 'react-router-dom'
import { api, ApiError } from '../shared/api'
import { Masthead } from '../shared/Masthead'
import { Mascot, useCody } from '../shared/Mascot'
import { CodyOwl } from '../shared/CodyOwl'
import { Setup } from './Setup'
import { LangContext, LANGS, useT, type Lang } from '../shared/i18n'
import { AppSignIn, AreaContext, SetPassword, useSession } from '../shared/session'
import { TicketRow, TicketThread } from '../shared/support'
import { ago } from '../shared/time'
import { useToast } from '../shared/toast'
import type { ChatReply, Conversation, DemoUser, Me, StoredMessage, Ticket, TicketDetail } from '../shared/types'
import { ConfirmCard, Meta, Reveal, Sources, SupportButton, Thinking } from './Message'

type Item =
  | { kind: 'user'; key: number; text: string }
  | { kind: 'bot'; key: number; q: string; t0: number; reply?: ChatReply; secs?: string; error?: string; animate: boolean
      stored?: StoredMessage }

const HINTS: Record<string, string> = {
  'My attendance': 'per subject, with how many you can miss', 'Can I bunk?': 'the 75% calculator',
  'Pending assignments': "what's due", 'My results': 'every published exam', "Today's lectures": "today's lectures",
  'Notice board': 'latest from the college', 'Defaulter list': 'in your subjects', 'Portion status': 'done vs plan',
  'Feedback summary': 'anonymous, themes not quotes', 'Pending submissions': "who hasn't submitted", 'Attendance by class': 'college-wide',
  'Portion completion': 'every subject', 'Lecture feedback': 'anonymous averages', 'Events and achievements': 'last 30 days',
  'My requests': 'support tickets and replies', "My child's attendance": 'per subject', 'Results': 'every published exam',
}
const EXTRA: Partial<Record<string, [string, string]>> = { parent: ['Weekly digests', '/digests'], admin: ['Accreditation drafts', '/reports'] }

let nextKey = 1

export default function UserApp() {
  const s = useSession('app')
  const [lang, setLang] = useState<Lang>('en')
  useEffect(() => { if (s.me) setLang((s.me.lang in LANGS ? s.me.lang : 'en') as Lang) }, [s.me])
  const signOut = async () => { sessionStorage.removeItem('ca.conv'); await s.signOut() }
  return (
    <AreaContext.Provider value="app">
      <LangContext.Provider value={lang}>
        <Routes>
          <Route path="set-password" element={<SetPassword area="app" />} />
          <Route path="*" element={!s.ready ? null : !s.me ? <AppSignIn onIn={s.signedIn} />
            : <Shell key={s.me.id} me={s.me} lang={lang} setLang={setLang} onSwitch={s.signedIn} onSignOut={signOut} />} />
        </Routes>
      </LangContext.Provider>
    </AreaContext.Provider>
  )
}

function Shell({ me, lang, setLang, onSwitch, onSignOut }: {
  me: Me; lang: Lang; setLang: (l: Lang) => void
  onSwitch: (j: { access_token?: string; token?: string }) => Promise<void>; onSignOut: () => void
}) {
  const t = useT()
  const toast = useToast()
  const qc = useQueryClient()
  const [conv, setConv] = useState<number | null>(() => Number(sessionStorage.getItem('ca.conv')) || null)
  const [items, setItems] = useState<Item[]>([])
  const [busy, setBusy] = useState(false)
  const cody = useCody(me)
  const [picking, setPicking] = useState(false)
  const [side, setSide] = useState(false)
  const [drawer, setDrawer] = useState<{ title: string; body: ReactNode } | null>(null)
  const ctrl = useRef<AbortController | null>(null)
  const scroller = useRef<HTMLElement>(null)

  const users = useQuery({ queryKey: ['demo-users'], queryFn: () => api<DemoUser[]>('/demo-users') })  // demo mode only
  const signedIn = true
  const chips = useQuery({ queryKey: ['chips', me?.id, lang], queryFn: () => api<string[]>('/chips'), enabled: signedIn })
  const convs = useQuery({ queryKey: ['convs', me?.id], queryFn: () => api<Conversation[]>('/conversations'), enabled: signedIn })
  const tickets = useQuery({ queryKey: ['tickets', me?.id], queryFn: () => api<Ticket[]>('/tickets'), enabled: signedIn, refetchInterval: 30000 })
  const unread = (tickets.data ?? []).filter(x => x.unread).length

  useEffect(() => { conv ? sessionStorage.setItem('ca.conv', String(conv)) : sessionStorage.removeItem('ca.conv') }, [conv])
  useEffect(() => {
    const refresh = () => qc.invalidateQueries({ queryKey: ['tickets'] })
    window.addEventListener('tickets-changed', refresh)
    return () => window.removeEventListener('tickets-changed', refresh)
  }, [qc])

  useEffect(() => {  // Escape closes the drawer wherever focus is
    if (!drawer) return
    const close = (e: KeyboardEvent) => { if (e.key === 'Escape') setDrawer(null) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [drawer])

  const toBottom = (force = false) => requestAnimationFrame(() => {
    const s = scroller.current
    if (s && (force || s.scrollHeight - s.scrollTop - s.clientHeight < 140)) s.scrollTop = s.scrollHeight
  })

  const openConv = useCallback(async (id: number) => {
    ctrl.current?.abort()
    let msgs: StoredMessage[]
    try { msgs = await api<StoredMessage[]>(`/conversations/${id}`) } catch { setConv(null); setItems([]); return }
    let q = ''
    setItems(msgs.map(m => {
      if (m.role === 'user') { q = m.content; return { kind: 'user', key: nextKey++, text: m.content } }
      return { kind: 'bot', key: nextKey++, q, t0: 0, animate: false, stored: m }
    }))
    setConv(id); setSide(false); toBottom(true)
  }, [])

  useEffect(() => { if (conv) openConv(conv) }, [])  // reopen this tab's chat after a reload

  const switchUser = async (uid: number) => {  // demo mode: become someone else
    ctrl.current?.abort()
    sessionStorage.removeItem('ca.conv')
    try { await onSwitch(await api('/login', { body: { user_id: uid } })) } catch (e) { toast((e as Error).message) }
  }

  const newChat = () => { ctrl.current?.abort(); setConv(null); setItems([]); setSide(false) }

  const send = async (raw: string) => {
    const text = raw.trim()
    if (!text || busy) return
    const bot: Item = { kind: 'bot', key: nextKey++, q: text, t0: performance.now(), animate: true }
    setItems(xs => [...xs, { kind: 'user', key: nextKey++, text }, bot])
    toBottom(true)
    setBusy(true)
    ctrl.current = new AbortController()
    const patch = (p: Partial<Extract<Item, { kind: 'bot' }>>) => setItems(xs => xs.map(x => x.key === bot.key ? { ...x, ...p } as Item : x))
    try {
      const j = await api<ChatReply>('/chat', { body: { message: text, conversation_id: conv, page: 'home' }, signal: ctrl.current.signal })
      const fresh = conv !== j.conversation_id
      setConv(j.conversation_id)
      patch({ reply: j, secs: ((performance.now() - bot.t0) / 1000).toFixed(1) })
      if (fresh) qc.invalidateQueries({ queryKey: ['convs'] })
    } catch (e) {
      const err = e as ApiError
      patch({ error: err.name === 'AbortError' ? t('stopped') : err.status === 429 || err.status === 403 ? err.message : t('wrong') + err.message })
    }
    setBusy(false)
    toBottom()
  }

  const changeLang = async (l: Lang) => {
    try { await api('/me/lang', { body: { lang: l } }); setLang(l) } catch (e) { toast((e as Error).message) }
  }

  const openTicket = async (id: number, sent = false) => {
    try {
      const d = await api<TicketDetail>(`/tickets/${id}`)
      setDrawer({ title: `Request #${id}`, body: <>{sent && <Self id={cody.m} size={72} mood="wave" />}<TicketThread d={d} role={me!.role} onChange={() => openTicket(id)} /></> })
    } catch (e) { toast((e as Error).message) }
    qc.invalidateQueries({ queryKey: ['tickets'] })
  }

  const myRequests = async () => {
    setDrawer({ title: t('requests'), body: <div className="skeleton" /> })
    const ts = await api<Ticket[]>('/tickets').catch(() => [])
    const mine = ts.filter(x => x.mine), assigned = ts.filter(x => x.assigned_to_me && !x.mine)
    const others = me?.role === 'admin' ? ts.filter(x => !x.mine && !x.assigned_to_me) : []
    const group = (title: string, list: Ticket[]) => list.length ? <>
      <h3 style={{ fontSize: 14, margin: '4px 0 8px' }}>{title}</h3>
      <div className="tlist">{list.map(x => <TicketRow key={x.id} t={x} role={me!.role} onOpen={openTicket} />)}</div>
      <div style={{ height: 16 }} />
    </> : null
    setDrawer({ title: t('requests'), body: <>
      <button className="primary" type="button" onClick={newRequest}>{t('new_request')}</button>
      <div style={{ height: 12 }} />
      {group('Requests assigned to you', assigned)}
      {group('All college requests', others)}
      <div className="tlist">{mine.length ? mine.map(x => <TicketRow key={x.id} t={x} role={me!.role} onOpen={openTicket} />)
        : <p className="secs"><Self id={cody.m} size={72} /><br />{t('no_requests')}</p>}</div>
    </> })
  }

  const newRequest = () => setDrawer({ title: t('support'), body: <NewRequest conv={conv} onSent={id => { toast('Sent'); openTicket(id, true) }} /> })

  const openExtra = async ([title, path]: [string, string]) => {
    setDrawer({ title, body: <div className="skeleton" /> })
    const rows = await api<{ week?: string; lang?: string; body: string }[]>(path).catch(() => [])
    setDrawer({ title, body: rows.length ? rows.map((x, i) => (
      <div key={i} className="panel">{x.week && <div className="secs">{x.week} · {x.lang}</div>}{x.body}</div>
    )) : <p style={{ color: 'var(--muted)' }}>Nothing yet. These are made by the night job.</p> })
  }

  const lastUser = items.findLast(x => x.kind === 'user')
  const canSupport = !!me?.features?.includes('support')
  const extra = me ? EXTRA[me.role] : undefined

  if (me.role === 'student' && (!cody.m || picking))
    return <Setup m0={cody.m} n0={cody.n} onDone={(m, n) => { cody.set(m, n); setPicking(false) }} onCancel={cody.m ? () => setPicking(false) : undefined} />

  return (
    <div className="ua">
      <header className="mbar">
        <button className="ghost" id="menu" aria-label="Chats" onClick={() => setSide(x => !x)}>☰</button>
        <Masthead onClick={newChat} />
      </header>

      <div className="app">
        <nav className={'side' + (side ? ' open' : '')} aria-label="Chats">
          <div className="sidebrand"><Masthead onClick={newChat} /></div>
          <button className="ghost newc" type="button" onClick={newChat}>{t('side_new')}</button>
          <div className="convs">
          <h2>{t('recent')}</h2>
          <Conversations mascot={cody.m} list={convs.data ?? []} active={conv} onOpen={openConv}
            onDeleted={id => { if (id === conv) newChat(); qc.invalidateQueries({ queryKey: ['convs'] }) }} />
          </div>
          <ProfileMenu me={me} mascot={cody.m} lang={lang} onLang={changeLang} users={users.data} onSwitch={switchUser} extra={extra}
            onExtra={() => extra && openExtra(extra)} unread={unread} onRequests={myRequests} onSupport={canSupport ? newRequest : undefined}
            onCharacter={me.role === 'student' ? () => setPicking(true) : undefined} onSignOut={onSignOut} />
        </nav>
        <div className="chatcol">
          <main id="scroller" ref={scroller} aria-label="Conversation">
            <div className="col">
              {!items.length && <Empty name={me.name} chips={chips.data} onPick={send} busy={busy} mascot={cody.m} nick={cody.n} />}
              {items.map(x => x.kind === 'user'
                ? <div key={x.key} className="msg user"><div className="body">{x.text}</div>
                  {cody.m && <Mascot id={cody.m} size={40} mood={x === lastUser ? 'wave' : 'idle'} />}</div>
                : <BotMessage key={x.key} item={x} conv={conv} mascot={cody.m} onRevealed={() => toBottom()} />)}
            </div>
            <div className="sr" aria-live="polite">{(() => { const last = items.at(-1); return last?.kind === 'bot' ? last.reply?.reply ?? '' : '' })()}</div>
          </main>
          <Composer busy={busy} chips={items.length ? chips.data ?? [] : []} onSend={send} onStop={() => ctrl.current?.abort()} />
        </div>
      </div>

      <aside className={'drawer' + (drawer ? ' open' : '')} aria-label="Details" aria-hidden={!drawer}>
        <header><strong style={{ marginRight: 'auto' }}>{drawer?.title}</strong>
          <button className="icon" aria-label="Close" onClick={() => setDrawer(null)}>✕</button></header>
        <div className="content">{drawer?.body}</div>
      </aside>
    </div>
  )
}

const ICONS = {
  requests: 'M4 13h4l1 3h6l1-3h4M4 13V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v7M4 13v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5',
  support: 'M21 12a8 8 0 0 1-11.5 7.2L4 20l1-4.5A8 8 0 1 1 21 12z',
  character: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0',
  lang: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18',
  switch: 'M7 7h13l-3-3M17 17H4l3 3',
  doc: 'M7 3h8l4 4v14H7zM14 3v5h5',
  admin: 'M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z',
  out: 'M10 4H5v16h5M15 8l4 4-4 4M19 12H9',
  chev: 'M6 14l6-6 6 6',
}
const Ic = ({ d }: { d: keyof typeof ICONS }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[d]} /></svg>
)

/** The profile chip at the bottom of the sidebar; click opens the account menu above it. */
function ProfileMenu({ me, mascot, lang, onLang, users, onSwitch, extra, onExtra, unread, onRequests, onSupport, onCharacter, onSignOut }: {
  me: Me; mascot: string | null; lang: Lang; onLang: (l: Lang) => void; users?: DemoUser[]; onSwitch: (id: number) => void
  extra?: [string, string]; onExtra: () => void; unread: number; onRequests: () => void; onSupport?: () => void; onCharacter?: () => void; onSignOut: () => void
}) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null), chip = useRef<HTMLButtonElement>(null), kb = useRef(false)
  const items = () => [...root.current?.querySelectorAll<HTMLElement>('[role=menuitem], .mrow select') ?? []]
  useEffect(() => {
    if (!open) return
    if (kb.current) items()[0]?.focus()
    const away = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('pointerdown', away)
    return () => document.removeEventListener('pointerdown', away)
  }, [open])
  const go = (fn: () => void) => () => { setOpen(false); fn() }
  const key = (e: React.KeyboardEvent) => {
    const list = items(), i = list.indexOf(document.activeElement as HTMLElement)
    const to = e.key === 'ArrowDown' ? (i + 1) % list.length : e.key === 'ArrowUp' ? (i <= 0 ? list.length - 1 : i - 1) : e.key === 'Home' ? 0 : e.key === 'End' ? list.length - 1 : -1
    if (to >= 0) { e.preventDefault(); list[to]?.focus() }
    else if (e.key === 'Escape') { setOpen(false); chip.current?.focus() }
    else if (e.key === 'Tab') setOpen(false)
  }
  return (
    <div className="prof" ref={root} onKeyDown={open ? key : undefined}>
      {open && (
        <div className="pop" role="menu" aria-label={t('menu_account')}>
          <button role="menuitem" type="button" onClick={go(onRequests)}><Ic d="requests" />{t('requests')}{unread > 0 && <span className="badge">{unread}</span>}</button>
          {onSupport && <button role="menuitem" type="button" onClick={go(onSupport)}><Ic d="support" />{t('support')}</button>}
          {extra && <button role="menuitem" type="button" onClick={go(onExtra)}><Ic d="doc" />{extra[0]}</button>}
          {me.role === 'admin' && <Link role="menuitem" to="/admin" onClick={() => setOpen(false)}><Ic d="admin" />College admin</Link>}
          {onCharacter && <button role="menuitem" type="button" onClick={go(onCharacter)}><Ic d="character" />{t('change_char')}</button>}
          <label className="mrow"><Ic d="lang" />{t('menu_lang')}
            <select value={lang} onChange={e => { setOpen(false); onLang(e.target.value as Lang) }}>
              {Object.entries(LANGS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select></label>
          {users && <label className="mrow"><Ic d="switch" />{t('menu_switch')}
            <select value={me.id} onChange={e => { setOpen(false); onSwitch(+e.target.value) }}>
              {users.filter(u => u.role !== 'ops').map(u => <option key={u.id} value={u.id}>{u.name} · {u.role} · {u.college}</option>)}
            </select></label>}
          <hr />
          <button role="menuitem" type="button" onClick={go(onSignOut)}><Ic d="out" />{t('signout')}</button>
        </div>
      )}
      <button ref={chip} className="userchip" type="button" aria-haspopup="menu" aria-expanded={open}
        onClick={e => { kb.current = e.detail === 0; setOpen(o => !o) }}>
        <span className="av" aria-hidden="true">{mascot ? <Mascot id={mascot} size={32} /> : <CodyOwl size={32} />}</span>
        <span>{me.name}<small>{me.role}</small></span>
        {unread > 0 && !open && <span className="dot" role="img" aria-label={`${unread} unread`} />}
        <span className="chev"><Ic d="chev" /></span>
      </button>
    </div>
  )
}

function BotMessage({ item, conv, mascot, onRevealed }: { item: Extract<Item, { kind: 'bot' }>; conv: number | null; mascot: string | null; onRevealed: () => void }) {
  const t = useT()
  const [revealed, setRevealed] = useState(!item.animate)
  const face = (thinking: boolean) => (  // Cody, the assistant: the brand glyph, pulsing while it works
    <span className={'brand cbot' + (thinking ? ' pulse' : '')} aria-hidden="true">
      <CodyOwl size={32} />
    </span>)
  if (item.stored) {
    const m = item.stored
    return (
      <div className="msg bot cody">{face(false)}<div className="body">
        <div className="text">{m.content}</div>
        <Sources list={m.sources ?? []} />
        <Meta j={{ message_id: m.id, path: 'history', tools: (m.tools ?? '').split(',').filter(Boolean), rating: m.rating }}
          text={m.content} secs={null} question={item.q} conv={conv} />
      </div></div>
    )
  }
  const j = item.reply
  return (
    <div className="msg bot cody">{face(!j && !item.error)}<div className="body">
      {item.error ? <div className="text" style={{ color: 'var(--muted)' }}>{item.error}</div>
        : !j ? <Thinking t0={item.t0} mascot={mascot} />
        : <>
          <Reveal text={j.reply} animate={item.animate} onDone={() => { setRevealed(true); onRevealed() }} />
          {revealed && <>
            <Sources list={j.sources ?? []} />
            {j.pending.map(p => <ConfirmCard key={p.id} p={p} />)}
            <Meta j={j} text={j.reply} secs={item.secs ?? null} question={item.q} conv={conv} />
            {j.handoff && <div style={{ marginTop: 8 }}><SupportButton label={t('send_support')} message={item.q} category="other" conv={conv} /></div>}
          </>}
        </>}
    </div></div>
  )
}

function Empty({ name, chips, onPick, busy, mascot, nick }: { name: string; chips?: string[]; onPick: (c: string) => void; busy: boolean; mascot: string | null; nick: string }) {
  const t = useT()
  const lang = useContext(LangContext)
  const hour = new Date().getHours()
  const first = name.replace(/^(Dr\.|Prof\.|Parent of)\s*/, '').split(' ')[0]
  return (
    <div className="empty">
      <Self id={mascot} size={mascot ? 180 : 96} mood="wave" tilt />
      {mascot && <div className="secs" style={{ margin: '6px 0 10px' }}>{nick}</div>}
      <h1>{hour < 12 ? t('morning') : hour < 17 ? t('afternoon') : t('evening')}{first ? `, ${first}` : ''}</h1>
      <p><strong>I'm Cody, your assistant.</strong><br />{t('empty_sub')}</p>
      <div className="grid">
        {chips ? chips.map(c => (
          <button key={c} className="suggest" type="button" disabled={busy} onClick={() => onPick(c)}>
            {c}{HINTS[c] && lang === 'en' && <small>{HINTS[c]}</small>}
          </button>
        )) : [1, 2, 3, 4].map(i => <div key={i} className="skeleton" />)}
      </div>
    </div>
  )
}

function Composer({ busy, chips, onSend, onStop }: { busy: boolean; chips: string[]; onSend: (t: string) => void; onStop: () => void }) {
  const t = useT()
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    const el = box.current
    if (el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 200) + 'px' }
  }, [text])
  const submit = (e?: FormEvent) => {
    e?.preventDefault()
    if (busy) return onStop()
    if (text.trim()) { onSend(text); setText('') }
  }
  return (
    <footer>
      <div className="composer-wrap">
        {chips.length > 0 && (
          <div className="chips" aria-label="Quick replies">
            {chips.map(c => <button key={c} className="chip" type="button" disabled={busy} onClick={() => onSend(c)}>{c}</button>)}
          </div>
        )}
        <form className="composer" onSubmit={submit}>
          <label htmlFor="msg" className="sr">Message</label>
          <textarea id="msg" ref={box} rows={1} maxLength={1000} placeholder={t('placeholder')} autoComplete="off" value={text}
            onChange={e => setText(e.target.value)}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) submit(e) }} />
          <button className={'send' + (busy ? ' stop' : '')} type="submit" aria-label={busy ? 'Stop' : 'Send'} disabled={!busy && !text.trim()}>
            {busy ? <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="3" y="3" width="10" height="10" rx="2" fill="currentColor" /></svg>
              : <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>}
          </button>
        </form>
        <div className="hint">{t('hint')}</div>
      </div>
    </footer>
  )
}

/** The student's mascot, or Cody's owl for everyone else (admin, faculty, parent). */
function Self({ id, size, mood, tilt }: { id: string | null; size: number; mood?: ComponentProps<typeof Mascot>['mood']; tilt?: boolean }) {
  return id ? <Mascot id={id} size={size} mood={mood} tilt={tilt} /> : <CodyOwl size={size} />
}

function Conversations({ mascot, list, active, onOpen, onDeleted }: { mascot: string | null; list: Conversation[]; active: number | null; onOpen: (id: number) => void; onDeleted: (id: number) => void }) {
  const t = useT()
  const toast = useToast()
  const [confirming, setConfirming] = useState<number | null>(null)
  if (!list.length) return <p className="secs" style={{ padding: '0 10px' }}><Self id={mascot} size={48} /><br />{t('no_chats')}</p>
  return <>{list.map(c => (
    <div key={c.id}>
      <div className={'conv' + (c.id === active ? ' active' : '')}>
        <button className="open" type="button" onClick={() => onOpen(c.id)}><span>{c.title || '…'}</span><small>{ago(c.updated_ts)}</small></button>
        <button className="icon del" type="button" aria-label={t('del_q')} onClick={() => setConfirming(c.id)}>✕</button>
      </div>
      {confirming === c.id && (
        <div className="confirmdel">{t('del_q')}
          <button className="ghost" type="button" onClick={async () => {
            try { await api(`/conversations/${c.id}`, { method: 'DELETE' }); toast(t('deleted')); onDeleted(c.id) } catch (e) { toast((e as Error).message) }
            setConfirming(null)
          }}>{t('del_yes')}</button>
          <button className="ghost" type="button" onClick={() => setConfirming(null)}>{t('del_no')}</button>
        </div>
      )}
    </div>
  ))}</>
}

function NewRequest({ conv, onSent }: { conv: number | null; onSent: (id: number) => void }) {
  const t = useT()
  const toast = useToast()
  const [cat, setCat] = useState('how_to')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const cats = t('cats')
  const go = async () => {
    if (msg.trim().length < 3) return toast('Please describe the problem')
    setBusy(true)
    try {
      const r = await api<{ ticket_id: number }>('/support', { body: { category: cat, message: msg, conversation_id: conv } })
      window.dispatchEvent(new Event('tickets-changed'))
      onSent(r.ticket_id)
    } catch (e) { toast((e as Error).message); setBusy(false) }
  }
  return <>
    <p className="secs">{t('support_note')}</p>
    <select className="field" aria-label="Topic" value={cat} onChange={e => setCat(e.target.value)}>
      {['how_to', 'login_account', 'data_correction', 'bug', 'other'].map((v, i) => <option key={v} value={v}>{cats[i]}</option>)}
    </select>
    <textarea className="field" rows={5} maxLength={1500} aria-label="Describe the problem" placeholder={t('describe')} autoFocus
      value={msg} onChange={e => setMsg(e.target.value)} />
    <button className="primary" type="button" disabled={busy} onClick={go}>{busy ? t('sending') : t('send_support')}</button>
  </>
}

import { useState, type FormEvent } from 'react'
import { Mascot, MASCOTS } from '../shared/Mascot'

/** Pick your character and name it. onDone saves; onCancel only when changing an existing pick. */
export function Setup({ m0, n0, onDone, onCancel }: { m0: string | null; n0: string; onDone: (m: string, n: string) => void; onCancel?: () => void }) {
  const [m, setM] = useState(m0 ?? MASCOTS[0].id)
  const [n, setN] = useState(n0)
  const [typed, setTyped] = useState(false)  // until they type, picking a card suggests that character's nickname
  const pick = (id: string) => { setM(id); if (!typed) setN(MASCOTS.find(x => x.id === id)!.nick) }
  const go = (e: FormEvent) => { e.preventDefault(); onDone(m, n) }
  return (
    <main className="setup">
      <h1>Pick your character</h1>
      <p className="secs" style={{ margin: 0 }}>Choose the one that looks like you, and give it a name.</p>
      <div className="stage"><Mascot key={m} id={m} size={220} mood="wave" tilt /></div>
      {MASCOTS.find(x => x.id === m)?.glb && <p className="secs" style={{ margin: 0 }}>Drag to turn me around</p>}
      <fieldset className="pick">
        <legend className="sr">Choose a character</legend>
        {MASCOTS.map(x => (
          <label key={x.id}>
            <input className="sr" type="radio" name="mascot" value={x.id} checked={m === x.id} onChange={() => pick(x.id)} />
            <Mascot id={x.id} size={64} />{x.label}
          </label>
        ))}
      </fieldset>
      <form onSubmit={go}>
        <label htmlFor="cody-name" className="sr">Your character's name</label>
        <input id="cody-name" className="field" style={{ width: 200, margin: 0 }} maxLength={20} value={n}
          onChange={e => { setN(e.target.value); setTyped(true) }} />
        <button className="primary" type="submit">Start chatting</button>
        {onCancel && <button className="ghost" type="button" onClick={onCancel}>Cancel</button>}
      </form>
    </main>
  )
}

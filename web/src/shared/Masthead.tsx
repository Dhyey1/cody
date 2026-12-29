import { Link } from 'react-router-dom'
import { CodyOwl } from './CodyOwl'

// Cody's owl + name and an optional area tag. Clickable when given `to` (a route) or `onClick`: the logo means "new chat".
export function Masthead({ tag, to, onClick }: { tag?: string; to?: string; onClick?: () => void }) {
  const mark = <><CodyOwl size={26} /><span className="name">Cody</span></>
  return (
    <div className="brand">
      {to ? <Link className="home" to={to} aria-label="Cody: new chat">{mark}</Link>
        : onClick ? <button className="home" type="button" aria-label="Cody: new chat" onClick={onClick}>{mark}</button>
        : mark}
      {tag && <span className="tag">{tag}</span>}
    </div>
  )
}

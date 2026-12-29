// /internal: the platform team. One staff sign-in (password + authenticator code) for the desk and the console.
import { Navigate, Route, Routes } from 'react-router-dom'
import { AreaContext, SetPassword, StaffSignIn, useSession } from '../shared/session'
import Console from './Console'
import Desk from './Desk'

export default function Internal() {
  const s = useSession('staff')
  const gate = (page: React.ReactNode) => !s.ready ? null : !s.me ? <StaffSignIn onIn={s.signedIn} /> : page
  return (
    <AreaContext.Provider value="staff">
      <Routes>
        <Route path="set-password" element={<SetPassword area="staff" />} />
        <Route path="desk/*" element={gate(s.me && <Desk me={s.me} onSignOut={s.signOut} />)} />
        <Route path="console/*" element={gate(s.me && <Console me={s.me} onSignOut={s.signOut} />)} />
        <Route path="*" element={<Navigate to="/internal/desk" replace />} />
      </Routes>
    </AreaContext.Provider>
  )
}

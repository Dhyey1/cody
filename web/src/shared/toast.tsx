import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react'

const ToastContext = createContext<(msg: string) => void>(() => {})

export function ToastProvider({ children, className = 'toast' }: { children: ReactNode; className?: string }) {
  const [msg, setMsg] = useState('')
  const [show, setShow] = useState(false)
  const timer = useRef<number | undefined>(undefined)
  const toast = useCallback((m: string) => {
    setMsg(m)
    setShow(true)
    clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setShow(false), 2400)
  }, [])
  return (
    <ToastContext.Provider value={toast}>
      {children}
      <div className={className + (show ? ' show' : '')} role="status">{msg}</div>
    </ToastContext.Provider>
  )
}

export const useToast = () => useContext(ToastContext)

import { createContext, useContext } from 'react'
import en from './locales/en.json'
import gu from './locales/gu.json'
import hi from './locales/hi.json'
import mr from './locales/mr.json'

export const LANGS = { en: 'English', hi: 'हिन्दी', gu: 'ગુજરાતી', mr: 'मराठी' } as const
export type Lang = keyof typeof LANGS
type Strings = typeof en
const ALL: Record<Lang, Partial<Strings>> = { en, hi, gu, mr }

export const LangContext = createContext<Lang>('en')

/** t("copy") in the current language, falling back to English. */
export function useT() {
  const lang = useContext(LangContext)
  return <K extends keyof Strings>(key: K): Strings[K] => (ALL[lang][key] ?? en[key]) as Strings[K]
}

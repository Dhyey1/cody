export function ago(ts: number | null | undefined): string {
  if (!ts) return '–'
  const s = Math.max(0, Date.now() / 1000 - ts)
  return s < 60 ? `${Math.round(s)}s ago` : s < 3600 ? `${Math.round(s / 60)} min ago`
    : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`
}

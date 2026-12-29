import { apiBlob, type Area } from './api'

/** Open a college document (needs the token, so fetched as a blob) in a new tab, at a page for PDFs. */
export async function openDoc(docId: number, page: number | null, area: Area = 'app') {
  const tab = window.open('', '_blank')  // opened now, inside the click, so popup blockers allow it
  try {
    const url = URL.createObjectURL(await apiBlob(`/kb/docs/${docId}/file`, { area }))
    if (tab) tab.location.href = url + (page ? `#page=${page}` : '')
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  } catch (e) {
    tab?.close()
    throw e
  }
}

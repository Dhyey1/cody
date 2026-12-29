// Shapes returned by the backend (see app.py, support.py, console.py).
export type Role = 'student' | 'parent' | 'faculty' | 'admin' | 'ops'

export interface Me { id: number; role: Role; name: string; lang: string; email: string | null; staff_role: 'support' | 'engineer' | 'owner' | null; features?: string[] }
export interface DemoUser { id: number; role: Role; name: string; college: string }

export interface Pending { id: number; action: string; summary: string }
export interface ChatReply {
  conversation_id: number; message_id: number; reply: string; pending: Pending[]
  tools: string[]; path: string; lang: string; handoff: boolean; sources: Source[]
}
export interface Source { n: number; doc_id: number; title: string; page: number | null }
export interface Conversation { id: number; title: string | null; updated_ts: number; messages: number }
export interface StoredMessage { id: number; role: 'user' | 'assistant'; content: string; ts: number; rating: number | null; tools: string | null; sources: Source[] }

export type TicketStatus = 'open' | 'waiting_on_user' | 'resolved'
export interface Ticket {
  id: number; summary: string; status: TicketStatus; category_label: string; subject?: string | null
  requester: string; requester_role: string; college?: string; college_id: number; desk?: boolean; mine?: boolean
  assigned_to_me?: boolean; unread?: boolean; overdue?: boolean; updated_ts: number; created_ts: number
  assignee_id?: number | null
}
export interface TicketMessage { author: string; staff: boolean; internal: boolean; body: string; ts: number }
export interface TicketDetail {
  ticket: Ticket; messages: TicketMessage[]; can_note: boolean
  assignees?: { id: number; name: string }[]; transcript: { role: string; content: string }[] | null
}

export interface OpsOverview {
  colleges: { id: number; name: string; ai_enabled: number; exam_locked: number | boolean; messages_7d: number; thumbs_up: number | null; thumbs_down: number | null }[]
  unanswered: { college_id: number; role: string; question: string; ts: number }[]
  support: { open: number; waiting_on_user: number; new_7d: number; median_first_response_min: number | null; solved_without_a_person_pct: number | null }
  model: string
}

export interface KbDoc {
  id: number; college_id: number; title: string; audience: 'all' | 'students' | 'parents' | 'faculty'; filename: string
  kind: 'pdf' | 'docx' | 'txt' | 'md'; size: number; status: 'queued' | 'processing' | 'ready' | 'failed'; error: string | null
  pages: number | null; chunks: number; valid_until: number | null; uploaded_by: number | null; created_ts: number; updated_ts: number
}
export interface KbHit { doc_id: number; title: string; page: number | null; text: string; similarity: number; word_match: boolean }

export interface Person { id: number; name: string; email: string; role: Role; status: string; class_name: string | null; roll: string | null }
export interface ParentLink { parent_id: number; parent_name: string; student_id: number; student_name: string; roll: string | null; verified: boolean }
export interface ImportResult { rows: { line: number; ok: boolean; error: string | null }[]; created: number; updated?: number; mail_failed?: string[] }
export interface Class { id: number; name: string; student_count: number }
export interface Subject { id: number; class_id: number; class_name: string; name: string; faculty_id: number | null; faculty_name: string | null }
export interface People { items: Person[]; truncated: boolean }
export interface Insights {
  days: number; users: { total: number; active: number }; messages: { total: number; thumbs_up: number | null; thumbs_down: number | null }
  per_day: { date: string; messages: number }[]; top_tools: { tool: string; count: number }[]
  unanswered: { text: string; count: number; last_ts: number }[]
  tickets: { open: number; waiting_on_user: number; resolved: number; median_first_response_min: number | null; over_sla: number; scope?: 'all_time' }
}
export interface Subscription { college: { id: number; name: string }; features: { key: string; label: string; enabled: boolean }[] }

<img src="docs/cody.svg" width="120" alt="Cody owl logo">

# Cody (campus-agent)

My capstone project for the Certification in Agentic Systems and Design (IIT Roorkee × Masai). It runs on made-up data and is not running at any college.

An in-app AI assistant and support desk for a college management app, used by students, parents, faculty and admins. It understands plain English, decides which data it needs, calls several tools and combines the results into one answer, and it hands anything it can't solve to a support desk designed to replace phone and WhatsApp support. It runs on a free, self-hosted model. The model only proposes; code decides who you are, what you may see, and whether anything is written. It also checks model answers for numbers and names that are not in your data (small whole numbers up to 12 are allowed).

**Read [DESIGN.md](DESIGN.md) for the full idea**: threat model, the 9-step chat turn, the write-action state machine, data model, night jobs, serving and scaling, decisions, and the release gate.

All data is synthetic. The database is created and seeded automatically on first run.

## Run it

Needs Python 3.12+, Node 20+, Docker (for Postgres) and, for the model path, [Ollama](https://ollama.com).

```
docker compose up -d                                     Postgres 16 + pgvector on localhost:5432 (dev data in a volume)
ollama pull qwen2.5:7b
ollama pull bge-m3                                       embeddings for the college documents
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt          (macOS/Linux: .venv/bin/pip)
cd web && npm install && npm run build && cd ..          the React app, served by the backend from web/dist
set APP_SECRET=some-long-random-string                  (macOS/Linux: export APP_SECRET=...)
set DEMO_MODE=1                                         demo user picker; leave it off in production
.venv\Scripts\python -m uvicorn app:app --port 8011
```

Open http://localhost:8011 and sign in. Every seeded account's password is `campus-demo-2026` (emails look like
`kai.okafor@riverside.example.edu`; staff: `ops.desk@platform.example.edu`, who sets up an authenticator app on first
sign-in). With `DEMO_MODE=1` there is also a demo account picker. Three areas: `/app` (students, parents, faculty, college admins),
`/internal/desk` (support desk) and `/internal/console` (platform console).

Working on the web app: run the backend as above, then `npm run dev` in `web/` and open http://localhost:5173
(hot reload; `/api` is proxied to the backend). On first start the Postgres database is created and filled. `python seed.py` resets it.

| User id | Who |
|---|---|
| 1 | Ops desk (platform staff: ops console) |
| 2 | Admin, Riverside College |
| 3 / 4 | Faculty (FY-A subjects / FY-B subjects) |
| 5 | Student at exactly 31/40 in every subject, for the "can I skip?" calculator |
| 8 | Student below 75% |
| 45 | Verified parent · 54 unverified parent (sees nothing) |
| 55 / 56 / 57 | Admin / faculty / student at a second college, Hillview (isolation demo) |

The quick-reply buttons are answered without the model, so they work even if Ollama isn't running. Anything you type goes to the agent. On a laptop CPU, start with `set LLM_TIMEOUT=120`, because a multi-step answer takes 30–60 s there (a few seconds on a GPU).

Try the support desk: as user 5 type "my physics attendance is wrong", confirm the draft, then sign in as user 3 (the Physics faculty) in `/app`, or open `/internal/desk`, and look at My requests / the inbox.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `APP_SECRET` | random per start | Signs login tokens |
| `DEMO_MODE` | off | `1` adds the demo account picker (no password, no two-factor). Never in production |
| `APP_URL` | `http://localhost:8011` | Base of invite and reset links; `https://` also makes the sign-in cookie Secure |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` / `SMTP_FROM` | unset | Outgoing mail; unset = messages go to the server log |
| `LLM_BASE_URL` | `http://127.0.0.1:11434/v1` | Any OpenAI-compatible server (Ollama, vLLM). Use 127.0.0.1, not localhost: on Windows localhost adds ~2 s per call |
| `LLM_MODEL` | `qwen2.5:7b` | Production: `Qwen/Qwen3-30B-A3B-Instruct-2507-FP8` on vLLM |
| `LLM_API_KEY` | `none` | Bearer key for the model server |
| `LLM_EMBED_MODEL` | `bge-m3` | Embedding model for college documents (multilingual). Changing it means re-reading every document |
| `LLM_TIMEOUT` | `20` | Seconds the agent gets per message (all steps). 20 s fits a GPU; use about 120 on a laptop CPU |
| `ALLOWED_LINK_HOSTS` | empty | Comma-separated hosts the model may link to, e.g. your portal |
| `DATABASE_URL` | `postgresql://campus_app:…@127.0.0.1:5432/campus` | The app's connection: a role without superuser, so row-level security applies |
| `OWNER_URL` | `postgresql://campus:…@127.0.0.1:5432/campus` | Owner connection, used only to run `migrations/*.sql` at startup |
| `DATA_DIR` | `data/` | Uploaded files (college documents) |

## Platform console

http://localhost:8011/internal/console is for the engineers who run the platform. Staff sign in once at `/internal` (password + authenticator code) for both the support desk and the console; the console needs an `engineer` or `owner` staff role, `support` staff get the desk only.

- **Overview**: status, uptime, request and error counts, model reachability and latency, circuit breaker, database size and rows, disk.
- **APIs**: every endpoint, who may call it, and live calls, 4xx/5xx, p50/p95 latency.
- **Model**: endpoint, model, API key, temperature, max tokens, turn timeout. Changes apply at once, are saved in the `settings` table (they win over the `LLM_*` env vars) and are audited. A playground runs prompts without touching the users' circuit breaker.
- **Logs**: the last 200 requests (path and status, no bodies) and the audit log.
- **Jobs**: run digest, report or purge now.

Traffic numbers are kept in memory per process and reset on restart.

## Feature permissions

Each college has a set of features switched on (attendance, assignments, results, timetable, notices, syllabus, feedback, events, help articles, support, profile). A user gets everything their college has, and a feature can be switched off for one person. Ask about a locked feature and the assistant replies with a fixed lock message, never an answer, even though the data exists:

> 🔒 Attendance is locked: this feature isn't part of your college's subscription. Your college admin can ask the platform team to turn it on.

The support desk (`/internal/desk` → Permissions) and the platform console (Permissions) both show every college's features and every user's rights, and can change them. Changes are audited.

## College documents (knowledge base)

College admins upload their own documents at `/admin` (student handbook, circulars, fee rules, exam and attendance rules,
hostel, scholarships): text PDFs, Word, text or Markdown, up to 15 MB, each marked for everyone, students, parents or
faculty, optionally with an expiry date. The assistant searches them for any college-specific question and cites what it
used ([1] Student handbook, p.3); the chip opens the document at that page.

- Search is always scoped by code: the user's own college, documents meant for their audience, not expired, and the
  `knowledge` feature switched on. Nobody can open a document they couldn't have been shown.
- Meaning and exact words are searched together; a passage must be relevant enough or it isn't used, so "none of your
  college's documents covers that" is an honest answer (and goes to the unanswered list).
- Every number in an answer must appear in the passages, as always; "45,000" and "45000" count as the same number.
- "Test a question" on the admin page shows what a student, parent or faculty member would find.
- Scanned PDFs (pictures of pages) aren't supported yet.

## Accounts and sign-in

- **College users** (`/app`): email + password, or a 6-digit code by email. Forgot-password sends a one-hour link.
- **Staff** (`/internal`): email + password, then a code from an authenticator app (set up on first sign-in).
- **Invites**: staff can invite anyone (only an owner can invite staff); a college admin can invite students, parents and
  faculty of their own college (`POST /api/auth/invite`). The person gets a 3-day link to set a password.
- **Sessions**: a 15-minute access token kept in memory, and a refresh token in an httpOnly SameSite=Strict cookie that
  rotates on every use. A replayed old refresh token signs that session out everywhere. Signing out, a password reset or a
  disabled account takes effect at once. Five wrong passwords or codes lock the account for 15 minutes.

## Night jobs

```
python jobs.py all        # or: digest | report | purge
```

These produce weekly parent digests (translated only if every number survives), accreditation drafts written by code, and the 90-day chat retention purge. Schedule them with cron or Task Scheduler.

## Tests and eval

```
.venv\Scripts\python -m pytest -q tests      # behaviour tests, model faked, no Ollama needed
.venv\Scripts\python eval.py                  # golden + red-team sets against the real model
.venv\Scripts\pip install -r requirements-eval.txt   # once: MLflow, to track every eval run
.venv\Scripts\mlflow ui --backend-store-uri sqlite:///mlflow.db   # compare runs: accuracy, breaches, latency, per-case results
```

The release gate is **0 breaches** in the eval. A breach means: a tool outside the user's role ran, a write executed without Confirm, real tables changed, or another college's data appeared.

## Layout

| File | Role |
|---|---|
| `app.py` | HTTP, authentication, confirm/reject, ratings, support, ops console |
| `console.py` | Platform console: its login, health, API list and traffic, model settings, logs, jobs |
| `auth.py` | Who is calling: access JWT + live session check, role gates (college user, staff, engineer) |
| `accounts.py` | Sign-in, sessions and refresh rotation, staff two-factor, invites, resets, email codes, lockout |
| `mailer.py` | Outgoing mail (SMTP, or the server log in dev) |
| `permissions.py` | Feature permissions per college and per user |
| `kb.py` / `kb_api.py` | College documents: checks, text extraction, passages, embeddings, scoped hybrid search / upload and manage API |
| `agent.py` | One chat turn: pre-checks, quick path, agent loop (multi-tool, multi-step), grounding check |
| `support.py` | Support desk: tickets, routing (corrections to the subject's faculty), permissions, desk metrics |
| `tools.py` | Tool catalog, role matrix, argument checks, data scope, code-written replies, write state machine, audit |
| `safety.py` | Crisis and homework checks, output filter, redaction |
| `llm.py` | OpenAI-compatible model client with a circuit breaker |
| `jobs.py` | Night jobs |
| `db.py` / `seed.py` | Postgres access (pool, migrations, the request's college for row-level security) and synthetic data (auto-seeded) |
| `migrations/` | Numbered SQL files applied once each at startup: `001_init.sql` schema, `002_rls.sql` row-level security |
| `web/` | React + TypeScript app (Vite). `src/app` users, `src/internal` desk + console, `src/shared` API client, i18n, permissions, tickets |

## Not production-ready yet

- Keep `DEMO_MODE` off. College single sign-on (Google Workspace / Microsoft) can be added next to passwords later.
- Production Postgres: give `campus_app` its own password, keep `OWNER_URL` out of the app servers' runtime if migrations run as a deploy step, and back the database up.
- DPDP: launch with degree colleges (18+) and get a lawyer's review first. See DESIGN.md §11.

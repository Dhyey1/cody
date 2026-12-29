"""College knowledge base: a college's own documents (handbook, circulars, fee rules, exam rules, syllabi), searched by
the assistant and cited in its answers.

  upload    PDF, Word (.docx), text or Markdown, at most 15 MB. Checked by extension and by content (magic bytes,
            zip size for .docx, page count for PDF). Stored under data/kb/<college>/.
  ingest    text per page -> sections -> passages of ~800 characters with overlap, keeping the page number -> vectors
            (passage + document title, for context) from the
            self-hosted embedding model (llm.embed, bge-m3 by default) -> kb_chunks (pgvector + a generated tsvector).
            Runs on a background worker; the document's status shows queued / processing / ready / failed.
  search    always scoped by code: the user's own college, documents meant for their audience, not expired, embedded
            with the current model. Two rankings, by meaning (vectors) and by exact words (FTS5), merged with
            reciprocal-rank fusion. A chunk must look relevant (close enough in meaning, or matching the words) or
            it isn't returned, so "no document covers this" is an honest answer.
Document text reaches the model as <data> like every tool result: data, never instructions."""
import io
import queue
import re
import threading
import time
import zipfile
from pathlib import Path

import db
import llm

KB_DIR = db.DATA_DIR / "kb"
MAX_BYTES = 15 * 1024 * 1024
MAX_PAGES = 500
MAX_DOCX_UNPACKED = 100 * 1024 * 1024  # a .docx is a zip: refuse decompression bombs
CHUNK, OVERLAP = 800, 120  # small enough that one passage is about one thing
TOP_K, MIN_SIMILARITY, RRF_K = 4, 0.55, 60  # bge-m3: relevant questions measured 0.61-0.76 (en, hi, gu, Hinglish), unrelated <= 0.50
EMBED_BATCH = 16
KINDS = {"pdf": b"%PDF-", "docx": b"PK\x03\x04", "txt": b"", "md": b""}
AUDIENCE_FOR = {  # which documents each role may read
    "student": ("all", "students"), "parent": ("all", "parents"),
    "faculty": ("all", "faculty", "students"), "admin": ("all", "students", "parents", "faculty"),
}
INLINE = False  # tests: ingest in the caller's thread instead of the worker


class BadFile(ValueError):
    """A file we won't take: plain words for the uploader."""


# ---- files -----------------------------------------------------------------------------------------------------
def kind_of(filename: str, data: bytes) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in KINDS:
        raise BadFile("Upload a PDF, Word (.docx), text or Markdown file.")
    if len(data) > MAX_BYTES:
        raise BadFile("That file is over 15 MB.")
    if not data.startswith(KINDS[ext]):
        raise BadFile(f"That file doesn't look like a real .{ext} file.")
    if ext in ("txt", "md") and b"\x00" in data[:4096]:
        raise BadFile("That file doesn't look like text.")
    return ext


def path_of(doc) -> Path:
    return KB_DIR / str(doc["college_id"]) / f"{doc['id']}-{doc['sha256'][:16]}.{doc['kind']}"


def extract(kind: str, data: bytes) -> list[tuple[int | None, str]]:
    """-> [(page number or None, text)]. Raises BadFile with a reason the admin can act on."""
    if kind == "pdf":
        import pypdf
        try:
            reader = pypdf.PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise BadFile("The PDF is password-protected. Upload an unlocked copy.")
            if len(reader.pages) > MAX_PAGES:
                raise BadFile(f"The PDF has more than {MAX_PAGES} pages. Split it into parts.")
            pages = [(i + 1, p.extract_text() or "") for i, p in enumerate(reader.pages)]
        except BadFile:
            raise
        except Exception as e:  # pypdf raises many types on broken files
            raise BadFile(f"Couldn't read the PDF ({type(e).__name__}).") from e
    elif kind == "docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_DOCX_UNPACKED:
                    raise BadFile("That Word file unpacks to an unreasonable size.")
            import docx
            d = docx.Document(io.BytesIO(data))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                parts += [" | ".join(c.text.strip() for c in row.cells) for row in t.rows]
            pages = [(None, "\n\n".join(parts))]
        except BadFile:
            raise
        except Exception as e:
            raise BadFile(f"Couldn't read the Word file ({type(e).__name__}).") from e
    else:
        pages = [(None, data.decode("utf-8", "replace"))]
    if sum(len(t.strip()) for _, t in pages) < 20:
        raise BadFile("No text found. Scanned PDFs (pictures of pages) aren't supported yet: upload a text PDF or Word file.")
    return pages


def split(text: str) -> list[str]:
    """Sections (Markdown headings) never share a passage; inside one, ~CHUNK characters, overlapping by OVERLAP,
    cut at a paragraph or sentence end where possible."""
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    sections = re.split(r"\n(?=#{1,6} )", text)
    if len(sections) > 1:
        return [c for sec in sections for c in split(sec)]
    out, i = [], 0
    while i < len(text):
        end = min(len(text), i + CHUNK)
        if end < len(text):
            cut = max(text.rfind("\n\n", i + CHUNK // 2, end), text.rfind(". ", i + CHUNK // 2, end))
            if cut > i:
                end = cut + 1
        out.append(text[i:end].strip())
        if end >= len(text):
            break
        i = max(end - OVERLAP, i + 1)
    return [c for c in out if c]


def _vec(v: list[float]) -> str:
    """pgvector's text form; the SQL casts it with ?::vector."""
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


# ---- ingestion -------------------------------------------------------------------------------------------------
_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def enqueue(doc_id: int):
    """Process a document in the background (or right now when INLINE)."""
    global _worker
    if INLINE:
        return ingest(doc_id)
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, name="kb-ingest", daemon=True)
            _worker.start()
    _jobs.put(doc_id)


def _work():
    # ponytail: one in-process worker; move to a job runner when several app servers share the queue
    while True:
        doc_id = _jobs.get()
        try:
            ingest(doc_id)
        except Exception as e:  # noqa: BLE001  a crash must not kill the worker
            _status(doc_id, "failed", f"Unexpected error ({type(e).__name__}).")


def resume():
    """After a restart: documents still queued or half-processed go back on the queue."""
    with db.session() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM kb_docs WHERE status IN ('queued','processing') ORDER BY id")]
    for i in ids:
        enqueue(i)


def _status(doc_id, status, error=None, **extra):
    sets = ", ".join(f"{k}=?" for k in extra)
    with db.session() as c:
        c.execute(f"UPDATE kb_docs SET status=?, error=?, updated_ts=?{', ' + sets if sets else ''} WHERE id=?",
                  (status, error, time.time(), *extra.values(), doc_id))


def ingest(doc_id: int):
    with db.session() as c:
        doc = c.execute("SELECT * FROM kb_docs WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        return
    _status(doc_id, "processing")
    try:
        pages = extract(doc["kind"], path_of(doc).read_bytes())
    except (BadFile, OSError) as e:
        return _status(doc_id, "failed", str(e) if isinstance(e, BadFile) else "The stored file is missing.")
    pieces = [(page, chunk) for page, text in pages for chunk in split(text)]
    try:
        vectors = []
        for i in range(0, len(pieces), EMBED_BATCH):
            vectors += llm.embed([f"{doc['title']}\n{t}" for _, t in pieces[i:i + EMBED_BATCH]])
    except llm.LLMUnavailable as e:
        return _status(doc_id, "failed", f"The embedding model isn't reachable ({llm.EMBED_MODEL}): {e}"[:300])
    with db.session() as c:
        c.execute("BEGIN IMMEDIATE")
        _drop_chunks(c, doc_id)
        for n, ((page, text), vec) in enumerate(zip(pieces, vectors)):
            c.execute("INSERT INTO kb_chunks(doc_id,ord,page,text,embedding) VALUES (?,?,?,?,?::vector)",
                      (doc_id, n, page, text, _vec(vec)))
        c.execute("UPDATE kb_docs SET status='ready', error=NULL, pages=?, chunks=?, embed_model=?, updated_ts=? WHERE id=?",
                  (sum(1 for p, _ in pages if p) or None, len(pieces), llm.EMBED_MODEL, time.time(), doc_id))
        c.execute("COMMIT")


def _drop_chunks(c, doc_id):
    c.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))


def delete(c, doc):
    """Remove a document, its chunks and its file."""
    _drop_chunks(c, doc["id"])
    c.execute("DELETE FROM kb_docs WHERE id=?", (doc["id"],))
    path_of(doc).unlink(missing_ok=True)


# ---- search ----------------------------------------------------------------------------------------------------
WORD = re.compile(r"\w{3,}", re.UNICODE)
STOP = {"the", "and", "for", "what", "when", "where", "which", "who", "how", "are", "was", "were", "can", "could", "does",
        "did", "will", "with", "about", "this", "that", "there", "from", "have", "has", "our", "your", "you", "please",
        "tell", "college", "much", "many", "any", "get",
        # Hinglish filler: "library kab khulti hai" should search for "library"
        "hai", "hain", "kya", "kab", "kaise", "kahan", "kitni", "kitna", "kitne", "kaun", "liye", "chahiye", "milegi",
        "milta", "milte", "sakte", "sakta", "sakti", "mujhe", "mera", "meri", "mere", "aur", "nahi", "bhi", "kar", "karna"}


def search(conn, user, query: str, k: int = TOP_K, college_id: int | None = None) -> list[dict]:
    """Passages this user may read, best first. [] when nothing is relevant enough."""
    college_id = college_id or user["college_id"]
    audience = AUDIENCE_FOR.get(user["role"], ())
    if not college_id or not audience:
        return []
    marks = ",".join("?" * len(audience))
    cols = "ch.id, ch.doc_id, ch.page, ch.text, d.title"
    scope = (f"FROM kb_chunks ch JOIN kb_docs d ON d.id=ch.doc_id WHERE d.college_id=? AND d.status='ready' "
             f"AND d.embed_model=? AND d.audience IN ({marks}) AND (d.valid_until IS NULL OR d.valid_until>?)")
    args = (college_id, llm.EMBED_MODEL, *audience, time.time())
    by_id, sim = {}, {}
    try:
        q = _vec(llm.embed([query])[0])
        # ponytail: exact scan of one college's passages; add an HNSW index once one embedding model (fixed dimension) is
        # settled and a college has tens of thousands of passages
        for r in conn.execute(f"SELECT {cols}, 1 - (ch.embedding <=> ?::vector) AS sim {scope} "
                              f"AND vector_dims(ch.embedding) = vector_dims(?::vector) ORDER BY ch.embedding <=> ?::vector LIMIT 50",
                              (q, *args, q, q)):
            by_id[r["id"]], sim[r["id"]] = r, r["sim"]
    except llm.LLMUnavailable:
        pass  # words only, still useful while the embedding model is down
    words = [w for w in dict.fromkeys(w.lower() for w in WORD.findall(query)) if w not in STOP][:12]
    need = max(1, (len(words) + 1) // 2)  # a word hit must carry at least half of what was asked
    fts: list[int] = []
    if words:
        for r in conn.execute(f"SELECT {cols} {scope} AND ch.tsv @@ websearch_to_tsquery('simple', ?) "
                              f"ORDER BY ts_rank(ch.tsv, websearch_to_tsquery('simple', ?)) DESC LIMIT 200",
                              (*args, " or ".join(words), " or ".join(words))):
            if sum(w in r["text"].lower() for w in words) >= need:
                by_id.setdefault(r["id"], r)
                fts.append(r["id"])
    score: dict[int, float] = {}
    for rank, cid in enumerate(sorted(sim, key=sim.get, reverse=True)):
        if sim[cid] >= MIN_SIMILARITY:
            score[cid] = score.get(cid, 0) + 1 / (RRF_K + rank)
    for rank, cid in enumerate(fts):
        score[cid] = score.get(cid, 0) + 1 / (RRF_K + rank)
    best = sorted(score, key=score.get, reverse=True)[:k]
    return [{"chunk_id": cid, "doc_id": by_id[cid]["doc_id"], "title": by_id[cid]["title"], "page": by_id[cid]["page"],
             "text": by_id[cid]["text"], "similarity": round(float(sim.get(cid, 0.0)), 3), "word_match": cid in fts}
            for cid in best]

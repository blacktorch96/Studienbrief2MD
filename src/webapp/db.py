import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    original_filename TEXT NOT NULL,
    pdf_stem TEXT NOT NULL,
    status TEXT NOT NULL,
    error_message TEXT,
    keywords TEXT NOT NULL DEFAULT '',
    chunk_size INTEGER NOT NULL,
    describe_images INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS redaction_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
);
"""


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
        if "describe_images" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN describe_images INTEGER NOT NULL DEFAULT 0")
        if "progress_done" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN progress_done INTEGER")
            conn.execute("ALTER TABLE documents ADD COLUMN progress_total INTEGER")
            conn.execute("ALTER TABLE documents ADD COLUMN progress_label TEXT")
        if "pause_requested" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0")
        if "vision_backend" not in columns:
            conn.execute("ALTER TABLE documents ADD COLUMN vision_backend TEXT NOT NULL DEFAULT 'local'")


@contextmanager
def get_conn(db_path: Path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def normalize_keywords(raw: str) -> str:
    """Trimmt, dedupliziert (case-insensitiv) und sortiert kommagetrennte Tags."""
    seen = {}
    for part in raw.split(","):
        tag = part.strip()
        if tag and tag.lower() not in seen:
            seen[tag.lower()] = tag
    return ", ".join(sorted(seen.values(), key=str.lower))


def insert_document(
    db_path: Path,
    doc_id: str,
    original_filename: str,
    pdf_stem: str,
    keywords: str,
    chunk_size: int,
    created_at: str,
    describe_images: bool = False,
    vision_backend: str = "local",
) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents
                (id, original_filename, pdf_stem, status, keywords, chunk_size, describe_images, vision_backend, created_at)
            VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?)
            """,
            (doc_id, original_filename, pdf_stem, normalize_keywords(keywords), chunk_size, int(describe_images), vision_backend, created_at),
        )


def update_status(db_path: Path, doc_id: str, status: str, error_message: str | None = None, finished_at: str | None = None) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET status = ?, error_message = ?, finished_at = ?, "
            "progress_done = NULL, progress_total = NULL, progress_label = NULL, pause_requested = 0 WHERE id = ?",
            (status, error_message, finished_at, doc_id),
        )


def update_progress(db_path: Path, doc_id: str, done: int, total: int, label: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET progress_done = ?, progress_total = ?, progress_label = ? WHERE id = ?",
            (done, total, label, doc_id),
        )


def update_keywords(db_path: Path, doc_id: str, keywords: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET keywords = ? WHERE id = ?",
            (normalize_keywords(keywords), doc_id),
        )


def set_pause_requested(db_path: Path, doc_id: str, value: bool) -> None:
    with get_conn(db_path) as conn:
        conn.execute("UPDATE documents SET pause_requested = ? WHERE id = ?", (int(value), doc_id))


def pause_requested(db_path: Path, doc_id: str) -> bool:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT pause_requested FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return bool(row and row["pause_requested"])


def requeue_document(db_path: Path, doc_id: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET status = 'queued', error_message = NULL, finished_at = NULL, pause_requested = 0 WHERE id = ?",
            (doc_id,),
        )


def set_image_description(db_path: Path, doc_id: str, backend: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            "UPDATE documents SET describe_images = 1, vision_backend = ? WHERE id = ?", (backend, doc_id)
        )


def get_document(db_path: Path, doc_id: str) -> sqlite3.Row | None:
    with get_conn(db_path) as conn:
        return conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()


def list_documents(db_path: Path, keyword_filter: str | None = None) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM documents ORDER BY created_at DESC").fetchall()
    if not keyword_filter:
        return rows
    needle = keyword_filter.lower()
    return [row for row in rows if needle in [k.strip().lower() for k in row["keywords"].split(",")]]


def list_pending(db_path: Path) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute(
            "SELECT * FROM documents WHERE status IN ('queued', 'converting') ORDER BY created_at ASC"
        ).fetchall()


def distinct_keywords(db_path: Path) -> list[str]:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT keywords FROM documents WHERE keywords != ''").fetchall()
    tags = {tag.strip() for row in rows for tag in row["keywords"].split(",") if tag.strip()}
    return sorted(tags, key=str.lower)


def delete_document(db_path: Path, doc_id: str) -> None:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


def get_setting(db_path: Path, key: str) -> str | None:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(db_path: Path, key: str, value: str) -> None:
    with get_conn(db_path) as conn:
        if value:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
        else:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))


def add_redaction_term(db_path: Path, term: str, created_at: str) -> None:
    term = term.strip()
    if not term:
        return
    with get_conn(db_path) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO redaction_terms (term, created_at) VALUES (?, ?)",
            (term, created_at),
        )


def delete_redaction_term(db_path: Path, term_id: int) -> None:
    with get_conn(db_path) as conn:
        conn.execute("DELETE FROM redaction_terms WHERE id = ?", (term_id,))


def list_redaction_terms(db_path: Path) -> list[sqlite3.Row]:
    with get_conn(db_path) as conn:
        return conn.execute("SELECT * FROM redaction_terms ORDER BY term COLLATE NOCASE").fetchall()

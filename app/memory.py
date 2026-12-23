"""SQLite storage: LangGraph checkpoints (conversation memory), documents and audit log."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    thread_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    chunks INTEGER NOT NULL,
    uploaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    action TEXT NOT NULL,
    thread_id TEXT,
    query TEXT,
    sources TEXT NOT NULL DEFAULT '[]',
    details TEXT NOT NULL DEFAULT '{}'
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path) -> sqlite3.Connection:
    """Open the database in WAL mode, also when several app processes are creating it at once."""
    db = sqlite3.connect(path, check_same_thread=False, timeout=30)
    for attempt in range(100):
        try:
            db.execute("PRAGMA journal_mode=WAL")  # SQLite does not wait for a lock here
            break
        except sqlite3.OperationalError:
            if attempt == 99:
                raise
            time.sleep(0.1)
    return db


class KeyedLocks:
    """A lock for each key in use (a conversation, a document): the second request waits for the first.

    It works within one app process, which is the default.
    """

    def __init__(self):
        self._guard = threading.Lock()
        self._locks: dict[str, list] = {}  # key -> [lock, number of requests using it]

    @contextmanager
    def __call__(self, key: str):
        with self._guard:
            entry = self._locks.setdefault(key, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._guard:
                entry[1] -= 1
                if not entry[1]:
                    del self._locks[key]


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = _connect(path)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.executescript(SCHEMA)
        # LangGraph gets its own connection; SqliteSaver guards it with its own lock.
        self.checkpointer = SqliteSaver(_connect(path))
        self.checkpointer.setup()

    def _run(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock, self._db:
            return [dict(row) for row in self._db.execute(sql, params).fetchall()]

    # Conversations
    def touch_conversation(self, thread_id: str, first_message: str) -> None:
        timestamp = now()
        title = " ".join(first_message.split())[:80]
        self._run(
            "INSERT INTO conversations (thread_id, title, created_at, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(thread_id) DO UPDATE SET updated_at = excluded.updated_at",
            (thread_id, title, timestamp, timestamp),
        )

    def has_conversation(self, thread_id: str) -> bool:
        return bool(self._run("SELECT 1 FROM conversations WHERE thread_id = ?", (thread_id,)))

    def list_conversations(self, limit: int = 100) -> list[dict]:
        return self._run("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC LIMIT ?", (limit,))

    # Uploaded documents
    def get_document(self, doc_id: str) -> dict | None:
        rows = self._run("SELECT * FROM documents WHERE doc_id = ?", (doc_id,))
        return rows[0] if rows else None

    def save_document(self, doc_id: str, filename: str, size_bytes: int, chunks: int) -> None:
        self._run(
            "INSERT OR REPLACE INTO documents (doc_id, filename, size_bytes, chunks, uploaded_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (doc_id, filename, size_bytes, chunks, now()),
        )

    def list_documents(self) -> list[dict]:
        return self._run("SELECT * FROM documents ORDER BY uploaded_at DESC, filename")

    # Audit log: queries, sources and actions
    def log(
        self,
        action: str,
        thread_id: str | None = None,
        query: str | None = None,
        sources: list | None = None,
        details: dict | None = None,
    ) -> None:
        self._run(
            "INSERT INTO audit_logs (timestamp, action, thread_id, query, sources, details) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (now(), action, thread_id, query, json.dumps(sources or []), json.dumps(details or {})),
        )

    def audit_logs(self, limit: int = 100) -> list[dict]:
        rows = self._run("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,))
        for row in rows:
            row["sources"] = json.loads(row["sources"])
            row["details"] = json.loads(row["details"])
        return rows

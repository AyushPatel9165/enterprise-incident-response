"""SQLite storage: LangGraph checkpoints (conversation memory), users/sessions, incidents, workflow runs, documents and audit log."""
import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

AUDIT_RETENTION_DAYS = 90

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    thread_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    user_id TEXT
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
    details TEXT NOT NULL DEFAULT '{}',
    user_email TEXT,
    status TEXT NOT NULL DEFAULT 'success'
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'analyst',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY,
    show_verification_badges INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'High',
    status TEXT NOT NULL DEFAULT 'Triage',
    description TEXT NOT NULL DEFAULT '',
    owner_name TEXT NOT NULL DEFAULT '',
    owner_id TEXT,
    thread_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    user_id TEXT,
    question TEXT NOT NULL,
    evidence_source TEXT NOT NULL,
    supported INTEGER,
    useful INTEGER,
    retries INTEGER NOT NULL DEFAULT 0,
    revisions INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    steps TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_workflow_thread ON workflow_runs(thread_id);
CREATE INDEX IF NOT EXISTS idx_incidents_updated ON incidents(updated_at DESC);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path) -> sqlite3.Connection:
    """Open the database in WAL mode, also when several app processes are creating it at once."""
    db = sqlite3.connect(path, check_same_thread=False, timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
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
    """A lock for each key in use (a conversation, a document): the second request waits for the first."""

    def __init__(self):
        self._guard = threading.Lock()
        self._locks: dict[str, list] = {}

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
            self._ensure_columns("conversations", {"user_id": "TEXT"})
            self._ensure_columns("audit_logs", {"user_email": "TEXT", "status": "TEXT NOT NULL DEFAULT 'success'"})
        self.checkpointer = SqliteSaver(_connect(path))
        self.checkpointer.setup()

    def _ensure_columns(self, table: str, columns: dict[str, str]) -> None:
        existing = {row["name"] for row in self._db.execute(f"PRAGMA table_info({table})").fetchall()}
        for col, definition in columns.items():
            if col not in existing:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")

    def _run(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock, self._db:
            return [dict(row) for row in self._db.execute(sql, params).fetchall()]

    # --- Users, sessions, resets, settings -----------------------------------

    def count_users(self) -> int:
        return int(self._run("SELECT COUNT(*) AS c FROM users")[0]["c"])

    def create_user(self, name: str, email: str, password_hash: str, role: str) -> dict:
        user_id = uuid.uuid4().hex
        created_at = now()
        self._run(
            "INSERT INTO users (id, name, email, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, name, email, password_hash, role, created_at),
        )
        return {"id": user_id, "name": name, "email": email, "role": role, "created_at": created_at}

    def get_user_by_email(self, email: str) -> dict | None:
        rows = self._run("SELECT * FROM users WHERE email = ?", (email,))
        return rows[0] if rows else None

    def get_user_by_id(self, user_id: str) -> dict | None:
        rows = self._run("SELECT id, name, email, role, created_at FROM users WHERE id = ?", (user_id,))
        return rows[0] if rows else None

    def list_users(self) -> list[dict]:
        return self._run("SELECT id, name, email, role, created_at FROM users ORDER BY created_at ASC")

    def count_admins(self) -> int:
        return int(self._run("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'")[0]["c"])

    def set_user_role(self, user_id: str, role: str) -> None:
        self._run("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    def update_user_password(self, user_id: str, password_hash: str) -> None:
        self._run("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    def create_session(self, token_hash: str, user_id: str, expires_at: str) -> None:
        self._run(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, now(), expires_at),
        )

    def get_session_user(self, token_hash: str) -> dict | None:
        rows = self._run(
            "SELECT u.id, u.name, u.email, u.role, u.created_at, s.expires_at "
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (token_hash,),
        )
        return rows[0] if rows else None

    def delete_session(self, token_hash: str) -> None:
        self._run("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def delete_user_sessions(self, user_id: str) -> None:
        self._run("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def create_password_reset(self, token_hash: str, user_id: str, expires_at: str) -> None:
        self._run(
            "INSERT INTO password_resets (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, now(), expires_at),
        )

    def get_password_reset(self, token_hash: str) -> dict | None:
        rows = self._run("SELECT * FROM password_resets WHERE token_hash = ?", (token_hash,))
        return rows[0] if rows else None

    def mark_password_reset_used(self, token_hash: str) -> None:
        self._run("UPDATE password_resets SET used_at = ? WHERE token_hash = ?", (now(), token_hash))

    def get_user_settings(self, user_id: str) -> dict:
        rows = self._run("SELECT show_verification_badges, updated_at FROM user_settings WHERE user_id = ?", (user_id,))
        if not rows:
            return {"show_verification_badges": True, "audit_retention_days": AUDIT_RETENTION_DAYS}
        return {
            "show_verification_badges": bool(rows[0]["show_verification_badges"]),
            "audit_retention_days": AUDIT_RETENTION_DAYS,
            "updated_at": rows[0]["updated_at"],
        }

    def save_user_settings(self, user_id: str, show_verification_badges: bool) -> dict:
        updated_at = now()
        self._run(
            "INSERT INTO user_settings (user_id, show_verification_badges, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET show_verification_badges = excluded.show_verification_badges, "
            "updated_at = excluded.updated_at",
            (user_id, int(show_verification_badges), updated_at),
        )
        return {
            "show_verification_badges": bool(show_verification_badges),
            "audit_retention_days": AUDIT_RETENTION_DAYS,
            "updated_at": updated_at,
        }

    # --- Conversations -------------------------------------------------------

    def touch_conversation(self, thread_id: str, first_message: str, user_id: str | None = None) -> None:
        timestamp = now()
        title = " ".join(first_message.split())[:80]
        self._run(
            "INSERT INTO conversations (thread_id, title, created_at, updated_at, user_id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(thread_id) DO UPDATE SET updated_at = excluded.updated_at",
            (thread_id, title, timestamp, timestamp, user_id),
        )

    def get_conversation(self, thread_id: str) -> dict | None:
        rows = self._run("SELECT * FROM conversations WHERE thread_id = ?", (thread_id,))
        return rows[0] if rows else None

    def has_conversation(self, thread_id: str) -> bool:
        return self.get_conversation(thread_id) is not None

    def list_conversations(self, limit: int = 100, user_id: str | None = None, is_admin: bool = True) -> list[dict]:
        if is_admin or not user_id:
            return self._run("SELECT * FROM conversations ORDER BY updated_at DESC, rowid DESC LIMIT ?", (limit,))
        return self._run(
            "SELECT * FROM conversations WHERE user_id = ? OR user_id IS NULL "
            "ORDER BY updated_at DESC, rowid DESC LIMIT ?",
            (user_id, limit),
        )

    # --- Uploaded documents --------------------------------------------------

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

    def delete_document(self, doc_id: str) -> None:
        self._run("DELETE FROM documents WHERE doc_id = ?", (doc_id,))

    # --- Incidents -----------------------------------------------------------

    def create_incident(
        self, title: str, severity: str, description: str, owner_name: str, owner_id: str | None, thread_id: str | None = None
    ) -> dict:
        year = datetime.now(timezone.utc).year
        prefix = f"INC-{year}-"
        ts = now()
        for _ in range(25):
            try:
                with self._lock, self._db:
                    row = self._db.execute(
                        "SELECT COALESCE(MAX(CAST(SUBSTR(id, ?) AS INTEGER)), 0) AS m "
                        "FROM incidents WHERE id LIKE ?",
                        (len(prefix) + 1, f"{prefix}%"),
                    ).fetchone()
                    seq = int(row["m"]) + 1
                    incident_id = f"{prefix}{seq:04d}"
                    self._db.execute(
                        "INSERT INTO incidents (id, title, severity, status, description, owner_name, owner_id, thread_id, created_at, updated_at) "
                        "VALUES (?, ?, ?, 'Triage', ?, ?, ?, ?, ?, ?)",
                        (incident_id, title, severity, description, owner_name, owner_id, thread_id, ts, ts),
                    )
                    created = self._db.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
                    return dict(created)
            except sqlite3.IntegrityError:
                continue
        raise RuntimeError("Could not allocate a unique incident ID after multiple retries.")

    def get_incident(self, incident_id: str) -> dict | None:
        rows = self._run("SELECT * FROM incidents WHERE id = ?", (incident_id,))
        return rows[0] if rows else None

    def list_incidents(self, severity: str | None = None, search: str | None = None, limit: int = 200) -> list[dict]:
        clauses, params = [], []
        if severity and severity != "All":
            clauses.append("severity = ?")
            params.append(severity)
        if search:
            clauses.append("(title LIKE ? OR id LIKE ? OR description LIKE ?)")
            like = f"%{search.strip()}%"
            params.extend([like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        return self._run(f"SELECT * FROM incidents {where} ORDER BY updated_at DESC LIMIT ?", tuple(params))

    def update_incident(self, incident_id: str, **fields) -> dict | None:
        allowed = {"title", "severity", "status", "description", "thread_id"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return self.get_incident(incident_id)
        updates["updated_at"] = now()
        set_sql = ", ".join(f"{k} = ?" for k in updates)
        params = (*updates.values(), incident_id)
        self._run(f"UPDATE incidents SET {set_sql} WHERE id = ?", params)
        return self.get_incident(incident_id)

    def delete_incident(self, incident_id: str) -> None:
        self._run("DELETE FROM incidents WHERE id = ?", (incident_id,))

    # --- Workflow runs (for Evidence Explorer & AI Workflow Monitoring) ------

    def record_workflow_run(
        self,
        thread_id: str,
        user_id: str | None,
        question: str,
        evidence_source: str,
        checks: dict,
        duration_ms: int,
        steps: list[str],
        sources: list[dict],
    ) -> None:
        def _tri(val):
            return None if val is None else int(bool(val))

        self._run(
            "INSERT INTO workflow_runs (thread_id, user_id, question, evidence_source, supported, useful, "
            "retries, revisions, duration_ms, steps, sources, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                thread_id,
                user_id,
                question[:500],
                evidence_source,
                _tri(checks.get("supported")),
                _tri(checks.get("useful")),
                int(checks.get("retries", 0)),
                int(checks.get("revisions", 0)),
                int(duration_ms),
                json.dumps(steps),
                json.dumps(sources),
                now(),
            ),
        )

    def _decode_run(self, row: dict) -> dict:
        row["supported"] = None if row["supported"] is None else bool(row["supported"])
        row["useful"] = None if row["useful"] is None else bool(row["useful"])
        row["steps"] = json.loads(row["steps"])
        row["sources"] = json.loads(row["sources"])
        return row

    def list_workflow_runs(
        self,
        limit: int = 50,
        thread_id: str | None = None,
        user_id: str | None = None,
        is_admin: bool = True,
    ) -> list[dict]:
        clauses, params = [], []
        if thread_id:
            clauses.append("thread_id = ?")
            params.append(thread_id)
        if not is_admin:
            clauses.append("(user_id = ? OR user_id IS NULL)")
            params.append(user_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._run(f"SELECT * FROM workflow_runs {where} ORDER BY id DESC LIMIT ?", tuple(params))
        return [self._decode_run(r) for r in rows]

    # --- Audit log -----------------------------------------------------------

    def log(
        self,
        action: str,
        thread_id: str | None = None,
        query: str | None = None,
        sources: list | None = None,
        details: dict | None = None,
        user_email: str | None = None,
        status: str = "success",
    ) -> None:
        self._run(
            "INSERT INTO audit_logs (timestamp, action, thread_id, query, sources, details, user_email, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (now(), action, thread_id, query, json.dumps(sources or []), json.dumps(details or {}), user_email, status),
        )

    def audit_logs(
        self,
        limit: int = 100,
        user_email: str | None = None,
        is_admin: bool = True,
        action: str | None = None,
        status: str | None = None,
        search: str | None = None,
    ) -> list[dict]:
        clauses, params = [], []
        if not is_admin and user_email:
            clauses.append("(user_email = ? OR user_email IS NULL)")
            params.append(user_email)
        if action and action != "all":
            clauses.append("action = ?")
            params.append(action)
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if search and search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(action LIKE ? OR COALESCE(query, '') LIKE ? OR COALESCE(user_email, '') LIKE ? OR COALESCE(thread_id, '') LIKE ?)")
            params.extend([like, like, like, like])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._run(f"SELECT * FROM audit_logs {where} ORDER BY id DESC LIMIT ?", tuple(params))
        for row in rows:
            row["sources"] = json.loads(row["sources"])
            row["details"] = json.loads(row["details"])
        return rows

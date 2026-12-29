"""Automated WAL-safe SQLite backup, integrity check, restore verification, and retention pruning.

Run manually or from cron:
    python -m app.backup
    python -m app.backup --backup-dir /srv/data/backups --keep 14 --verify-restore
"""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

from app import config, monitoring

REQUIRED_TABLES = ("users", "documents", "conversations", "incidents", "audit_logs")


def _table_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        return {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in REQUIRED_TABLES if t in tables}
    finally:
        conn.close()


def create_backup(
    db_path: Path,
    backup_dir: Path,
    *,
    keep: int = 14,
    verify_restore: bool = False,
) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    dest = backup_dir / f"incident_response_{stamp}.db"

    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    # Verify backup integrity immediately.
    chk = sqlite3.connect(dest)
    try:
        integrity = chk.execute("PRAGMA integrity_check;").fetchone()[0]
    finally:
        chk.close()
    if integrity != "ok":
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"Backup integrity check failed: {integrity}")

    restored_counts = None
    if verify_restore:
        with tempfile.TemporaryDirectory() as tmp:
            restored = Path(tmp) / "restored.db"
            shutil.copy2(dest, restored)
            rconn = sqlite3.connect(restored)
            try:
                r_int = rconn.execute("PRAGMA integrity_check;").fetchone()[0]
                if r_int != "ok":
                    raise RuntimeError(f"Restored backup integrity failed: {r_int}")
                tables = {r[0] for r in rconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                missing = [t for t in REQUIRED_TABLES if t not in tables]
                if missing:
                    raise RuntimeError(f"Restored backup missing tables: {missing}")
                restored_counts = {t: int(rconn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in REQUIRED_TABLES}
            finally:
                rconn.close()

    # Prune old backups beyond --keep.
    pruned = 0
    if keep > 0:
        existing = sorted(backup_dir.glob("incident_response_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in existing[keep:]:
            old.unlink(missing_ok=True)
            pruned += 1

    return {
        "backup_file": str(dest),
        "filename": dest.name,
        "size_bytes": dest.stat().st_size,
        "integrity": integrity,
        "verified_restore": verify_restore,
        "counts": restored_counts if restored_counts is not None else _table_counts(dest),
        "pruned": pruned,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create and verify a WAL-safe SQLite backup.")
    parser.add_argument("--db", type=Path, default=config.DATABASE_PATH, help="Source SQLite database path")
    parser.add_argument("--backup-dir", type=Path, default=config.BACKUP_DIR, help="Directory to store backups")
    parser.add_argument("--keep", type=int, default=config.BACKUP_KEEP, help="Number of latest backups to retain")
    parser.add_argument("--verify-restore", action="store_true", help="Copy backup to temp dir and verify restore")
    args = parser.parse_args(argv)

    try:
        info = create_backup(args.db, args.backup_dir, keep=args.keep, verify_restore=args.verify_restore)
        print(
            f"OK backup={info['filename']} size_bytes={info['size_bytes']} "
            f"integrity={info['integrity']} verified_restore={info['verified_restore']} "
            f"pruned={info['pruned']} counts={info['counts']}"
        )
        return 0
    except Exception as error:
        msg = config.redact(f"{type(error).__name__}: {error}")
        print(f"FAIL backup error: {msg}", file=sys.stderr)
        monitoring.send_alert("SQLite backup failed", msg, level="critical", dedupe_key="backup_failed", async_send=False)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
